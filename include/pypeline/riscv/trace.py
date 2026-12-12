"""RISCV_TRACE lines for each finished RV32I instruction.

See pypeline_riscv_guide.md#isa-tests-and-traces.
"""

from pypeline import *

from riscv.rv32i import decoded_t, reg_write_t
from riscv.traps import trap_out_t

# Enable a tagged architectural trace in native and HDL simulation.
RISCV_TRACE = param(
    "RISCV_TRACE",
    False,
    help="Trace each finished instruction: its register write and store",
)


@hw_func
def trace_instruction(
    pc: uint32_t,
    instr: uint32_t,
    rd_write: reg_write_t,
    decoded: decoded_t,
    address: uint32_t,
    store_data: uint32_t,
):
    sim_print(
        f"pc={hex(pc)} instr={hex(instr)} "
        f"reg_write={rd_write.reg_write} rd={rd_write.rd} "
        f"data={hex(rd_write.write_data)} "
        f"mem_write={decoded.mem_write} addr={hex(address)} "
        f"store={hex(store_data)} mask={hex(decoded.mem_byte_mask)}",
        debug=True,
    )


@hw_func
def trace_trap(trap_out: trap_out_t):
    if trap_out.trap | trap_out.mret | trap_out.csr_write:
        sim_print(
            f"trap={trap_out.trap} cause={trap_out.cause} "
            f"mret={trap_out.mret} next_pc={hex(trap_out.next_pc)} "
            f"csr_write={trap_out.csr_write} csr={hex(trap_out.csr_addr)} "
            f"csr_data={hex(trap_out.csr_write_data)}",
            debug=True,
        )
