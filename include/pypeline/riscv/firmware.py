"""Build RV32I firmware during design import and supply initialized RAM words.

`build` compiles C or assembly with a bare-metal RISC-V GCC while the design
file is imported, and `load` reads a prebuilt ELF. Both return a `Firmware`:
the initial words of the core's instruction and data RAMs. `build` also writes
the project it compiled (sources, generated headers, linker script and
Makefile) into the build output's software/ folder, so the firmware can be
rebuilt and disassembled outside Pypeline.

The PipelineC firmware recipe credits MicroRV32's basic-c linker and Makefile:
https://github.com/agra-uni-bremen/microrv32/tree/master/microrv32/sw/basic-c
"""

import os
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

# Upstream bare-metal compiler and the conventional local install.
GCC = "riscv32-unknown-elf-gcc"
# Installation used when the cross compiler is absent from PATH.
FALLBACK = Path("/opt/riscv/bin") / GCC
# ELF e_machine value for RISC-V.
EM_RISCV = 243


def find_gcc(explicit=""):
    """Resolve RISCV_GCC, or search PATH then the default installation."""
    for candidate in (explicit, GCC, str(FALLBACK)):
        path = candidate and shutil.which(candidate)
        if path:
            return str(Path(path).absolute())
    return None


def load_elf(data, windows, e_machine):
    """Return (entry address, lists of uint32 words) in the given window order."""
    # The 52-byte ELF32 file header starts with the magic number, then class 1
    # (32-bit) and data encoding 1 (little-endian).
    if len(data) < 52 or data[:6] != b"\x7fELF\x01\x01":
        raise ValueError("expected a 32-bit little-endian ELF")
    # At offset 18 the header holds e_machine, e_version, e_entry and e_phoff
    # (where the program headers start); at offset 42, the size and number of
    # program headers. Only program headers describe the bytes loaded at
    # runtime; section headers are not read.
    machine, _, entry, phoff = struct.unpack_from("<HIII", buffer=data, offset=18)
    phentsize, phnum = struct.unpack_from("<HH", buffer=data, offset=42)
    if machine != e_machine:
        raise ValueError(f"ELF e_machine {machine}, expected {e_machine}")
    if phnum and (phentsize < 32 or phoff + phnum * phentsize > len(data)):
        raise ValueError("invalid ELF program header table")
    # One zero-filled byte image per memory window.
    memories = []
    for base, size in windows:
        if size < 0 or size % 4:
            raise ValueError(f"window at {base:#x} needs a whole number of words")
        memories.append((base, bytearray(size)))
    for index in range(phnum):
        # A program header's first six words: p_type, p_offset (file position),
        # p_vaddr (load address), p_paddr, p_filesz and p_memsz.
        kind, offset, addr, _, filesz, memsz = struct.unpack_from(
            "<6I", buffer=data, offset=phoff + index * phentsize
        )
        if kind != 1:  # only PT_LOAD segments are loaded
            continue
        segment = f"segment {index} at 0x{addr:08x}, {memsz} bytes"
        if filesz > memsz or (filesz and offset + filesz > len(data)):
            raise ValueError(f"{segment}: invalid file extent ({filesz} bytes)")
        if not memsz:
            continue
        # A loadable segment must fit entirely in one physical RAM. The
        # bytes beyond its on-disk extent represent zero-initialized storage.
        for base, memory in memories:
            end = base + len(memory)
            if addr < end and addr + memsz > base:
                if addr < base or addr + memsz > end:
                    raise ValueError(f"{segment} overflows window at {base:#x}")
                start = addr - base
                memory[start : start + filesz] = data[offset : offset + filesz]
                memory[start + filesz : start + memsz] = bytes(memsz - filesz)
                break
        else:
            if filesz:  # A disjoint NOLOAD segment such as .tohost has no image.
                raise ValueError(f"{segment} lies outside the memory windows")
    # The RAMs hold little-endian 32-bit words.
    return entry, [
        list(struct.unpack(f"<{len(mem) // 4}I", mem)) for _, mem in memories
    ]


