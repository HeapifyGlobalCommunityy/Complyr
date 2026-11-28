"""
Agent 3: Applicability Agent
Evaluates whether an RBI regulation or regulatory change applies to a given NBFC profile.
Strictly grounds decisions in verified regulatory criteria and NBFC attributes.
Never hallucinates citations; flags missing info for human review.
"""

import uuid
from datetime import datetime, timezone
from typing import List, Tuple, Dict, Any, Optional

from compli_core.models.nbfc_profile import NBFCProfile
from compli_core.models.regulation import (
    RegulatoryDocument,
    RegulatoryClause,
    ApplicabilityCriteria
)
from compli_core.models.applicability import (
    ApplicabilityResult,
    ApplicabilityStatus,
    ConfidenceLevel,
    ClauseEvidence
)


class ApplicabilityAgent:
    """
    Agent 3 — Applicability Agent
    Determines whether a regulation applies to an NBFC with clause-level citations.
    """

    def __init__(self, name: str = "Complyr Agent 3 (Applicability)"):
        self.name = name

    def assess_applicability(
        self,
        nbfc: NBFCProfile,
        regulation: RegulatoryDocument
    ) -> ApplicabilityResult:
        """
        Executes a rigorous applicability assessment of the regulation against the NBFC profile.
        """
        assessment_id = f"APP-{uuid.uuid4().hex[:8].upper()}"
        assessed_at = datetime.now(timezone.utc).isoformat()
        
        missing_info_flags: List[str] = []
        human_review_triggers: List[str] = []
        detailed_reasons: List[str] = []
        supporting_clauses: List[ClauseEvidence] = []
        applicable_clause_ids: List[str] = []

        # 1. Safety Check: If regulation is a draft or consultation paper, flag human review
        is_draft = "draft" in regulation.title.lower() or "draft" in regulation.id.lower() or "consultation" in regulation.title.lower()
        if is_draft:
            human_review_triggers.append(
                "This document is a Draft/Consultation paper. RBI has not finalized enforcement dates. Requires legal/compliance sign-off."
            )

        # 2. Check Document-Level Scope Criteria
        doc_criteria = regulation.document_scope_criteria
        doc_match_result, doc_missing, doc_reasons = self._evaluate_criteria(
            criteria=doc_criteria,
            nbfc=nbfc,
            context="Document Scope"
        )
        
        missing_info_flags.extend(doc_missing)
        detailed_reasons.extend(doc_reasons)

        # If document scope conclusively does not apply and there are no missing fields
        if doc_match_result is False and len(doc_missing) == 0:
            status = ApplicabilityStatus.NOT_APPLICABLE
            confidence_score = 0.95
            confidence_level = ConfidenceLevel.HIGH
            primary_reason = (
                f"The regulation '{regulation.title}' does not apply to {nbfc.name} "
                f"because it falls outside the regulatory scope (e.g. layer, products, or activity criteria)."
            )
            return ApplicabilityResult(
                assessment_id=assessment_id,
                nbfc_id=nbfc.id,
                nbfc_name=nbfc.name,
                regulation_id=regulation.id,
                regulation_title=regulation.title,
                circular_number=regulation.circular_number,
                is_sample_data=regulation.is_sample_data,
                status=status,
                confidence_score=confidence_score,
                confidence_level=confidence_level,
                primary_reason=primary_reason,
                detailed_reasons=detailed_reasons,
                applicable_clause_ids=[],
                supporting_clauses=[],
                missing_information_flags=missing_info_flags,
                human_review_required=len(human_review_triggers) > 0,
                human_review_triggers=human_review_triggers,
                assessed_at=assessed_at
            )

        # 3. Evaluate Individual Clauses
        for clause in regulation.clauses:
            clause_match, clause_missing, clause_reasons = self._evaluate_criteria(
                criteria=clause.criteria,
                nbfc=nbfc,
                context=f"Clause {clause.clause_number}"
            )
            
            for m in clause_missing:
                if m not in missing_info_flags:
                    missing_info_flags.append(m)

            if clause_match is True:
                applicable_clause_ids.append(clause.clause_id)
                evidence = ClauseEvidence(
                    clause_id=clause.clause_id,
                    clause_number=clause.clause_number,
                    heading=clause.heading,
                    text_snippet=clause.text,
                    why_matched="; ".join(clause_reasons) if clause_reasons else "Matches general regulatory mandate",
                    matched_criteria_summary=self._get_matched_attributes_summary(clause.criteria, nbfc)
                )
                supporting_clauses.append(evidence)
            elif clause_match is None:
                # Uncertain clause
                human_review_triggers.append(
                    f"Clause {clause.clause_number} ('{clause.heading}') could not be definitively evaluated due to missing NBFC attributes."
                )

        # 4. Synthesize Final Status
        if len(missing_info_flags) > 0:
            status = ApplicabilityStatus.NEEDS_HUMAN_REVIEW
            confidence_score = 0.40
            confidence_level = ConfidenceLevel.LOW
            primary_reason = (
                f"Assessment requires human review for {nbfc.name}: missing critical profile data "
                f"({', '.join(missing_info_flags)})."
            )
            human_review_triggers.append(
                f"Missing NBFC attributes prevent conclusive determination: {', '.join(missing_info_flags)}"
            )
        elif is_draft:
            status = ApplicabilityStatus.NEEDS_HUMAN_REVIEW
            confidence_score = 0.60
            confidence_level = ConfidenceLevel.MEDIUM
            primary_reason = (
                f"Assessment flagged for human review: '{regulation.title}' is a draft/consultation framework."
            )
        elif len(applicable_clause_ids) > 0:
            status = ApplicabilityStatus.APPLICABLE
            confidence_score = 0.95
            confidence_level = ConfidenceLevel.HIGH
            primary_reason = (
                f"Regulation '{regulation.title}' applies to {nbfc.name}. "
                f"{len(applicable_clause_ids)} enforceable clauses directly match the entity's profile."
            )
        else:
            status = ApplicabilityStatus.NOT_APPLICABLE
            confidence_score = 0.90
            confidence_level = ConfidenceLevel.HIGH
            primary_reason = (
                f"Regulation '{regulation.title}' does not apply to {nbfc.name} "
                f"(no specific operational clauses matched)."
            )

        human_review_required = (
            status == ApplicabilityStatus.NEEDS_HUMAN_REVIEW or len(human_review_triggers) > 0
        )

        return ApplicabilityResult(
            assessment_id=assessment_id,
            nbfc_id=nbfc.id,
            nbfc_name=nbfc.name,
            regulation_id=regulation.id,
            regulation_title=regulation.title,
            circular_number=regulation.circular_number,
            is_sample_data=regulation.is_sample_data,
            status=status,
            confidence_score=confidence_score,
            confidence_level=confidence_level,
            primary_reason=primary_reason,
            detailed_reasons=detailed_reasons,
            applicable_clause_ids=applicable_clause_ids,
            supporting_clauses=supporting_clauses,
            missing_information_flags=missing_info_flags,
            human_review_required=human_review_required,
            human_review_triggers=human_review_triggers,
            assessed_at=assessed_at
        )

    def _evaluate_criteria(
        self,
        criteria: ApplicabilityCriteria,
        nbfc: NBFCProfile,
        context: str
    ) -> Tuple[Optional[bool], List[str], List[str]]:
        """
        Compares criteria against NBFC profile attributes.
        Returns:
            - is_match: True (matches), False (does not match), None (uncertain/missing info)
            - missing_fields: list of missing attributes needed to evaluate
            - match_reasons: human-readable explanation strings
        """
        missing_fields: List[str] = []
        match_reasons: List[str] = []
        
        # 1. Target SBR Layers Check
        if criteria.target_layers:
            if nbfc.layer is None:
                missing_fields.append("Regulatory Layer (NBFC-BL/ML/UL/TL)")
            elif nbfc.layer not in criteria.target_layers:
                return (
                    False,
                    [],
                    [f"NBFC layer '{nbfc.layer}' is not in required layers {criteria.target_layers}"]
                )
            else:
                match_reasons.append(f"Entity is categorized as {nbfc.layer}, within target layers")

        # 2. Deposit-taking status check
        if criteria.deposit_status:
            req = criteria.deposit_status.upper()
            if req == "DEPOSIT_TAKING_ONLY":
                if nbfc.is_deposit_taking is None:
                    missing_fields.append("Deposit-taking status (is_deposit_taking)")
                elif not nbfc.is_deposit_taking:
                    return (
                        False,
                        [],
                        ["Regulation applies strictly to deposit-taking NBFCs (NBFC-D); entity is Non-deposit taking"]
                    )
                else:
                    match_reasons.append("Entity accepts public deposits (NBFC-D), satisfying criteria")
            elif req == "NON_DEPOSIT_ONLY":
                if nbfc.is_deposit_taking is None:
                    missing_fields.append("Deposit-taking status (is_deposit_taking)")
                elif nbfc.is_deposit_taking:
                    return (
                        False,
                        [],
                        ["Regulation applies strictly to Non-deposit taking NBFCs"]
                    )
                else:
                    match_reasons.append("Entity is Non-deposit taking, matching criteria")

        # 3. Asset Size Threshold Check
        if criteria.min_asset_size_cr is not None:
            if nbfc.asset_size_cr is None:
                missing_fields.append("Asset size in ₹ Cr (asset_size_cr)")
            elif nbfc.asset_size_cr < criteria.min_asset_size_cr:
                return (
                    False,
                    [],
                    [f"Entity asset size (₹{nbfc.asset_size_cr} Cr) is below threshold of ₹{criteria.min_asset_size_cr} Cr"]
                )
            else:
                match_reasons.append(
                    f"Entity asset size of ₹{nbfc.asset_size_cr} Cr meets/exceeds ₹{criteria.min_asset_size_cr} Cr threshold"
                )

        if criteria.max_asset_size_cr is not None:
            if nbfc.asset_size_cr is None:
                missing_fields.append("Asset size in ₹ Cr (asset_size_cr)")
            elif nbfc.asset_size_cr > criteria.max_asset_size_cr:
                return (
                    False,
                    [],
                    [f"Entity asset size exceeds maximum ceiling of ₹{criteria.max_asset_size_cr} Cr"]
                )

        # 4. Digital Lending Check
        if criteria.requires_digital_lending is True:
            if nbfc.digital_lending_enabled is None:
                missing_fields.append("Digital lending usage (digital_lending_enabled)")
            elif not nbfc.digital_lending_enabled:
                return (
                    False,
                    [],
                    ["Requirement mandates active digital lending operations; entity does not conduct digital lending"]
                )
            else:
                match_reasons.append("Entity actively operates digital lending operations")

        # 5. LSP Reliance Check
        if criteria.requires_lsp_usage is True:
            if nbfc.uses_lending_service_providers is None:
                missing_fields.append("Reliance on Lending Service Providers (uses_lending_service_providers)")
            elif not nbfc.uses_lending_service_providers:
                return (
                    False,
                    [],
                    ["Clause mandates engagement of Lending Service Providers (LSPs); entity does not use LSPs"]
                )
            else:
                match_reasons.append("Entity partners with third-party Lending Service Providers (LSPs)")

        # 6. Relevant Products Check
        if criteria.relevant_products:
            if not nbfc.products_offered:
                missing_fields.append("Products offered list (products_offered)")
            else:
                common_products = set(criteria.relevant_products).intersection(set(nbfc.products_offered))
                if not common_products:
                    return (
                        False,
                        [],
                        [f"Entity does not offer relevant products {criteria.relevant_products}"]
                    )
                else:
                    match_reasons.append(f"Entity offers applicable product lines: {list(common_products)}")

        # 7. Relevant Activities Check
        if criteria.relevant_activities:
            if not nbfc.business_activities:
                missing_fields.append("Business activities list (business_activities)")
            else:
                common_acts = set(criteria.relevant_activities).intersection(set(nbfc.business_activities))
                if not common_acts:
                    return (
                        False,
                        [],
                        [f"Entity does not engage in required business activities {criteria.relevant_activities}"]
                    )
                else:
                    match_reasons.append(f"Entity engages in required activities: {list(common_acts)}")

        # If any required fields were missing, we cannot be certain
        if len(missing_fields) > 0:
            return (None, missing_fields, match_reasons)

        # All specified criteria passed!
        return (True, [], match_reasons)

    def _get_matched_attributes_summary(
        self,
        criteria: ApplicabilityCriteria,
        nbfc: NBFCProfile
    ) -> Dict[str, Any]:
        """
        Creates a clean key-value summary of NBFC attributes that matched the criteria.
        """
        summary = {}
        if criteria.target_layers and nbfc.layer:
            summary["layer"] = nbfc.layer
        if criteria.deposit_status and nbfc.is_deposit_taking is not None:
            summary["is_deposit_taking"] = nbfc.is_deposit_taking
        if criteria.min_asset_size_cr is not None and nbfc.asset_size_cr is not None:
            summary["asset_size_cr"] = nbfc.asset_size_cr
        if criteria.requires_digital_lending is not None and nbfc.digital_lending_enabled is not None:
            summary["digital_lending_enabled"] = nbfc.digital_lending_enabled
        if criteria.requires_lsp_usage is not None and nbfc.uses_lending_service_providers is not None:
            summary["uses_lending_service_providers"] = nbfc.uses_lending_service_providers
        if criteria.relevant_products and nbfc.products_offered:
            summary["matched_products"] = list(set(criteria.relevant_products).intersection(set(nbfc.products_offered)))
        return summary
