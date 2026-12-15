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

5. `[x]` **Reproduce Pluto optimizations and benchmark across all 29 PolyBench kernels.**
   - `[x]` Group A1 (7 kernels: `gemm`, `syrk`, `syr2k`, `trmm`, `mvt`, `gemver`, `doitgen`) reproduced with existing transformations; recipes in `examples/evaluation/pluto/verify.py`. All: `scop.legal == True`, identical dumped arrays (gcc and clang, 12 threads), no pragma/iterator warnings. Runtime in seconds, `LARGE_DATASET`, gcc `-O3 -fopenmp`, min of 3, 12-thread machine:

     | Kernel | orig 1T | Tadashi 1T | Pluto 1T | orig 12T | Tadashi 12T | Pluto 12T |
     |---|---|---|---|---|---|---|
     | gemm | 0.163 | 0.201 | 0.618 | 0.167 | 0.044 | 0.123 |
     | syrk | 0.192 | 0.287 | 0.365 | 0.188 | 0.063 | 0.074 |
     | syr2k | 0.485 | 0.413 | 0.501 | 0.482 | 0.097 | 0.118 |
     | trmm | 0.502 | 0.091 | 0.072 | 0.539 | 0.020 | 0.016 |
     | mvt | 0.0047 | 0.0117 | 0.0114 | 0.0049 | 0.0016 | 0.0017 |
     | gemver | 0.0066 | 0.0073 | 0.0052 | 0.0078 | 0.0023 | 0.0021 |
     | doitgen | 0.165 | 0.097 | 0.086 | 0.165 | 0.103 | 0.088 |

     Single-threaded unroll-and-jam / `#pragma GCC ivdep` comparison excerpt (`deps/build/pluto-out/times_{st,mt}.txt`):

     | Kernel | orig | Pluto default | nounroll | GCC ivdep |
     |---|---|---|---|---|
     | gemm | 0.185 | 0.654 | 0.220 | 0.350 |
     | 2mm | 0.625 | 0.918 | 0.318 | 0.439 |
     | 3mm | 0.892 | 1.409 | 0.502 | 0.684 |
     | lu | 1.781 | 0.623 | 0.415 | 0.419 |
     | floyd-warshall | 12.45 | 16.96 | 10.99 | 10.43 |
     | trmm | 0.506 | 0.083 | 0.113 | 0.162 |
     | covariance | 0.920 | 0.132 | 0.190 | 0.285 |
     | correlation | 0.560 | 0.135 | 0.210 | 0.285 |
     | gramschmidt | 1.333 | 0.324 | 0.445 | 0.589 |
     | doitgen | 0.189 | 0.097 | 0.132 | 0.159 |

   - `[x]` **Recipes for all 29 kernels** (Groups A2, B, C, D, E added to A1). On the user's request they are saved as an example: `examples/pluto_recipes.py` (`RECIPES`, helpers `tile_parallel`, `tile_wavefront`, `swaps`, `fused_products`; `python examples/pluto_recipes.py gemm` prints the optimised kernel); `verify.py` imports them. No Group A1 index changed.
     - Pluto's schedules were read from the `.cloog` files of the default `polycc` 0.13.0 run (untracked `*.pluto.cloog` next to the kernels) and compared by hand with the schedule tree after each recipe (criterion 1).
     - `verify.py --dataset SMALL`: **29/29 legal, same output, no new warnings.**

     | Group | Kernels | Transformations used |
     |---|---|---|
     | A2 | 2mm, 3mm, atax, bicg, gesummv, covariance, correlation, gramschmidt | `FULL_SPLIT`/`SPLIT`, **`SWAP`**, `FUSE`/`FULL_FUSE`, `INTERCHANGE`, `TILE_nD`, `SET_PARALLEL` |
     | B | floyd-warshall, seidel-2d, nussinov | (`FULL_SHIFT_VAR`,) `TILE_nD`, **`SKEW(1)`**, `SET_PARALLEL` on the second tile loop |
     | C | jacobi-1d, jacobi-2d, heat-3d, fdtd-2d | `SCALE`, `FULL/PARTIAL_SHIFT_VAR/VAL`, `FULL_FUSE`, `TILE_nD`, **`SKEW(1)`**; heat-3d: 4D tiling as `TILE_1D` + `TILE_3D` + 3 `INTERCHANGE`s; fdtd-2d also needs the **relaxed `FULL_FUSE`** |
     | D (+B) | lu, cholesky, trisolv | **relaxed `FULL_FUSE`** + `PARTIAL_SHIFT_VAR` (embedding at `k = j` etc.), `TILE_nD`, **`SKEW(1)`** |
     | E | deriche; durbin, ludcmp, symm | deriche: 2 tiled parallel nests; the others: empty recipe |

     - **Deviations from Pluto's schedules:**
       - Diamond kernels (jacobi-1d/2d, heat-3d, fdtd-2d): resolved, see "Point loops of the diamond tiles" below. (Before: the point loops were the tiling hyperplanes, e.g. `(2t - i, 2t + i)`, instead of Pluto's `(t, 2t + i)`.)
       - nussinov: Pluto's second tiling hyperplane is the constant `0`, so its "wavefront" `T1 + T2` is just `T1` and the `j` tile loop is marked parallel directly. Tadashi rejects that (`SET_PARALLEL` returns `False`: the dependence `table[i][j-1] -> table[i][j]` crosses `j` tiles); the recipe uses the real wavefront `TILE_2D` + `SKEW(1)`. Whether Pluto's code actually races was not tested.
       - durbin, ludcmp, symm: Pluto neither tiles nor parallelises them, but it does change the schedule (durbin: three inner loops fused with shifts; symm: scalar embedding; ludcmp: last loop reversed). The recipes are empty, these schedules are **not** reproduced.
       - Unroll-and-jam is not part of `RECIPES`; it is in `TUNING` (see below).
     - Observation: the statement index of `PARTIAL_SHIFT_*` follows isl's internal order of the statements, not the textual one (found by trial for fdtd-2d, cholesky, heat-3d).
     - Correction to Step 4: pet **does** produce `SET` nodes (nussinov). `FULL_SPLIT` is still not valid there (the parent of that `SET` is a `FILTER`), so `FULL_SPLIT` on a `SET` inside a `SEQUENCE` remains untested.
   - `[x]` **Codegen bugs found through the recipes** (`tadashi/src/codegen.c`, `after_mark`):
     - A `pragma_*` mark was honoured only if the AST node below it was a `for`. If isl wrapped the loop in an `if`/block or generated it twice, the pragma was silently dropped: 3mm (1 of 4), cholesky, fdtd-2d and trisolv (1 of 2) lost their parallel loop.
     - If the marked band has a single iteration, isl generates no loop for it and the pragma landed on the loop below, which may carry a dependence: a data race with `legal == True` (`for (i = 0; i < 1; i++) for (j ...) a[j] = a[j-1] + i`).
     - Fix: `after_mark` annotates exactly the `for` nodes whose iterator is the one at the schedule depth of the mark (`isl_ast_node_map_descendant_bottom_up`).
     - A loop body which is an `if ... else` is printed in braces (`-Wdangling-else` in the code of cholesky and trisolv); `sprintf` -> `snprintf` in `print_for`.
     - No existing `tests/test_*.c` expectation changed.
   - `[x]` **Regression tests:** `tests/test_pluto_recipes.py` (all 29 recipes legal; atax, trisolv, jacobi-1d: same output with OpenMP, at least one pragma per mark), `TestInvariants.test_single_iteration_loop_gets_no_pragma`, `test_pragma_survives_split_loops` (both fail before the fix; input `tests/pragma_placement.c`).
   - Suite (local machine): 96 tests, 5 skipped, **0 failures** after rebuilding `third_party/opt` from current pet (`e841cf3`, isl `6c2b19a0`), as CI does on every run. The 3 failures reported in Steps 3-4 (`test_partial_shift_val`, `test_partial_shift_var`, `test_scale`) came from the stale local isl (`0.27-47-geb995754`, April 2026), which splits the loops at a different point. With the new isl all 29 recipes are still legal with the same output, no new warnings and no lost pragma (`--dataset SMALL`).
   - `[x]` **All 29 kernels measured** against the original and default `polycc` 0.13.0 (its unroll-and-jam included): `verify.py --pluto-dir ... --dataset LARGE --threads 1 12 --repeat 3`, seconds, min of 3, gcc `-O3 -fopenmp`, 12-thread machine. All 29: legal, same output, no new warnings.

     | Kernel | orig 1T | Tadashi 1T | Pluto 1T | orig 12T | Tadashi 12T | Pluto 12T |
     |---|---|---|---|---|---|---|
     | 2mm | 0.553 | 0.29 | 0.673 | 0.556 | 0.0629 | 0.136 |
     | 3mm | 0.92 | 0.471 | 1.19 | 0.907 | 0.0984 | 0.225 |
     | atax | 0.00361 | 0.00235 | 0.00385 | 0.00443 | 0.000986 | 0.00119 |
     | bicg | 0.00277 | 0.00388 | 0.00402 | 0.00276 | 0.00118 | 0.0013 |
     | cholesky | 0.858 | 0.266 | 0.327 | 0.858 | 0.082 | 0.083 |
     | correlation | 0.996 | 0.136 | 0.14 | 0.996 | 0.0387 | 0.0404 |
     | covariance | 1.7 | 0.135 | 0.139 | 1.7 | 0.0386 | 0.0402 |
     | deriche | 0.13 | 0.138 | 0.153 | 0.129 | 0.121 | 0.121 |
     | doitgen | 0.164 | 0.101 | 0.1 | 0.166 | 0.0942 | 0.0971 |
     | durbin | 0.00188 | 0.00188 | 0.00188 | 0.00235 | 0.00235 | 0.00236 |
     | fdtd-2d | 0.63 | 1.12 | 2.23 | 0.642 | 0.23 | 0.28 |
     | floyd-warshall | 12.1 | 9.38 | 19 | 12.1 | 1.54 | 2.93 |
     | gemm | 0.166 | 0.242 | 0.485 | 0.166 | 0.0478 | 0.0982 |
     | gemver | 0.00698 | 0.00465 | 0.0064 | 0.00743 | 0.0012 | 0.00186 |
     | gesummv | 0.00122 | 0.0017 | 0.00168 | 0.0012 | 0.00037 | 0.00039 |
     | gramschmidt | 2.11 | 0.356 | 0.388 | 2.36 | 0.0882 | 0.114 |
     | heat-3d | 1.21 | 1.3 | 1.61 | 1.22 | 0.424 | 0.534 |
     | jacobi-1d | 0.000435 | 0.000904 | 0.00338 | 0.000821 | 0.0002 | 0.000407 |
     | jacobi-2d | 0.623 | 0.756 | 2.78 | 0.619 | 0.154 | 0.3 |
     | lu | 1.78 | 0.436 | 0.618 | 1.78 | 0.102 | 0.146 |
     | ludcmp | 1.73 | 1.73 | 1.73 | 1.73 | 1.73 | 1.73 |
     | mvt | 0.00494 | 0.00246 | 0.00993 | 0.0054 | 0.00104 | 0.00123 |
     | nussinov | 2.17 | 2.06 | 2.06 | 2.18 | 0.516 | 0.541 |
     | seidel-2d | 13.5 | 10.4 | 10.3 | 13.5 | 1.73 | 1.73 |
     | symm | 0.754 | 0.747 | 0.801 | 0.808 | 0.754 | 0.816 |
     | syr2k | 0.471 | 0.372 | 0.384 | 0.471 | 0.0833 | 0.0869 |
     | syrk | 0.244 | 0.139 | 0.177 | 0.245 | 0.0344 | 0.0434 |
     | trisolv | 0.00139 | 0.001 | 0.00132 | 0.00143 | 0.000383 | 0.00038 |
     | trmm | 0.596 | 0.0775 | 0.0811 | 0.596 | 0.0155 | 0.0175 |

     - The table is one final run of all 29 kernels after a clean rebuild of Tadashi (suite: 98 tests, 5 skipped, 0 failures), with `tuned()` of `examples/pluto_recipes.py` (`TILE_SIZES`, `TUNING`): min of 5 runs, min of 30 for the kernels under 20 ms (3 repetitions gave ratios off by up to 25% there). All 29: legal, same output, no new warnings.
     - 12 threads: Tadashi is nowhere more than 2% slower than Pluto (gemver was 0.98 and is 1.56 since its `FULL_SPLIT` tuning, see below; trisolv 0.99) and at least 1.7x faster on 2mm, 3mm, gemm, floyd-warshall, jacobi-1d, jacobi-2d. 1 thread: nowhere more than 5% behind; atax was 0.94 in that run, which is noise (see the next point) and is 1.64 since its tuning (see below); nussinov was 0.92 and is 1.00 since its tuning (see below).
     - atax, 1 thread: **no gap, the 0.94 was noise.** Seven independent `verify.py` runs with the unchanged recipe (ms, Tadashi / Pluto, 1T): 30 repetitions 4.105 / 3.874, 4.113 / 4.249, 3.919 / 4.075; 100 repetitions 4.122 / 4.070, 3.923 / 4.067, 4.082 / 3.841, 4.089 / 4.492; ratios 0.94, 1.03, 1.04, 0.99, 1.04, 0.94, 1.10. The sign changes from run to run; the minimum of a whole run of 100 lands on about 3.9 ms or about 4.1 ms for either tool (original: 3.62-3.64 ms in all seven). What makes a whole run land on one or the other value was not investigated. 12 threads in the same runs: Tadashi 1.07-1.25 ms, Pluto 1.20-1.53 ms, ratio 1.03-1.24, Tadashi ahead in 7 of 7. The atax row is the minimum over the four runs of 100 (0.98 / 1.11). Nothing was compared in the generated sources and no recipe was changed.
     - Tiling makes the small/stencil kernels slower than the original on 1 thread for both tools (fdtd-2d, heat-3d, jacobi-1d/2d, mvt, atax, bicg); atax and mvt are faster than the original since their tuning (see below).
   - `[x]` **Point loops of the diamond tiles** (recipes only): one shift of the first point band after the tiling, `FULL_SHIFT_VAR(i, 1)` (fdtd-2d: `PARTIAL_SHIFT_VAR` per statement with `j`). Inside a tile `(2t - i) mod 32 + i = 2t - T1`, so the points are ordered by time step and then by space, as in Pluto's `(t, 2t + i)`.
     - isl then generates unit-stride inner loops without guards or divisions, one per statement. Pluto/Tadashi at 1T / 12T, before -> after: jacobi-1d 0.94 / 0.71 -> 3.72 / 2.08, jacobi-2d 3.0 / 1.71 -> 3.72 / 1.94, heat-3d 0.84 / 0.89 -> 0.93 / 0.99, fdtd-2d 1.38 / 0.94 -> 1.38 / 0.89 (unchanged within noise). All four: legal, same output, no new warnings.
     - fdtd-2d additionally needs `[6, INTERCHANGE]`: Pluto's point loops are `(t, t + i, t + j)`, the tiling hyperplanes are `(t - j, t + j, t + i)`, so the innermost loop ran over `i` (a whole row per iteration). With `j` innermost: 1.38 / 0.89 -> 2.03 / 1.23. `SEPARATE` on the point loops (to remove the remaining guards) made it slower (0.97 / 0.95).
     - Conclusion: no change to `TILE_nD` is needed for Pluto's point loops; the jacobi-1d gap came from the diagonal point loops, not from OpenMP.
   - `[x]` **Unroll-and-jam: `TrEnum.UNROLL_AND_JAM(factor)`** (approved by the user, name kept), on a band above a band.
     - `tadashi_unroll_and_jam` (`transformations.c`): `TILE_1D(factor)`, point loop interchanged below the next loop, `unroll` loop type, and an isl `isolate` option on the tile loop so that full tiles are generated first, without guards, and the remaining tiles after them.
     - Why not a recipe (`TILE_1D`, `INTERCHANGE`, `SET_LOOP_OPT UNROLL`): isl guards every unrolled iteration of a partial tile with an `if` in the innermost loop; with factor 8 that is slower than no unrolling (covariance 0.42, trmm 0.11 of Pluto's speed). `SEPARATE` does not split full from partial tiles.
     - Observations: the `isolate` option must carry the tuple id of the band, otherwise isl ignores it silently. isl replaces a non-convex isolated set by its hull, so the full tiles are computed as an intersection of projections (a set difference left guards in trmm). The set over-approximates (tiles full for *some* iteration of the jammed loop); isl keeps the code correct either way.
     - In `Polly.tr_block()` (relies on Pet's code generator). Listed in `README.md`.
     - Tests: `TestInvariants.test_unroll_and_jam_isolates_full_tiles` (`tests/unroll_and_jam.c`: validity, 4 unguarded statements in the full tiles, same output); the fuzz test covers it through `available_args`. Suite: 98 tests, 5 skipped, 0 failures.
   - `[x]` **Tuning to match Pluto** (`TUNING`, `tuned()` in `examples/pluto_recipes.py`). Pluto/Tadashi runtime ratio at 1T / 12T, Pluto's schedule only -> tuned:
     - syrk: `[15, INTERCHANGE]` (point loops `(i, k, j)`, gcc vectorises the innermost `j`): 0.44 / 0.48 -> 1.27 / 1.28. With `[15, UNROLL_AND_JAM, 8]` instead it is exactly Pluto's speed (1.00 / 0.99).
     - cholesky: `[6, INTERCHANGE]`: 0.71 / 0.66 -> 1.22 / 1.01.
     - syr2k: `[15, UNROLL_AND_JAM, 4]`: 0.88 / 0.95 -> 1.04 / 1.04.
     - trmm: `[8, UNROLL_AND_JAM, 8]`: 0.80 / 0.82 -> 0.92 / 0.96.
     - covariance: `[39, UNROLL_AND_JAM, 8]`: 0.80 / 0.80 -> 0.94 / 0.98.
     - correlation: `[69, UNROLL_AND_JAM, 8]`: 0.77 / 0.79 -> 0.95 / 0.97.
     - trisolv: `[11, UNROLL_AND_JAM, 8], [10, SET_LOOP_OPT, 0, ATOMIC]`. With 30 repetitions the gap was real (0.78 / 0.78; the 3-repetition runs gave 0.84-1.27 at 12T). Pluto unroll-and-jams the row loop and runs the tile on the diagonal inside the parallel loop; isl split that tile off and ran it after the loop, `ATOMIC` on the parallel tile loop keeps it inside. After: 12T 1.00 (0.376 ms both); 1T Tadashi 1.00 ms, Pluto 0.93-1.29 ms between runs.
     - gemver: `[22, UNROLL_AND_JAM, 8], [7, SET_LOOP_OPT, 0, SEPARATE]`: 0.85 / 0.91-1.09 -> 0.98 / 1.01 (30 repetitions). The fused first nest had `if (j <= 1999)` around one statement in the innermost loop (pet bounds the domain of that statement by the array size); `SEPARATE` generates a second loop for the other part instead.
     - gemver, replaced by `[22, UNROLL_AND_JAM, 8], [8, FULL_SPLIT]`: 0.97 / 0.98 -> **1.38-1.52 / 1.43-1.56**. All numbers LARGE, gcc 13 `-O3 -fopenmp`, ms.
       - Gap confirmed (small but with one sign): seven `verify.py` runs of the old tuning, Tadashi / Pluto, 1T: 30 repetitions 6.933 / 6.663, 6.910 / 6.758, 6.810 / 6.604, 6.874 / 6.611; 100 repetitions 6.720 / 6.640, 6.912 / 6.548, 6.890 / 6.821 (ratios 0.95-0.99, Pluto ahead in 7 of 7). 12T: 1.958 / 1.852, 1.904 / 1.905, 1.876 / 1.851, 1.915 / 1.883; 1.893 / 1.847, 1.914 / 1.861, 1.894 / 1.812 (0.95-1.00, Pluto ahead in 6 of 7, one tie).
       - Where (measured, `omp_get_wtime` around the three nests in copies of both sources, 100 interleaved runs, median, two series): the fused first nest, Tadashi 5.36 / 5.17 vs Pluto 4.80 / 4.78 at 1T, 1.84 / 1.84 vs 1.74 / 1.77 at 12T; the third (unroll-and-jammed) nest is equal (1.85 vs 1.82-1.84 at 1T, 0.50 vs 0.49-0.50 at 12T), the second takes 2 us. Swapping only the first nest between the two sources moves the whole time (150 interleaved runs, median 1T / 12T: Tadashi 7.05 / 2.43, Pluto 6.91 / 2.38, Pluto's nest 1 in Tadashi's code 6.88 / 2.36, Tadashi's nest 1 in Pluto's code 7.06 / 2.43).
       - **Cause (measured):** the second `j` point loop which `SEPARATE` generates for `S_7` where `j > 1999`. It never runs (N = 2000), but it stays in every row of every tile with its own bounds and gcc's vectorised version of it. Deleting it and the `-_tadashi_0 + 1999` bound by hand in a copy: 1T median 7.09 -> 6.73 (Pluto's nest in the same harness 6.92), 12T 2.40 -> 2.33 (2.32). With `-fno-tree-vectorize` the old tuning is as fast as Pluto (6.66 vs 6.67 at 1T, 2.37 vs 2.29 at 12T). Read from `-fopt-info-vec` and `gcc -S`, not measured separately: the fused loop with both statements is vectorised in neither source ("no vectype for stmt") and is 15 (Tadashi) vs 14 (Pluto) scalar instructions.
       - **Closed with the recipe:** `[8, FULL_SPLIT]` on the sequence below the innermost point band distributes it into `for j S_2; for j S_7` inside each row of a tile (legal; this is no longer Pluto's innermost fusion). The `j <= 1999` bound belongs to the first loop only, no dead loop is left, and gcc vectorises both loops (16-byte vectors, versioned for aliasing). Four `verify.py` runs, Tadashi / Pluto: 30 repetitions 1T 4.091 / 6.235, 4.552 / 6.366, 12T 1.169 / 1.827, 1.290 / 1.995; 100 repetitions 1T 4.647 / 6.400, 4.718 / 6.618, 12T 1.198 / 1.864, 1.328 / 1.896. Legal, same output, no new warnings. The vectorisation is the reason: with `-fno-tree-vectorize` the distributed version takes 6.96 at 1T and 2.37 at 12T (80 interleaved runs, median).
       - Tried without gain (100 interleaved runs, median 1T / 12T; old tuning 7.15 / 2.41, Pluto 6.89 / 2.37, new tuning 5.08-5.11 / 1.78-1.80): no `SEPARATE` (guard in the body) 7.80 / 2.48; `SEPARATE` also on the `j` tile loop (band 4): the same code as without it; wider `j` tiles with the old tuning, `TILE_SIZES {3: (64 | 96 | 128, 32)}`: 6.39 / 2.53, 6.10 / 2.50, 6.34 / 2.50 (faster at 1T, not at 12T); `FULL_SPLIT` with `j` tiles of 16, 24, 40, 48, 64: 6.29 / 1.74, 5.82 / 1.75, 5.78 / 2.28, 5.56 / 2.23, 5.48 / 2.41 (32 is the best at 1T; why 40 and more lose at 12T was not investigated); `FULL_SPLIT` without the unroll-and-jam of the third nest 5.07 / 1.91.
       - Not checked: `perf` counters, clang, other datasets, other machines.
     - gesummv: `[23, UNROLL_AND_JAM, 8], [11, UNROLL_AND_JAM, 8]` (both products, as Pluto): 12T 0.91-0.94 -> 0.96-1.05; 1T is noisy for both tools (Tadashi 1.4-2.1 ms, Pluto 1.6-1.9 ms over five runs of 30; three runs of 100 repetitions gave 0.97, 1.09, 0.99). The table row is a run of 100.
     - `TILE_SIZES` (tile sizes other than Pluto's 32 for the vectorised loop of the product nest): covariance and correlation `(32, 128, 32)`: 0.94 / 0.97 -> 1.03 / 1.05; trmm `(40, 32, 32)`: 0.92 / 0.93 -> 1.05 / 1.12. These are tuned to the LARGE dataset and 12 threads (trmm: the tiled loop is also the parallel loop; 128 gave 1.04 / 0.95, 100 gave 1.08 / 1.13).
     - `UNROLL_AND_JAM` now unrolls only the isolated full tiles (`isolate` loop type on the point band, which gets its own `isolate` option); the other tiles are a plain loop. The generated code has no nested guards any more; runtimes did not change measurably (so the guards in the remainder were not the cause of the trmm gap).
     - Re-measured with 30 repetitions: atax 0.98 / 0.99, bicg 1.01 / 1.05, durbin 1.00 / 1.00, mvt 1.03 / 0.98, jacobi-1d 3.7 / 2.1.
     - atax, second analysis: `TILE_SIZES {6: (32, 4096), 13: (256, 32)}`, `TUNING [23, UNROLL_AND_JAM, 8], [11, UNROLL_AND_JAM, 8]`: 0.94-1.10 / 1.03-1.24 -> **1.60-1.70 / 1.16-1.28**, and 1.5x faster than the original at 1T. All numbers LARGE (M = 1900, N = 2100, `A` is 32 MB), gcc 13 `-O3 -fopenmp`, ms, 4 KiB pages (THP is `madvise`) unless stated.
       - Sources compared (read): both tools distribute into `tmp = 0`, `tmp += A x` (tiles `(i, j)`, `i` tile loop parallel), `y = 0`, `y += A' tmp` (tiles `(j, i)`, `j` tile loop parallel, point loops `(i, j)`), all tiles 32; the original is one `i` loop with both products of row `i` in it, i.e. one pass over `A` instead of two. The only difference between the tools was Pluto's unroll-and-jam by 8 of the `i` point loop in both products. `-fopt-info-vec`: the `y` loop is vectorised in both (16-byte vectors, versioned for aliasing), the `tmp` reduction loop in neither (in the original gcc vectorises it with an in-order reduction); no dead or guarded loop as in gemver.
       - The "bimodal" minima (measured): the time of the tiled codes varies from process to process, the minimum is a rare event. Back-to-back blocks of 100 runs, min / q1 / median / max: Tadashi 3.28-3.86 / 4.79-5.09 / 4.98-5.18 / 5.58-5.87, Pluto 3.36-3.86 / 4.66-4.79 / 4.73-4.83 / 5.48-5.91, original 3.60-3.62 / 3.66-3.67 / 3.68-3.69 / 3.74-4.00 (four blocks each); interleaved 200 runs: Tadashi 3.17 / 4.37 / 4.89, Pluto 3.17 / 4.46 / 4.70. So a typical run of the old recipe takes 4.7-5.1 ms, not 3.9-4.1; `verify.py`'s minimum samples the left tail, and Pluto was about 5% ahead in the medians (5 of 5 interleaved series).
       - Why the tiled codes were slower than the original (measured): the first product. `omp_get_wtime` around `tmp = 0; tmp += A x` and around `y = 0; y += A' tmp` in copies of both sources, 100 interleaved runs, min / median: first part Tadashi 1.61-1.64 / 3.03-3.06, Pluto 1.95-2.10 / 3.29-3.30; second part Tadashi 1.47-1.91 / 1.98-2.03, Pluto 1.25-1.35 / 1.41-1.44 (Pluto's unroll-and-jam). With 2 MiB pages (`GLIBC_TUNABLES=glibc.malloc.hugetlb=1`) the first part is 1.64-1.68 / 1.63-1.70 without the spread, the whole kernel 3.31 (Tadashi), 2.91 (Pluto), 3.58 (original) in the median, i.e. both tiled codes beat the original and Pluto leads by 0.88. Untiling `j` in the first product alone (`{6: (32, 4096)}`) also removes the spread (4.42 / 4.70 / 4.80 / 4.90 min / q1 / median / q3). `perf stat` of the whole process (initialisation included, 30 runs): L1 dTLB misses 226k (Tadashi), 229k (Pluto), 39k (original), 69k (new recipe); demand fills from DRAM 48k, 34k, 0.1k, 21k; L2 misses of demand loads 235k, 684k, 4.5k, 35k. So with 32 x 32 tiles the 32 rows of a tile (32 pages) are read in pieces of 256 bytes and the hardware prefetcher and the TLB do worse than for whole rows; which of the two costs the time, and what makes one process fast and the next slow (physical page layout is the guess), was **not identified**.
       - **Closed with the recipe:** the first product keeps `i` tiles of 32 (parallel) and whole rows (`j` tile 4096 > N) with `UNROLL_AND_JAM(8)` of the `i` point loop: eight rows are read as eight sequential streams and the eight sums `tmp[i..i+7]` are independent dependency chains (the original has one chain per row). The second product gets `j` tiles of 256 (a longer vectorised loop) and Pluto's `UNROLL_AND_JAM(8)`. Per part, median 1T: 1.80 and 1.12 (old 3.06 and 1.98, Pluto 3.29 and 1.41); 12T: 0.77 and 0.61 (old 0.93 and 0.61, Pluto 0.86 and 0.84).
       - Three `verify.py` runs of 100 repetitions, original / Tadashi / Pluto: 1T 3.607 / 2.377 / 3.846, 3.626 / 2.467 / 3.956, 3.633 / 2.346 / 3.999 (ratios 1.62, 1.60, 1.70); 12T 4.433 / 0.996 / 1.272, 4.441 / 0.986 / 1.189, 4.428 / 1.043 / 1.215 (1.28, 1.21, 1.16). Legal, same output, no new warnings. Interleaved medians, two series of 100, original / Pluto / old / new: 1T 3.67 / 4.89 / 5.15 / 3.03 and 3.67 / 4.80 / 5.18 / 3.03; 12T 5.18 / 1.75 / 1.57 / 1.38 and 5.27 / 1.79 / 1.64 / 1.40. The table row is the minimum over the three `verify.py` runs.
       - Tried (60-80 interleaved runs, median 1T / 12T; old 5.0-5.15 / 1.55-1.61, Pluto 4.67-4.77 / 1.66-1.76, original 3.66): unroll-and-jam only, tiles 32: second product 4.35 / 1.85, first 5.28 / 1.43, both 4.60 / 1.66 (Pluto's code, no gain at 12T); first product with `j` tiles 64, 128, 256, 512 and both unroll-and-jams 4.66 / 1.50, 4.63 / 1.54, 4.03 / 1.51, 3.48 / 1.53; whole rows without unroll-and-jam 4.80 / 1.34, with only the first 3.83 / 1.39 (factor 4: 3.91 / 1.41, 16: 4.05 / 1.37; `i` tiles 8, 16, 64: 3.84 / 1.40, 3.84 / 1.39, 3.84 / 1.40), with only the second 4.14 / 1.57, with both 3.11-3.16 / 1.51-1.55; on top of that the `j` tile of the second product 64, 128, 160, 192, 256, 512: 3.10 / 1.53, 3.02-3.07 / 1.44-1.45, 3.00 / 1.44, 3.03 / 1.35, 2.95-2.97 / 1.35-1.39, 2.74 / 1.36 (512 leaves 5 parallel tiles for 12 threads, not taken); its `i` tile 16, 64, 128 with `j` 256: 2.96 / 1.36, 2.94 / 1.34, 2.95 / 1.37; its unroll factor 16: 2.88 / 1.36, 4: 3.04 / 1.40 (not taken, within the spread); `j` 256 in the second product with 32 x 32 tiles in the first 4.48 / 1.45.
       - Not checked: other datasets (4096 means "untiled" up to N = 4096; with `j` tiles of 256 the second product has 9 parallel tiles, fewer than 12 threads), machines with more cores, clang, bicg (same `ATAX_LIKE` schedule, still Pluto's tiles). The original is slower with `OMP_NUM_THREADS=12` than with 1 (4.43 vs 3.61 ms) although it has no parallel loop: not investigated.
     - mvt: `TILE_SIZES {1: (128, 4096)}`, `TUNING [6, FULL_SPLIT], [5, FULL_SPLIT], [4, FULL_SPLIT], [11, INTERCHANGE], [11, UNROLL_AND_JAM, 8], [6, UNROLL_AND_JAM, 8]`: 0.98-1.03 / 0.98-1.05 -> **3.92-4.05 / 1.15-1.18**, and 2x faster than the original at 1T. All numbers LARGE (N = 2000, `A` is 32 MB), gcc 13 `-O3 -fopenmp`, ms, 4 KiB pages.
       - There was no gap to Pluto (measured): `verify.py` with the old recipe, original / Tadashi / Pluto, 30 repetitions 1T 5.025 / 10.029 / 9.958, 12T 5.522 / 1.475 / 1.547; 100 repetitions 1T 5.082 / 9.880 / 9.902, 12T 5.451 / 1.249 / 1.218; interleaved medians (two or three series of 25-40 runs) 1T Tadashi 10.58-10.62, Pluto 10.56-10.70, original 5.34; 12T 1.71-1.80, 1.68-1.75, 5.8-6.6. Both tiled codes took twice the time of the original at 1T.
       - Sources compared (read): the same loop nest in both, `i` and `j` tiles of 32, `i` tile loop parallel, point loops `(i, j)`, both statements fused in the innermost loop, nothing unrolled. Pluto's point loops run over the original iterator values, Tadashi's over `i mod 32`. `-fopt-info-vec`: the fused loop is vectorised in neither (in the original gcc reports one vectorised loop per product). `gcc -S`: the same eight floating-point instructions in both; `x1[i]` and `x2[i]` are loaded from and stored to memory in every iteration (`addsd (%rsi), %xmm0; movsd %xmm0, (%rsi)`); why gcc keeps neither sum in a register although the arrays are `restrict` was not checked.
       - **Cause of the 2x to the original (measured):** that store-to-load forwarding is inside the dependency chain of both sums. Sums kept in two local variables by hand in copies of both sources (40 interleaved runs, median): Tadashi 1T 10.62 -> 4.01, 12T 1.80 -> 1.52; Pluto 1T 10.56 -> 4.64, 12T 1.74 -> 1.45. `perf stat -r 10` of the whole process at 1T, `ls_stlf` (forwarded loads) / cycles: old recipe 7.84e6 / 174e6, Pluto 8.11e6 / 172e6, hand-edited copy 0.91e6 / 143e6, new recipe 0.86e6 / 137e6, original 0.84e6 / 148e6 (N * N = 4e6 iterations with two forwarded loads each). L1 misses are equal (3.9e6-4.0e6; original 5.4e6); dTLB misses 111k (old), 109k (Pluto), 75k (new), 568k (original).
       - **Closed with the recipe** (this is no longer Pluto's fusion): three `FULL_SPLIT`s move the sequence of the two statements up to just below the parallel `i` tile loop, so each tile of 128 rows runs `x1 += A y_1` and then `x2 += A' y_2`. The first keeps point loops `(i, j)` over whole rows (`j` tile 4096 > N) with `UNROLL_AND_JAM(8)` on `i`: eight row streams, eight sums in registers. The second is interchanged to `(j, i)` with `UNROLL_AND_JAM(8)` on `j`: the innermost `i` loop over the 128 elements of the tile is vectorised (16-byte vectors, versioned for aliasing) and reads eight rows of `A` at once. A fourth `FULL_SPLIT` (two parallel loops) is rejected by Tadashi's legality check and was not used.
       - Three `verify.py` runs of 100 repetitions, original / Tadashi / Pluto: 1T 4.941 / 2.463 / 9.968, 5.229 / 2.489 / 9.933, 5.071 / 2.541 / 9.964 (ratios 4.05, 3.99, 3.92); 12T 5.397 / 1.077 / 1.256, 5.409 / 1.084 / 1.243, 5.444 / 1.043 / 1.229 (1.17, 1.15, 1.18). Legal, same output, no new warnings. Interleaved medians (40 runs), original / Pluto / old / new: 1T 5.34 / 10.56 / 10.62 / 2.88, 12T 6.03 / 1.74 / 1.80 / 1.35; a second series of 25: new 2.87 / 1.33, Pluto 10.61 / 1.75. The table row is the minimum over the three `verify.py` runs.
       - Tried (25-40 interleaved runs, median 1T / 12T; Pluto 10.6 / 1.74, original 5.34): tiles 32 x 32: only the innermost `FULL_SPLIT` (as gemver) 6.52-6.57 / 1.59-1.66 (the load leaves the chain, the store stays in the loop); three `FULL_SPLIT`s 5.28 / 1.45; plus the interchange 3.90-3.96 / 1.38-1.41; plus both unroll-and-jams 4.15-4.24 / 1.46-1.53; unroll-and-jams without the interchange 5.37 / 1.36; `UNROLL_AND_JAM(8)` on the fused nest 5.82 / 1.44. Distributed with interchange and both unroll-and-jams, `i` tile x `j` tile: 32 x 128 4.17 / 1.47, 32 x 4096 2.98 / 1.48, 64 x 32 4.31 / 1.54, 64 x 128 3.92 / 1.54, 64 x 4096 2.90 / 1.54, 96 x 4096 2.87 / 1.45, 128 x 32 4.14 / 1.44, 128 x 128 3.85 / 1.42, **128 x 4096 2.87-2.88 / 1.33-1.35**, 168 x 32 4.17 / 1.37, 168 x 128 3.76 / 1.34, 168 x 4096 2.81 / 1.31-1.32, 256 x 32 3.99 / 1.45, 256 x 128 3.57 / 1.43, 256 x 4096 2.77 / 1.32 (168 gives exactly 12 tiles and 256 only 8, not taken: within the spread); the same without unroll-and-jam: 3.5-5.1 / 1.31-1.75, with whole rows 4.4-4.7. With 128 x 4096, unroll factors (first, second product): (4, 8) 2.88 / 1.36, (8, 4) 2.97 / 1.37, (4, 4) 2.99 / 1.37, (16, 8) 3.11 / 1.36, (8, 16) 3.08 / 1.30, (8, none) 3.37 / 1.54, (none, 8) 4.18 / 1.41; without the interchange 4.94 / 1.48; `j` of the second product tiled again with 256 or 512: 2.88 / 1.36, 2.89 / 1.35.
       - Not checked: other datasets (4096 means "untiled" up to N = 4096; 128 gives 16 parallel tiles for N = 2000), machines with more cores, clang, 2 MiB pages, per-product timings, which of whole rows and the unroll-and-jam gives how much of the last 1 ms at 1T beyond the listed variants.
     - heat-3d: `TILE_SIZES {4: (128,)}`, i.e. the innermost `k` loop is not tiled (N = 120): 0.93 / 0.99 -> 1.26 / 1.26.
     - nussinov (1T 0.92, 12T 1.10 before its tuning; 1.00 / 1.05 after, see the end of this item). Pluto's code marks the `j` tile loop parallel without a wavefront, which Tadashi rejects as illegal; measured: Pluto's binary gives the output of the original with 1 thread and a **different output in 5 of 5 runs with 12 threads** (MEDIUM dataset), i.e. it has a data race. Tile sizes 16, 64, (32, 128), (128, 32) did not help. The cause of the 8% on 1 thread is **not identified** (the earlier claim that the wavefront costs it was wrong). Ruled out by measurement (LARGE, 1 thread, min of 3; original 2.18 s, Pluto 2.06 s, Tadashi 2.24 s): the wavefront (tiling only, i.e. Pluto's tile order: 2.25 s), loop alignment (`-falign-loops=64`: 2.24 s vs 2.06 s), the longer index expressions (`i`, `j` in local variables: 2.24 s). gcc vectorises the hot `k` loop in neither version and compiles it to the same nine instructions. `perf stat` (Tadashi with tiling only vs Pluto): instructions 23.65e9 vs 23.67e9, L1 misses 2.50e9 vs 2.49e9, dTLB misses 242e6 vs 243e6, i.e. equal; `cache-misses` 589e6 vs 359e6 and cycles 10.56e9 vs 9.71e9. The extra misses are on the loads of the `k` loop. The fills of the L1 cache are equal too (from L2 2.60e9, from L3 19e6 vs 20e6), and a trace of the `(i, j)` order in which the `k` loop is entered is identical (3 121 251 entries), so the memory behaviour is the same. **Cause found:** the store of the `k` loop. gcc emits `movl %esi, (%rdi,%rdx)` (base + index) for Tadashi's code and `movl %ecx, (%r8)` for Pluto's; replacing that one instruction in Tadashi's assembly by a store through a precomputed pointer gives 2.07 s (Tadashi 2.24 s, Pluto 2.05 s). It is an addressing-mode choice of gcc 13 on this Zen 3 CPU, not a property of the schedule. **Closed with the recipe:** `TUNING["nussinov"] = [[5, SET_LOOP_OPT, 0, SEPARATE]]` makes isl generate separate `j` point loops for the cells next to the diagonal instead of guards in the body (as Pluto's peeled nests do); 1T 2.24 s -> 2.06 s (Pluto 2.06 s), 12T 0.516 s vs 0.541 s, min of 5; legal, same output, no new warnings. `SEPARATE` on the `i` point loop instead, or on both: 0.95 / 0.96; `ATOMIC` on `j`: 0.92. Making the point loops run over the original `i`, `j` (as Pluto's do) is not expressible: Tadashi's tiles have point loops `i mod 32`, and shifts only add affine expressions.
     - Tried without gain: unroll-and-jam of the other nests of covariance and trmm, factor 16, other tile sizes for cholesky and jacobi-1d, other point loop orders of trmm and covariance.
     - `tests/test_pluto_recipes.py`: tuned recipes legal; cholesky and trmm (tuned) keep output and pragmas with the SMALL dataset (with MINI the tile loops have one iteration and correctly get no pragma).
     - Conclusion: with `UNROLL_AND_JAM` Pluto's speed is matched within 1.2x on every kernel which runs longer than a millisecond; where an interchange is legal it beats unroll-and-jam.

6. `[x]` **Final verification and summary.**
   - `[x]` Full test suite on a clean rebuild (`python3 -P -m unittest discover tests -v --locals`): **98 tests, 5 skipped, 0 failures.**
   - `[x]` `examples/polybench` submodule: no binary is left by the test suite or by `verify.py`. `tests.test_apps.test_dump_arrays` (older than this branch) left `medley/deriche/deriche` on every run; it now removes it.
   - `[x]` Audit of `git diff origin/cgo..HEAD` (24 files, +1680 / -168 before this step):
     - Function length: no function added or changed on this branch has 25 lines or more. The 20 longer functions (`print_for`, `codegen`, `tile_Nd`, `_tadashi_shift`, 13 in `ccscop.cc`, `_get_loop_signature`, `generate_code`, a test helper) are all in `origin/cgo` with the same length; four that were long there are now short (`tadashi_full_fuse`, `tadashi_fuse`, `_check_legality_parallel`, `check_legality`).
     - `.clang-format`: `opt/llvm21/bin/clang-format --dry-run --Werror` on `tadashi/src/{ccscop.cc,ccscop.h,codegen.c,transformations.c,transformations.h}` and `tests/{fuzz,pragma_placement,split_parallel,unroll_and_jam}.c`: 0 violations (after Step 7, which formatted `transformations.h`).
     - `snprintf`: the two remaining `sprintf` calls of `transformations.c` (labels in `split_and_sel_labels`, pragma name in `tadashi_set_parallel`, both older than this branch) are now `snprintf`; nested tilings such as `UNROLL_AND_JAM` after `TILE_3D` make the label longer on every level.
     - `TrEnum`: added `SWAP`, `SKEW` (approved in Step 2) and `UNROLL_AND_JAM` (approved during Step 5). None of the forbidden entries exists. `Polly.tr_block()` = `SET_PARALLEL`, `SET_LOOP_OPT`, `UNROLL_AND_JAM`; `SWAP` and `SKEW` only change the schedule and are tested through Polly.
     - Search space: on `tests/fuzz.c` `SWAP` is valid on 3 nodes, `SKEW` on 2, `UNROLL_AND_JAM` on 2; `TestInvariants.test_valid_transformations` applies every `get_args` candidate accepted by `valid_args` and compares the output. As for the existing shifts, `get_args` is a plain range, so it lists `SKEW 0`, which `valid_args` rejects.
     - No change under `paper/`; no `*.pluto.c`, binary or build output is tracked; no existing `tests/test_*.c` expectation changed (`test_skew.c`, `test_swap.c` are new); no CLooG-cosmetic code in `codegen.c`.
   - `[x]` **Final summary against default `polycc` 0.13.0** (LARGE, gcc `-O3 -fopenmp`, min of 5 runs, 30 for kernels under 20 ms; ratio > 1: Tadashi faster):

     | Kernel | Pluto's schedule | Steps | Tuning on top | Legal, same output, no new warnings | Pluto/Tadashi 1T | Pluto/Tadashi 12T |
     |---|---|---|---|---|---|---|
     | 2mm | yes | 17 | - | yes | 2.32 | 2.16 |
     | 3mm | yes | 25 | - | yes | 2.53 | 2.29 |
     | atax | yes | 15 | tile sizes, UNROLL_AND_JAM | yes | 1.64 | 1.21 |
     | bicg | yes | 15 | - | yes | 1.04 | 1.10 |
     | cholesky | yes | 11 | INTERCHANGE | yes | 1.23 | 1.01 |
     | correlation | yes | 47 | tile sizes, UNROLL_AND_JAM | yes | 1.03 | 1.04 |
     | covariance | yes | 26 | tile sizes, UNROLL_AND_JAM | yes | 1.03 | 1.04 |
     | deriche | yes | 4 | - | yes | 1.11 | 1.00 |
     | doitgen | yes | 8 | - | yes | 0.99 | 1.03 |
     | durbin | not reproduced (empty recipe) | 0 | - | yes | 1.00 | 1.00 |
     | fdtd-2d | yes | 27 | - | yes | 1.99 | 1.22 |
     | floyd-warshall | yes | 3 | - | yes | 2.03 | 1.90 |
     | gemm | yes | 7 | - | yes | 2.00 | 2.05 |
     | gemver | yes | 12 | FULL_SPLIT, UNROLL_AND_JAM | yes | 1.38 | 1.56 |
     | gesummv | yes | 17 | UNROLL_AND_JAM | yes | 0.99 | 1.05 |
     | gramschmidt | yes | 18 | - | yes | 1.09 | 1.29 |
     | heat-3d | yes | 23 | tile sizes | yes | 1.24 | 1.26 |
     | jacobi-1d | yes | 11 | - | yes | 3.74 | 2.04 |
     | jacobi-2d | yes | 15 | - | yes | 3.68 | 1.95 |
     | lu | yes | 8 | - | yes | 1.42 | 1.43 |
     | ludcmp | not reproduced (empty recipe) | 0 | - | yes | 1.00 | 1.00 |
     | mvt | yes | 4 | tile sizes, FULL_SPLIT, INTERCHANGE, UNROLL_AND_JAM | yes | 4.03 | 1.18 |
     | nussinov | yes | 4 | SET_LOOP_OPT | yes | 1.00 | 1.05 |
     | seidel-2d | yes | 6 | - | yes | 0.99 | 1.00 |
     | symm | not reproduced (empty recipe) | 0 | - | yes | 1.07 | 1.08 |
     | syr2k | yes | 7 | UNROLL_AND_JAM | yes | 1.03 | 1.04 |
     | syrk | yes | 7 | INTERCHANGE | yes | 1.27 | 1.26 |
     | trisolv | yes | 10 | SET_LOOP_OPT, UNROLL_AND_JAM | yes | 1.32 | 0.99 |
     | trmm | yes | 10 | tile sizes, UNROLL_AND_JAM | yes | 1.05 | 1.13 |

     - Coverage: Pluto's schedule is recreated for 26 of 29 kernels; for durbin, ludcmp and symm Pluto neither tiles nor parallelises, its schedule change is not reproduced and the runtimes are equal. Unroll-and-jam is available as `UNROLL_AND_JAM`.
     - Correctness: 29 of 29 legal, same output as the original, no new warnings. Pluto's own nussinov code gives a different output with 12 threads (data race); Tadashi rejects that schedule and uses a wavefront.
     - Performance, 12 threads: nowhere more than 1% slower than Pluto (trisolv 0.99; gemver 1.56 since its `FULL_SPLIT` tuning); 1.7x or more faster on 6 kernels. 1 thread: nowhere more than 5% slower (atax: 0.94-1.10 over seven runs of 30 or 100 repetitions, i.e. noise, and 1.60-1.70 since its tuning; nussinov 1.00 since its tuning).
     - Not done: the in-tree `tadashi/*.so` (root-owned, stale) were never rebuilt, everything ran from a scratch build; `FULL_SPLIT` on a `SET` inside a `SEQUENCE` is untested; nothing was run on Fugaku.

7. `[x]` **Address review findings (`recreating-pluto-2-review.md`).**
   - `[x]` **[Blocker] `UNROLL_AND_JAM` anchored the schedule tree.** Fixed the preferred way: `tadashi_unroll_and_jam` only tiles, interchanges and inserts a mark `unroll_and_jam_<factor>` above the point loop; `codegen()` replaces the mark by the `isolate` options on its own schedule (`prepare_marks` in `codegen.c`), so no tree seen by transformations is anchored. A mark whose loops were changed afterwards (not three nested single loops, or the loop below it leaves `[0, factor)`) is dropped: correct code, not unrolled. Tests: `test_transformations_after_unroll_and_jam` (13 cases: `INTERCHANGE`, `TILE_1D`, `UNROLL_AND_JAM`, `FULL_SHIFT_VAL`, `SKEW` on the tile loop of a 2D and a 3D nest and on the loop above it: advertised, applied, same output), `test_unroll_and_jam_rejects_reversed_dependence` (`B[i][j] = B[i-1][j+1]`: `transform` returns `False`). The generated code of all 29 tuned kernels is byte-identical to the one measured in Step 6, so the timings stand.
   - `[x]` **[Major] Pragma dropped below single-iteration bands.** `after_mark` no longer uses the dimension of the AST build's schedule space (which lacks eliminated dimensions); `store_pragma_depth` stores `isl_schedule_node_get_schedule_depth` of each `pragma` mark in the user pointer of its id before AST generation. Test `test_pragma_below_single_iteration_loops` (single-iteration loop above, and between): the pragma is on the `_tadashi_<depth>` loop; `test_single_iteration_loop_gets_no_pragma` and `test_pragma_survives_split_loops` still pass.
   - `[x]` **[Major] `FuseInfo.valid_args`** requires `0 <= loop_idx1 < loop_idx2 < len(children)`; `tadashi_fuse` asserts `idx1 < idx2`. Test `test_fuse_needs_increasing_indices`: `FUSE(0, 0)` and `FUSE(1, 0)` raise `ValueError`.
   - `[x]` **[Minor] `transformations.h`** formatted with `opt/llvm21/bin/clang-format`; Step 6 note updated.
   - `[x]` **Re-review (`0afd35f` / `07a9f81`):** Verdict **APPROVE** (`recreating-pluto-2-review.md`). All 1 Blocker, 2 Major, and 1 formatting Minor verified resolved on a clean scratch build (102 tests, 5 skipped, 0 failures; 0 `clang-format` violations; targeted multi-step `UNROLL_AND_JAM` and pragma-depth probes clean; 12 representative PolyBench kernels verified with `verify.py --dataset SMALL`).
   - Other changes: `codegen()` lost 6 lines to `iterator_names`; `test_pluto_recipes` counts only `pragma_parallel` marks (the unroll mark is a mark too); the unroll-and-jam test counts 5 + 1 statements because `tests/unroll_and_jam.c` got two more scops. Suite on a rebuild: **102 tests, 5 skipped, 0 failures.**
   - Observation: unroll-and-jam of an already unroll-and-jammed tile loop (nested marks) generates correct but not unrolled code.
