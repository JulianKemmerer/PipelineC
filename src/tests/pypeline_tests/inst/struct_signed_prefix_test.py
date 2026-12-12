"""A record whose name starts with 'signed_' is not a VHDL signed (#383).

The FIFO serializes signed_payload_t, so its to/from std_logic_vector
conversion must be the record's own helper, not signed()/std_logic_vector().
Pushes a fixed table through the FIFO and checks the order and values it pops.

Registered in build_report_tests.py: `--comb --sim --cocotb --ghdl` (needs GHDL). Native
sim alone passes without the fix; GHDL analysis fails.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]
from pypeline import (
    Input,
    MAIN,
    NamedTuple,
    Reg,
    make_reset,
    sim_assert,
    sim_finish,
    struct,
    uint1_t,
    uint16_t,
    uint32_t,
)
from fifo import make_fifo

STIMULUS = [10, 300, 65535]
NUM_VALUES = len(STIMULUS)


@struct
class signed_payload_t(NamedTuple):
    value: uint16_t


fifo = make_fifo(signed_payload_t, 4)

rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def signed_prefix_main():
    push_idx: Reg[uint32_t]
    pop_idx: Reg[uint32_t]
    values: uint16_t[NUM_VALUES] = STIMULUS

    # Push everything first, then pop it all back.
    do_push: uint1_t = push_idx < NUM_VALUES
    do_pop: uint1_t = ~do_push

    data_in: signed_payload_t = signed_payload_t(0)
    if do_push:
        data_in = signed_payload_t(values[push_idx])

    fifo_out: fifo.return_t = fifo(do_pop, data_in, do_push)

    if do_push & fifo_out.data_in_ready:
        push_idx = push_idx + 1

    if do_pop & fifo_out.data_out_valid:
        sim_assert(
            fifo_out.data_out.value == values[pop_idx],
            f"signed_prefix: pop {pop_idx} got {fifo_out.data_out.value}",
        )
        if pop_idx == NUM_VALUES - 1:
            sim_finish()
        pop_idx = pop_idx + 1
