# pyright: reportInvalidTypeForm=none
"""Observable RAM fixture; -D parameters set the backend/constraint matrix."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
from pypeline import MAIN, _exec_generated_func, make_array_t, param, make_uint_t
from ram import make_auto_pipeline_ram


SIZE = param("AUTO_PIPELINE_RAM_SIZE", 4096)
WIDTH = param("AUTO_PIPELINE_RAM_WIDTH", 32)
ram = make_auto_pipeline_ram(
    make_uint_t(WIDTH),
    SIZE,
    ports=param("AUTO_PIPELINE_RAM_PORTS", ("w", "r")),
    latency=param("AUTO_PIPELINE_RAM_LATENCY", type=int),
    start_latency=param("AUTO_PIPELINE_RAM_START", type=int),
    max_latency=param("AUTO_PIPELINE_RAM_MAX", type=int),
    byte_write_enables=param("AUTO_PIPELINE_RAM_BYTES", False),
    # Dense, irregular contents keep ROM synthesis observable across all bits.
    init=[
        ((i * 1103515245 + 12345) ^ (i * i * 2654435761)) & ((1 << WIDTH) - 1)
        for i in range(SIZE)
    ],
)
goal = param("AUTO_PIPELINE_RAM_MHZ", 80.0)
parameters = []
call_arguments = []
namespace = {"MAIN": MAIN, "RAM": ram, "OUT_T": ram.return_t, "GOAL": goal}
for index, port_name in enumerate(ram.port_names):
    port = getattr(ram, port_name)
    input_t = make_array_t(port.in_t, port.count) if port.count > 1 else port.in_t
    parameters.append(f"{port_name}: P{index}_IN_T")
    call_arguments.append(f"{port_name}={port_name}")
    namespace[f"P{index}_IN_T"] = input_t
source = (
    "@MAIN(GOAL)\n"
    f"def auto_pipeline_ram_design({', '.join(parameters)}) -> OUT_T:\n"
    f"    return RAM({', '.join(call_arguments)})\n"
)
auto_pipeline_ram_design = _exec_generated_func(
    "auto_pipeline_ram_design", source, namespace, folder="ram_test"
)
