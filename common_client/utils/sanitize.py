import re
from typing import Any

# Invisible characters that can hide text from a human but not from an LLM.
# ZWNJ/ZWJ (U+200C/D) and LRM/RLM (U+200E/F) stay: emoji and several scripts need them.
_INVISIBLE = re.compile(
    "[\u00ad\u180e\u200b\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]"
)


def strip_invisible(value: Any) -> Any:
    """Remove invisible characters from every string in a decoded JSON value."""
    if isinstance(value, str):
        return _INVISIBLE.sub("", value)
    if isinstance(value, list):
        return [strip_invisible(v) for v in value]
    if isinstance(value, dict):
        return {strip_invisible(k): strip_invisible(v) for k, v in value.items()}
    return value
