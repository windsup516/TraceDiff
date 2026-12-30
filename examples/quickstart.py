"""Run from the repository root with python3 -m examples.quickstart."""

from tracediff import compare, load_run, trace_node, trace_run


@trace_node("Normalize", node_id="normalize")
def normalize(text, *, trim):
    return text.strip() if trim else text


def record(version):
    with trace_run(version, case_id="message", strict=True) as run:
        normalize(" Hello ", trim=(version == "v2"))
    return run.path


if __name__ == "__main__":
    a, b = record("v1"), record("v2")
    result = compare(load_run(a), load_run(b))
    print(result["nodes"][0]["io_diff"]["output_ops"])
    print(f"python3 -m tracediff diff {a} {b}")
