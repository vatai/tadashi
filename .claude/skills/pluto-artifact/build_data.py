#!/usr/bin/env python3
"""Write the `data.json` of the "Pluto vs Tadashi on PolyBench" artifact.

Per kernel: the timings of the last timing table of `PLAN.md`, the
transformation lists of `examples/pluto_recipes.py`, and the kernel
(scop) of the original, of Tadashi's and of Pluto's code.

Run from the repository root: `build_data.py <output directory>`.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, "examples")
from pluto_recipes import RECIPES, TUNING, optimised

from tadashi.apps import Polybench

TABLE_HEADER = "| Kernel | orig 1T | Tadashi 1T | Pluto 1T |"
POLYBENCH = Path("examples/polybench")


def timings() -> dict[str, list[float]]:
    """`{kernel: [orig, tadashi, pluto] for 1 thread, then for 12}`."""
    plan = Path("PLAN.md").read_text()
    table = plan[plan.rindex(TABLE_HEADER) :].split("\n\n", 1)[0]
    rows = [line.strip().strip("|").split("|") for line in table.splitlines()[2:]]
    return {row[0].strip(): [float(cell) for cell in row[1:]] for row in rows}


def scop(source: str) -> str:
    return source.split("#pragma scop\n", 1)[1].split("#pragma endscop", 1)[0].rstrip()


def pluto_kernel(name: str) -> str:
    """Pluto's code from its iterator declarations to the end of the kernel."""
    lines = next(POLYBENCH.rglob(f"{name}.pluto.c")).read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("  int t1"))
    end = lines.index("}", start)
    body = "\n".join(lines[start:end])
    return re.sub(r"/\* (Start|End) of CLooG code \*/\n?", "", body).rstrip()


def tadashi_kernel(name: str) -> str:
    transformed = optimised(name)
    code = scop(transformed.source.read_text())
    transformed.source.unlink()
    return code


def step(transformation: list) -> str:
    node, tr, *args = transformation
    return "[" + ", ".join([str(node), f"T.{tr.name}", *map(str, args)]) + "]"


def kernel(name: str, times: list[float]) -> dict:
    return dict(
        name=name,
        t=times,
        recipe=[step(tr) for tr in RECIPES[name]],
        tuning=[step(tr) for tr in TUNING.get(name, [])],
        orig=scop(Polybench(name).source.read_text()),
        tadashi=tadashi_kernel(name),
        pluto=pluto_kernel(name),
    )


def main(out_dir: Path):
    times = timings()
    kernels = [json.dumps(kernel(name, times[name])) for name in sorted(RECIPES)]
    (out_dir / "data.json").write_text("[\n" + ",\n".join(kernels) + "\n]\n")
    print(f"{len(kernels)} kernels -> {out_dir / 'data.json'}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
