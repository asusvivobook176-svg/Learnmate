"""Course Catalog Intelligence: CSV/JSON import-export, integrity validation, and URL verification."""

from __future__ import annotations

import csv
import io
import ipaddress
import json
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

from core.config import load_config
from core.domains import get_domain
from core.logger import get_logger
from core.prerequisite_engine import CatalogCourse, PrerequisiteEngine, PrerequisiteError
from database.db_manager import DatabaseManager


logger = get_logger(__name__)

REQUIRED_CATALOG_COLUMNS: Set[str] = {
    "course_id",
    "title",
    "domain_id",
    "topic",
    "difficulty",
    "duration_hours",
    "prerequisites",
    "provider",
    "source_url",
    "learning_format",
    "description",
}

ALLOWED_DIFFICULTIES: Set[str] = {"beginner", "intermediate", "advanced"}


class CatalogValidationError(Exception):
    """Raised when a CSV or JSON course catalog fails structural or integrity validation."""


@dataclass(frozen=True)
class CourseRecord:
    """Validated course catalog entry."""

    course_id: str
    title: str
    domain_id: str
    topic: str
    difficulty: str
    duration_hours: float
    prerequisites: tuple[str, ...]
    provider: str
    source_url: str
    learning_format: str
    description: str


@dataclass(frozen=True)
class CatalogHealthReport:
    """Diagnostic integrity report for a course catalog."""

    total_courses: int
    domains_covered: tuple[str, ...]
    duplicate_ids: tuple[str, ...]
    orphan_prerequisites: tuple[str, ...]
    unregistered_domains: tuple[str, ...]
    has_cycle: bool
    cycle_error: str
    is_valid: bool


@dataclass(frozen=True)
class UrlReachabilityResult:
    """Result of validating reachability for a single course URL."""

    course_id: str
    source_url: str
    reachable: bool
    status_code: Optional[int]
    detail: str


