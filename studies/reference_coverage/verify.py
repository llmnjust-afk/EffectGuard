"""Verify the published observations and rebuild the statistical outputs offline."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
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


EXPANDED_STEPS = (
    ("recheck/bounds.py",),
    ("audit/checklist.py",),
    ("audit/evaluate.py",),
    ("audit/robustness.py",),
    ("audit/controls.py",),
    ("audit/review.py",),
    ("audit/sensitivity.py",),
)
REPLAY = ("audit/replay.py",)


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


def summary(root, expanded):
    # Use the measured denominators. The two sources of session scores share cases.
    original = read_json(root / "analysis/estimates.json")["old"][0]
    ratings = read_json(root / "recheck/results.json")["benchmark"]
    if expanded:
        report = read_json(root / "audit/review.json")
        comparison = report["overlap"]
        details = read_json(root / "audit/sensitivity.json")
        bounds = read_json(root / "recheck/bounds.json")
        counts = report["views"]["AB"]["exact"]
        print("Expanded A/B evidence. Disputed ratings kept separate.")
        print(f"Originally blocked: {counts['valid']} endorsed, {counts['defect']} deficient, "
              f"{counts['split']} disputed out of {counts['n']}")
        print("Joint gain bounds", bounds["net_gain_bounds"])
        for name in ("all", "gpt", "claude", "retain_known_defect", "C"):
            group = details["groups"][name]
            print(f"{name}: checklist minimizing interval {group['interval']} (including ties), "
                  f"best at r=3 {group['best_at_3']}")
        print("Expanded reference pool", details["references"])
    else:
        print("Initial review using historical inputs. Use --replication for expanded evidence.")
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
    print(f"Flexible choices (Free-text, Projected)    {observed['text']['valid']}/{observed['pairs']}, "
          f"{observed['projected']['valid']}/{observed['pairs']}")


def load_data(names, replication):
    if replication is None:
        return snapshot_inputs("studies/reference_coverage", names)
    # Only read named data. No extraction or execution of code supplied by the archive.
    with zipfile.ZipFile(replication) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Duplicate paths in replication ZIP")
        missing = sorted(set(names) - set(archive.namelist()))
        if missing:
            raise ValueError(f"Missing {missing[0]}. Use the expanded replication ZIP.")
        return {name: archive.read(name) for name in names}


def stage_inputs(root, work, sources, replication):
    data = load_data([name for name in sources if not name.endswith(".py")], replication)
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


def plan(manifest, expanded, replay):
    sources = dict(manifest["inputs"])
    outputs = dict(manifest["outputs"])
    steps = list(STEPS)
    intermediate = set()
    if expanded:
        extra = manifest["expanded"]
        sources.update(extra["inputs"])
        outputs.update(extra["outputs"])
        intermediate = set(extra["intermediate_outputs"])
        # The expanded evidence round renders the final tables for the same proposals.
        defer = {"analysis/make_followup.py", "proposals/recompute.py", "proposals/compare.py"}
        steps = [(*step, "--expanded") if step[0] in defer else step for step in steps]
        steps.extend(EXPANDED_STEPS)
        if replay:
            steps.append(REPLAY)
    if sources.keys() & outputs.keys() or not outputs or any(s[0] not in sources for s in steps):
        raise ValueError("Invalid input and output inventory")
    return sources, outputs, intermediate, steps


def verify(root, checksums_only=False, output=None, replication=None, replay=False):
    expanded = replication is not None
    inputs, outputs, intermediate, steps = plan(read_json(root / "manifest.json"), expanded, replay)
    if output is not None and output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")
    with tempfile.TemporaryDirectory(prefix="reference-coverage-") as tmp:
        work = Path(tmp).resolve()
        stage_inputs(root, work, inputs, replication)
        print(f"Verified {len(inputs)} inputs.")
        if checksums_only:
            # Three intermediate tables are generated by scripts but absent from the ZIP.
            archived = load_data(sorted(set(outputs) - intermediate), replication)
            for name, content in archived.items():
                if hashlib.sha256(content).hexdigest() != outputs[name]:
                    raise ValueError(f"SHA-256 mismatch for {name}")
            print(f"Verified {len(archived)} archived outputs.")
            return
        for name in outputs:
            path = work / name
            if not path.resolve().is_relative_to(work):
                raise ValueError(f"Unexpected path: {name}")
            path.parent.mkdir(parents=True, exist_ok=True)
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "LD_LIBRARY_PATH") if k in os.environ}
        env.update(PYTHONHASHSEED="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        for index, step in enumerate(steps, 1):
            print(f"[{index}/{len(steps)}] {step[0]}", flush=True)
            if step == REPLAY:
                # Use the project's existing AgentDojo tools, including their actual dependency annotations.
                src = root.parents[1] / "src"
                modules = read_json(work / "audit/simulator.json")["upstream_module_sha256"]
                for name, digest in modules.items():
                    checked_bytes(src, f"agentdojo/default_suites/v1/tools/{name}.py", digest)
                subprocess.run([sys.executable, "-B", "-s", *step], cwd=work,
                               env={**env, "PYTHONPATH": str(src)}, check=True)
            else:
                subprocess.run([sys.executable, "-B", "-S", *step], env=env, cwd=work,
                               stdout=subprocess.DEVNULL, check=True)
        for name, expected in outputs.items():
            checked_bytes(work, name, expected)
        print(f"Regenerated {len(outputs)} files. All hashes match.")
        summary(work, expanded)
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
    parser.add_argument("--replication", type=Path, metavar="ZIP", help="Use the expanded study's local replication ZIP.")
    parser.add_argument("--replay", action="store_true", help="Also replay state changes with the project dependencies.")
    args = parser.parse_args()
    if args.replay and (not args.replication or args.checksums_only):
        parser.error("--replay requires --replication and a full run")
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or later.")
    try:
        verify(ROOT, args.checksums_only, args.output, args.replication, args.replay)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(f"Verification failed. {error}")


if __name__ == "__main__":
    main()
