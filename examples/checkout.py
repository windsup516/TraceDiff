"""A real calculation with a reproducible boundary regression. Amounts are integer cents.

Run: python3 -m examples.checkout
Then: python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
"""

from __future__ import annotations

import argparse

from tracediff import trace_node, trace_run

CASES = {"below-limit": [4999, 5000], "above-limit": [2501, 7500], "exact-limit": [2500, 7500]}
LIMIT = 10000


@trace_node("商品小计", node_id="subtotal", tags={"name_en": "Subtotal"})
def subtotal(prices_cents):
    return sum(prices_cents)


@trace_node(
    "订单总额",
    node_id="total",
    parent_id="shipping",
    depends_on=["subtotal"],
    tags={"name_en": "Order total"},
)
def total(subtotal_cents, fee_cents):
    return subtotal_cents + fee_cents


def checkout(prices, version):
    amount = subtotal(prices)
    with trace_node(
        "运费计算", node_id="shipping", parent_id="subtotal", tags={"name_en": "Shipping"}
    ) as span:
        span.set_input({"subtotal_cents": amount, "free_from_cents": LIMIT})
        # Candidate mistakenly excludes exactly 100.00 from the free-shipping offer.
        eligible = amount > LIMIT if version == "candidate" else amount >= LIMIT
        fee = 0 if eligible else 600
        span.set_output({"fee_cents": fee})
    return total(amount, fee)


def collect(directory, versions=("baseline", "candidate", "fixed")):
    results = {}
    for version in versions:
        results[version] = {}
        for case_id, prices in CASES.items():
            with trace_run(version, directory=directory, case_id=case_id, strict=True):
                results[version][case_id] = checkout(prices, version)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=".tracediff/checkout")
    parser.add_argument(
        "--with-fix", action="store_true", help="Include the corrected implementation"
    )
    args = parser.parse_args()
    versions = ["baseline", "candidate"] + (["fixed"] if args.with_fix else [])
    for version, cases in collect(args.dir, versions).items():
        print(version, " · ".join(f"{k}: {v / 100:.2f}" for k, v in cases.items()))
    print(f"python3 -m tracediff serve --dir {args.dir}")
