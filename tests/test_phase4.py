"""Phase 4 unit tests for IBM IAM, watsonx.ai Granite client, and ExplainerAgent."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from agents.explainer_agent import ExplainerAgent
from services.ibm_iam import IBMAuthError, IBMIAMClient
from services.watsonx_granite import WatsonxGraniteClient


class TestIBMIAMAndGranite(unittest.TestCase):
    """Verify IBM IAM token exchange, Granite generation, and labelled offline fallback."""

    def test_iam_missing_key_raises_auth_error(self) -> None:
        client = IBMIAMClient(api_key="")
        with self.assertRaises(IBMAuthError):
            client.get_access_token()

    @patch("services.ibm_iam.requests")
    def test_iam_token_exchange_and_caching(self, mock_requests: MagicMock) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "ibm-token-123", "expires_in": 3600}
        mock_requests.post.return_value = mock_response

        client = IBMIAMClient(api_key="test-api-key")
        token1 = client.get_access_token()
        token2 = client.get_access_token()

        self.assertEqual(token1, "ibm-token-123")
        self.assertEqual(token2, "ibm-token-123")
        self.assertEqual(mock_requests.post.call_count, 1)

    @patch("services.watsonx_granite.requests")
    def test_granite_client_generates_text_with_iam_token(self, mock_requests: MagicMock) -> None:
        mock_iam = MagicMock(spec=IBMIAMClient)
        mock_iam.is_configured = True
        mock_iam.get_access_token.return_value = "bearer-abc"

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "results": [
                {
                    "generated_text": (
                        "EN: This HTML course closes your semantic markup gap.\n"
                        "TA: இந்த HTML பாடம் உங்கள் அடிப்படை திறன் இடைவெளியை நிரப்புகிறது."
                    )
                }
            ]
        }
        mock_requests.post.return_value = mock_response

        granite = WatsonxGraniteClient(
            iam_client=mock_iam,
            project_id="proj-123",
            model_id="ibm/granite-3-8b-instruct",
        )
        explainer = ExplainerAgent(granite_client=granite)
        result = explainer.explain_course_recommendation(
            student_name="Divya",
            career_goal="Frontend Developer",
            course_title="Learn HTML",
            topic="Semantic HTML & Accessibility",
            difficulty="beginner",
            duration_hours=6.0,
            prerequisites=[],
            has_skill_gap=True,
            proficiency_score=20.0,
        )

        self.assertFalse(result.used_fallback)
        self.assertIn("IBM watsonx.ai", result.source_label)
        self.assertIn("HTML", result.explanation_en)
        self.assertIn("HTML", result.explanation_ta)

    def test_explainer_uses_clearly_labelled_offline_fallback_without_credentials(self) -> None:
        iam = IBMIAMClient(api_key="")
        granite = WatsonxGraniteClient(iam_client=iam, project_id="")
        explainer = ExplainerAgent(granite_client=granite)

        result = explainer.explain_course_recommendation(
            student_name="Divya",
            career_goal="Frontend Developer",
            course_title="Learn CSS",
            topic="CSS Layout & Responsive Design",
            difficulty="beginner",
            duration_hours=8.0,
            prerequisites=["FE-101"],
            has_skill_gap=True,
            proficiency_score=35.0,
        )

        self.assertTrue(result.used_fallback)
        self.assertIn("Offline Deterministic Fallback", result.source_label)
        self.assertIn("Learn CSS", result.explanation_en)
        self.assertTrue(len(result.explanation_ta) > 10)


if __name__ == "__main__":
    unittest.main()
