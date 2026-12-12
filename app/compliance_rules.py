"""Canonical compliance vocabulary shared across agents.

RBI Scale Based Regulation layers are written two ways in this codebase: the API/spec
style ("middle_layer") and the RBI style used by NBFC profiles ("NBFC-ML"). Both are
accepted on input and normalised to one canonical value so layer comparisons never
silently fail on spelling.
"""
from enum import Enum


class NBFCLayer(str, Enum):
    BASE = "NBFC-BL"
    MIDDLE = "NBFC-ML"
    UPPER = "NBFC-UL"
    TOP = "NBFC-TL"


_LAYER_ALIASES = {
    "nbfc-bl": NBFCLayer.BASE, "base_layer": NBFCLayer.BASE,
    "nbfc-ml": NBFCLayer.MIDDLE, "middle_layer": NBFCLayer.MIDDLE,
    "nbfc-ul": NBFCLayer.UPPER, "upper_layer": NBFCLayer.UPPER,
    "nbfc-tl": NBFCLayer.TOP, "top_layer": NBFCLayer.TOP,
}


def normalize_layer(value: "str | NBFCLayer") -> NBFCLayer:
    """Map any accepted spelling to NBFCLayer; raise ValueError for anything else."""
    if isinstance(value, NBFCLayer):
        return value
    layer = _LAYER_ALIASES.get(str(value).strip().lower())
    if layer is None:
        raise ValueError(f"Unknown NBFC layer '{value}'. Expected one of {sorted(_LAYER_ALIASES)}")
    return layer
