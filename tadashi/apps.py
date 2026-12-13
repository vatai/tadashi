#!/bin/env python

from __future__ import annotations

import abc
import argparse
import atexit
import copy
import datetime
import logging
import math
import os
import re
import shutil
import socket
import tempfile
from pathlib import Path
from subprocess import PIPE, CompletedProcess, run
from typing import Optional

from . import TrEnum, translators
from .scop import Scop
from .translators import Pet, Translator

try:
    if not shutil.which("mpirun"):
        raise ImportError("No mpirun")
    mpi_vars = [
        "OMPI_COMM_WORLD_RANK",  # Open MPI
        "PMI_RANK",  # MPICH / Intel MPI / Slurm
        "PMIX_RANK",  # Fugaku
        "I_MPI_MPIRUN",  # Intel MPI specific
        "MPI_LOCALRANKID",  # General MPI
    ]

    if all(os.getenv(var) is None for var in mpi_vars):
        raise ImportError("Not in mpirun/mpiexec")

    proc = run(["mpirun", "--version"], capture_output=True)
    if "FUJITSU MPI Library" in proc.stdout.decode():
        ld_preload = "/usr/lib/FJSVtcs/ple/lib64/libpmix.so"
        if ld_preload not in os.getenv("LD_PRELOAD"):
            raise ImportError()

    from mpi4py.futures import MPIPoolExecutor

    MPI_AVAILABLE = True
except ImportError:
    MPI_AVAILABLE = False


