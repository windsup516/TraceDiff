from graphlib import TopologicalSorter

import pytest


@pytest.mark.parametrize(
    "left,right,changed,added,removed",
    [
        pytest.param("A AB", "A AB", {}, [], [], id="T01"),
        pytest.param(
            "A AB",
            "A AX XB",
            {"X": "added", "B": "changed"},
            ["AX", "XB"],
            ["AB"],
            id="T02",
        ),
        pytest.param(
            "A AX XB",
            "A AB",
            {"X": "removed", "B": "changed"},
            ["AB"],
            ["AX", "XB"],
            id="T03",
        ),
        pytest.param("A B AC", "A B BC", {"C": "changed"}, ["BC"], ["AC"], id="T04"),
        pytest.param(
            "A AB BC",
            "A AX XB BC",
            {"X": "added", "B": "changed"},
            ["AX", "XB"],
            ["AB"],
            id="T05",
        ),
        pytest.param("A AB", "A AB AC", {"C": "added"}, ["AC"], [], id="T06"),
        pytest.param("A B ABC", "A B BAC", {}, [], [], id="T07"),
        pytest.param(
            "A AB", "B BA", {"A": "changed", "B": "changed"}, ["BA"], ["AB"], id="T08"
        ),
        pytest.param("A B", "A B", {}, [], [], id="T09"),
    ],
)
def test_topology(node, run, left, right, changed, added, removed):
    from tracediff.engine import compare

    def graph(spec):
        return run(
            *(
                node(s[-1], s[0] if len(s) > 1 else None, depends_on=list(s[1:-1]))
                for s in spec.split()
            )
        )

    diff = compare(graph(left), graph(right))
    assert {
        n["node_id"]: n["status"] for n in diff["nodes"] if n["status"] != "unchanged"
    } == changed
    sorter = TopologicalSorter()
    for n in diff["nodes"]:
        if n["status"] == "changed":
            assert n["reasons"] == ["parents_changed"]
    for status, expected in (("added", added), ("removed", removed)):
        assert [
            e["source"] + e["target"] for e in diff["edges"] if e["status"] == status
        ] == expected
    for edge in diff["edges"]:
        if edge["layout"]:
            sorter.add(edge["target"], edge["source"])
    tuple(sorter.static_order())


@pytest.mark.parametrize(
    "spec,code",
    [
        pytest.param("CA AB BC", "CYCLE", id="T10"),
        pytest.param("AA", "SELF_REFERENCE", id="T11"),
        pytest.param("XA", "MISSING_PARENT", id="T12"),
    ],
)
def test_invalid_graph(node, run, spec, code):
    from tracediff.engine import compare, TraceError

    with pytest.raises(TraceError) as exc:
        compare(run(), run(*(node(s[1], s[0]) for s in spec.split())))
    assert exc.value.code == code
