# Review: `recreating-pluto-2`

## Branch & Scope

- **Branch:** `recreating-pluto-2` (`HEAD` at `07a9f81`, reviewing fixes in `0afd35f` and agent prompt in `07a9f81`)
- **Base:** `origin/cgo` (`2d7e843`)
- **Diff:** 27 files changed, +2135 / -195 (`tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}`, `tadashi/{__init__.py,_tr_wrappers.py,apps.py,scop.py,transformations.pxd,translators.py}`, `examples/{README.org,pluto_recipes.py,evaluation/pluto/verify.py}`, `tests/{fuzz.c,pragma_placement.c,split_parallel.c,test_apps.py,test_ccscop.py,test_pluto_recipes.py,test_skew.c,test_swap.c,unroll_and_jam.c}`, `.claude/agents/tadashi-fixer.md`, `PLAN.md`, `README.md`, `recreating-pluto-2-review.md`).

## Verdict

**APPROVE**

All 1 Blocker, 2 Major, and 1 formatting Minor findings from the previous review (`ab49eb2`) are cleanly resolved in `0afd35f` and verified by regression tests, targeted soundness probes, `clang-format`, and the full 102-test suite (0 failures). Only one non-blocking Minor housekeeping item awaiting user confirmation remains open.

## Open Findings

### Blocker

*(None.)*

### Major

*(None.)*

### Minor

1. **Untracked artifacts in working tree / `examples/polybench` submodule and `TILE_SIZES` confirmation**
   - **Location:** Repo root (`.outfilename`, `.regtile`, `.srcfilename`, `examples/evaluation/pluto/.{outfilename,regtile,srcfilename}`, `examples/inputs/depnodep`), `examples/polybench` (135 untracked files including pre-existing `*.pluto.EXTRALARGE_O3.x` binaries and `deriche-TMPFILE-*.dump`), `examples/pluto_recipes.py:278-283` (`TILE_SIZES`).
   - **Issue:** None of these files are tracked in git, and neither the test suite nor `verify.py` creates new ones, but `# Specification` requires no compiled binaries inside `examples/polybench`, and `PLAN.md:242,287` flags `TILE_SIZES` (dataset-specific tile sizes in `examples/pluto_recipes.py`) for user confirmation.
   - **Evidence:** `git -C examples/polybench status --short | wc -l` reports 135 untracked entries (unchanged across test/verify runs).
   - **Instruction:** User decision needed: confirm whether to remove the pre-existing untracked `*.x` / `*.dump` binaries in `examples/polybench`, and confirm keeping `TILE_SIZES` in `examples/pluto_recipes.py`.

## Resolved Findings

1. **[Resolved — Blocker] `UNROLL_AND_JAM` anchored the schedule subtree (`0afd35f`)**
   - `tadashi_unroll_and_jam` (`tadashi/src/transformations.c:715-723`) now tiles, interchanges, and inserts an `unroll_and_jam_<factor>` mark above the point loop, keeping the schedule tree unanchored for all subsequent transformations.
   - `prepare_marks` / `apply_unroll_and_jam` (`tadashi/src/codegen.c:666-693`) materializes the `isolate` AST build options inside `codegen()` on its own schedule and safely drops marks if subsequent transformations altered the 3-loop nest or moved the point loop outside `[0, factor)`.
   - Verified via `test_transformations_after_unroll_and_jam` (13 multi-step cases), `test_unroll_and_jam_rejects_reversed_dependence`, and additional probes (3D double `UNROLL_AND_JAM`, `UNROLL_AND_JAM` + `SET_PARALLEL` on outer/tile/jammed/point/innermost loops, small loop `N < factor`, shifted point loop, jammed loop with `SEQUENCE` body) — all clean with 0 ISL errors/leaks and matching outputs.

