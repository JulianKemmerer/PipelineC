# pyright: reportInvalidTypeForm=none
"""The run report's UART line, with a scripted core status in place of a CPU.

The board tops' native runs end at the halt, before the pico-ice top sends its
report line, so this test runs the report alone. stand_in_core plays a core's
status from the reset release: a PC that steps by 4 from BASE_PC, then in
cycle HALT_CYCLE a halt with EXIT_CODE that holds. The run report
(examples/pypeline/riscv/run_report.py) counts and signs those cycles, and
report_uart.make_report_uart sends its line at divisor 2, repeated
REPEAT_CYCLES after each line ends. A UART checker (uart_text_design.py) reads
two lines back and compares them with the text computed here from the
report's rule. EXIT_CODE and the halt PC hold all 16 hex digits.
"""

import sys
from pathlib import Path

from pypeline import MAIN, Input, Reg, Wire, make_reset, sim_assert, sim_finish
from pypeline import uint1_t, uint32_t

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "examples/pypeline/riscv"))
import clock
import report_uart
import run_report
import status
from uart_text_design import make_text_check

# The UART divisor and the gap between lines, both short for simulation.
CLKS_PER_BIT = 2
REPEAT_CYCLES = 40
# The stand-in core halts in this cycle after the reset release.
HALT_CYCLE = 40
EXIT_CODE = 0x01234567
HALT_PC = 0xFEDCBA98
BASE_PC = HALT_PC - 4 * HALT_CYCLE
# Two lines and the gap take about 2,300 cycles.
DEADLINE = 3000


def expected_line():
    signature = 0
    for cycle in range(HALT_CYCLE + 1):
        feedback = run_report.MISR_POLY if signature >> 31 else 0
        signature = ((signature << 1) & 0xFFFFFFFF) ^ feedback ^ (BASE_PC + 4 * cycle)
    return (
        f"exit={EXIT_CODE:08X} cycles={HALT_CYCLE + 1:08X} "
        f"sig={signature:08X} pc={HALT_PC:08X}\r\n"
    )


assert len(expected_line()) == report_uart.LINE_CHARS
report_tx = report_uart.make_report_uart(
    clks_per_bit=CLKS_PER_BIT, repeat_cycles=REPEAT_CYCLES
)
check_text = make_text_check(expected_line() * 2, CLKS_PER_BIT)

# Pulsed in cycle 0 by both simulators and copied to clock.rst.
rst: Input[uint1_t] = make_reset()
# The report's TX bit, to the checker.
uart_txd: Wire[uint1_t]


@MAIN(reset=None)
def pins():
    clock.rst = rst


# The halt cycle already shows the exit code, as the core's tohost register
# does when it is read after the store.
@MAIN(reset=clock.rst, reset_registers="all")
def stand_in_core():
    cycle: Reg[uint32_t]
    cpu: status.cpu_status_t
    cpu.pc = BASE_PC + (cycle << 2)
    if cycle == HALT_CYCLE:
        cpu.halt = 1
        cpu.exit_code = EXIT_CODE
    else:
        cycle += 1
    status.cpu_status = cpu


@MAIN(reset=clock.rst, reset_registers="all")
def send_report():
    uart_txd = report_tx(results=run_report.results)


# Native sim stops at sim_finish, so the checker is declared last.
@MAIN
def check_report_line():
    cycle: Reg[uint32_t]
    done = check_text(rx=uart_txd)
    sim_assert(cycle < DEADLINE, f"report line timed out at {cycle}")
    if done:
        sim_finish()
    cycle += 1
