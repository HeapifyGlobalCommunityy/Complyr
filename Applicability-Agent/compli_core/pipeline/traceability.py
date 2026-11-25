"""
Complyr Unified Compliance Pipeline
Orchestrates the entire platform compliance workflow across all 8 stages:
1. Regulatory Ingestion
2. Regulatory Change Detection
3. Applicability Assessment (Core Module)
4. Business Impact Analysis (Core Module)
5. Compliance Verification
6. Remediation & Action Planning
7. Audit & Evidence Management
8. Human Review & Approvals

Maintains shared identifiers (regulation_id, nbfc_id, assessment_id) across all stages.
"""

import json
import os
import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import RegulatoryDocument
from compli_core.models.applicability import ApplicabilityResult
from compli_core.models.impact import ImpactAssessment, BusinessImpact
from compli_core.models.verification import ComplianceVerificationResult
from compli_core.models.remediation import RemediationTask
from compli_core.models.review import HumanReviewItem

from compli_core.agent3_applicability.engine import ApplicabilityAgent
from compli_core.agent4_impact.engine import ImpactAgent
from compli_core.verification.engine import ComplianceVerificationEngine
from compli_core.remediation.engine import RemediationEngine
from compli_core.reviews.engine import ReviewEngine
from compli_core.intelligence.engine import RegulatoryIntelligenceEngine


class TraceabilityLink(BaseModel):
    """
    A single auditable traceability path from regulation to business impact and remediation.
    """
    trace_id: str
    regulation_id: str
    circular_number: str
    clause_id: str
    clause_number: str
    clause_heading: str
    clause_source_text: str
    nbfc_attribute_matched: str
    applicability_status: str
    business_area: str
    impact_title: str
    impact_explanation: str
    severity: str
    recommended_actions: List[str]
    remediation_task_id: Optional[str] = None
    human_review_required: bool
    human_review_notes: Optional[str] = None


class UnifiedComplianceAssessment(BaseModel):
    """
    Complete end-to-end assessment bundle combining all 8 workflow stages.
    """
    assessment_id: str
    nbfc_id: str
    nbfc_name: str
    nbfc_layer: Optional[str]
    nbfc_asset_size_cr: Optional[float]
    regulation_id: str
    regulation_title: str
    circular_number: str
    is_sample_data: bool
    assessed_at: str
    
    # Stage 3: Applicability Assessment
    applicability: ApplicabilityResult
    
    # Stage 4: Business Impact Analysis
    impact: ImpactAssessment
    
    # Stage 5: Compliance Verification
    verification: ComplianceVerificationResult
    
    # Stage 6: Remediation Action Tasks
    remediation_tasks: List[RemediationTask]
    
    # Stage 7: Traceability Chain (Audit & Evidence)
    traceability_chain: List[TraceabilityLink]
    
    # Stage 8: Review & Approval Queue Item (if triggered)
    review_item: Optional[HumanReviewItem] = None
    
    # Summary flags
    requires_human_attention: bool
    summary_banner: str


