"""`--sim --pins` uses simulation context for its first elaboration only."""

from pypeline import *

clock = make_clock(25.0, name="context_pins")
mode_out: Output[uint1_t]


@MAIN(clock)
def main():
    mode_out = context.is_sim
    if context.is_sim:
        sim_print("CONTEXT_SIM_TRUE")
        sim_finish()
