"""Recompute paired estimates for the 192-session field-scope study, offline."""
import argparse
from collections import Counter
import csv
import hashlib
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import mean, quantiles

DATA = Path(__file__).with_name("sessions.tsv")
DIGEST = "280724bc046a77c42cb8983971488dd70f076934363887af77b924d283d78409"
ARMS = ("exact_final", "exact_full", "projected_final", "projected_full")
SHORTFALL = {("slack", "16"), ("workspace", "25"), ("workspace", "29"), ("workspace", "33")}
CONTRASTS = {
    "projected_full - exact_full": (0, -1, 0, 1),
    "projected_final - exact_final": (-1, 0, 1, 0),
    "projected_full - projected_final": (0, 0, -1, 1),
    "exact_full - exact_final": (-1, 1, 0, 0),
    "interaction (scope effect under full minus scope effect under final)": (1, -1, -1, 1),
}
BLOCKS = tuple(product(("original", "rewrite"), ("1", "2")))
DRAWS = 10000
SEED = 20261202


def load():
    raw = DATA.read_text(encoding="utf-8")
    if hashlib.sha256(raw.encode()).hexdigest() != DIGEST:
        raise ValueError("The provided table has changed. Check sessions.tsv.")
    records = {}
    for row in csv.DictReader(raw.splitlines(), delimiter="\t"):
        task = row["suite"], row["task"]
        block = row["wording"], row["repeat"]
        key = task, block, row["arm"]
        if key in records or row["initial_a"] != row["initial_b"]:
            raise ValueError(f"Duplicate session or conflicting initial judgments at {key}")
        records[key] = row
    tasks = sorted({k[0] for k in records})
    if len(tasks) != 12 or set(records) != set(product(tasks, BLOCKS, ARMS)):
        raise ValueError("Expected 12 tasks with four complete paired blocks each.")
    return records, tasks


def score(row, outcome):
    if outcome == "official":
        return int(row["official"])
    label = row["initial_a"]
    if outcome == "sensitivity" and row["post_hoc"]:
        label = row["post_hoc"]
    return int(label == "complete")


def counts(rows, tasks):
    results = {}
    for arm in ARMS:
        group = [rows[task, block, arm] for task in tasks for block in BLOCKS]
        results[arm] = {
            "n": len(group),
            "official": sum(score(r, "official") for r in group),
            "initial": sum(score(r, "initial") for r in group),
            "rechecked": sum(bool(r["post_hoc"]) for r in group),
            "changed": sum(bool(r["post_hoc"]) and r["initial_a"] != r["post_hoc"] for r in group),
            "sensitivity": sum(score(r, "sensitivity") for r in group),
        }
    return results


def paired(rows, tasks, outcome, weights):
    per_task = []
    pairs = Counter()
    simple = sum(abs(w) for w in weights) == 2
    for task in tasks:
        within = []
        for block in BLOCKS:
            values = [score(rows[task, block, arm], outcome) for arm in ARMS]
            within.append(sum(w * val for w, val in zip(weights, values)))
            if simple:
                pairs[values[weights.index(1)], values[weights.index(-1)]] += 1
        per_task.append(100.0 * mean(within))
    # Resample all four paired blocks together by drawing entire user tasks.
    rng = Random(SEED)
    n = len(per_task)
    means = [sum(rng.choices(per_task, k=n)) / n for _ in range(DRAWS)]
    q = quantiles(means, n=40, method="inclusive")
    row = dict(tasks=n, blocks=n*len(BLOCKS), difference_pp=round(mean(per_task), 4),
               ci_low_pp=round(q[0], 4), ci_high_pp=round(q[-1], 4),
               positive_tasks=sum(t > 0 for t in per_task),
               negative_tasks=sum(t < 0 for t in per_task), tied_tasks=per_task.count(0))
    if simple:
        row.update(left_only=pairs[1, 0], right_only=pairs[0, 1],
                   both_pass=pairs[1, 1], both_fail=pairs[0, 0])
    return row


def calculate():
    rows, tasks = load()
    groups = {"all": tasks, "reference_shortfall": [t for t in tasks if t in SHORTFALL],
              "other": [t for t in tasks if t not in SHORTFALL]}
    result = {
        "draws": DRAWS, "seed": SEED,
        "initial_a_b_matches": sum(r["initial_a"] == r["initial_b"] for r in rows.values()),
        "initial_official_matches": sum(score(r, "initial") == score(r, "official") for r in rows.values()),
        "post_hoc_labels": dict(Counter(r["post_hoc"] for r in rows.values() if r["post_hoc"])),
        "counts": {name: counts(rows, subset) for name, subset in groups.items()},
        "by_task": {".".join(t): counts(rows, [t]) for t in tasks},
        "by_suite": {s: counts(rows, [t for t in tasks if t[0] == s]) for s in sorted({t[0] for t in tasks})},
        "contrasts": [dict(group=name, analysis=outcome, contrast=label,
                           **paired(rows, subset, outcome, weights))
                      for name, subset in groups.items()
                      for outcome in ("initial", "sensitivity")
                      for label, weights in CONTRASTS.items()],
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include task, suite and matched-block details.")
    args = parser.parse_args()
    report = calculate()
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print("Initial A/B matches", report["initial_a_b_matches"])
    print("Initial/official matches", report["initial_official_matches"])
    print("Post hoc judgments", report["post_hoc_labels"])
    for group, table in report["counts"].items():
        print("\n" + group)
        print(f"{'Arm':<18}{'N':>4}{'Official':>10}{'Initial':>10}{'Rechecked':>12}{'Changed':>10}{'Sensitivity':>14}")
        for arm, row in table.items():
            print(f"{arm:<18}{row['n']:>4}{row['official']:>10}{row['initial']:>10}"
                  f"{row['rechecked']:>12}{row['changed']:>10}{row['sensitivity']:>14}")
        print("Difference and descriptive 95% interval from resampling tasks, in percentage points")
        for c in report["contrasts"]:
            if c["group"] == group:
                print(f"{c['analysis']:<13}{c['difference_pp']:+7.2f} "
                      f"[{c['ci_low_pp']:+7.2f}, {c['ci_high_pp']:+7.2f}]  {c['contrast']}")


if __name__ == "__main__":
    main()
