"""Smoke test with in-memory fakes. Run from the parent dir: python -m verifier.demo"""
import asyncio
from datetime import date
from .agent import VerifierAgent
from .ports import Clause, Document
from .schemas import Citation, OutputType, VerifyRequest


class FakeCorpus:
    docs = {"MD-KYC-2025": Document("MD-KYC-2025", "active", date(2025, 6, 1)),
            "OLD-2019": Document("OLD-2019", "superseded", date(2019, 1, 1), "MD-KYC-2025")}
    clauses = {("MD-KYC-2025", "12"): Clause("12", "MD-KYC-2025",
               "The NBFC shall provide the Key Fact Statement to the borrower before disbursal of the loan.", 14,
               {"layers": ["Middle", "Upper"]})}
    async def get_document(self, d): return self.docs.get(d)
    async def get_clause(self, d, c): return self.clauses.get((d, c))


class FakeGraph:
    async def entity_exists(self, t, et, eid): return (t, eid) == ("t1", "vendor-1")


class FakeLLM:
    model_name = "fake-verifier-v0"
    async def complete_json(self, system, user):
        if "split a compliance answer" in system:
            return {"claims": [
                {"text": "KFS must be given before disbursal", "kind": "regulatory",
                 "document_id": "MD-KYC-2025", "clause_id": "12"},
                {"text": "The customer's policy does not mention KFS", "kind": "tenant_fact"}]}
        return {"status": "supported", "reason": "stated in source"}


async def main():
    agent = VerifierAgent(FakeCorpus(), FakeGraph(), FakeLLM())
    good = VerifyRequest(output_type=OutputType.check,
        content="Your policy is missing the KFS-before-disbursal requirement.",
        citations=[Citation(document_id="MD-KYC-2025", clause_id="12",
                            quote="provide the Key Fact Statement to the borrower before disbursal")],
        context={"source_text": "Loan policy section 4: disbursal steps ...",
                 "tenant_profile": {"layer": "Middle"}})
    r = await agent.verify_with_repair(good, "t1")
    print("GOOD :", r.verdict.value, r.action.value, r.confidence)

    bad = good.model_copy(update={"citations": [
        Citation(document_id="OLD-2019", clause_id="3"),
        Citation(document_id="MD-KYC-2025", clause_id="12", quote="NBFC must refund all fees within 3 days")]})
    r = await agent.verify_with_repair(bad, "t1")
    print("BAD  :", r.verdict.value, r.action.value, r.failed_checks)

    leak = good.model_copy(update={"context": {"mapped_entities": [{"type": "vendor", "id": "vendor-9"}]}})
    r = await agent.verify_with_repair(leak, "t1")
    print("LEAK :", r.verdict.value, r.action.value, r.failed_checks)

if __name__ == "__main__":
    asyncio.run(main())
