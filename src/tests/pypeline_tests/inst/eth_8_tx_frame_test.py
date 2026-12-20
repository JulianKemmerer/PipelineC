# pyright: reportInvalidTypeForm=none
"""net/eth_8.py + net/rmii_eth_mac.py -- the bytes of the frames the pico-ice
i2s_rx_eth_tx example sends.

A device on the other end of the Ethernet link decodes these frames and cannot
change, so the bytes are checked against a frame built here from the format,
not from the hardware's own types. The chain under test is the example's:
sample pair -> make_type_to_axis -> eth_8_tx -> rmii_tx_mac. The dibits the
MAC outputs are put back together into bytes and compared to:

  preamble 55 x7, SFD D5, destination MAC, source MAC, ethertype FFFF,
  the 8 payload bytes (left then right sample, each int32 little endian),
  zero padding up to a 46 byte payload, then zlib.crc32 of everything after
  the SFD, least significant byte first.

Native simulation, one clock (the async FIFOs of the example are not in this
chain). Run: pypeline_sim.py eth_8_tx_frame_test.py --run 4000
"""

import os
import sys
import zlib

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

from pypeline import (
    MAIN,
    Feedback,
    Reg,
    final,
    hs_xfer,
    sim_finish,
    sim_output,
    uint1_t,
    uint8_t,
    uint32_t,
)

from axi.type_axis import make_type_to_axis
from i2s.i2s_32b import i2s_sample_in_mem_t
from net.eth import eth_header_t
from net.eth_8 import axis8_if_t, eth8_frame_if_t, eth_8_tx
from net.rmii_eth_mac import rmii_tx_mac

FPGA_MAC = 0xA0B1C2D3E4F5
# Negative and positive, full scale and small, so every byte lane differs
SAMPLES = [(-2, 0x7FFFFF), (0x123456, -8388608), (-1, 1)]

to_axis = make_type_to_axis(i2s_sample_in_mem_t, 1)

EXPECTED = []
for _l, _r in SAMPLES:
    _payload = i2s_sample_in_mem_t.to_bytes(i2s_sample_in_mem_t(l=_l, r=_r))
    _body = bytes.fromhex("%012X" % FPGA_MAC) + bytes(6) + b"\xff\xff" + _payload
    _body += bytes(60 - len(_body))  # pad to a 46 byte payload (60 byte frame)
    EXPECTED.append(
        bytes([0x55] * 7 + [0xD5]) + _body + zlib.crc32(_body).to_bytes(4, "little")
    )

# The frames captured from the MAC's output, in this process
STATE = {"bits": [], "active": False, "frames": []}


@sim_output
def capture(valid, data):
    if valid:
        STATE["active"] = True
        STATE["bits"].extend([int(data) & 1, (int(data) >> 1) & 1])  # LSBs first
    elif STATE["active"]:
        bits = STATE["bits"]
        STATE["frames"].append(
            bytes(
                sum(bits[8 * i + b] << b for b in range(8))
                for i in range(len(bits) // 8)
            )
        )
        STATE["bits"] = []
        STATE["active"] = False


@final
def check():
    frames = STATE["frames"]
    assert len(frames) == len(
        EXPECTED
    ), f"{len(frames)} frames, expected {len(EXPECTED)}"
    for i, expected in enumerate(EXPECTED):
        assert (
            frames[i] == expected
        ), f"frame {i}:\n got {frames[i].hex()}\n exp {expected.hex()}"
    print(
        f"eth_8_tx_frame_test: {len(EXPECTED)} frames of {len(EXPECTED[0])} bytes match"
    )


@MAIN
def eth_8_tx_frame_test():
    cycles: Reg[uint32_t]
    sent: Reg[uint8_t]
    mac_ready: Feedback[uint1_t]
    axis_ready: Feedback[uint1_t]

    # Sample source: one pair per frame, the next one when the last is taken
    s: i2s_sample_in_mem_t
    if sent == 0:
        s = i2s_sample_in_mem_t(l=SAMPLES[0][0], r=SAMPLES[0][1])
    elif sent == 1:
        s = i2s_sample_in_mem_t(l=SAMPLES[1][0], r=SAMPLES[1][1])
    else:
        s = i2s_sample_in_mem_t(l=SAMPLES[2][0], r=SAMPLES[2][1])
    in_stream: to_axis.in_if_t.stream_t
    in_stream.data.frag = s
    in_stream.data.eod[0] = 0
    in_stream.valid = sent < len(SAMPLES)

    ax = to_axis(to_axis.in_if_t.fwd_t(in_stream), to_axis.axis_fb_t(axis_ready))
    if hs_xfer(in_stream, ax.stream_in_if):
        sent += 1

    # Frame: constant header, payload bytes from the serializer
    frame: eth8_frame_if_t.stream_t
    frame.data.header = eth_header_t(src_mac=0, dst_mac=FPGA_MAC, ethertype=0xFFFF)
    frame.data.payload = ax.axis_out_if.stream.data
    frame.valid = ax.axis_out_if.stream.valid
    eth = eth_8_tx(eth8_frame_if_t.fwd_t(frame), axis8_if_t.fb_t(mac_ready))
    axis_ready = eth.frame_if.ready

    mac = rmii_tx_mac(eth.mac_axis_if)
    mac_ready = mac.axis_in_if.ready
    capture(mac.rmii_tx.valid, mac.rmii_tx.data)

    cycles += 1
    if cycles == 1800:
        sim_finish()
