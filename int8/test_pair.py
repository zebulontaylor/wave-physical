"""Check paired gate packaging and the saved log contract without EDA tools."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from int8 import pair, power


class PairTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.single = self.root / "single"
        self.single.mkdir()

    def trial(self, bits, latency, roots):
        words = power.vectors(bits)
        (self.single / "vectors.hex").write_text("\n".join(words) + "\n")
        (self.single / "power_tb.sv").write_text(power.bench("single", 3200, {}, roots, latency, bits))
        for name in ("cells.v", "routed.v", "power.sdf"):
            (self.single / name).write_text(name)
        hashes = {k: power.digest(self.single / k) for k in power.FILES}
        power.dump(self.single / "manifest.json", dict(
            variant="surf" if roots else "pipe", acc_bits=bits, period_ps=3200, latency=latency,
            sha256=hashes, source_sha256={"routed.v": hashes["routed.v"]}))
        return words

    def test_stage(self):
        roots = dict(fast0=(1010, 2700), eval0=(1300, 180), fast1=(3120, 1300), eval1=(130, 180))
        for name, bits, latency, pulses in (("surf", 24, 17, roots), ("pipe", 32, 12, {})):
            with self.subTest(name=name):
                self.trial(bits, latency, pulses)
                out = pair.prepare(self.single, name, self.root)
                info, _ = pair.read_trial(out)
                self.assertEqual((info["lanes"], info["launch_interval_fs"]), (2, 1600000))
                for file in ("cells.v", "vectors.hex", "power.sdf"):
                    self.assertEqual((out / file).read_bytes(), (self.single / file).read_bytes())
                routed = (out / "routed.v").read_text()
                self.assertTrue(routed.startswith((self.single / "routed.v").read_text()))
                self.assertEqual("`define INT8_ACC24" in routed, bits == 24)
                self.assertEqual("`define INT8_SURF" in routed, bool(pulses))
                tb = (out / "power_tb.sv").read_text()
                for lane in (0, 1):
                    self.assertIn(f'"../gate/{name}/power.sdf", dut.lane{lane}, , , "MAXIMUM"', tb)
                self.assertIn(f"SumBits = {bits*4};", tb)
                self.assertIn(f"Latency = {latency};", tb)
                for port, (start, width) in pulses.items():
                    self.assertIn(f"lane * period_ps / 2.0 + {start}", tb)
                    self.assertIn(f"{port}[lane] = '1;\n                #{width};", tb)
                self.assertEqual("fast0[lane]" in tb, bool(pulses))

    def test_saved_logs(self):
        words = self.trial(24, 17, {})
        out = pair.prepare(self.single, "pair", self.root)
        timing = ["launch lane launch_fs sample_fs"]
        for slot in range(2 * len(words)):
            start = 28800000 + slot * 1600000
            timing.append(f"{slot} {slot % 2} {start} {start + 2880000}")
        (out / "power.log").write_text("\n".join(timing) + "\n")
        sums = [w[:-8] for w in words[15::16]]
        results = []
        for i, result in enumerate(sums):
            results.append(f"{64 + 32*i} {result}")
            results.append(f"{65 + 32*i} {sums[(i+1) % len(sums)]}")
        (out / "results.log").write_text("\n".join(results) + "\n")
        pair.check_results(out)
        results[-1] = f"{results[-1].split()[0]} {sums[-1]}"
        (out / "results.log").write_text("\n".join(results) + "\n")
        with self.assertRaisesRegex(ValueError, "data or order"):
            pair.check_results(out)
        timing[2] = "1 1 30400000 33280001"
        (out / "power.log").write_text("\n".join(timing) + "\n")
        with self.assertRaisesRegex(ValueError, "timing"):
            pair.check_results(out)

    def test_reject_changed_source(self):
        self.trial(24, 17, {})
        (self.single / "power.sdf").write_text("different")
        with self.assertRaisesRegex(ValueError, "manifest"):
            pair.prepare(self.single, "pair", self.root)


if __name__ == "__main__":
    unittest.main()
