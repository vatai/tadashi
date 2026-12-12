# Goal

Recreate Pluto's polyhedral optimization and code-generation capabilities cleanly in Tadashi so that, across the convertible PolyBench benchmarks (all 29; `adi.c` is out of scope), Tadashi can express Pluto's schedules, emit sound parallel/vectorization pragmas and unroll-and-jam, and generate clean, correct C code with equivalent semantics and comparable performance.

# Specification

## Environment & Repository Rules

- If `pjsub` is on `PATH`, you are on the Fugaku supercomputer: execute build/test/benchmark workloads on compute nodes via launch scripts. Keep Fugaku-specific code strictly in launch scripts; Python code must contain no Fugaku-specific logic. On Fugaku, login nodes do not share `/tmp` with compute nodes.
- The paper corresponding to the project is in `paper/`. Do not modify `paper/` unless explicitly asked.
- Always work on branch `recreating-pluto-2` (never commit to `main`). After completing each step, summarize results, observations, and conclusions in a proposed commit message and wait for user confirmation before committing (unless explicitly instructed otherwise).
- Do not commit generated `*.pluto.c` reference files, binaries, build outputs, or temporary artifacts.
- Keep `PLAN.md` updated as work progresses (update `# Plan/Steps` only; `# Goal` and `# Specification` are static unless explicitly changed by the user).

## Verification Criteria (No Disassembly-Identity Chasing)

Do **not** use GCC `objdump -d` disassembly equality (`compare_asm.sh`) as a target. Verify equivalence and quality using four sound criteria instead:

1. **Schedule & structural equivalence:** Compare transformed polyhedral schedules (`isl_union_map` / schedule tree) and loop structure against Pluto (`polycc` **default** flags, not just `--nounrolljam`).
2. **Functional correctness:** Generated C code compiles cleanly (`-Wall`, no new unused-variable warnings) and produces identical outputs to the original PolyBench kernel (`-DPOLYBENCH_DUMP_ARRAYS`).
3. **Pragma & legality soundness:** Every parallel and vectorization pragma must be backed by a verified polyhedral legality check (including negative tests proving illegal transformations/pragmas are rejected).
4. **Performance parity:** Compare runtime of Tadashi-generated binaries against default `polycc` (and original) on PolyBench (single-threaded and multi-threaded).

## Engineering Guardrails (Mandatory — See `review.md`)

- **Minimal, principled changes:** Do not add new source files, functions, or `TrEnum` transformations without first proving a concrete capability gap and getting approval. Never add speculative checks without proof of a failure.
- **No CLooG-cosmetic hacks in `codegen.c`:** Do **not** implement `reorder_minmax_args`, `alphabetical_params`, `isl_options_set_ast_build_prefer_pdiv(ctx, 0)`, unconditional top-of-scop `int _tadashi_*; int lbp, ubp; register int lbv, ubv;` declarations, or `lbp/ubp`/`lbv/ubv` hoisting unless proven necessary for correctness or measured runtime performance. Keep Tadashi's C99 block-scoped `for (int _tadashi_k = ...)` iterators (which are already thread-private inside `#pragma omp parallel for`).
- **No bogus or unsound `TrEnum` entries:** Do **not** add `LIMIT_PARAM`, `SET_GUARD`, `SET_GUARD_PARAM`, or `SET_PARALLEL_PRIVATE`. Every `TrEnum` transformation must:
  1. Be a genuine, sound, input-size-independent polyhedral or codegen transformation;
  2. Fit Tadashi's scalar-argument `TransformInfo` contract (`valid()`, `valid_args()`, `available_args()`, `get_args()`) without introducing empty-domain / reward-hacking exploits for MCTS or evolutionary search;
  3. Be added to `Polly.tr_block()` in `tadashi/translators.py` if it relies on Pet codegen nodes (marks, loop opts) unsupported by Polly JSCoP export.
- **No fake-band reordering:** Sequence reordering must reorder the `SEQUENCE` node's children directly (e.g., pairwise child swap or genuine sequence permutation), never by inserting a constant-valued `BAND` node above the sequence, and never by serializing Python lists as comma-separated strings across Cython.
- **Soundness of all marks & legality checks:**
  - `ccScop::check_legality()` must **always** check sequential legality (`_check_legality`) in addition to mark legality — never skip sequential checks when positioned at a mark.
  - Legality checking must validate **all** parallel and vector marks anywhere in the schedule tree, so a later transformation cannot silently invalidate an earlier pragma.
  - Vectorization (`SET_VECTOR` / SIMD pragma) must enforce loop-carried dependence legality (no flow/WAR/WAW dependences carried by the marked loop) and handle multiple marks cleanly without overwriting `isl_ast_node` annotations.
