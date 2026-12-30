"""Exclude only verified method receivers, never a parameter merely named cls or self."""

from types import FunctionType


def _same_function(fn, code):
    # Inspect plain functions, not arbitrary descriptors or __getattr__ hooks.
    for _ in range(16):
        if type(fn) is not FunctionType:
            break
        if fn.__code__ is code:
            return True
        fn = fn.__dict__.get("__wrapped__")
    return False


def _receiver(value, code):
    # Read the raw MRO and class namespace without binding a user descriptor.
    # Looking through the MRO also works for inherited methods and super().
    receiver_type = type(value)
    is_class = issubclass(receiver_type, type)
    for owner in (value, receiver_type) if is_class else (receiver_type,):
        for cls in type.__dict__["__mro__"].__get__(owner):
            raw = type.__dict__["__dict__"].__get__(cls).get(code.co_name)
            if owner is value:
                if type(raw) is classmethod and _same_function(raw.__func__, code):
                    return True
            elif type(raw) is property:
                if any(_same_function(fn, code) for fn in (raw.fget, raw.fset, raw.fdel)):
                    return True
            elif _same_function(raw, code):
                return True
    return False


def business_args(values, code):
    """Called with a fresh argument mapping. Only a first positional can bind."""
    if code is not None and code.co_argcount:
        first = code.co_varnames[0]
        if first in ("self", "cls") and first in values and _receiver(values[first], code):
            del values[first]
    return values
