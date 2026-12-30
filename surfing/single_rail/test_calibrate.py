import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import calibrate


class CalibrationTest(unittest.TestCase):
    def test_centered_windows_and_reset(self):
        first = dict(data_start=[1632.5], data_end=[18.5], eval_open=[180.33],
                     eval_end=[540.88], fast_open=[192.03], fast_fall=[262.43],
                     x=422.5, reset=421.5, lead=[80.8], eval_high=[279.38],
                     setup=[641.13], hold=[240.96])
        second = dict(first, data_start=[1790.04], data_end=[628.5], eval_open=[171.52],
                      eval_end=[514.52], fast_open=[175.48], fast_fall=[233.03],
                      x=392.5, reset=387.5)
        source = dict(guard_ps=30, eval_ps=[2092, 4415], phases_ps=[1982, 4305],
                      widths_ps=[2404, 1432], eval_width_ps=250,
                      stages=[dict(min_eval_ps=230)] * 2)
        plan, margins = calibrate.fit([first, second], source, 2460, 5)
        self.assertEqual(plan["phases_ps"], [1585, 3408])
        self.assertEqual(plan["eval_ps"], [1695, 3518])
        self.assertEqual(plan["widths_ps"], [2023, 1432])
        self.assertGreater(min(margins.values()), 173)
        with self.assertRaisesRegex(ValueError, "margin"):
            calibrate.fit([first, second], source, 1900, 5)

    def test_wrong_words_rejected_before_trace_access(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "training"
            folder.mkdir()
            (folder / "meta.json").write_text(json.dumps({"words": [0] * 8}))
            with self.assertRaisesRegex(ValueError, "carry training words"):
                calibrate.derive(folder, 2460)


if __name__ == "__main__":
    unittest.main()
