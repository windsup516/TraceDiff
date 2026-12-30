"""Merge two valid DAGs without hiding historical edges in the report."""

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from .validation import parents


def _edges(index):
    return {(p, k) for k, n in index.items() for p in parents(n)}


def merge_edges(left, right):
    before, after = _edges(left), _edges(right)
    union = before | after
    children = defaultdict(set)
    # Fast path: one linear check for the common case where the union is still acyclic.
    graph = TopologicalSorter()
    for a, b in sorted(union):
        graph.add(b, a)
    skipped = set()
    try:
        graph.prepare()
    except CycleError:
        for a, b in after:
            children[a].add(b)
        for a, b in sorted(before - after):
            stack, seen = [b], set()
            while stack:
                item = stack.pop()
                if item == a:
                    skipped.add((a, b))
                    break
                if item not in seen:
                    seen.add(item)
                    stack.extend(children[item])
            else:
                children[a].add(b)
    return [
        {
            "source": a,
            "target": b,
            "status": "removed"
            if (a, b) not in after
            else "added"
            if (a, b) not in before
            else "unchanged",
            "layout": (a, b) not in skipped,
        }
        for a, b in sorted(union)
    ]
