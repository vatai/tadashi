# distutils: language=c++
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from importlib.resources import files
from pathlib import Path

import cython
from cython.cimports.libc.stdio import FILE, fclose, fopen
from cython.cimports.libcpp.vector import vector
from cython.cimports.tadashi import isl, pet
from cython.cimports.tadashi.ccscop import ccScop
from cython.cimports.tadashi.codegen import codegen
from cython.cimports.tadashi.scop import Scop

from . import TrEnum
from .passesparser import PassParser

# We can't use ABC because this is a @cython.cclass
ABC_ERROR_MSG = "Translator is an abstract base class, use a derived class."
DOUBLE_SET_SOURCE = "Translator.set_source() should only be called once."


@cython.cclass
class Translator:
    """Translator base class."""

    ccscops = cython.declare(vector[ccScop])
    scops = cython.declare(list[Scop], visibility="public")
    ctx: isl.ctx
    source: Path
    options: list[str]
    logger: logging.Logger

    def __init__(self):
        self.logger = logging.getLogger(__name__)

    def __getstate__(self):
        scops_data = []
        for i, scop in enumerate(self.scops):
            cc = self.ccscops[i]

            sched = isl.isl_schedule_node_get_schedule(cc.current_node)
            cur = isl.isl_schedule_to_str(sched)
            isl.isl_schedule_free(sched)

            tmp = "".encode()
            if cc.tmp_node != cython.NULL:
                sched = isl.isl_schedule_node_get_schedule(cc.tmp_node)
                tmp = isl.isl_schedule_to_str(sched)
                isl.isl_schedule_free(sched)

            scops_data.append((cc.modified, cur, cc.current_legal, tmp, cc.tmp_legal))

        state = {
            "logger": self.logger,
            "source": self.source,
            "options": self.options,
            "scops_data": scops_data,
        }
        return state

    def __setstate__(self, state):
        self.logger = state["logger"]
        self.set_source(state["source"], state["options"])
        for i, data in enumerate(state["scops_data"]):
            modified, cur, current_legal, tmp, tmp_legal = data
            self.ccscops[i].modified = modified

            isl.isl_schedule_node_free(self.ccscops[i].current_node)
            sched = isl.isl_schedule_read_from_str(self.ctx, cur)
            self.ccscops[i].current_node = isl.isl_schedule_get_root(sched)
            isl.isl_schedule_free(sched)
            self.ccscops[i].current_legal = current_legal

            if tmp != "".encode():
                isl.isl_schedule_node_free(self.ccscops[i].tmp_node)
                sched = isl.isl_schedule_read_from_str(self.ctx, tmp)
                self.ccscops[i].tmp_node = isl.isl_schedule_get_root(sched)
                isl.isl_schedule_free(sched)
            self.ccscops[i].tmp_legal = tmp_legal

    def __dealloc__(self):
        self.ccscops.clear()
        if self.ctx is not cython.NULL:
            isl.isl_ctx_free(self.ctx)

    @staticmethod
    def _check_missing_file(path: str | Path):
        path = Path(path)
        if not path.exists():
            raise ValueError(f"{path} does not exist!")
        if not path.is_file():
            raise ValueError(f"{path} is not a file!")

    @staticmethod
    def _get_flags(flag: str, flags: list[str]) -> list[str]:
        """Get values of the certain compiler flags from compiler options."""
        defines = []
        for i, opt in enumerate(flags):
            if not opt.startswith(f"-{flag}"):
                continue
            if opt == f"-{flag}":
                if i + 1 >= len(flags):
                    raise ValueError(f"Empty -{flag} comiler option")
                defines.append(flags[i + 1])
            else:
                defines.append(opt[2:])
        return defines

    def set_source(self, source: str | Path, options: list[str]) -> Translator:
        """Do the bookkeeping of the init.

        This method should be called from the derived class as
        super().set_source() after populatin the `ccScop`s.

        """
        abs_path = Path(source).absolute()
        self._check_missing_file(abs_path)
        if self.ccscops.size():
            raise RuntimeError(DOUBLE_SET_SOURCE)
        self.source = abs_path
        self.options = options
        self.scops = []
        self.ccscops.clear()
        self.populate_ccscops(options)
        for idx in range(self.ccscops.size()):
            ptr = cython.address(self.ccscops[idx])
            self.scops.append(Scop.create(ptr))
        return self

    def generate_code(
        self, input_path: str, output_path: Path, options: list[str]
    ) -> Path:
        raise NotImplementedError(ABC_ERROR_MSG)

    @cython.ccall
    def get_compiler(self) -> list[str]:
        raise NotImplementedError(ABC_ERROR_MSG)

    def reset(self) -> None:
        pass

    @staticmethod
    def tr_block() -> list[TrEnum]:
        return []


