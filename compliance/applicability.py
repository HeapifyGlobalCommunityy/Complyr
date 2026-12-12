from __future__ import annotations

from regulatory.models import Obligation, RegulationStatus


def select_applicable_obligations(obligations: list[Obligation], request, active_regulations: set[str]) -> list[Obligation]:
    """Deterministic selector. Empty obligation dimensions mean unknown, not a match signal."""
    selected = []
    for item in obligations:
        if not item.scope_confirmed or item.regulation_id not in active_regulations:
            continue
        if item.products and request.product not in item.products:
            continue
        if item.journeys and request.journey not in item.journeys:
            continue
        if item.data_elements and not set(item.data_elements).intersection(request.data_elements):
            continue
        if item.customer_types and request.customer_type not in item.customer_types:
            continue
        if item.nbfc_layers and request.nbfc_layer not in item.nbfc_layers:
            continue
        if item.outsourcing_relevant and not request.vendor:
            continue
        selected.append(item)
    return selected
