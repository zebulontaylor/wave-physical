"""Check the archived fanout loads without an OpenROAD build."""

from collections import Counter
import json
import unittest

from surfing.io.fanout_rc import loads


class LoadsTest(unittest.TestCase):
    def test_routed_rails(self):
        data = json.loads((loads.HERE / "loads.json").read_text())
        self.assertEqual(data["source_sha256"], loads.hashes())
        rails = data["rails"]
        self.assertEqual(len(rails), 512)
        endpoints = Counter()
        for i, (name, total, ground, coupled, a, ra, b, rb) in enumerate(rails):
            self.assertEqual(name, loads.INDICES[i % 2] + str(i // 2))
            self.assertAlmostEqual(total, ground + coupled, delta=0.0001 * total)
            self.assertGreater(min(total, ra, rb), 0)
            self.assertNotEqual(a, b)
            endpoints.update([a, b])
            if i % 2:
                self.assertEqual([x[:-1] for x in rails[i - 1][4::2]], [a[:-1], b[:-1]])
        self.assertEqual(
            endpoints,
            Counter(f"xg{i}:{s}" for i in range(256, 512) for s in ("at", "af", "bt", "bf")),
        )
        for key, value in loads.metrics(rails).items():
            self.assertEqual(data[key], value)
        self.assertEqual(data["examples"]["max"]["id"], 181)
        self.assertEqual(data["above_reference"], 359)
