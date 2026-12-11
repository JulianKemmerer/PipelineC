"""Records named like VHDL scalars are not VHDL scalars (#383).

The FIFO serializes signed_payload_t, which nests unsigned_word_t and
std_logic_vector_word_t, so each record's to/from std_logic_vector conversion
must be its own helper, not signed(), unsigned() or a plain std_logic_vector.
Pushes a fixed table through the FIFO and checks the order and values it pops.

Registered in native_vs_vhdl_sim_tests.py's COMB_TEST_FILES
(struct_signed_prefix_test_comb: native against GHDL). Native sim alone passes
without the fix; GHDL analysis fails.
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
    sim_print,
    struct,
    uint1_t,
    uint8_t,
    uint16_t,
    uint32_t,
)

from fifo import make_fifo

STIMULUS = [10, 300, 65535]
WORDS = [7, 4096, 1]
TAGS = [0xA5, 0x00, 0xFF]
NUM_VALUES = len(STIMULUS)


@struct
class unsigned_word_t(NamedTuple):
    value: uint16_t


@struct
class std_logic_vector_word_t(NamedTuple):
    value: uint8_t


@struct
class signed_payload_t(NamedTuple):
    value: uint16_t
    word: unsigned_word_t
    tag: std_logic_vector_word_t


fifo = make_fifo(signed_payload_t, 4)

rst: Input[uint1_t] = make_reset()


@MAIN(reset=rst, reset_registers="all")
def signed_prefix_main():
    push_idx: Reg[uint32_t]
    pop_idx: Reg[uint32_t]
    values: uint16_t[NUM_VALUES] = STIMULUS
    words: uint16_t[NUM_VALUES] = WORDS
    tags: uint8_t[NUM_VALUES] = TAGS

    # Push everything first, then pop it all back.
    do_push: uint1_t = push_idx < NUM_VALUES
    do_pop: uint1_t = ~do_push

    data_in: signed_payload_t = signed_payload_t(
        0, unsigned_word_t(0), std_logic_vector_word_t(0)
    )
    if do_push:
        data_in = signed_payload_t(
            values[push_idx],
            unsigned_word_t(words[push_idx]),
            std_logic_vector_word_t(tags[push_idx]),
        )

    fifo_out: fifo.return_t = fifo(do_pop, data_in, do_push)

    if do_push & fifo_out.data_in_ready:
        push_idx = push_idx + 1

    if do_pop & fifo_out.data_out_valid:
        out: signed_payload_t = fifo_out.data_out
        sim_print(
            f"pop {pop_idx}: value={out.value} word={out.word.value} tag={out.tag.value}",
            debug=True,
        )
        sim_assert(
            out.value == values[pop_idx],
            f"signed_prefix: pop {pop_idx} value {out.value}",
        )
        sim_assert(
            out.word.value == words[pop_idx],
            f"signed_prefix: pop {pop_idx} word {out.word.value}",
        )
        sim_assert(
            out.tag.value == tags[pop_idx],
            f"signed_prefix: pop {pop_idx} tag {out.tag.value}",
        )
        if pop_idx == NUM_VALUES - 1:
            sim_finish()
        pop_idx = pop_idx + 1
