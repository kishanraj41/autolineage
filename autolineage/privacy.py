"""Redact literal data values from recorded parameters before they reach baselines."""

from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional, Sequence

# Keys that usually hold user data literals — always redacted when present.
_LITERAL_KEYS = frozenset({
    "value", "expr", "to_replace", "func", "labels", "lower", "upper",
    "query", "mapping",
})


def redact_enabled() -> bool:
    """True unless ``AUTOLINEAGE_REDACT=0`` (or false/no/off)."""
    return os.environ.get("AUTOLINEAGE_REDACT", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def source_text_enabled() -> bool:
    """True when ``AUTOLINEAGE_SOURCE_TEXT=1`` (or true/yes/on)."""
    return os.environ.get("AUTOLINEAGE_SOURCE_TEXT", "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def redact_value(value: Any, *, key: Optional[str] = None) -> Any:
    """Replace data literals; leave structure and estimator config alone.

    Literal keys (``value``, ``expr``, ``to_replace``, ``func``, …) become
    length placeholders. Other keys keep column names, dtypes, numbers, and
    nested config dicts such as ``best_params``.
    """
    if value is None or isinstance(value, bool):
        return value
    if key in _LITERAL_KEYS:
        return _placeholder(value)
    if isinstance(value, dict):
        return {k: redact_value(v, key=k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_as_jsonable(item) for item in value]
    if isinstance(value, (str, int, float)):
        return value
    return _placeholder(value)


def redact_params(params: Mapping[str, Any]) -> Dict[str, Any]:
    if not redact_enabled():
        return dict(params)
    return {k: redact_value(v, key=k) for k, v in params.items()}


def _placeholder(value: Any) -> str:
    if isinstance(value, str):
        return f"<redacted str len={len(value)}>"
    if isinstance(value, (list, tuple)):
        return f"<redacted list len={len(value)}>"
    if isinstance(value, dict):
        return f"<redacted dict len={len(value)}>"
    text = str(value)
    return f"<redacted str len={len(text)}>"


def _as_jsonable(item: Any) -> Any:
    if item is None or isinstance(item, (bool, int, float, str)):
        return item
    if isinstance(item, dict):
        return {k: redact_value(v, key=k) for k, v in item.items()}
    if isinstance(item, (list, tuple)):
        return [_as_jsonable(x) for x in item]
    return _placeholder(item)
