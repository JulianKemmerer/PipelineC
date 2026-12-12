"""The run report: the halt, exit code, cycle count, signature, PC and retired count.

Call from a MAIN with reset_registers="all", passing its active-high reset
and the core's halt, PC, exit code and resolved and retired instruction events.

`cycles` counts every cycle from reset release through the first halt.
`retired` counts cycles with the retired event set. The exit store and MRET
retire, and trap entries only resolve. A retired instruction also resolves.
`signature` starts at 0 and folds in `pc` on each resolved event, when `pc`
must be the resolved instruction's PC:

    sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc

a CRC-32 Galois multiple-input signature register (MISR), the LFSR signature
of built-in self-test. `pc` is the live PC while the CPU runs, then the PC of
the halt cycle. At the first halt the report keeps every value until reset,
and in that same cycle prints

    exit=XXXXXXXX cycles=XXXXXXXX sig=XXXXXXXX pc=XXXXXXXX retired=XXXXXXXX

eight uppercase hex digits each, with sim_print. The printed values are the
ones the report keeps, computed in the halt cycle.

A single-cycle core resolves an instruction in every active cycle, so each
cycle counted in `cycles` still contributes its PC to `signature`. It retires
the instruction unless it enters a trap.

A single-cycle core is deterministic from reset. Hardware and simulation run
the same logic from the same reset release, so a board's report equals the
line its native simulation prints. Equal signatures mean the board ran the
same instructions, up to a 2^-32 chance of aliasing.
"""

from typing import NamedTuple

from pypeline import *

# The CRC-32 polynomial, without its x^32 term.
MISR_POLY = 0x04C11DB7


@struct
class run_report_t(NamedTuple):
    running: uint1_t  # out of reset and executing, before the first halt
    halted: uint1_t  # the first halt has happened; the values below are kept
    exit_code: uint32_t  # the program's tohost code: 1 is a pass
    cycles: uint32_t  # active cycles, the halt cycle included
    signature: uint32_t  # the MISR of each resolved instruction's PC
    pc: uint32_t  # the live PC, then the PC of the halt cycle
    retired: uint32_t  # retired instructions, the halt cycle's included


@hw_func
def misr_step(signature: uint32_t, pc: uint32_t) -> uint32_t:
    """Shift the signature one place, fold back its top bit, and add the PC."""
    feedback: uint32_t = 0
    if signature[31]:
        feedback = MISR_POLY
    shifted: uint32_t = signature << 1
    return (shifted ^ feedback) ^ pc


# A register that is read after its assignment gives the assigned value, so
# rv carries this cycle's values and the halt cycle already shows the result.
@hw_func
def run_report(
    rst: uint1_t,
    halt: uint1_t,
    pc: uint32_t,
    exit_code: uint32_t,
    resolved: uint1_t,
    retired: uint1_t,
) -> run_report_t:
    halted: Reg[uint1_t]
    saved_exit_code: Reg[uint32_t]
    cycles: Reg[uint32_t]
    signature: Reg[uint32_t]
    saved_pc: Reg[uint32_t]
    retirements: Reg[uint32_t]
    rv: run_report_t
    rv.running = ~halted & ~rst
    if ~halted:
        saved_exit_code = exit_code
        cycles += 1
        if resolved:
            signature = misr_step(signature, pc)
        if retired:
            retirements += 1
        saved_pc = pc
        if halt:
            halted = 1
            sim_print(
                f"exit={hex(saved_exit_code)} cycles={hex(cycles)} "
                f"sig={hex(signature)} pc={hex(saved_pc)} retired={hex(retirements)}",
                debug=True,
            )
    rv.halted = halted
    rv.exit_code = saved_exit_code
    rv.cycles = cycles
    rv.signature = signature
    rv.pc = saved_pc
    rv.retired = retirements
    return rv
