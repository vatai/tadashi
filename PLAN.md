# Goal

Recreate Pluto's polyhedral optimization and code-generation capabilities cleanly in Tadashi so that, across the convertible PolyBench benchmarks (all 29; `adi.c` is out of scope), Tadashi can express Pluto's schedules, emit sound parallel pragmas (and unroll-and-jam if warranted by performance), and generate clean, correct C code with equivalent semantics and comparable performance.

# Specification

## Environment & Repository Rules

- If `pjsub` is on `PATH`, you are on the Fugaku supercomputer: execute build/test/benchmark workloads on compute nodes via launch scripts. Keep Fugaku-specific code strictly in launch scripts; Python code must contain no Fugaku-specific logic. On Fugaku, login nodes do not share `/tmp` with compute nodes.
- The paper corresponding to the project is in `paper/`. Do not modify `paper/` unless explicitly asked.
- Always work on branch `recreating-pluto-2` (never commit to `main`). After completing each step, summarize results, observations, and conclusions in a proposed commit message and wait for user confirmation before committing (unless explicitly instructed otherwise).
- Do not commit generated `*.pluto.c` reference files, binaries, build outputs, or temporary artifacts. Do not leave compiled binaries inside the `examples/polybench` submodule.
- Keep `PLAN.md` updated as work progresses (update `# Plan/Steps` only; `# Goal` and `# Specification` are static unless explicitly changed by the user).

## Verification Criteria (No Disassembly-Identity Chasing)

Do **not** use GCC `objdump -d` disassembly equality (`compare_asm.sh`) as a target. Verify equivalence and quality using four sound criteria instead:

1. **Schedule & structural equivalence:** Compare transformed polyhedral schedules (`isl_union_map` / schedule tree) and loop structure against Pluto (`polycc` **default** flags, not just `--nounrolljam`).
2. **Functional correctness:** Generated C code compiles cleanly (`-Wall`, no new warnings from generated code such as `_tadashi_*`, pragmas, or syntax; pre-scop C89 iterators like `int i, j, k;` declared outside `#pragma scop` in PolyBench — which Pluto also triggers — are excluded) and produces identical outputs to the original PolyBench kernel (`-DPOLYBENCH_DUMP_ARRAYS`).
3. **Pragma & legality soundness:** Every parallel pragma must be backed by a verified polyhedral legality check (including negative tests proving illegal transformations/pragmas are rejected).
4. **Performance parity:** Compare runtime of Tadashi-generated binaries against default `polycc` (and original) on PolyBench (single-threaded and multi-threaded).

## Engineering Guardrails (Mandatory)

- **Minimal, principled changes:** Do not add new source files, functions, or `TrEnum` transformations beyond what is approved below without first proving a concrete capability gap and getting approval. Never add speculative checks without proof of a failure.
- **No CLooG-cosmetic hacks in `codegen.c`:** Do **not** implement `reorder_minmax_args`, `alphabetical_params`, `isl_options_set_ast_build_prefer_pdiv(ctx, 0)`, unconditional top-of-scop `int _tadashi_*; int lbp, ubp; register int lbv, ubv;` declarations, or `lbp/ubp`/`lbv/ubv` hoisting unless proven necessary for correctness or measured runtime performance. Keep Tadashi's C99 block-scoped `for (int _tadashi_k = ...)` iterators (which are already thread-private inside `#pragma omp parallel for`).
- **No bogus or unsound `TrEnum` entries:** Do **not** add `LIMIT_PARAM`, `SET_GUARD`, `SET_GUARD_PARAM`, `SET_PARALLEL_PRIVATE`, or `SET_VECTOR`. Every `TrEnum` transformation must:
  1. Be a genuine, sound, input-size-independent polyhedral or codegen transformation;
  2. Fit Tadashi's scalar-argument `TransformInfo` contract (`valid()`, `valid_args()`, `available_args()`, `get_args()`) without introducing empty-domain / reward-hacking exploits or no-op bloat for MCTS or evolutionary search;
  3. Be added to `Polly.tr_block()` in `tadashi/translators.py` if it relies on Pet codegen nodes (marks, loop opts) unsupported by Polly JSCoP export.
- **No fake-band reordering:** Sequence reordering must reorder the `SEQUENCE` node's children directly, never by inserting a constant-valued `BAND` node above the sequence, and never by serializing Python lists as comma-separated strings across Cython.
- **Soundness of all marks & legality checks:**
  - `ccScop::check_legality()` must **always** check sequential legality (`_check_legality`) in addition to mark legality — never skip sequential checks when positioned at a mark.
  - Legality checking must validate **all** `pragma_*` marks anywhere in the schedule tree, respecting outer `FILTER`/domain constraints (`isl_schedule_node_get_prefix_schedule_relation`) and never silently passing orphaned marks whose child is no longer a `BAND`.
