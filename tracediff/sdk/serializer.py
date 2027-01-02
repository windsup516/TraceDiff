"""Conservative capture: no arbitrary repr(), length/depth limits and best-effort redaction."""

from __future__ import annotations

import json
import math
import re
from collections import Counter, OrderedDict, defaultdict
from contextlib import nullcontext
from itertools import islice

from ..errors import is_subclass_type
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
MAX_SECRETS = 128


def key_name(key: str) -> str:
    folded = key.casefold()
    ascii_name = re.sub(r"[^a-z0-9]", "", folded)
    if key.isascii() or ascii_name in _DEFAULTS:
        return ascii_name or folded
    # Preserve non-Latin business keys instead of folding them all to "".
    return re.sub(r"[\W_]", "", folded) or folded


class Redactions:
    """Bounded, per-recording filter. Never share capture gaps between fields."""

    def __init__(self, lock=None):
        self._lock = lock if lock is not None else nullcontext()
        self.known = ()
        self.overflow = False
        self.omit_error_text = False
        self._chars = 0

    def clear(self):
        # Terminal for this run. Do not reacquire a writer lock after fork.
        self.overflow = True
        self.known = ()

    def remember(self, item, limit):
        if not is_subclass_type(type(item), str) or str.__len__(item) < 4:
            # A very short value could also mask unrelated text (or the mask).
            self.omit_error_text = True
            return
        if str.__len__(item) > limit:
            self.overflow = True
            return
        value = str.__str__(item)
        with self._lock:
            if self.overflow or value in self.known:
                return
            if len(self.known) >= MAX_SECRETS or self._chars + len(value) > 524288:
                self.overflow = True
                return
            # Publish an immutable snapshot to concurrent readers. Replace
            # longer matches first, including when one is a prefix of another.
            self._chars += len(value)
            self.known = tuple(sorted((*self.known, value), key=len, reverse=True))


class Snapshot:
    def __init__(self, mode, redact_keys, max_chars, *, portable=False, redactions=None):
        self.mode = mode
        self.portable = portable
        self.keys = _DEFAULTS | {key_name(k) for k in redact_keys}
        self.max_chars = max_chars
        self.warnings = set()
        # Per-field and per-snapshot: replacing a value replaces its gaps too.
        self.gaps = {}
        self._gap_sizes = {}
        self.redactions = redactions if redactions is not None else Redactions()
        if mode == "metadata":
            self.warnings.add("METADATA_ONLY")

    def text(self, value: str) -> str:
        if self.redactions.overflow:
            return MASK
        value = _BEARER.sub(lambda m: m[1] + " " + MASK, value)
        value = _ASSIGN.sub(lambda m: m[1] + MASK, value)
        for secret in self.redactions.known:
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
            if field and (cleaned != value or self.redactions.overflow):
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
                self.redactions.omit_error_text = True
                missing()
                return "[TRUNCATED]"
            # isinstance can consult a proxy's __class__; even equality on
            # the type can call a custom metaclass. Never consume a lazy
            # container (or bypass its own masking by reading its raw storage).
            kind = type(value)
            if self.portable and (
                value is UNSAFE_NUMBER
                or ((kind is int or kind is float) and abs(value) > 2**53 - 1)
            ):
                # An imported step must not silently change value in JSON.parse.
                # Keep complete siblings comparable, not the rounded identifier.
                missing("UNSAFE_NUMBER")
                return None
            if value is None or kind is int or kind is bool:
                return value
            if kind is float and math.isfinite(value):
                return value
            if kind is str:
                if len(value) > budget:
                    # Leave a small reserve for later keys and short siblings.
                    missing()
                    size = max(0, budget - (min(64, self.max_chars // 4) if depth else 0))
                    budget -= size
                    return value[:size] + "…[TRUNCATED]"
                budget -= len(value)
                return value
            mapping = kind is dict or kind is defaultdict or kind is OrderedDict or kind is Counter
            if mapping or kind is list or kind is tuple:
                if id(value) in seen:
                    missing("CYCLE")
                    return "[CYCLE]"
                seen.add(id(value))
                try:
                    if mapping:
                        result = {}
                        # dict.items does not re-hash user keys like OrderedDict.items.
                        for key, item in islice(dict.items(value), 1000):
                            if budget < 0:
                                self.warnings.add("TRUNCATED")
                                break
                            if type(key) is not str:
                                # Recognize a sensitive str subclass without calling
                                # its overrides or storing a custom key.
                                if (
                                    is_subclass_type(type(key), str)
                                    and str.__len__(key) <= self.max_chars
                                ):
                                    if key_name(str.__str__(key)) in self.keys:
                                        self.redactions.remember(item, self.max_chars)
                                self.warnings.add("NON_STRING_KEY")
                                continue
                            budget -= len(key)
                            if len(key) > self.max_chars:
                                self.warnings.add("TRUNCATED")
                                continue
                            try:
                                key.encode("utf-8")
                            except UnicodeEncodeError:
                                # A surrogate-escaped filesystem name cannot be a
                                # UTF-8 JSON key. Replacing it could merge two keys.
                                self.warnings.add("UNSUPPORTED_TYPE")
                                continue
                            if key_name(key) in self.keys:
                                self.redactions.remember(item, self.max_chars)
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
                        # An unobserved tail might contain a credential key.
                        self.redactions.omit_error_text = True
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
            self.redactions.omit_error_text = True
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
    if snap.redactions.known or snap.redactions.overflow:
        inp = snap.scrub(inp, "input")
    return inp, out, snap.gaps, sorted(snap.warnings)
