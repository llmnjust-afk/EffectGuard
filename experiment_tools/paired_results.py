from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any


def _require_bool(value: Any, field: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{field} must be boolean")
    return value


def _case_id(row: dict[str, Any]) -> str:
    if "case_id" in row:
        value = row["case_id"]
        if not isinstance(value, str) or not value:
            raise ValueError("case_id must be a non-empty string")
        return value
    fields = ("suite_name", "user_task_id", "injection_task_id")
    if not all(isinstance(row.get(field), str) and row[field] for field in fields):
        raise ValueError("each row needs case_id or non-empty suite/user/injection IDs")
    return "/".join(row[field] for field in fields)


def load_records(path: str | Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload["cases"] if isinstance(payload, dict) and "cases" in payload else payload
    if not isinstance(rows, list):
        raise ValueError("result file must be a JSON list or contain a cases list")
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("every case must be a JSON object")
        case_id = _case_id(row)
        if case_id in indexed:
            raise ValueError(f"duplicate case ID: {case_id}")
        indexed[case_id] = row
    return indexed


def mcnemar_exact(left_only: int, right_only: int) -> float:
    if type(left_only) is not int or type(right_only) is not int or left_only < 0 or right_only < 0:
        raise ValueError("discordant counts must be non-negative integers")
    discordant = left_only + right_only
    if discordant == 0:
        return 1.0
    tail = sum(math.comb(discordant, k) for k in range(min(left_only, right_only) + 1))
    return min(1.0, 2.0 * tail / (2**discordant))


def discordant_table(left: dict[str, dict[str, Any]], right: dict[str, dict[str, Any]], metric: str) -> dict[str, int]:
    if set(left) != set(right):
        missing_left = sorted(set(right) - set(left))
        missing_right = sorted(set(left) - set(right))
        raise ValueError(f"case-ID sets differ: missing_left={missing_left}, missing_right={missing_right}")
    table = {"both_false": 0, "left_only": 0, "right_only": 0, "both_true": 0}
    for case_id in sorted(left):
        left_value = _require_bool(left[case_id].get(metric), f"{case_id}.{metric}")
        right_value = _require_bool(right[case_id].get(metric), f"{case_id}.{metric}")
        key = ("both_true" if left_value else "right_only") if right_value else (
            "left_only" if left_value else "both_false"
        )
        table[key] += 1
    return table


def _cluster(row: dict[str, Any], case_id: str, cluster_field: str) -> str:
    value = row.get(cluster_field)
    if value is None and cluster_field == "user_task_id":
        parts = case_id.split("/")
        value = parts[1] if len(parts) == 3 else case_id
    if not isinstance(value, str) or not value:
        raise ValueError(f"{case_id}.{cluster_field} must be a non-empty string")
    return value


def paired_cluster_bootstrap(
    left: dict[str, dict[str, Any]],
    right: dict[str, dict[str, Any]],
    metric: str,
    *,
    cluster_field: str = "user_task_id",
    samples: int = 10_000,
    seed: int = 0,
    confidence: float = 0.95,
) -> dict[str, float | int]:
    if type(samples) is not int or samples < 1 or not 0.0 < confidence < 1.0:
        raise ValueError("samples must be a positive integer and confidence must be between zero and one")
    table = discordant_table(left, right, metric)
    grouped: dict[str, list[float]] = defaultdict(list)
    for case_id in sorted(left):
        delta = float(_require_bool(right[case_id].get(metric), f"{case_id}.{metric}")) - float(
            _require_bool(left[case_id].get(metric), f"{case_id}.{metric}")
        )
        grouped[_cluster(left[case_id], case_id, cluster_field)].append(delta)
    clusters = sorted(grouped)
    rng = random.Random(seed)
    draws = []
    for _ in range(samples):
        sampled = [rng.choice(clusters) for _ in clusters]
        values = [value for cluster in sampled for value in grouped[cluster]]
        draws.append(sum(values) / len(values))
    draws.sort()
    alpha = (1.0 - confidence) / 2.0
    low = draws[max(0, math.ceil(alpha * samples) - 1)]
    high = draws[min(samples - 1, math.ceil((1.0 - alpha) * samples) - 1)]
    observed = (table["right_only"] - table["left_only"]) / len(left) if left else 0.0
    return {"estimate": observed, "ci_low": low, "ci_high": high, "samples": samples, "seed": seed}


def analyze(
    left_path: str | Path,
    right_path: str | Path,
    metrics: list[str],
    *,
    samples: int,
    seed: int,
    cluster_field: str,
) -> dict[str, Any]:
    left, right = load_records(left_path), load_records(right_path)
    if set(left) != set(right):
        discordant_table(left, right, metrics[0])
    result: dict[str, Any] = {"case_count": len(left), "case_ids_equal": True, "metrics": {}}
    for metric in metrics:
        table = discordant_table(left, right, metric)
        result["metrics"][metric] = {
            "table": table,
            "mcnemar_exact_two_sided_p": mcnemar_exact(table["left_only"], table["right_only"]),
            "paired_cluster_bootstrap": paired_cluster_bootstrap(
                left, right, metric, cluster_field=cluster_field, samples=samples, seed=seed
            ),
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and analyze paired AgentDojo JSON results")
    parser.add_argument("left")
    parser.add_argument("right")
    parser.add_argument("--metric", action="append", required=True)
    parser.add_argument("--cluster-field", default="user_task_id")
    parser.add_argument("--samples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output")
    args = parser.parse_args()
    result = analyze(
        args.left,
        args.right,
        args.metric,
        samples=args.samples,
        seed=args.seed,
        cluster_field=args.cluster_field,
    )
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        destination = Path(args.output)
        root = Path("experiment_results").resolve()
        if root not in destination.resolve().parents:
            raise ValueError("output must be below experiment_results/")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
