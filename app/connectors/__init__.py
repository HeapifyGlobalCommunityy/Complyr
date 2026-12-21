"""Native Lending Connectors (§8.5): catalog, validation & safe adapter contracts."""

from .registry import CONNECTOR_CATALOG, ConnectorSpec, ConnectorRegistration, validate_connector_registration

__all__ = ["CONNECTOR_CATALOG", "ConnectorSpec", "ConnectorRegistration", "validate_connector_registration"]