class Firmware(NamedTuple):
    imem_init: list  # instruction RAM words, IMEM_SIZE / 4 of them
    dmem_init: list  # data RAM words, DMEM_SIZE / 4 of them


def elf_image(data, windows, symbol):
    # PT_LOAD virtual addresses determine word offsets in the two RAM images.
    # The core starts at the IMEM base, so the ELF's entry point must be there.
    entry, words = load_elf(data, windows, e_machine=EM_RISCV)
    reset_vector = windows[0][0]
    if entry != reset_vector:
        raise ValueError(
            f"entry {symbol} at {entry:#010x} must equal reset vector {reset_vector:#010x}"
        )
    return Firmware(imem_init=words[0], dmem_init=words[1])


def load(path, layout):
    """Return the RAM images of a prebuilt ELF.

    The ELF is a build input: changing it makes the next build run again.
    """
    from pypeline import depends_on

    return elf_image(
        data=depends_on(Path(path)).read_bytes(),
        windows=layout.memory_windows(),
        symbol="(_bootstrap or _start)",
    )


def linker_script(entry, layout):
    # Explicit load segments keep ELF headers and page padding outside RAM,
    # including when a relocated window starts in the middle of a page.
    # Code goes in IMEM. Loads use the data port, so even read-only C objects
    # (.rodata) belong in DMEM with .data. .bss is zeroed by the startup code
    # rather than stored in the image. The upstream environment's mailbox has
    # its own segment outside DMEM. The stack starts at the end of DMEM.
    # A program can put one word in .imem_end to test fetches at IMEM's last
    # word. A larger section overflows IMEM and ld stops. ld discards the empty
    # section when a program leaves it unused, preserving that program's image.
    return f"""OUTPUT_ARCH("riscv")
ENTRY({entry})
PHDRS
{{
  code PT_LOAD FLAGS(5);
  data PT_LOAD FLAGS(6);
  mailbox PT_LOAD FLAGS(6);
}}
MEMORY
{{
  imem (rx) : ORIGIN = 0x{layout.imem_base:08x}, LENGTH = {layout.imem_size}
  dmem (rw) : ORIGIN = 0x{layout.dmem_base:08x}, LENGTH = {layout.dmem_size}
}}
SECTIONS
{{
  .text : {{ KEEP(*(.text.init)) *(.text .text.*) }} > imem :code
  .imem_end 0x{layout.imem_last - 3:08x} : {{ KEEP(*(.imem_end)) }} > imem :code
  .rodata : {{ *(.rodata .rodata.*) *(.srodata .srodata.*) }} > dmem :data
  .data : {{ *(.data .data.*) *(.sdata .sdata.*) }} > dmem :data
  .bss (NOLOAD) : ALIGN(4) {{
    __bss_start = .;
    *(.sbss .sbss.*) *(.bss .bss.*) *(COMMON)
    . = ALIGN(4);
    _end = .;
  }} > dmem :data
  .tohost 0x{layout.tohost:08x} (NOLOAD) : {{ *(.tohost) }} :mailbox
  PROVIDE(tohost = 0x{layout.tohost:08x});
  ASSERT(tohost == 0x{layout.tohost:08x}, "TOHOST must satisfy the p environment's 64-byte alignment")
  __stacktop = ORIGIN(dmem) + LENGTH(dmem);
}}
"""


# Startup shared by import-time compilation and stand-alone firmware projects.
BOOTSTRAP = """\
.section .text.init
.globl _bootstrap
_bootstrap:
    # The stack grows down from the end of DMEM.
    la sp, __stacktop
    # A reset preserves RAM. Clear .bss on every entry.
    la t0, __bss_start
    la t1, _end
1:  bgeu t0, t1, 2f
    sw zero, 0(t0)
    addi t0, t0, 4
    j 1b
    # Call C with an initialized stack and zero-initialized globals.
2:  call main
    # Report main's return value using the riscv-tests exit convention.
    slli a0, a0, 1
    ori a0, a0, 1
    sw a0, tohost, t5
    # Remain here if the device leaves the CPU running.
3:  j 3b
"""


