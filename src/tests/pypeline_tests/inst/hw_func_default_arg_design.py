"""An omitted @hw_func argument takes the signature default, as in native Python.

with_default(data) wires rst=0 like with_default(data, 0) does. Before the fix the
rst port was left undriven and the build stopped in trimming with a KeyError (#386).
Build with -D DEFAULT_ARG_EXPLICIT=1 for the explicit-argument control. `report`
is a VHDL reserved word, so its port is renamed `report_v`; its default must still
be found. DSP converters pass reset explicitly.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from pypeline import MAIN, Reg, hw_func, param, uint1_t, uint8_t

EXPLICIT = param("DEFAULT_ARG_EXPLICIT", False)


@hw_func
def with_default(data: uint8_t, rst: uint1_t = 0) -> uint8_t:
    count: Reg[uint8_t]
    if rst:
        count = 0
    else:
        count += data
    return count


@hw_func
def renamed_default(data: uint8_t, report: uint8_t = 3) -> uint8_t:
    return data + report


@MAIN(125.0)
def default_arg_main(data: uint8_t, enable: uint1_t) -> uint8_t:
    value: Reg[uint8_t]
    if enable:
        if EXPLICIT:
            value = with_default(data, 0)
        else:
            value = with_default(data)
    return value + renamed_default(data)
