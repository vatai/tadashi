# Review: `recreating-pluto-2`

## Branch & Scope

- **Branch:** `recreating-pluto-2` (`HEAD` at `c746ec4`)
- **Base:** `origin/cgo` (`2d7e843`)
- **Diff:** 25 files changed, +1727 / -170 (`tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}`, `tadashi/{__init__.py,_tr_wrappers.py,apps.py,scop.py,transformations.pxd,translators.py}`, `examples/{README.org,pluto_recipes.py,evaluation/pluto/verify.py}`, `tests/{fuzz.c,pragma_placement.c,split_parallel.c,test_apps.py,test_ccscop.py,test_pluto_recipes.py,test_skew.c,test_swap.c,unroll_and_jam.c}`, `PLAN.md`, `README.md`).

## Verdict

**REQUEST CHANGES**

The core schedule-legality rewrite (`ccscop.cc`), `SWAP`, `SKEW`, relaxed `FUSE`/`FULL_FUSE`, `FULL_SPLIT` flattening, `UNROLL_AND_JAM` code quality, ISL reference counting, function lengths (`< 25` lines across all added/modified functions), and 29-kernel PolyBench parity are strong. However, targeted soundness probes uncovered **1 Blocker** and **2 Major** bugs that break multi-step search/composability and pragma placement, plus **2 Minor** hygiene items.

## Open Findings

### Blocker

1. **`UNROLL_AND_JAM` anchors the schedule subtree, causing subsequent `valid()` transformations on ancestor bands (and on the tile band itself) to fail in ISL and corrupt `current_node` to `NULL`**
   - **Location:** `tadashi/src/transformations.c:751-782` (`isolate`, `tadashi_unroll_and_jam`), `tadashi/scop.py:266-656` (`TransformInfo` subclasses).
   - **Issue:** `tadashi_unroll_and_jam` attaches `isolate[...]` AST build options to both the outer tile band and the inner point band. In ISL, `isolate` anchors the subtree (`isl_schedule_node_is_subtree_anchored`), so `isl_schedule_node_delete`, `isl_schedule_node_band_shift`, and `isl_schedule_node_band_scale` fail and return `NULL` on that band and every ancestor band above it. All corresponding `TransformInfo.valid()` methods (`TILE_1D/2D/3D`, `INTERCHANGE`, `SKEW`, `SCALE`, `*_SHIFT_*`, `UNROLL_AND_JAM`, `FULL_SPLIT`, `FUSE`, `FULL_FUSE`) continue to return `True` and appear in `available_transformations`. In multi-step use (e.g., MCTS or evolutionary search), applying any of them after `UNROLL_AND_JAM` corrupts `ccScop::current_node` to `NULL`, leaks `isl_ctx` references, and crashes subsequent `scop.schedule_tree` calls.
   - **Evidence:**
     - 2D nest (`UNROLL_AND_JAM(4)` on node 1, then `INTERCHANGE` / `TILE_1D(4)` / `UNROLL_AND_JAM(2)` on node 1): `valid() == True`, then ISL prints `isl_schedule_node.c:2842: cannot delete band node with anchored subtree`, `transform()` returns `False`, and `scop.schedule_tree` raises `ValueError: -1 is not a valid NodeType`.
     - 3D nest (`UNROLL_AND_JAM(4)` on inner node 2, then `TILE_1D(4)` / `INTERCHANGE` / `SKEW(1)` on outer node 1): `valid() == True`, then ISL prints `isl_schedule_node.c:2842: cannot delete band node with anchored subtree` or `isl_schedule_node.c:1973: cannot shift band node with anchored subtree`, `scop.schedule_tree` raises `ValueError: -1 is not a valid NodeType`, and shutdown logs `isl_ctx.c:305: isl_ctx not freed as some objects still reference it`.
   - **Instruction:** Fix the anchored-subtree hazard using one of two approaches:
     - *(Preferred for search composability)* Keep the schedule tree unanchored during transformations (e.g., attach a mark/metadata during `tadashi_unroll_and_jam` and compute/apply `isolate` on a copy of the schedule inside `codegen()` in `tadashi/src/codegen.c`), **or**
     - Expose `isl_schedule_node_is_subtree_anchored` on `Node` and have every band-modifying/deleting `TransformInfo.valid()` return `False` when anchored so `available_transformations` never advertises a crashing transformation.
     - Add regression tests in `tests/test_ccscop.py` covering: (a) multi-step transformations after `UNROLL_AND_JAM` (both on the tile band and on an outer ancestor band), and (b) a negative legality test proving an illegal `UNROLL_AND_JAM` (e.g., a `(1, -1)` dependence) returns `False`.

