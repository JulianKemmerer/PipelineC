"""Native/GHDL parity for declarations reached through compile-time control flow."""

from pypeline import *

WIDTHS = (3, 4)
WIDE = True


@struct
class pair_t(NamedTuple):
    lo: uint8_t
    hi: uint8_t

    def method_count(self) -> uint8_t:
        if True:
            ticks: Reg[uint8_t] = 5
            ticks += 1
        return self.lo + ticks


@hw_func
def nested_reg() -> uint8_t:
    if True:
        if True:
            ticks: Reg[uint8_t]
            ticks += 1
    return ticks


@hw_func
def conditional_feedback() -> uint8_t:
    if True:
        count: Reg[uint8_t] = 5
        answer: Feedback[uint8_t]
        observed: uint8_t = answer
        count += 1
        answer = count + 1
    return observed


@hw_func
def if_type(wide: uint8_t) -> uint4_t:
    if True:
        nibble_t = uint4_t
    nibble: nibble_t = wide
    sim_assert(nibble == 14)
    return nibble


@hw_func
def local_then_typed(wide: uint8_t) -> uint8_t:
    value = wide
    if True:
        value: uint4_t = wide
    sim_assert(value == 14)
    return value


@hw_func
def loop_type(wide: uint8_t) -> uint8_t:
    total: uint8_t
    for value_t in (uint4_t, uint4_t):
        value: value_t = wide
        total += value
    return total


@hw_func
def loop_struct(wide: uint8_t) -> uint8_t:
    total: uint8_t
    for word_t in (pair_t, pair_t):
        word: word_t
        word.lo = wide
        sim_assert((word.lo == wide) & (word.hi == 0))
        total += word.lo
    return total


def make_counter(enabled):
    @hw_func
    def counter() -> uint8_t:
        if enabled:
            state_t = Reg[uint8_t]
            ticks: state_t = 5
            ticks += 1
            result: uint8_t = ticks
        else:
            result: uint8_t = 8
        return result

    return counter


enabled_counter = make_counter(True)
disabled_counter = make_counter(False)


def make_typed_branch(use_first):
    @hw_func
    def typed_branch(wide: uint8_t) -> uint8_t:
        if use_first:
            count: Reg[uint4_t] = 14
            word: uint4_t
        else:
            count: Reg[uint8_t] = 14
            word: uint8_t
        count += 1
        word = wide
        sim_assert(word == (14 if use_first else 30))
        return count

    return typed_branch


small_branch = make_typed_branch(True)
large_branch = make_typed_branch(False)


@hw_func
def match_counter(guard: uint8_t) -> uint8_t:
    match 2:
        case 1 if guard:
            ticks: Reg[uint8_t] = 1
        case 2:
            ticks: Reg[uint8_t] = 4
        case _:
            ticks: Reg[uint8_t] = 3
    ticks += 1
    return ticks


@hw_func
def elif_counter() -> uint8_t:
    if False:
        ticks: Reg[uint8_t] = 1
    elif True:
        ticks: Reg[uint8_t] = 4
    else:
        ticks: Reg[uint8_t] = 3
    ticks += 1
    return ticks


@hw_func
def while_type(wide: uint8_t) -> uint8_t:
    total: uint8_t
    index = 0
    while index < 2:
        if index == 0:
            nibble_t = uint4_t
        value: nibble_t = wide
        total += value
        index += 1
    return total


@hw_func
def loop_calls() -> uint8_t:
    total: uint8_t
    for index in range(2):
        total += nested_reg()
    return total


@hw_func
def comprehensions(wide: uint8_t) -> uint8_t:
    # The names that these expressions bind are none of the function's locals,
    # and what they read of the function's is.
    base = 3
    if any(width > base for width in WIDTHS) and max([w for w in WIDTHS]) == 4:
        pair: Reg[uint8_t[2]] = list(base + i for i in range(2))
    nibble_t = make_uint_t(max(base + i for i in range(2)))
    nibble: nibble_t = wide
    pick = lambda extra: make_uint_t(base + extra)
    picked: pick(1) = wide
    sim_assert((nibble == 14) & (picked == 14))
    pair[0] += 1
    return pair[0] + pair[1]


@hw_func
def branch_not_taken(wide: uint8_t) -> uint8_t:
    # The type declared in the other branch is not this local's.
    if not WIDE:
        value: uint4_t = wide
    else:
        value = wide
    return value


@hw_func
def ternary_type(wide: uint8_t) -> uint8_t:
    # Only the arm a constant test picks is a type.
    value_t = uint4_t if WIDE else wide
    value: value_t = wide
    return value


@MAIN
def check():
    cycle: Reg[uint8_t]
    wide: uint8_t = 30
    nibble: uint4_t = cycle + 15
    sim_assert(nested_reg() == cycle + 1, "nested register")
    sim_assert(conditional_feedback() == cycle + 7, "conditional feedback")
    sim_assert(if_type(wide) == 14, "branch-bound type")
    sim_assert(local_then_typed(wide) == 14, "nested type after local binding")
    sim_assert(loop_type(wide) == 28, "loop-bound type")
    sim_assert(loop_struct(wide) == 60, "loop-bound struct type")
    sim_assert(enabled_counter() == cycle + 6, "factory option enabled")
    sim_assert(disabled_counter() == 8, "factory option disabled")
    sim_assert(small_branch(wide) == nibble, "small register and local")
    sim_assert(large_branch(wide) == cycle + 15, "large register and local")
    sim_assert(match_counter(cycle) == cycle + 5, "constant match")
    sim_assert(elif_counter() == cycle + 5, "constant elif")
    sim_assert(while_type(wide) == 28, "while and loop-counter condition")
    pair = pair_t(wide, 0)
    sim_assert(pair.method_count() == cycle + 36, "stateful method")
    sim_assert(loop_calls() == (cycle + 1) * 2, "independent loop instances")
    sim_assert(comprehensions(wide) == cycle + 8, "comprehension names")
    sim_assert(branch_not_taken(wide) == 30, "type in the branch not taken")
    sim_assert(ternary_type(wide) == 14, "type picked by a constant ternary")
    sim_print(f"declaration checks passed on cycle {cycle}", debug=True)
    if cycle == 3:
        sim_finish()
    cycle += 1
