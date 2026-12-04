# pyright: reportInvalidTypeForm=none
"""Module-level conditional declarations shared by elaboration and native sim."""

from pypeline import (
    MAIN,
    Fifo,
    Input,
    Inst,
    Output,
    Wire,
    global_sync_fifo,
    hw_func,
    make_clock,
    make_reset,
    param,
    uint1_t,
    uint3_t,
    uint4_t,
    uint8_t,
)

wide = param("WIDE", True)
with_wiring = param("WITH_WIRING", False)
with_bindings = param("WITH_BINDINGS", False)
with_main = param("WITH_MAIN", False)
raise_in_try = param("RAISE_IN_TRY", False)
mixed_reset_forms = param("MIXED_RESET_FORMS", False)

if wide:
    led: Output[uint4_t]
    buttons: Input[uint1_t[4]]
else:
    led: Output[uint3_t]
    buttons: Input[uint1_t[3]]

try:
    if raise_in_try:
        raise LookupError
    try_pin: Input[uint1_t]
except LookupError:
    except_pin: Input[uint1_t]


board_clock = make_clock(100.0)


@MAIN(board_clock)
def top():
    led = 1


if with_main:

    @MAIN(board_clock)
    def conditional_main() -> uint1_t:
        return 1


@hw_func
def passthrough(data: uint8_t) -> uint8_t:
    return data


if with_bindings:
    board_clk_pin: Input[uint1_t] = board_clock
    board_rst_pin: Input[uint1_t] = make_reset()

    @MAIN(board_clock)
    def observe_reset() -> uint1_t:
        return board_rst_pin


if mixed_reset_forms:
    # One type in both branches, one a reset binding: refused, since the live
    # annotation cannot tell which branch ran
    if wide:
        board_rst: Input[uint1_t] = make_reset()
    else:
        board_rst: Input[uint1_t]


if with_wiring:
    pin_in: Input[uint8_t]
    pin_out: Output[uint8_t]
    link: Wire[uint8_t]
    cell: Inst[passthrough]
    queue: Fifo[uint8_t] = global_sync_fifo(4)

    @MAIN(board_clock)
    def writer():
        link = pin_in
        cell.data = pin_in
        queue.wr.stream.data = pin_in
        queue.wr.stream.valid = 1

    @MAIN(board_clock)
    def reader():
        queue.rd.ready = 1
        pin_out = link ^ cell.out ^ queue.rd.stream.data


def host_function():
    function_pin: Output[uint1_t]  # noqa: F842 -- a local, never a port


class HostClass:
    class_pin: Input[uint1_t]