- **No silent test regeneration:** Never regenerate existing `tests/test_*.c` expectations to mask regressions. Any intentional change to existing codegen (such as tile-loop style) requires explicit justification and user confirmation first.
- **Code quality:** Follow `.clang-format` for C/C++ and repo conventions for Python. Keep functions short (`< 25` lines) and single-responsibility. Use `snprintf` (never unbounded `sprintf`) and keep ISL reference-counting ownership clean and uniform.

## Scope Note

- Pluto (`polycc` / Clan) fails to parse `adi.c` (cast syntax error at line 81). `adi` is out of scope for Pluto parity comparisons.

# Plan/Steps

Status legend: `[ ]` open, `[~]` in progress, `[x]` done.

1. `[x]` **Establish baseline and verification harness.** (script uncommitted, awaiting confirmation)
   - `[x]` Baseline on `recreating-pluto-2` @ `2d7e8437` (Arch, Python 3.14, LLVM 23.1.5, gcc): 72 tests, 5 skipped, 2 errors, both environmental:
     - `tests.test_translators.TestPolly.test_wip` writes to `/tmp/output.o` (read-only in the agent sandbox; unrelated to the code).
     - `tests.test_apps.TestPolybench.test_end2end_polly`: with LLVM 23 Polly exports linearised accesses for gemm (`MemRef0[1100i0 + i1]`, no delinearisation of the fixed-size arrays), so Polly itself (correctly, for those accesses) rejects `FULL_SPLIT` ("JScop file contains a schedule that changes the dependences"). Not caused by Tadashi's transformations; left as is.
   - `[x]` `polycc`: not installed on this machine and Pluto 0.13.0 does not build against LLVM 23. Built Pluto 0.13.0 in a local docker image `pluto-ref:0.13.0` (Ubuntu 22.04, clang 14; `texi2dvi` stubbed because CLooG's PDF docs need TeX). The Dockerfile is kept (gitignored) at `deps/build/pluto-out/Dockerfile` — to be added under `deps/docker/` if wanted.
   - `[x]` Reference outputs (default flags, `--nounrolljam`, and logs with the affine transformations) are generated into the gitignored `deps/build/pluto-out/` by `deps/build/pluto-out/run.sh` (also gitignored).
   - `[x]` Verification script `examples/evaluation/pluto/verify.py` (uncommitted): per recipe reports legality, new `-Wall` warnings vs the original, `POLYBENCH_DUMP_ARRAYS` equality, and runtimes of original / Tadashi / default `polycc` (`--pluto-dir deps/build/pluto-out --threads 1 12`). The only new warnings are the kernel's own `int i, j, k;` declared outside the scop becoming unused (Pluto's output has the same); there is no `_tadashi_*` or pragma related warning, with gcc or clang.

