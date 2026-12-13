#!/usr/bin/env python
"""Verify Tadashi's recreations of Pluto's PolyBench schedules.

Each recipe is checked for: legality, no new `-Wall` warnings, outputs
identical to the original kernel (`-DPOLYBENCH_DUMP_ARRAYS`), and
runtime against the original and against the default `polycc` output
(`<kernel>.pluto.c` in `--pluto-dir`, which is never committed).

"""

import argparse
import os
import re
import sys
from pathlib import Path
from subprocess import run

from tadashi import TrEnum as T
from tadashi.apps import Polybench

PRE_SCOP_ITERATOR = re.compile(r"unused variable .(?!_tadashi_)")

# Distribute `for i {for j S1; for k for j S2}`, tile both nests as (i, j[, k]).
SYRK_LIKE = [
    [2, T.FULL_SPLIT],
    [8, T.INTERCHANGE],
    [7, T.TILE_3D, 32, 32, 32],
    [3, T.TILE_2D, 32, 32],
    [9, T.SET_PARALLEL, 0],
    [3, T.SET_PARALLEL, 0],
]

# Lists of `[node_idx, transformation, *args]`, applied to the only scop.
RECIPES = {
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
        [6, T.FULL_SPLIT],
        [12, T.TILE_1D, 32],
        [12, T.SET_PARALLEL, 0],
        [8, T.TILE_2D, 32, 32],
        [10, T.INTERCHANGE],
        [8, T.SET_PARALLEL, 0],
        [5, T.TILE_1D, 32],
        [5, T.SET_PARALLEL, 0],
    ],
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmarks", nargs="*", default=sorted(RECIPES))
    parser.add_argument("--pluto-dir", type=Path, default=None)
    parser.add_argument("--dataset", default="LARGE")
    parser.add_argument("--threads", type=int, nargs="+", default=[1])
    parser.add_argument("--repeat", type=int, default=3)
    return parser.parse_args()


def warnings(app: Polybench) -> set[str]:
    """The `-Wall` warnings of `app`, without their locations."""
    cmd = app.compile_cmd("") + ["-Wall", "-fsyntax-only"]
    stderr = run(cmd, capture_output=True).stderr.decode()
    return set(re.findall(r"warning: (.*)", stderr))


def new_warnings(transformed: Polybench, original: Polybench) -> list[str]:
    """The warnings caused by the generated code.

    The iterators of the original kernel are declared before the scop
    and are unused after any transformation (Pluto has the same).

    """
    new = warnings(transformed) - warnings(original)
    return sorted(w for w in new if not PRE_SCOP_ITERATOR.match(w))


def pluto_app(pluto_dir: Path, original: Polybench) -> Polybench | None:
    source = pluto_dir / f"{original.source.stem}.pluto.c"
    if not source.exists():
        return None
    options = original.user_compiler_options + [f"-I{original.source.parent}"]
    return Polybench(
        original.benchmark,
        source=source.absolute(),
        compiler_options=options,
        populate_scops=False,
    )


def runtimes(apps: dict, threads: int, repeat: int) -> dict:
    env = dict(os.environ, OMP_NUM_THREADS=str(threads))
    return {name: app.measure(repeat, env=env) for name, app in apps.items()}


def build_apps(benchmark: str, args: argparse.Namespace) -> tuple:
    """The transformed scop and the apps to compare, by name."""
    options = [f"-D{args.dataset}_DATASET", "-O3", "-fopenmp"]
    original = Polybench(benchmark, compiler_options=options)
    scop = original.scops[0]
    scop.transform_list(RECIPES[benchmark])
    transformed = original.generate_code(ensure_legality=False)
    apps = {"original": original, "tadashi": transformed}
    if args.pluto_dir and (pluto := pluto_app(args.pluto_dir, original)):
        apps["pluto"] = pluto
    return scop, apps


def remove_binaries(apps: dict):
    """Nothing compiled may stay in the polybench submodule or `--pluto-dir`."""
    for app in apps.values():
        app.output_binary.unlink(missing_ok=True)


def check(scop, apps: dict, args: argparse.Namespace) -> dict:
    original, transformed = apps["original"], apps["tadashi"]
    for app in apps.values():
        app.compile()  # a binary left by an earlier run may be stale
    report = {
        "legal": scop.legal,
        "new warnings": new_warnings(transformed, original),
        "same output": original.dump_arrays() == transformed.dump_arrays(),
    }
    for threads in args.threads:
        report[f"runtime[{threads} threads]"] = runtimes(apps, threads, args.repeat)
    return report


def verify(benchmark: str, args: argparse.Namespace) -> dict:
    scop, apps = build_apps(benchmark, args)
    try:
        return check(scop, apps, args)
    finally:
        remove_binaries(apps)


def main():
    args = parse_args()
    failed = []
    for benchmark in args.benchmarks:
        report = verify(benchmark, args)
        print(benchmark)
        for name, result in report.items():
            print(f"  {name}: {result}")
        if not (report["legal"] and report["same output"]):
            failed.append(benchmark)
    if failed:
        sys.exit(f"FAILED (illegal or different output): {', '.join(failed)}")


if __name__ == "__main__":
    main()
