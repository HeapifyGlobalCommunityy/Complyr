"""Standalone tests. No other agents, no network, no API key.
Run from the project root:  pytest -v"""
import asyncio
import re

from verifier_agent.verifier.agent import VerifierAgent
from verifier_agent.verifier.demo import FakeCorpus, FakeGraph
from verifier_agent.verifier.schemas import (Action, Citation, ClaimStatus, OutputType, Verdict, VerifyRequest)

CLAUSE_QUOTE = "provide the Key Fact Statement to the borrower before disbursal"


class ScriptedLLM:
    """Pretends to be the verifier LLM. Claims are fed in by the test;
    entailment uses a simple rule so we can test the pipeline logic:
      - a number in the claim that is not in the source  -> contradicted
      - enough word overlap with the source              -> supported
      - otherwise                                        -> not_found"""
    model_name = "scripted-test-llm"

    def __init__(self, claims):
        self.claims = claims

    async def complete_json(self, system, user):
        if "split a compliance answer" in system:
            return {"claims": self.claims}
        claim = user.split("CLAIM:\n")[1].split("\n\nSOURCE:")[0].lower()
        source = user.split("SOURCE:\n")[1].lower()
        nums = set(re.findall(r"\d+", claim))
        if nums and not nums <= set(re.findall(r"\d+", source)):
            return {"status": "contradicted", "reason": "number differs from source"}
        words = {w for w in re.findall(r"[a-z]+", claim) if len(w) > 3}
        overlap = len(words & set(re.findall(r"[a-z]+", source))) / max(len(words), 1)
        return {"status": "supported" if overlap >= 0.5 else "not_found", "reason": f"overlap={overlap:.2f}"}


def run(coro):
    return asyncio.run(coro)


def make_agent(claims=()):
    return VerifierAgent(FakeCorpus(), FakeGraph(), ScriptedLLM(list(claims)))


def req(cites, ctx=None, otype=OutputType.check):
    return VerifyRequest(output_type=otype, content="answer", citations=cites, context=ctx or {})


GOOD = Citation(document_id="MD-KYC-2025", clause_id="12", quote=CLAUSE_QUOTE)
GOOD_CLAIM = {"text": "Key Fact Statement must be provided before disbursal", "kind": "regulatory",
              "document_id": "MD-KYC-2025", "clause_id": "12"}


# ---------- Layer 1: deterministic ----------
def test_good_citation_passes():
    r = run(make_agent([GOOD_CLAIM]).verify(req([GOOD], {"tenant_profile": {"layer": "Middle"}}), "t1"))
    assert r.verdict == Verdict.verified and r.action == Action.pass_


def test_fabricated_document_fails():
    r = run(make_agent().verify(req([Citation(document_id="FAKE-1", clause_id="1")]), "t1"))
    assert r.verdict == Verdict.failed and any("DOC_NOT_FOUND" in f for f in r.failed_checks)


def test_fabricated_clause_fails():
    r = run(make_agent().verify(req([Citation(document_id="MD-KYC-2025", clause_id="99")]), "t1"))
    assert any("CLAUSE_NOT_FOUND" in f for f in r.failed_checks)


def test_superseded_document_fails():
    r = run(make_agent().verify(req([Citation(document_id="OLD-2019", clause_id="3")]), "t1"))
    assert any("SUPERSEDED" in f for f in r.failed_checks)


def test_misquote_fails():
    c = Citation(document_id="MD-KYC-2025", clause_id="12", quote="NBFC must refund all fees within 3 days")
    r = run(make_agent().verify(req([c]), "t1"))
    assert any("QUOTE_MISMATCH" in f for f in r.failed_checks)


def test_small_misquote_tolerated_but_big_one_not():
    near = Citation(document_id="MD-KYC-2025", clause_id="12", quote="provide the Key Fact Statement to borrower before disbursal")
    r = run(make_agent([GOOD_CLAIM]).verify(req([near]), "t1"))
    assert not any("QUOTE_MISMATCH" in f for f in r.failed_checks)


def test_wrong_nbfc_layer_fails():
    r = run(make_agent().verify(req([GOOD], {"tenant_profile": {"layer": "Base"}}), "t1"))
    assert any("NOT_APPLICABLE_LAYER" in f for f in r.failed_checks)


def test_cross_tenant_entity_fails():
    r = run(make_agent().verify(req([], {"mapped_entities": [{"type": "vendor", "id": "vendor-9"}]}), "t1"))
    assert r.verdict == Verdict.failed and any("ENTITY_NOT_IN_TENANT" in f for f in r.failed_checks)


def test_own_tenant_entity_ok():
    r = run(make_agent().verify(req([], {"mapped_entities": [{"type": "vendor", "id": "vendor-1"}]}), "t1"))
    assert not any("ENTITY_NOT_IN_TENANT" in f for f in r.failed_checks)


def test_evidence_hash_mismatch_and_missing_signoff():
    ctx = {"artefacts": [{"id": "a1", "sha256": "aaa", "stored_sha256": "bbb"}]}
    r = run(make_agent().verify(req([], ctx, OutputType.evidence), "t1"))
    assert any("HASH_MISMATCH" in f for f in r.failed_checks)
    assert "MISSING_SIGNOFF" in r.failed_checks


