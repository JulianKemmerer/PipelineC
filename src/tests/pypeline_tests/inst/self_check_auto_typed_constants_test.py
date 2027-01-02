"""Constants that aren't integer literals, in a function given to AUTO_FSM,
AUTO_COMB_AREA_OPT and AUTO_COMB_DELAY_OPT (issue #493).

`compute` and the helpers it calls read enum members, strings and locals that no path, or
only some paths, write. `phase_t` and `span_t` appear in no signature. `small_part` and
`wide_part` are one source line with two types. The expected values are computed in
Python, independently of `compute`.
"""

from pypeline import *


@enum
class op_t:
    ADD = 0
    MUL = 1


@enum
class mode_t:
    SLOW = 1  # Not 0: an unwritten mode_t reads as its first member
    FAST = 2


@enum
class phase_t:
    IDLE = 0
    FIRST = 1
    SECOND = 2


@struct
class small_t(NamedTuple):
    low: uint1_t
    high: uint8_t


@struct
class wide_t(NamedTuple):
    low: uint8_t
    middle: uint4_t
    high: uint16_t


@struct
class span_t(NamedTuple):
    start: uint8_t
    length: uint8_t


@struct
class request_t(NamedTuple):
    op: op_t
    a: uint8_t


@struct
class result_t(NamedTuple):
    value: uint16_t
    extra: uint8_t  # Written only inside an `if`
    unwritten: int8_t
    mode: mode_t
    unwritten_mode: mode_t
    small: small_t
    offsets: int8_t[3]  # Only [1] is written
    name: char_t[4]
    code: uint8_t[3]


def make_part(part_t):
    @hw_func
    def part(a: uint8_t) -> part_t:
        made: part_t
        made.high = a * a
        return made

    return part


small_part = make_part(small_t)
wide_part = make_part(wide_t)


@hw_func
def scale(mode: mode_t, a: uint16_t) -> uint16_t:
    scaled = a
    if mode == mode_t.FAST:
        scaled = a + a
    return scaled


@hw_func
def letter(text: char_t[4], index: uint2_t) -> uint8_t:
    return text[index]


@hw_func
def compute(request: request_t) -> result_t:
    phase: phase_t = phase_t.IDLE
    if request.a == 3:
        phase = phase_t.FIRST
    elif request.a > 3:
        phase = phase_t.SECOND
    span: span_t = span_t(length=request.a)
    bonus: uint8_t  # A scalar that only one path writes
    initial: char_t
    if phase == phase_t.SECOND:
        span.start = 7
        bonus = 5
        initial = 65
    wide = wide_part(request.a)

    result: result_t
    result.value = (
        scale(mode_t.FAST, wide.high) + wide.low + span.start + bonus + initial
    )
    if phase == phase_t.FIRST:
        result.extra = letter("key", request.a - 1)
    result.mode = mode_t.FAST if request.op == op_t.MUL else mode_t.SLOW
    result.small = small_part(request.a)
    result.offsets[1] = 0 - span.length
    result.name = "ab"
    result.code = "xyz"
    return result


area = AUTO_COMB_AREA_OPT(compute)
delay = AUTO_COMB_DELAY_OPT(compute)
# Construct once so both simulators use the installed schedule latency.
fsm = AUTO_FSM(compute)

A = (0, 3, 9, 255)
MUL = (0, 1, 1, 0)
VALUE = tuple((2 * a * a + (7 + 5 + 65 if a > 3 else 0)) & 0xFFFF for a in A)
EXTRA = tuple(ord("y") if a == 3 else 0 for a in A)
SMALL = tuple(a * a & 0xFF for a in A)
OFFSET = tuple((-a + 128) % 256 - 128 for a in A)

# Synchronous reset pin (pulsed in cycle 0 by the simulators): every @MAIN
# resets every register with it
rst: Input[uint1_t] = make_reset()


# The caller prints the result: a hardware build drops a call whose result is unused
@hw_func
def check(result: result_t, case: uint2_t) -> uint16_t:
    value: uint16_t[len(A)] = VALUE
    extra: uint8_t[len(A)] = EXTRA
    mul: uint1_t[len(A)] = MUL
    small: uint8_t[len(A)] = SMALL
    offset: int8_t[len(A)] = OFFSET
    mode: mode_t = mode_t.SLOW
    if mul[case]:
        mode = mode_t.FAST
    sim_assert(result.value == value[case], "value")
    sim_assert(result.extra == extra[case], "extra")
    sim_assert(result.unwritten == 0, "unwritten")
    sim_assert(result.mode == mode, "mode")
    sim_assert(result.unwritten_mode == mode_t.SLOW, "unwritten_mode")
    sim_assert(result.small.low == 0, "small.low")
    sim_assert(result.small.high == small[case], "small.high")
    sim_assert(result.offsets[0] == 0, "offsets[0]")
    sim_assert(result.offsets[1] == offset[case], "offsets[1]")
    sim_assert(result.offsets[2] == 0, "offsets[2]")
    sim_assert(result.name[0] == 97, "name[0]")
    sim_assert(result.name[1] == 98, "name[1]")
    sim_assert(result.name[2] == 0, "name[2]")
    sim_assert(result.code[0] == 120, "code[0]")
    sim_assert(result.code[2] == 122, "code[2]")
    return result.value


@MAIN(5.0, reset=rst, reset_registers="all")
def self_check_auto_typed_constants() -> result_t:
    case: Reg[uint2_t]
    busy: Reg[uint1_t]
    last: Reg[result_t]
    a: uint8_t[len(A)] = A
    mul: uint1_t[len(A)] = MUL
    request: request_t
    request.a = a[case]
    if mul[case]:
        request.op = op_t.MUL
    response = fsm(fsm.in_stream_t(data=request, valid=~busy))
    busy = 1
    if response.valid:
        by_fsm = check(response.data, case)
        by_area = check(area(request), case)
        by_delay = check(delay(request), case)
        sim_print(
            f"case={case} fsm={by_fsm} area={by_area} delay={by_delay}", debug=True
        )
        last = response.data
        busy = 0
        if case == len(A) - 1:
            sim_finish()
        case += 1
    return last
