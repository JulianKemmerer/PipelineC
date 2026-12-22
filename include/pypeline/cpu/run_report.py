# pyright: reportInvalidTypeForm=none
"""The run report: the halt, exit code, cycle count, signature, PC and retired count,
and the two displays that show it on a board.

Instantiate run_report in a MAIN with reset_registers="all", passing its active-high
reset and the core's halt, PC, exit code and completed and retired instruction events.

`cycles` counts every cycle from reset release through the first halt.
`retired` counts cycles with the retired event set. The exit store and MRET
retire, and trap entries only complete. A retired instruction also completes.
`signature` starts at 0 and folds in `pc` on each completed event, when `pc`
must be the completed instruction's PC:

    sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc

a CRC-32 Galois multiple-input signature register (MISR), the LFSR signature
of built-in self-test. `pc` is the live PC while the CPU runs, then the PC of
the halt cycle. At the first halt the report keeps every value until reset,
and one cycle later prints

    exit=XXXXXXXX cycles=XXXXXXXX sig=XXXXXXXX pc=XXXXXXXX retired=XXXXXXXX

eight uppercase hex digits each, with sim_print. The printed values are the
ones the report keeps, computed from the halt-cycle inputs. The report registers
all inputs together, then exposes its current output registers. Its outputs show
the halt two cycles after the core signals it.

A single-cycle core completes an instruction in every active cycle, so each
cycle counted in `cycles` still contributes its PC to `signature`. It retires
the instruction unless it enters a trap.

A single-cycle core is deterministic from reset. Hardware and simulation run
the same logic from the same reset release, so a board's report equals the
line its native simulation prints. Equal signatures mean the board ran the
same instructions, up to a 2^-32 chance of aliasing.

The report as a line on a UART, as used by the pico-ice board top:
`make_report_uart(repeat_cycles=...)` builds a hardware function
from the run report to a UART TX bit. After the first halt it sends the
report's sim_print line above with CR LF, then sends it again every
`repeat_cycles` cycles, so a terminal opened after programming still sees
it. Before the halt it sends nothing, and the line idles high.
By default the UART MAC uses 115200 baud and the enclosing MAIN's clock; an
explicit `clks_per_bit` retains the fixed-divisor form, and `baud` selects
another baud rate.
`report_char` is the formatter: a character index walks a fixed template
(LINE_CODES), whose entries are constant characters or hex digits of the
report's values, the most significant digit first. Registers hold the template code and formatted character ahead of the UART MAC,
cutting the formatter-to-shifter path. The byte stays valid and unchanged while
the MAC is not ready.

The report as hex digits on a 640x480 VGA monitor, as used by the Arty board
top: five rows of eight hex digits follow the order of the report's UART line.
They show the exit code, cycle count, signature, PC and retired count. The
digits are white, drawn from a 16-glyph 8x8 font at four times its size, with
no frame buffer. Each pixel looks up its digit and font bit as the beam
passes. Like the board tops' RGB LEDs, the background is dim blue while the
CPU runs, green after a pass (exit code 1) and red after any other halt.
A program that hangs shows the PCs of its loop.
`report_pixel` is the pure pixel function. `report_vga` runs it on its own
640x480 timing and returns the 12-bit VGA pins, such as
board.arty.vga_pmod_ja_jb's `vga_pmod`. Instantiate it in a MAIN on the timing's
pixel clock, PIXEL_CLK_MHZ (25 MHz).

The file holds the report, then its UART line, then its VGA display.
"""

from typing import NamedTuple

from pypeline import *

from stream import make_stream_interface
from uart.uart_mac import make_uart_tx_mac
from vga.timing import make_vga_timing, VGA_640_480
from vga.types import vga_12bpp_t, vga_pos_t

# The CRC-32 polynomial, without its x^32 term.
MISR_POLY = 0x04C11DB7


@struct
class run_report_t(NamedTuple):
    running: uint1_t  # out of reset and executing, before the first halt
    halted: uint1_t  # the first halt has happened; the values below are kept
    exit_code: uint32_t  # the program's tohost code: 1 is a pass
    cycles: uint32_t  # active cycles, the halt cycle included
    signature: uint32_t  # the MISR of each completed instruction's PC
    pc: uint32_t  # the live PC, then the PC of the halt cycle
    retired: uint32_t  # retired instructions, the halt cycle's included


