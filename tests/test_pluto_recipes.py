#!/usr/bin/env python
"""The recreations of Pluto's schedules in `examples/pluto_recipes.py`."""

import sys
import unittest
from pathlib import Path

from tadashi.apps import Polybench
from tadashi.node_type import NodeType

sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))
from pluto_recipes import RECIPES, TILE_SIZES, TUNING, tuned

# One kernel per kind of optimisation: statement reordering, scalar
# embedding with a tile wavefront, diamond tiling.
REPRESENTATIVES = ["atax", "trisolv", "jacobi-1d"]
# Loop interchange and unroll-and-jam on top of Pluto's schedule.
TUNED_REPRESENTATIVES = ["cholesky", "trmm"]


class TestPlutoRecipes(unittest.TestCase):
    @staticmethod
    def _transformed(benchmark: str, recipes=RECIPES.get, dataset="MINI") -> Polybench:
        options = [f"-D{dataset}_DATASET", "-fopenmp"]
        app = Polybench(benchmark, compiler_options=options)
        app.scops[0].transform_list(recipes(benchmark))
        return app

    def test_all_kernels_have_a_legal_recipe(self):
        self.assertEqual(len(RECIPES), 29)
        for benchmark in RECIPES:
            with self.subTest(benchmark=benchmark):
                self.assertTrue(self._transformed(benchmark).legal)

    def test_tuned_recipes_are_legal(self):
        for benchmark in set(TUNING) | set(TILE_SIZES):
            with self.subTest(benchmark=benchmark):
                self.assertTrue(self._transformed(benchmark, tuned).legal)

    def _num_parallel_marks(self, app: Polybench) -> int:
        nodes = app.scops[0].schedule_tree
        return sum(node.node_type == NodeType.MARK for node in nodes)

    def test_representatives_keep_output_and_pragmas(self):
        for benchmark in REPRESENTATIVES + TUNED_REPRESENTATIVES:
            with self.subTest(benchmark=benchmark):
                # With MINI, tile loops with a single iteration get no pragma.
                app = self._transformed(benchmark, tuned, "SMALL")
                transformed = app.generate_code()
                self.addCleanup(app.output_binary.unlink, missing_ok=True)
                self.addCleanup(transformed.output_binary.unlink, missing_ok=True)
                num_pragmas = transformed.source.read_text().count("#pragma omp")
                self.assertGreaterEqual(num_pragmas, self._num_parallel_marks(app))
                self.assertEqual(transformed.dump_arrays(), app.dump_arrays())
