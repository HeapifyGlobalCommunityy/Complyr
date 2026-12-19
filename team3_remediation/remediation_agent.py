"""
Complyr Team 3: Enhanced Remediation Agent Implementation
Supports:
1. Scenario A: RBI Digital Lending Directions (LSP data localization & consent)
2. Scenario B: RBI Master Direction on KYC & V-CIP (Video KYC, Liveness, Spoofing, Geotagging)
Generates:
- Policy & Contract Redlines (T23)
- Internal Controls (T23)
- Jira Engineering Tickets (T24)
- Compliance QA Test Cases (T24)
- Vendor Attestation Questionnaires (T25)
- Rich Visual Dossier Generator (HTML/Word compatible with redlines)
"""

import html as html_lib
import uuid
from typing import List, Optional
from datetime import datetime, timezone

try:
    from .schemas import (
        ImpactAssessmentInput,
        RemediationPlan,
        PolicyRedline,
        ControlSpecification,
        EngineeringTicket,
        ComplianceTestCase,
        VendorQuestionnaireItem,
        RiskSeverity,
        ReviewStatus,
        SystemTarget
    )
    from .human_review import HumanReviewAgent
except ImportError:
    from schemas import (
        ImpactAssessmentInput,
        RemediationPlan,
        PolicyRedline,
        ControlSpecification,
        EngineeringTicket,
        ComplianceTestCase,
        VendorQuestionnaireItem,
        RiskSeverity,
        ReviewStatus,
        SystemTarget
    )
    from human_review import HumanReviewAgent


