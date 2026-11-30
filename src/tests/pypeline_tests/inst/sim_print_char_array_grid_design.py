# pyright: reportInvalidTypeForm=none
"""Reproduce invalid VHDL when sim_print interpolates a whole character grid."""

from pypeline import MAIN, char_t, sim_finish, sim_print


@MAIN
def print_grid():
    grid: char_t[2][4] = [[65, 66, 0, 0], [67, 68, 0, 0]]
    sim_print(f"grid=<{grid}>", debug=True)
    sim_finish()
