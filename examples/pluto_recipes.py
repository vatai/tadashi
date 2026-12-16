#!/usr/bin/env python
"""Pluto's PolyBench optimisations, recreated with Tadashi transformations.

`RECIPES` maps each PolyBench kernel to the list of transformations
`[node_idx, transformation, *args]` which gives the schedule the
polyhedral compiler Pluto (`polycc`, default flags) finds for it:
tiling with tiles of 32, loop fusion/distribution, statement
reordering, skewing, tile wavefronts and parallel loops (everything
except unroll-and-jam).  `TUNING` holds the transformations which
make up for it (unroll-and-jam, a loop interchange or a loop option),
`TILE_SIZES` the tile sizes which differ from Pluto's; `tuned(kernel)`
applies all of them.

Print the code of a kernel optimised this way:

    python examples/pluto_recipes.py gemm

`examples/evaluation/pluto/verify.py` checks and measures the recipes.

"""

import sys

from tadashi import TrEnum as T
from tadashi.scop import AstLoopType
from tadashi.apps import Polybench

# Distribute `for i {for j S1; for k for j S2}`, tile both nests as (i, j[, k]).
SYRK_LIKE = [
    [2, T.FULL_SPLIT],
    [8, T.INTERCHANGE],
    [7, T.TILE_3D, 32, 32, 32],
    [3, T.TILE_2D, 32, 32],
    [9, T.SET_PARALLEL, 0],
    [3, T.SET_PARALLEL, 0],
]

TILE = {1: T.TILE_1D, 2: T.TILE_2D, 3: T.TILE_3D}
ATOMIC = AstLoopType.ATOMIC.value
SEPARATE = AstLoopType.SEPARATE.value


def tile_parallel(node_idx: int, num_dims: int, *point_loops_to_sink: int) -> list:
    """Tile a nest with 32, sink point loops, run the first tile loop in parallel."""
    return [
        [node_idx, TILE[num_dims]] + [32] * num_dims,
        *[[loop_idx, T.INTERCHANGE] for loop_idx in point_loops_to_sink],
        [node_idx, T.SET_PARALLEL, 0],
    ]


def tile_wavefront(node_idx: int, num_dims: int) -> list:
    """Tile a nest with 32; the second tile loop is parallel on the wavefront."""
    return [
        [node_idx, TILE[num_dims]] + [32] * num_dims,
        [node_idx, T.SKEW, 1],
        [node_idx + 1, T.SET_PARALLEL, 0],
    ]


def swaps(*pairs: tuple) -> list:
    return [[1, T.SWAP, idx1, idx2] for idx1, idx2 in pairs]


# Sequence `i S1; (i, j) S2; i S3; (i, j) S4`, the last nest with tiles `(j, i)`.
ATAX_LIKE = (
    [[13, T.INTERCHANGE]]
    + tile_parallel(13, 2, 15)
    + tile_parallel(10, 1)
    + tile_parallel(6, 2)
    + tile_parallel(3, 1)
)

def fused_products(child_idx: int, first_band: int) -> list:
    """Fuse the first two tile loops of adjacent products `(i, j, k)`, `(i, k, j)`.

    The first band of the first product is at `first_band`; the point
    loops of both become `(i, k, j)`.

    """
    return [
        [first_band + 6, T.INTERCHANGE],
        [first_band + 5, T.TILE_3D, 32, 32, 32],
        [first_band, T.TILE_3D, 32, 32, 32],
        [1, T.FUSE, child_idx, child_idx + 1],
        [first_band + 1, T.FULL_FUSE],
        [first_band + 6, T.INTERCHANGE],
        [first_band, T.SET_PARALLEL, 0],
    ]