def _is_valid_http_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    """Validate scheme and ensure target host does not resolve to loopback/private/link-local IPs."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, "Only http/https URLs with a valid hostname are allowed."

    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False, "Localhost/loopback addresses are not permitted."

    try:
        addr_info = socket.getaddrinfo(host, None)
        for info in addr_info:
            ip_obj = ipaddress.ip_address(info[4][0])
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return False, f"Blocked non-public IP resolution ({ip_obj})."
    except socket.gaierror:
        return False, "Hostname could not be resolved."

    return True, "OK"


def _parse_prerequisites_field(raw_value: object) -> tuple[str, ...]:
    if isinstance(raw_value, list):
        return tuple(str(x).strip() for x in raw_value if str(x).strip())
    raw_str = str(raw_value or "").strip()
    if not raw_str:
        return ()
    if raw_str.startswith("["):
        try:
            parsed = json.loads(raw_str)
            if isinstance(parsed, list):
                return tuple(str(x).strip() for x in parsed if str(x).strip())
        except json.JSONDecodeError:
            pass
    return tuple(item.strip() for item in raw_str.split("|") if item.strip())


def _validate_and_build_records(rows: Sequence[Dict[str, object]]) -> List[CourseRecord]:
    records: List[CourseRecord] = []
    seen_ids: Set[str] = set()

    for idx, row in enumerate(rows, start=1):
        course_id = str(row.get("course_id") or "").strip()
        title = str(row.get("title") or "").strip()
        domain_id = str(row.get("domain_id") or "").strip()
        topic = str(row.get("topic") or "").strip()
        difficulty = str(row.get("difficulty") or "").strip().lower()
        provider = str(row.get("provider") or "").strip()
        source_url = str(row.get("source_url") or "").strip()
        learning_format = str(row.get("learning_format") or "mixed").strip().lower()
        description = str(row.get("description") or "").strip()

        if not course_id or not title or not domain_id or not topic or not provider:
            raise CatalogValidationError(f"Entry {idx}: required text field is blank.")
        if course_id in seen_ids:
            raise CatalogValidationError(f"Entry {idx}: duplicate course_id '{course_id}'.")
        if difficulty not in ALLOWED_DIFFICULTIES:
            raise CatalogValidationError(
                f"Entry {idx}: invalid difficulty '{difficulty}' for {course_id}."
            )
        if not _is_valid_http_url(source_url):
            raise CatalogValidationError(
                f"Entry {idx}: invalid source_url '{source_url}' for {course_id}."
            )

        try:
            duration_hours = float(row.get("duration_hours") or 0)
        except (TypeError, ValueError) as exc:
            raise CatalogValidationError(
                f"Entry {idx}: invalid duration_hours for {course_id}."
            ) from exc

        if duration_hours <= 0:
            raise CatalogValidationError(
                f"Entry {idx}: duration_hours must be positive for {course_id}."
            )

        prerequisites = _parse_prerequisites_field(row.get("prerequisites", ""))
        seen_ids.add(course_id)
        records.append(
            CourseRecord(
                course_id=course_id,
                title=title,
                domain_id=domain_id,
                topic=topic,
                difficulty=difficulty,
                duration_hours=duration_hours,
                prerequisites=prerequisites,
                provider=provider,
                source_url=source_url,
                learning_format=learning_format,
                description=description,
            )
        )

    for record in records:
        for prereq_id in record.prerequisites:
            if prereq_id not in seen_ids:
                raise CatalogValidationError(
                    f"Course '{record.course_id}' references unknown prerequisite '{prereq_id}'."
                )
            if prereq_id == record.course_id:
                raise CatalogValidationError(
                    f"Course '{record.course_id}' cannot list itself as a prerequisite."
                )

    catalog_nodes = [
        CatalogCourse(
            course_id=r.course_id,
            title=r.title,
            domain_id=r.domain_id,
            topic=r.topic,
            difficulty=r.difficulty,
            duration_hours=r.duration_hours,
            prerequisites=r.prerequisites,
            provider=r.provider,
            source_url=r.source_url,
            learning_format=r.learning_format,
            description=r.description,
        )
        for r in records
    ]
    try:
        PrerequisiteEngine.validate_catalog(catalog_nodes)
    except PrerequisiteError as exc:
        raise CatalogValidationError(str(exc)) from exc

    return records


def load_courses_from_csv(csv_path: Optional[Path] = None) -> List[CourseRecord]:
    """Read and validate courses from a CSV catalog file."""
    config = load_config()
    target_path = Path(csv_path) if csv_path is not None else config.data_dir / "courses.csv"

    if not target_path.exists():
        raise FileNotFoundError(f"Course catalog CSV not found: {target_path}")

    with target_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise CatalogValidationError("Course catalog CSV is empty or missing header row.")

        missing_cols = REQUIRED_CATALOG_COLUMNS - set(reader.fieldnames)
        if missing_cols:
            raise CatalogValidationError(
                f"Course catalog CSV missing required columns: {sorted(missing_cols)}"
            )
        rows = list(reader)

    records = _validate_and_build_records(rows)
    logger.info("Validated %d courses from %s", len(records), target_path)
    return records


def load_courses_from_csv_text(csv_text: str) -> List[CourseRecord]:
    """Parse and validate courses directly from CSV text content (for UI upload)."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise CatalogValidationError("Uploaded CSV is empty or missing header row.")
    missing_cols = REQUIRED_CATALOG_COLUMNS - set(reader.fieldnames)
    if missing_cols:
        raise CatalogValidationError(
            f"Uploaded CSV missing required columns: {sorted(missing_cols)}"
        )
    return _validate_and_build_records(list(reader))


def load_courses_from_json_text(json_text: str) -> List[CourseRecord]:
    """Parse and validate courses from JSON array or {'courses': [...]} payload."""
    try:
        parsed = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise CatalogValidationError(f"Invalid catalog JSON: {exc}") from exc

    rows = parsed.get("courses") if isinstance(parsed, dict) else parsed
    if not isinstance(rows, list):
        raise CatalogValidationError("Catalog JSON must be a list of courses or {'courses': [...]}.")
    return _validate_and_build_records(rows)


def load_courses_from_json(json_path: Path) -> List[CourseRecord]:
    """Read and validate courses from a JSON catalog file."""
    if not json_path.exists():
        raise FileNotFoundError(f"Course catalog JSON not found: {json_path}")
    return load_courses_from_json_text(json_path.read_text(encoding="utf-8"))


def sync_records_to_db(db: DatabaseManager, courses: Sequence[CourseRecord]) -> int:
    """Upsert validated CourseRecord items into SQLite courses table."""
    for course in courses:
        db.upsert_course(
            course_id=course.course_id,
            title=course.title,
            domain_id=course.domain_id,
            topic=course.topic,
            difficulty=course.difficulty,
            duration_hours=course.duration_hours,
            prerequisites=course.prerequisites,
            provider=course.provider,
            source_url=course.source_url,
            learning_format=course.learning_format,
            description=course.description,
        )
    return len(courses)


def sync_catalog_to_db(
    db: DatabaseManager, csv_path: Optional[Path] = None
) -> List[CourseRecord]:
    """Validate CSV courses and upsert them into SQLite."""
    courses = load_courses_from_csv(csv_path=csv_path)
    sync_records_to_db(db, courses)
    logger.info("Synchronized %d catalog courses into SQLite", len(courses))
    return courses