def makefile_text(gcc, commands):
    # The exported project's Makefile: `all` runs the same compile, archive and
    # link commands as the import-time build, and the dump-* targets
    # disassemble or describe fw.elf with the toolchain's objdump and readelf.
    # Recipe arguments pass through both make's dollar expansion and the shell.
    def recipe(argv):
        return shlex.join(argv).replace("$", "$$")

    # Use the compiler driver's own binutils, including with a renamed gcc.
    compiler = Path(gcc).name.replace("$", "$$").replace("#", "\\#")
    gcc_recipe = '"$(RISCV_GCC)"'
    lines = [
        f"RISCV_GCC ?= {compiler}",
        "",
        ".PHONY: all dump-code dump-elf dump-comment",
        "",
        "all:",
    ]
    for tool, args in commands:
        if tool == "ar":
            # Ask gcc for its archiver, resolve bare names (e.g. Nix gcc-wrapper
            # returning "ar") via target-prefixed ar or PATH, and fail loudly if missing.
            lookup = gcc_recipe + " -print-prog-name=ar"
            lines.extend(
                [
                    '\tar="$$(' + lookup + ')" && \\',
                    '\tcase "$$ar" in /*) ;; */*) ar="./$$ar";; *) '
                    'pref="$$(basename -- ' + gcc_recipe + " | sed 's/gcc$$/ar/')\"; "
                    'dir="$$(dirname -- ' + gcc_recipe + ')"; '
                    'if [ "$$pref" != "$$(basename -- '
                    + gcc_recipe
                    + ')" ] && [ -x "$$dir/$$pref" ]; then ar="$$dir/$$pref"; '
                    'elif [ "$$pref" != "$$(basename -- '
                    + gcc_recipe
                    + ')" ] && command -v "$$pref" >/dev/null 2>&1; then ar="$$(command -v "$$pref")"; '
                    'elif command -v "$$ar" >/dev/null 2>&1; then ar="$$(command -v "$$ar")"; '
                    'else ar="./$$ar"; fi;; esac && \\',
                    '\ttest -f "$$ar" && \\',
                    '\trm -f libdevices.a && "$$ar" '
                    + recipe(args)
                    + ' || { echo "firmware archiver failed: $$ar" >&2; exit 1; }',
                ]
            )
        else:
            lines.append("\t" + gcc_recipe + " " + recipe(args))
    for target, tool, flags in (
        ("dump-code", "objdump", ["-d", "-Mnumeric,no-aliases"]),
        ("dump-elf", "readelf", ["-a"]),
        ("dump-comment", "objdump", ["-s", "--section", ".comment"]),
    ):
        lookup = gcc_recipe + " -print-prog-name=" + tool
        lines.extend(
            [
                "",
                target + ": all",
                '\t"$$(' + lookup + ')" ' + recipe(flags + ["fw.elf"]),
            ]
        )
    return "\n".join(lines) + "\n"


def gcc_dependencies(gcc, flags, sources, directory):
    # Ask gcc for each source's headers (-M prints a make rule for a dummy
    # target named "input"), and return the sources and every header outside
    # the temporary project directory. The build copies them, except the
    # toolchain's own headers, into the project and declares them all as
    # build inputs.
    inputs = set(sources)
    for source in sources:
        proc = subprocess.run(
            [gcc, *flags, "-M", "-MT", "input", str(source)],
            cwd=directory,
            capture_output=True,
            text=True,
        )
        if proc.returncode:
            raise RuntimeError(f"firmware dependency scan failed:\n{proc.stderr}")
        rule = proc.stdout.replace("\\\n", " ").split(":", 1)[1]
        # Make prerequisites escape whitespace, # and backslashes and double
        # dollar signs. Quotes are ordinary characters in filenames.
        for token in re.findall(r"(?:\\[ \t#\\]|[^ \t\n])+", rule):
            name = re.sub(r"\\([ \t#\\])", r"\1", token).replace("$$", "$")
            path = Path(os.path.abspath(directory / name))
            if directory not in path.parents:
                inputs.add(path)
    return inputs


