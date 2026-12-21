# pyright: reportInvalidTypeForm=none
"""Cycle oracle: banked raw RAM, pure-caller alignment, and stalled streams."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
from pypeline import (
    MAIN,
    param,
    Reg,
    NamedTuple,
    hs_xfer,
    hw_func,
    struct,
    uint1_t,
    uint8_t,
    uint16_t,
    uint32_t,
    sim_assert,
    sim_print,
    sim_finish,
    Input,
    make_reset,
)
from ram import make_auto_pipeline_ram
from stream.stream_ram import make_stream_auto_pipeline_ram

L = param("AUTO_PIPELINE_RAM_LATENCY", 7)
constraints = (
    dict(start_latency=3, max_latency=3)
    if param("AUTO_PIPELINE_RAM_AUTO", False)
    else dict(latency=L)
)
raw = make_auto_pipeline_ram(uint32_t, 4096, ports=("w", "r"), **constraints)

dual = make_auto_pipeline_ram(
    uint32_t, 4096, ports=("rw", "rw"), byte_write_enables=True, **constraints
)

dual_in_t = dual.rw.in_t
stream = make_stream_auto_pipeline_ram(uint32_t, 4096, ports=("w", "r"), **constraints)
stream_t = stream.return_t
addr_t = raw.addr_t
wr_t, rd_t = raw.w.in_t, raw.r.in_t
wreq_t, rreq_t = stream.w.req_t, stream.r.req_t
wif_t, rif_t = stream.w.req_if_t.fwd_t, stream.r.req_if_t.fwd_t
wfb_t, rfb_t = stream.w.resp_if_t.fb_t, stream.r.resp_if_t.fb_t
wstream_t, rstream_t = stream.w.req_if_t.stream_t, stream.r.req_if_t.stream_t
stream_array = make_stream_auto_pipeline_ram(
    uint8_t, 8, ports=("r", "r"), latency=1, init=[3, 7, 11, 13]
)


@struct
class aligned_t(NamedTuple):
    data: uint32_t
    addr: addr_t
    valid: uint1_t


@hw_func
def aligned(w: wr_t, r: rd_t) -> aligned_t:
    result: raw.return_t = raw(w, r)
    out: aligned_t
    out.data = result.r.rd_data
    out.valid = result.r.valid
    out.addr = r.addr  # compiler must align this bypass with the RAM response
    return out


# Synchronous reset pin (pulsed in cycle 0 by the simulators): every @MAIN
# resets every register with it
rst: Input[uint1_t] = make_reset()


@MAIN(20.0, reset=rst, reset_registers="all")
def self_check_auto_pipeline_ram() -> uint32_t:
    tick: Reg[uint16_t]
    raw_cycle: Reg[uint16_t]
    written: Reg[uint8_t]
    requested: Reg[uint8_t]
    received: Reg[uint8_t]
    acks: Reg[uint8_t]
    checked: Reg[uint8_t]
    dual_checked: Reg[uint8_t]
    index: addr_t = addr_t(raw_cycle & 15)
    address: addr_t = index | ((index & 1) << 11)
    w: wr_t
    w.addr = address
    w.valid = (raw_cycle >= 8) & (raw_cycle < 24)
    w.wr_en = 1
    w.wr_data = uint32_t(index) + 100
    r: rd_t
    r.addr = address
    r.valid = (raw_cycle >= 48) & (raw_cycle < 64)
    raw_data: uint32_t = 0
    dual_data: uint32_t = 0
    # A conditional call gates CLOCK_ENABLE for every stage and memory write.
    if (tick & 3) != 1:
        d0: dual_in_t
        d1: dual_in_t
        d0.addr = address
        d1.addr = address ^ 1024
        d0.valid = w.valid | r.valid
        d1.valid = d0.valid
        d0.wr_data = 0x11223344
        d1.wr_data = 0xAABBCCDD
        d0.wr_en[0] = w.valid
        d0.wr_en[2] = w.valid
        d1.wr_en[1] = w.valid
        d1.wr_en[3] = w.valid
        two: dual.return_t = dual(rw=[d0, d1])
        if two.rw[0].valid & (two.rw[0].wr_en[0] == 0):
            sim_assert(two.rw[0].rd_data == 0x00220044, "dual port byte write lane 0")
            sim_assert(two.rw[1].rd_data == 0xAA00CC00, "dual port byte write lane 1")
            sim_assert(
                two.rw[1].addr == (two.rw[0].addr ^ 1024), "dual port response address"
            )
            high: uint16_t = two.rw[1].rd_data[31:16]
            low: uint16_t = two.rw[1].rd_data[15:0]
            sim_print(
                f"dual {two.rw[0].addr} {two.rw[0].rd_data} {high} {low}", debug=True
            )
            dual_checked += 1
        dual_data = two.rw[0].rd_data ^ two.rw[1].rd_data
        plain: aligned_t = aligned(w, r)
        raw_data = plain.data
        if plain.valid:
            sim_assert(
                plain.data == uint32_t(plain.addr & 15) + 100,
                "raw RAM read / alignment",
            )
            sim_print(f"raw {plain.addr} {plain.data}", debug=True)
            checked += 1
        raw_cycle += 1

    wi: wstream_t
    wi.data.addr = addr_t(written) | ((addr_t(written) & 1) << 11)
    wi.data.wr_data = uint32_t(written) + 100
    wi.data.wr_en = 1
    wi.valid = written < 16
    ri: rstream_t
    ri.data.addr = addr_t(requested) | ((addr_t(requested) & 1) << 11)
    ri.valid = (tick > 80) & (requested < 16)
    wo: uint1_t = (tick > 40) & uint1_t(tick & 1)
    ro: uint1_t = uint1_t((tick >> 1) & 1)
    streamed: stream_t = stream(
        w_req_if=wif_t(stream=wi),
        w_resp_if=wfb_t(ready=wo),
        r_req_if=rif_t(stream=ri),
        r_resp_if=rfb_t(ready=ro),
    )
    if hs_xfer(wi, streamed.w_req_if):
        written += 1
    if hs_xfer(ri, streamed.r_req_if):
        requested += 1
    if hs_xfer(streamed.w_resp_if, wo):
        sim_assert(
            streamed.w_resp_if.stream.data.wr_data == uint32_t(acks) + 100,
            "write ack order",
        )
        acks += 1
    if hs_xfer(streamed.r_resp_if, ro):
        sim_assert(
            streamed.r_resp_if.stream.data.rd_data == uint32_t(received) + 100,
            "stream read order",
        )
        sim_print(
            f"stream {received} {streamed.r_resp_if.stream.data.rd_data}", debug=True
        )
        received += 1
    if tick == 200:
        sim_assert(checked == 16, "raw response count")
        sim_assert(dual_checked == 16, "dual port response count")
        sim_assert(acks == 16, "write acknowledgement count")
        sim_assert(received == 16, "stream response count")
        sim_finish()
    tick += 1
    # Keep memory data observable during the synthesis-selected-plan test.
    return raw_data ^ dual_data ^ streamed.r_resp_if.stream.data.rd_data


@MAIN(20.0)
def self_check_auto_pipeline_ram_read_array() -> uint16_t:
    tick: Reg[uint8_t]
    req0: stream_array.r.req_if_t.stream_t
    req0.data.addr = 1
    req0.valid = 1
    req1: stream_array.r.req_if_t.stream_t
    req1.data.addr = 2
    req1.valid = 1
    result: stream_array.return_t = stream_array(
        r_req_if=[
            stream_array.r.req_if_t.fwd_t(stream=req0),
            stream_array.r.req_if_t.fwd_t(stream=req1),
        ],
        r_resp_if=[
            stream_array.r.resp_if_t.fb_t(ready=1),
            stream_array.r.resp_if_t.fb_t(ready=1),
        ],
    )
    if tick > 20:
        sim_assert(result.r_resp_if[0].stream.valid, "array read lane 0 valid")
        sim_assert(result.r_resp_if[1].stream.valid, "array read lane 1 valid")
        sim_assert(result.r_resp_if[0].stream.data.rd_data == 7, "array read lane 0")
        sim_assert(result.r_resp_if[1].stream.data.rd_data == 11, "array read lane 1")
        sim_print(
            f"stream array {result.r_resp_if[0].stream.data.rd_data} "
            f"{result.r_resp_if[1].stream.data.rd_data}",
            debug=True,
        )
    if tick == 200:
        sim_finish()
    tick += 1
    return uint16_t(result.r_resp_if[0].stream.data.rd_data) ^ uint16_t(
        result.r_resp_if[1].stream.data.rd_data
    )