class App(abc.ABC):
    """The (abstract) base class for app objects."""

    source: Path
    """The source file being manipulated by the app object."""

    user_compiler_options: list[str]
    """User compiler options are passed to the compilation command."""

    translator: Optional[Translator]
    """Translator used to extract and transform SCoPs."""

    ephemeral: bool = False
    """Ephemeral, i.e. short lived apps.

    If set to `True`, the files of the `App` (usually `App.source`) is
    deleted in the destructor of the Python `App` object.

    """

    populate_scops: bool = True
    """For an `App` that is not intended for transformations.

    If set to `False` populating `App.scops` is skipped. This is
    useful to create a "shallow copy" of an `App`.

    """

    def _cleanup(self):
        if self.ephemeral:
            binary = self.output_binary
            self.logger.debug(f"Deleting {binary=} ({binary.exists()=})")
            if binary.exists():
                binary.unlink()
            if self.source.exists():
                self.source.unlink()
            else:
                print(f"WARNING: source file ({str(self.source)}) missing!")

    @property
    def scops(self) -> list[Scop]:
        """The `Scop` list forwarded from `App.translator` (both for
        compatibility and convenience reasons)."""
        if self.translator == None:
            return None
        return self.translator.scops

    @property
    def legal(self) -> bool:
        return self.translator.legal()

    @staticmethod
    def _allowed(item: int | str, allow: list, block: list):
        if allow and block:
            raise ValueError("Can't specify both allow and block lists")
        rv = True
        if allow:
            rv = item in allow
        if block:
            rv = item not in block
        return rv

    def get_all_transformations(
        self,
        *,
        scop_allow: Optional[list[int]] = None,
        scop_block: Optional[list[int]] = None,
        tr_allow: Optional[list[str]] = None,
        tr_block: Optional[list[str]] = None,
    ) -> list[list[int | str]]:
        """Return all available (scop_idx, node_idx, transformation) triplets."""
        rv = []
        for si, s in enumerate(self.scops):
            if self._allowed(si, scop_allow, scop_block):
                for ni, node in enumerate(s.schedule_tree):
                    # TODO tr_block should be built into available_transformations
                    block = self.translator.tr_block()
                    av = [t for t in node.available_transformations if t not in block]
                    trs = []
                    for tr in av:
                        if self._allowed(tr, tr_allow, tr_block):
                            trs.append(tr)
                            rv.append((si, ni, tr))
        return rv

    def transform_list(self, transformation_list: list) -> None:
        for si, ni, tr, *args in transformation_list:
            node = self.scops[si].schedule_tree[ni]
            if isinstance(tr, str):
                tr = TrEnum(tr)
            node.transform(tr, *args)

    def reset_scops(self):
        for scop in self.scops:
            scop.reset()
        self.translator.reset()

    @property
    def output_binary(self) -> Path:
        """The output binary obtained after compilation."""
        return self.source.with_suffix("")

    def generate_code(
        self,
        alt_infix=None,
        ephemeral: bool = True,
        populate_scops: bool = False,
        ensure_legality: bool = True,
    ):
        """Create a transformed copy of the app object."""
        if ensure_legality:
            if not self.translator.legal():
                raise ValueError("The App is not in a legal state")
        if alt_infix:
            new_file = self._source_with_infix(alt_infix)
        else:
            new_file = self._make_new_filename()
        options = self.app_required_options() + self.user_compiler_options
        msg = f"generate_code({str(self.source)=}, {new_file=}, {options=})"
        self.logger.debug(msg)
        new_file = self.translator.generate_code(str(self.source), new_file, options)
        self.logger.debug(f"Return value: {new_file=}")
        translator = copy.copy(self.translator) if populate_scops else None
        compiler_options = None
        if self.user_compiler_options:
            compiler_options = self.user_compiler_options[:]
        kwargs = {
            "source": new_file,
            "translator": translator,
            "compiler_options": compiler_options,
            "populate_scops": populate_scops,
        }
        kwargs.update(self.codegen_init_args())
        app = self.__class__(**kwargs)
        app.ephemeral = ephemeral
        return app

    def _source_with_infix(self, alt_infix: str):
        mark = "INFIX"
        suffix = self.source.suffix
        pattern = rf"(.*)(-{mark}-.*)({suffix})"
        m = re.match(pattern, str(self.source))
        filename = m.groups()[0] if m else self.source.with_suffix("")
        prefix = f"{filename}-{mark}-{alt_infix}-"
        return Path(tempfile.mktemp(prefix=prefix, suffix=suffix, dir="."))

    def _make_new_filename(self) -> Path:
        mark = "TMPFILE"
        now = datetime.datetime.now()
        now_str = datetime.datetime.isoformat(now).replace(":", "-").replace(".", "-")
        suffix = self.source.suffix
        pattern = rf"(.*)(-{mark}-\d+-\d+-\d+T\d+-\d+-\d+.\d+-.*)({suffix})"
        m = re.match(pattern, str(self.source))
        filename = m.groups()[0] if m else self.source.with_suffix("")
        prefix = f"{filename}-{mark}-{now_str}-"
        return Path(tempfile.mktemp(prefix=prefix, suffix=suffix, dir="."))

    def compiler(self) -> list[str]:
        if self.translator:
            return self.translator.get_compiler()
        return [os.getenv("CC", "gcc")]

    def compile(
        self,
        extra_compiler_options: list[str] = [],
        suffix="",
    ):
        """Compile the app so it can be measured/executed."""
        cmd = self.compile_cmd(suffix)
        cmd += extra_compiler_options
        self.logger.debug(f"Running: {' '.join(cmd)}")
        # if log_level is high (e.g. critical) then capture = don't print.
        capture_output = self.logger.getEffectiveLevel() > logging.DEBUG
        proc = run(cmd, capture_output=capture_output)
        if proc.returncode != 0 and capture_output:
            print(f"stdout:\n{proc.stdout.decode()}")
            print(f"stderr:\n{proc.stderr.decode()}")
            print(f"retcode:\n{proc.returncode}")
        if capture_output:
            self.logger.debug(f"{proc.stdout.decode()=}")
            self.logger.debug(f"{proc.stderr.decode()=}")

    def measure(self, repeat=1, *args, **kwargs) -> float:
        """Measure the runtime of the app."""
        if not self.output_binary.exists():
            self.compile()
        results = []
        cmd = self.run_cmd()
        self.logger.debug(f"Running: {' '.join(cmd)} ({repeat=})")
        for _ in range(repeat):
            proc = run(cmd, capture_output=True, *args, **kwargs)
            results.append(self.extract_runtime(proc))
        return min(results)

    def transform_measure(self, trs: list, safe=True):
        # ..todo:: remove
        hostname = socket.gethostname()
        self.logger.debug(f"[{hostname}]: {trs=}")
        try:
            self.reset_scops()
            self.transform_list(trs)
            tapp = self.generate_code()
            tapp.compile()
            wtime = tapp.measure()
        except Exception as e:
            if not safe:
                raise
            self.logger.critical(f"Exception ({type(e)}):\n{e}\ntrs={trs}\n")
            wtime = math.inf
        return wtime, hostname

    def transform_measure_mpi(
        self,
        trs_list: list[list],
        executor: MPIPoolExecutor = None,
    ) -> list:
        if not MPI_AVAILABLE:
            msg = "Can't call tranform_measure_mpi when MPI is not available."
            raise ValueError(msg)
        results = executor.map(self.transform_measure, trs_list)
        return results

    def search_for(self, transformation: str | TrEnum) -> list[list[int, int, TrEnum]]:
        if isinstance(transformation, TrEnum):
            tr = transformation
        else:
            tr = TrEnum(transformation.lower())
        ret = []
        for si, scop in enumerate(self.scops):
            for ni, node in enumerate(scop.schedule_tree):
                av = node.available_transformations
                if tr in av:
                    ret.append([si, ni, tr])
        return ret

    def __init__(
        self,
        *,
        source: str | Path,
        translator: Optional[Translator],
        compiler_options: Optional[list[str]],
        ephemeral: bool,
        populate_scops: bool,
    ):
        """Construct an app object.

        Args:

          source: The source file.

          translator: See `Translator`.

          compiler_options: compiler options used for parsing the
             source file, code generation and compilation.

          populate_scops: [obsolete] `False` should results in
            something similar to invoking this constructor with
            `translator` set to `None`.

        .. todo:: There is much to be done here.

        .. todo:: 1. populate_scops should be obsoleted and then removed.

        .. todo:: 2. order and clarify what should be
            derived/overridden. Maybe even convert App to a proper ABC.

        """
        atexit.register(self._cleanup)
        self.source = Path(source)
        if compiler_options is None:
            compiler_options = []
        self.user_compiler_options = compiler_options
        self.ephemeral = ephemeral
        self.populate_scops = populate_scops
        if translator is None and populate_scops:
            translator = Pet()
        if populate_scops and translator:
            options = self.app_required_options() + self.user_compiler_options
            self.translator = translator.set_source(source, options)
        else:
            self.translator = None
        self.logger = logging.getLogger(__name__)

    @abc.abstractmethod
    def codegen_init_args(self) -> dict:
        return {}

    def app_required_options(self) -> list[str]:
        return []

    @abc.abstractmethod
    def compile_cmd(self, suffix: str) -> list[str]:
        """Command executed for compilation (list of strings)."""
        pass

    @abc.abstractmethod
    def extract_runtime(self, proc: CompletedProcess) -> float:
        """Extract the measured runtime from the output."""
        raise NotImplementedError()

    # @abc.abstractmethod # default behaviour is often acceptable, ergo not abstract
    def run_cmd(self):
        """Construct the command executed in `App.measure`.

        If measuring a benchmark requires running something other then
        `self.output_binary`, potentially with app specific args this
        is the method to override.

        """
        outbin = str(self.output_binary)
        if not self.output_binary.is_absolute():
            outbin = f"./{outbin}"
        return [outbin]


