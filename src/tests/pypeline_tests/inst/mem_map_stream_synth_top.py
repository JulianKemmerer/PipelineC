"""Synthesize the stream map and resolve-timed mailbox through sky130.

Registered in synth_tests.py.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import MemoryMap
from cpu.mem_map_stream import make_mem_map_stream, mem_map_req_if_t, mem_map_resp_if_t
from riscv.tohost import make_tohost_device


@struct
class registers_t(NamedTuple):
    word: uint32_t


# Give synthesis observable design ports for each device kind.
mm = MemoryMap()
mm.add("tohost", make_tohost_device(end_at_resolve=True))
mm.add("control", ctrl_regs_t=registers_t)
mm.add("status", status_regs_t=registers_t)
mm.add("send", handshake_mm_write=uint32_t)
mm.add("recv", handshake_mm_read=uint32_t)
mem_map = mm.build()
map_stream = make_mem_map_stream(mem_map)

# Reset all registers under this top.
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def top(
    req_if: mem_map_req_if_t.fwd_t,
    resp_if: mem_map_resp_if_t.fb_t,
    mem_map_inputs: mem_map.inputs_t,
) -> map_stream.return_t:
    return map_stream(req_if, resp_if, mem_map_inputs)
