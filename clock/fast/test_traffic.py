"""Check the extra clock edges and raw-edge valid to local read association."""

import unittest

import traffic


class RawClock(unittest.TestCase):
    def setUp(self):
        self.cal = dict(period_ps=500, reference_ps=10000, lock_fs=100000000,
                        first_source_fs=101250000, drained_fs=104250000, stop_fs=105500000,
                        unlock_fs=105500000, next_request_fs=300000000,
                        next_lock_fs=340000000, restart_fs=341250000)
        self.insertion = 100000
        raw, reads = traffic.schedule(self.cal, self.insertion)
        self.trace = dict(RAW=raw, RELOAD=[(120000000,)],
                          READ=[(t, str(e), str(i), str(i%2)) for t,e,i in reads])
        self.q = [(t-60000, "0", str(i%2)) for t,_,i in reads]

    def read(self):
        return traffic.validate(self.cal, self.insertion, [0,1,0,1], self.trace, self.q, 1)

    def test_sample_phases(self):
        report = self.read()
        self.assertEqual(report["min_stable_before_fs"], 60000)
        self.assertEqual(report["min_stable_after_fs"], 440000)

    def test_missing_idle_pulse(self):
        del self.trace["RAW"][4:6]
        with self.assertRaisesRegex(ValueError, "raw edge"):
            self.read()

    def test_early_reload(self):
        self.trace["RELOAD"] = [(self.cal["unlock_fs"],)]
        with self.assertRaisesRegex(ValueError, "restart data"):
            self.read()

    def test_wrong_result(self):
        self.q[0] = (self.q[0][0], "0", "1")
        with self.assertRaisesRegex(ValueError, "invalid epoch"):
            self.read()
