"""Expandable learning domain registry for LearnMate.

Phase 1 initializes Frontend Development and UI/UX Design.
Additional domains can be registered cleanly without changing core orchestration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class DomainDefinition:
    """Metadata describing a supported learning domain."""

    domain_id: str
    display_name: str
    description: str
    core_topics: tuple[str, ...] = field(default_factory=tuple)
    target_roles: tuple[str, ...] = field(default_factory=tuple)
    is_active: bool = True


_DOMAIN_REGISTRY: Dict[str, DomainDefinition] = {}


def register_domain(domain: DomainDefinition) -> None:
    """Register or update a domain in the expandable domain registry."""
    if not domain.domain_id.strip():
        raise ValueError("domain_id must be a non-empty string.")
    _DOMAIN_REGISTRY[domain.domain_id] = domain


def get_domain(domain_id: str) -> Optional[DomainDefinition]:
    """Retrieve a single domain by its identifier."""
    return _DOMAIN_REGISTRY.get(domain_id)


def list_domains(active_only: bool = True) -> List[DomainDefinition]:
    """List registered learning domains in insertion order."""
    domains = list(_DOMAIN_REGISTRY.values())
    if active_only:
        return [d for d in domains if d.is_active]
    return domains


# Initial Phase 1 domains required by specification
register_domain(
    DomainDefinition(
        domain_id="frontend_development",
        display_name="Frontend Development",
        description=(
            "Build accessible, responsive, interactive web interfaces using HTML5, "
            "CSS3, modern JavaScript, component frameworks, state management, and web performance."
        ),
        core_topics=(
            "Semantic HTML & Accessibility",
            "CSS Layout & Responsive Design",
            "JavaScript Fundamentals & DOM",
            "Component Architecture (React)",
            "API Integration & Async State",
            "Testing & Web Performance",
        ),
        target_roles=(
            "Frontend Developer",
            "UI Engineer",
            "Web Application Developer",
        ),
    )
)

register_domain(
    DomainDefinition(
        domain_id="ui_ux_design",
        display_name="UI/UX Design",
        description=(
            "Design human-centered digital products through user research, information "
            "architecture, wireframing, visual systems, prototyping, and usability testing."
        ),
        core_topics=(
            "Design Thinking & User Research",
            "Information Architecture & User Flows",
            "Wireframing & Low-Fidelity Prototyping",
            "Visual Design, Typography & Color Systems",
            "Design Systems & Component Libraries",
            "Usability Testing & Accessibility (WCAG)",
        ),
        target_roles=(
            "UI/UX Designer",
            "Product Designer",
            "Interaction Designer",
        ),
    )
)
