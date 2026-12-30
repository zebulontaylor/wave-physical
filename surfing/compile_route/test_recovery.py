"""Check the retry budget, failure classification and replay of saved attempts."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.compile_route.place import NoFit
from surfing.compile_route.planner import Recipe
from surfing.compile_route.recovery import recover, verify


class Recovery(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)/"nested job"/"adder"
        self.recipe = Recipe(utilization=.60, seed=100, optimize=True)

    def test_geometric_failures(self):
        def job(path, recipe):
            path.mkdir(parents=True)
            (path/"graph.json").write_text(str(recipe.utilization))
            if recipe.seed == 100:
                raise NoFit("no free sites")
            if recipe.seed == 101:
                (path/"openroad.log").write_text("[ERROR GRT-0116] overflow\n")
                (path/"execution.json").write_text(json.dumps(dict(
                    status="failed", phase="openroad", failure_type="ValueError", exit_code=1)))
                raise ValueError("overflow")
            (path/"preflight.json").write_text("{}")

        recover(self.path, self.recipe, 4, job)
        last = verify(self.path, self.recipe)
        self.assertEqual(last, Recipe(.60/1.30, 102, True))
        self.assertEqual(last, verify(self.path))
        self.assertTrue((self.path/"preflight.json").is_file())
        (self.path/"attempts/2/adder/openroad.log").write_text("edited")
        with self.assertRaisesRegex(ValueError, "attempt 2"):
            verify(self.path)

    def test_exhausted_budget(self):
        def job(path, recipe):
            path.mkdir(parents=True)
            raise NoFit("no free interval")

        with self.assertRaisesRegex(ValueError, "attempt 2 failed"):
            recover(self.path, self.recipe, 2, job)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            verify(self.path)
        self.assertFalse((self.path/"preflight.json").exists())

    def test_nonphysical_error(self):
        def job(path, recipe):
            raise ValueError("inconsistent rail polarity")

        with self.assertRaisesRegex(ValueError, "attempt 1 failed"):
            recover(self.path, self.recipe, 3, job)
        trace = json.loads((self.path/"attempts.json").read_text())
        self.assertFalse(trace["attempts"][0]["retryable"])

    def test_recipe_validation(self):
        for target in (-1, 0, 1.1, float("nan")):
            self.assertRaises(ValueError, Recipe, utilization=target)
        for seed in (True, -1, 2**31):
            self.assertRaises(ValueError, Recipe, seed=seed)
        self.assertRaises(ValueError, recover, self.path, self.recipe, 0, None)