- **No silent test regeneration:** Never regenerate existing `tests/test_*.c` expectations to mask regressions. Any intentional change to existing codegen requires explicit justification and user confirmation first.
- **Code quality:** Follow `.clang-format` for C/C++ and repo conventions for Python. Keep functions short (`< 25` lines) and single-responsibility. Use `snprintf` (never unbounded `sprintf`) and keep ISL reference-counting ownership clean and uniform.

## Scope Note

- Pluto (`polycc` / Clan) fails to parse `adi.c` (cast syntax error at line 81). `adi` is out of scope for Pluto parity comparisons.

# Plan/Steps

Status legend: `[ ]` open, `[~]` in progress, `[x]` done.

1. `[x]` **Establish baseline and verification harness.** (Committed in `1043cac`.)
   - `[x]` Baseline on `recreating-pluto-2` @ `2d7e8437` (Arch, Python 3.14, LLVM 23.1.5, gcc): 72 tests, 5 skipped, 2 environmental errors:
     - `tests.test_translators.TestPolly.test_wip` writes to `/tmp/output.o` (read-only in the agent sandbox; unrelated to the code).
     - `tests.test_apps.TestPolybench.test_end2end_polly`: with LLVM 23 Polly exports linearised accesses for gemm (`MemRef0[1100i0 + i1]`, no delinearisation of the fixed-size arrays), so Polly itself rejects `FULL_SPLIT`.
   - `[x]` `polycc`: built Pluto 0.13.0 in local docker image `pluto-ref:0.13.0` (Ubuntu 22.04, clang 14). Dockerfile and reference outputs live in gitignored `deps/build/pluto-out/`.
   - `[x]` Verification script `examples/evaluation/pluto/verify.py`: reports legality, new `-Wall` warnings vs original, `POLYBENCH_DUMP_ARRAYS` equality, and runtimes of original / Tadashi / default `polycc`.

