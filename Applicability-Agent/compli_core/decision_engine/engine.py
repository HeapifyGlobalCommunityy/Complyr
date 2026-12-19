"""
Complyr Applicability Decision Engine
Evaluates whether a regulatory document and its individual clauses apply to a specific NBFC profile.
Strictly evidence-backed, transparent, zero-hallucination, and flags missing data for human review.
"""

import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple


class ApplicabilityDecisionEngine:
    """
    Evaluates applicability with clause-level citations, exception analysis,
    and missing data detection.
    """

    @staticmethod
    def evaluate(
        company: Dict[str, Any],
        regulation: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Executes a deterministic applicability evaluation of a regulation against an NBFC company.
        """
        assessment_id = f"APP-{uuid.uuid4().hex[:8].upper()}"
        assessed_at = datetime.now(timezone.utc).isoformat()

        conditions_satisfied: List[str] = []
        conditions_not_satisfied: List[str] = []
        missing_information: List[str] = []
        exceptions_considered: List[str] = []
        supporting_clauses: List[Dict[str, Any]] = []
        applicable_clause_ids: List[str] = []
        ambiguous_clauses: List[Dict[str, Any]] = []

        # 1. Company Information Considered
        company_info_considered = {
            "name": company.get("name"),
            "layer": company.get("layer"),
            "is_deposit_taking": company.get("is_deposit_taking"),
            "asset_size_cr": company.get("asset_size_cr"),
            "products_offered": company.get("products_offered", []),
            "digital_lending_enabled": company.get("digital_lending_enabled"),
            "uses_lending_service_providers": company.get("uses_lending_service_providers"),
            "customer_types": company.get("customer_types", []),
            "geographies": company.get("geographies", []),
            "business_activities": company.get("business_activities", [])
        }

        # 2. Check Document-Level Scope Criteria
        doc_scope = regulation.get("document_scope_criteria", {})
        doc_match, doc_missing, doc_satisfied, doc_not_satisfied = ApplicabilityDecisionEngine._check_criteria(
            criteria=doc_scope,
            company=company,
            scope_label="Document Scope"
        )

        conditions_satisfied.extend(doc_satisfied)
        conditions_not_satisfied.extend(doc_not_satisfied)
        for m in doc_missing:
            if m not in missing_information:
                missing_information.append(m)

        # 3. Check Clauses
        clauses = regulation.get("clauses", [])
        for clause in clauses:
            clause_criteria = clause.get("criteria", {})
            c_match, c_missing, c_sat, c_unsat = ApplicabilityDecisionEngine._check_criteria(
                criteria=clause_criteria,
                company=company,
                scope_label=f"Clause {clause.get('clause_number')}"
            )

            # Check for ambiguity
            if clause.get("is_ambiguous"):
                ambiguous_clauses.append({
                    "clause_number": clause.get("clause_number"),
                    "heading": clause.get("heading"),
                    "reason": clause.get("ambiguity_reason", "Ambiguous phrasing in regulatory clause.")
                })

            # Check exceptions in clause
            for exc in clause.get("exceptions", []):
                exceptions_considered.append(f"{clause.get('clause_number')}: {exc}")

            for m in c_missing:
                if m not in missing_information:
                    missing_information.append(m)

            if c_match is True:
                applicable_clause_ids.append(clause["clause_id"])
                supporting_clauses.append({
                    "clause_id": clause["clause_id"],
                    "clause_number": clause["clause_number"],
                    "heading": clause.get("heading", ""),
                    "page_number": clause.get("page_number"),
                    "source_text": clause.get("text", ""),
                    "matched_reasons": c_sat
                })
                conditions_satisfied.extend(c_sat)
            elif c_match is False:
                conditions_not_satisfied.extend(c_unsat)

        # 4. Final Determination Logic
        # Rule A: Missing Critical Information or Ambiguity -> NEEDS_HUMAN_REVIEW
        if len(missing_information) > 0 or len(ambiguous_clauses) > 0:
            status = "NEEDS_HUMAN_REVIEW"
            confidence_score = 0.45
            confidence_level = "LOW"
            human_review_required = True
            
            reasons = []
            if missing_information:
                reasons.append(f"Missing company profile attributes ({', '.join(missing_information)}) prevent definitive determination")
            if ambiguous_clauses:
                amb_text = "; ".join([f"{a['clause_number']} ({a['reason']})" for a in ambiguous_clauses])
                reasons.append(f"Regulatory text contains subjective ambiguity: {amb_text}")

            short_summary = f"Assessment requires human review: {'; '.join(reasons)}."
            detailed_explanation = (
                f"Applicability determination for {company.get('name')} against '{regulation.get('title')}' "
                f"cannot be confirmed automatically. Compliance safety rules require human review when data is incomplete "
                f"or regulatory language contains discretionary clauses. Missing fields: {', '.join(missing_information) if missing_information else 'None'}."
            )

        # Rule B: Document scope definitely does not match and no missing fields -> NOT_APPLICABLE
        elif doc_match is False:
            status = "NOT_APPLICABLE"
            confidence_score = 0.95
            confidence_level = "HIGH"
            human_review_required = False
            short_summary = f"The regulation '{regulation.get('title')}' does not apply to {company.get('name')}."
            detailed_explanation = (
                f"{company.get('name')} falls outside the stated regulatory scope. "
                f"Reasons: {'; '.join(conditions_not_satisfied)}."
            )

        # Rule C: Matches clauses -> APPLICABLE
        elif len(applicable_clause_ids) > 0:
            status = "APPLICABLE"
            confidence_score = 0.95
            confidence_level = "HIGH"
            human_review_required = False
            short_summary = (
                f"Regulation '{regulation.get('title')}' applies to {company.get('name')}. "
                f"{len(applicable_clause_ids)} enforceable clauses directly apply."
            )
            detailed_explanation = (
                f"Based on verified profile attributes, {company.get('name')} falls directly under the jurisdiction of "
                f"this regulation. Applicable clauses include: {', '.join([c['clause_number'] for c in supporting_clauses])}. "
                f"Conditions satisfied: {'; '.join(conditions_satisfied)}."
            )

        # Rule D: Out of scope clauses -> NOT_APPLICABLE
        else:
            status = "NOT_APPLICABLE"
            confidence_score = 0.90
            confidence_level = "HIGH"
            human_review_required = False
            short_summary = f"Regulation '{regulation.get('title')}' does not apply to {company.get('name')}."
            detailed_explanation = (
                f"None of the enforceable clauses in '{regulation.get('title')}' match {company.get('name')}'s "
                f"current operational profile. Unmatched conditions: {'; '.join(conditions_not_satisfied)}."
            )

        return {
            "assessment_id": assessment_id,
            "company_id": company["id"],
            "company_version": company.get("version", 1),
            "company_name": company.get("name"),
            "regulation_id": regulation["id"],
            "regulation_version": regulation.get("version", 1),
            "regulation_title": regulation.get("title"),
            "circular_number": regulation.get("circular_number", ""),
            "is_demo_mode": regulation.get("is_demo_mode", True),
            "status": status,
            "confidence_score": confidence_score,
            "confidence_level": confidence_level,
            "short_summary": short_summary,
            "detailed_explanation": detailed_explanation,
            "company_info_considered": company_info_considered,
            "conditions_satisfied": conditions_satisfied,
            "conditions_not_satisfied": conditions_not_satisfied,
            "missing_information": missing_information,
            "exceptions_considered": exceptions_considered,
            "supporting_clauses": supporting_clauses,
            "human_review_required": human_review_required,
            "human_review_status": "PENDING" if human_review_required else "NOT_REQUIRED",
            "reviewer_name": None,
            "reviewer_comments": None,
            "reviewed_at": None,
            "assessed_at": assessed_at
        }

    @staticmethod
    def _check_criteria(
        criteria: Dict[str, Any],
        company: Dict[str, Any],
        scope_label: str
    ) -> Tuple[Optional[bool], List[str], List[str], List[str]]:
        """
        Evaluates criteria dictionary against company profile.
        Returns: (is_match, missing_fields, satisfied_reasons, not_satisfied_reasons)
        """
        if not criteria:
            return (True, [], [], [])

        missing_fields: List[str] = []
        satisfied: List[str] = []
        not_satisfied: List[str] = []

        # 1. Target Layers
        target_layers = criteria.get("target_layers")
        if target_layers:
            layer = company.get("layer")
            if layer is None:
                missing_fields.append("Regulatory Layer (NBFC-BL/ML/UL/TL)")
            elif layer not in target_layers:
                not_satisfied.append(f"{scope_label}: Company layer '{layer}' is not in required layers {target_layers}")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity is categorized as {layer}, satisfying target layer criteria")

        # 2. Deposit Taking Status
        deposit_req = criteria.get("deposit_status")
        if deposit_req:
            is_dep = company.get("is_deposit_taking")
            if deposit_req == "DEPOSIT_TAKING_ONLY":
                if is_dep is None:
                    missing_fields.append("Deposit-taking status (is_deposit_taking)")
                elif not is_dep:
                    not_satisfied.append(f"{scope_label}: Rule applies strictly to deposit-taking NBFCs (NBFC-D); company is non-deposit")
                    return (False, missing_fields, satisfied, not_satisfied)
                else:
                    satisfied.append(f"{scope_label}: Entity accepts public deposits (NBFC-D)")
            elif deposit_req == "NON_DEPOSIT_ONLY":
                if is_dep is None:
                    missing_fields.append("Deposit-taking status (is_deposit_taking)")
                elif is_dep:
                    not_satisfied.append(f"{scope_label}: Rule applies strictly to Non-deposit taking NBFCs")
                    return (False, missing_fields, satisfied, not_satisfied)
                else:
                    satisfied.append(f"{scope_label}: Entity is Non-deposit taking (NBFC-ND)")

        # 3. Asset Size Threshold
        min_asset = criteria.get("min_asset_size_cr")
        if min_asset is not None:
            asset = company.get("asset_size_cr")
            if asset is None:
                missing_fields.append("Asset size in ₹ Cr (asset_size_cr)")
            elif asset < min_asset:
                not_satisfied.append(f"{scope_label}: Entity asset size (₹{asset} Cr) is below statutory threshold of ₹{min_asset} Cr")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity asset size (₹{asset} Cr) meets or exceeds threshold of ₹{min_asset} Cr")

        # 4. Digital Lending Requirement
        if criteria.get("requires_digital_lending") is True:
            d_lend = company.get("digital_lending_enabled")
            if d_lend is None:
                missing_fields.append("Digital lending usage (digital_lending_enabled)")
            elif not d_lend:
                not_satisfied.append(f"{scope_label}: Rule applies to digital lending operations; entity does not operate digital lending")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity operates active digital lending platforms/apps")

        # 5. LSP Reliance Requirement
        if criteria.get("requires_lsp_usage") is True:
            lsp = company.get("uses_lending_service_providers")
            if lsp is None:
                missing_fields.append("Reliance on Lending Service Providers (uses_lending_service_providers)")
            elif not lsp:
                not_satisfied.append(f"{scope_label}: Rule mandates engagement of Lending Service Providers (LSPs); entity does not use LSPs")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity partners with third-party Lending Service Providers (LSPs)")

        # 6. Relevant Products
        rel_prods = criteria.get("relevant_products")
        if rel_prods:
            offered = company.get("products_offered", [])
            if not offered:
                missing_fields.append("Products offered list (products_offered)")
            else:
                common = set(rel_prods).intersection(set(offered))
                if not common:
                    not_satisfied.append(f"{scope_label}: Entity does not offer covered products {rel_prods}")
                    return (False, missing_fields, satisfied, not_satisfied)
                else:
                    satisfied.append(f"{scope_label}: Entity offers applicable product lines: {list(common)}")

        # 7. Journey and data dimensions are supplied by the API check request.
        rel_journeys = criteria.get("relevant_journeys")
        if rel_journeys:
            journeys = company.get("journeys", [])
            if not journeys:
                missing_fields.append("Customer journeys (journeys)")
            elif not set(rel_journeys).intersection(journeys):
                not_satisfied.append(f"{scope_label}: Entity journey does not match {rel_journeys}")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity journey matches the covered journey")

        rel_data = criteria.get("relevant_data_elements")
        if rel_data:
            data_elements = company.get("data_elements", [])
            if not data_elements:
                missing_fields.append("Processed data elements (data_elements)")
            elif not set(rel_data).intersection(data_elements):
                not_satisfied.append(f"{scope_label}: Entity data elements do not match {rel_data}")
                return (False, missing_fields, satisfied, not_satisfied)
            else:
                satisfied.append(f"{scope_label}: Entity uses data covered by the obligation")

        # 8. Customer Types
        cust_types = criteria.get("customer_types")
        if cust_types:
            c_types = company.get("customer_types", [])
            if not c_types:
                missing_fields.append("Customer types list (customer_types)")
            else:
                common = set(cust_types).intersection(set(c_types))
                if not common:
                    not_satisfied.append(f"{scope_label}: Entity customer base does not match target segment {cust_types}")
                    return (False, missing_fields, satisfied, not_satisfied)
                else:
                    satisfied.append(f"{scope_label}: Entity serves relevant borrower segments: {list(common)}")

        # 9. Geographies
        geos = criteria.get("geographies")
        if geos:
            c_geos = company.get("geographies", [])
            if not c_geos:
                missing_fields.append("Geographic coverage (geographies)")
            else:
                common = set(geos).intersection(set(c_geos))
                if not common and "pan_india" not in c_geos:
                    not_satisfied.append(f"{scope_label}: Entity does not operate in target geography {geos}")
                    return (False, missing_fields, satisfied, not_satisfied)
                else:
                    satisfied.append(f"{scope_label}: Entity operates in target operational geography")

        if len(missing_fields) > 0:
            return (None, missing_fields, satisfied, not_satisfied)

        return (True, [], satisfied, not_satisfied)