2. `[~]` **Audit Pluto's real capabilities across all 29 PolyBench kernels.** (audit done; proposal below awaits approval)
   - Source: default `polycc` 0.13.0 logs (`T(S)` before/after tiling, intra-tile optimisation, tile scheduling) and outputs in `deps/build/pluto-out/`. `adi` fails to parse (as expected).
   - **Capability matrix** (`par`/`vec` = number of `omp parallel for` / `ivdep` pragmas, `UJ` = 8x8 unroll-and-jam applied):

     | Group | Kernels | What Pluto does | Expressible in Tadashi today |
     |---|---|---|---|
     | A1: tile + distribute/fuse + interchange + parallel | gemm, syrk, syr2k, trmm, mvt, gemver, doitgen | 1D/2D/3D tiling (32), full/partial fusion or distribution, loop interchange, intra-tile point-loop interchange, parallel outer tile loop; UJ on all but mvt | **Yes** (recipes in `examples/evaluation/pluto/verify.py`, all legal + identical output), except UJ |
     | A2: A1 + statement reordering | 2mm, 3mm, atax, bicg, gesummv, covariance, correlation, gramschmidt | as A1, but the top-level statement order changes (e.g. 2mm: `S3,S1 \| S2,S4`, atax: `S2,S3,S1,S4`) | **No**: sequence children cannot be reordered |
     | B: tile wavefront | lu, cholesky, trisolv, floyd-warshall, nussinov, seidel-2d | tiling, then first tile dimension becomes `T1 + T2` so the second tile loop is parallel; seidel-2d also skews (`t, t+i, 2t+i+j`), nussinov reverses `i` | **No**: a band cannot be skewed by its child band (point-loop skew/reversal is expressible with `FULL_SHIFT_VAR`/`SCALE`) |
     | C: diamond tiling | jacobi-1d, jacobi-2d, heat-3d, fdtd-2d | hyperplanes `(2t-i, 2t+i, ...)` (expressible: `SCALE` + `FULL_SHIFT_VAR` + `PARTIAL_SHIFT_VAL`), tiling, tile wavefront | **No**: same single gap as B |
     | D: scalar embedding | lu, cholesky, trisolv (and symm) | a lower-dimensional statement is placed in a deeper band at `k = j` (e.g. lu `S2: (i, j, j)`) so the whole nest is one tilable band | **No**: `FUSE` requires every fused child to start with a band |
     | E: no optimisation | durbin, ludcmp, symm, deriche | no tiling; durbin/ludcmp/symm get no pragma at all, deriche gets 2 parallel loops | Yes (identity / `SET_PARALLEL`) |

   - **Vector pragmas:** Pluto emits `#pragma ivdep` + `#pragma vector always`. These are Intel pragmas: gcc and clang ignore them (`-Wunknown-pragmas`), so with the target compilers they are no-ops. Replacing them by the real `#pragma GCC ivdep` did not speed up any measured kernel (see table in step 7; often slower).
   - **Unroll-and-jam:** real, but with gcc its effect is mixed: it slows gemm, 2mm, 3mm (about 3x), syrk, syr2k, lu and speeds up trmm, doitgen, covariance, correlation, gramschmidt (1.3-1.5x) single-threaded.
   - **Proposal (needs approval before implementation, steps 4-6):**
     1. New `TrEnum.SWAP(idx1, idx2)` on `SEQUENCE`/`SET`: genuine child reordering via `isl_schedule_node_insert_sequence` with the permuted filter list + `isl_schedule_node_sequence_splice_children` (the mechanism `tadashi_fuse` already uses); `available_args` = all child pairs, as for `FUSE`. Unblocks group A2.
     2. New `TrEnum.SKEW(coeff)` on a band with a single band child: `band += coeff * child band` (`isl_schedule_node_band_shift`). Unblocks B and C (tile wavefront `T1 + T2`); works with isl's default scaled tile loops, so `tile_Nd` stays unchanged and no existing tile test changes.
     3. Relax `FUSE`/`FULL_FUSE`: a child without a band is fused with schedule 0 (then `PARTIAL_SHIFT_VAR` places it at `k = j`), plus flattening of directly nested sequences produced by `FULL_SPLIT`. Unblocks D.
     4. Do **not** add `SET_VECTOR`: no measured benefit with gcc, and Pluto's own pragmas are ignored by gcc/clang.
     5. Unroll-and-jam: decide after seeing the numbers. Cheapest sound route is `TILE_1D(8)` + `INTERCHANGE` (sink the point loop) + `SET_LOOP_OPT(UNROLL)` on the point loop, which needs no new `TrEnum`, but remainder iterations become guards in the innermost loop unless full tiles are isolated (isl `isolate` AST option), which would be a new, non-trivial addition.

3. `[x]` **Fix existing transformation and legality bugs.** (uncommitted, awaiting confirmation)
   - `tadashi_fuse`: `_fuse_get_filter_and_mupa` now deletes the consumed child bands (as `tadashi_full_fuse` does). Regression test `test_fuse_consumes_the_fused_bands`.
   - `ccScop::check_legality()` rewritten: sequential legality is always checked (flow, WAR, WAW), then every `pragma_*` mark in the whole tree is validated (`isl_schedule_node_every_descendant`). A marked band is legal iff no dependence that has zero distance on all outer (prefix) schedule dimensions has a non-zero distance on the band. The check is generic over `pragma_` marks, so a future vector mark is covered by the same code.
   - Tests in `tests/test_ccscop.py`: outer-carried dep (legal), self-carried dep (illegal), sequentially illegal schedule + parallel mark (illegal), mark invalidated by a later `INTERCHANGE` (illegal). Three of them and the fuse test fail on the old code.
   - **Changed expectation (needs confirmation):** `test_transformation_list` asserted `app.legal == False`; the final schedule is `(j - 13, 39 - 22j + i)` with a parallel mark on the inner loop of `depnodep.c`, whose only dependence is carried by `j`. That is legal; the old verdict was the prefix-unaware false negative. The assertion is now `assertTrue`.
   - Suite after the step: 77 tests, 5 skipped, the same 2 environmental errors as the baseline.

4. `[ ]` **Implement clean schedule-expressiveness additions.**
   - **Band skewing / tile wavefront:** Implement a clean, general band-shift transformation (supporting outer-by-inner band skewing for tile wavefronts) with proper `valid()`, `valid_args()`, `available_args()`, and unit tests. Decide explicitly (with user approval) whether `tile_Nd` should adopt unit-step tile counters (`tile_scale_tile_loops=0, tile_shift_point_loops=0`) or expose an option so existing tile tests aren't broken silently.
   - **Sequence reordering:** Implement genuine `SEQUENCE` child reordering (e.g., pairwise `SWAP` of two sibling filters, or a clean sequence permutation with scalar/typed Cython-to-C args and complete `available_args()` for search) without inserting dummy constant band nodes.
   - **Distribution & flattening:** Decide and implement consistent nested-sequence behavior for `FULL_SPLIT` / `SPLIT` (handling `sequence` vs `set` safely) with focused tests.
   - **Scalar embedding / peeling (`symm`, `durbin`, `ludcmp`):** Assess whether clean ISL schedule-tree primitives can express these without API hacks; implement if clean, otherwise document explicitly as out-of-scope.

