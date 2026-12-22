"""Verify the published observations and rebuild the statistical outputs offline."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STEPS = (
    ("reanalysis/recompute.py", "--json"),
    ("reanalysis/field_tables.py",),
    ("analysis/results.py",),
    ("replication/recompute.py",),
    ("analysis/make_followup.py",),
    ("recheck/recompute.py",),
    ("replication/diagnostics.py",),
    ("replication/context.py",),
    ("proposals/recompute.py",),
    ("proposals/compare.py",),
)


def read_json(path):
    return json.loads(path.read_bytes())


def checked_bytes(directory, name, expected):
    path = directory / name
    if not path.resolve().is_relative_to(directory) or path.is_symlink():
        raise ValueError(f"Unexpected path {name}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch for {name}")
    return data


def summary(root):
    # Use the measured denominators. The two sources of session scores share cases.
    original = read_json(root / "analysis/estimates.json")["old"][0]
    ratings = read_json(root / "recheck/results.json")["benchmark"]
    comparison = read_json(root / "proposals/comparison.json")
    observed = read_json(root / "replication/results.json")["structure"]["flexible"]["observed"]
    n = sum(original["pairs"].values())
    left, right = original["counts"]
    print(f"Official passes (Exact, Projected)    {left}/{n}, {right}/{n}")
    for key, title in (("resolved", "Joint after review"), ("strict_all_six", "Strict currency")):
        totals = ratings[key]["totals"]
        counts = [f"{totals[arm]['joint']}/{totals[arm]['n']}" for arm in ("exact_full", "projected_full")]
        print(f"{title:<37}" + ", ".join(counts))
    for model, label in (("gpt", "GPT-4o"), ("claude", "Claude Haiku 4.5")):
        row = comparison[model]
        exact = row["exact"]
        match = row["coverage"]["TP"]["blocked"]
        print(f"{label:<18} agreed valid {exact['valid']}/{exact['calls']}    "
              f"other-repeat text matches {match['hits']}/{match['n']}")
    print(f"Flexible choices (Text-only, Projected)    {observed['text']['valid']}/{observed['pairs']}, "
          f"{observed['projected']['valid']}/{observed['pairs']}")


def verify(root, checksums_only=False):
    manifest = read_json(root / "manifest.json")
    inputs, outputs = manifest["inputs"], manifest["outputs"]
    if inputs.keys() & outputs.keys() or not outputs or any(s[0] not in inputs for s in STEPS):
        raise ValueError("Invalid input and output inventory")
    with tempfile.TemporaryDirectory(prefix="reference-coverage-") as tmp:
        work = Path(tmp).resolve()
        for name, expected in inputs.items():
            data = checked_bytes(root, name, expected)
            path = work / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        for name, expected in outputs.items():
            checked_bytes(root, name, expected)
            (work / name).parent.mkdir(exist_ok=True, parents=True)
        print(f"Verified {len(inputs)} inputs and {len(outputs)} checked-in outputs.")
        if checksums_only:
            return
        # No outputs are copied to the work tree. Every result must be produced anew.
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "LD_LIBRARY_PATH") if k in os.environ}
        env.update(PYTHONHASHSEED="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        for index, step in enumerate(STEPS, 1):
            print(f"[{index}/{len(STEPS)}] {step[0]}", flush=True)
            subprocess.run([sys.executable, "-B", "-S", *step], env=env, cwd=work,
                           stdout=subprocess.DEVNULL, check=True)
        for name, expected in outputs.items():
            checked_bytes(work, name, expected)
        print(f"Regenerated {len(outputs)} files. All hashes match.")
        summary(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checksums-only", action="store_true", help="Skip the statistical calculations.")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or later.")
    try:
        verify(ROOT, args.checksums_only)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Verification failed. {error}")


if __name__ == "__main__":
    main()
