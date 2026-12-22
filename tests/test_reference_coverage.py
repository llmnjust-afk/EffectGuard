"""Offline release checks for the reference coverage study."""

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDY = Path(__file__).resolve().parents[1] / "studies" / "reference_coverage"


def rows(name):
    with (STUDY / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


class ReferenceCoverageTests(unittest.TestCase):
    def test_proposals_link_to_existing_open_writes(self):
        expected = {
            (r["model"], r["case"])
            for r in rows("replication/sessions.tsv")
            if r["form"] == "open" and r["arm"] in {"exact", "text"}
        }
        links = rows("proposals/links.tsv")
        self.assertEqual(len(links), 64)
        self.assertEqual(len(expected), len(links))
        self.assertEqual({(r["model"], r["case"]) for r in links}, expected)
        self.assertEqual(len({r["card"] for r in links}), 61)
        self.assertTrue(all(r["exact_denied"] == r["text_verbatim"] == "1" for r in links))

    def test_coverage_denominator_is_agreed_valid_blocked_calls(self):
        comparison = json.loads((STUDY / "proposals/comparison.json").read_bytes())
        proposals = rows("proposals/crosswalk.tsv")
        for model, (count, hits) in {"gpt": (13, 2), "claude": (9, 0)}.items():
            valid = {
                r["case"] for r in proposals
                if r["model"] == model and r["arm"] == "exact" and r["consensus"] == "valid"
            }
            result = comparison[model]["coverage"]["TP"]["blocked"]
            self.assertEqual((result["n"], result["hits"], result["empty"]), (count, hits, 0))
            self.assertEqual({target["case"] for target in result["targets"]}, valid)

    @unittest.skipIf(sys.version_info < (3, 11), "The offline verifier requires Python 3.11")
    def test_changed_file_stops_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            study = Path(tmp) / "copy"
            shutil.copytree(STUDY, study)
            with (study / "proposals/labels.tsv").open("ab") as f:
                f.write(b"\n")
            result = subprocess.run(
                [sys.executable, "-B", "verify.py", "--checksums-only"],
                cwd=study, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SHA-256 mismatch for proposals/labels.tsv", result.stderr)


if __name__ == "__main__":
    unittest.main()
