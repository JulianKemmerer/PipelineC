"""A struct field with no default, left out of the constructor, is a 0 of the
field's type: for each kind of field, and wherever the struct is built."""

from interface import interface

from pypeline import *


@enum
class state_t:
    IDLE = 0
    BUSY = 1


# VHDL's null of an enum is its first member
@enum
class mode_t:
    FAST = 1
    SLOW = 2


@struct
class point_t(NamedTuple):
    x: uint8_t
    y: int12_t


@struct
class config_t(NamedTuple):
    offset: uint8_t
    gain: uint8_t
    flag: uint1_t
    trim: int12_t
    state: state_t
    lanes: uint16_t[2]
    grid: uint3_t[2][3]
    name: char_t[4]
    point: point_t
    points: point_t[2]
    pad: uint8_t = 0


@struct
class job_t(NamedTuple):
    arg: uint8_t
    mode: mode_t


def make_pair_t(T):
    @struct
    class pair_t(NamedTuple):
        a: T
        b: T

    return pair_t


pair_t = make_pair_t(uint5_t)


@interface
class bus_if_t(NamedTuple):
    data: uint8_t
    last: uint1_t
    ready: Feedback[uint1_t]
    credit: Feedback[uint4_t]


MODULE_CONFIG = config_t(offset=7)


def check_left_out(config: config_t, offset: uint8_t) -> uint1_t:
    """1 if every field but offset is 0, and has the field's width."""
    lanes_or: uint16_t = config.lanes[0] | config.lanes[1]
    grid_or: uint3_t = 0
    for i in range(2):
        for j in range(3):
            grid_or = grid_or | config.grid[i][j]
    name_or: uint8_t = 0
    for i in range(4):
        name_or = name_or | uint8_t(config.name[i])
    points_zero: uint1_t = (config.points[0].x == 0) & (config.points[1].y == 0)
    return (
        (config.offset == offset)
        & (config.gain == 0)
        & (config.flag == 0)
        & (config.trim == 0)
        & (config.state == state_t.IDLE)
        & (lanes_or == 0)
        & (grid_or == 0)
        & (name_or == 0)
        & (config.point.x == 0)
        & (config.point.y == 0)
        & points_zero
        & (config.pad == 0)
    )


def returned(offset: uint8_t) -> config_t:
    return config_t(offset=offset)


def returned_empty(offset: uint8_t) -> config_t:
    return config_t()


def returned_parts(offset: uint8_t) -> config_t[2]:
    return [
        config_t(offset=offset, point=point_t(y=-3)),
        config_t(points=[point_t(), point_t(x=offset)]),
    ]


def returned_ternary(offset: uint8_t) -> point_t:
    return point_t(x=1) if state_t.BUSY else point_t(y=2)


def gain_of(config: config_t) -> uint8_t:
    return config.gain


def point_sum(point: point_t) -> uint8_t:
    return point.x + point.y


# Runs as Python during elaboration: its return type isn't a hardware type
def get_offset(config: config_t) -> int:
    return config.offset


# No return type, so this runs as Python during elaboration
def make_config():
    return config_t(offset=5)


def make_add_offset(config):
    more = config_t(offset=1)

    def add_offset(x: uint8_t) -> uint8_t:
        return x + config.offset + config.gain + more.offset + more.gain

    return add_offset


def bus_sum(bus_if: bus_if_t.fwd_t) -> uint8_t:
    return bus_if.data + bus_if.last


def credit_sum(bus_if: bus_if_t.fb_t) -> uint4_t:
    return bus_if.credit + bus_if.ready