class Simple(App):
    runtime_prefix: str

    def __init__(
        self,
        source: str | Path,
        translator: Optional[Translator] = None,
        compiler_options: Optional[list[str]] = None,
        ephemeral: bool = False,
        populate_scops: bool = True,
        *,
        runtime_prefix: str = "WALLTIME: ",
    ):
        self.runtime_prefix = runtime_prefix
        super().__init__(
            source=source,
            translator=translator,
            compiler_options=compiler_options,
            ephemeral=ephemeral,
            populate_scops=populate_scops,
        )

    def codegen_init_args(self):
        return {"runtime_prefix": self.runtime_prefix}

    def compile_cmd(self, suffix: str) -> list[str]:
        cmd = [
            *self.compiler(),
            str(self.source),
            "-fopenmp",
            "-o",
            f"{self.output_binary}{suffix}",
        ]
        return cmd

    def extract_runtime(self, proc: CompletedProcess) -> float:
        stdout = proc.stdout.decode()
        for line in stdout.split("\n"):
            if line.startswith(self.runtime_prefix):
                num = line.split(self.runtime_prefix)[1]
                return float(num)
        return 0.0


POLYBENCH_BASE = str(Path(__file__).parent.parent / "examples/polybench")


class Polybench(App):
    """A single benchmark in of the Polybench suite."""

    benchmark: str  # path to the benchmark dir from base
    base: Path  # the dir where polybench was unpacked

    @staticmethod
    def args_parser(
        parser: Optional[argparse.ArgumentParser] = None,
    ) -> argparse.ArgumentParser:
        """Create a parser which parses a benchmark, base, dataset, and oflag"""
        if not parser:
            parser = argparse.ArgumentParser()
        parser.add_argument(
            "--translator", type=str, choices=["Pet", "Polly"], default="Pet"
        )
        parser.add_argument("--benchmark", type=str, default="stencils/jacobi-1d")
        parser.add_argument("--base", type=str, default="examples/polybench")
        parser.add_argument("--dataset", type=str, default="EXTRALARGE")
        parser.add_argument("--oflag", type=int, default=3)
        parser.add_argument(
            "--allow-omp", action=argparse.BooleanOptionalAction, default=True
        )
        return parser

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> Polybench:
        translator = getattr(translators, args.translator)
        compiler_options = [f"-D{args.dataset}_DATASET", f"-O{args.oflag}"]
        if args.allow_omp:
            compiler_options.append("-fopenmp")
        return cls(
            args.benchmark,
            compiler_options=compiler_options,
            translator=translator(),
        )

    def _get_benchmark(self, benchmark: str) -> str:
        target = Path(benchmark).with_suffix(".c").name
        for c_file in self.base.glob("**/*.c"):
            if c_file.with_suffix(".c").name == target:
                if c_file.parent.name == "utilities":
                    break  # go to raise ValueError!
                return str(c_file.relative_to(self.base).parent)
        raise ValueError(f"Not a polybench {benchmark=}")

    @staticmethod
    def get_benchmarks(path: str = POLYBENCH_BASE):
        benchmarks = []
        for file in Path(path).glob("**/*.c"):
            filename = file.with_suffix("").name
            dirname = file.parent.name
            if filename == dirname:
                benchmarks.append(file.parent.relative_to(path))
        return list(map(str, sorted(benchmarks)))

    def dump_arrays(self):
        suffix = ".dump"
        self.compile(
            extra_compiler_options=["-DPOLYBENCH_DUMP_ARRAYS"],
            suffix=suffix,
        )
        binary = Path(f"{self.output_binary}{suffix}")
        result = run(str(binary), stdout=PIPE, stderr=PIPE)
        binary.unlink()
        return result.stderr.decode()

    def dump_scop(self):
        src = self.source.read_text()
        lines = []
        inside_scop = False
        for line in src.split("\n"):
            if "#pragma" in line and "endscop" in line:
                break
            if inside_scop:
                print(f"{line}")
                lines.append(line)
            if "#pragma" in line and "scop" in line:
                inside_scop = True
        return "\n".join(lines)

    def __init__(
        self,
        benchmark: str,
        source: Optional[Path] = None,
        translator: Optional[Translator] = None,
        base: Path = Path(POLYBENCH_BASE),
        compiler_options: Optional[list[str]] = None,
        ephemeral: bool = False,
        populate_scops: bool = True,
    ):
        self.base = Path(base)
        self.benchmark = self._get_benchmark(benchmark)
        if source is None:
            filename = Path(self.benchmark).with_suffix(".c").name
            source = self.base / self.benchmark / filename
        super().__init__(
            source=source,
            translator=translator,
            compiler_options=compiler_options,
            ephemeral=ephemeral,
            populate_scops=populate_scops,
        )

    def codegen_init_args(self):
        return {
            "benchmark": self.benchmark,
            "base": self.base,
        }

    def app_required_options(self) -> list[str]:
        return [
            f"-I{self.base / 'utilities'}",
            "-DPOLYBENCH_TIME",
            "-DPOLYBENCH_USE_RESTRICT",
        ]

    def compile_cmd(self, suffix) -> list[str]:
        cmd = [
            *self.compiler(),
            str(self.source),
            str(self.base / "utilities/polybench.c"),
            "-lm",
            "-o",
            f"{self.output_binary}{suffix}",
            *self.app_required_options(),
            *self.user_compiler_options,
        ]
        return cmd

    def extract_runtime(self, proc: CompletedProcess) -> float:
        stdout = proc.stdout.decode()
        result = 0.0
        try:
            result = float(stdout.split()[0])
        except IndexError as e:
            print(f"App probaly crashed: {e}")
        return result

    @property
    def json_paths(self) -> list[path]:
        """The `json_paths` list forwarded from `App.translator` (both for
        compatibility and convenience reasons)."""
        if self.translator == None:
            return None
        return self.translator.json_paths
