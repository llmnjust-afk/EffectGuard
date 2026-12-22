"""Verify the published observations and rebuild the statistical outputs offline."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "src"))
from agentdojo._snapshot import inputs as snapshot_inputs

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


def stage_inputs(root, work, manifest):
    sources = manifest["inputs"]
    filenames = [name for name in sources if not name.endswith(".py")]
    data = snapshot_inputs("studies/reference_coverage", filenames)
    for name, expected in sources.items():
        path = work / name
        if not path.resolve().is_relative_to(work):
            raise ValueError(f"Unexpected path: {name}")
        path.parent.mkdir(exist_ok=True, parents=True)
        if name.endswith(".py"):
            path.write_bytes(checked_bytes(root, name, expected))
        else:
            path.write_bytes(data[name])
            checked_bytes(work, name, expected)


def verify(root, checksums_only=False, output=None):
    manifest = read_json(root / "manifest.json")
    inputs, outputs = manifest["inputs"], manifest["outputs"]
    if inputs.keys() & outputs.keys() or not outputs or any(s[0] not in inputs for s in STEPS):
        raise ValueError("Invalid input and output inventory")
    if output is not None and output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")
    with tempfile.TemporaryDirectory(prefix="reference-coverage-") as tmp:
        work = Path(tmp).resolve()
        stage_inputs(root, work, manifest)
        print(f"Verified {len(inputs)} inputs.")
        if checksums_only:
            archived = snapshot_inputs("studies/reference_coverage", list(outputs))
            for name, expected in outputs.items():
                if hashlib.sha256(archived[name]).hexdigest() != expected:
                    raise ValueError(f"SHA-256 mismatch for {name}")
            print(f"Verified {len(outputs)} archived outputs.")
            return
        for name in outputs:
            path = work / name
            if not path.resolve().is_relative_to(work):
                raise ValueError(f"Unexpected path: {name}")
            path.parent.mkdir(exist_ok=True, parents=True)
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
        if output is not None:
            output.mkdir(parents=True, exist_ok=False)
            for name in outputs:
                (output / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / name, output / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output", type=Path, help="Save the regenerated files in a new directory.")
    mode.add_argument("--checksums-only", action="store_true", help="Skip the statistical calculations.")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or later.")
    try:
        verify(ROOT, args.checksums_only, args.output)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Verification failed. {error}")


if __name__ == "__main__":
    main()
