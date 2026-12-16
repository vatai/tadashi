# Review: `recreating-pluto-2`

## Branch & Scope

- **Branch:** `recreating-pluto-2` (`HEAD` at `a92b119`, verifying post-review housekeeping commits `15ff5c4`, `433bb8f`, `a92b119` after `0afd35f` / `07a9f81`)
- **Base:** `origin/cgo` (`2d7e843`)
- **Diff:** 27 files changed, +2123 / -195 (`tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}`, `tadashi/{__init__.py,_tr_wrappers.py,apps.py,scop.py,transformations.pxd,translators.py}`, `examples/{README.org,pluto_recipes.py,evaluation/pluto/verify.py}`, `tests/{fuzz.c,pragma_placement.c,split_parallel.c,test_apps.py,test_ccscop.py,test_pluto_recipes.py,test_skew.c,test_swap.c,unroll_and_jam.c}`, `.claude/agents/tadashi-fixer.md`, `PLAN.md`, `README.md`, `recreating-pluto-2-review.md`).

## Verdict

**APPROVE**

All findings (1 Blocker, 2 Major, 2 Minor) are resolved. No source, test, or example file changed since `0afd35f`; the previously open Minor item is closed per user decision (`TILE_SIZES` stays in `examples/pluto_recipes.py`) and verified cleanup of all 31 untracked binaries/dumps in `examples/polybench`.

## Open Findings

### Blocker

*(None.)*

### Major

*(None.)*

### Minor

*(None.)*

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

5. **[Resolved — Minor] Untracked binaries in `examples/polybench` and `TILE_SIZES` confirmation (`15ff5c4`, `433bb8f`, `a92b119`)**
   - User confirmed keeping `TILE_SIZES` in `examples/pluto_recipes.py` and instructed deletion of the 31 untracked binaries in `examples/polybench` (29 `*.pluto.EXTRALARGE_O3.x`, 2 `deriche-TMPFILE-*.dump`).
   - Verified `find examples/polybench -type f \( -name '*.x' -o -name '*.dump' -o -name '*.o' -o -name '*.out' -o -executable \)` returns empty; the 104 remaining untracked files in `examples/polybench` are solely text Pluto references (29 `*.pluto.c` and 75 `*.pluto.cloog`).

## Checks Run

- **Delta check (`0afd35f..a92b119`):** `git diff 0afd35f..HEAD -- tadashi/ tests/ examples/` is empty; only `.claude/agents/tadashi-fixer.md` (`07a9f81`), `recreating-pluto-2-review.md` (`c5c2588`), and `PLAN.md` (`c5c2588`, `15ff5c4`, `433bb8f`, `a92b119`, `# Plan/Steps` only; `# Goal` and `# Specification` unchanged) changed.
- **Submodule hygiene (`a92b119`):** `git -C examples/polybench status --short` shows 104 untracked text files (29 `*.pluto.c`, 75 `*.pluto.cloog`); `find examples/polybench -type f \( -name '*.x' -o -name '*.dump' -o -name '*.o' -o -name '*.out' -o -executable \)` reports 0 matches.
- **Formatting (`a92b119`):** `opt/llvm21/bin/clang-format --dry-run --Werror` on `tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}` and `tests/{fuzz,pragma_placement,split_parallel,unroll_and_jam}.c` — **0 violations**.
- **Code/test/probe verification carried over from unchanged `0afd35f`:**
  - Clean scratch build (`python3 setup.py build --build-base /tmp/tadashi-review2-build`) — 0 C/C++ warnings.
  - Full unit test suite — **102 tests, 5 skipped, 0 failures** (`147.778s`).
  - PolyBench recipe verification (`verify.py --dataset SMALL --repeat 1`) on 12 kernels (all 7 `UNROLL_AND_JAM`-tuned kernels + 5 wavefront/diamond kernels) — all `legal: True`, `new warnings: []`, `same output: True`.
  - Targeted soundness probes (multi-step `UNROLL_AND_JAM`, `SET_PARALLEL` beneath single-iteration/unrolled loops, edge-case bounds/sequences) — all clean (0 GCC warnings, 0 ISL errors/refcount leaks, matching outputs).
  - Guardrail audit: all added/modified functions `< 25` lines (`codegen()` shortened to 33 lines); `paper/` untouched; no existing `tests/test_*.c` modified; `Polly.tr_block()` includes `UNROLL_AND_JAM`; no Fugaku-specific Python logic.