# Lists of `[node_idx, transformation, *args]`, applied to the only scop.
RECIPES = {
    "2mm": [[seq, T.FULL_SPLIT] for seq in [5, 4, 14, 13]]
    + swaps((1, 2), (0, 1))
    + [[1, T.FUSE, 0, 1], [4, T.FULL_FUSE]]
    + fused_products(1, 11)
    + tile_parallel(3, 2),
    "3mm": [[seq, T.FULL_SPLIT] for seq in [5, 4, 14, 13, 23, 22]]
    + swaps((0, 2), (1, 4), (2, 3))
    + [[1, T.FUSE, 0, 1], [4, T.FULL_FUSE]]
    + fused_products(3, 20)
    + tile_parallel(16, 2)
    + tile_parallel(11, 3, 15)
    + tile_parallel(3, 2),
    "atax": [[7, T.FULL_SPLIT]] + swaps((0, 1), (1, 2)) + ATAX_LIKE,
    "bicg": [[12, T.FULL_SPLIT], [7, T.FULL_SPLIT]]
    + swaps((0, 1), (1, 3), (2, 3))
    + ATAX_LIKE,
    # Not Pluto's schedule (five parallel loop nests): the original nest in
    # parallel `i` tiles, i.e. one parallel region.
    "gesummv": tile_parallel(1, 1),
    "covariance": [[19, T.FULL_SPLIT], [18, T.FULL_SPLIT], [4, T.FULL_SPLIT]]
    + swaps((3, 4), (2, 3), (1, 2), (0, 1))
    + [[1, T.FUSE, 6, 7], [27, T.FULL_FUSE]]
    + tile_parallel(26, 2)
    + tile_parallel(21, 3, 25)
    + tile_parallel(17, 2)
    + tile_parallel(14, 1)
    + tile_parallel(10, 2, 12)
    + tile_parallel(7, 1)
    + tile_parallel(3, 2),
    "correlation": [[seq, T.FULL_SPLIT] for seq in [41, 36, 29, 28, 14, 4]]
    + swaps((0, 14), (1, 11), (2, 10), (4, 14), (5, 11), (6, 10), (7, 14))
    + swaps((9, 11), (11, 14), (12, 14), (13, 14))
    + [[1, T.FUSE, 2, 3], [1, T.FUSE, 2, 3]]
    + [[25, T.INTERCHANGE], [1, T.FUSE, 5, 6], [26, T.FULL_FUSE]]
    + [[1, T.FUSE, 6, 7], [1, T.FUSE, 6, 7]]
    + tile_parallel(51, 2)
    + tile_parallel(46, 3, 50)
    + tile_parallel(42, 2)
    + tile_parallel(33, 1)
    + [[25, T.INTERCHANGE]]
    + tile_parallel(25, 2, 27)
    + tile_parallel(22, 1)
    + tile_parallel(18, 2, 20)
    + tile_parallel(9, 1)
    + tile_parallel(5, 2),
    "gramschmidt": [[15, T.FULL_SPLIT]]
    + [[2, T.SWAP, idx, idx + 1] for idx in [3, 2, 1, 0]]
    + [[2, T.SPLIT, 1], [24, T.TILE_1D, 32], [20, T.TILE_1D, 32], [8, T.FUSE, 4, 5]]
    + [[27, T.INTERCHANGE], [27, T.TILE_1D, 32]]
    + [[23, T.INTERCHANGE], [23, T.TILE_1D, 32], [20, T.SET_PARALLEL, 0]]
    + tile_parallel(17, 1)
    + tile_parallel(3, 2),
    "deriche": tile_parallel(111, 2) + tile_parallel(63, 2),
    "floyd-warshall": tile_wavefront(2, 2),
    # Hyperplanes `(t, t + i, 2t + i + j)`.
    "seidel-2d": [[2, T.FULL_SHIFT_VAR, 0, 1]]
    + [[3, T.FULL_SHIFT_VAR, 0, 2], [3, T.FULL_SHIFT_VAR, 1, 1]]
    + tile_wavefront(1, 3),
    # Diamond tiling: hyperplanes `(2t - i, 2t + i)`, second statement shifted by 1.
    "jacobi-1d": [[1, T.SCALE, 2], [1, T.FULL_SHIFT_VAR, 1, -1]]
    + [[1, T.PARTIAL_SHIFT_VAL, 1, 1], [7, T.FULL_SHIFT_VAL, 1]]
    + [[4, T.FULL_SHIFT_VAR, 0, 2], [7, T.FULL_SHIFT_VAR, 0, 2], [2, T.FULL_FUSE]]
    + tile_wavefront(1, 2)
    + [[4, T.FULL_SHIFT_VAR, 1, 1]],
    # Diamond tiling: hyperplanes `(2t - i, 2t + i, 2t + j)`.
    "jacobi-2d": [[1, T.SCALE, 2], [1, T.FULL_SHIFT_VAR, 1, -1]]
    + [[1, T.PARTIAL_SHIFT_VAL, 1, 1]]
    + [[8, T.FULL_SHIFT_VAL, 1], [9, T.FULL_SHIFT_VAL, 1]]
    + [[band, T.FULL_SHIFT_VAR, 0, 2] for band in [4, 5, 8, 9]]
    + [[2, T.FULL_FUSE], [3, T.FULL_FUSE]]
    + tile_wavefront(1, 3)
    + [[5, T.FULL_SHIFT_VAR, 1, 1]],
    # Diamond tiling: hyperplanes `(2t - i, 2t + i, 2t + j, 2t + k)`; the fourth
    # tile loop is created below the first three and moved up.
    "heat-3d": [[1, T.SCALE, 2], [1, T.FULL_SHIFT_VAR, 1, -1]]
    + [[1, T.PARTIAL_SHIFT_VAL, 0, 1]]
    + [[band, T.FULL_SHIFT_VAL, 1] for band in [9, 10, 11]]
    + [[band, T.FULL_SHIFT_VAR, 0, 2] for band in [4, 5, 6, 9, 10, 11]]
    + [[2, T.FULL_FUSE], [3, T.FULL_FUSE], [4, T.FULL_FUSE]]
    + [[4, T.TILE_1D, 32], [1, T.TILE_3D, 32, 32, 32]]
    + [[6, T.INTERCHANGE], [5, T.INTERCHANGE], [4, T.INTERCHANGE]]
    + [[1, T.SKEW, 1], [2, T.SET_PARALLEL, 0]]
    + [[6, T.FULL_SHIFT_VAR, 1, 1]],
    # Hyperplanes `(t - j, t + j, t + i)`, with `i = 0` for the statement without
    # an `i` loop and the last statement shifted by `(0, 1, 1)`.
    "fdtd-2d": [[band, T.INTERCHANGE] for band in [7, 11, 15]]
    + [[band, T.FULL_SHIFT_VAR, 0, 1] for band in [4, 7, 8, 11, 12, 15, 16]]
    + [[15, T.FULL_SHIFT_VAL, 1], [16, T.FULL_SHIFT_VAL, 1]]
    + [[2, T.FULL_FUSE], [3, T.FULL_FUSE], [3, T.PARTIAL_SHIFT_VAR, 0, 0, 1]]
    + [[1, T.PARTIAL_SHIFT_VAR, 0, 1, -1]]
    + [[1, T.PARTIAL_SHIFT_VAR, statement, 2, -1] for statement in [1, 2, 3]]
    + tile_wavefront(1, 3)
    + [[5, T.PARTIAL_SHIFT_VAR, 0, 1, 1]]
    + [[5, T.PARTIAL_SHIFT_VAR, statement, 2, 1] for statement in [1, 2, 3]]
    + [[6, T.INTERCHANGE]],
    # `x[i] /= L[i][i]` is embedded in the `j` loop at `j = i`.
    "trisolv": [[2, T.SPLIT, 1], [7, T.FULL_FUSE], [7, T.PARTIAL_SHIFT_VAR, 1, 0, 1]]
    + tile_wavefront(6, 2)
    + tile_parallel(3, 1),
    # One `(i, j, k)` band, `A[i][j] /= A[j][j]` embedded at `k = j`.
    "lu": [[5, T.FULL_FUSE], [5, T.PARTIAL_SHIFT_VAR, 1, 1, 1]]
    + [[2, T.FULL_FUSE], [3, T.FULL_FUSE]]
    + tile_wavefront(1, 3)
    + [[6, T.INTERCHANGE]],
    # One `(i, j, k)` band with the statements embedded at `(i, j, j)`,
    # `(i, k, i)` and `(i, i, i)`.
    "cholesky": [[5, T.FULL_FUSE], [2, T.FULL_FUSE], [3, T.FULL_FUSE]]
    + [[2, T.PARTIAL_SHIFT_VAR, 2, 0, 1], [3, T.PARTIAL_SHIFT_VAR, 1, 0, 1]]
    + [[3, T.PARTIAL_SHIFT_VAR, 2, 0, 1], [3, T.PARTIAL_SHIFT_VAR, 3, 1, 1]]
    + tile_wavefront(1, 3),
    "nussinov": tile_wavefront(1, 2),
    # Pluto neither tiles nor parallelises these.
    "durbin": [],
    "ludcmp": [],
    "symm": [],
    "gemm": SYRK_LIKE[:3] + [[11, T.INTERCHANGE]] + SYRK_LIKE[3:],
    "syrk": SYRK_LIKE,
    "syr2k": SYRK_LIKE,
    "trmm": [
        [3, T.FULL_SPLIT],
        [2, T.FULL_SPLIT],
        [3, T.INTERCHANGE],
        [3, T.TILE_3D, 32, 32, 32],
        [6, T.INTERCHANGE],
        [7, T.INTERCHANGE],
        [11, T.TILE_2D, 32, 32],
        [11, T.SET_PARALLEL, 0],
        [3, T.SET_PARALLEL, 0],
    ],
    "mvt": [
        [1, T.FULL_FUSE],
        [2, T.FULL_FUSE],
        [1, T.TILE_2D, 32, 32],
        [1, T.SET_PARALLEL, 0],
    ],
    "gemver": [
        [3, T.INTERCHANGE],
        [1, T.FUSE, 0, 1],
        [4, T.FULL_FUSE],
        [14, T.TILE_2D, 32, 32],
        [14, T.SET_PARALLEL, 0],
        [11, T.TILE_1D, 32],
        [11, T.SET_PARALLEL, 0],
        [3, T.TILE_2D, 32, 32],
        [5, T.INTERCHANGE],
        [3, T.SET_PARALLEL, 0],
    ],
    "doitgen": [
        # Pluto also tiles and parallelises the two loops over `sum`; a
        # parallel region around 160 elements costs more than the loop.
        [6, T.FULL_SPLIT],
        [8, T.TILE_2D, 32, 32],
        [10, T.INTERCHANGE],
        [8, T.SET_PARALLEL, 0],
    ],
}


