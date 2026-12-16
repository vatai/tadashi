#!/usr/bin/env python
import ast
import difflib
import logging
import sys
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import run
from typing import Optional

import tadashi
from tadashi import TrEnum
from tadashi.apps import Polybench, Simple
from tadashi.node_type import NodeType
from tadashi.translators import Pet, Polly

HEADER = "/// TRANSFORMATION: "
COMMENT = "///"


@dataclass
class TransformData:
    scop_idx: int = -1
    node_idx: int = -1
    transformation: Optional[TrEnum] = None
    transformation_args: list[int] = field(default_factory=list)


def get_inputs_path() -> Path:
    base = Path(__file__).parent.parent
    return base / "examples/inputs"


class TestCcScop(unittest.TestCase):
    @staticmethod
    def _read_app_comments(app):
        TRANSFORMATION = " TRANSFORMATION: "
        transforms = []
        target_code = []
        with open(app.source) as file:
            for commented_line in file:
                if not commented_line.startswith(COMMENT):
                    continue
                line = commented_line.strip().replace(COMMENT, "")
                if line.startswith(TRANSFORMATION):
                    transform_str = line.replace(TRANSFORMATION, "")
                    lits = ast.literal_eval(transform_str)
                    td = TransformData(*lits[:2], TrEnum(lits[2].lower()), lits[3:])
                    transforms.append(td)
                else:
                    target_line = line[1:] if line else line
                    target_code.append(target_line)
        return transforms, target_code

    def _get_generated_code(self, app: Simple):
        tapp = app.generate_code(ensure_legality=False)
        generated_code = tapp.source.read_text().split("\n")
        return [x for x in generated_code if not x.startswith(COMMENT)]

    def check(self, app_file):
        logger = logging.getLogger(self._testMethodName)
        app = Simple(app_file, Pet())
        transforms, target_code = self._read_app_comments(app)

        # transform
        logger.debug("Start test")
        legality = []
        for tr in transforms:
            scop = app.scops[tr.scop_idx]  # select_scop()
            node = scop.schedule_tree[tr.node_idx]  # model.select_node(scop)
            legal = node.transform(tr.transformation, *tr.transformation_args)
            if legal is not None:
                legality.append(f"legality={legal}")

        logger.debug("Transformations done")
        generated_code = self._get_generated_code(app)
        logger.debug("Code generated")
        generated_code += legality
        diff = difflib.unified_diff(generated_code, target_code)
        diff_str = "\n".join(diff)
        if diff_str:
            print(f"\n{Path(__file__).parent/self._testMethodName}.c:1:1")
            print(diff_str)
        logger.debug("Test finished")
        del app
        self.assertTrue(generated_code == target_code)

    @staticmethod
    def _get_node(idx):
        app = Simple("tests/dummy.c", Pet())
        node = app.scops[0].schedule_tree[idx]
        return node

    @classmethod
    def _get_band_node(cls):
        return cls._get_node(1)

    @classmethod
    def _get_sequence_node(cls):
        return cls._get_node(3)

    def test_wrong_number_of_args(self):
        node = self._get_band_node()
        self.assertRaises(ValueError, node.transform, TrEnum.TILE_1D, 2, 3)

    def test_transformation_list(self):
        app = Simple("examples/inputs/depnodep.c", Pet())
        scop = app.scops[0]
        transformations = [
            [2, tadashi.TrEnum.SET_PARALLEL, 1],
            [1, tadashi.TrEnum.SET_LOOP_OPT, 0, 3],
            [1, tadashi.TrEnum.FULL_SHIFT_VAL, -47],
            [3, tadashi.TrEnum.PARTIAL_SHIFT_VAL, 0, 39],
            [1, tadashi.TrEnum.PARTIAL_SHIFT_VAL, 0, 34],
            [3, tadashi.TrEnum.PARTIAL_SHIFT_VAR, 0, 0, -22],
            [3, tadashi.TrEnum.SET_PARALLEL, 1],
        ]
        scop.transform_list(transformations)
        # The only dependence is carried by the outer loop, hence the
        # (shifted) inner loop is parallel.
        self.assertTrue(app.legal)
        mod_app = app.generate_code(ensure_legality=False)
        mod_app.compile()

    @staticmethod
    def _depnodep_scop():
        """Loop nest `(j, i)` where only `j` carries a dependence."""
        app = Simple("examples/inputs/depnodep.c", Pet())
        return app, app.scops[0]

    def test_parallel_with_outer_carried_dep_is_legal(self):
        app, scop = self._depnodep_scop()
        self.assertTrue(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))

    def test_parallel_with_self_carried_dep_is_illegal(self):
        app, scop = self._depnodep_scop()
        self.assertFalse(scop.schedule_tree[1].transform(TrEnum.SET_PARALLEL, 0))

    def test_parallel_does_not_hide_sequential_illegality(self):
        app, scop = self._depnodep_scop()
        self.assertFalse(scop.schedule_tree[1].transform(TrEnum.SCALE, -1))
        self.assertFalse(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))

    def test_parallel_invalidated_by_later_transformation(self):
        app, scop = self._depnodep_scop()
        self.assertTrue(scop.schedule_tree[1].transform(TrEnum.INTERCHANGE))
        self.assertTrue(scop.schedule_tree[1].transform(TrEnum.SET_PARALLEL, 0))
        # Moves the dependence carrying loop right below the pragma.
        self.assertFalse(scop.schedule_tree[2].transform(TrEnum.INTERCHANGE))

    @staticmethod
    def _split_parallel_scop():
        """Nest `(t, i)` of 3 statements, the dependence `S_0 -> S_1` is
        carried by `i`; sequence at node 3."""
        app = Simple("tests/split_parallel.c", Pet())
        return app, app.scops[0]

    def test_parallel_on_split_branch_ignores_filtered_statements(self):
        for split in [[TrEnum.SPLIT, 1], [TrEnum.FULL_SPLIT]]:
            app, scop = self._split_parallel_scop()
            tree = scop.schedule_tree
            self.assertFalse(tree[2].transform(TrEnum.SET_PARALLEL, 0))
            scop.reset()
            self.assertTrue(scop.schedule_tree[3].transform(*split))
            # Node 4 is the `i` loop of `S_0` alone.
            self.assertTrue(scop.schedule_tree[4].transform(TrEnum.SET_PARALLEL, 0))

    def test_parallel_orphaned_by_split_is_illegal(self):
        for split in [[TrEnum.SPLIT, 1], [TrEnum.FULL_SPLIT]]:
            app, scop = self._split_parallel_scop()
            self.assertTrue(scop.schedule_tree[1].transform(TrEnum.INTERCHANGE))
            self.assertTrue(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))
            # Moves the sequence between the mark and its band.
            self.assertFalse(scop.schedule_tree[4].transform(*split))

    def test_stacked_parallel_marks_stay_legal(self):
        app, scop = self._depnodep_scop()
        self.assertTrue(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))
        self.assertTrue(scop.schedule_tree[3].transform(TrEnum.SET_PARALLEL, 0))
        self.assertEqual(scop.schedule_tree[3].node_type, NodeType.MARK)

    def test_swap(self):
        app, scop = self._split_parallel_scop()
        sequence = scop.schedule_tree[3]
        self.assertEqual(sequence.available_args(TrEnum.SWAP), [[0, 1], [0, 2], [1, 2]])
        self.assertTrue(sequence.transform(TrEnum.SWAP, 0, 1))
        # `S_2` reads what `S_1` writes in the same iteration.
        self.assertFalse(scop.schedule_tree[3].transform(TrEnum.SWAP, 1, 2))
        self.assertRaises(ValueError, scop.schedule_tree[3].transform, TrEnum.SWAP, 1, 1)

    def test_swap_keeps_the_tree_shape(self):
        app, scop = self._split_parallel_scop()
        types = [node.node_type for node in scop.schedule_tree]
        scop.schedule_tree[3].transform(TrEnum.SWAP, 0, 2)
        self.assertEqual([node.node_type for node in scop.schedule_tree], types)

    def test_skew(self):
        app, scop = self._split_parallel_scop()
        self.assertFalse(scop.schedule_tree[3].valid_transformation(TrEnum.SKEW))
        self.assertFalse(scop.schedule_tree[1].valid_args(TrEnum.SKEW, 0))
        self.assertTrue(scop.schedule_tree[1].transform(TrEnum.SKEW, 1))
        # `t - 2i` runs against the dependence carried by `i`.
        self.assertFalse(scop.schedule_tree[1].transform(TrEnum.SKEW, -3))

    def test_tile_loop_is_parallel_only_as_a_wavefront(self):
        app = Simple("tests/test_skew.c", Pet())
        scop = app.scops[0]
        scop.schedule_tree[1].transform(TrEnum.TILE_2D, 32, 32)
        self.assertFalse(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))
        scop.rollback()
        self.assertTrue(scop.schedule_tree[1].transform(TrEnum.SKEW, 1))
        self.assertTrue(scop.schedule_tree[2].transform(TrEnum.SET_PARALLEL, 0))

    @staticmethod
    def _nested_scop():
        """`for i {S_0; for j {S_1; S_2}; S_3}`: sequences at nodes 2 and 7."""
        app = Simple("tests/fuzz.c", Pet())
        return app, app.scops[2]

    def _node_types(self, scop, node_type):
        return [n for n in scop.schedule_tree if n.node_type == node_type]

    def test_fuse_embeds_a_statement_without_a_loop(self):
        app, scop = self._nested_scop()
        self.assertTrue(scop.schedule_tree[2].transform(TrEnum.FUSE, 0, 1))
        fused = scop.schedule_tree[4]
        self.assertEqual(fused.node_type, NodeType.BAND)
        self.assertEqual(len(fused.children[0].children), 3)
        self.assertIn("S_0[i] -> [(0)]", fused.yaml_str)

    def test_fuse_respects_the_order_of_embedded_statements(self):
        app, scop = self._nested_scop()
        # `S_3` would run in iteration 0, before the rest of the `j` loop.
        self.assertFalse(scop.schedule_tree[2].transform(TrEnum.FUSE, 1, 2))
        scop.reset()
        self.assertFalse(scop.schedule_tree[2].transform(TrEnum.FULL_FUSE))

    def test_fuse_needs_a_loop(self):
        app, scop = self._nested_scop()
        sequence = scop.schedule_tree[2]
        self.assertEqual(sequence.available_args(TrEnum.FUSE), [[0, 1], [1, 2]])
        self.assertRaises(ValueError, sequence.transform, TrEnum.FUSE, 0, 2)
        loopless = scop.schedule_tree[7]
        self.assertFalse(loopless.valid_transformation(TrEnum.FUSE))
        self.assertFalse(loopless.valid_transformation(TrEnum.FULL_FUSE))

    def test_full_split_flattens_nested_sequences(self):
        app, scop = self._nested_scop()
        self.assertTrue(scop.schedule_tree[7].transform(TrEnum.FULL_SPLIT))
        sequences = self._node_types(scop, NodeType.SEQUENCE)
        self.assertEqual([len(seq.children) for seq in sequences], [4])

    def test_full_split_below_a_band_stays_nested(self):
        app, scop = self._nested_scop()
        self.assertTrue(scop.schedule_tree[2].transform(TrEnum.FULL_SPLIT))
        sequences = self._node_types(scop, NodeType.SEQUENCE)
        self.assertEqual([len(seq.children) for seq in sequences], [3, 2])

    def test_fuse_consumes_the_fused_bands(self):
        app = Simple("tests/test_partial_fuse.c", Pet())
        scop = app.scops[0]
        scop.schedule_tree[3].transform(TrEnum.FUSE, 0, 1)
        fused_band = scop.schedule_tree[3].children[0].children[0]
        self.assertEqual(fused_band.node_type, NodeType.BAND)
        for fused_filter in fused_band.children[0].children:
            self.assertEqual(fused_filter.children[0].node_type, NodeType.LEAF)

    def test_labels(self):
        app = Polybench(Path("correlation"))
        self.assertEqual(app.scops[0].schedule_tree[27].label, "L_4")
        trs = [[27, TrEnum.TILE_1D, 11]]
        app.scops[0].transform_list(trs)
        self.assertEqual(app.scops[0].schedule_tree[27].label, "L_4_tile1d_outer")
        self.assertEqual(app.scops[0].schedule_tree[28].label, "L_4_tile1d_inner")

        app.scops[0].reset()
        trs = [[27, TrEnum.TILE_2D, 11, 13]]
        app.scops[0].transform_list(trs)
        self.assertEqual(app.scops[0].schedule_tree[27].label, "L_4_tile2d_outer")
        self.assertEqual(app.scops[0].schedule_tree[28].label, "L_5_tile2d_outer")

    def test_repeated_code_generation(self):
        base = Path(__file__).parent.parent
        app = Simple(base / "examples/inputs/simple/two_loops.c", Pet())
        node = app.scops[0].schedule_tree[1]
        node.transform(TrEnum.TILE_2D, 12, 4)
        for i in range(30):
            app = app.generate_code(populate_scops=True)

    def test_bad_deps(self):
        app = Simple("tests/bad_deps.c", Pet())
        scop = app.scops[0]
        node = scop.schedule_tree[1]
        # print(node.yaml_str)
        trs = [[2, TrEnum.FULL_SPLIT]]
        valid = scop.transform_list(trs)
        tapp = app.generate_code(ensure_legality=False)
        # print(f"{valid=}")
        # print(tapp.source.read_text())

    def test_legality_new(self):
        app = Polybench("gemm")
        self.assertTrue(app.legal)


