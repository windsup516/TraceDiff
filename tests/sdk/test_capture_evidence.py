"""Do not compare a serialization artifact with an actual business value."""

import asyncio
import json

import pytest

from tracediff import TraceError, compare, load_run, trace_node, trace_run
from tracediff.impact import impact
from tracediff.report import gate


def sdk(tmp_path, budget, output, value="order", tags=None):
    with trace_run("v" + str(budget), directory=tmp_path, max_chars=budget, strict=True) as r:
        with trace_node("pay", tags=tags) as s:
            s.set_input(value)
            s.set_output(output)
    return load_run(r.path)


def test_same_output_at_different_sdk_budgets_is_unknown_not_drift(tmp_path):
    small = sdk(tmp_path, 64, "z" * 120)
    large = sdk(tmp_path, 256, "z" * 120)
    for a, b in [(small, large), (large, small)]:
        d = compare(a, b)
        assert d["summary"]["output_drifts"] == 0
        assert d["timing_check"] == {"status": "incomparable", "differences": ["max_chars"]}
        row = d["nodes"][0]
        assert not row["exact_match"] and row["status"] == "unresolved"
        assert row["io_diff"]["comparable"] and not row["io_diff"]["output_comparable"]
        assert row["io_diff"]["output_incomplete"] and row["io_diff"]["output_ops"] == []
        assert gate(d, "input,output,total")["skipped"] == ["output", "total"]
        assert gate(d, "output,skipped")["failed"] == ["skipped"]


def test_an_input_gap_does_not_hide_a_real_return_or_imply_equal_inputs(tmp_path):
    a = sdk(tmp_path, 64, 0, "x" * 200)
    b = sdk(tmp_path, 256, 600, "x" * 200)
    d = compare(a, b)
    io = d["nodes"][0]["io_diff"]
    assert not io["comparable"] and io["output_comparable"]
    assert gate(d, "input,output,skipped")["skipped"] == ["input"]
    assert gate(d, "input,output")["failed"] == ["output"]
    assert d["diagnostics"]["same_input_drift"] == []


def test_known_sibling_drift_survives_an_incomplete_leaf(tmp_path):
    a = sdk(tmp_path, 64, {"fee": 0, "a/b~": "x" * 120})
    b = sdk(tmp_path, 256, {"fee": 6, "a/b~": "x" * 120})
    assert a["nodes"][0]["capture_gaps"]["output"] == ["/a~1b~0"]
    d = compare(a, b)
    assert d["nodes"][0]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/fee", "before": 0, "after": 6}
    ]
    d["gate"] = gate(d, "output,skipped")
    assert d["gate"]["failed"] == ["output"] and not d["gate"]["skipped"]
    assert "a/b~" not in json.dumps(impact(d))
    assert not compare(a, b, ignore=["/output/fee"])["summary"]["output_drifts"]


def test_tags_or_prior_snapshot_do_not_disqualify_a_full_return(tmp_path):
    a = sdk(tmp_path, 64, 0, tags={"label": "x" * 120})
    b = sdk(tmp_path, 256, 6, tags={"label": "x" * 120})
    d = compare(a, b)
    assert d["nodes"][0]["io_diff"]["output_comparable"]
    assert gate(d, "output")["failed"] == ["output"]
    with trace_run("v", directory=tmp_path, max_chars=64, strict=True) as r:
        with trace_node("pay") as s:
            s.set_output("x" * 100)
            s.set_output(2)
    assert compare(load_run(r.path), b)["summary"]["output_drifts"] == 1


def test_normal_small_values_are_comparable_even_at_different_limits(tmp_path):
    a = sdk(tmp_path, 64, 0)
    b = sdk(tmp_path, 256, 600)
    d = compare(a, b)
    assert gate(d, "output,total")["failed"] == ["output"]
    assert gate(d, "output,total")["skipped"] == ["total"]
    assert d["diagnostics"]["same_input_drift"] == ["pay"]


def test_literal_marker_is_not_enough_to_skip_a_valid_value(tmp_path):
    a = sdk(tmp_path, 64, "[TRUNCATED]")
    b = sdk(tmp_path, 64, "different")
    assert gate(compare(a, b), "output,skipped")["failed"] == ["output"]


def test_legacy_truncation_cannot_prove_output_drift(run, node):
    a = run(node("step", None, output="zzz…[TRUNCATED]", capture_warnings=["TRUNCATED"]))
    b = run(node("step", None, output="z" * 80))
    assert gate(compare(a, b), "output,skipped")["failed"] == ["skipped"]


