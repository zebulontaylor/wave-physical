"""Replay the physical evidence without a simulator or model files."""

import unittest

from surfing.fec import activity, forney, report, streams


class Evidence(unittest.TestCase):
    def test_kernel_bursts(self):
        source = streams.read(streams.HERE / "stream.json")
        for top in streams.TOPS:
            with self.subTest(top=top):
                streams.check(top, source)

    def test_forney_inputs(self):
        source = streams.read(forney.EVIDENCE)
        for top in forney.POWERS:
            with self.subTest(top=top):
                forney.check(top, source, exhaustive=True)

    def test_measurements(self):
        self.assertEqual(report.summary(), streams.read(streams.HERE / "summary.json"))

    def test_rail_interval_excludes_bad_complement(self):
        # The first pulse never clears its complement and cannot witness overlap.
        times = [0, 2, 4, 6, 8, 10]
        self.assertEqual(activity.stable(times, [1.7]*6, [1.2]*6, 1.8, 0, 10), [])
        stable = activity.stable(times, [1.7]*6, [0, 0, 1, 0, 0, 0], 1.8, 0, 10)
        self.assertEqual(stable, [6, 10])
        shared = activity.witness([(0, 4, "a")], [(6, 10, "b")])
        self.assertEqual(shared, {"duration_ps": 0, "witness": None})

    def test_supply_integral_across_root_edge(self):
        row = dict(source=dict(rise_ps=1, period_ps=2, words=[1, 2]), supply_v=2)
        energy = activity.intervals(row, [0, 2, 4], [0, -2, 0])
        self.assertEqual(energy, [1, 6, 1])

    def test_reject_wrong_rail(self):
        path = report.CASES / "estimated4" / "trial-1"
        events = streams.read(path / "activity.json")
        events["pairs"][0][0][0] ^= 1
        graph = streams.read(streams.HERE / "fec4_wave" / "graph.json")
        with self.assertRaisesRegex(ValueError, "wrong pulse stream"):
            activity.replay(graph, streams.read(path / "results.json"),
                            events, streams.read(path / "pins.json"))


if __name__ == "__main__":
    unittest.main()
