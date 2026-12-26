"""Offline regressions: python -m unittest app.semantic_diff.test_engine -v.

Use DATABASE_URL=sqlite:// in an environment without the PostgreSQL driver.
"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pydantic import ValidationError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.semantic_diff.engine import (
    _REGULATORY_DIFF_CACHE,
    analyze_section_pair_with_nemotron, execute_semantic_diff,
    find_char_offsets, locate_span, parse_clauses_from_text, run_heuristic_diff_on_clause,
    ComparisonInputError,
)
from app.semantic_diff.quality import align_clauses, equivalent_obligation
from app.semantic_diff.models import SemanticDiffItem
from app.semantic_diff.schemas import ModalityShift, SemanticDiffItemSchema
from app.semantic_diff.router import router
from app.semantic_diff.engine import VersionNotFoundError


class SemanticDiffTests(unittest.TestCase):
    def setUp(self):
        _REGULATORY_DIFF_CACHE.clear()

    def client(self, payload, finish_reason="stop"):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(finish_reason=finish_reason,
                            message=SimpleNamespace(content=json.dumps(payload)))
        ])
        return client

    def analyze(self, client, old="Entities may report.", new="Entities shall report."):
        return analyze_section_pair_with_nemotron(client, "test", "1", old, "1", new)

    def test_offsets_reference_original_whitespace(self):
        text = "Heading\n\n  Entities shall\n submit   reports."
        start, end = find_char_offsets(text, "Entities shall submit reports.")
        self.assertEqual(text[start:end], "Entities shall\n submit   reports.")

    def test_unfounded_and_partial_citations_rejected(self):
        for excerpt in ("", "invented", "x" * 100 + "wrong"):
            with self.assertRaises(ValueError):
                find_char_offsets("x" * 100 + "right", excerpt)

    def test_short_and_repeated_clauses_survive(self):
        clauses = parse_clauses_from_text("1. Duty\nMust report.\n1. Duty\nMust retain.")
        self.assertEqual(len(clauses), 2)
        self.assertIn("Must retain.", list(clauses.values())[1])

    def test_unchanged_mixed_modality_is_not_a_change(self):
        text = "Entities may delegate but shall retain records."
        self.assertEqual(run_heuristic_diff_on_clause("1", text, text), [])

    def test_existing_prohibition_not_reintroduced(self):
        self.assertEqual(run_heuristic_diff_on_clause(
            "1", "Sharing is prohibited. Updated text.", "Sharing is prohibited."), [])

    def test_modality_is_serializable_enum(self):
        item = SemanticDiffItemSchema(modality_shift="RELAXED")
        self.assertEqual(item.modality_shift.value, "RELAXED")
        with self.assertRaises(ValidationError):
            SemanticDiffItemSchema(modality_shift="invented")

    def test_empty_success_distinct_from_failure(self):
        self.assertEqual(self.analyze(self.client({"changes": []})), [])
        _REGULATORY_DIFF_CACHE.clear()
        self.assertIsNone(self.analyze(self.client({})))
        _REGULATORY_DIFF_CACHE.clear()
        self.assertIsNone(self.analyze(self.client({"changes": []}, "length")))

    def test_invented_model_citation_rejected(self):
        client = self.client({"changes": [{"new_text_span": "Invented obligation"}]})
        self.assertIsNone(self.analyze(client))

    def test_long_clause_not_truncated(self):
        client = self.client({"changes": []})
        text = "Background " * 500 + "Entities shall report within 30 days."
        self.analyze(client, new=text)
        prompt = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn(text, prompt)

    def session(self, old, new):
        def version(text):
            return SimpleNamespace(document_id=1, publication_date=None, normalized_text=text, page_count=2, chunks=[
                SimpleNamespace(char_start=0, char_end=len(text), page_number=2)])
        session = Mock()
        session.get.side_effect = [version(old), version(new)]
        return session

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "")
    def test_persisted_heuristic_uses_real_page_and_review(self):
        session = self.session("1. Reporting\nEntities may report.",
                               "1. Reporting\nEntities shall report.")
        job = execute_semantic_diff(session, 1, 2)
        items = [call.args[0] for call in session.add.call_args_list
                 if isinstance(call.args[0], SemanticDiffItem)]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].new_page, 2)
        self.assertEqual(items[0].modality_shift, ModalityShift.DISCRETIONARY_TO_MANDATORY.value)
        self.assertTrue(items[0].requires_human_review)
        self.assertEqual(job.status, "REVIEW_REQUIRED")
        session.commit.assert_called_once()

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "test")
    @patch("openai.OpenAI")
    def test_model_no_change_does_not_trigger_fallback(self, openai_client):
        openai_client.return_value = self.client({"changes": []})
        session = self.session("1. Reporting\nEntities may report.",
                               "1. Reporting\nEntities shall report.")
        job = execute_semantic_diff(session, 1, 2)
        self.assertEqual(job.total_changes_detected, 0)
        self.assertEqual(job.status, "COMPLETED")

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "")
    def test_empty_extraction_rejected(self):
        with self.assertRaises(ValueError):
            execute_semantic_diff(self.session("", "New text"), 1, 2)

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "test")
    @patch("openai.OpenAI")
    def test_unmatched_old_provision_requires_review(self, openai_client):
        openai_client.return_value = self.client({"changes": []})
        session = self.session("1. Reporting\nMust report.\n2. Records\nMust retain.",
                               "1. Reporting\nMust report.")
        job = execute_semantic_diff(session, 1, 2)
        self.assertEqual(job.status, "REVIEW_REQUIRED")
        self.assertIn("Unmatched", job.error_message)

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "")
    def test_missing_page_fails_instead_of_inventing_citation(self):
        session = self.session("1. Duty\nEntities may report.",
                               "1. Duty\nEntities shall report.")
        versions = list(session.get.side_effect)
        for version in versions:
            version.chunks = []
        session.get.side_effect = versions
        with self.assertRaises(ValueError):
            execute_semantic_diff(session, 1, 2)
        session.rollback.assert_called_once()
        self.assertEqual(session.add.call_args.args[0].status, "FAILED")

    def test_prefix_suffix_cannot_hide_invented_middle(self):
        source = "one two three four five six seven eight nine ten"
        with self.assertRaises(ValueError):
            locate_span(source, "one two three four five invented six seven eight nine ten")

    def test_removed_page_number_maps_to_original(self):
        source = "Entities shall retain\n23\nrecords for 5 years."
        start, end = locate_span(source, "Entities shall retain records for 5 years.")
        self.assertEqual(source[start:end], source)

    def test_renumbered_content_alignment(self):
        old = {"1. Reporting": "1. Reporting\nEntities shall submit records."}
        new = {"8. Reporting": "8. Reporting\nEntities shall submit records."}
        self.assertEqual(align_clauses(old, new)["8. Reporting"], ("1. Reporting", "equivalent"))

    def test_unrelated_keyword_overlap_is_not_alignment(self):
        self.assertEqual(align_clauses(
            {"Board reporting policy": "Entities shall submit yearly returns."},
            {"Board lending policy": "Borrowers may request repayment extensions."}), {})

    def test_must_shall_is_not_substantive(self):
        self.assertTrue(equivalent_obligation("Entities must report.", "Entities shall report."))
        self.assertFalse(equivalent_obligation("Entities must report.", "Entities shall not report."))

    def test_cross_document_comparison_requires_scope(self):
        session = self.session("Old", "New")
        versions = list(session.get.side_effect)
        versions[1].document_id = 2
        session.get.side_effect = versions
        with self.assertRaises(ComparisonInputError):
            execute_semantic_diff(session, 5, 4)
        session.add.assert_not_called()

    def test_unknown_category_is_not_new_obligation(self):
        self.assertIsNone(self.analyze(self.client({"changes": [{
            "change_category": "MADE_UP", "title": "Reporting duty", "summary": "Changed duty",
            "base_text_span": "Entities may report.", "new_text_span": "Entities shall report."}]})))

    def test_placeholder_title_rejected(self):
        self.assertIsNone(self.analyze(self.client({"changes": [{
            "change_category": "NEW_OBLIGATION", "title": "Clear short title", "summary": "Changed duty",
            "base_text_span": "Entities may report.", "new_text_span": "Entities shall report."}]})))

    def test_mandatory_to_mandatory_normalizes_without_inventing_duty(self):
        items = self.analyze(self.client({"changes": [{
            "change_category": "THRESHOLD_CHANGE", "modality_shift": "MANDATORY_TO_MANDATORY",
            "title": "Reporting interval", "summary": "Reporting interval changed",
            "base_text_span": "Entities may report.", "new_text_span": "Entities shall report."}]}))
        self.assertEqual(items[0].modality_shift, ModalityShift.UNCHANGED)
        self.assertTrue(items[0].requires_human_review)
        self.assertLessEqual(items[0].confidence_score, .85)

    def test_subclauses_keep_parent_context(self):
        clauses = parse_clauses_from_text(
            "3. Customer identification\n(a) Entities may verify remotely.\n"
            "(b) Entities shall encrypt records.\n4. Reporting\nMust report.")
        self.assertEqual(len(clauses), 2)
        self.assertIn("(b) Entities shall encrypt records.", clauses["3. Customer identification"])

    def test_ambiguous_renumbering_is_not_guessed(self):
        self.assertEqual(align_clauses(
            {"1": "Entities shall report.", "2": "Entities shall report."},
            {"3": "Entities shall report."}), {})

    @patch("app.semantic_diff.engine.settings.nvidia_api_key", "")
    def test_scoped_comparison_preserves_document_offsets(self):
        old = "Unrelated earlier page.\n1. Reporting\nEntities may report."
        new = "Unrelated earlier page.\n1. Reporting\nEntities shall report."
        session = self.session(old, new)
        versions = list(session.get.side_effect)
        for version in versions:
            version.chunks[0].char_start = version.normalized_text.index("1. Reporting")
        versions[1].document_id = 2
        session.get.side_effect = versions
        job = execute_semantic_diff(session, 5, 4, base_pages=(2, 2), new_pages=(2, 2))
        item = next(call.args[0] for call in session.add.call_args_list
                    if isinstance(call.args[0], SemanticDiffItem))
        self.assertEqual(new[item.new_char_start:item.new_char_end], item.new_text_span)
        self.assertGreater(item.new_char_start, 0)
        self.assertIn("Partial comparison", job.error_message)

    def test_scope_outside_document_rejected(self):
        with self.assertRaises(ComparisonInputError):
            execute_semantic_diff(self.session("Old", "New"), 1, 2, base_pages=(1, 3))

    def test_same_version_rejected(self):
        with self.assertRaises(ComparisonInputError):
            execute_semantic_diff(self.session("Old", "Old"), 1, 1)

    def test_whitespace_only_quote_rejected(self):
        with self.assertRaises(ValueError):
            locate_span("A valid source", "   ")

    def test_invalid_modality_not_silently_normalized(self):
        self.assertIsNone(self.analyze(self.client({"changes": [{
            "change_category": "MODALITY_CHANGE", "modality_shift": "MANDATORY_TO_SOMETHING",
            "title": "Reporting duty", "summary": "Changed duty",
            "base_text_span": "Entities may report.", "new_text_span": "Entities shall report."}]})))


class SemanticDiffApiTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def test_incomplete_page_range_returns_422(self):
        response = self.client.post("/diff/compare?base_version_id=5&new_version_id=4&base_page_start=1")
        self.assertEqual(response.status_code, 422)

    @patch("app.semantic_diff.router.execute_semantic_diff")
    @patch("app.semantic_diff.router.SessionLocal")
    def test_missing_version_and_invalid_scope_have_distinct_errors(self, session, execute):
        for error, status in [(VersionNotFoundError("missing"), 404),
                              (ComparisonInputError("scope"), 422),
                              (ValueError("citation failure"), 500)]:
            execute.side_effect = error
            response = self.client.post("/diff/compare?base_version_id=5&new_version_id=4")
            self.assertEqual(response.status_code, status)

    @patch("app.semantic_diff.router.execute_semantic_diff")
    @patch("app.semantic_diff.router.SessionLocal")
    def test_page_scope_forwarded_to_engine(self, session, execute):
        execute.return_value = SimpleNamespace(id=1, base_version_id=5, new_version_id=4,
            status="REVIEW_REQUIRED", error_message="Partial comparison", model_used="test",
            total_changes_detected=0, created_at=None)
        response = self.client.post("/diff/compare?base_version_id=5&new_version_id=4"
            "&base_page_start=1&base_page_end=6&new_page_start=23&new_page_end=28")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(execute.call_args.kwargs, {"base_pages": (1, 6), "new_pages": (23, 28)})


if __name__ == "__main__":
    unittest.main()