@MAIN
def main():
    count: Reg[uint8_t]
    held: Reg[point_t[2]] = [point_t(x=9), point_t(y=-3)]
    job: Reg[job_t] = job_t(arg=5)
    module_config: config_t = MODULE_CONFIG
    typed: config_t = config_t(offset=count)
    untyped = config_t(offset=count)
    constant: config_t = config_t(offset=3)
    sim_assert(check_left_out(typed, count), "typed local")
    sim_assert(check_left_out(untyped, count), "untyped local")
    sim_assert(check_left_out(constant, 3), "constant")
    sim_assert(check_left_out(module_config, 7), "module constant")
    sim_assert(check_left_out(returned(count), count), "returned")
    sim_assert(check_left_out(returned_empty(count), 0), "returned with no field")
    sim_assert(check_left_out(config_t(offset=count), count), "argument")

    parts = returned_parts(count)
    sim_assert(parts[0].point.x == 0, "field left out of a returned list's struct")
    sim_assert(parts[0].point.y == -3, "field given to a returned list's struct")
    sim_assert(parts[1].offset == 0, "second returned struct")
    sim_assert(parts[1].points[1].x == count, "struct of a returned struct's array")

    # Values Python computes during elaboration
    computed: config_t = make_config()
    sim_assert(check_left_out(computed, 5), "Python function")
    add_offset = make_add_offset(config_t(offset=2))
    sim_assert(add_offset(count) == count + 3, "factory")
    configs: config_t[2] = [config_t(offset=i + 1) for i in range(2)]
    sim_assert(check_left_out(configs[1], 2), "list comprehension")
    chosen: uint1_t = 0
    if config_t(offset=3).gain == 0:
        chosen = 1
    sim_assert(chosen, "condition on a constant")

    # Constants that no hardware type describes, or used as one
    point_list = [point_t(x=1), point_t(y=2)]
    sim_assert(count + point_list[0].x == count + 1, "field given in a list")
    sim_assert(count + point_list[1].x == count, "field left out in a list")
    point_tuple = (point_t(x=1), point_t(y=2))
    sim_assert(count + point_tuple[1].x == count, "field left out in a tuple")
    point_dict = {"a": point_t(x=1)}
    sim_assert(count + point_dict["a"].y == count, "field left out in a dict")
    left, (right, three) = point_t(x=1), (point_t(y=2), 3)
    sim_assert(count + left.y + right.x + three == count + 3, "unpacked constants")
    from_ternary = returned_ternary(count)
    sim_assert(from_ternary.x == 1, "field given to a returned ternary")
    sim_assert(from_ternary.y == 0, "field left out of a returned ternary")
    argument_sum = point_sum(point_t(x=1) if state_t.BUSY else point_t(y=2))
    sim_assert(argument_sum == 1, "ternary argument")
    bound = config_t(offset=3)
    steps: uint8_t = count
    for i in range(bound.offset):
        steps += 1
    for i in range(get_offset(config_t(offset=2))):
        steps += 1
    sim_assert(steps == count + 5, "loop bounds")
    if bound.gain == 0:
        declared: Reg[uint8_t] = 5
        sim_assert(declared == 5, "register under a condition on a constant")

    # Initial values of a register
    sim_assert(held[0].x == 9, "field given to a register")
    sim_assert(held[0].y == 0, "field left out of a register")
    sim_assert(held[1].x == 0, "field left out of a register's second struct")
    sim_assert(held[1].y == -3, "field given to a register's second struct")
    sim_assert(job.arg == 5, "field given beside an enum")
    sim_assert(job.mode == mode_t.FAST, "enum left out of a register")

    # A typed local given only constants can be written and indexed by a signal
    written: config_t = config_t(offset=3)
    written.gain = count
    sim_assert(written.gain == count, "written field")
    picked: config_t = config_t(offset=1) if state_t.BUSY else config_t(offset=2)
    picked.gain = count
    sim_assert(picked.gain == count, "written field of a ternary")
    sim_assert(picked.offset == 1, "given field of a ternary")
    lane: uint1_t = count
    sim_assert(written.lanes[lane] == 0, "lane picked by a signal")
    total: uint8_t = count
    for point in [point_t(x=1), point_t(y=2)]:
        total += point.x
    sim_assert(total == count + 1, "loop over structs")

    # Without a type, `~` of a plain 0 would be -1
    inverted: uint16_t[6]
    inverted[0] = ~untyped.gain
    inverted[1] = ~untyped.lanes[1]
    inverted[2] = ~untyped.points[1].x
    inverted[3] = ~constant.gain
    inverted[4] = ~gain_of(config_t(offset=3))
    inverted[5] = ~bound.gain
    sim_assert(inverted[0] == 0xFF, "gain should be a uint8_t")
    sim_assert(inverted[1] == 0xFFFF, "a lane should be a uint16_t")
    sim_assert(inverted[2] == 0xFF, "a nested field should be a uint8_t")
    sim_assert(inverted[3] == 0xFF, "a constant's gain should be a uint8_t")
    sim_assert(inverted[4] == 0xFF, "a function's result should be a uint8_t")
    sim_assert(inverted[5] == 0xFF, "an untyped constant's gain should be a uint8_t")

    # Positional values fill the first fields
    positional = config_t(count, 5)
    sim_assert(positional.offset == count, "first positional field")
    sim_assert(positional.gain == 5, "second positional field")
    sim_assert(positional.point.x == 0, "field after the positional ones")
    nested = config_t(offset=count, point=point_t(y=-3))
    sim_assert(nested.point.x == 0, "field left out of a nested struct")
    sim_assert(nested.point.y == -3, "field given to a nested struct")
    started = job_t(arg=count)
    sim_assert(started.mode == mode_t.FAST, "enum whose first member isn't 0")
    pair = pair_t(b=count)
    sim_assert(pair.a == 0, "field of a factory's struct")

    # Each struct gets its own array
    first: config_t = config_t(offset=1)
    second: config_t = config_t(offset=2)
    first.lanes[0] = count + 1
    sim_assert(first.lanes[0] == count + 1, "written lane")
    sim_assert(second.lanes[0] == 0, "lane of another struct")

    # The halves of an interface
    sim_assert(bus_sum(bus_if_t.fwd_t(data=count)) == count, "feedforward half")
    sim_assert(credit_sum(bus_if_t.fb_t(credit=3)) == 3, "feedback half")

    sim_print(f"{untyped.offset} {untyped.gain} {pair.a} {pair.b}", debug=True)
    if count == 2:
        sim_finish()
    count += 1
