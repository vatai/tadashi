#!/bin/env python
import subprocess
import tempfile
from pathlib import Path

from tadashi import TrEnum
from tadashi.apps import Simple
from tadashi.translators import Polly

C_SOURCE = Path(__file__).parent / "inputs/depnodep.c"


def compile_to_bitcode(source: Path, outdir: Path) -> Path:
    bitcode = outdir / source.with_suffix(".bc").name
    # Without `-disable-O0-optnone` every function is `optnone` and
    # Polly finds no SCoPs.
    cmd = ["clang", "-O0", "-Xclang", "-disable-O0-optnone", "-c", "-emit-llvm"]
    subprocess.run([*cmd, str(source), "-o", str(bitcode)], check=True)
    return bitcode


def main():
    outdir = Path(tempfile.mkdtemp(prefix="tadashi-bitcode-"))
    bitcode = compile_to_bitcode(C_SOURCE, outdir)
    app = Simple(bitcode, translator=Polly())
    print(f"{app.source=}")

    node = app.scops[0].schedule_tree[1]
    legal = node.transform(TrEnum.INTERCHANGE)
    print(f"{legal=}")

    transformed_app = app.generate_code(ephemeral=False)
    print(f"{transformed_app.source=}")


if __name__ == "__main__":
    main()
