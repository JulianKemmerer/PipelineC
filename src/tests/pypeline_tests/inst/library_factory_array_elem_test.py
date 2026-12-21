# pyright: reportInvalidTypeForm=none
"""Regression test for #378: library factories that make n values of the
caller's type use make_array_t(elem_t, n), not `elem_t[n]`, and work when that
type is an array.

Pypeline keeps C array order, so `uint2_t[4][3]` is four `uint2_t[3]` values,
not three `uint2_t[4]` ones. make_shift_into_top(uint2_t[4], 3) (axi/axis.py)
and make_kept_data_bus_t (kept_data_bus.py) must declare `uint2_t[3][4]`
arrays, as the window below does. Elaboration does not compare array lengths
(#359), so a wrong shape shows only when the --cocotb --ghdl build writes
VHDL ("Unhandled array assignment vhdl type resolve: uint2_t drives uint2_t").
Native sim passes either way: its values are plain lists.

make_serializer and make_deserializer (stream/) get `uint4_t[3]` elements,
whose 3 differs from every lane and element count, so a swapped dimension
cannot hide in a square shape:
  * a serializer -> deserializer loopback of 5-element values on a 2-lane bus.
    5 is not a multiple of 2, so each value's last beat has an unkept lane,
    whose data the serializer zeroes;
  * an on_eod="zero_pad" deserializer fed a full value and then a short
    packet. It must zero the short value's missing elements, which still hold
    the full value's; a uint8_t one fed the same beats is the control.
Both zero writes read a local of elem_t declared without a value, which starts
at zero for any elem_t (the control's is a uint8_t): a plain 0 written to an
array-typed element stops VHDL emission ("Cant support this assignment in
vhdl?") and native simulation (a TypeError), #359.

Registered in native_vs_vhdl_sim_tests.py (needs GHDL).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from pypeline import (
    MAIN,
    Feedback,
    Input,
    Reg,
    hs_xfer,
    make_reset,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint2_t,
    uint4_t,
    uint8_t,
)

from axi.axis import make_shift_into_top
from kept_data_bus import make_kept_data_bus_t
from stream.deserializer import make_deserializer
from stream.serializer import make_serializer

N = 3
lanes_t = uint2_t[4]
window_t = uint2_t[N][4]  # three uint2_t[4] values

elem_t = uint4_t[3]  # three uint4_t sub-lanes per serialized element
ELEM_N = 5  # elements per value
BUS_N = 2  # bus lanes; ELEM_N % BUS_N != 0
NUM_VALUES = 3  # values sent around the loopback
END = 20  # the count that ends the run, after every value has arrived

SHIFT = make_shift_into_top(lanes_t, N)
BUS_T = make_kept_data_bus_t(lanes_t, N)

SER = make_serializer(elem_t, ELEM_N, BUS_N)
DESER = make_deserializer(elem_t, BUS_N, ELEM_N)
PAD_DESER = make_deserializer(elem_t, BUS_N, ELEM_N, on_eod="zero_pad")
PAD_DESER_U8 = make_deserializer(uint8_t, BUS_N, ELEM_N, on_eod="zero_pad")


# Synchronous reset pin, pulsed in cycle 0 by both simulators
rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def library_factory_array_elem_top() -> uint2_t:
    count: Reg[uint8_t]

    # make_shift_into_top and make_kept_data_bus_t over uint2_t[4] lanes
    window: Reg[window_t]
    top_lanes: lanes_t
    for lane in range(4):
        top_lanes[lane] = count + lane
    window = SHIFT(window, top_lanes)

    kept: BUS_T
    for k in range(N):
        kept.data[k] = window[k]
        kept.keep[k] = 1
    sim_print(
        f"count={count} window {window[0][0]} {window[1][1]} {window[2][3]} "
        f"kept {kept.data[0][3]} {kept.data[1][0]} {kept.data[2][2]}",
        debug=True,
    )

    if count == N + 1:
        # window[k] now holds the input of count N + 1 - (N - 1) + k = 2 + k.
        for k in range(N):
            for lane in range(4):
                want: uint2_t = k + 2 + lane
                sim_assert(window[k][lane] == want, "shift window lane mismatch")
                sim_assert(kept.data[k][lane] == want, "kept data bus lane mismatch")

    # Serializer -> deserializer loopback. Element e, sub-lane j of value v is
    # v + 3e + j (mod 16): distinct within a value.
    sent: Reg[uint8_t]
    got: Reg[uint8_t]
    in_stream: SER.in_if_t.stream_t
    for e in range(ELEM_N):
        for j in range(3):
            in_stream.data.frag[e][j] = sent + (e * 3 + j)
    in_stream.data.eod[0] = 1
    in_stream.valid = sent < NUM_VALUES

    # The beat travels SER -> DESER and DESER's ready travels back: a circular
    # reference, broken with a Feedback on the ready bit.
    bus_ready: Feedback[uint1_t]
    ser_o = SER(SER.in_if_t.fwd_t(in_stream), SER.out_fb_t(bus_ready))
    beat = ser_o.stream_out_if.stream
    deser_o = DESER(DESER.in_if_t.fwd_t(beat), DESER.out_fb_t(1))
    bus_ready = deser_o.stream_in_if.ready
    if hs_xfer(in_stream, ser_o.stream_in_if):
        sent += 1

    lanes = beat.data.frag
    if hs_xfer(beat, bus_ready):
        sim_print(
            f"beat {lanes.data[0][0]} {lanes.data[0][1]} {lanes.data[0][2]} "
            f"{lanes.data[1][0]} {lanes.data[1][1]} {lanes.data[1][2]} "
            f"keep {lanes.keep[0]} {lanes.keep[1]} eod {beat.data.eod[0]}",
            debug=True,
        )
        if lanes.keep[1] == 0:
            for j in range(3):
                sim_assert(lanes.data[1][j] == 0, "serializer unkept lane not zero")

    value = deser_o.stream_out_if.stream
    if value.valid:
        for e in range(ELEM_N):
            sim_print(
                f"got {got} element {e} {value.data.frag[e][0]} "
                f"{value.data.frag[e][1]} {value.data.frag[e][2]}",
                debug=True,
            )
            for j in range(3):
                want_sub: uint4_t = got + (e * 3 + j)
                sim_assert(value.data.frag[e][j] == want_sub, "loopback mismatch")
        got += 1

    # zero_pad deserializers fed four beats: a full value (elements 0-1, 2-3,
    # then 4 with eod) and a short packet (elements 0-1 with eod). Beat s,
    # lane i, sub-lane j carries 6s + 3i + j + 1 (mod 16), so element k of the
    # full value is 3k + j + 1; the uint8_t control's lane carries 2s + i + 1.
    pad_step: Reg[uint4_t]
    pad_got: Reg[uint2_t]
    pad_beat: PAD_DESER.in_if_t.stream_t
    pad_beat_u8: PAD_DESER_U8.in_if_t.stream_t
    for i in range(BUS_N):
        for j in range(3):
            pad_beat.data.frag.data[i][j] = pad_step * 6 + (i * 3 + j + 1)
        pad_beat_u8.data.frag.data[i] = pad_step * 2 + (i + 1)
    pad_beat.data.frag.keep[0] = 1
    pad_beat.data.frag.keep[1] = pad_step != 2
    pad_beat.data.eod[0] = pad_step >= 2
    pad_beat.valid = pad_step < 4
    pad_beat_u8.data.frag.keep = pad_beat.data.frag.keep
    pad_beat_u8.data.eod = pad_beat.data.eod
    pad_beat_u8.valid = pad_beat.valid

    pad_o = PAD_DESER(PAD_DESER.in_if_t.fwd_t(pad_beat), PAD_DESER.out_fb_t(1))
    pad_u8_o = PAD_DESER_U8(
        PAD_DESER_U8.in_if_t.fwd_t(pad_beat_u8), PAD_DESER_U8.out_fb_t(1)
    )
    pad_accept: uint1_t = hs_xfer(pad_beat, pad_o.stream_in_if)
    sim_assert(
        pad_u8_o.stream_in_if.ready == pad_o.stream_in_if.ready,
        "zero_pad controls disagree on ready",
    )
    # The short packet, and only it, is a runt.
    sim_assert(pad_o.runt == (pad_accept & (pad_step == 3)), "zero_pad runt mismatch")
    sim_assert(pad_u8_o.runt == pad_o.runt, "uint8_t zero_pad runt mismatch")
    if pad_accept:
        pad_step += 1

    pad_value = pad_o.stream_out_if.stream
    pad_value_u8 = pad_u8_o.stream_out_if.stream
    sim_assert(pad_value_u8.valid == pad_value.valid, "zero_pad valid mismatch")
    if pad_value.valid:
        for e in range(ELEM_N):
            sim_print(
                f"pad {pad_got} element {e} {pad_value.data.frag[e][0]} "
                f"{pad_value.data.frag[e][1]} {pad_value.data.frag[e][2]} "
                f"u8 {pad_value_u8.data.frag[e]}",
                debug=True,
            )
        if pad_got == 0:
            for e in range(ELEM_N):
                for j in range(3):
                    sim_assert(
                        pad_value.data.frag[e][j] == e * 3 + j + 1,
                        "zero_pad full value mismatch",
                    )
                sim_assert(pad_value_u8.data.frag[e] == e + 1, "uint8_t full mismatch")
        else:
            # The short packet's two elements (beat 3), then zeros.
            for e in range(2):
                for j in range(3):
                    sim_assert(
                        pad_value.data.frag[e][j] == 3 + e * 3 + j,
                        "zero_pad short value mismatch",
                    )
                sim_assert(pad_value_u8.data.frag[e] == 7 + e, "uint8_t short mismatch")
            for e in range(2, ELEM_N):
                for j in range(3):
                    sim_assert(
                        pad_value.data.frag[e][j] == 0, "zero_pad element not zeroed"
                    )
                sim_assert(pad_value_u8.data.frag[e] == 0, "uint8_t element not zeroed")
        pad_got += 1

    if count == END:
        sim_assert(got == NUM_VALUES, "loopback values missing")
        sim_assert(pad_got == 2, "zero_pad values missing")
        sim_finish()
    count += 1
    return kept.data[N - 1][3]
