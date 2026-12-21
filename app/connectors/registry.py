"""Unified catalog and security-validated registration for native lending connectors."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.security import validate_source_url

ConnectorCategory = Literal["storage", "tabular", "lending_core", "kyc_bureau", "ticketing", "warehouse"]


class ConnectorSpec(BaseModel):
    connector_id: str
    display_name: str
    category: ConnectorCategory
    allowed_domains: tuple[str, ...]
    supports_read: bool = True
    supports_write: bool = False
    india_residency_supported: bool = True


CONNECTOR_CATALOG: dict[str, ConnectorSpec] = {
    # Docs & Storage
    "sharepoint": ConnectorSpec(connector_id="sharepoint", display_name="Microsoft SharePoint", category="storage", allowed_domains=("sharepoint.com", "graph.microsoft.com")),
    "google_drive": ConnectorSpec(connector_id="google_drive", display_name="Google Drive", category="storage", allowed_domains=("googleapis.com",)),
    "aws_s3": ConnectorSpec(connector_id="aws_s3", display_name="Amazon S3", category="storage", allowed_domains=("amazonaws.com",), supports_write=True),
    "azure_blob": ConnectorSpec(connector_id="azure_blob", display_name="Azure Blob Storage", category="storage", allowed_domains=("blob.core.windows.net",), supports_write=True),
    # Tabular / Intake
    "excel_csv": ConnectorSpec(connector_id="excel_csv", display_name="Excel / CSV Upload", category="tabular", allowed_domains=()),
    # Core Lending (LOS/LMS/CRM)
    "finnone": ConnectorSpec(connector_id="finnone", display_name="Nucleus FinnOne", category="lending_core", allowed_domains=("nucleussoftware.com",)),
    "lentra": ConnectorSpec(connector_id="lentra", display_name="Lentra LOS/LMS", category="lending_core", allowed_domains=("lentra.ai",)),
    "salesforce_fsc": ConnectorSpec(connector_id="salesforce_fsc", display_name="Salesforce Financial Services Cloud", category="lending_core", allowed_domains=("salesforce.com", "force.com")),
    # KYC / Bureau
    "karza": ConnectorSpec(connector_id="karza", display_name="Karza", category="kyc_bureau", allowed_domains=("karza.in",)),
    "signzy": ConnectorSpec(connector_id="signzy", display_name="Signzy", category="kyc_bureau", allowed_domains=("signzy.app", "signzy.tech")),
    "perfios": ConnectorSpec(connector_id="perfios", display_name="Perfios", category="kyc_bureau", allowed_domains=("perfios.com",)),
    "idfy": ConnectorSpec(connector_id="idfy", display_name="IDfy", category="kyc_bureau", allowed_domains=("idfy.com",)),
    # Ticketing
    "jira": ConnectorSpec(connector_id="jira", display_name="Atlassian Jira", category="ticketing", allowed_domains=("atlassian.net",), supports_write=True),
    "servicenow": ConnectorSpec(connector_id="servicenow", display_name="ServiceNow", category="ticketing", allowed_domains=("service-now.com",), supports_write=True),
    "zendesk": ConnectorSpec(connector_id="zendesk", display_name="Zendesk", category="ticketing", allowed_domains=("zendesk.com",), supports_write=True),
    # Data Warehouses
    "databricks": ConnectorSpec(connector_id="databricks", display_name="Databricks", category="warehouse", allowed_domains=("azuredatabricks.net", "cloud.databricks.com")),
    "snowflake": ConnectorSpec(connector_id="snowflake", display_name="Snowflake", category="warehouse", allowed_domains=("snowflakecomputing.com",)),
    "bigquery": ConnectorSpec(connector_id="bigquery", display_name="Google BigQuery", category="warehouse", allowed_domains=("googleapis.com",)),
}


class ConnectorRegistration(BaseModel):
    connector_id: str
    endpoint_url: str | None = None
    region: str = Field(default="ap-south-1", min_length=2, max_length=32)
    secret_ref: str = Field(..., min_length=3, max_length=128, description="Vault/Secrets Manager reference (never raw key)")
    enabled: bool = True


def validate_connector_registration(reg: ConnectorRegistration) -> ConnectorSpec:
    spec = CONNECTOR_CATALOG.get(reg.connector_id)
    if spec is None:
        raise ValueError(f"Unknown connector '{reg.connector_id}'")
    if spec.allowed_domains:
        if not reg.endpoint_url:
            raise ValueError(f"Connector '{reg.connector_id}' requires an HTTPS endpoint_url")
        validate_source_url(reg.endpoint_url, allowed_domains=spec.allowed_domains, resolve_dns=False)
    # Never allow raw secrets pasted directly into secret_ref.
    if reg.secret_ref.startswith(("sk-", "ck_", "xoxb-", "AIza", "AKIA")):
        raise ValueError("Pass a Secrets Manager/Vault reference name in secret_ref, never a raw credential.")
    return spec
