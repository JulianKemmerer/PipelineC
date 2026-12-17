# pyright: reportInvalidTypeForm=none
"""Building ethernet frames from an 8 bit AXI-Stream payload, ported from old
PipelineC's `include/net/eth_8.h` (the TX half, `eth_8_tx`, the only half
the pico-ice i2s_rx_eth_tx design uses).

`eth_8_tx` turns a header and a stream of payload bytes into the byte stream
a MAC takes: destination MAC, source MAC, ethertype, the payload, then zero
padding up to the 46 byte minimum payload (64 byte minimum frame, with its
14 byte header and 4 byte FCS). MAC addresses go out most significant byte
first. Both are stream interface ports: `frame_if` takes the frame, whose
header comes with each payload byte, and `mac_axis_if` waits for the MAC's
ready.

The old PipelineC wiki page for ethernet is
https://github.com/JulianKemmerer/PipelineC/wiki/Example:-Ethernet (its MAC is a
Xilinx IP core; the RMII MAC of `net/rmii_eth_mac.py` is the open one).

This module takes the old C names for the 8 bit AXI-Stream types: `axis8_t` is
`stream(axis8_t)` of the C code, and `axis8_data_t` its payload, `axis8_t`
itself in C (tdata, tkeep and tlast). `axis8_if_t` adds the ready. In
Pypeline's AXIS types (`axi/axis.py`), tdata[0] is `.data.frag.data[0]`,
tkeep[0] is `.data.frag.keep[0]` and tlast is `.data.eod[0]`.
"""

from enum import auto
from typing import NamedTuple

from pypeline import (
    PypelineEnum,
    Reg,
    enum,
    hw_func,
    struct,
    uint1_t,
    uint6_t,
    uint8_t,
    uint48_t,
)

from kept_data_bus import make_kept_data_bus_t
from ndarray import make_ndarray_fragment_t
from stream import make_stream_interface, make_stream_t

from net.eth import ETHERTYPE_LEN, MAC_LEN, eth_header_t

# One byte per beat AXI-Stream payload: tdata, tkeep and tlast
axis8_data_t = make_ndarray_fragment_t(make_kept_data_bus_t(uint8_t, 1), 1)
# The same with valid, the type of axi.axis.make_axis_t(1)
axis8_t = make_stream_t(axis8_data_t)
# And with ready: a port's halves, whose .stream_t is axis8_t
axis8_if_t = make_stream_interface(axis8_data_t)


@struct
class eth8_frame_t(NamedTuple):
    header: eth_header_t
    payload: axis8_data_t
    start_of_payload: uint1_t


# A frame stream port, with ready
eth8_frame_if_t = make_stream_interface(eth8_frame_t)


# FSM states for 8b wide ethernet
@enum
class eth8_state_t(PypelineEnum):
    IDLE_DST_MAC = auto()
    SRC_MAC = auto()
    LEN_TYPE = auto()
    PAYLOAD = auto()
    PADDING = auto()


# 8b TX FSM
@struct
class eth_8_tx_t(NamedTuple):
    frame_if: eth8_frame_if_t.fb_t
    mac_axis_if: axis8_if_t.fwd_t


@hw_func
def eth_8_tx(
    frame_if: eth8_frame_if_t.fwd_t, mac_axis_if: axis8_if_t.fb_t
) -> eth_8_tx_t:
    # State regs
    state: Reg[eth8_state_t]
    header: Reg[eth_header_t]
    counter: Reg[uint6_t]

    # Default no payload, not ready
    o: eth_8_tx_t
    o.mac_axis_if.stream.data.frag.keep[0] = 1
    o.mac_axis_if.stream.valid = 0
    o.frame_if.ready = 0
    # Count payload bytes for min size
    undersized_payload: uint1_t = counter < ((64 - (14 + 4)) - 1)

    # FSM using counter to build bytes of each ethernet field
    # MAC+LEN/TYPE MSBs are first, shift from top
    match state:
        case eth8_state_t.IDLE_DST_MAC:
            # Wait for frame to TX
            if frame_if.stream.valid:
                if counter == 0:
                    header = frame_if.stream.data.header
                o.mac_axis_if.stream.valid = 1
                dst_mac: uint48_t = header.dst_mac
                o.mac_axis_if.stream.data.frag.data[0] = dst_mac[47:40]
                if mac_axis_if.ready:
                    header.dst_mac = header.dst_mac << 8
                    if counter == (MAC_LEN - 1):
                        state = eth8_state_t.SRC_MAC
                        counter = 0
                    else:
                        counter += 1
        case eth8_state_t.SRC_MAC:
            o.mac_axis_if.stream.valid = 1
            src_mac: uint48_t = header.src_mac
            o.mac_axis_if.stream.data.frag.data[0] = src_mac[47:40]
            if mac_axis_if.ready:
                header.src_mac = header.src_mac << 8
                if counter == (MAC_LEN - 1):
                    state = eth8_state_t.LEN_TYPE
                    counter = 0
                else:
                    counter += 1
        case eth8_state_t.LEN_TYPE:
            o.mac_axis_if.stream.valid = 1
            o.mac_axis_if.stream.data.frag.data[0] = header.ethertype[15:8]
            if mac_axis_if.ready:
                header.ethertype = header.ethertype << 8
                if counter == (ETHERTYPE_LEN - 1):
                    state = eth8_state_t.PAYLOAD
                    counter = 0
                else:
                    counter += 1
        # Pass through payload bytes
        case eth8_state_t.PAYLOAD:
            # Output
            o.mac_axis_if.stream.data = frame_if.stream.data.payload
            # tlast let through if not undersized
            if undersized_payload:
                o.mac_axis_if.stream.data.eod[0] = 0
            else:
                o.mac_axis_if.stream.data.eod[0] = frame_if.stream.data.payload.eod[0]
            o.mac_axis_if.stream.valid = frame_if.stream.valid
            o.frame_if.ready = mac_axis_if.ready
            if o.mac_axis_if.stream.valid & mac_axis_if.ready:
                if frame_if.stream.data.payload.eod[0]:
                    # Add padding after user frame payload?
                    if undersized_payload:
                        state = eth8_state_t.PADDING
                    else:
                        state = eth8_state_t.IDLE_DST_MAC
                        counter = 0
                if undersized_payload:
                    counter += 1
        # Zeros for extra padding as needed
        case eth8_state_t.PADDING:
            o.mac_axis_if.stream.data.frag.data[0] = 0
            o.mac_axis_if.stream.data.eod[0] = ~undersized_payload
            o.mac_axis_if.stream.valid = 1
            if o.mac_axis_if.stream.valid & mac_axis_if.ready:
                counter += 1
                if o.mac_axis_if.stream.data.eod[0]:
                    state = eth8_state_t.IDLE_DST_MAC
                    counter = 0
    return o
