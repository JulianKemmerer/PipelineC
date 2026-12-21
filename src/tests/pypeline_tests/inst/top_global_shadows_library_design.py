"""A top-file binding must not replace a generated RAM's module globals.

Use -D SHADOW_CORE=0 as a control: with the binding absent, the same design
elaborates. With the binding, the compiler cannot resolve the RAM wrapper's
call to its generated module's CORE function.
"""

from pypeline import *

from stream.stream_ram import make_stream_ram

# The design's setting is unrelated to the library's generated callable.
SHADOW_CORE = param("SHADOW_CORE", True)
if SHADOW_CORE:
    CORE = 0

# The generated wrapper calls a function bound to CORE in its own module.
ram = make_stream_ram(uint8_t, 8, ports=("r",), read_latency=1)


@MAIN
def read_word(addr: ram.addr_t) -> uint8_t:
    rv = ram(
        r_req_if=ram.r.req_if_t.fwd_t(
            ram.r.req_if_t.stream_t(ram.r.req_t(addr), valid=1)
        ),
        r_resp_if=ram.r.resp_if_t.fb_t(ready=1),
    )
    return rv.r_resp_if.stream.data.rd_data
