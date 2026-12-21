"""An area-optimized combinational core between two elastic registers."""
from pypeline import (
    AUTO_COMB_AREA_OPT, Feedback, NamedTuple, hw_arg_types, hw_return_type, hw_func,
    struct, uint1_t,
)
from stream import make_stream_interface
from stream.skid_buffer import make_skid_buffer


def make_stream_auto_comb_area_opt(func):
    """Return the stream function with .return_t; latency 2, unstalled II 1.

    Both boundaries are registered. The ready path is combinational through
    occupancy logic, and never through the computation. Each boundary holds
    its data and valid bit until the following stage can accept it.
    """
    tag = func if type(func) is AUTO_COMB_AREA_OPT else AUTO_COMB_AREA_OPT(func)
    return _make_stream_auto_comb(tag)


def _make_stream_auto_comb(tag):
    """Shared elastic shell; the passed tag determines the optimization."""
    (in_type,) = hw_arg_types(tag)
    out_type = hw_return_type(tag)
    in_if_t = make_stream_interface(in_type)
    out_if_t = make_stream_interface(out_type)
    # The boundary registers: one-slot skid buffers that cut the data and
    # valid paths, whose ready is combinational through occupancy.
    input_reg = make_skid_buffer(in_if_t, mode="forward")
    output_reg = make_skid_buffer(out_if_t, mode="forward")

    @struct
    class stream_auto_comb_opt_t(NamedTuple):
        stream_in_if: in_if_t.fb_t
        stream_out_if: out_if_t.fwd_t

    @hw_func
    def stream_auto_comb_opt(
        stream_in_if: in_if_t.fwd_t, stream_out_if: out_if_t.fb_t
    ) -> stream_auto_comb_opt_t:
        o: stream_auto_comb_opt_t
        output_ready: Feedback[uint1_t]
        # The input register, the computation, then the output register.
        inputs = input_reg(stream_in_if, in_if_t.fb_t(output_ready))
        computed: out_if_t.stream_t
        computed.data = tag(inputs.stream_out_if.stream.data)
        computed.valid = inputs.stream_out_if.stream.valid
        outputs = output_reg(out_if_t.fwd_t(computed), stream_out_if)
        output_ready = outputs.stream_in_if.ready
        o.stream_in_if = inputs.stream_in_if
        o.stream_out_if = outputs.stream_out_if
        return o

    stream_auto_comb_opt.comb_opt = tag
    stream_auto_comb_opt.latency = 2
    stream_auto_comb_opt.in_if_t = in_if_t
    stream_auto_comb_opt.out_if_t = out_if_t
    stream_auto_comb_opt.in_fwd_t = in_if_t.fwd_t
    stream_auto_comb_opt.in_fb_t = in_if_t.fb_t
    stream_auto_comb_opt.out_fwd_t = out_if_t.fwd_t
    stream_auto_comb_opt.out_fb_t = out_if_t.fb_t
    return stream_auto_comb_opt
