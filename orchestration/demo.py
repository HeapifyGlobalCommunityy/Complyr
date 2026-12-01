from tempfile import TemporaryDirectory

from .service import OrchestrationService


def main():
    event = {"event_id": "rce-demo", "citations": ["rbi:RBI-DL-1#DL-7.2"], "changes": [{"citation": "rbi:RBI-DL-1#DL-7.2"}]}
    profile = {"id": "tenant-a", "name": "Demo NBFC", "layer": "NBFC-ML", "is_deposit_taking": False,
               "asset_size_cr": 5000, "products_offered": ["personal_loan"], "digital_lending_enabled": True,
               "uses_lending_service_providers": True, "customer_types": ["retail"], "geographies": ["pan_india"],
               "business_activities": ["loan_disbursal"]}
    regulation = {"id": "RBI-DL-1", "circular_number": "RBI/2026/1", "title": "Digital Lending Directions",
                  "issue_date": "2026-01-01", "effective_date": "2026-02-01", "summary": "LSP controls",
                  "document_scope_criteria": {"target_layers": ["NBFC-ML"]},
                  "clauses": [{"clause_id": "DL-7.2", "clause_number": "7.2", "heading": "LSP controls",
                               "text": "The regulated entity shall maintain evidence of LSP due diligence.",
                               "criteria": {"requires_lsp_usage": True, "relevant_products": ["personal_loan"]},
                               "affected_business_areas": ["VENDORS_AND_LSPS"], "default_severity": "HIGH",
                               "recommended_action_templates": ["Update LSP due diligence control"]}]}
    with TemporaryDirectory() as directory:
        service = OrchestrationService(directory)
        paused = service.start_assessment("tenant-a", event, profile, regulation)
        workflow_id = paused["workflow_id"]
        service.resume(workflow_id, {"decision": "APPROVED", "reviewer_id": "compliance-1", "reviewer_role": "Compliance Officer", "authenticated": True}, "tenant-a")
        completed = service.resume(workflow_id, {"decision": "APPROVED", "reviewer_id": "cro-1", "reviewer_role": "CRO", "authenticated": True}, "tenant-a")
        print({"workflow_id": workflow_id, "status": completed["status"], "closure": completed["closure"]})
        service.close()


if __name__ == "__main__":
    main()
