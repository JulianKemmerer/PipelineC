"""Known issue #432: a wire of an array of interfaces, `Wire[iface[N]]`, fails
with misleading errors.

`Wire[iface]` means `Wire[iface.wire_t]` (pypeline._wire_ann_inner_ctype, and
PY_TO_LOGIC._discover_global_wires), but an array of an interface is not
substituted, so the wire's elements are the interface class itself. Native
simulation stops with `KeyError: Feedback[uint1_t]`, and elaboration with
"'stream_if_t' has no field 'stream'". The spelled-out form,
`Wire[chan_if_t.wire_t[2]]`, works in both.

Two producer MAINs each drive one element's stream, and a consumer MAIN drives
every element's ready and checks the data. The intended behavior: it builds
like the spelled-out form, and native simulation and GHDL print the same
values. Registered in known_issues_tests.py as
interface_array_wire_known_issue (pypeline_sim_debug, native against GHDL,
expect_fail=True). Inventory: issues_inventory.md#issue-432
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