# Applied after `RECIPES`, where Pluto is faster because of its unroll-and-jam.
TUNING = {
    # Point loops `(i, k, j)`: the compiler vectorises the innermost `j`.
    "syrk": [[15, T.INTERCHANGE]],
    "cholesky": [[6, T.INTERCHANGE]],
    # Pluto's unroll-and-jam of the middle point loop.
    "syr2k": [[15, T.UNROLL_AND_JAM, 4]],
    "trmm": [[8, T.UNROLL_AND_JAM, 8]],
    "covariance": [[39, T.UNROLL_AND_JAM, 8]],
    "correlation": [[69, T.UNROLL_AND_JAM, 8]],
    # Also keep the tile on the diagonal inside the parallel loop (atomic).
    "trisolv": [[11, T.UNROLL_AND_JAM, 8], [10, T.SET_LOOP_OPT, 0, ATOMIC]],
    # Distribute the fused innermost loop: the compiler vectorises both halves.
    "gemver": [[22, T.UNROLL_AND_JAM, 8], [8, T.FULL_SPLIT]],
    # The five statements in loop nests of their own inside each tile (sums in
    # registers), eight rows of `A` / `B` at once.
    "gesummv": [[11, T.FULL_SPLIT], [4, T.FULL_SPLIT]]
    + [[15, T.UNROLL_AND_JAM, 8], [11, T.UNROLL_AND_JAM, 8]],
    # Eight rows of `A` at once in both products (rows untiled in the first).
    "atax": [[23, T.UNROLL_AND_JAM, 8], [11, T.UNROLL_AND_JAM, 8]],
    # As atax: 16 rows of `A` at once in `A' r`, eight (untiled) in `A p`.
    "bicg": [[23, T.UNROLL_AND_JAM, 16], [11, T.UNROLL_AND_JAM, 8]],
    # Distribute the products inside the `i` tile loop: sums in registers; the
    # second as `(j, i)` (vectorised `i`); eight rows of `A` at once in both.
    "mvt": [[seq, T.FULL_SPLIT] for seq in [6, 5, 4]]
    + [[11, T.INTERCHANGE], [11, T.UNROLL_AND_JAM, 8], [6, T.UNROLL_AND_JAM, 8]],
    # Two rows of `C4` at once.
    "doitgen": [[11, T.UNROLL_AND_JAM, 2]],
    # Point loops `(t + i, 2t + i + j, t)`: along the innermost `t` the value
    # carried to the next iteration is the last term of the sum (1 add + 1 div).
    "seidel-2d": [[5, T.INTERCHANGE], [6, T.INTERCHANGE]],
    # Separate loops instead of guards for the cells next to the diagonal.
    "nussinov": [[5, T.SET_LOOP_OPT, 0, SEPARATE]],
    # Distribute the fused, guarded innermost loop: one vectorised loop per
    # statement.
    "fdtd-2d": [[8, T.FULL_SPLIT]],
    # Eight rows of `B` at once: `C` is loaded once for eight products.
    "gemm": [[15, T.UNROLL_AND_JAM, 8]],
    # Both column passes in one `j` loop, both row passes in one `i` loop: the
    # input column / row of the second pass is still in the cache.
    "deriche": [[1, T.FUSE, 11, 12], [1, T.FUSE, 8, 9]],
}