@pytest.mark.parametrize("name", ["self", "cls"])
def test_sdk_omits_real_receivers_and_preserves_same_named_values(tmp_path, name):
    @trace_node("plain")
    def price(cls, self=4):
        return cls * self

    class Calc:
        @trace_node("instance")
        def price(self, cls):
            return cls * 10

        @classmethod
        @trace_node("build")
        def build(cls, self):
            return self

        @staticmethod
        @trace_node("static")
        def apply(cls):
            return cls

        @trace_node("async")
        async def quote(self, cls):
            return cls

    with trace_run("v", directory=tmp_path, strict=True) as r:
        price(**{name: 6, ("self" if name == "cls" else "cls"): 5})
        Calc().price(42)
        Calc.build(3)
        Calc.apply(7)
        asyncio.run(Calc().quote(15))
    table = {n["node_id"]: n["input"] for n in load_run(r.path)["nodes"]}
    assert table["plain"][name] == 6
    assert table["instance"] == {"cls": 42}
    assert table["build"] == {"self": 3}
    assert table["static"] == {"cls": 7}
    assert table["async"] == {"cls": 15}


@pytest.mark.parametrize("invalid", [False, None, 63, 1000001, 64.5, "80"])
def test_invalid_sdk_budget_rejected(run, invalid):
    stamp = {"collector": "sdk", "lines": False, "io": True, "max_chars": invalid}
    with pytest.raises(TraceError, match="invalid measurement"):
        compare(run(measurement=stamp), run())


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"bad": [""]},
        {"input": 1},
        {"output": ["too"]},
        {"output": ["/~2"]},
        {"input": ["/x", "/x"]},
    ],
)
def test_invalid_gap_metadata_cannot_silently_shadow_an_edit(run, node, bad):
    with pytest.raises(TraceError, match="invalid capture gaps"):
        compare(run(node("x", None, capture_gaps=bad)), run())


def test_gaps_cannot_match_unrelated_sibling_names_or_globs(tmp_path):
    a = sdk(tmp_path, 64, {"*": "x" * 200, "fee": 0})
    b = sdk(tmp_path, 256, {"*": "x" * 200, "fee": 6})
    assert a["nodes"][0]["capture_gaps"]["output"] == ["/*"]
    assert compare(a, b)["nodes"][0]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/fee", "before": 0, "after": 6}
    ]


def test_cycles_and_unsupported_types_are_not_real_serialized_values(tmp_path):
    loop = []
    loop.append(loop)
    a = sdk(tmp_path, 256, {"x": object(), "y": loop, "z": 5})
    b = sdk(tmp_path, 256, {"x": 1, "y": [2], "z": 6})
    assert a["nodes"][0]["capture_gaps"]["output"] == ["/x", "/y/0"]
    assert compare(a, b)["nodes"][0]["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/z", "before": 5, "after": 6}
    ]


def test_an_oversized_container_remains_unknown_and_does_not_invent_tail_edits(tmp_path):
    a = sdk(tmp_path, 64, list(range(120)))
    b = sdk(tmp_path, 1024, list(range(120)))
    assert a["nodes"][0]["capture_gaps"]["output"] == [""]
    d = compare(a, b)
    assert not d["summary"]["output_drifts"]
    assert gate(d, "output,skipped")["failed"] == ["skipped"]


def test_explicit_mask_does_not_create_a_business_change_or_expose_a_hidden_value(tmp_path):
    def run(redact, value):
        with trace_run("pay", directory=tmp_path, strict=True, redact_keys=redact) as r:
            with trace_node("step") as s:
                s.set_input({"id": 10})
                s.set_output({"order": "not-for-sharing", "fee": value})
        return load_run(r.path)

    a = run(["order"], 0)
    b = run([], 0)
    assert "not-for-sharing" not in json.dumps(a)
    assert a["nodes"][0]["capture_gaps"] == {"output": ["/order"]}
    assert gate(compare(a, b), "output,skipped")["failed"] == ["skipped"]
    assert gate(compare(a, run([], 6)), "output,skipped")["failed"] == ["output"]


def test_missing_sdk_budget_is_not_assumed_to_be_the_default(tmp_path):
    a = sdk(tmp_path, 64, 1)
    b = sdk(tmp_path, 64, 1)
    b["meta"]["measurement"].pop("max_chars")
    d = compare(a, b)
    assert d["warnings"] == ["MEASUREMENT_MISSING"]
    assert gate(d, "total,output")["skipped"] == ["total"]


def test_legacy_mode_cannot_claim_a_budget_it_did_not_use(run):
    for collector, io in [("settrace", True), ("sdk", False)]:
        with pytest.raises(TraceError, match="invalid measurement"):
            compare(
                run(
                    measurement={"collector": collector, "lines": False, "io": io, "max_chars": 80}
                ),
                run(),
            )