class RemediationAgent:
    """The Action Engine of Complyr.

    Translates verified regulatory impact gaps into structured, executable
    remediation plans ready for human sign-off and system dispatch.
    """

    def __init__(self, human_review_agent: Optional[HumanReviewAgent] = None):
        self.human_review_agent = human_review_agent or HumanReviewAgent()

    def generate_remediation_plan(self, impact: ImpactAssessmentInput) -> RemediationPlan:
        """Main entrypoint: generates the full remediation plan from an impact assessment."""
        plan_id = f"REM-{uuid.uuid4().hex[:8].upper()}"

        # 1. Synthesize Policy / Contract Redlines (Task T23)
        redlines = self._synthesize_policy_redlines(impact)

        # 2. Synthesize Control Specifications (Task T23)
        controls = self._synthesize_controls(impact)

        # 3. Synthesize Engineering Tickets (Task T24)
        tickets = self._synthesize_tickets(impact, plan_id)

        # 4. Synthesize Compliance Test Cases (Task T24)
        test_cases = self._synthesize_test_cases(impact)

        # 5. Synthesize Vendor Questionnaire Items (Task T25)
        vendor_items = self._synthesize_vendor_items(impact)

        # Build master plan
        summary = (
            f"Remediation plan addressing {impact.regulation_source} ({impact.clause_id}) "
            f"for product '{impact.impacted_product}', journey '{impact.impacted_journey}'. "
            f"Severity: {impact.risk_severity.value}."
        )

        plan = RemediationPlan(
            remediation_id=plan_id,
            impact_id=impact.impact_id,
            created_at=datetime.now(timezone.utc),
            summary=summary,
            policy_redlines=redlines,
            control_specifications=controls,
            tickets=tickets,
            test_cases=test_cases,
            vendor_items=vendor_items,
            human_review_required=True,
            review_status=ReviewStatus.DRAFT
        )

        # Route through Human Review governance (Task T26) based on Risk + Confidence
        plan = self.human_review_agent.route_for_review(
            plan=plan,
            severity=impact.risk_severity,
            confidence_score=impact.verification_confidence
        )
        return plan

    # --------------------------------------------------------------------------
    # TASK T23: POLICY REDLINES
    # --------------------------------------------------------------------------
    def _synthesize_policy_redlines(self, impact: ImpactAssessmentInput) -> List[PolicyRedline]:
        redlines = []
        text_lower = (impact.gap_description + " " + impact.regulation_source + " " + impact.clause_id).lower()

        # Check for Video KYC (V-CIP) / KYC scenarios
        if "kyc" in text_lower or "v-cip" in text_lower or "vcip" in text_lower or "liveness" in text_lower:
            redlines.append(
                PolicyRedline(
                    document_target="Customer Onboarding & Video KYC (V-CIP) Operating Procedure",
                    target_clause_ref="Section 4.3 (Live Geolocation & Spoof Prevention)",
                    current_clause_text=(
                        "Customer identity may be confirmed via automated video recording or agent interview. "
                        "Customer location is verified via customer self-declaration."
                    ),
                    proposed_clause_text=(
                        "V-CIP must be performed strictly as a live, interaction-driven session with mandatory real-time "
                        "geotagging (latitude & longitude) confirming customer physical presence inside India. "
                        "Automated liveness and anti-spoofing algorithms certified under ISO 30107-3 must execute "
                        "prior to onboarding approval."
                    ),
                    rationale=f"Mandated by {impact.regulation_source} ({impact.clause_id}) on anti-fraud V-CIP safeguards.",
                    citations=impact.citations
                )
            )

        # Check for Digital Lending / Data Storage / LSP scenarios
        if "vendor" in text_lower or "lsp" in text_lower or "contract" in text_lower or "localization" in text_lower or impact.impacted_vendor:
            redlines.append(
                PolicyRedline(
                    document_target=f"Master Services Agreement - {impact.impacted_vendor or 'LSP Partner'}",
                    target_clause_ref="Clause 7.2 (Data Protection & Sovereignty)",
                    current_clause_text=(
                        "Vendor shall store data in accordance with standard cloud practices and industry standards."
                    ),
                    proposed_clause_text=(
                        "Vendor covenants that all borrower personal data, transaction telemetry, and KYC records "
                        "shall reside solely on servers located within the territory of India, without cross-border "
                        "replication. Vendor shall provide quarterly compliance attestations and permit NBFC audit."
                    ),
                    rationale=f"Mandated by {impact.regulation_source} ({impact.clause_id}) on data localization.",
                    citations=impact.citations
                )
            )

        # Check for Consent Screen scenarios
        if "consent" in text_lower or "privacy" in text_lower:
            redlines.append(
                PolicyRedline(
                    document_target="Customer Fair Practices & Privacy Notice",
                    target_clause_ref="Section 3 (Consent Architecture)",
                    current_clause_text="Customer agrees to allow NBFC and its partners to collect necessary device and financial data.",
                    proposed_clause_text=(
                        "Customer consent for accessing device features or pulling credit information shall be explicit, "
                        "purpose-specific, revocable, and recorded with an immutable timestamp. No blanket or pre-ticked consent permitted."
                    ),
                    rationale=f"Mandated by {impact.regulation_source} ({impact.clause_id}) and DPDP principles.",
                    citations=impact.citations
                )
            )

        return redlines

    # --------------------------------------------------------------------------
    # TASK T23: INTERNAL CONTROL CHANGES
    # --------------------------------------------------------------------------
    def _synthesize_controls(self, impact: ImpactAssessmentInput) -> List[ControlSpecification]:
        controls = []
        text_lower = (impact.gap_description + " " + impact.regulation_source).lower()

        if "kyc" in text_lower or "v-cip" in text_lower or "vcip" in text_lower:
            controls.append(
                ControlSpecification(
                    control_id=f"CTRL-KYC-VCIP-02",
                    title="Automated Geotagging & Spoof Detection Verification Gateway",
                    description=(
                        "Gateway validation ensuring that V-CIP session metadata contains certified Indian coordinates "
                        "and a passing liveness confidence score (>= 0.98) prior to loan origination."
                    ),
                    control_type="PREVENTIVE",
                    frequency="PER_TRANSACTION",
                    evidence_required="Cryptographically signed V-CIP session audit log + geo-coordinate payload",
                    owner_role="Head of KYC & Fraud Prevention"
                )
            )
        else:
            controls.append(
                ControlSpecification(
                    control_id=f"CTRL-{impact.impacted_journey[:12].upper().replace(' ', '_')}-01",
                    title=f"Enforce Verification of {impact.clause_id} in {impact.impacted_journey}",
                    description=(
                        f"Automated gateway gate checking that all required regulatory pre-conditions for "
                        f"{impact.clause_id} are validated before moving loan application to disbursal."
                    ),
                    control_type="PREVENTIVE",
                    frequency="PER_TRANSACTION",
                    evidence_required="Cryptographically signed JSON payload logged in Evidence Vault",
                    owner_role="Engineering Lead - Digital Lending"
                )
            )

        return controls

    # --------------------------------------------------------------------------
    # TASK T24: JIRA ENGINEERING TICKETS
    # --------------------------------------------------------------------------
    def _synthesize_tickets(self, impact: ImpactAssessmentInput, plan_id: str) -> List[EngineeringTicket]:
        tickets = []
        text_lower = (impact.gap_description + " " + impact.regulation_source).lower()

        if "kyc" in text_lower or "v-cip" in text_lower:
            tickets.append(
                EngineeringTicket(
                    ticket_id=f"TIK-{plan_id}-KYC-01",
                    target_system=SystemTarget.JIRA,
                    project_key="KYC",
                    title="Implement Mandatory Geotagging & Spoof Detection in Mobile V-CIP SDK",
                    description=(
                        f"Regulatory Gap: {impact.gap_description}\n\n"
                        f"Regulatory Authority: {impact.regulation_source} ({impact.clause_id})\n"
                        f"Citations: {', '.join(impact.citations)}"
                    ),
                    acceptance_criteria=[
                        "Capture precise device GPS coordinates at the start of the V-CIP video stream.",
                        "Block onboarding if GPS coordinates fall outside Indian sovereign borders.",
                        "Enforce real-time facial liveness check (active + passive) using certified SDK.",
                        "Log geotag and liveness verification hash to Complyr Evidence Vault."
                    ],
                    priority=impact.risk_severity,
                    assignee_role="Lead Mobile Engineer - Identity Pod",
                    suggested_deadline=impact.compliance_deadline.isoformat() if impact.compliance_deadline else None
                )
            )
        else:
            tickets.append(
                EngineeringTicket(
                    ticket_id=f"TIK-{plan_id}-LEND-01",
                    target_system=SystemTarget.JIRA,
                    project_key="LEND",
                    title=f"Implement Regulatory Control for {impact.clause_id} in {impact.impacted_journey}",
                    description=(
                        f"Regulatory Gap Detected:\n{impact.gap_description}\n\n"
                        f"Authority Source: {impact.regulation_source}\n"
                        f"Citations: {', '.join(impact.citations)}\n"
                        f"Deadline: {impact.compliance_deadline or 'Immediate'}"
                    ),
                    acceptance_criteria=[
                        f"Verify customer journey '{impact.impacted_journey}' strictly satisfies {impact.clause_id}.",
                        "Ensure all consent logs and evidence payloads are dispatched to Complyr Evidence Vault.",
                        "Verify third-party LSP does not collect prohibited telemetry.",
                        "Integration test suite passes with 100% compliance test coverage."
                    ],
                    priority=impact.risk_severity,
                    assignee_role="Lead Backend Engineer - Onboarding Pod",
                    suggested_deadline=impact.compliance_deadline.isoformat() if impact.compliance_deadline else None
                )
            )

        return tickets

    # --------------------------------------------------------------------------
    # TASK T24: COMPLIANCE QA TEST CASES
    # --------------------------------------------------------------------------
    def _synthesize_test_cases(self, impact: ImpactAssessmentInput) -> List[ComplianceTestCase]:
        test_cases = []
        text_lower = (impact.gap_description + " " + impact.regulation_source).lower()

        if "kyc" in text_lower or "v-cip" in text_lower:
            test_cases.append(
                ComplianceTestCase(
                    test_id=f"TC-KYC-VCIP-SPOOF-01",
                    title="Verify Spoof Video & Non-India GPS Coordinate Rejection in V-CIP",
                    test_type="API_PAYLOAD_CHECK",
                    preconditions="Staging environment with mock V-CIP verification endpoint.",
                    steps=[
                        "Submit a synthetic pre-recorded video stream with zero micro-expressions.",
                        "Submit a location coordinate pointing outside India (e.g., Lat: 37.7749, Lng: -122.4194).",
                        "Call POST /v1/compliance/check for KYC journey."
                    ],
                    expected_result=(
                        "System must return HTTP 422 with status 'REJECTED', identifying spoof detection failure "
                        "and non-domestic geolocation violation. Application must not proceed."
                    )
                )
            )
        else:
            test_cases.append(
                ComplianceTestCase(
                    test_id=f"TC-{impact.impact_id[:6].upper()}-01",
                    title=f"Verify Non-Compliant Payload Rejection in {impact.impacted_journey}",
                    test_type="API_PAYLOAD_CHECK",
                    preconditions="Mock staging environment with live Complyr checking hook.",
                    steps=[
                        "Submit loan onboarding request with unverified LSP vendor.",
                        "Attempt to proceed without explicit borrower consent timestamp.",
                        "Call POST /v1/compliance/check endpoint."
                    ],
                    expected_result=(
                        "System must reject loan submission with AT_RISK or REJECTED status, "
                        "flagging missing consent evidence before proceeding to disbursal."
                    )
                )
            )

        return test_cases

    # --------------------------------------------------------------------------
    # TASK T25: VENDOR QUESTIONNAIRE ITEMS
    # --------------------------------------------------------------------------
    def _synthesize_vendor_items(self, impact: ImpactAssessmentInput) -> List[VendorQuestionnaireItem]:
        items = []
        vendor_name = impact.impacted_vendor or "Partner Vendor"
        text_lower = (impact.gap_description + " " + impact.regulation_source).lower()

        if "kyc" in text_lower or "v-cip" in text_lower:
            items.append(
                VendorQuestionnaireItem(
                    vendor_target=vendor_name,
                    requirement_topic="V-CIP Infrastructure & Anti-Spoofing Certification",
                    question_text=(
                        f"In accordance with {impact.regulation_source}, confirm that your Video-KYC SDK incorporates "
                        f"presentation attack detection (PAD) certified under ISO/IEC 30107-3 standards and logs geo-coordinates."
                    ),
                    acceptable_evidence="NIST / iBeta Level 2 PAD certification report and Indian cloud hosting attestation."
                )
            )
        elif impact.impacted_vendor:
            items.append(
                VendorQuestionnaireItem(
                    vendor_target=vendor_name,
                    requirement_topic="Data Localization & Security Attestation",
                    question_text=(
                        f"In accordance with {impact.regulation_source}, confirm that all servers, databases, "
                        f"and backups storing NBFC customer data are hosted strictly within India."
                    ),
                    acceptable_evidence="Cloud provider region certificate (e.g. AWS ap-south-1 Mumbai) and SOC 2 Type II audit."
                )
            )

        return items

    # --------------------------------------------------------------------------
    # REPORT DOSSIER GENERATOR (HTML / Word Compatible)
    # --------------------------------------------------------------------------
    def render_html_word_dossier(self, plan: RemediationPlan) -> str:
        """Renders a styled HTML/Word-compatible dossier string in memory (thread-safe)."""
        esc = lambda value: html_lib.escape(str(value or ""), quote=False)
        status_color = "#27ae60" if plan.review_status.value == "APPROVED" else "#f6b93b"
        status_text_color = "white" if plan.review_status.value == "APPROVED" else "#1a1a1a"
        created_utc = (
            plan.created_at.astimezone(timezone.utc)
            if plan.created_at.tzinfo is not None
            else plan.created_at
        )
        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Complyr Remediation Dossier - {esc(plan.remediation_id)}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; color: #1a1a1a; }}
  h1 {{ color: #0a3d62; border-bottom: 2px solid #0a3d62; padding-bottom: 10px; }}
  h2 {{ color: #1e3799; margin-top: 30px; border-left: 4px solid #1e3799; padding-left: 10px; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 4px; font-weight: bold; font-size: 12px; }}
  .badge-high {{ background-color: #eb4d4b; color: white; }}
  .card {{ border: 1px solid #dcdde1; border-radius: 6px; padding: 15px; margin-bottom: 15px; background: #f8f9fa; }}
  .redline-box {{ background: #ffffff; border-left: 4px solid #4a69bd; padding: 12px; margin: 10px 0; }}
  .deleted {{ text-decoration: line-through; color: #c0392b; background-color: #fadbd8; padding: 2px 4px; }}
  .added {{ color: #27ae60; background-color: #d4efdf; padding: 2px 4px; font-weight: bold; }}
  .hash-box {{ font-family: monospace; background: #2f3640; color: #4cd137; padding: 10px; border-radius: 4px; font-size: 13px; }}
  ul {{ line-height: 1.6; }}
</style>
</head>
<body>

<h1>Complyr Compliance Remediation Dossier</h1>
<p><strong>Plan ID:</strong> {esc(plan.remediation_id)} | <strong>Revision:</strong> {plan.revision} | <strong>Status:</strong> <span class="badge" style="background-color: {status_color}; color: {status_text_color};">{esc(plan.review_status.value)}</span> | <strong>Generated:</strong> {created_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}</p>
<p><strong>Scope:</strong> {esc(plan.summary)}</p>

<h2>1. Legal Policy & Contract Redlines</h2>
"""
        for r in plan.policy_redlines:
            html += f"""
<div class="card">
  <strong>Target:</strong> {esc(r.document_target)} &mdash; <em>{esc(r.target_clause_ref)}</em><br/>
  <div class="redline-box">
    <p><strong>Current Text:</strong><br/><span class="deleted">"{esc(r.current_clause_text)}"</span></p>
    <p><strong>Proposed Redline:</strong><br/><span class="added">"{esc(r.proposed_clause_text)}"</span></p>
  </div>
  <small><strong>Regulatory Rationale:</strong> {esc(r.rationale)} | <strong>Citations:</strong> {esc(', '.join(r.citations))}</small>
</div>
"""

        html += """
<h2>2. Internal Risk Controls</h2>
"""
        for c in plan.control_specifications:
            html += f"""
<div class="card">
  <strong>Control ID:</strong> {esc(c.control_id)} &mdash; <strong>{esc(c.title)}</strong><br/>
  <p>{esc(c.description)}</p>
  <small><strong>Type:</strong> {esc(c.control_type)} | <strong>Frequency:</strong> {esc(c.frequency)} | <strong>Owner:</strong> {esc(c.owner_role)}</small><br/>
  <small><strong>Audit Evidence:</strong> {esc(c.evidence_required)}</small>
</div>
"""

        html += """
<h2>3. Engineering & Operational Tickets</h2>
"""
        for t in plan.tickets:
            html += f"""
<div class="card">
  <strong>Ticket ID:</strong> {esc(t.ticket_id)} [<span class="badge badge-high">{esc(t.priority.value)}</span>] &mdash; <strong>{esc(t.title)}</strong><br/>
  <p><strong>Assignee Role:</strong> {esc(t.assignee_role)} | <strong>System:</strong> {esc(t.target_system.value)}</p>
  <p><strong>Acceptance Criteria:</strong></p>
  <ul>
"""
            for ac in t.acceptance_criteria:
                html += f"    <li>{esc(ac)}</li>\n"
            html += """  </ul>
</div>
"""

        html += """
<h2>4. Compliance QA Test Cases</h2>
"""
        for tc in plan.test_cases:
            html += f"""
<div class="card">
  <strong>Test ID:</strong> {esc(tc.test_id)} ({esc(tc.test_type)}) &mdash; <strong>{esc(tc.title)}</strong><br/>
  <p><strong>Preconditions:</strong> {esc(tc.preconditions)}</p>
  <p><strong>Expected Result:</strong> {esc(tc.expected_result)}</p>
</div>
"""

        html += """
<h2>5. Vendor Due Diligence & Attestation</h2>
"""
        for v in plan.vendor_items:
            html += f"""
<div class="card">
  <strong>Target Vendor:</strong> {esc(v.vendor_target)} &mdash; <strong>{esc(v.requirement_topic)}</strong><br/>
  <p><strong>Inquiry:</strong> "{esc(v.question_text)}"</p>
  <small><strong>Acceptable Proof:</strong> {esc(v.acceptable_evidence)}</small>
</div>
"""

        html += f"""
<h2>6. Governance & Cryptographic Evidence Vault</h2>
<p><strong>Mandatory Approver Roles:</strong> {esc(', '.join(plan.assigned_reviewers))}</p>
<p><strong>Evidence Vault Hash (SHA-256 Tamper-Proof):</strong></p>
<div class="hash-box">{esc(plan.audit_hash)}</div>

<h2>7. Regulatory Audit Trail: Human Decisions</h2>
<p><em>Immutable log of all human actions: Who reviewed, When they reviewed, and What they decided.</em></p>
"""
        if plan.review_decisions:
            html += """
<table style="width:100%; border-collapse: collapse; margin-top: 15px; font-size: 13px;">
  <thead>
    <tr style="background-color: #2f3640; color: white; text-align: left;">
      <th style="padding: 10px; border: 1px solid #dcdde1;">Decision ID</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Rev</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Reviewer (WHO)</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Role</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Decision (WHAT)</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Timestamp (WHEN UTC)</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Comments</th>
      <th style="padding: 10px; border: 1px solid #dcdde1;">Signature Hash</th>
    </tr>
  </thead>
  <tbody>
"""
            for d in plan.review_decisions:
                decision_badge = "#27ae60" if d.decision.value == "APPROVED" else "#e74c3c"
                ts_utc = d.timestamp.astimezone(timezone.utc) if d.timestamp.tzinfo is not None else d.timestamp
                sig_preview = (d.signature_hash or "")[:16]
                html += f"""
    <tr style="background-color: #ffffff; border-bottom: 1px solid #dcdde1;">
      <td style="padding: 8px; border: 1px solid #dcdde1; font-weight: bold;">{esc(d.decision_id)}</td>
      <td style="padding: 8px; border: 1px solid #dcdde1;">{d.revision}</td>
      <td style="padding: 8px; border: 1px solid #dcdde1;">{esc(d.reviewer_name)}</td>
      <td style="padding: 8px; border: 1px solid #dcdde1;"><code>{esc(d.reviewer_role)}</code></td>
      <td style="padding: 8px; border: 1px solid #dcdde1;"><span style="background-color:{decision_badge}; color:white; padding:3px 8px; border-radius:3px; font-weight:bold;">{esc(d.decision.value)}</span></td>
      <td style="padding: 8px; border: 1px solid #dcdde1;">{ts_utc.strftime('%Y-%m-%d %H:%M:%S')}</td>
      <td style="padding: 8px; border: 1px solid #dcdde1;">{esc(d.comments)}</td>
      <td style="padding: 8px; border: 1px solid #dcdde1; font-family: monospace; font-size: 11px; color: #2980b9;">{esc(sig_preview)}...</td>
    </tr>
"""
            html += """
  </tbody>
</table>
"""
        else:
            html += """
<div class="card" style="border-left: 4px solid #f39c12; background: #fef9e7;">
  <p><strong>Status: PENDING REVIEW</strong> &mdash; No human decisions recorded yet. Plan is awaiting mandatory sign-off from assigned executive roles.</p>
</div>
"""

        html += """
<br/><hr/>
<small><em>Generated by Complyr Operating System for Indian NBFCs. Confidential regulatory assurance artifact.</em></small>
</body>
</html>
"""
        return html

    def export_html_word_dossier(self, plan: RemediationPlan, output_path: str):
        """Generates a professional, styled dossier compatible with Word and web browsers."""
        html = self.render_html_word_dossier(plan)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html)
        return output_path
