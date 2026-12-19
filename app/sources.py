"""Expanded regulatory source registry (RBI, PMLA/FIU-IND, DPDP/MeitY, FATF, MCA, SEBI).

Legal note: Verify authoritative status, effective dates, and website crawl terms
for every external source with compliance counsel before enabling automated polling.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SourceType = Literal["rss", "listing"]
DocumentKind = Literal[
    "direction",
    "notification",
    "circular",
    "faq",
    "draft",
    "press_release",
    "guidance",
    "rule",
]


@dataclass(frozen=True)
class RegulatorySource:
    name: str
    authority: str
    document_kind: DocumentKind
    url: str
    source_type: SourceType
    allowed_domains: tuple[str, ...]
    is_draft: bool = False
    enabled: bool = True
    notes: str = ""


REGULATORY_SOURCES: tuple[RegulatorySource, ...] = (
    # ── Core RBI sources (enabled by default) ──────────────────────────────────
    RegulatorySource(
        name="rbi_notifications_rss",
        authority="RBI",
        document_kind="notification",
        url="https://rbi.org.in/notifications_rss.xml",
        source_type="rss",
        allowed_domains=("rbi.org.in",),
        enabled=True,
    ),
    RegulatorySource(
        name="rbi_notifications",
        authority="RBI",
        document_kind="notification",
        url="https://rbi.org.in/scripts/NotificationUser.aspx",
        source_type="listing",
        allowed_domains=("rbi.org.in",),
        enabled=True,
    ),
    RegulatorySource(
        name="rbi_master_directions",
        authority="RBI",
        document_kind="direction",
        url="https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
        source_type="listing",
        allowed_domains=("rbi.org.in",),
        enabled=True,
    ),
    RegulatorySource(
        name="rbi_nbfc_notifications",
        authority="RBI",
        document_kind="notification",
        url="https://rbi.org.in/scripts/BS_ViewNBFCNotification.aspx",
        source_type="listing",
        allowed_domains=("rbi.org.in",),
        enabled=True,
    ),
    # ── Extended RBI sources (FAQs, drafts, press releases) ────────────────────
    RegulatorySource(
        name="rbi_faqs",
        authority="RBI",
        document_kind="faq",
        url="https://rbi.org.in/scripts/FAQDisplay.aspx",
        source_type="listing",
        allowed_domains=("rbi.org.in",),
        enabled=False,
        notes="FAQs clarify interpretation; verify binding weight with compliance counsel.",
    ),
    RegulatorySource(
        name="rbi_draft_directions",
        authority="RBI",
        document_kind="draft",
        url="https://rbi.org.in/scripts/DraftNotificationsGuildelines.aspx",
        source_type="listing",
        allowed_domains=("rbi.org.in",),
        is_draft=True,
        enabled=False,
        notes="Draft/consultation papers are not finalized law; always route to legal review.",
    ),
    RegulatorySource(
        name="rbi_press_releases",
        authority="RBI",
        document_kind="press_release",
        url="https://rbi.org.in/pressreleases_rss.xml",
        source_type="rss",
        allowed_domains=("rbi.org.in",),
        enabled=False,
        notes="Early-warning signal only; cross-check against formal notifications.",
    ),
    # ── Cross-regulator Indian & international sources (opt-in) ────────────────
    RegulatorySource(
        name="pmla_fiu_ind",
        authority="FIU-IND",
        document_kind="rule",
        url="https://fiuindia.gov.in/",
        source_type="listing",
        allowed_domains=("fiuindia.gov.in",),
        enabled=False,
        notes="Verify PMLA reporting thresholds & FIU-IND terms with compliance counsel.",
    ),
    RegulatorySource(
        name="dpdp_meity",
        authority="MEITY",
        document_kind="guidance",
        url="https://www.meity.gov.in/data-protection-framework",
        source_type="listing",
        allowed_domains=("meity.gov.in",),
        enabled=False,
        notes="Verify DPDP Act 2023 rules & effective dates with compliance counsel.",
    ),
    RegulatorySource(
        name="fatf_updates",
        authority="FATF",
        document_kind="guidance",
        url="https://www.fatf-gafi.org/en/publications.html",
        source_type="listing",
        allowed_domains=("fatf-gafi.org",),
        enabled=False,
        notes="International AML/CFT guidance; confirm domestic transposition with counsel.",
    ),
    RegulatorySource(
        name="mca_notifications",
        authority="MCA",
        document_kind="notification",
        url="https://www.mca.gov.in/content/mca/global/en/acts-rules/ebooks/notifications.html",
        source_type="listing",
        allowed_domains=("mca.gov.in",),
        enabled=False,
        notes="Verify applicable Companies Act/NBFC provisions with compliance counsel.",
    ),
    RegulatorySource(
        name="sebi_circulars",
        authority="SEBI",
        document_kind="circular",
        url="https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=1&ssid=7&smid=0",
        source_type="listing",
        allowed_domains=("sebi.gov.in",),
        enabled=False,
        notes="Relevant for listed NBFCs / NCD issuers; verify scope with compliance counsel.",
    ),
)


def get_enabled_sources() -> list[RegulatorySource]:
    return [src for src in REGULATORY_SOURCES if src.enabled]


def get_source_by_name(name: str) -> RegulatorySource | None:
    for src in REGULATORY_SOURCES:
        if src.name == name:
            return src
    return None


def classify_document_kind(title: str, url: str = "", default_kind: DocumentKind = "notification") -> tuple[DocumentKind, bool]:
    """Infer document kind and ``is_draft`` flag from title/URL metadata."""
    haystack = f"{title} {url}".lower()
    if any(term in haystack for term in ("draft ", "consultation paper", "discussion paper", "comments invited")):
        return "draft", True
    if any(term in haystack for term in ("frequently asked question", "faq", "faqs")):
        return "faq", False
    if "press release" in haystack:
        return "press_release", False
    if "master direction" in haystack:
        return "direction", False
    if "circular" in haystack:
        return "circular", False
    if "guidance" in haystack or "guideline" in haystack:
        return "guidance", False
    return default_kind, default_kind == "draft"