def test_disconnected_and_noncanonical_gap_pointers_are_invalid(node, run):
    for pointer in ["/no", "/0", "/x/01", "/x/2", "/x/-", "/x/0/y", "/x/" + "1" * 1000]:
        with pytest.raises(TraceError, match="invalid capture gaps"):
            compare(
                run(node("value", None, output={"x": [42]}, capture_gaps={"output": [pointer]})),
                run(),
            )


def test_unrelated_custom_sdk_id_and_null_are_still_business_io(node, run):
    a = run(node("demo.py::<module>", None, output=None))
    b = run(node("demo.py::<module>", None, output=0))
    assert gate(compare(a, b), "output,skipped")["failed"] == ["output"]


def test_sdk_inheritance_reversed_decorators_and_nonstandard_bound_names(tmp_path):
    from functools import wraps

    def forward(fn):
        @wraps(fn)
        def shim(*args, **kwargs):
            return fn(*args, **kwargs)

        return shim

    class A:
        @trace_node("instance")
        @forward
        def compute(self, cls):
            return cls

        @trace_node("class")
        @classmethod
        def from_value(cls, self):
            return self

        @trace_node("static")
        @staticmethod
        def echo(self):
            return self

    class B(A):
        pass

    with trace_run("v1", directory=tmp_path, strict=True) as r:
        B().compute(1)
        B.from_value(2)
        B.echo(3)
    assert {n["name"]: n["input"] for n in load_run(r.path)["nodes"]} == {
        "instance": {"cls": 1},
        "class": {"self": 2},
        "static": {"self": 3},
    }


def test_sanitized_echo_is_not_an_edit_even_if_known_only_at_the_end(tmp_path):
    def collect(keys):
        with trace_run("test", directory=tmp_path, strict=True, redact_keys=keys) as r:
            with trace_node("copy") as s:
                s.set_input({"label": "example-echo"})
                s.set_output({"echo": ["example-echo"], "private": "example-echo", "ok": True})
        return load_run(r.path)

    a, b = collect(["private"]), collect([])
    assert "example-echo" not in json.dumps(a)
    assert a["nodes"][0]["capture_gaps"] == {"input": ["/label"], "output": ["/echo/0", "/private"]}
    assert gate(compare(a, b), "input,output,skipped")["skipped"] == ["input", "output"]


def test_real_string_marker_remains_a_business_value_at_an_unrelated_path(tmp_path):
    a = sdk(tmp_path, 256, {"a": "[TRUNCATED]", "b": object()})
    b = sdk(tmp_path, 256, {"a": "different", "b": "[UNSUPPORTED]"})
    d = compare(a, b)
    assert [op["path"] for op in d["nodes"][0]["io_diff"]["output_ops"]] == ["/a"]
    assert gate(d, "output,skipped")["failed"] == ["output"]


def test_hard_oversize_depth_and_key_loss_are_bounded(tmp_path):
    depth = {"x": 1}
    for _ in range(26):
        depth = {"n": depth}
    for data, expected in [
        (depth, ["output"]),
        ({"k" * 2048: 10}, ["skipped"]),
        ([None] * 1001, ["skipped"]),
        ({99: 4}, ["skipped"]),
        ([object()] * 160, ["skipped"]),
    ]:
        a = sdk(tmp_path, 512, data)
        assert a["nodes"][0]["capture_gaps"].get("output")
        b = sdk(tmp_path, 512, 4)
        # A non-scalar root is still demonstrably different from a number
        # when only a deep descendant is unobserved.
        assert gate(compare(a, b), "output,skipped")["failed"] == expected


def test_snapshot_does_not_execute_application_hooks(tmp_path):
    calls = []

    class LazyList(list):
        def __iter__(self):
            calls.append("iter")
            return super().__iter__()

    class LazyDict(dict):
        def items(self):
            calls.append("items")
            return super().items()

    class CustomText(str):
        def __len__(self):
            calls.append("len")
            return super().__len__()

    class Proxy:
        @property
        def __class__(self):
            calls.append("class")
            return type(self)

    class Meta(type):
        def __eq__(self, other):
            calls.append("eq")
            return False

    class Custom(metaclass=Meta):
        pass

    out = {
        "list": LazyList([1]),
        "dict": LazyDict(price=3),
        "text": CustomText("note"),
        "proxy": Proxy(),
        "custom": Custom(),
        "price": 3,
    }
    a = sdk(tmp_path, 1024, out)
    assert not calls
    assert a["nodes"][0]["capture_gaps"]["output"] == [
        "/custom",
        "/dict",
        "/list",
        "/proxy",
        "/text",
    ]
    b = sdk(tmp_path, 1024, {**out, "price": 4})
    assert gate(compare(a, a), "output,skipped")["failed"] == ["skipped"]
    assert gate(compare(a, b), "output,skipped")["failed"] == ["output"]


