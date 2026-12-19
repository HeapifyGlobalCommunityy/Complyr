"""Typed, single-API-key Python SDK client for Complyr.

Exposes the 8 core platform capabilities over ``Authorization: Bearer <key>``:
``watch``, ``check``, ``explain``, ``map``, ``remediate``, ``evidence``,
``kyc``, and ``vendor``.
"""
from __future__ import annotations

from typing import Any

import httpx


class ComplyrAPIError(RuntimeError):
    """Raised when the Complyr API returns a non-2xx HTTP status."""

    def __init__(self, status_code: int, message: str, payload: Any = None) -> None:
        super().__init__(f"Complyr API error {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.payload = payload


class _BaseSubClient:
    def __init__(self, client: "ComplyrClient") -> None:
        self._c = client


class KYCClient(_BaseSubClient):
    """KYC / V-CIP / AML / Sanctions operations (``/v1/kyc/*``)."""

    def check_vcip(self, payload: dict[str, Any]) -> Any:
        return self._c._request("POST", "/v1/kyc/vcip/check", json=payload)

    def periodic_review(self, payload: dict[str, Any]) -> Any:
        return self._c._request("POST", "/v1/kyc/periodic-review", json=payload)

    def aml_scenarios(self) -> Any:
        return self._c._request("GET", "/v1/kyc/aml/scenarios")

    def screen_sanctions(self, payload: dict[str, Any]) -> Any:
        return self._c._request("POST", "/v1/kyc/sanctions/screen", json=payload)

    def check_drift(self, payload: dict[str, Any]) -> Any:
        return self._c._request("POST", "/v1/kyc/drift/check", json=payload)

    def create_case_file(self, payload: dict[str, Any]) -> Any:
        return self._c._request("POST", "/v1/kyc/case-files", json=payload)


class VendorClient(_BaseSubClient):
    """Continuous vendor risk operations (``/v1/vendors/*``)."""

    def list(self) -> Any:
        return self._c._request("GET", "/v1/vendors")

    def alerts(self) -> Any:
        return self._c._request("GET", "/v1/vendors/alerts")

    def risk(self, vendor_id: str) -> Any:
        return self._c._request("GET", f"/v1/vendors/{vendor_id}/risk")


class ComplyrClient:
    """Unified single-API-key client for the Complyr REST API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("base_url must be a non-empty URL")
        if not api_key or not api_key.strip():
            raise ValueError("api_key must be a non-empty string")
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            headers={
                "Authorization": f"Bearer {api_key.strip()}",
                "Accept": "application/json",
            },
        )
        self.kyc_api = KYCClient(self)
        self.vendor_api = VendorClient(self)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ComplyrClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._http.request(method, path, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        if resp.status_code >= 400:
            detail = body
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    detail = err.get("message") or body
                else:
                    detail = body.get("detail") or body
            raise ComplyrAPIError(resp.status_code, str(detail), payload=body)
        return body

    # --- 8 unified methods ---

    def watch(self) -> Any:
        """Trigger a regulatory watch / crawl cycle."""
        return self._request("POST", "/crawl")

    def sources(self) -> Any:
        """List configured regulatory corpus sources."""
        return self._request("GET", "/v1/regulations/sources")

    def check(self, payload: dict[str, Any]) -> Any:
        """Run an applicability check against the regulatory corpus."""
        return self._request("POST", "/v1/compliance/check", json=payload)

    def explain(self, payload: dict[str, Any]) -> Any:
        """Run dual-rail privacy-preserving RAG reasoning with citations."""
        return self._request("POST", "/v1/prag/reason", json=payload)

    def map(self, obligation_id: str) -> Any:
        """Fetch the canonical obligation-to-control-to-risk chain."""
        return self._request("GET", f"/v1/graph/obligations/{obligation_id}/chain")

    def remediate(self, payload: dict[str, Any]) -> Any:
        """Create a remediation plan for human review."""
        return self._request("POST", "/v1/compliance/remediate", json=payload)

    def approve_remediation(self, plan_id: str, payload: dict[str, Any]) -> Any:
        """Approve or reject a remediation plan (human-in-the-loop gate)."""
        return self._request("POST", f"/v1/compliance/remediate/{plan_id}/approve", json=payload)

    def evidence(self, payload: dict[str, Any]) -> Any:
        """Generate a hash-verified regulator/board evidence bundle."""
        return self._request("POST", "/v1/exports", json=payload)

    def verify_evidence(self, export_id: str) -> Any:
        """Verify the SHA-256 integrity of an exported evidence bundle."""
        return self._request("GET", f"/v1/exports/{export_id}/verify")

    def kyc(self) -> KYCClient:
        """Return the KYC / V-CIP / AML sub-client."""
        return self.kyc_api

    def vendor(self) -> VendorClient:
        """Return the Continuous Vendor Risk sub-client."""
        return self.vendor_api