# Tile sizes used instead of Pluto's 32, by the node of the `TILE` step: a
# longer vectorised loop (LARGE dataset, 12 threads).
TILE_SIZES = {
    "covariance": {21: (32, 128, 32)},
    "correlation": {46: (32, 128, 32)},
    "trmm": {3: (40, 32, 32)},
    # Whole rows (4096 > 2 TSTEPS + N) in the vectorised `k` loop; diamonds of
    # 20: 6-7 tiles per wavefront (parallel region) instead of 4-5.
    "heat-3d": {4: (4096,), 1: (20, 20, 32)},
    # `A x`: whole rows (4096 > N), no interleaved row pieces; `A' tmp`: longer `j`.
    "atax": {6: (32, 4096), 13: (256, 32)},
    # `A p`: whole rows (4096 > M); `A' r`: longer `j` (no reload of stored `s`).
    "bicg": {6: (32, 4096), 13: (256, 32)},
    # Whole rows and columns (4096 > N) in `i` tiles of 128 (the vectorised loop).
    "mvt": {1: (128, 4096)},
    # Smaller tiles for the innermost `t` point loop (see `TUNING`).
    "seidel-2d": {1: (16, 16, 16)},
    # 50 wavefronts (parallel regions) instead of 126.
    "trisolv": {6: (80, 80)},
    # Values stored in a tile are reloaded later (no store-to-load stalls); 13
    # wavefronts (parallel regions) instead of 64.
    "jacobi-1d": {1: (176, 176)},
    # Whole rows (4096 > 2 TSTEPS + N) in the vectorised `j` loop; diamonds of 22.
    "jacobi-2d": {1: (22, 22, 4096)},
    # Longer innermost `j` loops (diamonds of 112 in `(t, j)`); 10 wavefronts
    # (parallel regions) instead of 33.
    "fdtd-2d": {1: (112, 112, 32)},
    # Whole rows of `C` and `B` (4096 > NJ) in the vectorised `j` loop.
    "gemm": {7: (32, 4096, 32)},
    # Whole rows (4096 > H) in the vectorised `j` loop of both sums.
    "deriche": {111: (32, 4096), 63: (32, 4096)},
}


def retiled(benchmark: str) -> list:
    """Pluto's schedule of `benchmark` with the tile sizes of `TILE_SIZES`."""
    sizes = TILE_SIZES.get(benchmark, {})
    return [
        [idx, tr, *sizes[idx]] if tr in TILE.values() and idx in sizes else step
        for step in RECIPES[benchmark]
        for idx, tr in [step[:2]]
    ]


def tuned(benchmark: str) -> list:
    """Pluto's schedule of `benchmark`, retiled and followed by its tuning."""
    return retiled(benchmark) + TUNING.get(benchmark, [])


def optimised(benchmark: str, **polybench_kwargs) -> Polybench:
    """The PolyBench kernel `benchmark` with the tuned schedule of Pluto."""
    app = Polybench(benchmark, **polybench_kwargs)
    app.scops[0].transform_list(tuned(benchmark))
    return app.generate_code()


def main():
    for benchmark in sys.argv[1:] or sorted(RECIPES):
        print(optimised(benchmark).source.read_text())


if __name__ == "__main__":
    main()