2. `[x]` **Audit Pluto's real capabilities across all 29 PolyBench kernels and lock in design decisions.** (Audit committed in `1043cac`; decisions below finalized after review.)
   - **Capability matrix** (default `polycc` 0.13.0 on 29 kernels; `UJ` = 8×8 unroll-and-jam):

     | Group | Kernels | What Pluto does | Expressible in Tadashi today |
     |---|---|---|---|
     | A1: tile + distribute/fuse + interchange + parallel | gemm, syrk, syr2k, trmm, mvt, gemver, doitgen | 1D/2D/3D tiling (32), full/partial fusion or distribution, loop interchange, intra-tile point-loop interchange, parallel outer tile loop; UJ on all but mvt | **Yes** (recipes in `examples/evaluation/pluto/verify.py`, all legal + identical output), except UJ |
     | A2: A1 + statement reordering | 2mm, 3mm, atax, bicg, gesummv, covariance, correlation, gramschmidt | as A1, but the top-level statement order changes (e.g. 2mm: `S3,S1 \| S2,S4`, atax: `S2,S3,S1,S4`) | **No**: sequence children cannot be reordered |
     | B: tile wavefront | lu, cholesky, trisolv, floyd-warshall, nussinov, seidel-2d | tiling, then first tile dimension becomes `T1 + T2` so the second tile loop is parallel; seidel-2d also skews (`t, t+i, 2t+i+j`), nussinov reverses `i` | **No**: a band cannot be skewed by its child band (point-loop skew/reversal is expressible with `FULL_SHIFT_VAR`/`SCALE`) |
     | C: diamond tiling | jacobi-1d, jacobi-2d, heat-3d, fdtd-2d | hyperplanes `(2t-i, 2t+i, ...)` (expressible: `SCALE` + `FULL_SHIFT_VAR` + `PARTIAL_SHIFT_VAL`), tiling, tile wavefront | **No**: same single gap as B |
     | D: scalar embedding | lu, cholesky, trisolv (and symm) | a lower-dimensional statement is placed in a deeper band at `k = j` (e.g. lu `S2: (i, j, j)`) so the whole nest is one tilable band | **No**: `FUSE` requires every fused child to start with a band |
     | E: no optimisation | durbin, ludcmp, symm, deriche | no tiling; durbin/ludcmp/symm get no pragma at all, deriche gets 2 parallel loops | Yes (identity / `SET_PARALLEL`) |

   - **Empirical findings:**
     - Pluto's `#pragma ivdep` + `#pragma vector always` are Intel pragmas ignored by GCC and Clang (`-Wunknown-pragmas`). Rewriting them to `#pragma GCC ivdep` gave no speedup (often slower; see table in Step 5).
     - Unroll-and-jam is mixed on GCC: ~3× slower on `gemm`, `2mm`, `3mm`, slower on `syrk`, `syr2k`, `lu`; 1.3–1.5× faster on `trmm`, `doitgen`, `covariance`, `correlation`, `gramschmidt` (1T).
   - **Approved design decisions for Steps 4–5:**
     1. **`TrEnum.SWAP(idx1, idx2)` on `NodeType.SEQUENCE` only** (not `SET`, since `SET` children are unordered and swapping them is a search-space no-op): genuine child reordering via `isl_schedule_node_insert_sequence` with the permuted filter list + `isl_schedule_node_sequence_splice_children`; `available_args` = all `(idx1, idx2)` pairs with `idx1 < idx2`. Unblocks Group A2.
     2. **`TrEnum.SKEW(coeff)` on a band with a single band child:** `band += coeff * child_band` via `isl_schedule_node_band_shift`. Keep ISL's default scaled tile loops (`tile_scale_tile_loops=1`) so `tile_Nd` and all existing tile tests stay unchanged. Document explicitly that with scaled tile loops, `coeff=1` produces the `(t1 + t2)` wavefront for square tiles (e.g., Pluto's `32×32`), while rectangular tiles (`s1 != s2`) skew in scaled units (`s1*t1 + coeff*s2*t2`). Unblocks Groups B and C.
     3. **Relaxed `FUSE`/`FULL_FUSE` + safe `FULL_SPLIT` flattening:**
        - Allow fusing a child that has no band (using schedule `0`, so `PARTIAL_SHIFT_VAR` can place it at `k = j`), **provided at least one fused child starts with a `BAND`** (never fuse two band-less children into a pointless all-zero band).
        - In `tadashi_full_split`, flatten directly nested sequences **only when the split node itself is `isl_schedule_node_sequence`** (never splice a `SET` node into an outer `SEQUENCE`). Check and update any recipe node indices affected by the `-2` shift on nested sequences.
        - Unblocks Group D.
     4. **Do NOT add `SET_VECTOR`:** empirically proven no-op for Pluto's pragmas and no benefit for `#pragma GCC ivdep` on GCC.
     5. **Defer unroll-and-jam:** finish Groups A2/B/C/D and review full 29-kernel benchmark numbers before deciding whether `TILE_1D(f)` + `INTERCHANGE` + `SET_LOOP_OPT(UNROLL)` (or ISL `isolate`) is worth pursuing.

