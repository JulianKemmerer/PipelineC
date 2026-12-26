"""A path from the register `word` to `total` inside accumulate(), for the timing reports.

STAGE adds a register to that path. BYPASS leaves a way around it, so the path stays.
"""

from pypeline import *
from ram import make_ram

STAGE = param("STAGE", False, help="Add a register between scale and accumulate")
BYPASS = param("BYPASS", False, help="With STAGE: urgent words skip that register")
MEMORY = param("MEMORY", False, help="Read the word's data from a block RAM")

CLEAR_CODE = 0x5A


@struct
class word_t(NamedTuple):
    code: uint8_t
    urgent: uint1_t
    data: uint24_t


@hw_func
def scale(code: uint8_t) -> uint8_t:
    """Needs only the word's code, so it could run a cycle earlier."""
    doubled: uint8_t = code + (code << 1)
    return doubled + (code ^ (doubled >> 2))


@hw_func
def accumulate(code: uint8_t, scaled: uint8_t, data: uint24_t) -> uint24_t:
    """Has a register of its own and logic that needs only the word's code."""
    total: Reg[uint24_t]
    rv = total
    step: uint24_t = data + scaled
    if code == CLEAR_CODE:
        step = 0
    # Long enough to miss 100 MHz clearly on the small FPGAs
    spread: uint24_t = step + (step >> 5)
    total = total + (data ^ spread)
    return rv


bit_in: Input[uint1_t]
bit_out: Output[uint1_t]

if MEMORY:
    data_ram = make_ram(uint24_t, 256, ports=("w", "r"), read_latency=1)


@MAIN(100.0)
def timing_feedback():
    # One bit in and one out: the small FPGAs have few pins.
    shift: Reg[uint33_t]
    word: Reg[word_t]

    scaled = scale(word.code)
    if STAGE:
        saved_scaled: Reg[uint8_t]
        to_add = saved_scaled
        if BYPASS:
            to_add = scaled if word.urgent else saved_scaled
        saved_scaled = scaled
    else:
        to_add = scaled
    data: uint24_t = word.data
    if MEMORY:
        ram_out = data_ram(
            w=data_ram.w.in_t(
                addr=shift[7:0], wr_data=word.data, wr_en=word.urgent, valid=1
            ),
            r=data_ram.r.in_t(addr=shift[15:8], valid=1),
        )
        data = ram_out.r.rd_data
    total = accumulate(word.code, to_add, data)
    bit_out = total[23]

    # Not plain copies of shift: synthesis merges registers that are always equal.
    word.code = shift[7:0] ^ shift[15:8]
    word.urgent = shift[8] & shift[0]
    word.data = shift[32:9] ^ shift[23:0]
    shift = uint33_t((shift << 1) | bit_in)
