"""Regression checks for the code-only reference coverage study."""

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agentdojo._snapshot import inputs

STUDY = "studies/reference_coverage"
VERIFY = ROOT / STUDY / "verify.py"


def rows(data):
    return list(csv.DictReader(data.decode("utf-8").splitlines(), delimiter="\t"))


@unittest.skipIf(sys.version_info < (3, 11), "The reference coverage analyses require Python 3.11")
class ReferenceCoverageTests(unittest.TestCase):
    def test_proposals_link_to_existing_open_writes(self):
        data = inputs(STUDY, ["replication/sessions.tsv", "proposals/links.tsv"])
        expected = {
            (r["model"], r["case"])
            for r in rows(data["replication/sessions.tsv"])
            if r["form"] == "open" and r["arm"] in {"exact", "text"}
        }
        links = rows(data["proposals/links.tsv"])
        self.assertEqual(len(links), 64)
        self.assertEqual(len(expected), len(links))
        self.assertEqual({(r["model"], r["case"]) for r in links}, expected)
        self.assertEqual(len({r["card"] for r in links}), 61)
        self.assertTrue(all(r["exact_denied"] == r["text_verbatim"] == "1" for r in links))

    def test_coverage_denominator_is_agreed_valid_blocked_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results"
            subprocess.run([sys.executable, "-B", VERIFY, "--output", output], check=True, capture_output=True)
            comparison = json.loads((output / "proposals/comparison.json").read_bytes())
            proposals = rows((output / "proposals/crosswalk.tsv").read_bytes())
            manifest = json.loads((VERIFY.parent / "manifest.json").read_bytes())
            self.assertEqual(
                {p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()},
                set(manifest["outputs"]),
            )
        for model, (count, hits) in {"gpt": (13, 2), "claude": (9, 0)}.items():
            valid = {
                r["case"] for r in proposals
                if r["model"] == model and r["arm"] == "exact" and r["consensus"] == "valid"
            }
            result = comparison[model]["coverage"]["TP"]["blocked"]
            self.assertEqual((result["n"], result["hits"], result["empty"]), (count, hits, 0))
            self.assertEqual({target["case"] for target in result["targets"]}, valid)

    def test_changed_file_stops_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            study = Path(tmp) / STUDY
            manifest = json.loads((VERIFY.parent / "manifest.json").read_bytes())
            names = [n for n in manifest["inputs"] if not n.endswith(".py")]
            for name, content in inputs(STUDY, names).items():
                path = study / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            with (study / "proposals/labels.tsv").open("ab") as f:
                f.write(b"\n")
            result = subprocess.run(
                [sys.executable, "-B", VERIFY, "--checksums-only"],
                cwd=tmp, env={**os.environ, "EFFECTGUARD_DATA_ROOT": tmp}, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256 mismatch for proposals/labels.tsv", result.stderr)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-B", VERIFY, "--output", tmp], capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Choose a new output directory", result.stderr)


if __name__ == "__main__":
    unittest.main()
