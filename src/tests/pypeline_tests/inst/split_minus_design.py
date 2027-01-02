# pyright: reportInvalidTypeForm=none
"""Subtracts split over pipeline stages, each checked against the same subtract without
registers, by split_minus_test.py.

Every shape in SHAPES gets a @MAIN of its own. Its operands are zero, all ones, the most
negative and the most positive value half of the time, each side on its own, and random
otherwise. SKEW=1 compares with the wrong cycle, so the check must fail.
"""

from pypeline import *

SKEW = param("SKEW", 0, help="1 compares each result with the wrong cycle's operands")
N_CYCLES = 400

# signed, left bits, right bits, registers inside the subtract
SHAPES = (
    (0, 34, 34, 1),
    (0, 34, 34, 3),
    (0, 32, 9, 2),
    (0, 7, 18, 2),
    (0, 4, 4, 3),
    (1, 33, 33, 1),
    (1, 33, 33, 3),
    (1, 24, 9, 2),
    (1, 7, 16, 2),
    (1, 4, 4, 3),
)


def make_minus_check(signed, left_bits, right_bits, registers, seed):
    make_t = make_int_t if signed else make_uint_t
    left_t = make_t(left_bits)
    right_t = make_t(right_bits)
    out_t = make_t(max(left_bits, right_bits) + signed)
    history_t = out_t[registers + 1]

    @hw_func
    def minus(left: left_t, right: right_t) -> out_t:
        return left - right

    pipelined_minus = AUTO_PIPELINE(minus, latency=registers)

    # `kind` picks one of the four corner values, or random bits.
    def make_operand(operand_t, bits):
        lowest = -(1 << (bits - 1)) if signed else 1 << (bits - 1)
        highest = (1 << (bits - 1)) - 1
        all_ones = -1 if signed else (1 << bits) - 1

        @hw_func
        def operand(kind: uint3_t, random: uint64_t) -> operand_t:
            value: operand_t = operand_t(random[bits - 1 : 0])
            if kind == 0:
                value = 0
            if kind == 1:
                value = all_ones
            if kind == 2:
                value = lowest
            if kind == 3:
                value = highest
            return value

        return operand

    left_operand = make_operand(left_t, left_bits)
    right_operand = make_operand(right_t, right_bits)

    def check_minus():
        count: Reg[uint16_t]
        random: Reg[uint64_t]
        unsplit: Reg[history_t]

        left = left_operand(random[2:0], random)
        right = right_operand(random[5:3], concat(random[31:0], random[63:32]))
        split_result = pipelined_minus(left, right)
        if count > registers + SKEW:
            expected = unsplit[registers - 1 + SKEW]
            sim_assert(split_result == expected, f"{split_result} is not {expected}")

        # The same subtract without registers, delayed to line up
        for i in range(registers, 0, -1):
            unsplit[i] = unsplit[i - 1]
        unsplit[0] = left - right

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

    kind = "int" if signed else "uint"
    return MAIN(
        10.0, name=f"{kind}{left_bits}_minus_{kind}{right_bits}_latency_{registers}"
    )(check_minus)


checks = [
    make_minus_check(*shape, seed=0x9E3779B97F4A7C15 + 2 * i)
    for i, shape in enumerate(SHAPES)
]