def build(
    sources,
    layout,
    includes=(),
    defines=(),
    bootstrap=True,
    with_traps=False,
    mem_map=None,
    name="firmware",
):
    """Compile and link firmware for `layout`, and return its RAM images.

    `sources` are C or assembly files. `includes` are header directories.
    `defines` are C preprocessor definitions ("NAME" or "NAME=VALUE") for the
    dependency scan and the build. `bootstrap` adds the C startup, which runs
    main and stores its return value to `tohost`, and links only the code and
    data that main reaches; ISA tests bring their own `_start` and link
    whole. `with_traps` enables Zicsr and defines WITH_TRAPS=1 for the
    sources. `mem_map` adds its generated mem_map.h and its devices' C
    sources. `name` is the project's directory under the output's software/
    folder.
    """
    # Keep tool discovery and ELF inspection usable by the software-only
    # test runner. Only a design build registers HDL parameters and inputs.
    from pypeline import depends_on, param, software_file

    compiler = param(
        name="RISCV_GCC",
        default="",
        env="RISCV_GCC",
        help="RISC-V bare-metal gcc executable",
    )
    gcc = find_gcc(compiler)
    if not gcc:
        raise RuntimeError(
            f"set RISCV_GCC to an executable or install {GCC} on PATH or at {FALLBACK}"
        )
    sources = [Path(os.path.abspath(source)) for source in sources]
    if not sources:
        raise ValueError("firmware build needs at least one source")
    includes = [Path(os.path.abspath(include)) for include in includes]
    entry = "_bootstrap" if bootstrap else "_start"
    # Code generation flags are shared by the build, its dependency scan and
    # the exported project. One section per function and object lets a C
    # program's link drop what it never references (see link_flags).
    arch_flags = ["-march=rv32i"]
    if with_traps:
        arch_flags = ["-march=rv32i_zicsr", "-DWITH_TRAPS=1"]
    cflags = (
        arch_flags
        + ["-mabi=ilp32", "-O2", "-ffunction-sections", "-fdata-sections"]
        + [f"-D{define}" for define in defines]
    )

    # A C program, started by the bootstrap, links only the sections its
    # entry point reaches, so the unused functions and constants of a device
    # library stay out of IMEM and DMEM. A program with its own _start (the
    # ISA tests) links whole: the riscv-tests signature region holds data the
    # code never names, which a test harness reads by symbol.
    link_flags = ["-nostdlib", "-nostartfiles"]
    if bootstrap:
        link_flags.append("-Wl,--gc-sections")

    # Files written into the project rather than copied from sources.
    generated = {
        "link.ld": linker_script(entry, layout).encode("utf-8"),
    }
    # The memory map's device sources go into libdevices.a.
    library_sources = []
    if mem_map is not None:
        if mem_map.layout != layout:
            raise ValueError("firmware and memory map must use the same AddressMap")
        generated["mem_map.h"] = mem_map.c_header().encode("utf-8")
        library_sources = list(mem_map.c_sources)
        includes.extend(mem_map.c_includes)
    with tempfile.TemporaryDirectory() as tmp:
        # Scan from a temporary project holding the generated files, so a
        # source's #include "mem_map.h" finds them.
        directory = Path(tmp)
        for relative, data in generated.items():
            (directory / relative).write_bytes(data)
        all_sources = sources + library_sources
        inputs = gcc_dependencies(
            gcc,
            cflags + ["-I."] + ["-I" + str(inc) for inc in includes],
            all_sources,
            directory,
        )
        # Copy every source and header except the toolchain's own into src/,
        # keeping their paths relative to their common ancestor directory, so
        # the project builds anywhere with relative paths.
        toolchain = Path(gcc).resolve().parent.parent
        copied = set(all_sources) | {p for p in inputs if toolchain not in p.parents}
        ancestor = Path(os.path.commonpath([p.parent for p in copied] + includes))

        def mirror(path):
            return Path("src") / path.relative_to(ancestor)

        files = {
            **generated,
            **{mirror(path).as_posix(): path.read_bytes() for path in sorted(copied)},
        }
        compile_flags = (
            cflags + ["-I."] + ["-I" + mirror(inc).as_posix() for inc in includes]
        )
        # The commands below compile each translation unit to an object, archive
        # the device objects, and link. The Makefile repeats the same commands.
        translation_units = [mirror(source).as_posix() for source in sources]
        if bootstrap:
            files["bootstrap.S"] = BOOTSTRAP.encode("utf-8")
            translation_units.insert(0, "bootstrap.S")
        # Named objects keep assembly FILE symbols reproducible. Linking source
        # files directly lets GCC give those objects random temporary names.
        objects = [f"obj{i}.o" for i in range(len(translation_units))]
        commands = [
            ("gcc", compile_flags + ["-c", source, "-o", obj])
            for source, obj in zip(translation_units, objects)
        ]
        executables = {"gcc": gcc}
        if library_sources:
            # gcc names its own target archiver; check it exists before use.
            lookup = subprocess.run(
                [gcc, "-print-prog-name=ar"],
                cwd=directory,
                capture_output=True,
                text=True,
            )
            ar_name = lookup.stdout.strip()
            ar = None
            if not lookup.returncode and ar_name:
                candidate = directory / ar_name
                if candidate.is_file():
                    ar = candidate
                elif os.sep not in ar_name and "/" not in ar_name:
                    gcc_path = Path(gcc)
                    if gcc_path.name.endswith("gcc"):
                        prefixed = gcc_path.name[:-3] + "ar"
                        sibling = gcc_path.parent / prefixed
                        if sibling.is_file():
                            ar = sibling
                        else:
                            found = shutil.which(prefixed)
                            if found:
                                ar = Path(found)
                    if ar is None:
                        found = shutil.which(ar_name)
                        if found:
                            ar = Path(found)
            if ar is None:
                raise RuntimeError(
                    f"cannot find archiver from {gcc} -print-prog-name=ar: "
                    f"{ar_name!r}\n{lookup.stderr}"
                )
            executables["ar"] = str(ar)
            library_objects = [f"lib{i}.o" for i in range(len(library_sources))]
            commands.extend(
                ("gcc", compile_flags + ["-c", mirror(source).as_posix(), "-o", obj])
                for source, obj in zip(library_sources, library_objects)
            )
            commands.append(("ar", ["rcs", "libdevices.a"] + library_objects))
            objects.append("libdevices.a")
        commands.append(
            (
                "gcc",
                cflags
                + link_flags
                + ["-T", "link.ld"]
                + objects
                + ["-lgcc", "-o", "fw.elf"],
            )
        )
        # Write the whole project, then run its commands in it.
        files["Makefile"] = makefile_text(gcc, commands).encode("utf-8")
        for relative, data in files.items():
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for tool, args in commands:
            proc = subprocess.run(
                [executables[tool], *args],
                cwd=directory,
                capture_output=True,
                text=True,
            )
            if proc.returncode:
                raise RuntimeError(f"firmware {tool} failed:\n{proc.stderr}")
        if library_sources:
            files["libdevices.a"] = (directory / "libdevices.a").read_bytes()
        files["fw.elf"] = (directory / "fw.elf").read_bytes()
        image = elf_image(
            data=files["fw.elf"], windows=layout.memory_windows(), symbol=entry
        )

    # An edit to any source or header makes the next build compile again.
    for path in sorted(inputs):
        depends_on(path)
    # Export the project to the output's software/<name>/ folder. Check the
    # recipe first, since two projects by the same name will usually differ in
    # inputs, configuration or toolchain.
    for relative, data in sorted(files.items()):
        software_file(f"{name}/{relative}", data)
    return image
