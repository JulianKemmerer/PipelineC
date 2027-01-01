"""An enum that nothing has written is its first member, which need not be 0: a
register, a local, a struct's field and a global wire. A RAM starts as zero bits
instead, even where that is no member. An empty FIFO's output, a pipeline stage, an
undriven input and a Feedback start undefined in hardware, which prints as 0: those are
only printed, for the comparison with GHDL."""

from fifo import make_fifo
from ram import make_ram

from pypeline import *


@enum
class mode_t:
    FAST = 1
    SLOW = 2


@struct
class job_t(NamedTuple):
    arg: uint8_t
    mode: mode_t


rst: Input[uint1_t] = make_reset()
undriven: Input[mode_t]
write_only_wire: Wire[mode_t]
read_back_wire: Wire[mode_t]
pipeline_wire: Wire[job_t]


@hw_func
def add_five(x: job_t) -> job_t:
    return job_t(arg=x.arg + 5, mode=x.mode)


@hw_func
def add_five_to_wire(x: job_t) -> uint8_t:
    pipeline_wire = job_t(arg=x.arg + 5, mode=x.mode)
    return x.arg + 5


@pipeline_latency(1)
@hw_func
def delay(x: uint8_t) -> uint8_t:
    held: Reg[uint8_t]
    rv: uint8_t = held
    held = x
    return rv


@hw_func
def delay_arg(x: job_t) -> job_t:
    return job_t(arg=delay(x.arg), mode=x.mode)


enum_ram = make_ram(mode_t, 4, ports=("w", "r"), read_latency=0)
struct_ram = make_ram(job_t, 4, ports=("rw",), read_latency=1, init={1: {"arg": 3}})
job_fifo = make_fifo(job_t, 4)
PIPELINED = AUTO_PIPELINE(add_five, latency=2)
WIRE_PIPELINED = AUTO_PIPELINE(add_five_to_wire, latency=2)


@MAIN
def main():
    count: Reg[uint8_t]
    register: Reg[mode_t]
    job: Reg[job_t]
    local: mode_t

    is_slow: uint1_t = count == 1
    sim_assert(register == mode_t.FAST, "register")
    sim_assert(job.mode == mode_t.FAST, "struct field")
    sim_assert(local == mode_t.FAST, "local")
    if is_slow:
        write_only_wire = mode_t.SLOW
        read_back_wire = mode_t.SLOW
    sim_assert((read_back_wire == mode_t.SLOW) == is_slow, "global wire read back")

    sim_print(f"{count} {is_slow}", debug=True)
    if count == 4:
        sim_finish()
    count += 1


@MAIN
def reader():
    count: Reg[uint8_t]
    is_slow: uint1_t = count == 1
    sim_assert((write_only_wire == mode_t.SLOW) == is_slow, "global wire written")
    sim_assert((write_only_wire == mode_t.FAST) == (count != 1), "global wire default")
    count += 1


@MAIN
def memories():
    count: Reg[uint8_t]
    slow: job_t = job_t(arg=count, mode=mode_t.SLOW)

    of_enum = enum_ram(
        w=enum_ram.w.in_t(addr=0, wr_data=mode_t.SLOW, wr_en=count == 1, valid=1),
        r=enum_ram.r.in_t(addr=0, valid=1),
    )
    enum_word: uint8_t = of_enum.r.rd_data
    if count > 1:
        sim_assert(enum_word == mode_t.SLOW, "written RAM of an enum")
    else:
        sim_assert(enum_word == 0, "RAM of an enum")

    of_struct = struct_ram(rw=struct_ram.rw.in_t(addr=count, wr_en=0, valid=1))
    word: job_t = of_struct.rw.rd_data
    word_mode: uint8_t = word.mode
    if count == 2:
        sim_assert(word_mode == mode_t.FAST, "init that leaves the mode out")
    else:
        sim_assert(word_mode == 0, "RAM of a struct")

    queue = job_fifo(ready_for_data_out=1, data_in=slow, data_in_valid=count == 0)
    queue_mode: uint8_t = queue.data_out.mode
    if queue.data_out_valid:
        sim_assert(queue_mode == mode_t.SLOW, "FIFO")
    sim_print(f"{count} {enum_word} {word.arg} {word_mode} {queue_mode}", debug=True)
    count += 1


@MAIN
def pipelines():
    count: Reg[uint8_t]
    slow: job_t = job_t(arg=count, mode=mode_t.SLOW)
    result: job_t = PIPELINED(slow)
    result_mode: uint8_t = result.mode
    wire_result: uint8_t = WIRE_PIPELINED(slow)
    wire_mode: uint8_t = pipeline_wire.mode
    aligned: job_t = delay_arg(slow)
    aligned_mode: uint8_t = aligned.mode
    sim_print(
        f"{count} {result_mode} {wire_result} {wire_mode} {aligned_mode}", debug=True
    )
    count += 1


@MAIN(reset=rst, reset_registers="all")
def reset_pipelines():
    """The reset in cycle 0 makes the stages the first member."""
    count: Reg[uint8_t, NO_RESET]
    slow: job_t = job_t(arg=count, mode=mode_t.SLOW)
    result: job_t = PIPELINED(slow)
    result_mode: uint8_t = result.mode
    aligned: job_t = delay_arg(slow)
    aligned_mode: uint8_t = aligned.mode
    if count == 1:
        sim_assert(result_mode == mode_t.FAST, "AUTO_PIPELINE after a reset")
        sim_assert(aligned_mode == mode_t.FAST, "alignment stage after a reset")
    sim_print(f"{count} {result_mode} {aligned_mode}", debug=True)
    count += 1


@MAIN
def inputs(port: mode_t):
    count: Reg[uint8_t]
    loop: Feedback[mode_t]
    input_value: uint8_t = undriven
    port_value: uint8_t = port
    loop_value: uint8_t = loop
    if count == 1:
        loop = mode_t.SLOW
    sim_print(f"{count} {input_value} {port_value} {loop_value}", debug=True)
    count += 1