# ---------- Layer 2-3: claims ----------
def test_wrong_number_claim_is_contradicted():
    bad = {**GOOD_CLAIM, "text": "KFS must be provided 30 days before disbursal"}
    r = run(make_agent([bad]).verify(req([GOOD]), "t1"))
    assert r.claim_results[0].status == ClaimStatus.contradicted
    assert r.verdict == Verdict.failed


def test_uncited_regulatory_claim_is_not_found():
    claim = {"text": "Lenders must publish rates monthly", "kind": "regulatory"}
    r = run(make_agent([claim]).verify(req([GOOD]), "t1"))
    assert r.claim_results[0].status == ClaimStatus.not_found


def test_tenant_fact_checked_against_user_text():
    claim = {"text": "The policy covers disbursal steps", "kind": "tenant_fact"}
    ctx = {"source_text": "Loan policy section 4: disbursal steps and approvals"}
    r = run(make_agent([claim]).verify(req([GOOD], ctx), "t1"))
    assert r.claim_results[0].status == ClaimStatus.supported


def test_strict_type_rejects_unsupported_claim():
    claim = {"text": "Something the clause never says about auditors", "kind": "regulatory",
             "document_id": "MD-KYC-2025", "clause_id": "12"}
    r = run(make_agent([claim]).verify(req([GOOD], otype=OutputType.change), "t1"))
    assert r.verdict == Verdict.failed


# ---------- Repair loop ----------
def test_repair_loop_fixes_bad_answer():
    agent = make_agent([GOOD_CLAIM])
    calls = {"n": 0}

    async def regenerate(old_req, result):
        calls["n"] += 1
        return old_req.model_copy(update={"citations": [GOOD]})     # generator "fixes" the citation

    bad = req([Citation(document_id="MD-KYC-2025", clause_id="99")])
    r = run(agent.verify_with_repair(bad, "t1", regenerate))
    assert r.verdict == Verdict.verified and r.attempts == 2 and calls["n"] == 1


def test_never_ships_unverified_after_retries():
    agent = make_agent()

    async def useless(old_req, result):
        return old_req                                              # generator can't fix it

    bad = req([Citation(document_id="FAKE", clause_id="1")])
    r = run(agent.verify_with_repair(bad, "t1", useless))
    assert r.action == Action.block and r.attempts == 3             # 1 try + 2 retries


# ---------- Brief-driven rules ----------
from verifier_agent.verifier.deterministic import parse_ref

UNSUPPORTED_CLAIM = {"text": "Something the clause never says about auditors", "kind": "regulatory",
                     "document_id": "MD-KYC-2025", "clause_id": "12"}


def test_unsupported_claim_blocks_even_for_check_type():
    r = run(make_agent([GOOD_CLAIM, UNSUPPORTED_CLAIM]).verify(req([GOOD]), "t1"))
    assert r.verdict == Verdict.failed and any(f.startswith("UNSUPPORTED") for f in r.failed_checks)


def test_citation_coverage_is_computed():
    r = run(make_agent([GOOD_CLAIM, UNSUPPORTED_CLAIM]).verify(req([GOOD]), "t1"))
    assert r.citation_coverage == 0.5


def test_no_citations_cannot_be_verified():
    r = run(make_agent([GOOD_CLAIM]).verify(req([]), "t1"))
    assert r.verdict != Verdict.verified


def test_rbi_approved_claim_is_forbidden():
    bad = VerifyRequest(output_type=OutputType.explain, content="This practice is RBI approved.", citations=[GOOD])
    r = run(make_agent([GOOD_CLAIM]).verify(bad, "t1"))
    assert any("FORBIDDEN_CLAIM" in f for f in r.failed_checks)


def test_zero_hallucination_claim_is_forbidden():
    bad = VerifyRequest(output_type=OutputType.explain, content="We guarantee zero hallucinations.", citations=[GOOD])
    r = run(make_agent([GOOD_CLAIM]).verify(bad, "t1"))
    assert any("FORBIDDEN_CLAIM" in f for f in r.failed_checks)


def test_small_peer_cohort_fails():
    r = run(make_agent([GOOD_CLAIM]).verify(req([GOOD], {"market_practice": {"cohort_size": 4}}), "t1"))
    assert any("COHORT_TOO_SMALL" in f for f in r.failed_checks)


def test_high_risk_routes_to_human_until_approved():
    ctx = {"risk_level": "high", "tenant_profile": {"layer": "Middle"}}
    r = run(make_agent([GOOD_CLAIM]).verify(req([GOOD], ctx), "t1"))
    assert r.verdict == Verdict.needs_human and r.human_review_required
    r = run(make_agent([GOOD_CLAIM]).verify(req([GOOD], {**ctx, "approved_by": "cro@nbfc.in"}), "t1"))
    assert r.verdict == Verdict.verified


def test_result_is_timestamped_and_hashed():
    r = run(make_agent([GOOD_CLAIM]).verify_with_repair(req([GOOD]), "t1"))
    assert r.created_at and len(r.sha256) == 64


def test_parse_ref():
    c = parse_ref("rbi:12957#clause-2")
    assert (c.document_id, c.clause_id) == ("rbi:12957", "clause-2")
