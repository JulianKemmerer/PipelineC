# pyright: reportInvalidTypeForm=none
"""I2S stereo sample types, ported from old PipelineC's
`examples/arty/src/i2s/i2s_samples.h` and the `q0_23_t` struct of
`include/fixed/q0_23.h`.

A sample is a signed 24-bit Q0.23 fixed point value. Left and right samples
travel together as one `i2s_samples_t`, in a stream port of
`i2s_samples_if_t` (data, valid and ready).
"""

from typing import NamedTuple

from pypeline import int24_t, struct

from stream import make_stream_interface, make_stream_t

# Bits in one channel's I2S sample
SAMPLE_BITWIDTH = 24


@struct
class q0_23_t(NamedTuple):
    qmn: int24_t  # the fixed point value as an integer, scaled by 2^23


# I2S stereo sample pair
@struct
class i2s_samples_t(NamedTuple):
    l_data: q0_23_t
    r_data: q0_23_t


# Valid-only stream of sample pairs, old PipelineC's stream(i2s_samples_t)
i2s_samples_stream_t = make_stream_t(i2s_samples_t)
# A port of them, with ready: its .stream_t is i2s_samples_stream_t
i2s_samples_if_t = make_stream_interface(i2s_samples_t)