### Major

2. **`after_mark` silently drops `#pragma omp parallel for` whenever any ancestor band has a single iteration**
   - **Location:** `tadashi/src/codegen.c:494-513` (`after_mark`, `annotate_band_loop`).
   - **Issue:** `after_mark` builds the expected iterator name `"_tadashi_%d"` from `isl_space_dim(isl_ast_build_get_schedule_space(build), isl_dim_set)`. When any band above the mark is degenerate (single iteration, e.g., `for (int i = 0; i < 1; ...)` or an outer `TILE_2D(32, 32)` tile loop when `N < 32`), ISL omits that dimension from `isl_ast_build_get_schedule_space(build)` while still advancing the iterator counter for the emitted inner loop. `after_mark` therefore looks for `_tadashi_0` instead of `_tadashi_1` (or `_tadashi_1` instead of `_tadashi_2`) and silently drops `#pragma omp parallel for` from a multi-iteration parallel loop (`legal == True`).
   - **Evidence:**
     - Direct ISL probe on `domain: "[n] -> { S_0[i = 0, j] : 0 <= j < n }"` with `L_0(i) -> mark("pragma_parallel_0") -> L_1(j)`: `before_mark` and `after_mark` both observe `schedule_space dim=0`, while ISL emits `for (int _tadashi_1 = 0; _tadashi_1 < n; _tadashi_1 += 1)`.
     - `for (int i = 0; i < 20; i++) for (int j = 0; j < 1000; j++) A[i][j] = i + j;` with `TILE_2D(32, 32)` + `SET_PARALLEL(0)` on node 2 (`j_tile`): `legal=True`, emits `for(int _tadashi_1 = 0; _tadashi_1 <= 999; _tadashi_1 += 32)` with **0** `#pragma omp` directives.
     - Middle degenerate loop (`i < n`, `j < 1`, `k < n`, `SET_PARALLEL(0)` on `k`): `legal=True`, emits `for(int _tadashi_2 = 0; _tadashi_2 < n; _tadashi_2 += 1)` with **0** `#pragma omp` directives.
   - **Instruction:** Stop deriving the iterator name from `isl_space_dim(isl_ast_build_get_schedule_space(build), isl_dim_set)`. Instead, annotate the marked band's `for` loops using AST-build callbacks matched on the exact `isl_ast_build` schedule-space depth (e.g., track active pragma marks via `isl_ast_build_set_before_each_mark` / `after_each_mark` and annotate loops in `isl_ast_build_set_after_each_for` when the loop's schedule-space depth matches the mark's depth). Keep single-iteration marked loops unannotated and split marked loops all annotated. Add a regression test in `tests/test_ccscop.py` / `tests/pragma_placement.c` for a parallel loop beneath a degenerate outer band.

3. **`FuseInfo.valid_args` accepts `loop_idx1 >= loop_idx2`, corrupting `current_node` in `tadashi_fuse`**
   - **Location:** `tadashi/scop.py:400-406` (`FuseInfo.valid_args`), `tadashi/src/transformations.c:181-204, 310-325` (`_fuse_get_filters`, `tadashi_fuse`).
   - **Issue:** `FuseInfo.valid_args` (modified on this branch) checks only that both indices are in range and at least one starts with a band; it accepts `loop_idx1 == loop_idx2` and `loop_idx1 > loop_idx2`, even though `available_args` only generates `arg1 < arg2` and `_fuse_get_filters` assumes `idx1 < idx2`.
   - **Evidence:** On a 3-child sequence, `seq.valid_args(TrEnum.FUSE, 0, 0)` and `seq.valid_args(TrEnum.FUSE, 1, 0)` both return `True`. Calling `seq.transform(TrEnum.FUSE, 1, 0)` prints `isl_schedule_node.c:1184: node has no children` and `isl_schedule_tree.c:1480: not a filter node`, leaks `isl_ctx`, and leaves `current_node == NULL` (`scop.schedule_tree` raises `ValueError: -1 is not a valid NodeType`).
   - **Instruction:** Require `0 <= loop_idx1 < loop_idx2 < len(node.children)` in `FuseInfo.valid_args` (matching `SwapInfo.valid_args` at `tadashi/scop.py:475-476`) and `assert(idx1 < idx2)` in `tadashi_fuse`, and add a test asserting `FUSE(0, 0)` and `FUSE(1, 0)` raise `ValueError`.

