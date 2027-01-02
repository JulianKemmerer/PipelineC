# pyright: reportInvalidTypeForm=none
"""AUTO_PIPELINE(latency=N) pipelines, each checked against the same function without
registers, by scheduled_pipeline_test.py.

Every pipeline gets a @MAIN of its own, with random inputs, half of them corner values.
Between them, the scheduler uses each way it has to place a register:

- the RISC-V execute unit at 2, 5 and 9 clocks: operators held for a later stage and split
  adders, in three nested functions with struct arguments;
- a function whose helper passes one struct field on and adds to the other;
- @pipeline_latency calls with an adder beside them, at the 2 clocks the calls take, which
  need no other register (#372), and at more;
- a variable multiply, which one register can bound but not split, at 2 clocks (#391);
- an AND at 3 clocks and plain wires at 2, which leave registers over: empty stages.

SKEW=1 compares with the wrong cycle, so the check must fail. NATIVE=1 leaves out the
@pipeline_latency calls: plain native simulation refuses them inside latency=N.
ONLY=three_steps builds the pipelines of that function alone.
"""

from typing import NamedTuple

from pypeline import *
from riscv.multi_cycle import ex_request_t, ex_unit
from riscv.rv32i import decoded_t

SKEW = param("SKEW", 0, help="1 compares each result with the wrong cycle's")
NATIVE = param("NATIVE", 0, help="1 leaves out what plain native simulation can't run")
ONLY = param("ONLY", "", help="the name of one function in PIPELINES, or all of them")
N_CYCLES = 300


@struct
class pair_t(NamedTuple):
    a: uint32_t
    b: uint32_t


@hw_func
def execute(request: ex_request_t) -> pair_t:
    result = ex_unit(request)
    return pair_t(a=result.alu_result, b=result.mem_address)


@hw_func
def step(p: pair_t, x: uint32_t) -> pair_t:
    return pair_t(a=p.a + x, b=p.b)


@hw_func
def three_steps(p: pair_t) -> pair_t:
    p = step(p, p.b)
    p = step(p, p.b)
    # b hasn't waited for the additions
    p.b = p.b - 1
    return step(p, p.b)


@pipeline_latency(1)
@hw_func
def not_registered(x: uint32_t) -> uint32_t:
    last: Reg[uint32_t]
    result: uint32_t = last
    last = ~x
    return result


@hw_func
def beside_fixed_latency(p: pair_t) -> pair_t:
    # Two clocks, beside an adder
    delayed = not_registered(not_registered(p.a))
    return pair_t(a=delayed ^ uint32_t(p.a + p.b), b=p.b)


@hw_func
def beside_fixed_latency_reference(p: pair_t) -> pair_t:
    return pair_t(a=p.a ^ uint32_t(p.a + p.b), b=p.b)


@hw_func
def square(p: pair_t) -> pair_t:
    x: uint16_t = p.a
    return pair_t(a=(x * x + x) + (x + 1), b=p.b)


@hw_func
def one_and(p: pair_t) -> pair_t:
    return pair_t(a=p.a & p.b, b=p.a)


@hw_func
def wires(p: pair_t) -> pair_t:
    return pair_t(a=p.b, b=p.a)


# A corner value half of the time, random bits otherwise
@hw_func
def make_operand(kind: uint3_t, random: uint32_t) -> uint32_t:
    value: uint32_t = random
    if kind == 0:
        value = 0
    if kind == 1:
        value = 0xFFFFFFFF
    if kind == 2:
        value = 0x80000000
    if kind == 3:
        value = 1
    return value


@hw_func
def make_pair(random: uint64_t) -> pair_t:
    a = make_operand(random[2:0], random[31:0])
    return pair_t(a=a, b=make_operand(random[5:3], random[63:32]))


@hw_func
def make_request(random: uint64_t) -> ex_request_t:
    # Opcodes that use each input of the operand and result muxes
    opcodes: uint7_t[8] = [0x33, 0x13, 0x03, 0x23, 0x63, 0x6F, 0x67, 0x37]
    decoded: decoded_t
    decoded.opcode = opcodes[random[8:6]]
    decoded.funct3 = random[11:9]
    decoded.funct7 = random[18:12] & 0x20
    operands = make_pair(random)
    request: ex_request_t
    request.pc = random[40:9]
    request.pc_plus4 = random[52:21]
    request.imm = random[50:19]
    request.read_data1 = operands.a
    request.read_data2 = operands.b
    request.decoded = decoded
    return request


def make_pipeline_check(name, function, latency, make_input, seed, reference=None):
    reference = reference or function
    pipeline = AUTO_PIPELINE(function, latency=latency)

    def check_pipeline():
        count: Reg[uint16_t]
        random: Reg[uint64_t]
        expected: Reg[pair_t[latency + 1]]

        x = make_input(random)
        result = pipeline(x)
        if count > latency + SKEW:
            want = expected[latency - 1 + SKEW]
            sim_assert(result.a == want.a, f"a is {result.a}, not {want.a}")
            sim_assert(result.b == want.b, f"b is {result.b}, not {want.b}")

        # The same function without registers, delayed to line up
        for i in range(latency, 0, -1):
            expected[i] = expected[i - 1]
        expected[0] = reference(x)

        # xorshift64, which never returns to zero
        if random == 0:
            random = seed
        random ^= random << 13
        random ^= random >> 7
        random ^= random << 17
        if count == N_CYCLES:
            sim_print(f"checked {N_CYCLES} cycles")
            sim_finish()
        count += 1

    return MAIN(10.0, name=f"{name}_latency_{latency}")(check_pipeline)


PIPELINES = [
    ("execute", execute, 2, make_request),
    ("execute", execute, 5, make_request),
    ("execute", execute, 9, make_request),
    ("three_steps", three_steps, 4, make_pair),
    ("square", square, 2, make_pair),
    ("one_and", one_and, 3, make_pair),
    ("wires", wires, 2, make_pair),
]
if not NATIVE:
    reference = beside_fixed_latency_reference
    PIPELINES += [
        ("beside_calls", beside_fixed_latency, latency, make_pair, reference)
        for latency in (2, 4)
    ]
checks = [
    make_pipeline_check(*pipeline[:4], 0x9E3779B97F4A7C15 + 2 * i, *pipeline[4:])
    for i, pipeline in enumerate(PIPELINES)
    if ONLY in ("", pipeline[0])
]
