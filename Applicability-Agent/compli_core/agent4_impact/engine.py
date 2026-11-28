"""
Agent 4: Impact Agent
Receives ApplicabilityResult from Agent 3, maps affected operational dimensions,
evaluates impact severity, produces practical action checklists, and ensures complete traceability.
"""

import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import RegulatoryDocument, RegulatoryClause
from compli_core.models.applicability import ApplicabilityResult, ApplicabilityStatus
from compli_core.models.impact import (
    ImpactAssessment,
    BusinessImpact,
    BusinessArea,
    ImpactSeverity,
    AREA_DISPLAY_NAMES
)


class ImpactAgent:
    """
    Agent 4 — Impact Agent
    Identifies concrete business impacts, assigns severity, recommends remediation actions,
    and links every finding back to source regulatory clauses.
    """

    def __init__(self, name: str = "Complyr Agent 4 (Impact)"):
        self.name = name

    def assess_impact(
        self,
        applicability: ApplicabilityResult,
        regulation: RegulatoryDocument,
        nbfc: NBFCProfile
    ) -> ImpactAssessment:
        """
        Derives operational business impacts based on Agent 3's applicability findings.
        """
        assessment_id = f"IMP-{uuid.uuid4().hex[:8].upper()}"
        assessed_at = datetime.now(timezone.utc).isoformat()

        # Case 1: Regulation does NOT apply
        if applicability.status == ApplicabilityStatus.NOT_APPLICABLE:
            return ImpactAssessment(
                assessment_id=assessment_id,
                applicability_assessment_id=applicability.assessment_id,
                nbfc_id=nbfc.id,
                nbfc_name=nbfc.name,
                regulation_id=regulation.id,
                regulation_title=regulation.title,
                circular_number=regulation.circular_number,
                is_sample_data=regulation.is_sample_data,
                applicability_status=applicability.status.value,
                overall_severity=ImpactSeverity.NONE,
                total_impacts_count=0,
                impacts_by_area={},
                impacts=[],
                executive_summary=(
                    f"Zero operational impact identified for {nbfc.name}. "
                    f"Agent 3 determined that '{regulation.title}' does not apply to this entity "
                    f"based on current regulatory classification and product scope."
                ),
                human_review_required=False,
                human_review_items=[],
                assessed_at=assessed_at
            )

        # Case 2: Regulation is APPLICABLE or NEEDS_HUMAN_REVIEW
        clause_map: Dict[str, RegulatoryClause] = {c.clause_id: c for c in regulation.clauses}
        impacts: List[BusinessImpact] = []
        human_review_items: List[str] = []
        severity_counts = {ImpactSeverity.HIGH: 0, ImpactSeverity.MEDIUM: 0, ImpactSeverity.LOW: 0}
        area_counts: Dict[str, int] = {}

        # If Agent 3 required human review, flag overall impact as provisional
        if applicability.status == ApplicabilityStatus.NEEDS_HUMAN_REVIEW:
            human_review_items.append(
                "Agent 3 flagged this regulation for human review. Identified impacts are provisional and require compliance officer validation."
            )

        # Map each applicable clause to affected business dimensions
        for clause_id in applicability.applicable_clause_ids:
            clause = clause_map.get(clause_id)
            if not clause:
                continue

            # Evaluate each business area affected by this clause
            for area_name in clause.affected_business_areas:
                try:
                    area_enum = BusinessArea(area_name)
                except ValueError:
                    continue

                impact = self._build_business_impact(
                    clause=clause,
                    area=area_enum,
                    nbfc=nbfc,
                    is_provisional=(applicability.status == ApplicabilityStatus.NEEDS_HUMAN_REVIEW)
                )

                impacts.append(impact)
                area_counts[area_enum.value] = area_counts.get(area_enum.value, 0) + 1
                if impact.severity in severity_counts:
                    severity_counts[impact.severity] += 1

                if impact.human_review_required and impact.human_review_notes:
                    human_review_items.append(f"{impact.area_display_name}: {impact.human_review_notes}")

        # Determine overall severity
        if severity_counts[ImpactSeverity.HIGH] > 0:
            overall_severity = ImpactSeverity.HIGH
        elif severity_counts[ImpactSeverity.MEDIUM] > 0:
            overall_severity = ImpactSeverity.MEDIUM
        elif severity_counts[ImpactSeverity.LOW] > 0:
            overall_severity = ImpactSeverity.LOW
        else:
            overall_severity = ImpactSeverity.NONE

        # Generate Executive Summary
        if len(impacts) == 0:
            exec_summary = (
                f"No specific operational changes required for {nbfc.name} under '{regulation.title}'. "
                f"Existing operational profile aligns with baseline standards."
            )
        else:
            top_areas = sorted(area_counts.items(), key=lambda x: x[1], reverse=True)
            top_area_names = [AREA_DISPLAY_NAMES.get(BusinessArea(a[0]), a[0]) for a in top_areas[:3]]
            exec_summary = (
                f"Identified {len(impacts)} operational impacts across {len(area_counts)} business functions for {nbfc.name}. "
                f"Overall impact severity is {overall_severity.value}. Primary affected areas include {', '.join(top_area_names)}. "
                f"Immediate attention is required on {severity_counts[ImpactSeverity.HIGH]} HIGH-severity operational requirements."
            )

        return ImpactAssessment(
            assessment_id=assessment_id,
            applicability_assessment_id=applicability.assessment_id,
            nbfc_id=nbfc.id,
            nbfc_name=nbfc.name,
            regulation_id=regulation.id,
            regulation_title=regulation.title,
            circular_number=regulation.circular_number,
            is_sample_data=regulation.is_sample_data,
            applicability_status=applicability.status.value,
            overall_severity=overall_severity,
            total_impacts_count=len(impacts),
            impacts_by_area=area_counts,
            impacts=impacts,
            executive_summary=exec_summary,
            human_review_required=len(human_review_items) > 0,
            human_review_items=human_review_items,
            assessed_at=assessed_at
        )

    def _build_business_impact(
        self,
        clause: RegulatoryClause,
        area: BusinessArea,
        nbfc: NBFCProfile,
        is_provisional: bool
    ) -> BusinessImpact:
        """
        Creates a grounded BusinessImpact item connecting the clause, the business area,
        and the NBFC's specific profile attributes.
        """
        impact_id = f"IMP-{uuid.uuid4().hex[:6].upper()}"
        area_display = AREA_DISPLAY_NAMES.get(area, area.value)

        # Contextual explanation tailored to NBFC profile
        explanation, rationale, actions = self._tailor_impact_details(clause, area, nbfc)

        severity = ImpactSeverity(clause.default_severity)
        human_review_required = is_provisional
        human_review_notes = (
            "Provisional impact due to unconfirmed applicability criteria." if is_provisional else None
        )

        # Specific safety check: if NBFC uses LSPs but vendor details are unknown
        if area == BusinessArea.VENDORS_AND_LSPS and nbfc.uses_lending_service_providers:
            if not nbfc.metadata.get("active_lsp_partners"):
                human_review_required = True
                human_review_notes = "NBFC engages LSPs, but active LSP vendor contracts are not cataloged in profile."

        return BusinessImpact(
            impact_id=impact_id,
            business_area=area,
            area_display_name=area_display,
            impact_title=f"{clause.heading} - Operational Compliance",
            explanation=explanation,
            severity=severity,
            severity_rationale=rationale,
            recommended_actions=actions,
            supporting_clause_id=clause.clause_id,
            supporting_clause_number=clause.clause_number,
            supporting_clause_heading=clause.heading,
            supporting_clause_text=clause.text,
            human_review_required=human_review_required,
            human_review_notes=human_review_notes
        )

    def _tailor_impact_details(
        self,
        clause: RegulatoryClause,
        area: BusinessArea,
        nbfc: NBFCProfile
    ) -> tuple[str, str, List[str]]:
        """
        Produces grounded explanations and concrete actions based on the business area and NBFC profile.
        """
        actions = list(clause.recommended_action_templates) if clause.recommended_action_templates else []

        if area == BusinessArea.SOFTWARE_SYSTEMS:
            explanation = (
                f"Core loan origination systems (LOS), LMS, or customer-facing mobile apps operated by {nbfc.name} "
                f"must be updated to enforce the mandate in {clause.clause_number} ('{clause.heading}')."
            )
            rationale = "Direct technological changes required in software workflows or integration endpoints."
            if not actions:
                actions = [
                    "Conduct software gap analysis on current loan management workflow",
                    "Schedule engineering sprint to implement required programmatic controls"
                ]

        elif area == BusinessArea.POLICIES:
            explanation = (
                f"Board-approved operational manuals, Credit Policy, or Fair Practices Code for {nbfc.name} "
                f"must incorporate specific governance standards required under {clause.clause_number}."
            )
            rationale = "Statutory governance documentation must be revised and approved by Board of Directors."
            if not actions:
                actions = [
                    "Table policy amendment at the next scheduled Board / Audit Committee meeting",
                    "Circulate updated operating guidelines to operational teams"
                ]

        elif area == BusinessArea.INTERNAL_CONTROLS:
            explanation = (
                f"Internal audit checklists, supervisory maker-checker controls, or compliance monitoring at {nbfc.name} "
                f"must be updated to audit compliance with {clause.clause_number}."
            )
            rationale = "Supervisory risk controls must detect and prevent non-compliance before RBI inspections."
            if not actions:
                actions = [
                    "Incorporate compliance checks into periodic Internal Audit scope",
                    "Establish automated monitoring alerts for deviations"
                ]

        elif area == BusinessArea.VENDORS_AND_LSPS:
            lsp_context = f"partners ({', '.join(nbfc.metadata.get('active_lsp_partners', ['active sourcing partners']))})"
            explanation = (
                f"Agreements, Service Level Agreements (SLAs), and operational oversight over {nbfc.name}'s "
                f"Lending Service Providers {lsp_context} are directly governed by {clause.clause_number}."
            )
            rationale = "RBI holds Regulated Entities strictly responsible for actions and omissions of third-party LSPs."
            if not actions:
                actions = [
                    "Issue compliance addenda to all registered LSP vendor contracts",
                    "Verify third-party cybersecurity and fair recovery practices compliance"
                ]

        elif area == BusinessArea.CUSTOMER_JOURNEYS:
            explanation = (
                f"Borrower-facing disclosure screens, consent prompts, or physical agreement forms for {nbfc.name} "
                f"must be updated to satisfy transparency requirements under {clause.clause_number}."
            )
            rationale = "Borrower-facing communication must adhere strictly to RBI transparency guidelines."
            if not actions:
                actions = [
                    "Review customer journey UI/UX for mandatory pre-disbursal disclosures",
                    "Implement verified consent logging for audit trail"
                ]

        elif area == BusinessArea.REPORTING_PROCESSES:
            explanation = (
                f"Statutory reporting pipelines, Credit Information Company (CIC) bureau submissions, or RBI CIMS returns "
                f"for {nbfc.name} must be modified as mandated by {clause.clause_number}."
            )
            rationale = "Failure to report accurate data to RBI or credit bureaus incurs immediate regulatory scrutiny."
            if not actions:
                actions = [
                    "Update regulatory data pipelines and automate return generation",
                    "Perform dry-run validation against RBI submission schema"
                ]

        elif area == BusinessArea.PRODUCTS:
            explanation = (
                f"Terms, interest calculation, tenure, or collateral parameters for product lines "
                f"({', '.join(nbfc.products_offered) if nbfc.products_offered else 'core lending products'}) "
                f"must comply with {clause.clause_number}."
            )
            rationale = "Product terms must reflect statutory limits and regulatory caps."
            if not actions:
                actions = [
                    "Review product underwriting guidelines and pricing models",
                    "Update product terms and conditions on public website and loan schedules"
                ]

        else:
            explanation = f"Operational practices under {area.value} are impacted by {clause.clause_number}."
            rationale = "Regulatory compliance alignment required."
            if not actions:
                actions = ["Review operational workflows against clause requirements"]

        return (explanation, rationale, actions)
