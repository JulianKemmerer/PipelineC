"""Factories in top-level declarations, compared in native sim and GHDL."""

import factory_in_declaration_sub_design as sub
from pypeline import (
    MAIN,
    Fifo,
    Input,
    Inst,
    Output,
    Reg,
    Wire,
    global_fifo,
    hw_func,
    make_clock,
    make_reset,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint3_t,
    uint4_t,
    uint8_t,
)

factory_calls = []


def make_type(name, elem_t):
    factory_calls.append(name)
    return elem_t


rebound_t = uint4_t
upstream: Wire[rebound_t]
rst: Input[make_type("rst", uint1_t)] = make_reset()
answer: Output[make_type("answer", uint8_t)]
queue: Fifo[make_type("queue", uint8_t)] = global_fifo(4)
# A factory of another module, whose own declarations call factories too
payload: Wire[sub.make_type("payload")]


def make_adder():
    factory_calls.append("adder")

    @hw_func
    def add(value: uint8_t) -> uint8_t:
        return upstream + value

    return add


adder: Inst[make_adder()]
clk = make_clock(25.0, reset=rst)


@MAIN(clk, reset_registers="all")
def drive():
    sent: Reg[uint1_t]
    upstream = 12
    adder.value = 3
    payload = adder.out
    sub.imported_wire = payload
    sub.offset.value = sub.imported_wire
    queue.wr.stream.data = sub.offset.out
    queue.wr.stream.valid = ~sent
    if queue.wr.xfer():
        sent = 1


# The decorator above has read upstream's annotation before this rebind.
rebound_t = uint3_t


@MAIN(clk, reset_registers="all")
def check():
    received: Reg[uint1_t]
    queue.rd.ready = 1
    answer = queue.rd.stream.data
    if queue.rd.xfer():
        sim_assert(answer == 35, "upstream must keep its four-bit type")
        sim_print(f"answer={answer}", debug=True)
        received = 1
    if received:
        sim_finish()
