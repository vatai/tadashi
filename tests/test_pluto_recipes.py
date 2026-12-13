#!/usr/bin/env python
"""The recreations of Pluto's schedules in `examples/pluto_recipes.py`."""

import sys
import unittest
from pathlib import Path

from tadashi.apps import Polybench
from tadashi.node_type import NodeType

sys.path.insert(0, str(Path(__file__).parent.parent / "examples"))
from pluto_recipes import RECIPES

# One kernel per kind of optimisation: statement reordering, scalar
# embedding with a tile wavefront, diamond tiling.
REPRESENTATIVES = ["atax", "trisolv", "jacobi-1d"]


class TestPlutoRecipes(unittest.TestCase):
    @staticmethod
    def _transformed(benchmark: str) -> Polybench:
        app = Polybench(benchmark, compiler_options=["-DMINI_DATASET", "-fopenmp"])
        app.scops[0].transform_list(RECIPES[benchmark])
        return app

    def test_all_kernels_have_a_legal_recipe(self):
        self.assertEqual(len(RECIPES), 29)
        for benchmark in RECIPES:
            with self.subTest(benchmark=benchmark):
                self.assertTrue(self._transformed(benchmark).legal)

    def _num_parallel_marks(self, app: Polybench) -> int:
        nodes = app.scops[0].schedule_tree
        return sum(node.node_type == NodeType.MARK for node in nodes)

    def test_representatives_keep_output_and_pragmas(self):
        for benchmark in REPRESENTATIVES:
            with self.subTest(benchmark=benchmark):
                app = self._transformed(benchmark)
                transformed = app.generate_code()
                self.addCleanup(app.output_binary.unlink, missing_ok=True)
                self.addCleanup(transformed.output_binary.unlink, missing_ok=True)
                num_pragmas = transformed.source.read_text().count("#pragma omp")
                self.assertGreaterEqual(num_pragmas, self._num_parallel_marks(app))
                self.assertEqual(transformed.dump_arrays(), app.dump_arrays())
