"""Resolve provisional OTLP ordinals across a pair of already validated exports.

Only the importer supplies otel_key. Explicit IDs are identities, not candidates.
Input tokens never enter a node ID, warning or human report; outputs are never keys.
"""

from collections import Counter, defaultdict, deque

from .validation import TraceError


def spare_id(key, reserved, counts):
    """Skip real names like 'lookup#2' and explicit IDs, including on insertion."""
    while True:
        counts[key] += 1
        candidate = f"{key}#{counts[key] + 1}"
        if len(candidate) > 512:
            raise TraceError("INVALID_NODE_ID", "Use shorter OTLP names or explicit IDs")
        if candidate not in reserved:
            reserved.add(candidate)
            return candidate


def _token(value):
    # Follow the I/O comparison contract: object order is irrelevant, lists
    # are ordered, 1 == 1.0 but True != 1. Reject incomplete keys as a whole.
    if isinstance(value, dict):
        return ("object", tuple((k, _token(v)) for k, v in sorted(value.items())))
    if isinstance(value, list):
        return ("list", tuple(map(_token, value)))
    if isinstance(value, str) and "[REDACTED]" in value:
        raise ValueError
    if isinstance(value, bool):
        return ("bool", value)
    return value


def _input(n):
    if n["input"] is None or n.get("otel_input_incomplete"):
        return None
    try:
        return _token(n["input"])
    except ValueError:
        return None


def _groups(index):
    all_groups = defaultdict(list)
    children = defaultdict(lambda: defaultdict(list))
    for key, n in index.items():
        # A tuple keeps an explicit ID out of a generated group's namespace.
        group = ("auto", n["otel_key"]) if "otel_key" in n else ("explicit", key)
        all_groups[group].append(key)
        children[n["parent_id"]][group].append(key)
    return all_groups, children


def align_otel(left, right):
    """Return projected copies, preserving the input runs and both original IDs."""
    a, children_a = _groups(left)
    b, children_b = _groups(right)
    paired = {}
    used = set()
    pending = deque([(None, None)])
    methods = {}
    inputs_a = {}
    inputs_b = {}

    def match(x, y, method):
        paired[y] = x
        used.add(x)
        if method:
            methods[x] = {"method": method, "base_node_id": x, "target_node_id": y}
        if method != "position":
            pending.append((x, y))

    def unique_inputs(xs, ys, method):
        counts = Counter(inputs_a[x] for x in xs)
        other = Counter(inputs_b[y] for y in ys)
        unique = {inputs_b[y]: y for y in ys if other[inputs_b[y]] == 1}
        for x in xs:
            token = inputs_a[x]
            if token is not None and counts[token] == 1 and token in unique:
                match(x, unique[token], method)

    # First fix all explicit / singleton anchors, then globally unique inputs.
    # A moved call still exposes a changed parent rather than becoming a new call.
    for group, xs in a.items():
        ys = b.get(group)
        if not ys:
            continue
        if len(xs) == len(ys) == 1:
            match(xs[0], ys[0], None)
        else:
            inputs_a.update((x, _input(left[x])) for x in xs)
            inputs_b.update((y, _input(right[y])) for y in ys)
            unique_inputs(xs, ys, "input")

    # Only a resolved parent may disambiguate its children. A queue avoids
    # recursion on deep traces. Inspect each sibling group at most once.
    fallback = []
    while pending:
        p, q = pending.popleft()
        for group, siblings in children_a.get(p, {}).items():
            peers = children_b.get(q, {}).get(group)
            if not peers:
                continue
            xs = [x for x in siblings if x not in used]
            ys = [y for y in peers if y not in paired]
            if not xs or not ys:
                continue
            if len(siblings) == len(peers) == 1:
                match(xs[0], ys[0], "parent")
            else:
                unique_inputs(xs, ys, "parent_input")
                fallback.append((xs, ys))

    # Preserve chronological rows for inspection only, not as scored matches.
    for xs, ys in fallback + [(xs, b[g]) for g, xs in a.items() if g in b]:
        remaining_a = (x for x in xs if x not in used)
        remaining_b = (y for y in ys if y not in paired)
        for x, y in zip(remaining_a, remaining_b, strict=False):
            match(x, y, "position")

    reserved = set(left) | set(right)
    counts = Counter()
    explicit = {k for index in (left, right) for k, n in index.items() if "otel_key" not in n}
    ids_a = {
        k: spare_id(n["otel_key"], reserved, counts) if k in explicit and "otel_key" in n else k
        for k, n in left.items()
    }
    occupied = set(ids_a.values())
    ids_b = {}
    for k, n in right.items():
        if k in paired:
            ids_b[k] = ids_a[paired[k]]
        elif k in occupied:
            ids_b[k] = spare_id(n["otel_key"], reserved, counts)
        else:
            ids_b[k] = k

    def project(index, ids):
        result = {}
        for k, n in index.items():
            row = {**n, "node_id": ids[k], "parent_id": ids.get(n["parent_id"])}
            if n.get("depends_on"):
                row["depends_on"] = [ids[p] for p in n["depends_on"]]
            notes = [s for s in row.pop("capture_warnings", []) if s != "POSITIONAL_ID"]
            if alignment.get(ids[k], {}).get("method") == "position":
                notes.append("POSITIONAL_ID")
            if notes:
                row["capture_warnings"] = notes
            result[ids[k]] = row
        return result

    alignment = {ids_a[k]: v for k, v in methods.items()}
    return project(left, ids_a), project(right, ids_b), alignment