@hw_func
def misr_step(signature: uint32_t, pc: uint32_t) -> uint32_t:
    """Shift the signature one place, fold back its top bit, and add the PC."""
    feedback: uint32_t = 0
    if signature[31]:
        feedback = MISR_POLY
    shifted: uint32_t = signature << 1
    return (shifted ^ feedback) ^ pc


# Input registers cut paths from core events; outputs read current register values.
@hw_func
def run_report(
    rst: uint1_t,
    halt: uint1_t,
    pc: uint32_t,
    exit_code: uint32_t,
    completed: uint1_t,
    retired: uint1_t,
) -> run_report_t:
    halted: Reg[uint1_t]
    saved_exit_code: Reg[uint32_t]
    cycles: Reg[uint32_t]
    signature: Reg[uint32_t]
    saved_pc: Reg[uint32_t]
    retirements: Reg[uint32_t]
    input_rst: Reg[uint1_t] = 1
    input_halt: Reg[uint1_t]
    input_pc: Reg[uint32_t]
    input_exit_code: Reg[uint32_t]
    input_completed: Reg[uint1_t]
    input_retired: Reg[uint1_t]
    rv: run_report_t
    rv.running = ~halted & ~input_rst
    rv.halted = halted
    rv.exit_code = saved_exit_code
    rv.cycles = cycles
    rv.signature = signature
    rv.pc = saved_pc
    rv.retired = retirements
    if ~halted & ~input_rst:
        saved_exit_code = input_exit_code
        cycles += 1
        if input_completed:
            signature = misr_step(signature, input_pc)
        if input_retired:
            retirements += 1
        saved_pc = input_pc
        if input_halt:
            halted = 1
            sim_print(
                f"exit={hex(saved_exit_code)} cycles={hex(cycles)} "
                f"sig={hex(signature)} pc={hex(saved_pc)} retired={hex(retirements)}",
                debug=True,
            )
    input_rst = rst
    input_halt = halt
    input_pc = pc
    input_exit_code = exit_code
    input_completed = completed
    input_retired = retired
    return rv


# The report as a line on a UART.

# The line's labels and the report fields they show, in the sim_print order.
FIELDS = (
    ("exit", "exit_code"),
    ("cycles", "cycles"),
    ("sig", "signature"),
    ("pc", "pc"),
    ("retired", "retired"),
)
# The line, with X for each hex digit.
LINE = " ".join(f"{label}={'X' * 8}" for label, _ in FIELDS) + "\r\n"
LINE_CHARS = len(LINE)
# A hex digit's code: bit 7 set, bits 5:3 the field (FIELDS order), bits 2:0
# the digit, 0 for the most significant. Any other code is the character.
HEX_CODE = 0x80


def line_codes():
    codes = [ord(char) for char in LINE]
    start = 0
    for field, (label, _) in enumerate(FIELDS):
        start = LINE.index(label + "=", start) + len(label) + 1
        for digit in range(8):
            codes[start + digit] = HEX_CODE | (field << 3) | digit
    return codes


# The template ROM, one code per character of the line.
LINE_CODES = line_codes()
index_t = make_uint_t((LINE_CHARS - 1).bit_length())
byte_stream_if_t = make_stream_interface(uint8_t)


@hw_func
def report_code(index: index_t) -> uint8_t:
    """The template code at `index` of the report's line."""
    codes: uint8_t[LINE_CHARS] = LINE_CODES
    return codes[index]


@hw_func
def report_code_char(code: uint8_t, results: run_report_t) -> uint8_t:
    """Format a template code using the held report values."""
    field: uint3_t = code[5:3]
    value: uint32_t = results.retired
    if field == 0:
        value = results.exit_code
    elif field == 1:
        value = results.cycles
    elif field == 2:
        value = results.signature
    elif field == 3:
        value = results.pc
    nibbles: uint4_t[8] = uint_to_array_le(value, 4)
    nibble_index: uint3_t = 7 - code[2:0]
    nibble = nibbles[nibble_index]
    char: uint8_t = code
    if code[7]:
        if nibble < 10:
            char = nibble + ord("0")
        else:
            char = nibble + (ord("A") - 10)
    return char


@hw_func
def report_char(index: index_t, results: run_report_t) -> uint8_t:
    """The character at `index` of the report's line."""
    code = report_code(index)
    return report_code_char(code, results)