2. **[Resolved — Major] `after_mark` silently dropped `#pragma omp parallel for` beneath single-iteration bands (`0afd35f`)**
   - `store_pragma_depth` (`tadashi/src/codegen.c:590-601`) stores `isl_schedule_node_get_schedule_depth(node)` in the mark `isl_id` user pointer prior to `apply_unroll_and_jam` / AST generation; `after_mark` (`tadashi/src/codegen.c:501-518`) formats `_tadashi_<depth>` from that stored depth instead of `isl_ast_build_get_schedule_space`.
   - Verified via `test_pragma_below_single_iteration_loops`, `test_single_iteration_loop_gets_no_pragma`, `test_pragma_survives_split_loops`, and targeted probes (`20x1000` `TILE_2D(32, 32)` + `SET_PARALLEL(0)` on `j_tile`, outer `SET_LOOP_OPT(UNROLL)` + inner `SET_PARALLEL`, 3D `UNROLL_AND_JAM` + innermost `SET_PARALLEL`, degenerate outer loop + `SEQUENCE` + `SET_PARALLEL`, degenerate outer loop + stacked `SET_PARALLEL`).

3. **[Resolved — Major] `FuseInfo.valid_args` accepted `loop_idx1 >= loop_idx2` (`0afd35f`)**
   - `FuseInfo.valid_args` (`tadashi/scop.py:404`) now checks `0 <= loop_idx1 < loop_idx2 < len(node.children)` and `tadashi_fuse` (`tadashi/src/transformations.c:314`) asserts `idx1 < idx2`.
   - Verified via `test_fuse_needs_increasing_indices` (`FUSE(0, 0)` and `FUSE(1, 0)` return `False` from `valid_args` and raise `ValueError`).

4. **[Resolved — Minor] `.clang-format` violations in `tadashi/src/transformations.h` and stale note in `PLAN.md` (`0afd35f`)**
   - `tadashi/src/transformations.h` formatted cleanly; `PLAN.md:237` updated. Verified 0 violations across all modified/added C/C++ sources and test inputs.

## Checks Run

- **Clean scratch build:** `python3 setup.py build --build-base /tmp/tadashi-review2-build` — succeeded with 0 C/C++ warnings on `ccscop.cc`, `codegen.c`, `transformations.c` (scratch dir removed afterward).
- **Full unit test suite:** `PYTHONPATH=/tmp/tadashi-review2-build/lib.linux-x86_64-cpython-312:. python3 -P -m unittest discover tests -v --locals` (with `examples` symlinked into the scratch build dir) — **102 tests, 5 skipped, 0 failures** (`147.778s`).
- **Formatting:** `opt/llvm21/bin/clang-format --dry-run --Werror` on `tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}` and `tests/{fuzz,pragma_placement,split_parallel,unroll_and_jam}.c` — **0 violations**.
- **PolyBench recipe verification (`--dataset SMALL --repeat 1`):** `verify.py` on all 7 `UNROLL_AND_JAM`-tuned kernels (`syr2k`, `trmm`, `covariance`, `correlation`, `trisolv`, `gemver`, `gesummv`) plus 5 wavefront/diamond kernels (`cholesky`, `fdtd-2d`, `heat-3d`, `jacobi-1d`, `nussinov`) — all `legal: True`, `new warnings: []`, `same output: True`; inspected generated `trmm` code confirming 8 unrolled unguarded statements and `#pragma omp parallel for` on `_tadashi_0`.
- **Targeted soundness probes:** 3D double `UNROLL_AND_JAM` (`j` then `i`), `UNROLL_AND_JAM` + `SET_PARALLEL` (outer / tile / jammed / point / innermost below unrolled point loop), `20x1000` `TILE_2D(32, 32)` + `SET_PARALLEL(0)`, outer `UNROLL` + inner `SET_PARALLEL`, `N=2 < factor=4` `UNROLL_AND_JAM(4)`, `UNROLL_AND_JAM(4)` + shifted point loop, `UNROLL_AND_JAM(4)` over `SEQUENCE` body, degenerate outer loop + `SEQUENCE` + `SET_PARALLEL`, and degenerate outer loop + stacked `SET_PARALLEL` — all clean (0 GCC warnings, 0 ISL errors/refcount leaks, matching outputs).
- **Guardrail & hygiene audit:** All functions added/modified in `0afd35f` are 7–18 lines (`< 25` lines; `codegen()` shortened to 33 lines); `paper/` untouched; no existing `tests/test_*.c` modified; `# Goal` and `# Specification` unchanged since `c2b1604`; `Polly.tr_block()` includes `UNROLL_AND_JAM`; no Fugaku-specific Python logic added; `git status` and `examples/polybench` unchanged after all checks.
