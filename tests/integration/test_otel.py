"""Language-neutral, local OTLP/JSON support. No collectors or exporters needed."""

import json
from pathlib import Path

import pytest

from tracediff import TraceError, compare
from tracediff.cli import main


def span(i, name, start, end, *, parent=None, error=False, attributes=None):
    row = {
        "traceId": "1" * 32,
        "spanId": f"{i:016x}",
        "name": name,
        "startTimeUnixNano": str(1700000000000000000 + start),
        "endTimeUnixNano": str(1700000000000000000 + end),
        "attributes": [
            {"key": k, "value": {"stringValue": v}} for k, v in (attributes or {}).items()
        ],
        "status": {"code": 2 if error else 1, "message": "unused status detail"},
    }
    if parent:
        row["parentSpanId"] = f"{parent:016x}"
    return row


def export(*steps):
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "math"}}]
                },
                "scopeSpans": [{"scope": {"name": "example"}, "spans": list(steps)}],
            }
        ]
    }


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf8")
    return path


def parse(path, *, io=False):
    from tracediff.otel import read_otel

    return read_otel(path, "base", "calculation", with_io=io)


def test_out_of_order_otlp_with_integer_precision_and_no_private_attributes(tmp_path):
    data = export(
        span(
            2,
            "solve",
            800,
            1200850,
            parent=1,
            attributes={"private": "secret value", "tracediff.input": "user data"},
        ),
        span(1, "request", 0, 2000456),
    )
    run = parse(write(tmp_path / "a.json", data))
    assert run["meta"]["duration_ms"] == 2
    assert run["meta"]["started_at"] == "2023-11-14T22:13:20.000000Z"
    child = next(n for n in run["nodes"] if n["name"] == "solve")
    assert child["latency_ms"] == 1.2 and child["start_us"] == 1
    assert child["parent_id"] == "math::request"
    assert "METADATA_ONLY" in child["capture_warnings"]
    for private in ("secret value", "user data", "unused status detail", "1" * 32):
        assert private not in json.dumps(run)


def test_explicit_identity_survives_renaming_and_changed_parent(tmp_path):
    def attr(value):
        return {
            "tracediff.node_id": "solve",
            "tracediff.input": '{"n":2}',
            "tracediff.output": json.dumps({"answer": value}),
        }

    a = export(
        span(1, "job", 0, 4000000), span(2, "a", 4000, 1504000, parent=1, attributes=attr(4))
    )
    b = export(
        span(1, "job", 0, 5000000),
        span(2, "b", 4000, 2804000, parent=3, attributes=attr(5)),
        span(3, "branch", 0, 3000000, parent=1),
    )
    before = parse(write(tmp_path / "a.json", a), io=True)
    after = parse(write(tmp_path / "b.json", b), io=True)
    result = compare(before, after)
    item = next(n for n in result["nodes"] if n["node_id"] == "solve")
    assert item["reasons"] == ["renamed", "parents_changed", "output_changed", "latency_regressed"]
    assert item["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/answer", "before": 4, "after": 5}
    ]
    assert result["summary"]["added"] == 1


def test_repeated_names_signaled_and_error_stays_visible(tmp_path):
    data = export(span(1, "step", 0, 5000), span(2, "step", 1000, 5000, parent=1, error=True))
    run = parse(write(tmp_path / "trace.json", data))
    assert len(set(n["node_id"] for n in run["nodes"])) == 2
    assert all("POSITIONAL_ID" in n["capture_warnings"] for n in run["nodes"])
    assert run["nodes"][1]["error"]["type"] == "SpanError"
    assert run["nodes"][1]["error"]["message"] == "[omitted]"
    assert run["meta"]["status"] == "ok"


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "format",
        "duration",
        "missing",
        "mixed",
        "duplicate",
        "cycle",
        "unsafe",
        "duplicate_id",
        "bad_time",
        "tags",
        "missing_id",
    ],
)
def test_reject_incomplete_and_ambiguous_exports(tmp_path, case):
    a = span(1, "parent", 0, 10)
    b = span(2, "child", 0, 10, parent=1)
    data = export(a, b)
    if case == "empty":
        data = export()
    if case == "format":
        data = {"unknown": "wrong"}
    if case == "duration":
        b["endTimeUnixNano"] = "0"
    if case == "missing":
        b["parentSpanId"] = "a" * 16
    if case == "mixed":
        b["traceId"] = "b" * 32
    if case == "duplicate":
        b["spanId"] = a["spanId"]
    if case == "cycle":
        a["parentSpanId"] = b["spanId"]
    if case == "unsafe":
        a["status"]["code"] = 7
    if case == "duplicate_id":
        a["attributes"] = b["attributes"] = [
            {"key": "tracediff.node_id", "value": {"stringValue": "same"}}
        ]
    if case == "bad_time":
        a["endTimeUnixNano"] = "1.3"
    if case == "tags":
        a["attributes"] = "incorrect"
    if case == "missing_id":
        del b["spanId"]
    with pytest.raises(TraceError):
        parse(write(tmp_path / "a.json", data))