### Minor

4. **`.clang-format` violations in `tadashi/src/transformations.h` and stale note in `PLAN.md`**
   - **Location:** `tadashi/src/transformations.h:20,28-30`, `PLAN.md:237`.
   - **Issue:** `opt/llvm21/bin/clang-format` is available in the workspace (contrary to `PLAN.md:237`). It passes with zero violations on `tadashi/src/ccscop.cc`, `tadashi/src/ccscop.h`, `tadashi/src/codegen.c`, `tadashi/src/transformations.c`, and `tests/{fuzz,pragma_placement,split_parallel,unroll_and_jam}.c`, but fails on `tadashi/src/transformations.h`, including the newly added lines 20, 28, 30 (`isl_schedule_node * node` spacing) and extra blank line 29.
   - **Instruction:** Format the added declarations in `tadashi/src/transformations.h` (or format the header consistently with `.clang-format`) and update `PLAN.md` Step 6 with the `opt/llvm21/bin/clang-format` verification result.

5. **Untracked artifacts in working tree / `examples/polybench` submodule**
   - **Location:** Repo root (`.outfilename`, `.regtile`, `.srcfilename`, `examples/evaluation/pluto/.{outfilename,regtile,srcfilename}`, `examples/inputs/depnodep`), `examples/polybench` (135 untracked files including `*.pluto.EXTRALARGE_O3.x` binaries and `deriche-TMPFILE-*.dump`).
   - **Issue:** None are tracked in git and `PLAN.md:234` notes the pre-existing submodule artifacts, but `# Specification` requires no compiled binaries in `examples/polybench`.
   - **Instruction:** Confirm with the user whether to clean the untracked `*.x` / `*.dump` binaries in `examples/polybench` and confirm keeping `TILE_SIZES` in `examples/pluto_recipes.py` (flagged in `PLAN.md:242`).

## Resolved Findings

*(First review on this branch; no prior review items.)*

## Checks Run

- **Clean scratch build:** `python3 setup.py build --build-base /tmp/tadashi-review-build` — succeeded with 0 C/C++ warnings on `ccscop.cc`, `codegen.c`, `transformations.c` (scratch dir removed afterward).
- **Full unit test suite:** `PYTHONPATH=/tmp/tadashi-review-build/lib.linux-x86_64-cpython-312 python3 -P -m unittest discover tests -v --locals` (with `examples` symlinked into the scratch build dir) — **98 tests, 5 skipped, 0 failures** (`157.985s`).
- **Formatting:** `opt/llvm21/bin/clang-format --dry-run --Werror` on `tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}` and `tests/{fuzz,pragma_placement,split_parallel,unroll_and_jam}.c` — 0 violations except `tadashi/src/transformations.h`.
- **Function length & guardrail audit:** All added/modified C/C++ and Python functions are `< 25` lines; `paper/` untouched; no existing `tests/test_*.c` modified; `# Goal` and `# Specification` unchanged since user-approved `c2b1604`; `Polly.tr_block()` includes `UNROLL_AND_JAM`; no Fugaku-specific Python logic.
- **Targeted soundness probes:** Multi-step `UNROLL_AND_JAM` + ancestor/self transforms, illegal `UNROLL_AND_JAM`, degenerate outer/middle loops above `SET_PARALLEL`, `TILE_2D(32, 32)` on `20x1000` + `SET_PARALLEL`, `FUSE(0, 0)` / `FUSE(1, 0)`, and direct ISL `before_mark`/`after_mark` C probe (all temp files cleaned; `git status` and `examples/polybench` unchanged).
