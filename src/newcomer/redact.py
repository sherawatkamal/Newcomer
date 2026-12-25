"""Hides anything that looks like a secret, before it is saved or shown."""

import re
from itertools import pairwise
from typing import Any

from newcomer.terminal import clean

HIDDEN = "[hidden]"

_KEYS = re.compile(
    r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"
    r"|\bhf_[A-Za-z0-9]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{16,}|\bgithub_pat_\w{16,}|\bglpat-[\w-]{16,}"
    r"|\bnpm_[A-Za-z0-9]{20,}|\bpypi-[\w-]{20,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bAIza[\w-]{30,}"
    r"|\bxox[a-z]-[\w-]{10,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"  # JSON web tokens
)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
_LOGIN_IN_URL = re.compile(r"(\b[a-z][a-z0-9+.-]{0,30}://[^\s:/@]*:)([^\s/@]+)(?=@)", re.IGNORECASE)
_BEARER = re.compile(r"(\b(?:bearer|basic)\s+)([A-Za-z0-9+/=._~-]{12,})", re.IGNORECASE)
# The limits on names keep this fast: without them, one long line, such as minified
# JavaScript, takes minutes.
_NAMED = re.compile(
    r"""([\w.-]{0,64}(?:api[_-]?key|access[_-]?key|private[_-]?key|secret|token|passw(?:or)?d|passphrase|credential)[\w.-]{0,64}
        ["']?\s*(?P<sign>[=:])\s*)
        (?P<quote>["']?)(?P<value>[^\s"',;&]{6,})""",
    re.IGNORECASE | re.VERBOSE,
)
_PLACEHOLDER = re.compile(
    r"[<{$\[(].*|.*(?:your|example|change[_-]?me|placeholder|xxx|\.\.\.|_here).*|\*+",
    re.IGNORECASE | re.DOTALL,
)
_RANDOM = re.compile(r"(?<![\w+/=-])[A-Za-z0-9+/_-]{40,}={0,2}(?![\w+/-])")


def redact(text: str) -> str:
    text = _PRIVATE_KEY.sub(HIDDEN, text)
    text = _LOGIN_IN_URL.sub(rf"\1{HIDDEN}", text)
    text = _BEARER.sub(rf"\1{HIDDEN}", text)
    text = _NAMED.sub(_hide_named, text)
    text = _KEYS.sub(HIDDEN, text)
    return _RANDOM.sub(_hide_random, text)


def _hide_named(match: re.Match[str]) -> str:
    value = match["value"]
    # "Unexpected token: identifier" is prose, not a secret.
    is_prose = (
        match["sign"] == ":"
        and not match["quote"]
        and not (re.search(r"\d", value) and re.search(r"[a-zA-Z]", value))
    )
    if is_prose or _PLACEHOLDER.fullmatch(value):
        return match[0]
    return f"{match[1]}{match['quote']}{HIDDEN}"


def _hide_random(match: re.Match[str]) -> str:
    """Random text keeps switching between lower case, upper case and digits. Paths and dates don't."""
    kinds = ["a" if c.islower() else "A" if c.isupper() else "0" for c in match[0] if c.isalnum()]
    switches = sum(one != other for one, other in pairwise(kinds))
    return HIDDEN if set(kinds) == {"a", "A", "0"} and switches > len(kinds) / 3 else match[0]


def safe(value: Any) -> Any:
    """Cleans every text in nested data: no control codes, no secrets."""
    if isinstance(value, str):
        return redact(clean(value))
    if isinstance(value, dict):
        return {key: safe(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [safe(item) for item in value]
    return value
