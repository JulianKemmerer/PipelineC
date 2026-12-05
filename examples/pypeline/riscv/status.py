"""The core's status: its halt, its PC and the program's exit code.

soc.py's core MAIN drives the wire every cycle. top.py reads the exit code
for its `passed` pin, and a board top's run report (run_report.py) reads all
three. The wire lives here rather than in soc.py so that run_report.py does not
import soc: a board top imports the run report first, which declares its MAIN
before the core's (see run_report.py).
"""

from typing import NamedTuple
from pypeline import *


@struct
class cpu_status_t(NamedTuple):
    halt: uint1_t  # the core has halted, or halts at the end of this cycle
    pc: uint32_t  # the address of this cycle's instruction
    exit_code: uint32_t  # the last full-word store to tohost, 0 before it


# From the core's MAIN, to the tops' checkers and run reports.
cpu_status: Wire[cpu_status_t]