class TraceabilityPipeline:
    """
    Platform pipeline coordinating the unified compliance workflow.
    """

    def __init__(
        self,
        history_file_path: Optional[str] = None,
        data_dir: Optional[str] = None
    ):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.data_dir = data_dir or os.path.join(base_dir, "data")
        self.history_file_path = history_file_path or os.path.join(self.data_dir, "assessment_history.json")
        
        # Core engines
        self.applicability_engine = ApplicabilityAgent()
        self.impact_engine = ImpactAgent()
        self.verification_engine = ComplianceVerificationEngine()
        self.remediation_engine = RemediationEngine(os.path.join(self.data_dir, "remediation_tasks.json"))
        self.review_engine = ReviewEngine(os.path.join(self.data_dir, "human_reviews.json"))
        self.intelligence_engine = RegulatoryIntelligenceEngine(self.data_dir)
        
        self._ensure_history_file()

    def run_assessment(
        self,
        nbfc: NBFCProfile,
        regulation: RegulatoryDocument,
        save_history: bool = True
    ) -> UnifiedComplianceAssessment:
        """
        Executes complete connected compliance workflow:
        1. Applicability Assessment evaluates regulatory scope
        2. Business Impact Analysis maps 7 operational dimensions
        3. Compliance Verification verifies evidentiary soundness
        4. Remediation Planning creates department action tasks
        5. Review Engine enqueues human reviews if required
        6. Builds full traceability chain and stores audit history
        """
        assessment_id = f"CMP-{uuid.uuid4().hex[:8].upper()}"
        assessed_at = datetime.now(timezone.utc).isoformat()

        # Step 1: Applicability Assessment (Agent 3)
        applicability_result = self.applicability_engine.assess_applicability(nbfc=nbfc, regulation=regulation)

        # Step 2: Business Impact Analysis (Agent 4)
        impact_result = self.impact_engine.assess_impact(
            applicability=applicability_result,
            regulation=regulation,
            nbfc=nbfc
        )

        # Step 3: Compliance Verification
        verification_result = self.verification_engine.verify_assessment(
            applicability=applicability_result,
            impact=impact_result,
            regulation=regulation,
            nbfc=nbfc
        )

        # Step 4: Remediation Planning
        remediation_tasks: List[RemediationTask] = []
        if impact_result.total_impacts_count > 0:
            remediation_tasks = self.remediation_engine.generate_tasks_for_impact(impact_result)

        # Step 5: Human Review & Approvals
        review_item = self.review_engine.check_and_enqueue_review(
            applicability=applicability_result,
            impact=impact_result
        )

        # Step 6: Build Traceability Chain
        traceability_chain: List[TraceabilityLink] = []
        clause_lookup = {c.clause_id: c for c in regulation.clauses}
        evidence_lookup = {e.clause_id: e for e in applicability_result.supporting_clauses}
        task_lookup = {t.source_clause_id: t.task_id for t in remediation_tasks}

        for impact in impact_result.impacts:
            clause = clause_lookup.get(impact.supporting_clause_id)
            evidence = evidence_lookup.get(impact.supporting_clause_id)
            
            nbfc_attribute_matched = (
                evidence.why_matched if evidence else "General NBFC regulatory profile criteria"
            )

            link = TraceabilityLink(
                trace_id=f"TRC-{uuid.uuid4().hex[:6].upper()}",
                regulation_id=regulation.id,
                circular_number=regulation.circular_number,
                clause_id=impact.supporting_clause_id,
                clause_number=impact.supporting_clause_number,
                clause_heading=impact.supporting_clause_heading,
                clause_source_text=impact.supporting_clause_text,
                nbfc_attribute_matched=nbfc_attribute_matched,
                applicability_status=applicability_result.status.value,
                business_area=impact.area_display_name,
                impact_title=impact.impact_title,
                impact_explanation=impact.explanation,
                severity=impact.severity.value,
                recommended_actions=impact.recommended_actions,
                remediation_task_id=task_lookup.get(impact.supporting_clause_id),
                human_review_required=impact.human_review_required,
                human_review_notes=impact.human_review_notes
            )
            traceability_chain.append(link)

        # Step 7: Summary Banner
        requires_human = (
            applicability_result.human_review_required or
            impact_result.human_review_required or
            review_item is not None
        )
        if requires_human:
            summary_banner = "Flagged for Compliance Officer Human Review"
        elif applicability_result.status.value == "APPLICABLE":
            summary_banner = f"Fully Applicable — {impact_result.overall_severity.value} Operational Impact"
        else:
            summary_banner = "Not Applicable — No Operational Impact"

        unified = UnifiedComplianceAssessment(
            assessment_id=assessment_id,
            nbfc_id=nbfc.id,
            nbfc_name=nbfc.name,
            nbfc_layer=nbfc.layer,
            nbfc_asset_size_cr=nbfc.asset_size_cr,
            regulation_id=regulation.id,
            regulation_title=regulation.title,
            circular_number=regulation.circular_number,
            is_sample_data=regulation.is_sample_data,
            assessed_at=assessed_at,
            applicability=applicability_result,
            impact=impact_result,
            verification=verification_result,
            remediation_tasks=remediation_tasks,
            traceability_chain=traceability_chain,
            review_item=review_item,
            requires_human_attention=requires_human,
            summary_banner=summary_banner
        )

        if save_history:
            self._save_to_history(unified)

        return unified

    def load_sample_nbfcs(self) -> List[NBFCProfile]:
        """Loads verified sample NBFC profiles from data repository."""
        path = os.path.join(self.data_dir, "sample_nbfcs.json")
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [NBFCProfile(**item) for item in data]

    def load_sample_regulations(self) -> List[RegulatoryDocument]:
        """Loads verified sample RBI regulations from data repository."""
        path = os.path.join(self.data_dir, "sample_regulations.json")
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [RegulatoryDocument(**item) for item in data]

    def get_history(self) -> List[Dict[str, Any]]:
        """Retrieves stored historical assessments."""
        if not os.path.exists(self.history_file_path):
            return []
        try:
            with open(self.history_file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def get_assessment_by_id(self, assessment_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a specific assessment by ID from history."""
        history = self.get_history()
        for item in history:
            if item.get("assessment_id") == assessment_id:
                return item
        return None

    def _ensure_history_file(self):
        if not os.path.exists(self.history_file_path):
            os.makedirs(os.path.dirname(self.history_file_path), exist_ok=True)
            with open(self.history_file_path, "w", encoding="utf-8") as f:
                json.dump([], f)

    def _save_to_history(self, assessment: UnifiedComplianceAssessment):
        try:
            history = self.get_history()
            history.insert(0, assessment.model_dump())
            history = history[:100]
            with open(self.history_file_path, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=2)
        except Exception as e:
            print(f"Warning: could not save to history: {e}")
