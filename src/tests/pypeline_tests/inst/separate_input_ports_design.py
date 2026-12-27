"""Known issue #479: a factory can't give its function a computed set of separate input
ports.

`**ins: ins_t` stands for one input port per field of `ins_t`, read as `ins[name]`. The
spelling is not settled: when the feature lands with another one, this design takes it.

- elaborate: elaboration stops at the first `ins[name]`, a name it doesn't know.
- convert: native simulation runs the function as plain Python, so an argument isn't
  converted to its field's type.

The working form, one struct argument, is `add_all_struct`, which the design compares
with.
"""

from typing import NamedTuple

from pypeline import *

FORM = param("FORM", "elaborate", choices=("elaborate", "convert"))

NAMES = ("cpu", "gpu")
ins_t = struct(NamedTuple("ins_t", [(name, uint8_t) for name in NAMES]))


@hw_func
def add_all_struct(ins: ins_t) -> uint16_t:
    total: uint16_t = 0
    for name in NAMES:
        total = total + ins[name]
    return total


@hw_func
def add_all_ports(**ins: ins_t) -> uint16_t:
    total: uint16_t = 0
    for name in NAMES:
        total = total + ins[name]
    return total


@MAIN
def test():
    count: Reg[uint8_t]
    # Wider than a port in the convert form: 260 and up become 4 and up
    cpu: uint16_t = count
    if FORM == "convert":
        cpu = count + 260
    cpu_byte: uint8_t = cpu
    want: uint16_t = add_all_struct(ins_t(cpu=cpu_byte, gpu=10))
    got: uint16_t = add_all_ports(cpu=cpu, gpu=10)
    sim_assert(got == want, "the separate ports give another sum than the struct")
    if count == 3:
        sim_finish()
    count += 1
