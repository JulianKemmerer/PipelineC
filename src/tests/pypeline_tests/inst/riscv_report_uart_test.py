# pyright: reportInvalidTypeForm=none
"""The run report's UART line, with a scripted core status in place of a CPU.

The board tops' native runs end before the pico-ice top sends its report line,
so this test runs the report alone. It also checks when the registered halt
and its values become visible. stand_in_core plays a core's status from the
reset release: a PC that steps by 4 from BASE_PC, then in
cycle HALT_CYCLE a halt with EXIT_CODE that holds. The run report
(cpu.run_report) counts every cycle. The stand-in core leaves completed clear
every fourth cycle to model waits, and leaves retired clear on waits and on
every eighth cycle starting at cycle 5 to model trap entries. The report
signs only completed PCs and counts only retired instructions.
cpu.run_report.make_report_uart sends its line at divisor 2, repeated
REPEAT_CYCLES after each line ends. A UART checker (uart_text_design.py) reads
two lines back and compares them with the text computed here from the
report's rule. EXIT_CODE and the halt PC hold all 16 hex digits.
"""

from pypeline import (
    MAIN,
    Input,
    Reg,
    Wire,
    make_clock,
    make_reset,
    param,
    sim_assert,
    sim_finish,
)
from pypeline import uint1_t, uint32_t

import cpu.run_report as run_report
from uart_text_design import make_text_check

# The UART divisor and the gap between lines, both short for simulation.
CLKS_PER_BIT = 2
CLK_MHZ = param("CLK_MHZ", 0.2304)
clk = make_clock(CLK_MHZ)
REPEAT_CYCLES = param("REPEAT_CYCLES", 40)
# The stand-in core halts in this cycle after the reset release.
HALT_CYCLE = 40
EXIT_CODE = 0x01234567
HALT_PC = 0xFEDCBA98
BASE_PC = HALT_PC - 4 * HALT_CYCLE
# Two 73-character lines at 20 cycles per character, the gap and the halt
# take about 3,000 cycles.
DEADLINE = 4000


def expected_line():
    signature = 0
    retirements = 0
    for cycle in range(HALT_CYCLE + 1):
        if cycle % 4 == 3:
            continue
        feedback = run_report.MISR_POLY if signature >> 31 else 0
        signature = ((signature << 1) & 0xFFFFFFFF) ^ feedback ^ (BASE_PC + 4 * cycle)
        if cycle % 8 != 5:
            retirements += 1
    return (
        f"exit={EXIT_CODE:08X} cycles={HALT_CYCLE + 1:08X} "
        f"sig={signature:08X} pc={HALT_PC:08X} retired={retirements:08X}\r\n"
    )


assert HALT_CYCLE % 4 != 3 and HALT_CYCLE % 8 != 5
assert len(expected_line()) == run_report.LINE_CHARS
# Expected held values are also checked when halted first becomes visible.
EXPECTED_SIGNATURE = int(expected_line().split()[2].split("=")[1], 16)
EXPECTED_RETIRED = int(expected_line().split()[4].split("=")[1], 16)
report_tx = run_report.make_report_uart(repeat_cycles=REPEAT_CYCLES)
check_text = make_text_check(expected_line() * 2, CLKS_PER_BIT)

# Pulsed in cycle 0 by both simulators.
rst: Input[uint1_t] = make_reset()
# The report's TX bit, to the checker.
uart_txd: Wire[uint1_t]


# The halt cycle already shows the exit code, as the core's tohost register
# does when it is read after the store.
@MAIN(clk, reset=rst, reset_registers="all")
def stand_in_core():
    cycle: Reg[uint32_t]
    elapsed: Reg[uint32_t]
    pc: uint32_t = BASE_PC + (cycle << 2)
    halt: uint1_t = cycle == HALT_CYCLE
    completed: uint1_t = cycle[1:0] != 3
    retired: uint1_t = completed & (cycle[2:0] != 5)
    exit_code: uint32_t = 0
    if halt:
        exit_code = EXIT_CODE
    else:
        cycle += 1
    results = run_report.run_report(rst, halt, pc, exit_code, completed, retired)
    sim_assert(results.halted == (elapsed >= HALT_CYCLE + 2), "report halt delay")
    if results.halted:
        sim_assert(results.exit_code == EXIT_CODE, "report exit code")
        sim_assert(results.cycles == HALT_CYCLE + 1, "report cycle count")
        sim_assert(results.signature == EXPECTED_SIGNATURE, "report signature")
        sim_assert(results.pc == HALT_PC, "report halt PC")
        sim_assert(results.retired == EXPECTED_RETIRED, "report retirement count")
    elapsed += 1
    uart_txd = report_tx(results=results)


@MAIN
def check_report_line():
    cycle: Reg[uint32_t]
    done = check_text(rx=uart_txd)
    sim_assert(cycle < DEADLINE, f"report line timed out at {cycle}")
    if done:
        sim_finish()
    cycle += 1
