"""The run report's VGA digits: run_report_vga.report_pixel in native simulation.

include/pypeline/cpu/run_report_vga.py draws the run report as five rows of
eight hex digits. This test calls its pure pixel function with sim_call:

- every font pixel of all 40 digits of a report holding all 16 hex digits,
  sampled once per 4x4 screen block, is white where the font has a 1 and the
  background elsewhere;
- the background is dim blue while running, green after exit code 1, red
  after another exit code, and every color is black outside the active area;
- one frame, sampled at every second pixel in each direction (each font pixel
  still shows as 2x2), goes to <out_dir>/report_vga_frame.png to look at.

The test supplies its own run report records and renders them without a CPU.
"""

import argparse
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [
    str(ROOT / "src"),
    str(ROOT / "include/pypeline"),
]
from pypeline import sim_call
from vga.types import vga_pos_t
import cpu.run_report_vga as run_report_vga
from cpu.run_report import run_report_t

# A report whose rows hold every hex digit, in the order exit code, cycles,
# signature, PC and retired count, for a total of 40 digits.
VALUES = (0x01234567, 0x89ABCDEF, 0xFEDCBA98, 0x76543210, 0x13579BDF)
WHITE = (15, 15, 15)
BLUE = (0, 0, run_report_vga.RUN_BLUE)


def report(halted=0, exit_code=VALUES[0]):
    return run_report_t(
        running=1 - halted,
        halted=halted,
        exit_code=exit_code,
        cycles=VALUES[1],
        signature=VALUES[2],
        pc=VALUES[3],
        retired=VALUES[4],
    )


def pixel(x, y, rep, active=1):
    rv = sim_call(
        run_report_vga.report_pixel,
        pos=vga_pos_t(x=x, y=y),
        active=active,
        values=rep,
    )
    return (int(rv.r), int(rv.g), int(rv.b))


def test_digits_match_font():
    rep = report()
    for row, value in enumerate(VALUES):
        for digit in range(run_report_vga.DIGITS):
            nibble = (value >> (28 - 4 * digit)) & 15
            glyph = run_report_vga.FONT[nibble]
            for glyph_row in range(8):
                for glyph_col in range(8):
                    # The middle of the 4x4 screen block of this font pixel.
                    x = run_report_vga.TEXT_X + digit * run_report_vga.DIGIT_W
                    x += glyph_col * run_report_vga.SCALE + 1
                    y = run_report_vga.TEXT_Y + row * run_report_vga.ROW_PITCH
                    y += glyph_row * run_report_vga.SCALE + 2
                    lit = (glyph >> (8 * glyph_row + glyph_col)) & 1
                    expected = WHITE if lit else BLUE
                    got = pixel(x, y, rep)
                    assert got == expected, (
                        f"row {row} digit {digit} ({nibble:X}) font pixel "
                        f"({glyph_col}, {glyph_row}) at ({x}, {y}): {got}, "
                        f"expected {expected}"
                    )
    # Each glyph has some lit and some dark pixels.
    assert all(0 < bin(glyph).count("1") < 64 for glyph in run_report_vga.FONT)
    print(f"All {len(VALUES) * run_report_vga.DIGITS} digits match the font")


def test_background_and_blanking():
    pass_rep = report(halted=1, exit_code=1)
    fail_rep = report(halted=1, exit_code=3)
    # The corner is outside the text block; the gap below a row of digits too.
    gap_y = run_report_vga.TEXT_Y + run_report_vga.DIGIT_W + 4
    for x, y in ((0, 0), (run_report_vga.TEXT_X + 2, gap_y)):
        assert pixel(x, y, report()) == BLUE
        assert pixel(x, y, pass_rep) == (0, run_report_vga.PASS_GREEN, 0)
        assert pixel(x, y, fail_rep) == (run_report_vga.FAIL_RED, 0, 0)
    # A lit pixel of the first digit (0) and the blanking interval.
    lit_x, lit_y = (
        run_report_vga.TEXT_X + 2 * run_report_vga.SCALE,
        run_report_vga.TEXT_Y + 1,
    )
    assert pixel(lit_x, lit_y, pass_rep) == WHITE
    for rep in (report(), pass_rep, fail_rep):
        assert pixel(lit_x, lit_y, rep, active=0) == (0, 0, 0)
        assert pixel(700, 500, rep, active=0) == (0, 0, 0)
    print("Backgrounds and blanking are right")


def write_png(path, width, height, rows):
    # 8-bit RGB, one filter byte (0, none) before each row.
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_frame_png(out_dir):
    rep = report(halted=1, exit_code=1)
    rows = []
    for y in range(0, 480, 2):
        row = []
        for x in range(0, 640, 2):
            # 4-bit channels to 8 bits.
            row.extend(17 * channel for channel in pixel(x, y, rep))
        rows.append(row)
    path = out_dir / "report_vga_frame.png"
    write_png(path, 320, 240, rows)
    print(f"Wrote {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out_dir", type=Path, required=True)
    out_dir = parser.parse_args().out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    test_digits_match_font()
    test_background_and_blanking()
    test_frame_png(out_dir)
