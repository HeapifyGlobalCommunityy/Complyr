"""FastAPI router for Native Lending Connectors (/v1/connectors)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .registry import CONNECTOR_CATALOG, ConnectorRegistration, validate_connector_registration

router = APIRouter(prefix="/v1/connectors", tags=["Native Lending Connectors"])


@router.get("")
def list_connectors():
    return {"connectors": [spec.model_dump() for spec in CONNECTOR_CATALOG.values()]}


@router.post("/validate")
def validate_connector(payload: ConnectorRegistration):
    try:
        spec = validate_connector_registration(payload)
        return {"valid": True, "connector": spec.model_dump()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
