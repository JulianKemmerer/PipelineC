# pyright: reportInvalidTypeForm=none
"""
Arty A7 VGA PMOD — JA + JB connector pair.

Layer A (@MAIN vga_to_pmod8):   vga_12bpp_t  →  pmod8_t pair
Layer B (@MAIN pmod8_to_ja_jb): pmod8_t pair →  the bits of the Output pins

The ports are arrays of single bits named as in Digilent's master .xdc, ja[0]
to ja[7] and jb[0] to jb[7]. A VHDL wrapper connects their elements:
  ja(0)(0) => ja(0), ja(1)(0) => ja(1), ... jb(5)(0) => jb(5)

Board swap:  replace this import with board.arty.vga_pmod_jc_jd
             or board.pico_ice.vga_pmod01 etc.
"""

from pypeline import *
from vga.types import vga_12bpp_t
from pmod.types import pmod8_t

# ── App interface (written by the app @MAIN via board_vga.vga_pmod = ...) ────
vga_pmod: Wire[vga_12bpp_t]

# ── Internal intermediates (module-prefixed, invisible outside this file) ────
pmod_a_wire: Wire[pmod8_t]  # carries R[0-3] (upper row) + B[0-3] (lower row)
pmod_b_wire: Wire[pmod8_t]  # carries G[0-3] (upper row) + HS, VS (lower row)

# ── Board Output pins, as in Digilent's master .xdc: ja[0] to ja[7] ─────────
# Bits 0 to 3 are the connector's pins 1 to 4, bits 4 to 7 its pins 7 to 10.
# Other @MAINs can drive the bits of jb that this module leaves alone.
ja: Output[uint1_t[8]]  # R[0-3] and B[0-3]
jb: Output[uint1_t[8]]  # G[0-3], HS and VS


# ── Layer A: vga_12bpp_t → typed PMOD struct pair - includes output register ─────────────────────────────
@MAIN
def vga_to_pmod8():
    vga_pmod_reg: Reg[vga_12bpp_t]
    pmod_a_wire = pmod8_t(
        p1=vga_pmod_reg.r[0],
        p2=vga_pmod_reg.r[1],
        p3=vga_pmod_reg.r[2],
        p4=vga_pmod_reg.r[3],
        p5=vga_pmod_reg.b[0],
        p6=vga_pmod_reg.b[1],
        p7=vga_pmod_reg.b[2],
        p8=vga_pmod_reg.b[3],
    )
    pmod_b_wire = pmod8_t(
        p1=vga_pmod_reg.g[0],
        p2=vga_pmod_reg.g[1],
        p3=vga_pmod_reg.g[2],
        p4=vga_pmod_reg.g[3],
        p5=vga_pmod_reg.hs,
        p6=vga_pmod_reg.vs,
        p7=0,
        p8=0,
    )
    vga_pmod_reg = vga_pmod


# ── Layer B: typed PMOD struct pair → board pins ──────────────────
@MAIN
def pmod8_to_ja_jb():
    ja[0] = pmod_a_wire.p1
    ja[1] = pmod_a_wire.p2
    ja[2] = pmod_a_wire.p3
    ja[3] = pmod_a_wire.p4
    ja[4] = pmod_a_wire.p5
    ja[5] = pmod_a_wire.p6
    ja[6] = pmod_a_wire.p7
    ja[7] = pmod_a_wire.p8
    jb[0] = pmod_b_wire.p1
    jb[1] = pmod_b_wire.p2
    jb[2] = pmod_b_wire.p3
    jb[3] = pmod_b_wire.p4
    jb[4] = pmod_b_wire.p5
    jb[5] = pmod_b_wire.p6
