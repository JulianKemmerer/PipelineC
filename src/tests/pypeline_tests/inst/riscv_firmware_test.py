"""Build each pinned ISA test and inspect RV32I linker, loader and input contracts."""

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

# Match the library search path installed by the design driver.
ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
import pypeline
from riscv import firmware
from riscv.isa_tests import (
    INCLUDES,
    ISA_TESTS,
    P_INCLUDES,
    RISCV_TESTS_DIR,
    TRAP_ISA_TESTS,
)
from riscv.firmware import find_gcc
from cpu.mem_map import AddressMap


def isa_image(name):
    return firmware.build(
        sources=[RISCV_TESTS_DIR / "isa" / (name + ".S")],
        layout=AddressMap(imem_size=4096, dmem_size=1024),
        includes=INCLUDES,
        bootstrap=False,
    )


def test_all_integer_tests_fit():
    start = time.perf_counter()
    assert len(ISA_TESTS) == 40
    for name in ISA_TESTS:
        fw = isa_image(name)
        assert len(fw.imem_init) == 1024 and fw.imem_init[0]
        assert len(fw.dmem_init) == 256
    print(
        f"Mean firmware build and load: {(time.perf_counter() - start) / len(ISA_TESTS):.4f} s"
    )


def test_physical_environment_tests_fit():
    layout = AddressMap(imem_size=8192, dmem_size=1024)
    assert len(TRAP_ISA_TESTS) == 12
    for name in ISA_TESTS + TRAP_ISA_TESTS:
        fw = firmware.build(
            sources=[RISCV_TESTS_DIR / "isa" / (name + ".S")],
            layout=layout,
            includes=P_INCLUDES,
            bootstrap=False,
            with_traps=True,
        )
        assert len(fw.imem_init) == layout.imem_size // 4 and fw.imem_init[0]
        assert len(fw.dmem_init) == layout.dmem_size // 4


def test_physical_environment_mailbox_has_its_own_segment():
    with tempfile.TemporaryDirectory() as tmp:
        layout = AddressMap(imem_base=0x4000, imem_size=4096, tohost=0x80000040)
        with mock.patch.object(firmware, "_image", wraps=firmware._image) as image:
            firmware.build(
                sources=[RISCV_TESTS_DIR / "isa/rv32ui/add.S"],
                layout=layout,
                includes=P_INCLUDES,
                bootstrap=False,
                with_traps=True,
            )
        elf = Path(tmp) / "fw.elf"
        elf.write_bytes(image.call_args.kwargs["data"])
        gcc = find_gcc(explicit=os.environ.get("RISCV_GCC"))
        nm = subprocess.check_output([gcc, "-print-prog-name=nm"], text=True).strip()
        readelf = subprocess.check_output(
            [gcc, "-print-prog-name=readelf"], text=True
        ).strip()
        symbols = subprocess.check_output([nm, elf], text=True)
        assert re.search(rf"^{layout.tohost:08x} \S tohost$", symbols, re.M), symbols
        elf_layout = subprocess.check_output([readelf, "-lSW", elf], text=True)
        assert re.search(rf"\.tohost\s+NOBITS\s+{layout.tohost:08x}\b", elf_layout)
        mailbox = [
            row.split()
            for row in elf_layout.splitlines()
            if row.split()[:1] == ["LOAD"] and int(row.split()[2], 16) == layout.tohost
        ]
        assert len(mailbox) == 1 and int(mailbox[0][4], 16) == 0, elf_layout


def test_physical_environment_requires_aligned_tohost():
    with TestCase().assertRaisesRegex(
        RuntimeError, "p environment's 64-byte alignment"
    ):
        firmware.build(
            sources=[RISCV_TESTS_DIR / "isa/rv32ui/add.S"],
            layout=AddressMap(imem_size=4096, tohost=0x80000004),
            includes=P_INCLUDES,
            bootstrap=False,
            with_traps=True,
        )


def test_trap_flags_in_exported_recipe():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "main.c"
        source.write_text("int main(void) {return 0;}\n")
        for with_traps in (False, True):
            firmware.build(
                sources=[source],
                layout=AddressMap(),
                project_dir=root,
                with_traps=with_traps,
            )
            recipe = (root / "Makefile").read_text()
            assert ("-march=rv32i_zicsr" in recipe) == with_traps
            assert ("-DWITH_TRAPS=1" in recipe) == with_traps
            assert ("-march=rv32i " in recipe) == (not with_traps)


def test_trap_flags_in_earlier_source_dependency_scan():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        part, main, header = (root / name for name in ("part.c", "main.c", "traps.h"))
        header.write_text("#define TRAP_VALUE 1\n")
        part.write_text(
            '#ifdef WITH_TRAPS\n#include "traps.h"\n#else\n#define TRAP_VALUE 0\n'
            "#endif\nint part(void) {return TRAP_VALUE;}\n"
        )
        main.write_text("int part(void); int main(void) {return part();}\n")
        for with_traps in (False, True):
            with mock.patch.dict(pypeline._declared_files, clear=True):
                firmware.build(
                    sources=[part, main], layout=AddressMap(), with_traps=with_traps
                )
                assert (str(header) in pypeline.DECLARED_FILES()) == with_traps


