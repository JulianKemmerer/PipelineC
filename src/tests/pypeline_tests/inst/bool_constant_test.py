"""A Python boolean parameter used as a hardware operand must emit a one-bit constant."""

from pypeline import *

# Vary the boolean value while retaining a runtime operand.
ENABLED = param("ENABLED", False)
ACTIVE = param("ACTIVE", True)


@hw_func
def masked(signal_bit: uint1_t) -> uint1_t:
    return ENABLED & signal_bit


@MAIN
def check_bits():
    signal_bit: Reg[uint1_t] = True
    states: Reg[uint1_t[2]] = [False, True]
    off: uint1_t = masked(signal_bit)
    on: uint1_t = ACTIVE & signal_bit
    literal: uint1_t = (True & signal_bit) | False
    sim_bit: uint1_t = context.is_sim & signal_bit
    sim_assert(off == 0, "false parameter")
    sim_assert(on == signal_bit, "true parameter")
    sim_assert(literal == signal_bit, "boolean literals")
    sim_assert(sim_bit == signal_bit, "simulation flag")
    sim_assert(states[0] == 0 and states[1] == 1, "boolean array initializer")
    sim_print(
        f"bit={signal_bit} off={off} on={on} literal={literal} sim={sim_bit}",
        debug=True,
    )
    if signal_bit == 0:
        sim_finish()
    signal_bit = False
