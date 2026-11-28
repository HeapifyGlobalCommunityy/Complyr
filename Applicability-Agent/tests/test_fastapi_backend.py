import os
import sys
import unittest
import uuid
import json

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from starlette.requests import Request
from compli_core.db.database import init_database
from compli_core.db.repository import ComplyrRepository
from compli_core.db.seed_data import seed_database
from web.app import (
    app,
    index,
    profiles_view,
    profiles_create,
    edit_profile_view,
    edit_profile_submit,
    regulations_view,
    regulations_upload,
    regulation_detail,
    assess_get,
    assess_post,
    history_view,
    assessment_detail,
    compare_assessments,
    reviews_view,
    submit_review,
    api_ingest_regulatory_update,
    api_get_companies,
    api_create_company,
    api_get_company_detail,
    api_update_company,
    api_get_regulations,
    api_get_regulation_detail,
    api_get_assessments,
    api_create_assessment,
    api_get_assessment_detail,
    CompanyCreateSchema,
    CompanyUpdateSchema,
    IngestRegulatoryUpdateSchema,
    AssessmentRunRequestSchema
)


def mock_request(path: str = "/", query_params: str = "", method: str = "GET") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": query_params.encode("utf-8"),
        "headers": [(b"host", b"localhost")],
        "app": app
    }
    return Request(scope)