def test_custom_keys_and_sensitive_string_subclasses_do_not_run_hooks(tmp_path):
    calls = []

    class Text(str):
        def casefold(self):
            calls.append("casefold")
            return super().casefold()

        def __len__(self):
            calls.append("len")
            return super().__len__()

    sensitive = Text("synthetic-private-echo")
    data = {Text("key"): "v", "token": sensitive, "echo": "synthetic-private-echo"}
    a = sdk(tmp_path, 1024, data)
    assert not calls
    assert "synthetic-private-echo" not in json.dumps(a)
    assert gate(compare(a, a), "output,skipped")["failed"] == ["skipped"]


def test_plain_containers_and_standard_mappings_stay_comparable(tmp_path):
    from collections import Counter, OrderedDict, defaultdict

    result = {
        "counts": Counter(a=3),
        "values": defaultdict(int, b=2),
        "pair": (1, 2),
        "ordered": OrderedDict(c=3),
    }
    trace = sdk(tmp_path, 1024, result)
    assert trace["nodes"][0]["output"] == {**result, "pair": [1, 2]}
    assert not gate(compare(trace, trace), "output,skipped")["failed"]


def test_redacted_string_subclass_key_does_not_expose_echoes_or_run_user_code(tmp_path):
    from collections import OrderedDict

    calls = []

    class Key(str):
        def __hash__(self):
            calls.append("hash")
            return super().__hash__()

        def __str__(self):
            calls.append("str")
            return super().__str__()

        def casefold(self):
            calls.append("casefold")
            return super().casefold()

    for obj in ({}, OrderedDict()):
        obj[Key("api_key")] = "synthetic-echo-marker"
        obj["echo"] = "synthetic-echo-marker"
        calls.clear()
        a = sdk(tmp_path, 1024, obj)
        assert not calls
        assert "synthetic-echo-marker" not in json.dumps(a)
        assert gate(compare(a, a), "output,skipped")["failed"] == ["skipped"]


@pytest.mark.parametrize("marked", [False, True])
def test_exception_recording_does_not_run_subclass_or_argument_hooks(tmp_path, marked):
    events = []

    class Meta(type):
        def __eq__(self, other):
            events.append("equality")
            return False

        def __getattribute__(self, key):
            if key in ("__name__", "__mro__", "__module__"):
                events.append(key)
            return type.__getattribute__(self, key)

    class Failure(Exception, metaclass=Meta):
        def __str__(self):
            events.append("str")
            return "display"

        def __getattribute__(self, key):
            if key in ("args", "__traceback__", "__class__"):
                events.append(key)
            return BaseException.__getattribute__(self, key)

    failure = Failure("private-raw-value")
    with trace_run("v", directory=tmp_path, strict=True) as run:
        try:
            with trace_node("user") as span:
                if marked:
                    span.mark_error(failure)
                else:
                    raise failure
        except Failure as caught:
            assert caught is failure
    assert not events
    (n,) = load_run(run.path)["nodes"]
    assert n["error"]["type"] == "Failure"
    assert "private-raw-value" not in run.path.read_text()


def test_overflow_omits_error_echoes_and_uncertain_strings_only(tmp_path):
    tokens = [{"token": f"sample-{i:04d}"} for i in range(129)]
    with trace_run("v", directory=tmp_path, strict=True) as run:
        with trace_node("one") as span:
            span.set_input(tokens)
            span.set_output({"label": tokens[-1]["token"], "charge": 42})
        with trace_node("two") as span:
            span.set_input(tokens)
            span.mark_error(ValueError("last: " + tokens[-1]["token"]))
    assert "sample-" not in run.path.read_text()
    one, two = load_run(run.path)["nodes"]
    assert one["output"]["charge"] == 42
    assert one["capture_gaps"]["output"] == ["/label"]
    assert two["error"] == {"type": "ValueError", "message": "[omitted]", "stack": "[omitted]"}


def test_short_sensitive_value_not_retained_in_exception_message(tmp_path):
    with trace_run("v", directory=tmp_path, strict=True) as run:
        with trace_node("one") as span:
            span.set_input({"token": "xyz"})
            span.mark_error(ValueError("supplied:xyz"))
    assert "xyz" not in run.path.read_text()
    error = load_run(run.path)["nodes"][0]["error"]
    assert error["type"] == "ValueError"
