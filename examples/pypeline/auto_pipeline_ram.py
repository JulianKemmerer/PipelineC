# pyright: reportInvalidTypeForm=none
"""64K x 32 block RAM with independent valid/ready write/read ports.

Build: src/pypelinec examples/pypeline/auto_pipeline_ram.py --out_dir <scratch>
Issue dependent reads after a write acknowledgement, or wait the reported
read_after_write_gap enabled clocks between accepted requests.
"""

from pypeline import MAIN, SYN_TOOL, Input, make_reset, uint1_t, uint32_t
from stream.stream_ram import make_stream_auto_pipeline_ram

SYN_TOOL("open_tools")
memory = make_stream_auto_pipeline_ram(
    uint32_t,
    65536,
    ports=("w", "r"),
    max_latency=9,
)

write_req_t = memory.w.req_if_t.fwd_t
write_resp_t = memory.w.resp_if_t.fb_t
read_req_t = memory.r.req_if_t.fwd_t
read_resp_t = memory.r.resp_if_t.fb_t


# Synchronous reset input, active high: cancels the requests in flight and
# empties the response queues; the memory keeps its contents
rst: Input[uint1_t] = make_reset()


@MAIN(120.0, reset=rst, reset_registers="all")
def auto_pipeline_ram(
    w_req_if: write_req_t,
    w_resp_if: write_resp_t,
    r_req_if: read_req_t,
    r_resp_if: read_resp_t,
) -> memory.return_t:
    return memory(w_req_if, w_resp_if, r_req_if, r_resp_if)
