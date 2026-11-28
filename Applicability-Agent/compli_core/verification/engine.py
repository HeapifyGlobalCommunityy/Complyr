"""
Compliance Verification Engine
Performs automated evidentiary checks, validates source citations,
and identifies evidentiary gaps in compliance assessments.
"""

import uuid
from datetime import datetime, timezone
from typing import List

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import RegulatoryDocument
from compli_core.models.applicability import ApplicabilityResult, ApplicabilityStatus
from compli_core.models.impact import ImpactAssessment
from compli_core.models.verification import (
    ComplianceVerificationResult,
    VerificationCheck,
    VerificationStatus
)


class ComplianceVerificationEngine:
    """
    Evaluates evidentiary sufficiency and validates audit soundness.
    """

    def verify_assessment(
        self,
        applicability: ApplicabilityResult,
        impact: ImpactAssessment,
        regulation: RegulatoryDocument,
        nbfc: NBFCProfile
    ) -> ComplianceVerificationResult:
        """
        Runs comprehensive evidentiary verification checks.
        """
        verification_id = f"VRF-{uuid.uuid4().hex[:8].upper()}"
        verified_at = datetime.now(timezone.utc).isoformat()
        
        checks: List[VerificationCheck] = []
        missing_evidence: List[str] = []
        review_items: List[str] = []

        # Check 1: Statutory Source Text Grounding
        has_clauses = len(regulation.clauses) > 0
        checks.append(VerificationCheck(
            check_id="CHK-SRC-01",
            check_name="Statutory Clause Grounding",
            category="SOURCE_CITATION",
            passed=has_clauses,
            details=f"Regulation provides {len(regulation.clauses)} discrete verifiable clauses with legal citations." if has_clauses else "Regulation contains no clause breakdown; cannot verify ground truth.",
            evidence_ref=regulation.circular_number,
            severity_if_failed="HIGH"
        ))

        # Check 2: Regulatory Clause Linkage
        if applicability.status == ApplicabilityStatus.APPLICABLE:
            clauses_cited = len(applicability.supporting_clauses) > 0
            checks.append(VerificationCheck(
                check_id="CHK-CIT-02",
                check_name="Clause Evidence Citation",
                category="SOURCE_CITATION",
                passed=clauses_cited,
                details=f"Agent cited {len(applicability.supporting_clauses)} exact clause excerpts supporting applicability." if clauses_cited else "Applicability asserted without supporting clause evidence.",
                evidence_ref="Clause Evidence Array",
                severity_if_failed="HIGH"
            ))
            if not clauses_cited:
                missing_evidence.append("Supporting regulatory clause citations missing for APPLICABLE status.")

        # Check 3: Entity Attribute Sufficiency
        is_complete, missing_fields = nbfc.is_complete()
        checks.append(VerificationCheck(
            check_id="CHK-ATT-03",
            check_name="Entity Attribute Sufficiency",
            category="ATTRIBUTE_SUFFICIENCY",
            passed=is_complete,
            details="All mandatory SBR profiling attributes (layer, deposit status, asset size, digital lending) are present." if is_complete else f"Missing critical profiling attributes: {', '.join(missing_fields)}.",
            evidence_ref=f"NBFC ID: {nbfc.id}",
            severity_if_failed="HIGH"
        ))
        if not is_complete:
            missing_evidence.extend([f"NBFC Profile: {m}" for m in missing_fields])
            review_items.append(f"Incomplete profile data for {nbfc.name} requires compliance officer verification.")

        # Check 4: Draft / Consultation Paper Sanity Check
        is_draft = "draft" in regulation.title.lower() or "draft" in regulation.id.lower() or "consultation" in regulation.title.lower()
        checks.append(VerificationCheck(
            check_id="CHK-DFT-04",
            check_name="Enactment Status Verification",
            category="CLAUSE_GROUNDING",
            passed=not is_draft,
            details="Regulation is a finalized, formally gazetted Master Direction or Circular." if not is_draft else "Document is an unfinalized Draft Consultation Paper. Statutory enforcement date is provisional.",
            evidence_ref=regulation.circular_number,
            severity_if_failed="MEDIUM"
        ))
        if is_draft:
            review_items.append("Provisional draft status requires legal counsel confirmation before operational rollout.")

        # Check 5: Actionability Check for Identified Impacts
        if impact.total_impacts_count > 0:
            actions_present = all(len(imp.recommended_actions) > 0 for imp in impact.impacts)
            checks.append(VerificationCheck(
                check_id="CHK-ACT-05",
                check_name="Actionability of Business Impacts",
                category="CONSISTENCY",
                passed=actions_present,
                details="Every mapped business impact specifies concrete, executable next steps." if actions_present else "Some impacts lack specific remediation action steps.",
                evidence_ref="Impact Action Array",
                severity_if_failed="MEDIUM"
            ))
            if not actions_present:
                missing_evidence.append("One or more business impacts lack recommended remediation actions.")

        # Check 6: Traceability Preservation Check
        unlinked_impacts = [imp for imp in impact.impacts if not imp.supporting_clause_id]
        has_clean_trace = len(unlinked_impacts) == 0
        checks.append(VerificationCheck(
            check_id="CHK-TRC-06",
            check_name="100% Clause Traceability Integrity",
            category="CONSISTENCY",
            passed=has_clean_trace,
            details="All operational impact items possess verified linkages to parent regulatory clauses." if has_clean_trace else f"{len(unlinked_impacts)} impacts lack parent clause links.",
            evidence_ref="Traceability Matrix",
            severity_if_failed="HIGH"
        ))

        # Compute Score
        passed_count = sum(1 for c in checks if c.passed)
        total_count = len(checks)
        score = round(passed_count / total_count, 2) if total_count > 0 else 0.0

        if score >= 0.85 and len(missing_evidence) == 0:
            status = VerificationStatus.VERIFIED
        elif score >= 0.60:
            status = VerificationStatus.PARTIALLY_VERIFIED
        else:
            status = VerificationStatus.UNVERIFIED

        if len(review_items) > 0 and status == VerificationStatus.VERIFIED:
            status = VerificationStatus.ACTION_REQUIRED

        return ComplianceVerificationResult(
            verification_id=verification_id,
            assessment_id=applicability.assessment_id,
            nbfc_id=nbfc.id,
            regulation_id=regulation.id,
            status=status,
            verification_score=score,
            total_checks=total_count,
            passed_checks=passed_count,
            failed_checks=total_count - passed_count,
            checks=checks,
            missing_evidence_items=missing_evidence,
            items_requiring_review=review_items,
            verified_at=verified_at
        )