def make_report_uart(clks_per_bit=None, repeat_cycles=None, baud=None):
    """Build the report UART with an inferred clock divisor or an explicit one."""
    if type(repeat_cycles) is not int or repeat_cycles < 1:
        raise ValueError("repeat_cycles must be a positive integer")
    tx_mac = make_uart_tx_mac(clks_per_bit, baud)
    countdown_t = make_uint_t(max(repeat_cycles - 1, 1).bit_length())

    @hw_func
    def report_uart(results: run_report_t) -> uint1_t:
        sending: Reg[uint1_t]
        index: Reg[index_t]
        countdown: Reg[countdown_t]
        # 0: fetch code; 1: format; 2: offer the registered byte.
        format_stage: Reg[uint2_t]
        # The integration test checks stalls; Vivado retains assertion-only state (#457).
        code: Reg[uint8_t]
        char: Reg[uint8_t]
        valid = sending & (format_stage == 2)
        stream = byte_stream_if_t.stream_t(data=char, valid=valid)
        sender = tx_mac(byte_stream_if_t.fwd_t(stream))
        if sending:
            if format_stage == 0:
                code = report_code(index)
                format_stage = 1
            elif format_stage == 1:
                char = report_code_char(code, results)
                format_stage = 2
            elif hs_xfer(stream, sender.in_stream_if):
                if index == LINE_CHARS - 1:
                    index = 0
                    sending = 0
                    countdown = repeat_cycles - 1
                else:
                    index += 1
                format_stage = 0
        elif results.halted:
            if countdown == 0:
                sending = 1
            else:
                countdown -= 1
        return sender.tx

    return report_uart


# The report as hex digits on a VGA monitor.

# The pixel clock of the 640x480 timing, which the caller's MAIN must run on.
PIXEL_CLK_MHZ = VGA_640_480.pixel_clk_mhz

# Each glyph is 5x7 pixels, drawn in columns 1 to 5 and rows 0 to 6 of its
# 8x8 cell, so neighboring digits and rows keep a gap.
GLYPHS = (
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


def glyph_word(rows):
    # Row r is byte r of the word, and pixel column c is bit c of its byte.
    word = 0
    for r, text in enumerate(rows):
        for c, char in enumerate(text):
            if char == "#":
                word |= 1 << (8 * r + 1 + c)
    return word


# The font ROM: one 64-bit word per hex digit, 8 rows of 8 pixels.
FONT = [glyph_word(rows) for rows in GLYPHS]

# Each font pixel is SCALE x SCALE screen pixels, so a digit is 32 pixels
# wide. A row of digits is 32 pixels tall, and rows start every 64 lines.
SCALE = 4
DIGIT_W = 8 * SCALE
ROW_PITCH = 2 * DIGIT_W
DIGITS = 8
ROWS = 5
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
    """The color of the screen pixel at pos, black outside the active area."""
    rv: rgb_t
    if values.halted:
        if values.exit_code == 1:
            rv.g = PASS_GREEN
        else:
            rv.r = FAIL_RED
    else:
        rv.b = RUN_BLUE
    # Offsets into the text block. dx is 8 bits wide (TEXT_W is 256) and dy
    # is 9 bits wide (TEXT_H is 320). A position left of or above the block
    # wraps, and in_text masks it.
    in_text = (
        (pos.x >= TEXT_X)
        & (pos.x < TEXT_X + TEXT_W)
        & (pos.y >= TEXT_Y)
        & (pos.y < TEXT_Y + TEXT_H)
    )
    dx: uint8_t = pos.x - TEXT_X
    dy: uint9_t = pos.y - TEXT_Y
    # Bits 8:6 of dy pick the row, and bit 5 is 0 on the glyphs, 1 in the gap.
    row: uint3_t = dy[8:6]
    value: uint32_t = values.retired
    if row == 0:
        value = values.exit_code
    elif row == 1:
        value = values.cycles
    elif row == 2:
        value = values.signature
    elif row == 3:
        value = values.pc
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
    """The VGA pins showing results, one pixel per cycle."""
    sig = vga_timing()
    pixel = report_pixel(sig.pos, sig.active, results)
    return vga_12bpp_t(r=pixel.r, g=pixel.g, b=pixel.b, hs=sig.hsync, vs=sig.vsync)