@cython.cclass
class Pet(Translator):
    autodetect: bool

    def __init__(self, autodetect: bool = False):
        super().__init__()
        self.autodetect = autodetect

    def __getstate__(self):
        state = super().__getstate__()
        state["autodetect"] = self.autodetect
        return state

    def __setstate__(self, state):
        self.autodetect = state["autodetect"]
        super().__setstate__(state)

    def __copy__(self):
        cls = self.__class__
        return cls(self.autodetect)

    @cython.ccall
    def populate_ccscops(self, options: list[str]):
        self.ctx = pet.isl_ctx_alloc_with_pet_options()
        if self.ctx is cython.NULL:
            raise MemoryError()
        # Set includes
        old_includes = self._set_includes(options)
        # Set defines
        for define in self._get_flags("D", options):
            pet.pet_options_append_defines(self.ctx, define.encode())
        # Set autodetect
        opt = 1 if self.autodetect else 0
        pet.pet_options_set_autodetect(self.ctx, opt)
        # Fill self.ccscops
        rv = pet.pet_transform_C_source(
            self.ctx,
            str(self.source).encode(),
            fopen("/dev/null".encode(), "w"),
            self._extract_scops_callback,
            cython.address(self.ccscops),
        )
        self._restore_includes(old_includes)
        if -1 == rv:
            raise ValueError(
                f"Something went wrong while parsing the {str(self.source)}. Is the file syntactically correct?"
            )

    def _set_includes(self, options: list[str]) -> str:
        """Temporarily extend `C_INCLUDE_PATH` environment variable.

        Args:

            options: compiler options.

        Returns:
            the original value of `C_INCLUDE_PATH`.

        Code enclosed with `_set_includes` and `_restore_includes`
        will have the extended `C_INCLUDE_PATH`.

        """
        llvm_include = str(files("tadashi") / "include")
        includes = self._get_flags("I", options)
        old_includes = os.getenv("C_INCLUDE_PATH", "")
        if old_includes:
            includes.append(old_includes)
        os.environ["C_INCLUDE_PATH"] = ":".join(includes + [llvm_include])
        return old_includes

    def _restore_includes(self, old_includes: str) -> None:
        """See _set_includes()."""
        os.environ["C_INCLUDE_PATH"] = old_includes

    @staticmethod
    @cython.cfunc
    @cython.exceptval(check=False)
    def _extract_scops_callback(
        p: isl.printer,
        scop: pet.scop,
        user: cython.p_void,
    ) -> isl.printer:
        vec = cython.cast(cython.pointer[vector[ccScop]], user)
        vec.emplace_back(scop)
        return p

    def legal(self):
        return all([bool(cc.current_legal) for cc in self.ccscops])

    @cython.ccall
    def generate_code(
        self, input_path: str, output_path: Path, options: list[str]
    ) -> Path:
        r: int = 0
        scop_idx: int = 0
        output_file = cython.declare(cython.pointer[FILE])
        output_file = fopen(str(output_path).encode(), "w")
        scop_ptr = self.ccscops.data()
        old_includes = self._set_includes(options)
        r = pet.pet_transform_C_source(
            self.ctx,
            input_path.encode(),
            output_file,
            self._codegen_callback,
            cython.address(scop_ptr),
        )
        self._restore_includes(old_includes)
        fclose(output_file)
        return output_path

    @staticmethod
    @cython.cfunc
    @cython.exceptval(check=False)
    def _codegen_callback(
        p: isl.printer,
        scop: pet.scop,
        user: cython.p_void,
    ) -> isl.printer:
        # `pptr` is a pointer to the "pointer in the outside function
        # pointing to the ccScop objects'
        pptr = cython.cast(cython.pointer[cython.pointer[ccScop]], user)
        ccscop = cython.operator.dereference(pptr)

        # todo: remove
        node = ccscop.current_node
        sn = isl.isl_schedule_node_to_str(node)
        # print(f"{sn=}")

        if not scop or not p:
            return isl.isl_printer_free(p)
        if not ccscop.modified:
            p = pet.pet_scop_print_original(scop, p)
        else:
            sched = isl.isl_schedule_node_get_schedule(ccscop.current_node)
            p = codegen(p, scop, sched)
        pet.pet_scop_free(scop)

        # increment the outer pointer.
        cython.operator.postincrement(cython.operator.dereference(pptr))
        return p

    @cython.ccall
    def get_compiler(self) -> list[str]:
        return [os.getenv("CC", "gcc")]


