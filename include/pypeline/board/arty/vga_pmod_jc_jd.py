# pyright: reportInvalidTypeForm=none
"""
Arty A7 VGA PMOD — JC + JD connector pair.

Identical layer structure to vga_pmod_ja_jb.py; only the Output pin names differ.
Demonstrates 1-import-line connector swap:
  import board.arty.vga_pmod_ja_jb as board_vga   →   vga_pmod_ja_jb
  import board.arty.vga_pmod_jc_jd as board_vga   →   this file

The ports are arrays of single bits named as in Digilent's master .xdc, jc[0]
to jc[7] and jd[0] to jd[7].
"""

from pypeline import *
from vga.types import vga_12bpp_t
from pmod.types import pmod8_t

vga_pmod: Wire[vga_12bpp_t]

pmod_a_wire: Wire[pmod8_t]
pmod_b_wire: Wire[pmod8_t]

# ── Board Output pins, as in Digilent's master .xdc: jc[0] to jc[7] ─────────
# Bits 0 to 3 are the connector's pins 1 to 4, bits 4 to 7 its pins 7 to 10.
# Other @MAINs can drive the bits of jd that this module leaves alone.
jc: Output[uint1_t[8]]  # R[0-3] and B[0-3]
jd: Output[uint1_t[8]]  # G[0-3], HS and VS


@MAIN
def vga_to_pmod8():
    pmod_a_wire = pmod8_t(
        p1=vga_pmod.r[0],
        p2=vga_pmod.r[1],
        p3=vga_pmod.r[2],
        p4=vga_pmod.r[3],
        p5=vga_pmod.b[0],
        p6=vga_pmod.b[1],
        p7=vga_pmod.b[2],
        p8=vga_pmod.b[3],
    )
    pmod_b_wire = pmod8_t(
        p1=vga_pmod.g[0],
        p2=vga_pmod.g[1],
        p3=vga_pmod.g[2],
        p4=vga_pmod.g[3],
        p5=vga_pmod.hs,
        p6=vga_pmod.vs,
        p7=0,
        p8=0,
    )


@MAIN
def pmod8_to_jc_jd():
    jc[0] = pmod_a_wire.p1
    jc[1] = pmod_a_wire.p2
    jc[2] = pmod_a_wire.p3
    jc[3] = pmod_a_wire.p4
    jc[4] = pmod_a_wire.p5
    jc[5] = pmod_a_wire.p6
    jc[6] = pmod_a_wire.p7
    jc[7] = pmod_a_wire.p8
    jd[0] = pmod_b_wire.p1
    jd[1] = pmod_b_wire.p2
    jd[2] = pmod_b_wire.p3
    jd[3] = pmod_b_wire.p4
    jd[4] = pmod_b_wire.p5
    jd[5] = pmod_b_wire.p6
