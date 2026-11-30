"""Compare copied Makefile projects to the embedded images, then boot them."""

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

from built_hardware_sim_test import pypelinec

# The plain Python runner loads the same firmware library as the hardware top.
ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
from riscv import firmware
from cpu.mem_map import AddressMap


def rebuild_project(root):
    exported = root / "import/software/firmware"
    copied = Path(shutil.copytree(exported, root / "copied"))
    rebuilt = copied / "fw.elf"
    rebuilt.unlink()
    (copied / "libdevices.a").unlink(missing_ok=True)
    gcc = firmware.find_gcc(os.environ.get("RISCV_GCC"))
    subprocess.run(["make", f"RISCV_GCC={gcc}"], cwd=copied, check=True)
    return rebuilt


def check_project(root, layout, *defines):
    example = ROOT / "examples/pypeline/riscv/top.py"
    memory = (
        "-D",
        f"IMEM_SIZE={layout.imem_size}",
        "-D",
        f"DMEM_SIZE={layout.dmem_size}",
    )
    pypelinec(
        example, root / "import", "--sim", "--comb", "--run", "1", *memory, *defines
    )
    exported = root / "import/software/firmware"
    embedded = firmware.load(path=exported / "fw.elf", layout=layout)
    rebuilt = rebuild_project(root)
    assert firmware.load(path=rebuilt, layout=layout) == embedded
    log = pypelinec(
        example,
        root / "boot",
        "--sim",
        "--comb",
        "--run",
        "all",
        *memory,
        "-D",
        f"FIRMWARE={rebuilt}",
    )
    assert "TOHOST code=1 return_value=0" in log


def check_library_project(root):
    root.mkdir()
    (root / "main.c").write_text(
        "int device_value(void); int main(void) {return device_value();}\n"
    )
    (root / "device.c").write_text("int device_value(void) {return 0;}\n")
    design = root / "device_project.py"
    design.write_text(
        """from pathlib import Path
from cpu.mem_map import MemoryMap
from pypeline import MAIN, uint1_t
from riscv import firmware

mm = MemoryMap()
mm.add_c_sources((Path(__file__).with_name("device.c"),))
firmware.build(sources=(Path(__file__).with_name("main.c"),), layout=mm.layout, mem_map=mm)

@MAIN
def top() -> uint1_t:
    return 0
"""
    )
    pypelinec(design, root / "import", "--sim", "--comb", "--run", "1")
    exported = root / "import/software/firmware/fw.elf"
    assert rebuild_project(root).read_bytes() == exported.read_bytes()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", type=Path, required=True)
    root = parser.parse_args().out_dir
    layout = AddressMap()
    check_library_project(root / "device_library")
    check_project(root / "c_demo", layout)
    check_project(
        root / "p_environment",
        replace(layout, imem_size=8192, dmem_size=1024),
        "-D",
        "ISA_TEST=rv32ui/add",
    )
