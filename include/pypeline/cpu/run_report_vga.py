# pyright: reportInvalidTypeForm=none
"""The run report as hex digits on a 640x480 VGA monitor.

Four rows of eight hex digits, in the order of the report's UART line: the
exit code, the cycle count, the signature and the PC. The digits are white,
drawn from a 16-glyph 8x8 font at four times its size, with no frame buffer:
each pixel looks up its digit and font bit as the beam passes. The background
shows the run state, as the board tops' RGB LEDs do: dim blue while the CPU
runs, green after a pass (exit code 1) and red after any other halt. A program
that hangs shows the PCs of its loop.

`report_pixel` is the pure pixel function. `report_vga` runs it on its own
640x480 timing and returns the 12-bit VGA pins, such as
board.arty.vga_pmod_ja_jb's `vga_pmod`. Call it from a MAIN on the timing's
pixel clock, PIXEL_CLK_MHZ (25 MHz).
"""

from typing import NamedTuple
from pypeline import *
from vga.types import vga_12bpp_t, vga_pos_t
from vga.timing import make_vga_timing, VGA_640_480
from cpu.run_report import run_report_t

# The pixel clock of the 640x480 timing, which the caller's MAIN must run on.
PIXEL_CLK_MHZ = VGA_640_480.pixel_clk_mhz

# Each glyph is 5x7 pixels, drawn in columns 1 to 5 and rows 0 to 6 of its
# 8x8 cell, so neighboring digits and rows keep a gap.
_GLYPHS = (
    (" ### ", "#   #", "#  ##", "# # #", "##  #", "#   #", " ### "),  # 0
    ("  #  ", " ##  ", "  #  ", "  #  ", "  #  ", "  #  ", " ### "),  # 1
    (" ### ", "#   #", "    #", "   # ", "  #  ", " #   ", "#####"),  # 2
    ("#####", "   # ", "  #  ", "   # ", "    #", "#   #", " ### "),  # 3
    ("   # ", "  ## ", " # # ", "#  # ", "#####", "   # ", "   # "),  # 4
    ("#####", "#    ", "#### ", "    #", "    #", "#   #", " ### "),  # 5
    ("  ## ", " #   ", "#    ", "#### ", "#   #", "#   #", " ### "),  # 6
    ("#####", "    #", "   # ", "  #  ", " #   ", " #   ", " #   "),  # 7
    (" ### ", "#   #", "#   #", " ### ", "#   #", "#   #", " ### "),  # 8
    (" ### ", "#   #", "#   #", " ####", "    #", "   # ", " ##  "),  # 9
    (" ### ", "#   #", "#   #", "#####", "#   #", "#   #", "#   #"),  # A
    ("#### ", "#   #", "#   #", "#### ", "#   #", "#   #", "#### "),  # B
    (" ### ", "#   #", "#    ", "#    ", "#    ", "#   #", " ### "),  # C
    ("#### ", "#   #", "#   #", "#   #", "#   #", "#   #", "#### "),  # D
    ("#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#####"),  # E
    ("#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#    "),  # F
)


def _glyph_word(rows):
    # Row r is byte r of the word, and pixel column c is bit c of its byte.
    word = 0
    for r, text in enumerate(rows):
        for c, char in enumerate(text):
            if char == "#":
                word |= 1 << (8 * r + 1 + c)
    return word


# The font ROM: one 64-bit word per hex digit, 8 rows of 8 pixels.
FONT = [_glyph_word(rows) for rows in _GLYPHS]

# Each font pixel is SCALE x SCALE screen pixels, so a digit is 32 pixels
# wide. A row of digits is 32 pixels tall, and rows start every 64 lines.
SCALE = 4
DIGIT_W = 8 * SCALE
ROW_PITCH = 2 * DIGIT_W
DIGITS = 8
ROWS = 4
TEXT_W = DIGITS * DIGIT_W
TEXT_H = ROWS * ROW_PITCH
# The text block's top left corner, centered on the 640x480 screen.
TEXT_X = (640 - TEXT_W) // 2
TEXT_Y = (480 - TEXT_H) // 2
# Colors, 4 bits per channel.
RUN_BLUE = 4
PASS_GREEN = 8
FAIL_RED = 10
DIGIT_WHITE = 15


@struct
class rgb_t(NamedTuple):
    r: uint4_t
    g: uint4_t
    b: uint4_t


@hw_func
def report_pixel(pos: vga_pos_t, active: uint1_t, values: run_report_t) -> rgb_t:
    """The color of the screen pixel at pos, black outside the active area.

    The report parameter is not named `report`, a VHDL reserved word: a
    keyword argument for a parameter that Pypeline renames does not elaborate
    (docs/issues_inventory.md#issue-423).
    """
    rv: rgb_t
    if values.halted:
        if values.exit_code == 1:
            rv.g = PASS_GREEN
        else:
            rv.r = FAIL_RED
    else:
        rv.b = RUN_BLUE
    # Offsets into the text block. Each is 8 bits wide (TEXT_W and TEXT_H are
    # 256), so a position left of or above the block wraps; in_text masks it.
    in_text = (
        (pos.x >= TEXT_X)
        & (pos.x < TEXT_X + TEXT_W)
        & (pos.y >= TEXT_Y)
        & (pos.y < TEXT_Y + TEXT_H)
    )
    dx: uint8_t = pos.x - TEXT_X
    dy: uint8_t = pos.y - TEXT_Y
    # Bits 7:6 of dy pick the row, and bit 5 is 0 on the glyphs, 1 in the gap.
    row: uint2_t = dy[7:6]
    value: uint32_t = values.pc
    if row == 0:
        value = values.exit_code
    elif row == 1:
        value = values.cycles
    elif row == 2:
        value = values.signature
    # Bits 7:5 of dx pick the digit, the most significant on the left.
    nibbles: uint4_t[8] = uint_to_array_le(value, 4)
    nibble_index: uint3_t = 7 - dx[7:5]
    nibble = nibbles[nibble_index]
    # Bits 4:2 of each offset pick the font pixel.
    font: uint64_t[16] = FONT
    glyph: uint64_t = font[nibble]
    glyph_rows: uint8_t[8] = uint_to_array_le(glyph, 8)
    glyph_row: uint3_t = dy[4:2]
    row_pixels: uint8_t = glyph_rows[glyph_row]
    pixels: uint1_t[8] = uint_to_array_le(row_pixels, 1)
    glyph_col: uint3_t = dx[4:2]
    if in_text & ~dy[5] & pixels[glyph_col]:
        rv = rgb_t(r=DIGIT_WHITE, g=DIGIT_WHITE, b=DIGIT_WHITE)
    if ~active:
        rv = rgb_t(r=0, g=0, b=0)
    return rv


# The 640x480 sync counters and beam position that report_vga runs on.
vga_timing = make_vga_timing(VGA_640_480)


@hw_func
def report_vga(results: run_report_t) -> vga_12bpp_t:
    """The VGA pins showing results, one pixel per call."""
    sig = vga_timing()
    pixel = report_pixel(pos=sig.pos, active=sig.active, values=results)
    return vga_12bpp_t(r=pixel.r, g=pixel.g, b=pixel.b, hs=sig.hsync, vs=sig.vsync)
