"""The run report: the halt, exit code, cycle count, signature and PC of a run.

A debug block of the board tops. It reads only `status.cpu_status`, so the
core does not change, and the simulation top and the core's fit and synthesis
tests leave it out.

From the reset release, every cycle before the first halt cycle executes one
instruction, and the halt cycle executes the store to tohost. The report
counts these executed cycles, the halt cycle included, in `cycles`.
`signature` starts at 0 and folds in the PC of each executed cycle:

    sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc

a CRC-32 Galois multiple-input signature register (MISR), the LFSR signature
of built-in self-test. `pc` is the live PC while the CPU runs, then the PC of
the halt cycle. At the first halt the report keeps every value until reset,
and in that same cycle prints

    exit=XXXXXXXX cycles=XXXXXXXX sig=XXXXXXXX pc=XXXXXXXX

eight uppercase hex digits each, with sim_print. The printed values are the
ones the report keeps, computed in the halt cycle.

The tohost device in soc.py's core MAIN ends the simulation in the halt cycle
with sim_finish(). Native simulation runs a cycle's MAINs in the order they
were declared and stops at that call, so a board top imports this module
before soc: the report's MAIN is then declared first and prints its line in
both simulators. This module does not import soc for the same reason.

A single-cycle core is deterministic from reset. Hardware and simulation run
the same logic from the same reset release, so a board's report equals the
line its native simulation prints. Equal signatures mean the board ran the
same instructions, up to a 2^-32 chance of aliasing.
"""

from typing import NamedTuple
from pypeline import *
import clock
import status

# The CRC-32 polynomial, without its x^32 term.
MISR_POLY = 0x04C11DB7


@struct
class run_report_t(NamedTuple):
    running: uint1_t  # out of reset and executing, before the first halt
    halted: uint1_t  # the first halt has happened; the values below are kept
    exit_code: uint32_t  # the program's tohost code: 1 is a pass
    cycles: uint32_t  # executed cycles, the halt cycle included
    signature: uint32_t  # the MISR of every executed cycle's PC
    pc: uint32_t  # the live PC, then the PC of the halt cycle


# To the board top's displays: the RGB LED, the VGA digits or the UART line.
results: Wire[run_report_t]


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
@MAIN(reset=clock.rst, reset_registers="all")
def run_report_main():
    halted: Reg[uint1_t]
    exit_code: Reg[uint32_t]
    cycles: Reg[uint32_t]
    signature: Reg[uint32_t]
    pc: Reg[uint32_t]
    cpu = status.cpu_status
    rv: run_report_t
    rv.running = ~halted & ~clock.rst
    if ~halted:
        exit_code = cpu.exit_code
        cycles += 1
        signature = misr_step(signature=signature, pc=cpu.pc)
        pc = cpu.pc
        if cpu.halt:
            halted = 1
            sim_print(
                f"exit={hex(exit_code)} cycles={hex(cycles)} "
                f"sig={hex(signature)} pc={hex(pc)}",
                debug=True,
            )
    rv.halted = halted
    rv.exit_code = exit_code
    rv.cycles = cycles
    rv.signature = signature
    rv.pc = pc
    results = rv
