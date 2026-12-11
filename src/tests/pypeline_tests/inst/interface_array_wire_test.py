"""A wire of an array of interfaces, `Wire[iface[N]]`, is a wire of an array of
the interface's `.wire_t`, as `Wire[iface]` is `Wire[iface.wire_t]`
(pypeline._wire_ann_inner_ctype, which PY_TO_LOGIC._discover_global_wires
calls too).

Two producer MAINs each drive one element's stream, and a consumer MAIN drives
every element's ready and checks the data. Before the array was substituted,
its elements were the interface class itself: native simulation stopped with
`KeyError: Feedback[uint1_t]`, and elaboration with "'stream_if_t' has no
field 'stream'". Registered in native_vs_vhdl_sim_tests.py's COMB_TEST_FILES
(interface_array_wire_test_comb: native against GHDL).
"""

from pypeline import *

from stream import make_stream_interface

chan_if_t = make_stream_interface(uint8_t)

# One stream interface per producer; the consumer drives each ready.
chans: Wire[chan_if_t[2]]


@MAIN
def producer0():
    chans[0].stream.data = 5
    chans[0].stream.valid = 1


@MAIN
def producer1():
    chans[1].stream.data = 6
    chans[1].stream.valid = 1


@MAIN
def consumer():
    cycle: Reg[uint8_t]
    cycle += 1
    for i in range(2):
        chans[i].ready = 1
    total: uint8_t = chans[0].stream.data + chans[1].stream.data
    sim_print(f"cycle={cycle} total={total} ready0={chans[0].ready}", debug=True)
    sim_assert(total == 11, "both producers' data arrive")
    if cycle == 3:
        sim_finish()