5. `[ ]` **Implement sound pragma codegen (OpenMP parallel + Vectorization).**
   - Verify that Tadashi's C99 block-scoped loop iterators (`for (int _tadashi_k = ...)`) require no hoisted iterator declarations or `private(...)` clauses for OpenMP correctness or performance across target compilers (`gcc`, `clang`, `fcc`).
   - Implement vectorization (`SET_VECTOR` / SIMD pragma):
     - Enforce loop-carried dependence legality (reusing prefix-aware parallel legality + innermost-loop check) in `ccScop::check_legality()`.
     - Emit the vectorization pragma cleanly in `tadashi/src/codegen.c` using short (`< 25` lines) helper functions, safe `snprintf`, and composable mark annotations (so parallel + vector or multiple marks never clobber each other).
     - Update `Polly.tr_block()` in `tadashi/translators.py`.
     - Add positive and negative legality tests plus codegen tests.

6. `[ ]` **Implement unroll-and-jam capability.**
   - Design and implement unroll-and-jam cleanly (evaluate ISL strip-mining/tiling + `AstLoopType.UNROLL` on bounded point loops vs a clean codegen/schedule-tree primitive, including safe remainder handling).
   - Verify legality, generated code readability, compile times, and `Polly.tr_block()` compatibility.
   - Measure performance impact on representative unroll-and-jammed PolyBench kernels (`gemm`, `syrk`, `trmm`, `2mm`, `3mm`, `doitgen`) against default `polycc`.

7. `[~]` **Reproduce Pluto optimizations and benchmark across all 29 PolyBench kernels.**
   - `[x]` Group A1 (7 kernels) reproduced with the existing transformations; recipes in `verify.py`. All: `scop.legal == True`, identical dumped arrays (gcc and clang, 12 threads), no pragma/iterator warnings. Runtime in seconds, `LARGE_DATASET`, gcc `-O3 -fopenmp`, min of 3, 12-thread machine:

     | Kernel | orig 1T | Tadashi 1T | Pluto 1T | orig 12T | Tadashi 12T | Pluto 12T |
     |---|---|---|---|---|---|---|
     | gemm | 0.163 | 0.201 | 0.618 | 0.167 | 0.044 | 0.123 |
     | syrk | 0.192 | 0.287 | 0.365 | 0.188 | 0.063 | 0.074 |
     | syr2k | 0.485 | 0.413 | 0.501 | 0.482 | 0.097 | 0.118 |
     | trmm | 0.502 | 0.091 | 0.072 | 0.539 | 0.020 | 0.016 |
     | mvt | 0.0047 | 0.0117 | 0.0114 | 0.0049 | 0.0016 | 0.0017 |
     | gemver | 0.0066 | 0.0073 | 0.0052 | 0.0078 | 0.0023 | 0.0021 |
     | doitgen | 0.165 | 0.097 | 0.086 | 0.165 | 0.103 | 0.088 |

     Tadashi is at or ahead of default Pluto on gemm, syrk, syr2k, mvt, and 10-25% behind on trmm, doitgen (unroll-and-jam helps Pluto there) and gemver (1T).
   - Effect of Pluto's unroll-and-jam and of a real vector pragma, all 29 kernels (same setup; `nounroll` = `polycc --nounrolljam`, `GCC ivdep` = `nounroll` with `#pragma ivdep` rewritten to `#pragma GCC ivdep`). Full tables: `deps/build/pluto-out/times_{st,mt}.txt`. Single-threaded excerpt:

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

   - Unroll-and-jam is already expressible as `TILE_1D(f)` + `INTERCHANGE` (sink the point loop) + `SET_LOOP_OPT(UNROLL)`; tried on gemm: legal, but the remainder iterations become nested `if`s in the innermost loop body (no full-tile isolation).
   - `[ ]` Groups A2, B, C, D: blocked on the proposal in step 2.
   - `[ ]` Regression tests for representative PolyBench recipes (after the API decisions).

8. `[ ]` **Final verification and summary.**
   - Run the full test suite (`python -m unittest -v --locals`) and confirm zero regressions.
   - Audit `git diff` against all `# Specification` guardrails (function length `< 25` lines, `.clang-format`, `Polly.tr_block()`, search-space soundness via `available_transformations` and `get_args`).
   - Record final per-benchmark coverage, correctness, and performance summary against default Pluto in `PLAN.md`.
