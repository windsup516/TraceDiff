"""TraceDiff: local, deterministic trace comparison."""

__version__ = "0.4.0"
__all__ = ["Span", "TraceError", "compare", "trends", "load_run", "trace_node", "trace_run"]


def __getattr__(name):
    # python -m imports the package before __main__. Do not import json, inspect,
    # etc. from the user's working directory before the CLI has set up its path.
    if name not in __all__:
        raise AttributeError(name)
    from . import engine, sdk, storage

    module = engine if name in engine.__all__ else sdk if name in sdk.__all__ else storage
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
