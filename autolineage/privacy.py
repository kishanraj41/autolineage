"""Redact literal data values from recorded parameters before they reach baselines."""

from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Sequence

# Keys whose values name columns, axes, or operation shape — kept when redacting.
_STRUCTURE_KEYS = frozenset({
    "axis", "how", "subset", "dtype", "column", "columns", "by", "keys",
    "agg", "errors", "inplace", "keep", "drop", "n", "frac", "method",
    "new_columns", "id_vars", "value_vars", "index", "values", "n_inputs",
    "score_value", "random_state", "test_size", "train_size",
})

# Keys that usually hold user data literals — always redacted when present.
_LITERAL_KEYS = frozenset({
    "value", "expr", "to_replace", "func", "labels", "lower", "upper",
    "query", "to_replace", "mapping",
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


def redact_value(value: Any, *, key: str | None = None) -> Any:
    """Replace a literal with a length placeholder; leave structure alone."""
    if value is None or isinstance(value, bool):
        return value
    if key in _STRUCTURE_KEYS:
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str) and _looks_like_column_name(value):
            return value
        if isinstance(value, (list, tuple)) and _is_column_name_list(value):
            return list(value)
    if key in _LITERAL_KEYS:
        return _placeholder(value)
    if isinstance(value, dict):
        return _placeholder(value)
    if isinstance(value, (list, tuple)):
        if _is_column_name_list(value):
            return list(value)
        return _placeholder(value)
    if isinstance(value, str):
        if key in _STRUCTURE_KEYS:
            return value
        return _placeholder(value)
    if isinstance(value, (int, float)):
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


def _looks_like_column_name(text: str) -> bool:
    return len(text) <= 120 and "\n" not in text


def _is_column_name_list(items: Sequence[Any]) -> bool:
    if not items:
        return True
    return all(isinstance(x, str) and _looks_like_column_name(x) for x in items)