"""Conservative capture: no arbitrary repr(), length/depth limits and best-effort redaction."""

from __future__ import annotations

import json
import math
import re
from itertools import islice

from ..storage.reader import UNSAFE_NUMBER

_DEFAULTS = {
    "authorization",
    "proxyauthorization",
    "apikey",
    "xapikey",
    "password",
    "passwd",
    "pwd",
    "secret",
    "clientsecret",
    "token",
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "cookie",
    "setcookie",
    "sessionid",
    "privatekey",
    "xauthtoken",
    "auth",
}
_BEARER = re.compile(r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+")
_ASSIGN = re.compile(
    r"""(?ix)(["']?(?:api[-_]?key|password|secret|(?:access[-_]?)?token)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
)
MASK = "[REDACTED]"


def key_name(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.casefold())


class Snapshot:
    def __init__(self, mode, redact_keys, max_chars, *, portable=False):
        self.mode = mode
        self.portable = portable
        self.keys = _DEFAULTS | {key_name(k) for k in redact_keys}
        self.max_chars = max_chars
        self.warnings = set()
        # Per-field and per-snapshot: replacing a value replaces its gaps too.
        self.gaps = {}
        self._gap_sizes = {}
        self.known = set()
        if mode == "metadata":
            self.warnings.add("METADATA_ONLY")

    def text(self, value: str) -> str:
        value = _BEARER.sub(lambda m: m[1] + " " + MASK, value)
        value = _ASSIGN.sub(lambda m: m[1] + MASK, value)
        for secret in sorted(self.known, key=len, reverse=True):
            if secret in value:
                value = value.replace(secret, MASK)
        return value.encode("utf-8", "replace").decode("utf-8")

    def _missing(self, field, path, warning):
        # Pointers describe the stored value, never the missing content. The
        # size cap prevents arbitrary input from exploding this side channel.
        self.warnings.add(warning)
        if not field:
            return
        gaps = self.gaps.setdefault(field, [])
        if gaps == [""]:
            return
        pointer = "".join("/" + k.replace("~", "~0").replace("/", "~1") for k in path)
        size = self._gap_sizes.get(field, 0) + len(pointer)
        if not pointer or len(pointer) > 1020 or size > self.max_chars or len(gaps) >= 128:
            gaps[:] = [""]
        elif pointer not in gaps:
            self._gap_sizes[field] = size
            gaps.append(pointer)

    def scrub(self, value, field=None, path=()):
        if isinstance(value, str):
            cleaned = self.text(value)
            if field and cleaned != value:
                self._missing(field, path, "REDACTED")
            return cleaned
        if isinstance(value, list):
            return [self.scrub(v, field, (*path, str(i))) for i, v in enumerate(value)]
        if isinstance(value, dict):
            return {k: self.scrub(v, field, (*path, k)) for k, v in value.items()}
        return value

    def take(self, obj, field=None):
        if self.mode == "metadata":
            return None
        seen = set()
        budget = self.max_chars
        path = []
        if field:
            self.gaps.pop(field, None)
            self._gap_sizes.pop(field, None)

        def missing(warning="TRUNCATED"):
            self._missing(field, path, warning)

        def walk(value, depth):
            nonlocal budget
            budget -= 1
            if budget < 0 or depth > 24:
                missing()
                return "[TRUNCATED]"
            if self.portable and (
                value is UNSAFE_NUMBER or (type(value) in (int, float) and abs(value) > 2**53 - 1)
            ):
                # An imported step must not silently change value in JSON.parse.
                # Keep complete siblings comparable, not the rounded identifier.
                missing("UNSAFE_NUMBER")
                return None
            if value is None or type(value) in (int, bool):
                return value
            if type(value) is float and math.isfinite(value):
                return value
            if isinstance(value, str):
                if len(value) > budget:
                    # Leave a small reserve for later keys and short siblings.
                    missing()
                    size = max(0, budget - (min(64, self.max_chars // 4) if depth else 0))
                    budget -= size
                    return value[:size] + "…[TRUNCATED]"
                budget -= len(value)
                return value
            if isinstance(value, (dict, list, tuple)):
                if id(value) in seen:
                    missing("CYCLE")
                    return "[CYCLE]"
                seen.add(id(value))
                try:
                    if isinstance(value, dict):
                        result = {}
                        for key, item in islice(value.items(), 1000):
                            if budget < 0:
                                self.warnings.add("TRUNCATED")
                                break
                            if not isinstance(key, str):
                                self.warnings.add("NON_STRING_KEY")
                                continue
                            budget -= len(key)
                            if len(key) > self.max_chars:
                                self.warnings.add("TRUNCATED")
                                continue
                            if key_name(key) in self.keys:
                                if (
                                    isinstance(item, str)
                                    and 4 <= len(item) <= self.max_chars
                                    and len(self.known) < 128
                                ):
                                    self.known.add(item)
                                if field:
                                    path.append(key)
                                    missing("REDACTED")
                                    path.pop()
                                result[key] = MASK
                            else:
                                path.append(key)
                                result[key] = walk(item, depth + 1)
                                path.pop()
                    else:
                        result = []
                        for item in islice(value, 1000):
                            if budget < 0:
                                self.warnings.add("TRUNCATED")
                                break
                            path.append(str(len(result)))
                            result.append(walk(item, depth + 1))
                            path.pop()
                    if len(result) < len(value):
                        # Unknown keys or tail: the container itself is incomplete.
                        missing()
                    return result
                finally:
                    seen.remove(id(value))
            missing("UNSUPPORTED_TYPE")
            return "[UNSUPPORTED]"

        try:
            result = self.scrub(walk(obj, 0), field)
            if (
                len(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
                > self.max_chars + 32
            ):
                missing()
                return "[TRUNCATED]"
            return result
        except Exception:
            path.clear()
            missing("UNSUPPORTED_TYPE")
            return "[UNSUPPORTED]"
        finally:
            if field in self.gaps:
                self.gaps[field].sort()


def capture_fields(fields, with_io, failed):
    """Independent fields for OTLP and explicit command steps. Absent is not JSON null."""
    if not with_io:
        return None, None, {}, ["METADATA_ONLY"]
    snap = Snapshot("full", (), 65536, portable=True)

    def capture(key):
        if key not in fields:
            snap.gaps[key] = [""]
            return None
        return snap.take(fields[key], key)

    inp = capture("input")
    out = None if failed else capture("output")
    if snap.known:
        inp = snap.scrub(inp, "input")
    return inp, out, snap.gaps, sorted(snap.warnings)