def test_otel_cli_in_memory_and_ci(tmp_path, monkeypatch, capsys):
    from tracediff import server

    a = write(tmp_path / "a.json", export(span(1, "math", 0, 4000000)))
    b = write(tmp_path / "b.json", export(span(1, "math", 0, 6000000)))
    args = ["otel", str(a), str(b)]
    assert main([*args, "--format", "json", "--fail-on", "latency"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["delta_pct"] == 50
    calls = []
    monkeypatch.setattr(server, "serve", lambda **kw: calls.append(kw))
    assert main([*args, "--no-open"]) == 0
    cfg = calls[0]
    assert not cfg["open_browser"]
    with server.build_server(port=0, catalog=cfg["catalog"]) as srv:
        listing = srv.catalog.listing()
        assert not listing["demo"]
        assert (listing["base"], listing["target"]) == ("otel-base", "otel-target")
    assert not list(Path(tmp_path).glob("*.jsonl"))


def test_documented_otlp_exports_are_language_neutral(capsys):
    folder = Path(__file__).resolve().parents[2] / "examples" / "otel"
    args = ["otel", str(folder / "before.json"), str(folder / "after.json")]
    assert main([*args, "--format", "json", "--fail-on", "latency"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["added"] == 1
    assert data["summary"]["output_drifts"] == 0
    assert data["summary"]["latency_regressions"] == 1
    assert main([*args, "--io", "--format", "json", "--fail-on", "output"]) == 1
    full = json.loads(capsys.readouterr().out)
    assert full["summary"]["output_drifts"] == 2
    solve = next(n for n in full["nodes"] if n["node_id"] == "route")
    assert solve["latency"]["delta_ms"] == 12
    assert solve["io_diff"]["output_ops"][0]["path"] == "/distance_m"


def lookup(i, value, answer, *, parent=None, key=None, start=None, ms=5, error=False):
    attrs = {"tracediff.input": json.dumps(value), "tracediff.output": json.dumps(answer)}
    if key:
        attrs["tracediff.node_id"] = key
    start = i * 10_000_000 if start is None else start
    return span(
        i, "lookup", start, start + ms * 1_000_000, parent=parent, error=error, attributes=attrs
    )


def otel_pair(tmp_path, left, right, *, io=True):
    from tracediff.otel import read_otel

    return tuple(
        read_otel(write(tmp_path / (label + ".json"), export(*spans)), label, "orders", with_io=io)
        for label, spans in (("before", left), ("after", right))
    )


@pytest.mark.parametrize("drift", [False, True])
def test_reordered_duplicates_detect_only_real_drift(tmp_path, drift):
    from copy import deepcopy

    a, b = otel_pair(
        tmp_path,
        [
            lookup(1, {"order": "order-A-72", "items": [1, 2]}, 100),
            lookup(2, {"order": "order-B-32"}, 200, ms=10),
        ],
        [
            lookup(5, {"order": "order-B-32"}, 206 if drift else 200, ms=10),
            lookup(6, {"items": [1.0, 2], "order": "order-A-72"}, 100),
        ],
    )
    prior = deepcopy((a, b))
    d = compare(a, b)
    assert d["summary"]["changed"] == d["summary"]["output_drifts"] == int(drift)
    assert d["summary"]["input_drifts"] == d["summary"]["latency_regressions"] == 0
    assert "AMBIGUOUS_ALIGNMENT" not in d["warnings"]
    for item in d["nodes"]:
        assert item["alignment"]["method"] == "input"
        assert item["base"]["input"] == item["target"]["input"]
        assert "order-" not in json.dumps([item["node_id"], item["alignment"]])
        assert "POSITIONAL_ID" not in item["target"].get("capture_warnings", [])
    if drift:
        changed = next(n for n in d["nodes"] if n["io_diff"]["output_changed"])
        assert changed["target"]["input"] == {"order": "order-B-32"}
        assert changed["io_diff"]["output_ops"] == [
            {"op": "replace", "path": "", "before": 200, "after": 206}
        ]
        assert d["diagnostics"]["same_input_drift"] == [changed["node_id"]]
    assert (a, b) == prior
    assert compare(b, a)["summary"]["changed"] == int(drift)


def test_insertion_and_parent_remapping_preserve_unrelated_pairs(tmp_path):
    a, b = otel_pair(
        tmp_path,
        [lookup(1, "A", 1), span(2, "detail", 1, 2, parent=1), lookup(3, "B", 2)],
        [
            lookup(4, "C", 3),
            lookup(5, "B", 2),
            lookup(6, "A", 1),
            span(7, "detail", 3, 4, parent=6),
        ],
    )
    d = compare(a, b)
    assert d["summary"]["added"] == 1 and d["summary"]["changed"] == 0
    assert d["summary"]["edges_added"] == d["summary"]["edges_removed"] == 0
    assert next(n for n in d["nodes"] if n["status"] == "added")["target"]["input"] == "C"
    assert len({n["node_id"] for n in d["nodes"]}) == 4
    assert compare(b, a)["summary"]["removed"] == 1


def test_single_to_multiple_preserves_the_existing_input(tmp_path):
    d = compare(*otel_pair(tmp_path, [lookup(1, "B", 2)], [lookup(2, "A", 1), lookup(3, "B", 2)]))
    assert d["summary"]["added"] == 1 and d["summary"]["changed"] == 0
    assert next(n for n in d["nodes"] if n["status"] == "unchanged")["target"]["input"] == "B"


def test_repeated_children_use_resolved_parent_without_private_attributes(tmp_path):
    a, b = otel_pair(
        tmp_path,
        [
            span(10, "cart", 0, 90),
            span(20, "profile", 0, 90),
            lookup(1, "A", 1, parent=10),
            lookup(2, "B", 2, parent=20, ms=45),
        ],
        [
            span(30, "cart", 0, 90),
            span(40, "profile", 0, 90),
            lookup(3, "B", 2, parent=40, ms=45),
            lookup(4, "A", 1, parent=30),
        ],
        io=False,
    )
    d = compare(a, b)
    assert d["summary"]["changed"] == d["summary"]["edges_added"] == 0
    assert {n["alignment"]["method"] for n in d["nodes"] if n["name"] == "lookup"} == {"parent"}
    assert all(n["target"]["input"] is None for n in d["nodes"])


def test_repeated_parent_and_child_cohorts_are_matched_recursively(tmp_path):
    def tree(reverse):
        nodes = []
        for k, batch in enumerate(["beta", "alpha"] if reverse else ["alpha", "beta"]):
            base = 10 * k + 1
            nodes.append(
                span(
                    base,
                    "batch",
                    k,
                    100,
                    attributes={"tracediff.input": batch, "tracediff.output": "true"},
                )
            )
            for j, item in enumerate(["Y", "X"] if reverse else ["X", "Y"]):
                nodes.append(lookup(base + j + 1, item, batch + item, parent=base, start=30))
        return nodes

    d = compare(*otel_pair(tmp_path, tree(False), tree(True)))
    assert d["summary"]["changed"] == d["summary"]["edges_removed"] == 0
    assert {n["alignment"]["method"] for n in d["nodes"] if n["name"] == "lookup"} == {
        "parent_input"
    }


def test_parent_movement_not_hidden_by_input_matched_spans(tmp_path):
    roots = [span(10, "root", 0, 10), span(20, "other", 0, 10)]
    a, b = otel_pair(
        tmp_path,
        [*roots, lookup(1, "A", 10, parent=10), lookup(2, "B", 20, parent=10)],
        [*roots, lookup(3, "B", 20, parent=10), lookup(4, "A", 10, parent=20)],
    )
    d = compare(a, b)
    assert [n["reasons"] for n in d["nodes"] if n["reasons"]] == [["parents_changed"]]


def test_explicit_id_beats_inferred_matches_even_if_outputs_swap(tmp_path):
    a, b = otel_pair(
        tmp_path,
        [lookup(1, "A", 1, key="first"), lookup(2, "B", 2, key="second")],
        [lookup(3, "B", 2, key="first"), lookup(4, "A", 1, key="second")],
    )
    d = compare(a, b)
    assert d["summary"]["input_drifts"] == d["summary"]["output_drifts"] == 2
    assert [n["node_id"] for n in d["nodes"]] == ["first", "second"]


@pytest.mark.parametrize(
    "values",
    [
        ("retry", "retry"),
        (None, None),
        ({"password": "hidden1", "item": "A"}, {"password": "hidden2", "item": "B"}),
        (["x" * 70000], ["y" * 70000]),
    ],
)
def test_ambiguous_retries_are_not_aligned_by_output_or_unreliable_input(tmp_path, values):
    from tracediff.report import gate

    x, y = values
    a, b = otel_pair(
        tmp_path,
        [lookup(1, x, 1), lookup(2, y, 2, ms=15)],
        [lookup(3, y, 2, ms=15), lookup(4, x, 1, error=True)],
    )
    d = compare(a, b)
    assert "AMBIGUOUS_ALIGNMENT" in d["warnings"]
    assert d["summary"]["error"] == 1 and not d["summary"]["latency_regressions"]
    assert not d["summary"]["output_drifts"]
    assert all(n["alignment"]["method"] == "position" for n in d["nodes"])
    assert all(not n["io_diff"]["comparable"] and not n["exact_match"] for n in d["nodes"])
    assert gate(d, "warning,error,latency")["failed"] == ["error", "warning"]
    assert d["nodes"][0]["target"]["output"] == 2  # raw values are not silently paired by result


def test_partial_matches_do_not_hide_visible_slowdown_or_swapped_outputs(tmp_path):
    a, b = otel_pair(
        tmp_path,
        [lookup(1, "A", 1), lookup(2, "B", 2), lookup(3, "retry", 3), lookup(4, "retry", 4)],
        [lookup(5, "retry", 4), lookup(6, "retry", 3), lookup(7, "B", 1, ms=30), lookup(8, "A", 2)],
    )
    d = compare(a, b)
    assert d["summary"]["output_drifts"] == 2
    assert d["summary"]["latency_regressions"] == 1
    assert "AMBIGUOUS_ALIGNMENT" in d["warnings"]


def test_repeated_names_do_not_claim_reserved_suffixes(tmp_path):
    data = export(
        lookup(1, "x", 1),
        lookup(2, "y", 2),
        span(3, "lookup#2", 0, 10),
        lookup(4, "z", 3, key="math::lookup#3"),
    )
    a = parse(write(tmp_path / "a.json", data), io=True)
    assert len({n["node_id"] for n in a["nodes"]}) == 4
    assert compare(a, a)["summary"]["changed"] == 0


def test_reordered_query_cli_exit_codes_and_no_input_in_markdown(tmp_path, capsys):
    left = [lookup(1, "private-A", 1), lookup(2, "private-B", 2)]
    right = [lookup(3, "private-B", 2), lookup(4, "private-A", 1)]
    otel_pair(tmp_path, left, right)
    cmd = [
        "otel",
        str(tmp_path / "before.json"),
        str(tmp_path / "after.json"),
        "--io",
        "--fail-on",
        "input,output",
    ]
    assert main([*cmd, "--format", "markdown"]) == 0
    output = capsys.readouterr().out
    assert "private-" not in output and "input" in output
    right[0] = lookup(3, "private-B", 7)
    otel_pair(tmp_path, left, right)
    assert main([*cmd, "--format", "json"]) == 1
    assert json.loads(capsys.readouterr().out)["gate"]["failed"] == ["output"]


def test_explicit_id_wins_even_when_it_is_an_automatic_name(tmp_path):
    spans = [lookup(1, "x", 10), lookup(2, "y", 20, key="math::lookup")]
    a, b = otel_pair(tmp_path, spans, list(reversed(spans)))
    assert {n["node_id"]: n["input"] for n in a["nodes"]} == {
        "math::lookup": "y",
        "math::lookup#2": "x",
    }
    assert compare(a, b)["summary"]["changed"] == 0


def test_id_matching_does_not_coerce_bools_to_numbers(tmp_path):
    d = compare(
        *otel_pair(
            tmp_path,
            [lookup(1, True, "ok"), lookup(2, 1, "number")],
            [lookup(3, 1.0, "number"), lookup(4, True, "ok")],
        )
    )
    assert d["summary"]["changed"] == 0 and "AMBIGUOUS_ALIGNMENT" not in d["warnings"]


def test_ambiguous_cannot_silently_pass_a_strict_policy(tmp_path):
    from tracediff.report import gate, report

    d = compare(
        *otel_pair(
            tmp_path,
            [lookup(1, "retry", 0), lookup(2, "retry", 0)],
            [lookup(3, "retry", 0), lookup(4, "retry", 0)],
        )
    )
    d["gate"] = gate(d, "output,latency")
    assert "PASS" not in report(d)
    assert d["gate"]["skipped"] == ["latency", "output"]
    assert gate(d, "ambiguous")["failed"] == ["ambiguous"]
    assert d["summary"]["ambiguous"] == 2
    assert all(n["status"] == "unresolved" for n in d["nodes"])


def test_ambiguous_failure_cannot_be_reported_as_recovered(tmp_path):
    d = compare(
        *otel_pair(
            tmp_path,
            [lookup(1, "retry", 0, error=True), lookup(2, "retry", 0)],
            [lookup(3, "retry", 0), lookup(4, "retry", 0, error=True)],
        )
    )
    assert d["summary"]["error"] == 1
    assert not any("recovered" in n["reasons"] for n in d["nodes"])


def test_unresolved_parents_cannot_invent_a_topology_failure(tmp_path):
    from tracediff.report import gate

    def tree(reverse):
        return [
            lookup(1, "retry", 1),
            lookup(2, "retry", 2),
            span(3, "tax", 0, 10, parent=2 if reverse else 1),
            span(4, "price", 0, 10, parent=1 if reverse else 2),
        ]

    a, b = otel_pair(tmp_path, tree(False), tree(True))
    d = compare(a, b)
    assert d["summary"]["changed"] == 0
    assert d["summary"]["edges_added"] == d["summary"]["edges_removed"] == 0
    assert d["summary"]["unscored_edges"] == len(d["edges"]) == 4
    assert all(e["scored"] is False for e in d["edges"])
    assert gate(d, "topology")["skipped"] == ["topology"]
    assert not gate(d, "topology")["failed"]
    assert not any(n["exact_match"] for n in d["nodes"])
    fixed_roots = [span(10, "left", 0, 60), span(11, "right", 0, 60)]
    d = compare(
        *otel_pair(
            tmp_path,
            [*tree(False), *fixed_roots, span(12, "stable", 0, 15, parent=10)],
            [*tree(True), *fixed_roots, span(12, "stable", 0, 15, parent=11)],
        )
    )
    assert d["summary"]["edges_added"] == d["summary"]["edges_removed"] == 1
    assert gate(d, "topology")["failed"] == ["topology"]
    assert not gate(d, "topology")["skipped"]


def test_otlp_trends_never_silently_compare_provisional_ordinals(tmp_path):
    from tracediff import trends
    from tracediff.storage.repository import Catalog

    a, b = otel_pair(
        tmp_path, [lookup(1, "A", 1), lookup(2, "B", 2)], [lookup(3, "B", 2), lookup(4, "A", 1)]
    )
    store = Catalog.pair(a, b)
    with pytest.raises(TraceError) as exc:
        trends(store.cohort("before", "orders", 5), store.cohort("after", "orders", 5))
    assert exc.value.code == "UNSTABLE_OTLP_IDS"
    a, b = otel_pair(
        tmp_path,
        [lookup(1, "A", 1, key="a"), lookup(2, "B", 2, key="b")],
        [lookup(3, "B", 2, key="b"), lookup(4, "A", 1, key="a")],
    )
    assert len(trends([a], [b])["nodes"]) == 2


def test_impact_for_otlp_reorder_uses_only_non_payload_identity(tmp_path, capsys):
    otel_pair(
        tmp_path,
        [lookup(1, "private_A", 3), lookup(2, "private_B", 4)],
        [lookup(3, "private_B", 12), lookup(4, "private_A", 3)],
    )
    args = [
        "otel",
        str(tmp_path / "before.json"),
        str(tmp_path / "after.json"),
        "--format",
        "impact",
        "--io",
        "--fail-on",
        "input,output,uncovered",
    ]
    assert main(args) == 1
    text = capsys.readouterr().out
    assert "private_" not in text
    d = json.loads(text)
    assert d["summary"]["output_drifts"] == 1
    assert d["gate"]["failed"] == ["output"] and d["gate"]["skipped"] == ["uncovered"]
    assert len(d["findings"]) == 1 and d["findings"][0]["same_recorded_input"]


def test_otlp_output_gaps_do_not_invalidate_alignment_or_hide_a_visible_edit(tmp_path):
    from tracediff.report import gate

    a, b = otel_pair(
        tmp_path,
        [lookup(1, "A", {"large": "x" * 70000, "fee": 0}), lookup(2, "B", 1)],
        [lookup(3, "B", 1), lookup(4, "A", {"large": "x" * 70000, "fee": 600})],
    )
    d = compare(a, b)
    n = next(x for x in d["nodes"] if x["base"]["input"] == "A")
    assert n["base"]["capture_gaps"] == {"output": ["/large"]}
    assert n["alignment"]["method"] == "input"
    assert n["io_diff"]["comparable"] and not n["io_diff"]["output_comparable"]
    assert n["io_diff"]["output_ops"] == [
        {"op": "replace", "path": "/fee", "before": 0, "after": 600}
    ]
    assert gate(d, "output,skipped")["failed"] == ["output"]


@pytest.mark.parametrize("field", ["input", "output"])
@pytest.mark.parametrize("omit_both", [False, True])
def test_partial_otlp_never_uses_another_spans_complete_fields_as_proof(tmp_path, field, omit_both):
    from tracediff.report import gate

    route = lookup(3, None, None, key="route")
    route["attributes"] = [
        a
        for a in route["attributes"]
        if a["key"] == "tracediff.node_id" or (not omit_both and a["key"] != "tracediff." + field)
    ]
    left, right = otel_pair(
        tmp_path,
        [lookup(1, None, None, key="route"), lookup(2, "ok", 1, key="helper")],
        [route, lookup(4, "ok", 1, key="helper")],
    )
    for a, b in ((left, right), (right, left)):
        d = compare(a, b)
        io = next(n["io_diff"] for n in d["nodes"] if n["node_id"] == "route")
        assert io[field + "_incomplete"] and not io[field + "_changed"]
        rule = gate(d, "input,output,skipped")
        assert rule["failed"] == ["skipped"]
        assert rule["skipped"] == (["input", "output"] if omit_both else [field])
    right["nodes"][1]["output"] = 42
    if field == "output":
        assert gate(compare(left, right), "output,skipped")["failed"] == ["output"]


def test_missing_otlp_output_keeps_the_alignment_input(tmp_path):
    from tracediff.report import gate

    partial = lookup(4, "A", 1)
    partial["attributes"].pop()
    a, b = otel_pair(tmp_path, [lookup(1, "A", 1), lookup(2, "B", 2)], [lookup(3, "B", 2), partial])
    d = compare(a, b)
    assert all(n["alignment"]["method"] == "input" for n in d["nodes"])
    assert not d["summary"]["output_drifts"]
    assert gate(d, "input,output,skipped")["skipped"] == ["output"]


def test_output_can_be_checked_when_only_inputs_are_missing(tmp_path):
    from tracediff.report import gate

    span_a, span_b = lookup(1, "secret", None), lookup(2, "secret", 0)
    for item in (span_a, span_b):
        item["attributes"].pop(0)
    d = compare(*otel_pair(tmp_path, [span_a], [span_b]))
    assert d["summary"]["output_drifts"] == 1
    assert gate(d, "input,output,skipped")["failed"] == ["output", "skipped"]
    assert gate(d, "input,output,skipped")["skipped"] == ["input"]


def test_ambiguous_missing_payload_is_not_hidden_by_an_unrelated_match(tmp_path):
    from tracediff.report import gate

    a = [lookup(1, "same", 0), lookup(2, "same", 0), lookup(3, "ok", 0, key="known")]
    b = [lookup(4, "same", 0), lookup(5, "same", 0), lookup(6, "ok", 0, key="known")]
    b[1]["attributes"].pop()
    result = compare(*otel_pair(tmp_path, a, b))
    assert result["summary"]["ambiguous"] == 2
    assert gate(result, "output,skipped")["skipped"] == ["output"]


@pytest.mark.parametrize("helper_ms,expected", [(5, []), (20, ["latency"])])
def test_unscored_retries_do_not_pass_a_strict_latency_gate(tmp_path, capsys, helper_ms, expected):
    a = [lookup(1, "retry", 1), lookup(2, "retry", 1), lookup(3, "ok", 1, key="helper")]
    b = [
        lookup(4, "retry", 1, ms=30),
        lookup(5, "retry", 1),
        lookup(6, "ok", 1, key="helper", ms=helper_ms),
    ]
    before, after = write(tmp_path / "a.json", export(*a)), write(tmp_path / "b.json", export(*b))
    args = ["otel", str(before), str(after), "--io", "--format", "impact"]
    assert main([*args, "--fail-on", "latency,skipped"]) == bool(expected)
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["ambiguous"] == 2
    assert result["gate"]["skipped"] == []
    assert result["gate"]["failed"] == expected


def test_strict_missing_evidence_identifies_the_node_not_its_payload(tmp_path, capsys):
    complete = [lookup(1, "private-a", 30, key="helper"), lookup(2, "private-b", 1, key="route")]
    a = write(tmp_path / "a.json", export(*complete))
    complete[1]["attributes"] = [
        attr for attr in complete[1]["attributes"] if attr["key"] != "tracediff.output"
    ]
    b = write(tmp_path / "b.json", export(*complete))
    for mode in ("text", "impact", "json"):
        args = ["otel", str(a), str(b), "--io", "--format", mode, "--fail-on", "output,skipped"]
        assert main(args) == 1
        out = capsys.readouterr().out
        if mode == "text":
            assert "Unverified output: route" in out and "Unverified output: helper" not in out
        else:
            assert json.loads(out)["gate"]["unverified_io"] == {
                "output": {"count": 1, "nodes": ["route"]}
            }
        if mode != "json":
            assert "private-" not in out


def test_otlp_fine_decimal_is_not_silently_rounded_before_input_alignment(tmp_path):
    from tracediff.report import gate

    billing = lookup(1, 0.1, 12, key="bill")
    candidate = lookup(2, 0.1, 12, key="bill")
    candidate["attributes"][0]["value"]["stringValue"] = "0.10000000000000001"
    left, right = otel_pair(tmp_path, [billing], [candidate])
    assert right["nodes"][0]["capture_gaps"] == {"input": [""]}
    assert gate(compare(left, right), "input,output,skipped")["skipped"] == ["input"]


def test_otel_ci_shortcut_does_not_need_format_or_start_a_server(tmp_path, capsys, monkeypatch):
    from tracediff import server

    monkeypatch.setattr(server, "serve", lambda **kw: pytest.fail("CI must not start a server"))
    original = Path(__file__).resolve().parents[2] / "examples" / "otel" / "before.json"
    data = json.loads(original.read_text())
    route = data["resourceSpans"][0]["scopeSpans"][0]["spans"][1]
    route["attributes"] = [x for x in route["attributes"] if x["key"] != "tracediff.output"]
    target = write(tmp_path / "after.json", data)
    strict = ["--io", "--fail-on", "output,skipped"]
    assert main(["otel", str(original), str(original), *strict]) == 0
    assert "Gate: PASS" in capsys.readouterr().out
    cmd = ["otel", str(original), str(target), *strict]
    assert main(cmd) == 1
    out = capsys.readouterr().out
    assert "Unverified output: route" in out and "SKIPPED · output" in out
    assert "Gate: FAILED" in out and "distance_m" not in out
    assert main([*cmd, "--format", "web"]) == 2
    assert "INVALID_FORMAT" in capsys.readouterr().err
    assert main(["otel", str(original), str(target), "--max-total-ms", "0"]) == 1
    assert "max_total_ms" in capsys.readouterr().out
