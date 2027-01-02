"""`--sim --pins` uses simulation context for its first elaboration only."""

from pypeline import *

PART("ICE40UP5K-SG48")
clock = make_clock(12.0, name="context_pins")
clock_pin: Input[uint1_t] = clock
mode_out: Output[uint1_t]
toggle_out: Output[uint1_t]


@MAIN(clock)
def main():
    toggle: Reg[uint1_t]
    mode_out = context.is_sim
    toggle_out = toggle
    toggle = ~toggle
    if context.is_sim:
        sim_print("CONTEXT_SIM_TRUE")
        sim_finish()