3. `[x]` **Fix existing transformation, legality, and verification-harness bugs.**
   - `[x]` Committed in `a896a9e`: `tadashi_fuse` deletes consumed child bands (`test_fuse_consumes_the_fused_bands`); `ccScop::check_legality()` always runs sequential checks, walks all `pragma_*` marks, and checks prefix-aware band legality (`4` new tests + updated `test_transformation_list`).
   - `[x]` **`_deltas_at_band` and ancestor `FILTER`s: not a bug, no code change.** Confirmed empirically and in ISL (`isl_schedule_node_get_prefix_schedule_union_map` already intersects with all outer filters, `universe_filter = 0`, differing from `..._relation` only on root domain constraints, which `dep` already lives inside). `test_parallel_on_split_branch_ignores_filtered_statements` (`SPLIT` and `FULL_SPLIT`, cross-statement dependence carried by the split loop, `SET_PARALLEL` on the branch without self-dependence returns `True`) passes on `a896a9e` and is kept as a regression test.
   - `[x]` **`_pragma_is_legal` for non-band / stacked marks:** a `pragma_*` mark is unwrapped through nested marks (`_marked_node`) and is illegal if its target is not a `BAND`. Before: `SET_PARALLEL` followed by `SPLIT`/`FULL_SPLIT` left `MARK -> SEQUENCE`, reported `legal == True` and the pragma was silently missing from the generated code. Tests: `test_parallel_orphaned_by_split_is_illegal` (fails on `a896a9e`), `test_stacked_parallel_marks_stay_legal`.
   - `[x]` **`_band_carries_no_dep` guards against a null / empty `dep`** (`Polly`-constructed `ccScop`s).
   - `[x]` **`examples/evaluation/pluto/verify.py`:** exits non-zero (listing the benchmarks) if any is not `legal` or has a different output; all binaries (including `.dump`) are removed in a `finally` block. Checked with `--dataset SMALL` on the 7 recipes: all legal, same output, `git status` of `examples/polybench` unchanged by the run.
   - `[x]` **Invariant/fuzz test** `tests.test_ccscop.TestInvariants` on `tests/fuzz.c` (3 scops: dependent nest, 0-param loop, nested sequence): all 281 valid `(node, transformation, args)` of `available_transformations` + `get_args(-2, 3)` run without exception; the 210 legal ones compile without `-Wall` warnings and print the same output as the original (15 s). `FUSE`/`FULL_FUSE` are not valid anywhere in this input and hence not covered.
   - Observations (local machine: Ubuntu, Python 3.12, gcc, isl of `third_party/opt`):
     - Suite: 81 tests, 5 skipped, 3 failures (`test_partial_shift_val`, `test_partial_shift_var`, `test_scale`) which fail identically on `a896a9e`: the isl in `third_party/opt` prints different (equivalent) loop bounds than the expectations.
     - `[x]` **Resolved (`-Wunused-variable` on pre-scop iterators):** Do **not** touch declarations outside `#pragma scop` (those are C89 iterators in PolyBench itself; Pluto's `polycc` triggers the exact same warnings). Verification criterion 2 updated accordingly.

4. `[x]` **Implement the approved schedule-expressiveness additions.**
   - `[x]` **`TrEnum.SWAP(idx1, idx2)`** on `NodeType.SEQUENCE` with `>= 2` children; `valid_args`: `0 <= idx1 < idx2 < len(children)`; `available_args`: all such pairs.
     - `tadashi_swap` inserts a sequence with the swapped filter list above the node (`isl_schedule_node_insert_sequence`). `isl_schedule_node_sequence_splice_children` turned out to be unnecessary: isl restricts each copy of the original sequence to its single remaining child, so the copies vanish and the tree keeps its shape (`test_swap_keeps_the_tree_shape`). It would also be harmful, since it would flatten a child which itself is a sequence.
     - Tests: `test_swap` (legal swap, illegal swap of dependent statements, invalid args), `tests/test_swap.c` (codegen).
   - `[x]` **`TrEnum.SKEW(coeff)`** on a `BAND` whose only child is a `BAND`; `coeff != 0` (0 would be a no-op).
     - `tadashi_skew`: `band += coeff * child_band` via `isl_schedule_node_band_shift`, tuple id kept. Scaled tile loops are kept, see the comment of `tadashi_skew` for rectangular tiles.
     - Tests: `test_skew` (legal, illegal, invalid node/arg), `test_tile_loop_is_parallel_only_as_a_wavefront` (after `TILE_2D` the second tile loop is not parallel, after `SKEW(1)` it is), `tests/test_skew.c` (codegen of the wavefront), `TestInvariants.test_tile_wavefront` (the wavefront of the `stencil` scop of `tests/fuzz.c` prints the output of the original).
   - `[x]` **Relaxed `FUSE` / `FULL_FUSE` and safe `FULL_SPLIT` sequence flattening**:
     - A child without a band is fused with schedule `0` (`_pop_schedule_below_filter`), provided at least one fused child starts with a `BAND` (`FuseInfo.valid_args`, `FullFuseInfo.valid`, `assert` in `tadashi_full_fuse`). `tadashi_fuse` now isolates the two children and calls `tadashi_full_fuse` on them, so the fused band is labelled `Fused` in both cases (only visible change: the label of the tiled bands of gemver).
     - `tadashi_full_split` splices the split sequence into the sequence above it if there is one (`_flatten_into_parent_sequence`); never for a `SET`.
     - Tests: `test_fuse_embeds_a_statement_without_a_loop`, `test_fuse_respects_the_order_of_embedded_statements` (illegal embedding), `test_fuse_needs_a_loop` (two band-less children are rejected), `test_full_split_flattens_nested_sequences`, `test_full_split_below_a_band_stays_nested`.
     - **Not tested:** `FULL_SPLIT` on a `SET` inside a `SEQUENCE`. No input was found where a `SET` is the child of a `BAND` inside a `SEQUENCE` (pet's only `SET` in PolyBench, in nussinov, is the child of a `FILTER`; see the correction in Step 5); the guard is the type check at the top of `_flatten_into_parent_sequence`.
     - Recipes: only doitgen was affected by the flattening (node indices after its `FULL_SPLIT` shifted by `-2`); the statements have the same schedules as before. The other 6 final schedules are identical to those of `8c38605` (gemver up to the label).
   - `[x]` **Cross-backend & search-space verification:**
     - `[x]` `tests/fuzz.c` extended to 6 scops: a `stencil` (wavefront) and a function with two `#pragma scop` blocks, the second with two independent adjacent loops. `TestInvariants.test_valid_transformations` runs 511 valid transformations, 408 of them legal (33 s), including `SWAP`, `SKEW`, `FUSE` and `FULL_FUSE`.
     - `[x]` `Polly.tr_block()` is unchanged: `SWAP`, `SKEW` and the relaxed `FUSE`/`FULL_FUSE` only change the schedule. `test_polly_handles_schedule_only_transformations` applies all of their valid instances on `tests/fuzz.c` through Polly: the illegal ones are rejected by `App.legal`, the others print the output of the original (15 s).
   - Other changes made along the way:
     - `Polybench.dump_arrays` removes its `.dump` binary (`tests.test_apps` left one in the `examples/polybench` submodule on every run).
     - `verify.py` no longer counts unused pre-scop iterators as new warnings (criterion 2): all 7 recipes report no new warnings, legal, same output (`--dataset SMALL`).
   - Suite (local machine): 92 tests, 5 skipped, the same 3 failures as in Step 3.

5. `[~]` **Reproduce Pluto optimizations and benchmark across all 29 PolyBench kernels.**
   - `[x]` Group A1 (7 kernels: `gemm`, `syrk`, `syr2k`, `trmm`, `mvt`, `gemver`, `doitgen`) reproduced with existing transformations; recipes in `examples/evaluation/pluto/verify.py`. All: `scop.legal == True`, identical dumped arrays (gcc and clang, 12 threads), no pragma/iterator warnings. Runtime in seconds, `LARGE_DATASET`, gcc `-O3 -fopenmp`, min of 3, 12-thread machine:

     | Kernel | orig 1T | Tadashi 1T | Pluto 1T | orig 12T | Tadashi 12T | Pluto 12T |
     |---|---|---|---|---|---|---|
     | 2mm | 0.557 | 0.291 | 0.672 | 0.556 | 0.063 | 0.135 |
     | 3mm | 0.92 | 0.473 | 1.19 | 0.923 | 0.0977 | 0.224 |
     | atax | 0.00366 | 0.00413 | 0.00479 | 0.00447 | 0.00152 | 0.00158 |
     | bicg | 0.00283 | 0.0052 | 0.00479 | 0.00283 | 0.00134 | 0.00151 |
     | cholesky | 0.858 | 0.265 | 0.326 | 0.859 | 0.0819 | 0.0823 |
     | correlation | 0.996 | 0.168 | 0.14 | 0.998 | 0.0478 | 0.0403 |
     | covariance | 1.7 | 0.15 | 0.139 | 1.7 | 0.0438 | 0.0402 |
     | deriche | 0.131 | 0.138 | 0.153 | 0.131 | 0.121 | 0.121 |
     | doitgen | 0.164 | 0.101 | 0.0991 | 0.165 | 0.0946 | 0.096 |
     | durbin | 0.00188 | 0.00188 | 0.00189 | 0.00235 | 0.00235 | 0.00236 |
     | fdtd-2d | 0.623 | 1.61 | 2.22 | 0.654 | 0.302 | 0.281 |
     | floyd-warshall | 12.1 | 9.28 | 18.6 | 12 | 1.56 | 2.92 |
     | gemm | 0.164 | 0.241 | 0.482 | 0.166 | 0.0477 | 0.0979 |
     | gemver | 0.00764 | 0.00878 | 0.00707 | 0.00801 | 0.00246 | 0.00239 |
     | gesummv | 0.00144 | 0.00149 | 0.0023 | 0.00133 | 0.000429 | 0.000759 |
     | gramschmidt | 2.36 | 0.352 | 0.386 | 2.36 | 0.0883 | 0.112 |
     | heat-3d | 1.22 | 1.92 | 1.61 | 1.21 | 0.6 | 0.534 |
     | jacobi-1d | 0.000435 | 0.00361 | 0.00338 | 0.000825 | 0.000574 | 0.000407 |
     | jacobi-2d | 0.619 | 0.916 | 2.79 | 0.619 | 0.173 | 0.3 |
     | lu | 1.79 | 0.435 | 0.619 | 1.78 | 0.102 | 0.147 |
     | ludcmp | 1.73 | 1.73 | 1.73 | 1.73 | 1.73 | 1.73 |
     | mvt | 0.0053 | 0.0105 | 0.0107 | 0.0057 | 0.00131 | 0.00135 |
     | nussinov | 2.19 | 2.24 | 2.07 | 2.18 | 0.524 | 0.551 |
     | seidel-2d | 13.5 | 10.5 | 10.4 | 13.5 | 1.73 | 1.72 |
     | symm | 0.751 | 0.787 | 0.797 | 0.788 | 0.786 | 0.802 |
     | syr2k | 0.472 | 0.438 | 0.384 | 0.471 | 0.0907 | 0.0867 |
     | syrk | 0.243 | 0.139 | 0.177 | 0.246 | 0.0343 | 0.0431 |
     | trisolv | 0.00145 | 0.00154 | 0.00125 | 0.00174 | 0.000493 | 0.000628 |
     | trmm | 0.596 | 0.102 | 0.0815 | 0.598 | 0.0211 | 0.0174 |

     - The table is the second measurement (after the isl rebuild), with the `TUNING` of `examples/pluto_recipes.py` applied on top of Pluto's schedules.
     - 12 threads: Tadashi is at most 1.25x slower than Pluto on 28 of 29 kernels and at least 1.7x faster on 2mm, 3mm, gemm, floyd-warshall, jacobi-2d. Largest remaining gaps: jacobi-1d (1.4x, sub-millisecond runtime), trmm (1.22x), correlation (1.19x).
     - Tiling makes the small/stencil kernels slower than the original on 1 thread for both tools (fdtd-2d, heat-3d, jacobi-1d/2d, mvt, atax, bicg).
   - `[x]` **Tuning to match Pluto's unroll-and-jam** (`TUNING`, `tuned()` in `examples/pluto_recipes.py`; no change to Tadashi itself). Pluto/Tadashi runtime ratio at 1T / 12T, before -> after:
     - syrk: `[15, INTERCHANGE]` (point loops `(i, k, j)`, gcc vectorises the innermost `j`): 0.44 / 0.48 -> 1.27 / 1.26 (Tadashi now faster).
     - cholesky: `[6, INTERCHANGE]` (same idea): 0.71 / 0.66 -> 1.23 / 1.00.
     - covariance, correlation: unroll-and-jam by 4 of the `k` point loop (`TILE_1D 4`, `INTERCHANGE`, `SET_LOOP_OPT UNROLL`): 0.80 / 0.80 -> 0.93 / 0.92 and 0.77 / 0.79 -> 0.83 / 0.84.
     - Observation: isl's `UNROLL` guards every unrolled iteration of a partial tile with an `if` inside the innermost loop. With factor 8 this is slower than no unrolling (covariance 0.42, trmm 0.11, syrk 0.54); `SEPARATE` on the tile loop does not split full from partial tiles. A guard-free unroll-and-jam needs isl's `isolate` build option, i.e. a new transformation (not implemented, needs approval).
     - Tried without gain: tile sizes other than 32 (trmm, cholesky, covariance, jacobi-1d), point loop orders of trmm and covariance, the syrk interchange on syr2k (1T 1.15, 12T 0.84).
     - `tests/test_pluto_recipes.py`: tuned recipes legal; cholesky and covariance (tuned) keep output and pragmas with the SMALL dataset (with MINI the tile loops have one iteration and correctly get no pragma).
     - Conclusion: Pluto's speed is matched within 1.25x (except the sub-millisecond jacobi-1d) without unroll-and-jam in Tadashi's code generator; loop interchange is the better substitute where it is legal.
   - `[ ]` Decide with the user whether a guard-free unroll-and-jam (isl `isolate`, new transformation) is worth adding for trmm, correlation, covariance (remaining gap 1.1-1.2x).

6. `[ ]` **Final verification and summary.**
   - `[ ]` Run the full test suite (`python -m unittest -v --locals`) and confirm zero regressions.
   - `[ ]` Verify `git status` is clean inside `examples/polybench` (no leftover compiled binaries).
   - `[ ]` Audit `git diff cgo..HEAD` against all `# Specification` guardrails (function length `< 25` lines, `.clang-format`, `Polly.tr_block()`, search-space soundness via `available_transformations` and `get_args`).
   - `[ ]` Record final per-benchmark coverage, correctness, and performance summary against default Pluto in `PLAN.md`.
