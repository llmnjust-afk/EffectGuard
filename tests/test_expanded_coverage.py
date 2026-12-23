"""Exercise the expanded analysis without adding study records to the Git tree."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from studies.reference_coverage import verify


@unittest.skipIf(sys.version_info < (3, 11), "Study analyses require Python 3.11")
class ExpandedCoverageTests(unittest.TestCase):
    def test_snapshot_and_expanded_plans_do_not_mix_outputs(self):
        manifest = verify.read_json(verify.ROOT / "manifest.json")
        full, outputs, intermediate, steps = verify.plan(manifest, True, True)
        original, legacy, _, historical = verify.plan(manifest, False, False)
        self.assertEqual((len(steps), len(historical)), (18, 10))
        self.assertIn("audit/review.py", full)
        self.assertNotIn("audit/review.py", original)
        self.assertNotEqual(outputs["paper/evidence/proposals.tex"], legacy["paper/evidence/proposals.tex"])
        self.assertTrue(intermediate <= legacy.keys())
        self.assertEqual(steps[-1], verify.REPLAY)
        for name, digest in full.items():
            if name.endswith(".py"):
                verify.checked_bytes(verify.ROOT, name, digest)

    def test_only_verified_data_loaded_from_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            bundle = root / "inputs.zip"
            (root / "run.py").write_bytes(b"local")
            with zipfile.ZipFile(bundle, "w") as f:
                f.writestr("run.py", b"archive")
                f.writestr("data/example.tsv", b"sample")
                f.writestr("../unrelated", b"ignore")
            sources = {"run.py": hashlib.sha256(b"local").hexdigest(),
                       "data/example.tsv": hashlib.sha256(b"sample").hexdigest()}
            verify.stage_inputs(root, work, sources, bundle)
            self.assertEqual((work / "run.py").read_bytes(), b"local")
            self.assertEqual((work / "data/example.tsv").read_bytes(), b"sample")
            self.assertFalse((root / "unrelated").exists())
            sources["data/example.tsv"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify.stage_inputs(root, work, sources, bundle)
            with self.assertRaisesRegex(ValueError, "Missing"):
                verify.load_data(["absent.tsv"], bundle)

    def test_invalid_replay_flags(self):
        p = subprocess.run([sys.executable, "-B", verify.__file__, "--replay"],
                           capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("--replay requires --replication", p.stderr)

    @unittest.skipUnless(os.environ.get("EFFECTGUARD_REPLICATION_ZIP"), "Requires expanded study inputs")
    def test_paired_replay_and_costs(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "verified"
            cmd = [sys.executable, "-B", verify.__file__, "--replication",
                   os.environ["EFFECTGUARD_REPLICATION_ZIP"], "--replay", "--output", output]
            run = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("Verified 128 reduced-state branches", run.stdout)
            results = json.loads((output / "audit/sensitivity.json").read_bytes())
            groups = results["groups"]
            self.assertEqual(groups["all"]["interval"], ["5/2", "33/10"])
            self.assertEqual(groups["gpt"]["errors"]["Free"], groups["gpt"]["errors"]["Checklist"])
            self.assertEqual(groups["claude"]["interval"], [])
            self.assertEqual(groups["retain_known_defect"]["best_at_3"], ["Repeat"])
            self.assertEqual(sum(v["best_at_3"] == ["Checklist"] for name, v in groups.items()
                                 if name.startswith("without_")), 4)
            self.assertEqual(results["disputed"]["binary_nonempty"], 34)
            bounds = json.loads((output / "recheck/bounds.json").read_bytes())
            self.assertEqual(bounds["net_gain_bounds"], [9, 11])


if __name__ == "__main__":
    unittest.main()
