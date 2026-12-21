"""Shared API-key authentication and scope enforcement for FastAPI apps."""

import os

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.auth import authenticate_api_key
from app.authorization import required_scope_for_request
from app.db import SessionLocal


def api_docs_enabled() -> bool:
    """Expose interactive API docs only in an explicitly selected dev environment."""
    return os.getenv("COMPLYR_ENV", "production").strip().lower() in {"dev", "development", "local"}


async def authenticate_scoped_request(request: Request, call_next):
    public_paths = {"/health", "/console"}
    if os.getenv("METRICS_PUBLIC", "false").strip().lower() == "true":
        public_paths.add("/metrics")
    if api_docs_enabled():
        public_paths.update({"/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"})
    if request.url.path in public_paths or request.method == "OPTIONS":
        return await call_next(request)

    authorization = request.headers.get("Authorization", "")
    scheme, _, raw_key = authorization.partition(" ")
    raw_key = raw_key.strip()
    if scheme.lower() != "bearer" or not raw_key:
        return JSONResponse(
            {"detail": "A valid Complyr API key is required"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        with SessionLocal() as session:
            principal = authenticate_api_key(session, raw_key)
    except SQLAlchemyError:
        return JSONResponse(
            {"detail": "Authentication database is unavailable"},
            status_code=503,
        )
    if principal is None:
        return JSONResponse(
            {"detail": "Invalid, expired, or revoked API key"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    required_scope = required_scope_for_request(request.url.path, request.method)
    if required_scope is None:
        return JSONResponse(
            {"detail": "No authorization scope is configured for this endpoint"},
            status_code=403,
        )
    if required_scope and required_scope not in principal.scopes:
        return JSONResponse(
            {"detail": f"API key lacks required scope: {required_scope}"},
            status_code=403,
        )

    request.state.tenant_id = principal.tenant_id
    request.state.applicability_company_id = principal.applicability_company_id
    request.state.api_key_id = principal.key_id
    request.state.permission = principal.permission
    request.state.scopes = principal.scopes
    return await call_next(request)
