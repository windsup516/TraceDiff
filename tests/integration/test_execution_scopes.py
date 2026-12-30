"""A definition runs in its enclosing frame. Its body is a different observation."""

from __future__ import annotations

import sys

import pytest

from tracediff import compare, load_run
from tracediff.cli import main
from tracediff.impact import impact
from tracediff.report import gate

MODES = ["--lines", *(["--hits"] if hasattr(sys, "monitoring") else [])]


def capture(tmp_path, text, mode, index):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "case.py"
    path.write_text(text, encoding="utf8")
    folder = tmp_path / str(index)
    args = ["run", "--dir", str(folder), "--io", "--source"]
    if mode:
        args.append(mode)
    assert main([*args, str(path)]) == 0
    (file,) = folder.rglob("*.jsonl")
    return load_run(file)


def diff(tmp_path, before, after, mode):
    a = capture(tmp_path, before, mode, 0)
    b = capture(tmp_path, after, mode, 1)
    return compare(a, b, min_delta_ms=500)


def item(d, name):
    return next(row for row in d["nodes"] if row["name"] == name)


@pytest.mark.parametrize("mode", MODES)
def test_order_of_definition_and_module_statements_is_part_of_the_revision(tmp_path, mode):
    fn = "def price(r=rate):\n    return r*10\n"
    a = "rate=5\n" + fn + "rate=6\nprint(price())\n"
    b = "rate=5\nrate=6\n" + fn + "print(price())\n"
    d = diff(tmp_path, a, b, mode)
    assert d["base_run"]["version"] != d["target_run"]["version"]
    assert d["summary"]["code_changes"] == 1
    assert gate(d, "code,output,uncovered,skipped")["failed"] == ["code", "output"]
    assert item(d, "price")["node_id"] == "case.py::price"
    assert "code_changed" not in item(d, "price")["reasons"]
    assert [item(d, "price")[side]["output"] for side in ("base", "target")] == [50, 60]
    (edit,) = d["code_changes"]
    assert edit["node_id"] == "case.py::<module>" and edit["after_lines"] == edit["hit_after"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("call", [False, True])
def test_defaults_are_evaluated_at_binding_not_body_entry(tmp_path, mode, call):
    before = "def price(rate=5):\n    return rate*10\n" + ("price()\n" if call else "")
    d = diff(tmp_path, before, before.replace("=5", "=6"), mode)
    (edit,) = d["code_changes"]
    assert edit["after_lines"] == edit["hit_after"] == [1]
    assert edit["bindings_after"] == [[1, "definition", "price"]]
    assert edit["node_id"] == "case.py::<module>"
    assert not gate(d, "uncovered,skipped")["failed"]
    assert any(n["name"] == "price" for n in d["nodes"]) == call


@pytest.mark.parametrize("mode", MODES)
def test_decorator_activity_is_not_a_call_to_the_decorated_function(tmp_path, mode):
    before = "def wrap(k):\n    return lambda f: f\n@wrap(5)\ndef price():\n    return 7\n"
    d = diff(tmp_path, before, before.replace("(5)", "(6)"), mode)
    (edit,) = d["code_changes"]
    assert edit["bindings_after"] == [[3, "decorator", "price"]]
    assert edit["hit_after"] == [3] and not gate(d, "uncovered")["failed"]
    assert not any(n["name"] == "price" for n in d["nodes"])


@pytest.mark.parametrize("mode", MODES)
def test_definition_events_do_not_cover_unexecuted_one_line_bodies(tmp_path, mode):
    a = "def 价格(rate=5): return rate*10\n"
    d = diff(tmp_path, a, a.replace("10", "20"), mode)
    (edit,) = d["code_changes"]
    assert edit["name"] == "价格" and not edit["executed_after"] and edit["hit_after"] == []
    assert gate(d, "uncovered")["failed"] == ["uncovered"]
    d = diff(tmp_path / "another", a, a.replace("=5", "=8"), mode)
    (edit,) = d["code_changes"]
    assert edit["bindings_after"] == [[1, "definition", "价格"]]
    assert edit["hit_after"] == [1]
    assert not gate(d, "uncovered")["failed"]


@pytest.mark.parametrize("mode", MODES)
def test_class_frame_owns_body_and_method_defaults(tmp_path, mode):
    a = "class Config:\n    price=5\n    def total(self, rate=5):\n        return rate*10\nprint(Config.price)\n"
    b = a.replace("=5", "=6")
    d = diff(tmp_path, a, b, mode)
    (edit,) = d["code_changes"]
    assert edit["node_id"] == "case.py::Config"
    assert edit["bindings_after"] == [[3, "definition", "Config.total"]]
    assert edit["hit_after"] == edit["after_lines"] == [2, 3]
    assert item(d, "Config")["target"]["profile"]["scope"] == "class"
    assert not gate(d, "uncovered,skipped")["failed"]
    assert gate(d, "output,skipped")["skipped"] == ["output"]


@pytest.mark.parametrize("mode", MODES)
def test_nested_binding_in_a_method_and_decorated_class(tmp_path, mode):
    a = (
        "def identity(cls): return cls\n@identity\nclass Outer:\n"
        "    class Inner:\n        price=5\n"
        "    def make(self):\n        def f(x=5): return x\n        return f\nOuter().make()\n"
    )
    d = diff(tmp_path, a, a.replace("=5", "=6"), mode)
    edits = {e["name"]: e for e in d["code_changes"]}
    assert set(edits) == {"Outer.Inner", "Outer.make"}
    assert edits["Outer.Inner"]["hit_after"] == [5]
    assert edits["Outer.make"]["hit_after"] == [7]
    assert edits["Outer.make"]["bindings_after"] == [[7, "definition", "Outer.make.f"]]
    assert gate(d, "uncovered,skipped")["failed"] == []


def test_cosmetic_changes_preserve_structure_and_stable_ids(tmp_path):
    a = "class A:\n    x=1\n    def p(self,a=4): return a+1\nA().p()\n"
    b = "# header\n\n" + a.replace("    x=1", "    x = 1 # note\n").replace("a=4", "a = 4")
    d = diff(tmp_path, a, b, "--lines")
    assert d["base_run"]["version"] == d["target_run"]["version"]
    assert d["code_changes"] == [] and d["summary"]["output_drifts"] == 0


def test_cold_class_and_hidden_binding_are_still_missed(tmp_path):
    a = "if False:\n    class Config:\n        price=5\n    def hidden(x=5): return x\n"
    d = diff(tmp_path, a, a.replace("=5", "=6"), "--lines")
    edits = {e["name"]: e for e in d["code_changes"]}
    assert not edits["Config"]["executed_after"]
    assert edits["case.py"]["hit_after"] == []
    assert gate(d, "uncovered")["failed"] == ["uncovered"]


def test_no_fake_hit_without_line_evidence(tmp_path):
    a = "def price(x=5): return x\nprice()\n"
    d = diff(tmp_path, a, a.replace("=5", "=6"), None)
    d["gate"] = gate(d, "uncovered,skipped")
    assert d["gate"]["skipped"] == ["uncovered"]
    assert impact(d)["edits"][0]["observation"] == "unknown"


@pytest.mark.parametrize("mode", MODES)
def test_generator_only_business_output_does_not_pass_strict_gate(tmp_path, mode):
    a = "def prices():\n    yield 5\nprint(list(prices()))\n"
    d = diff(tmp_path, a, a.replace("5", "6"), mode)
    assert not d["summary"]["output_drifts"]
    assert gate(d, "output")["skipped"] == ["output"]
    assert gate(d, "output,skipped")["failed"] == ["skipped"]
    assert not item(d, "case.py")["io_diff"]["output_comparable"]
    assert not item(d, "prices")["io_diff"]["output_comparable"]


def test_normal_function_returning_none_still_counts(tmp_path):
    a = "def prices(): return None\nprices()\n"
    d = diff(tmp_path, a, a, "--lines")
    assert gate(d, "output,skipped")["skipped"] == []
    d = diff(tmp_path / "case2", a, a.replace("None", "0"), "--lines")
    assert gate(d, "output,skipped")["failed"] == ["output"]


@pytest.mark.parametrize("arg", ["cls", "self"])
def test_profiler_keeps_business_arguments_but_not_method_receivers(tmp_path, arg):
    code = (
        f"def plain({arg}): return {arg}*10\n"
        "class Calc:\n"
        "    def instance(self, cls): return cls\n"
        "    @classmethod\n    def build(cls, self): return self\n"
        f"    @staticmethod\n    def apply({arg}): return {arg}\n"
        "def outer():\n    def inner(cls): return cls\n    return inner(5)\n"
        "plain(5)\nCalc().instance(5)\nCalc.build(5)\nCalc.apply(5)\nouter()\n"
    )
    d = diff(tmp_path, code, code.replace("(5)", "(6)"), "--lines")
    for key, name in [
        ("plain", arg),
        ("Calc.instance", "cls"),
        ("Calc.build", "self"),
        ("Calc.apply", arg),
        ("outer.inner", "cls"),
    ]:
        row = item(d, key)
        assert row["base"]["input"] == {name: 5} and row["target"]["input"] == {name: 6}
        assert (
            row["io_diff"]["input_changed"]
            and row["node_id"] not in d["diagnostics"]["same_input_drift"]
        )
    assert gate(d, "input")["failed"] == ["input"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "container,indent,invoke",
    [("class C:", "    ", ""), ("def prepare():", "    ", "prepare()\n")],
)
def test_first_statement_can_itself_be_decorated(tmp_path, mode, container, indent, invoke):
    source = (
        "def wrap(v): return lambda f:f\n"
        f"{container}\n{indent}@wrap(42)\n{indent}def price(): return 1\n{invoke}"
    )
    d = diff(tmp_path, source, source.replace("42", "43"), mode)
    (edit,) = d["code_changes"]
    owner = "C" if container.startswith("class") else "prepare"
    assert edit["node_id"] == "case.py::" + owner
    assert edit["bindings_after"] == [[3, "decorator", owner + ".price"]]
    assert edit["hit_after"] == [3]
    assert gate(d, "uncovered,skipped")["failed"] == []


@pytest.mark.parametrize("mode", MODES)
def test_multiline_default_has_a_real_hit_or_an_explicit_unknown(tmp_path, mode):
    source = "def price(\n    rate=5,\n):\n    return rate\nprice()\n"
    d = diff(tmp_path, source, source.replace("=5", "=6"), mode)
    (edit,) = d["code_changes"]
    assert edit["after_lines"] == [2]
    assert edit["bindings_after"] == [[2, "definition", "price"]]
    assert not gate(d, "uncovered")["failed"]
    d["gate"] = gate(d, "uncovered,skipped")
    evidence = impact(d)["edits"][0]
    if edit["hit_after"]:
        assert edit["hit_after"] == [2] and evidence["observation"] == "hit"
        assert not d["gate"]["failed"]
    else:
        # In CPython 3.14 constant defaults can be folded into the def event.
        assert edit["unknown_after"] == [2]
        assert evidence["observation"] == "unknown" and evidence["missed_lines"] is None
        assert d["gate"]["failed"] == ["skipped"]


@pytest.mark.parametrize("mode", MODES)
def test_unknown_and_cold_lines_in_the_same_scope_are_distinguished(tmp_path, mode):
    source = (
        "def f(enabled):\n"
        "    if enabled:\n        return 11\n"
        "    return '''hello\nold\nworld'''\nf(False)\n"
    )
    d = diff(tmp_path, source, source.replace("11", "12").replace("old", "new"), mode)
    (edit,) = d["code_changes"]
    assert edit["after_lines"] == [3, 5] and edit["unknown_after"] == [5]
    d["gate"] = gate(d, "uncovered,skipped")
    assert d["gate"]["failed"] == ["uncovered"] and not d["gate"]["skipped"]
    clue = impact(d)["edits"][0]
    assert clue["missed_lines"] == [3] and clue["unknown_lines"] == [5]


def test_implicit_class_cell_is_not_sampled_as_a_business_value(tmp_path):
    a = "class C:\n    def m(self): return __class__.__name__\nC().m()\n"
    d = diff(tmp_path, a, a, "--lines")
    for name in ("C", "case.py"):
        row = item(d, name)["base"]
        assert row["profile"]["io_count"] == 0 and row["input"] is row["output"] is None
        assert not row.get("capture_warnings")
    assert not d["warnings"] and not gate(d, "output,skipped")["failed"]


def test_legacy_index_is_readable_but_cannot_be_used_for_new_source_gates(tmp_path):
    a = capture(tmp_path, "def f(a=4): return a\nf()\n", "--lines", 0)
    b = capture(tmp_path, "def f(a=4): return a+1\nf()\n", "--lines", 1)
    for row in a["nodes"]:
        row["profile"].pop("scope")
        row["profile"]["code_hash"] = "legacy"
        for symbol in row.get("source_index", []):
            symbol.pop("scope")
            symbol.pop("bindings", None)
            symbol["hash"] = "legacy"
    for left, right in ((a, b), (b, a)):
        d = compare(left, right, min_delta_ms=500)
        assert "SOURCE_INDEX_MISMATCH" in d["warnings"]
        assert not d["code_changes"] and not any("code_changed" in n["reasons"] for n in d["nodes"])
        assert d["summary"]["output_drifts"] == 1
        assert gate(d, "code,uncovered,output")["skipped"] == ["code", "uncovered"]
        assert gate(d, "code,uncovered,output,skipped")["failed"] == ["output", "skipped"]
        assert not item(d, "case.py")["io_diff"]["output_comparable"]


def test_generator_cannot_hide_behind_an_unrelated_helper(tmp_path):
    a = "def ok(): return 1\ndef prices(): yield 5\nok()\nlist(prices())\n"
    d = diff(tmp_path, a, a.replace("5", "6"), "--lines")
    assert gate(d, "output,skipped")["failed"] == ["skipped"]
    d = diff(tmp_path / "other", a, a.replace("return 1", "return 2"), "--lines")
    assert gate(d, "output,skipped")["failed"] == ["output"]


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_auto_capture_rebases_gaps_by_entry_order_and_respects_sample_prefix(tmp_path, limit):
    def collect(label, value, count):
        path = tmp_path / "worker.py"
        path.write_text(
            "def inner(x):\n"
            f"    return {{'large': 'x'*5000, 'fee': {value} if x == 0 else x}}\n"
            "for i in range(3): inner(i)\n"
        )
        assert (
            main(
                [
                    "run",
                    "--io",
                    "--io-limit",
                    str(count),
                    "--label",
                    label,
                    "--dir",
                    str(tmp_path),
                    str(path),
                ]
            )
            == 0
        )
        return load_run(next((tmp_path / label).glob("*.jsonl")))

    a = collect("before", 0, limit)
    b = collect("after", 600, 3)
    for left, right in [(a, b), (b, a)]:
        d = compare(left, right)
        row = item(d, "inner")
        assert row["io_diff"]["comparable"] and not row["io_diff"]["output_comparable"]
        assert [op["path"] for op in row["io_diff"]["output_ops"]] == ["/0/fee"]
        assert gate(d, "output,skipped")["failed"] == ["output"]
    assert b["nodes"][1]["capture_gaps"]["output"] == ["/0/large", "/1/large", "/2/large"]


def test_malformed_profile_evidence_rejected(tmp_path):
    from copy import deepcopy

    from tracediff import TraceError

    original = capture(tmp_path, "def f(x=1): return x\nf()\n", "--lines", 0)
    for attr, bad in [
        ("scope", "unrecognized"),
        ("bindings", "bad"),
        ("bindings", [[True, "definition", "f"]]),
        ("bindings", [[1, "method", "f"]]),
        ("bindings", [[1, "definition", ""]]),
        ("bindings", [[1, "definition", "f"]] * 2),
        ("bindings", [[3, "definition", "f"]]),
    ]:
        bad_run = deepcopy(original)
        bad_run["nodes"][0]["source_index"][0][attr] = bad
        with pytest.raises(TraceError, match="invalid source"):
            compare(original, bad_run)
    for attr, bad in [
        ("scope", "incorrect"),
        ("unobservable_lines", [True]),
        ("unobservable_lines", [2, 1]),
    ]:
        bad_run = deepcopy(original)
        bad_run["nodes"][0]["profile"][attr] = bad
        with pytest.raises(TraceError, match="invalid profile"):
            compare(original, bad_run)