@cython.cclass
class Polly(Translator):
    compiler: str
    tmpdir: Path
    new_pm: bool
    polly_load: list[str]
    json_paths = cython.declare(list[Path], visibility="public")

    @staticmethod
    def _detect_opt() -> tuple:
        """Find out how the installed `opt` wants Polly to be invoked.

        LLVM 21 dropped the legacy pass manager from `opt` together with
        the individual Polly pass flags (`-polly-canonicalize`,
        `-polly-codegen`, ...).  Since then Polly is a single parametrised
        pass taking an ordered list of phases:
        `-passes=polly-custom<prepare;detect;...>`.

        Returns `(new_pass_manager, load_flags)`.  Polly may already be
        linked into `opt`, in which case nothing has to be loaded.  The
        probes are unambiguous: `polly-custom` only exists from LLVM 21
        on, `-polly-canonicalize` only up to LLVM 20, so no `opt` accepts
        both.  They are ordered newest first only to spend fewer probes
        on a current toolchain.

        """
        new_probe = ["-passes=polly-custom<detect>"]
        legacy_probe = ["-polly-canonicalize"]
        candidates = [
            (True, ["-load-pass-plugin=LLVMPolly.so"], new_probe),
            (True, [], new_probe),
            (False, ["-load=LLVMPolly.so"], legacy_probe),
            (False, [], legacy_probe),
        ]
        for new_pass_manager, load, probe in candidates:
            # An empty file parses as an empty module, so this only exercises
            # `opt`s command line handling.
            cmd = ["opt", *load, *probe, "/dev/null", "-o=/dev/null"]
            if subprocess.run(cmd, capture_output=True).returncode == 0:
                return new_pass_manager, load
        raise ValueError(
            "Could not find a working Polly in `opt`. Is LLVMPolly.so "
            "installed and on the library search path?"
        )

    def __init__(self, compiler: str = "clang"):
        super().__init__()
        self.compiler = str(compiler)
        self.new_pm, self.polly_load = self._detect_opt()

    def __getstate__(self):
        state = super().__getstate__()
        state["compiler"] = self.compiler
        # We only get pickled to be distributed over a cluster, which has the
        # same `opt` everywhere, so carry the detection result along instead of
        # probing again on the other side.
        state["new_pm"] = self.new_pm
        state["polly_load"] = self.polly_load
        return state

    def __setstate__(self, state):
        self.compiler = state["compiler"]
        self.new_pm = state["new_pm"]
        self.polly_load = state["polly_load"]
        super().__setstate__(state)

    def __copy__(self):
        cls = self.__class__
        return cls(self.compiler)

    def _run(self, cmd: list[str], description: str):
        """cmd is command list, description is verb-ing"""
        self.logger.debug(f"Running: {' '.join(cmd)}")
        proc = subprocess.run(cmd, capture_output=True)
        self.logger.debug(f"stdout: {proc.stdout.decode()}")
        self.logger.debug(f"stderr: {proc.stderr.decode()}")
        if proc.returncode != 0:
            msg = [
                f"Something went wrong while [{description}]",
                "cmd: " + " ".join(cmd),
                f"returncode: {proc.returncode}",
                "stdout:",
                f"{proc.stdout.decode()}",
                "stderr",
                f"{proc.stderr.decode()}",
            ]
            raise ValueError("\n".join(msg))
        return proc

    def _polly_cmd(
        self,
        input_path: str,
        output_path: str,
        passes: list[str],
        phases: list[str],
        flags: list[str] = [],
    ) -> list[str]:
        """Assemble an `opt` command line running Polly on `input_path`.

        Args:

            passes: pass flags for the legacy pass manager, which runs
                them in the order they appear on the command line.

            phases: the phases of the new pass manager's `polly` pass
                doing the same thing. They must be listed in the order
                of `polly::PassPhase`.

            flags: options (as opposed to passes) understood by both.

        """
        cmd = [
            "opt",
            *self.polly_load,
            f"-polly-import-jscop-dir={self.tmpdir}",
            "-aa-pipeline=basic-aa",
            "-polly-use-llvm-names",  # removed 1/3
        ]
        if self.new_pm:
            cmd += [f"-passes=polly-custom<{';'.join(phases)}>"]
            cmd += flags + [input_path, f"-o={output_path}"]
        else:
            cmd += [input_path, *passes, *flags, f"-o={output_path}"]
        cmd += ["-polly-process-unprofitable"]  # removed 2/3
        if not self.new_pm:
            # moved between _import_jscop() and _polly_options() 3/3
            cmd += ["-polly-codegen"]
        return cmd

    def _source_is_bitcode(self) -> bool:
        return self.source.suffix == ".bc"

    def _compile_to_O0_bc(self, options: list[str]) -> Path:
        compile_O0_bc = self.tmpdir / self.source.with_suffix(".O0.bc").name
        compiler_opts = self._compiler_options()
        # *options befor *compiler_opts is IMPORTANT!
        compile_cmd = [self.compiler, *options, *compiler_opts, "-c", "-emit-llvm"]
        compile_cmd += [str(self.source), "-o", str(compile_O0_bc)]
        self._run(compile_cmd, "compiling with O0")
        return compile_O0_bc

    def _get_pre_polly_bc(self, options: list[str]) -> Path:
        pre_polly_bc = self.tmpdir / self.source.with_suffix(".pre_polly.bc").name
        if pre_polly_bc.exists():
            return pre_polly_bc
        if self._source_is_bitcode():
            unoptimised_bc = self.source
        else:
            unoptimised_bc = self._compile_to_O0_bc(options)
        if self.new_pm:
            # `-polly-canonicalize` did two things which are now split: the
            # LLVM canonicalisation below (a transcription of Polly's
            # buildCanonicalicationPassesForNPM()) and Polly's own
            # CodePreparation, which became the `prepare` phase of the
            # `polly` pass.
            opt_cmd = [
                "opt",
                "-passes=function(mem2reg,early-cse<memssa>,instcombine,"
                "simplifycfg,tailcallelim,simplifycfg,reassociate,"
                "loop(loop-rotate),instcombine,loop(indvars))",
            ]
        else:
            opt_cmd = ["opt", *self.polly_load, "-polly-canonicalize"]
        opt_cmd += [str(unoptimised_bc), f"-o={str(pre_polly_bc)}"]
        self._run(opt_cmd, "running pre polly opt passes")
        return pre_polly_bc

    def _export_jscops(self, options: list[str]) -> str:
        input_path = str(self._get_pre_polly_bc(options))

        cmd = self._polly_cmd(
            input_path,
            "/dev/null",
            passes=["-polly-export-jscop"],
            phases=["prepare", "detect", "scops", "export-jscop"],
        )
        proc = self._run(cmd, "exporting jscops")
        stderr = proc.stderr.decode()
        if self.new_pm:
            self._drop_jscop_arrays(self._fill_json_paths(stderr))
        return stderr

    def _drop_jscop_arrays(self, json_paths: list[Path]) -> None:
        """Remove the "arrays" key from the exported jscop files.

        Since LLVM 22 the importer runs every array size through
        `std::stoi`, which aborts on the parametric size of a VLA (e.g.
        "(zext i32 %0 to i64)"). We only ever round-trip schedules, and
        the importer skips arrays altogether when the key is missing.

        """
        for path in json_paths:
            path = self.tmpdir / path
            with path.open("r", encoding="utf-8") as f:
                jscop = json.load(f)
            if jscop.pop("arrays", None) is None:
                continue
            with path.open("w", encoding="utf-8") as f:
                json.dump(jscop, f, indent=3)

    @cython.ccall
    def _fill_json_paths(self, stderr: str) -> list[Path]:
        json_paths = []
        pat = re.compile(r".*to\s+'([^']*)'\.")
        for t in stderr.split("\n"):
            if not t:
                continue
            match = pat.search(t)
            if not match:
                lines = [
                    "Something is wrong with `opt` output. ",
                    "Please raise an issue and mention this!",
                    f"{stderr}",
                    "The line that didn't match:",
                    f"{t}",
                ]
                raise ValueError("\n".join(lines))
            file = match.group(1)
            json_paths.append(Path(file))
        return json_paths

    def _proc_jscop(self, jscop):
        domain = isl.isl_union_set_empty_ctx(self.ctx)
        sched = isl.isl_union_map_empty_ctx(self.ctx)
        read = isl.isl_union_map_empty_ctx(self.ctx)
        write = isl.isl_union_map_empty_ctx(self.ctx)
        for stmt in jscop["statements"]:
            for acc in stmt["accesses"]:
                tmp = acc["relation"].encode()
                rel = isl.isl_union_map_read_from_str(self.ctx, tmp)
                if acc["kind"] == "read":
                    read = isl.isl_union_map_union(read, rel)
                elif acc["kind"] == "write":
                    write = isl.isl_union_map_union(write, rel)
                else:
                    raise SystemError(f"Error in JSCOP file ({acc["kind"]=})")
            dmn = isl.isl_union_set_read_from_str(self.ctx, stmt["domain"].encode())
            domain = isl.isl_union_set_union(domain, dmn)
            sch = isl.isl_union_map_read_from_str(self.ctx, stmt["schedule"].encode())
            sched = isl.isl_union_map_union(sched, sch)
        self.ccscops.emplace_back(domain, sched, read, write)

    @cython.ccall
    def populate_ccscops(self, options: list[str]):
        self.logger.debug("Start populating scops")
        self.ctx = pet.isl_ctx_alloc()
        if self.ctx is cython.NULL:
            raise MemoryError()
        timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.tmpdir = Path(tempfile.mkdtemp(prefix=f"tadashi-{timestamp}-"))
        self._get_pre_polly_bc(options)
        stderr = self._export_jscops(options)
        self.json_paths = self._fill_json_paths(stderr)
        for file in self.json_paths:
            self.logger.debug(f"Start processing jscop [{file.name}]")
            with open(self.tmpdir / file) as fp:
                jscop = json.load(fp)
            self._proc_jscop(jscop)
            self.logger.debug(f"Finish processing jscop [{file.name}]")
        self.logger.debug("Finish populating scops")

    def _compiler_options(self):
        for flang in ["mpifort", "mpif90", "mpif77", "flang", "flang-new"]:
            if flang in self.compiler:
                return ["-O0"]
        for clang in ["mpic++", "mpicc", "mpiCC", "mpicxx", "clang", "clang++", "acpp"]:
            if clang in self.compiler:
                return ["-O0", "-Xclang", "-disable-O0-optnone"]
        raise ValueError(f"Unsupported compiler: {self.compiler}")

    def legal(self) -> bool:
        input_path = str(self._get_pre_polly_bc([]))
        for scop_idx, jscop_path in enumerate(self.json_paths):
            self._update_jscop(self.tmpdir / jscop_path, scop_idx)

        cmd = self._polly_cmd(
            input_path,
            "/dev/null",
            passes=["-polly-import-jscop"],
            phases=["prepare", "detect", "scops", "deps", "import-jscop"],
        )
        try:
            self._run(cmd, "checking legality")
        except ValueError as e:
            return False
        return True

    def _import_jscops(self, options: list[str]) -> Path:
        input_path = str(self._get_pre_polly_bc(options))
        post_polly_name = self.source.with_suffix(".post_polly.bc").name
        post_polly_bc = self.tmpdir / post_polly_name

        polly_cmd = self._polly_cmd(
            input_path,
            str(post_polly_bc),
            passes=["-polly-import-jscop"],
            phases=[
                "prepare",
                "detect",
                "scops",
                "deps",
                "import-jscop",
                "ast",
                "codegen",
            ],
            flags=["-disable-polly-legality", "-polly-parallel-force"],
        )
        self._run(polly_cmd, "importing jscops")
        return post_polly_bc

    def _optimise_bc(self, post_polly_bc: Path) -> Path:
        output = self.tmpdir / self.source.with_suffix(".bc").name
        opt_cmd = [
            "opt",
            "-O3",  # this should be a sanitized version of `*options`
            str(post_polly_bc),
            f"-o={str(output)}",
        ]
        self._run(opt_cmd, "running opt after jscops import")
        return output

    @cython.ccall
    def generate_code(
        self, input_path: str, output_path: Path, options: list[str]
    ) -> Path:
        for scop_idx, jscop_path in enumerate(self.json_paths):
            jscop_path = self.tmpdir / jscop_path
            backup_path = jscop_path.with_suffix(jscop_path.suffix + ".bak")
            shutil.copy2(jscop_path, backup_path)
            self._update_jscop(jscop_path, scop_idx)
        if self._source_is_bitcode():
            return self._emit_bc(output_path, options)
        return self._compile_to_obj(output_path, options)

    def _emit_bc(self, output_path: Path, options: list[str]) -> Path:
        shutil.copy2(self._import_jscops(options), output_path)
        return output_path

    @cython.cfunc
    def _update_jscop(self, jscop_path: Path, scop_idx: int):
        ccscop = self.ccscops[scop_idx]
        sched = isl.isl_schedule_node_get_schedule(ccscop.current_node)
        umap = isl.isl_schedule_get_map(sched)
        isl.isl_schedule_free(sched)
        with jscop_path.open("r", encoding="utf-8") as f:
            jscop = json.load(f)
        for stmt in jscop["statements"]:
            uset = isl.isl_union_set_read_from_str(self.ctx, stmt["domain"].encode())
            tmp = isl.isl_union_map_copy(umap)
            stmt_map = isl.isl_union_map_intersect_domain_union_set(tmp, uset)
            stmt["schedule"] = isl.isl_union_map_to_str(stmt_map).decode()
            isl.isl_union_map_free(stmt_map)
        with jscop_path.open("w", encoding="utf-8") as f:
            json.dump(jscop, f, indent=3)
        isl.isl_union_map_free(umap)

    def _compile_to_obj(self, output: Path, options: list[str]):
        output_path = Path(output).with_suffix(".o")
        input_path = str(self._optimise_bc(self._import_jscops(options)))
        cmd = ["llc", "-O3", "-relocation-model=pic", "--filetype=obj"]
        cmd += [input_path, f"-o={str(output_path)}"]
        self._run(cmd, "generating assembly")
        return output_path

    @cython.ccall
    def get_compiler(self) -> list[str]:
        return [self.compiler, "-O3"]

    def reset(self) -> None:
        self._export_jscops([])

    @staticmethod
    def tr_block() -> list[TrEnum]:
        return [TrEnum.SET_PARALLEL, TrEnum.SET_LOOP_OPT, TrEnum.UNROLL_AND_JAM]
