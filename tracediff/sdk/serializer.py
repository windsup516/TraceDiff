"""Conservative capture: no arbitrary repr(), length/depth limits and best-effort redaction."""

from __future__ import annotations

import json
import math
import re
from itertools import islice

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
    def __init__(self, mode, redact_keys, max_chars):
        self.mode = mode
        self.keys = _DEFAULTS | {key_name(k) for k in redact_keys}
        self.max_chars = max_chars
        self.warnings = set()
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

    def scrub(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.scrub(v) for v in value]
        if isinstance(value, dict):
            return {k: self.scrub(v) for k, v in value.items()}
        return value

    def take(self, obj):
        if self.mode == "metadata":
            return None
        seen = set()
        budget = self.max_chars

        def walk(value, depth):
            nonlocal budget
            budget -= 1
            if budget < 0 or depth > 24:
                self.warnings.add("TRUNCATED")
                return "[TRUNCATED]"
            if value is None or type(value) in (int, bool):
                return value
            if type(value) is float and math.isfinite(value):
                return value
            if isinstance(value, str):
                part = value[:budget]
                budget -= len(part)
                if len(part) < len(value):
                    self.warnings.add("TRUNCATED")
                    part += "…[TRUNCATED]"
                return part
            if isinstance(value, (dict, list, tuple)):
                if id(value) in seen:
                    self.warnings.add("CYCLE")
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
                                result[key] = MASK
                            else:
                                result[key] = walk(item, depth + 1)
                    else:
                        result = []
                        for item in islice(value, 1000):
                            if budget < 0:
                                self.warnings.add("TRUNCATED")
                                break
                            result.append(walk(item, depth + 1))
                    if len(result) < len(value):
                        self.warnings.add("TRUNCATED")
                    return result
                finally:
                    seen.remove(id(value))
            self.warnings.add("UNSUPPORTED_TYPE")
            return "[UNSUPPORTED]"

        try:
            result = self.scrub(walk(obj, 0))
            if len(json.dumps(result, ensure_ascii=False)) > self.max_chars + 32:
                self.warnings.add("TRUNCATED")
                return "[TRUNCATED]"
            return result
        except Exception:
            self.warnings.add("UNSUPPORTED_TYPE")
            return "[UNSUPPORTED]"