def test_two_imports_produce_identical_words():
    assert isa_image("rv32ui/lw") == isa_image("rv32ui/lw")


def test_declared_dependencies_are_external_inputs():
    gcc = find_gcc(explicit=os.environ.get("RISCV_GCC"))
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
        pypeline._declared_files, clear=True
    ):
        source = Path(tmp) / "driver's program.c"
        header = Path(tmp) / "my header.h"
        header.write_text("#include <stdint.h>\n")
        source.write_text('#include "my header.h"\nint main(void) {return 0;}\n')
        firmware.build(
            sources=[source], layout=AddressMap(imem_size=1024, dmem_size=128)
        )
        # Ask the preprocessor independently for transitive toolchain headers.
        rule = subprocess.check_output(
            [gcc, "-march=rv32i", "-mabi=ilp32", "-M", "-x", "c", "-"],
            input="#include <stdint.h>\n",
            text=True,
        )
        system = set(rule.replace("\\\n", " ").split(":", 1)[1].split())
        assert system and set(pypeline.DECLARED_FILES()) == system | {
            str(source),
            str(header),
        }


def test_each_translation_unit_declares_its_headers():
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
        pypeline._declared_files, clear=True
    ):
        root = Path(tmp)
        sources = [root / name for name in ("part.c", "main.c")]
        header = root / "part.h"
        header.write_text("#define VALUE 0\n")
        sources[0].write_text('#include "part.h"\nint part(void) {return VALUE;}\n')
        sources[1].write_text("int part(void); int main(void) {return part();}\n")
        firmware.build(sources=sources, layout=AddressMap(imem_size=256, dmem_size=128))
        assert set(pypeline.DECLARED_FILES()) == {
            str(path) for path in sources + [header]
        }


def test_linker_symbols_and_dmem_sections():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "main.c"
        source.write_text(
            "const unsigned table = 0x89abcdef; volatile unsigned counter;\n"
            "int main(void) {return counter;}\n"
        )
        gcc = Path(find_gcc(explicit=os.environ.get("RISCV_GCC")))
        nm = subprocess.check_output(
            [str(gcc), "-print-prog-name=nm"], text=True
        ).strip()
        build_image = firmware._image
        symbols = {}

        def inspect(data, windows, symbol):
            path = Path(tmp) / "image.elf"
            path.write_bytes(data)
            for line in subprocess.check_output(
                [nm, str(path)], text=True
            ).splitlines():
                value, _, name = line.split()
                symbols[name] = int(value, 16)
            return build_image(data, windows, symbol)

        layout = AddressMap(
            imem_size=1024,
            dmem_size=128,
            imem_base=0x4000,
            dmem_base=0x100,
            mmio_base=0x8000,
            tohost=0x8010,
        )
        with mock.patch.object(firmware, "_image", inspect):
            fw = firmware.build(sources=(source,), layout=layout)
        assert (
            symbols["_bootstrap"] == layout.imem_base
            and symbols["__stacktop"] == layout.dmem_base + 128
        )
        assert symbols["tohost"] == layout.tohost and "__global_pointer$" not in symbols
        assert symbols["__bss_start"] <= symbols["counter"] < symbols["_end"]
        assert fw.dmem_init[(symbols["counter"] - layout.dmem_base) // 4] == 0
        assert fw.dmem_init[(symbols["table"] - layout.dmem_base) // 4] == 0x89ABCDEF


def test_invalid_address_maps_rejected():
    for fields in (
        dict(imem_base=2),
        dict(imem_size=0),
        dict(dmem_size=6),
        dict(mmio_size=4),
        dict(mmio_base=0xfffffffc, mmio_size=8, tohost=0xfffffffc),
        dict(mmio_base=0x1000, mmio_size=16, tohost=0x100c),
        dict(dmem_base=12),
        dict(dmem_base=0x7FFFFFFC),
        dict(tohost=0xFFFFFFFC),
        dict(tohost=0x80000002),
        dict(tohost=0x40000000),
    ):
        with TestCase().assertRaises(ValueError):
            AddressMap(**fields)


def test_entry_must_be_reset_vector():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "start.S"
        source.write_text(
            ".section .text.init\n.word 0\n.globl _start\n_start: j _start\n"
        )
        with TestCase().assertRaisesRegex(ValueError, "entry _start at 0x00000004"):
            firmware.build(
                sources=[source],
                layout=AddressMap(imem_size=128, dmem_size=128),
                bootstrap=False,
            )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
