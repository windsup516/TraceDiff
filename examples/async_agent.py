"""Concurrent retrieval and a join. No external APIs or credentials."""

import asyncio

from tracediff import trace_node, trace_run


@trace_node("Knowledge base", node_id="docs", parent_id="request")
async def docs(topic):
    await asyncio.sleep(0.01)
    return {"document": f"Guide for {topic}"}


@trace_node("Recent history", node_id="history", parent_id="request")
async def history(topic):
    await asyncio.sleep(0.02)
    return {"history": [topic]}


async def main():
    for version in ("v1", "v2"):
        with trace_run(version, case_id="retrieval", directory=".tracediff/async", strict=True):
            with trace_node("Request", node_id="request") as span:
                topic = span.set_output("search")
            document, memory = await asyncio.gather(docs(topic), history(topic))
            with trace_node(
                "Compose", node_id="compose", parent_id="docs", depends_on=["history"]
            ) as span:
                span.set_input({**document, **memory})
                span.set_output(document["document"] + (" (saved)" if version == "v2" else ""))
    print("python3 -m tracediff serve --dir .tracediff/async")


if __name__ == "__main__":
    asyncio.run(main())