def audit_db_catalog(db: DatabaseManager) -> CatalogHealthReport:
    """Inspect persisted SQLite courses for duplicates, orphan prereqs, cycles, and domains."""
    rows = db.list_courses()
    seen: Set[str] = set()
    duplicates: List[str] = []
    domains: Set[str] = set()
    unregistered: List[str] = []

    catalog_nodes: List[CatalogCourse] = []
    for row in rows:
        cid = str(row["course_id"])
        if cid in seen:
            duplicates.append(cid)
        seen.add(cid)
        did = str(row["domain_id"])
        domains.add(did)
        if get_domain(did) is None and did not in unregistered:
            unregistered.append(did)
        catalog_nodes.append(CatalogCourse.from_db_row(row))

    orphans: List[str] = []
    for node in catalog_nodes:
        for prereq in node.prerequisites:
            if prereq not in seen:
                orphans.append(f"{node.course_id}->{prereq}")

    has_cycle = False
    cycle_error = ""
    try:
        PrerequisiteEngine.validate_catalog(catalog_nodes)
    except PrerequisiteError as exc:
        has_cycle = True
        cycle_error = str(exc)

    return CatalogHealthReport(
        total_courses=len(rows),
        domains_covered=tuple(sorted(domains)),
        duplicate_ids=tuple(duplicates),
        orphan_prerequisites=tuple(orphans),
        unregistered_domains=tuple(unregistered),
        has_cycle=has_cycle,
        cycle_error=cycle_error,
        is_valid=not (duplicates or orphans or has_cycle),
    )


def export_catalog_to_csv_text(db: DatabaseManager) -> str:
    """Export all catalog courses from SQLite as a CSV string."""
    rows = db.list_courses()
    buf = io.StringIO()
    fieldnames = [
        "course_id",
        "title",
        "domain_id",
        "topic",
        "difficulty",
        "duration_hours",
        "prerequisites",
        "provider",
        "source_url",
        "learning_format",
        "description",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        prereqs = json.loads(str(row.get("prerequisites_json") or "[]"))
        writer.writerow(
            {
                "course_id": row["course_id"],
                "title": row["title"],
                "domain_id": row["domain_id"],
                "topic": row["topic"],
                "difficulty": row["difficulty"],
                "duration_hours": row["duration_hours"],
                "prerequisites": "|".join(str(p) for p in prereqs),
                "provider": row["provider"],
                "source_url": row["source_url"],
                "learning_format": row["learning_format"],
                "description": row["description"],
            }
        )
    return buf.getvalue()


def export_catalog_to_json_text(db: DatabaseManager) -> str:
    """Export all catalog courses from SQLite as formatted JSON."""
    rows = db.list_courses()
    payload = []
    for row in rows:
        payload.append(
            {
                "course_id": row["course_id"],
                "title": row["title"],
                "domain_id": row["domain_id"],
                "topic": row["topic"],
                "difficulty": row["difficulty"],
                "duration_hours": float(row["duration_hours"]),
                "prerequisites": json.loads(str(row.get("prerequisites_json") or "[]")),
                "provider": row["provider"],
                "source_url": row["source_url"],
                "learning_format": row["learning_format"],
                "description": row["description"],
            }
        )
    return json.dumps({"courses": payload}, indent=2)


def verify_course_urls(
    db: DatabaseManager, timeout_seconds: int = 5
) -> List[UrlReachabilityResult]:
    """Perform SSRF-safe HTTP HEAD reachability checks on catalog course URLs."""
    rows = db.list_courses()
    results: List[UrlReachabilityResult] = []
    for row in rows:
        cid = str(row["course_id"])
        url = str(row["source_url"])
        is_safe, reason = _is_safe_public_url(url)
        if not is_safe:
            results.append(
                UrlReachabilityResult(
                    course_id=cid,
                    source_url=url,
                    reachable=False,
                    status_code=None,
                    detail=reason,
                )
            )
            continue

        if requests is None:
            results.append(
                UrlReachabilityResult(
                    course_id=cid,
                    source_url=url,
                    reachable=False,
                    status_code=None,
                    detail="requests library unavailable.",
                )
            )
            continue

        try:
            resp = requests.head(url, allow_redirects=True, timeout=timeout_seconds)
            ok = resp.status_code < 400
            results.append(
                UrlReachabilityResult(
                    course_id=cid,
                    source_url=url,
                    reachable=ok,
                    status_code=int(resp.status_code),
                    detail="OK" if ok else f"HTTP {resp.status_code}",
                )
            )
        except requests.RequestException as exc:
            results.append(
                UrlReachabilityResult(
                    course_id=cid,
                    source_url=url,
                    reachable=False,
                    status_code=None,
                    detail=str(exc),
                )
            )
    return results