class TestFastAPIBackend(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        init_database()
        if len(ComplyrRepository.get_companies()) == 0:
            seed_database()

    def test_01_index_overview(self):
        req = mock_request("/")
        res = index(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Complyr", res.body)
        self.assertIn(b"Applicability Assessment", res.body)

    def test_02_profiles_view(self):
        req = mock_request("/profiles")
        res = profiles_view(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Company Profiles", res.body)
        self.assertIn(b"NovaFin Digital Credit Ltd (Demo)", res.body)

    def test_03_profile_edit_view(self):
        req = mock_request("/profiles/nbfc-demo-01/edit")
        res = edit_profile_view(req, "nbfc-demo-01")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Edit Company Profile", res.body)
        self.assertIn(b"NovaFin", res.body)

    def test_04_regulations_view(self):
        req = mock_request("/regulations")
        res = regulations_view(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Regulatory Documents", res.body)

    def test_05_regulation_detail_view(self):
        req = mock_request("/regulations/REG-DEMO-DLG")
        res = regulation_detail(req, "REG-DEMO-DLG")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Digital Lending", res.body)

    def test_06_assess_workspace(self):
        req = mock_request("/assess")
        res = assess_get(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Applicability Assessment Workflow", res.body)

    def test_07_assess_post_execution(self):
        req = mock_request("/assess", method="POST")
        res = assess_post(req, company_id="nbfc-demo-01", regulation_id="REG-DEMO-DLG")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"APPLICABLE", res.body)

    def test_08_history_view(self):
        req = mock_request("/history")
        res = history_view(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Applicability Assessment History", res.body)

    def test_09_compare_view(self):
        req = mock_request("/history/compare")
        res = compare_assessments(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Assessment Comparison Tool", res.body)

    def test_10_reviews_view(self):
        req = mock_request("/reviews")
        res = reviews_view(req)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Human Review", res.body)

    def test_11_assessment_detail_view(self):
        assessments = ComplyrRepository.get_assessments()
        self.assertTrue(len(assessments) > 0)
        aid = assessments[0]["assessment_id"]
        req = mock_request(f"/assessments/{aid}")
        res = assessment_detail(req, aid)
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Regulatory Applicability Determination", res.body)
        self.assertIn(aid.encode(), res.body)

    def test_12_api_ingest_regulatory_update(self):
        uid = uuid.uuid4().hex[:6]
        c_num = f"RBI/FASTAPI/2026/{uid}"
        payload = IngestRegulatoryUpdateSchema(
            circular_number=c_num,
            title=f"FastAPI Regulatory Ingestion Test: Prudential Norms {uid}",
            publication_date="2026-03-01",
            summary="Testing automated ingestion in FastAPI.",
            is_demo_mode=False,
            document_scope_criteria={"applicable_layers": ["NBFC-UL"]},
            clauses=[
                {
                    "clause_number": "Section 9.1",
                    "heading": "Upper Layer Liquidity Coverage Standard",
                    "page_number": 5,
                    "text": "Every Upper Layer NBFC shall maintain liquidity coverage ratio above 100%.",
                    "criteria": {"applicable_layers": ["NBFC-UL"]},
                    "obligations": ["Report daily LCR metrics to RBI ORFS portal"]
                }
            ]
        )
        res = api_ingest_regulatory_update(payload)
        self.assertEqual(res.status_code, 201)
        data = json.loads(res.body.decode("utf-8"))
        self.assertEqual(data["status"], "SUCCESS")
        reg_id = data["regulation"]["id"]

        saved_reg = ComplyrRepository.get_regulation(reg_id)
        self.assertIsNotNone(saved_reg)
        self.assertEqual(saved_reg["circular_number"], c_num)

    def test_13_api_companies_crud(self):
        uid = uuid.uuid4().hex[:6]
        new_company = CompanyCreateSchema(
            id=f"nbfc-fastapi-{uid}",
            name=f"FastAPI FinTech NBFC Ltd {uid}",
            registration_number=f"REG-FA-{uid}",
            layer="NBFC-BL",
            is_deposit_taking=False,
            asset_size_cr=850.0,
            products_offered=["personal_loan"],
            digital_lending_enabled=True,
            uses_lending_service_providers=True
        )
        create_res = api_create_company(new_company)
        self.assertEqual(create_res.status_code, 201)

        c = api_get_company_detail(f"nbfc-fastapi-{uid}")
        self.assertEqual(c["name"], f"FastAPI FinTech NBFC Ltd {uid}")

        # Update via API
        update_schema = CompanyUpdateSchema(asset_size_cr=1250.0)
        updated = api_update_company(f"nbfc-fastapi-{uid}", update_schema)
        self.assertEqual(updated["asset_size_cr"], 1250.0)
        self.assertEqual(updated["version"], 2)

    def test_14_api_assessment_execution(self):
        schema = AssessmentRunRequestSchema(
            company_id="nbfc-demo-01",
            regulation_id="REG-DEMO-DLG"
        )
        res = api_create_assessment(schema)
        self.assertEqual(res.status_code, 201)
        data = json.loads(res.body.decode("utf-8"))
        self.assertEqual(data["status"], "APPLICABLE")
        self.assertEqual(data["company_id"], "nbfc-demo-01")

    def test_15_human_review_submit_flow(self):
        # Create an assessment requiring review
        company = ComplyrRepository.get_company("nbfc-demo-01")
        reg = ComplyrRepository.get_regulation("REG-DEMO-AMB")

        from compli_core.decision_engine.engine import ApplicabilityDecisionEngine
        result_dict = ApplicabilityDecisionEngine.evaluate(company, reg)
        saved = ComplyrRepository.save_assessment(result_dict)
        aid = saved["assessment_id"]

        # Submit compliance officer sign-off
        res = submit_review(
            assessment_id=aid,
            reviewer_name="FastAPI Compliance Officer",
            reviewer_comments="Formally reviewed and attested in FastAPI.",
            final_status="APPLICABLE"
        )
        self.assertEqual(res.status_code, 303)

        updated = ComplyrRepository.get_assessment(aid)
        self.assertEqual(updated["human_review_status"], "REVIEWED")
        self.assertEqual(updated["status"], "APPLICABLE")
        self.assertEqual(updated["reviewer_name"], "FastAPI Compliance Officer")

    def test_16_openapi_schema_generated(self):
        """Verify FastAPI auto-generates complete OpenAPI JSON schema with all paths."""
        schema = app.openapi()
        self.assertEqual(schema["info"]["title"], "COMPLYR — Regulatory Applicability Assessment System")
        self.assertEqual(schema["info"]["version"], "2.0.0")
        self.assertIn("/api/regulatory-updates/ingest", schema["paths"])
        self.assertIn("/api/companies", schema["paths"])
        self.assertIn("/api/regulations", schema["paths"])
        self.assertIn("/api/assessments", schema["paths"])
        self.assertIn("post", schema["paths"]["/api/regulatory-updates/ingest"])


if __name__ == "__main__":
    unittest.main()
