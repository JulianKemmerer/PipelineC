"""Exercise every memory-map register device in synthesis."""

from pypeline import *
from cpu.mem_map import MemoryMap
from cpu.mem_map_port import mem_map_req_t


@struct
class registers_t(NamedTuple):
    word: uint32_t


mm = MemoryMap()
mm.add("control", ctrl_regs_t=registers_t, reset=registers_t(word=7))
mm.add("status", status_regs_t=registers_t)
mm.add(
    "ctrl_status",
    ctrl_regs_t=registers_t,
    status_regs_t=registers_t,
    reset=registers_t(word=3),
)
mm.add("send", handshake_mm_write=uint32_t)
mm.add("recv", handshake_mm_read=uint32_t)
mem_map = mm.build()

rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def top(req: mem_map_req_t, inputs: mem_map.inputs_t) -> mem_map.return_t:
    return mem_map(req=req, mem_map_inputs=inputs)
