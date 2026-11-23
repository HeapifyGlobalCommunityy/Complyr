from __future__ import annotations
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .agent import VerifierAgent
from .deterministic import verify_citation
from .llm_checks import decompose, entail_claims
from .schemas import Citation, CitationResult, ClaimResult, VerificationResult, VerifyRequest

router = APIRouter(prefix="/v1", tags=["verifier"])


# Wire these in app startup: app.state.verifier = VerifierAgent(...)
def get_agent(request: Request) -> VerifierAgent:
    return request.app.state.verifier


def get_tenant_id(request: Request) -> str:
    return request.state.tenant_id          # set by your auth/tenancy middleware


@router.post("/verify", response_model=VerificationResult)
async def verify(body: VerifyRequest, tenant_id: str = Depends(get_tenant_id),
                 agent: VerifierAgent = Depends(get_agent)):
    """Full pipeline: deterministic checks, claim entailment, verdict."""
    return await agent.verify_with_repair(body, tenant_id)       # no generator -> no repair, only block/escalate


class CitationsBody(BaseModel):
    citations: list[Citation]


@router.post("/verify/citations", response_model=list[CitationResult])
async def verify_citations(body: CitationsBody, agent: VerifierAgent = Depends(get_agent)):
    """Fast, deterministic, no LLM."""
    return [await verify_citation(c, agent.corpus) for c in body.citations]


class ClaimsBody(BaseModel):
    text: str
    citations: list[Citation] = []
    source_text: str = ""


@router.post("/verify/claims", response_model=list[ClaimResult])
async def verify_claims(body: ClaimsBody, agent: VerifierAgent = Depends(get_agent)):
    claims = await decompose(agent.llm, body.text, body.citations)
    return await entail_claims(agent.llm, agent.corpus, claims, body.source_text)


@router.get("/verifications/{verification_id}")
async def get_verification(verification_id: str, tenant_id: str = Depends(get_tenant_id),
                           agent: VerifierAgent = Depends(get_agent)):
    if not agent.store:
        raise HTTPException(501, "No verification store configured")
    rec = await agent.store.get(tenant_id, verification_id)
    if rec is None:
        raise HTTPException(404, "Not found")
    return rec