class TestInvariants(unittest.TestCase):
    """Every valid transformation runs, and the legal ones keep the
    generated code free of warnings and the output of the program
    unchanged."""

    ARG_RANGE = (-2, 3)

    def _output(self, app: Simple) -> bytes:
        self.addCleanup(app.output_binary.unlink, missing_ok=True)
        flags = ["-Wall", "-Wno-unknown-pragmas"]  # `#pragma scop` is unknown
        compiled = run(app.compile_cmd("") + flags, capture_output=True)
        self.assertEqual(compiled.stderr.decode(), "")
        return run(app.run_cmd(), capture_output=True, check=True).stdout

    @classmethod
    def _candidates(cls, scop):
        """All valid `(node_idx, transformation, args)` of the original `scop`."""
        for node_idx, node in enumerate(scop.schedule_tree):
            for tr in node.available_transformations:
                for args in node.get_args(tr, *cls.ARG_RANGE):
                    if node.valid_args(tr, *args):
                        yield node_idx, tr, args

    def test_valid_transformations(self):
        app = Simple("tests/fuzz.c", Pet())
        expected = self._output(app)
        self.assertEqual(len(app.scops), 6)
        for scop_idx, scop in enumerate(app.scops):
            for node_idx, tr, args in list(self._candidates(scop)):
                with self.subTest(scop=scop_idx, node=node_idx, tr=tr, args=args):
                    if scop.schedule_tree[node_idx].transform(tr, *args):
                        self.assertEqual(self._output(app.generate_code()), expected)
                scop.reset()


    def test_tile_wavefront(self):
        app = Simple("tests/fuzz.c", Pet())
        expected = self._output(app)
        stencil = app.scops[3]
        wavefront = [
            [1, TrEnum.TILE_2D, 2, 2],
            [1, TrEnum.SKEW, 1],
            [2, TrEnum.SET_PARALLEL, 0],
        ]
        stencil.transform_list(wavefront)
        self.assertTrue(stencil.legal)
        self.assertEqual(self._output(app.generate_code()), expected)


    def _parallel_code(self, scop_idx: int, recipe: list) -> tuple:
        """The original and transformed `tests/pragma_placement.c`."""
        app = Simple("tests/pragma_placement.c", Pet())
        app.scops[scop_idx].transform_list(recipe)
        self.assertTrue(app.legal)
        return app, app.generate_code()

    def test_single_iteration_loop_gets_no_pragma(self):
        """Its loop is not generated: the pragma must not move to the
        loop below, which carries a dependence."""
        app, transformed = self._parallel_code(0, [[1, TrEnum.SET_PARALLEL, 0]])
        self.assertNotIn("#pragma omp", transformed.source.read_text())
        self.assertEqual(self._output(transformed), self._output(app))

    def test_pragma_survives_split_loops(self):
        """The loop of the marked band is generated twice, inside an `if`."""
        wavefront = [
            [2, TrEnum.FULL_FUSE],
            [2, TrEnum.PARTIAL_SHIFT_VAR, 0, 0, 1],
            [1, TrEnum.TILE_2D, 4, 4],
            [1, TrEnum.SKEW, 1],
            [2, TrEnum.SET_PARALLEL, 0],
        ]
        app, transformed = self._parallel_code(1, wavefront)
        self.assertEqual(transformed.source.read_text().count("#pragma omp"), 2)
        self.assertEqual(self._output(transformed), self._output(app))

    def test_unroll_and_jam_isolates_full_tiles(self):
        """Full tiles: 4 unrolled iterations; the rest: a loop; no guards."""
        app = Simple("tests/unroll_and_jam.c", Pet())
        outer, inner = app.scops[0].schedule_tree[1:3]
        self.assertFalse(inner.valid_transformation(TrEnum.UNROLL_AND_JAM))
        self.assertFalse(outer.valid_args(TrEnum.UNROLL_AND_JAM, 1))
        self.assertTrue(outer.transform(TrEnum.UNROLL_AND_JAM, 4))
        transformed = app.generate_code()
        code = transformed.source.read_text()
        self.assertEqual(code.count("] += A["), 5 + 1)  # 1: `square`
        self.assertNotIn("if (", code)
        self.assertEqual(self._output(transformed), self._output(app))

    def test_unroll_and_jam_rejects_reversed_dependence(self):
        """`B[i][j]` reads `B[i - 1][j + 1]`: jamming reverses it."""
        app = Simple("tests/unroll_and_jam.c", Pet())
        outer = app.scops[1].schedule_tree[1]
        self.assertFalse(outer.transform(TrEnum.UNROLL_AND_JAM, 4))

    def _check_after_unroll_and_jam(self, scop_idx, jammed_idx, node_idx, step):
        app = Simple("tests/unroll_and_jam.c", Pet())
        scop = app.scops[scop_idx]
        self.assertTrue(scop.schedule_tree[jammed_idx].transform(TrEnum.UNROLL_AND_JAM, 4))
        node = scop.schedule_tree[node_idx]
        self.assertIn(step[0], node.available_transformations)
        self.assertTrue(node.transform(*step))
        self.assertEqual(self._output(app.generate_code()), self._output(app))

    def test_transformations_after_unroll_and_jam(self):
        """On its tile loop, and on a loop above it."""
        steps = [
            [TrEnum.INTERCHANGE],
            [TrEnum.TILE_1D, 4],
            [TrEnum.UNROLL_AND_JAM, 2],
            [TrEnum.FULL_SHIFT_VAL, 3],
        ]
        for scop_idx, jammed_idx, node_idx in [(0, 1, 1), (2, 2, 2), (2, 2, 1)]:
            for step in steps + [[TrEnum.SKEW, 1]] * (node_idx == 1):
                with self.subTest(scop=scop_idx, node=node_idx, step=step):
                    args = (scop_idx, jammed_idx, node_idx, step)
                    self._check_after_unroll_and_jam(*args)

    def test_pragma_below_single_iteration_loops(self):
        """Their iterators are skipped: the pragma stays on its loop."""
        for scop_idx, node_idx in [(2, 2), (3, 3)]:
            with self.subTest(scop=scop_idx):
                recipe = [[node_idx, TrEnum.SET_PARALLEL, 0]]
                app, transformed = self._parallel_code(scop_idx, recipe)
                code = transformed.source.read_text().splitlines()
                pragma = code.index("#pragma omp parallel for")
                self.assertIn(f"_tadashi_{node_idx - 1} = 0", code[pragma + 1])
                self.assertEqual(self._output(transformed), self._output(app))

    def test_fuse_needs_increasing_indices(self):
        sequence = Simple("tests/fuzz.c", Pet()).scops[2].schedule_tree[2]
        self.assertEqual(sequence.node_type, NodeType.SEQUENCE)
        for args in [(0, 0), (1, 0)]:
            self.assertFalse(sequence.valid_args(TrEnum.FUSE, *args))
            with self.assertRaises(ValueError):
                sequence.transform(TrEnum.FUSE, *args)

    def _polly_output(self, app: Simple) -> bytes:
        self.addCleanup(app.output_binary.unlink, missing_ok=True)
        app.compile()
        return run(app.run_cmd(), capture_output=True, check=True).stdout

    def test_polly_handles_schedule_only_transformations(self):
        """They need no entry in `Polly.tr_block`: Polly rejects the illegal
        ones and the rest keeps the output."""
        schedule_only = [TrEnum.SWAP, TrEnum.SKEW, TrEnum.FUSE, TrEnum.FULL_FUSE]
        expected = self._output(Simple("tests/fuzz.c", Pet()))
        app = Simple("tests/fuzz.c", Polly())
        for scop_idx, scop in enumerate(app.scops):
            for node_idx, tr, args in list(self._candidates(scop)):
                if tr not in schedule_only:
                    continue
                with self.subTest(scop=scop_idx, node=node_idx, tr=tr, args=args):
                    scop.schedule_tree[node_idx].transform(tr, *args)
                    if app.legal:
                        transformed = app.generate_code()
                        self.assertEqual(self._polly_output(transformed), expected)
                scop.reset()


class TestCtadashiLLVM(unittest.TestCase):
    @unittest.skip("wip llvm")
    def test_foobar(self):
        # app = Polybench("gemm")
        app = tadashi.apps.SimpleLLVM(get_inputs_path() / "depnodep.c", Pet())
        print(app.source.exists())
        # node = app.scops[0].schedule_tree[2]
        node = app.scops[0].schedule_tree[1]
        # print(node.yaml_str)
        # tr = [tadashi.TrEnum.FULL_SPLIT]
        tr = [TrEnum.TILE2D, 3, 3]
        legal = node.transform(*tr)
        # print(node.yaml_str)
        tapp = app.generate_code()
        print(f"{legal=}")
        self.assertTrue(True)


def setup():
    test_dir = Path(__file__).parent
    for app_path in test_dir.glob("test_*.c"):

        def ch(app_path):
            return lambda self: self.check(app_path)

        test_name = app_path.with_suffix("").name
        setattr(TestCcScop, test_name, ch(app_path))


setup()
