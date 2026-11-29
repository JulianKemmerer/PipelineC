# pyright: reportInvalidTypeForm=none
"""Sample pairs as 32 bit aligned values, ported from old PipelineC's
`include/i2s/i2s_32b.h`: the type that is transmitted, and the conversion
from the 24 bit samples.

The bytes of `i2s_sample_in_mem_t` are what another device decodes (the old
`examples/stream_soc/eth_to_i2s` receiver reads them from Ethernet frames), so
the layout is checked below at import. Pypeline packs a struct like old
PipelineC's generated `_to_bytes`: fields in declaration order, each field
little endian, no padding. A narrower field type (int24_t) would pack to
3 bytes and break the receiver.
"""

from typing import NamedTuple

from pypeline import byte_length, hw_func, int32_t, struct, type_to_bytes

from i2s.i2s_samples import i2s_samples_t


# Unpacked, aligned, easy to debug samples data as laid out in memory
@struct
class i2s_sample_in_mem_t(NamedTuple):
    l: int32_t
    r: int32_t


def i2s_samples_in_mem(samples: i2s_samples_t) -> i2s_sample_in_mem_t:
    rv: i2s_sample_in_mem_t
    rv.l = samples.l_data.qmn  # sign extended
    rv.r = samples.r_data.qmn
    return rv


# The wire format: 8 bytes, left then right, each int32 little endian
assert byte_length(i2s_sample_in_mem_t) == 8
assert type_to_bytes(
    i2s_sample_in_mem_t, i2s_sample_in_mem_t(l=-2, r=0x7FFFFF)
) == bytes(
    [0xFE, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0x00]
), "i2s_sample_in_mem_t bytes changed: the receiving device decodes them"
