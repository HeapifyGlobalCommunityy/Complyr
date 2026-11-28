"""Run the verifier as an API with fakes:  uvicorn main:app --reload  ->  http://localhost:8000/docs"""
from fastapi import FastAPI, Request
from verifier.agent import VerifierAgent
from verifier.demo import FakeCorpus, FakeGraph
from verifier.router import router
from tests.test_verifier import ScriptedLLM

app = FastAPI(title="Complyr Verifier (local test)")
app.state.verifier = VerifierAgent(FakeCorpus(), FakeGraph(), ScriptedLLM([
    {"text": "Key Fact Statement must be provided before disbursal", "kind": "regulatory",
     "document_id": "MD-KYC-2025", "clause_id": "12"}]))


@app.middleware("http")
async def fake_tenancy(request: Request, call_next):
    request.state.tenant_id = request.headers.get("X-Tenant-ID", "t1")   # replace with real auth later
    return await call_next(request)


app.include_router(router)
