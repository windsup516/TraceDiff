"""One interface for manually delimited spans, sync functions and coroutines."""

from __future__ import annotations

import inspect
from contextvars import ContextVar
from functools import wraps

from .arguments import business_args
from .context import AUTO, node_context

# One task-local stack for every dynamically created scope. Contexts hold strong
# references to ContextVars, so allocating a fresh one per node would leak in long tasks.
_scopes = ContextVar("tracediff_scopes", default=())


class trace_node:
    def __init__(
        self,
        name: str,
        version: str | None = None,
        *,
        node_id: str | None = None,
        parent_id=AUTO,
        depends_on=(),
        tags=None,
    ):
        self.name = name
        self.version = version
        self.node_id = name if node_id is None else node_id
        self.parent_id = parent_id
        self.depends_on = (depends_on,) if isinstance(depends_on, str) else tuple(depends_on)
        self.tags = tags or {}

    def __enter__(self):
        cm = node_context(self)
        result = cm.__enter__()
        _scopes.set((*_scopes.get(), cm))
        return result

    def __exit__(self, *exc):
        stack = _scopes.get()
        _scopes.set(stack[:-1])
        return stack[-1].__exit__(*exc)

    def __call__(self, fn):
        if isinstance(fn, (staticmethod, classmethod)):
            return type(fn)(self(fn.__func__))
        if inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn):
            raise TypeError(
                "Use with trace_node(...) around the iteration, not the generator factory"
            )
        sig = inspect.signature(fn)
        # bind() follows functools.wraps. Check the same underlying function
        # rather than the shim's (*args, **kwargs) code object.
        original = inspect.unwrap(fn) if inspect.isfunction(fn) else None
        code = original.__code__ if inspect.isfunction(original) else None

        def inputs(args, kwargs):
            # Let the original callable, not the instrumentation, raise signature errors.
            try:
                bound = sig.bind(*args, **kwargs)
                bound.apply_defaults()
                return business_args(bound.arguments, code)
            except TypeError:
                return None

        if inspect.iscoroutinefunction(fn):

            @wraps(fn)
            async def async_wrapped(*args, **kwargs):
                with node_context(self, inputs(args, kwargs)) as span:
                    result = await fn(*args, **kwargs)
                    span._returned(result)
                    return result

            return async_wrapped

        @wraps(fn)
        def wrapped(*args, **kwargs):
            with node_context(self, inputs(args, kwargs)) as span:
                result = fn(*args, **kwargs)
                span._returned(result)
                return result

        return wrapped
