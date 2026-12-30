"""Check that stale inputs and false promotion cannot pass the offline audit."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.single_rail import generic_evidence as evidence, generic_probe_evidence, qualification


class EvidenceTest(unittest.TestCase):
    def test_occupied_energy_excludes_fill_and_drain(self):
        result = dict(launches=4, period_ps=1000, read_ps=1000.001, occupied_start=2,
                      words_in_flight=2, before_first_edge_pj=1, intervals_pj=[2, 4, 6, 8],
                      drain_pj=3, energy_pj=24, energy_fj_per_word=6000,
                      occupied_pj=7, occupied_mw=7)
        evidence._energy(result)
        result["occupied_pj"] = 6
        with self.assertRaisesRegex(ValueError, "occupied energy"):
            evidence._energy(result)

    def test_publication_remeasures_the_trace(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            meta = dict.fromkeys(evidence.BURST_FIELDS)
            meta.update(words=[1, 2])
            (folder / "meta.json").write_text(json.dumps(meta))
            (folder / "run.log").write_text("ngspice-45.2 done\n")
            (folder / "results.json").write_text(json.dumps({"passed": True}))
            with patch.object(evidence, "_deck"), patch.object(evidence.generic_transient, "measure",
                                                                return_value={"passed": False}) as measure:
                with self.assertRaisesRegex(ValueError, "raw trace"):
                    evidence._measure(folder, folder, 1234)
                measure.assert_called_once_with(meta, folder / "trace.raw", 1234)

    def test_manifest_rejects_unrecorded_change(self):
        record = evidence._read(evidence.FOLDER / "dot4.json")
        record["comparison"]["target_ps"] += 1
        with self.assertRaisesRegex(ValueError, "changed benchmark record"):
            evidence._validate(record, evidence.FOLDER)

    def test_mapped_vcs_must_use_the_proved_netlist(self):
        record = evidence._read(evidence.FOLDER / "dot4.json")
        vcs = record["vcs"]["mapped"]
        archive = evidence.FOLDER / record["archives"][vcs["candidate"]]["archive"]
        with qualification._unpack(archive) as candidate:
            evidence._check_vcs(vcs, "dot4", candidate)
            vcs["inputs"]["mapped.v"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "different inputs"):
                evidence._check_vcs(vcs, "dot4", candidate)

    def test_holdout_is_never_a_calibration_input(self):
        record = evidence._read(evidence.FOLDER / "mul8.json")
        trial = record["dynamic"][0]
        archive = evidence.FOLDER / record["archives"][trial["candidate"]]["archive"]
        with qualification._unpack(archive) as candidate:
            report = evidence._read(candidate / "qualification.json")
            report["calibration_roles"].append("holdout")
            with self.assertRaisesRegex(ValueError, "holdout used"):
                evidence._trial(candidate, "mul8", candidate, report, {}, fixed=False)

    def test_correct_sums_do_not_promote_failed_guard(self):
        record = evidence.read(evidence.FOLDER / "dot4.json")
        self.assertTrue(record["dynamic"][0]["passed"])
        self.assertFalse(record["comparison"]["within_target"])
        archive = evidence.FOLDER / record["archives"][record["winner"]["candidate"]]["archive"]
        with qualification._unpack(archive) as candidate:
            rejected = evidence._read(candidate / "comparison_directed_results.json")
            self.assertEqual(rejected["observed_words"], rejected["expected_words"])
            self.assertEqual(rejected["errors"], {"d": 1})
            self.assertFalse(rejected["passed"])

    def test_probe_holdout_excludes_the_entire_model_pool(self):
        archive = evidence.FOLDER / "repair/dot4.tar.xz"
        with qualification._unpack(archive) as candidate:
            design = evidence._read(candidate / "design.json")
            route = evidence._read(candidate / "route/summary.json")["sha256"]
            pool = generic_probe_evidence.generic_probe.pool(len(design["inputs"]))
            with patch.object(generic_probe_evidence.generic_probe, "challenge", return_value=pool[:8]):
                selected = generic_probe_evidence.generic_probe_tune._selection(design, route, None, None)
            generic_probe_evidence._vectors(selected, design, route)
            selected["words"]["independent"][0] = pool[-1]
            with self.assertRaisesRegex(ValueError, "independent seed"):
                generic_probe_evidence._vectors(selected, design, route)


if __name__ == "__main__":
    unittest.main()
