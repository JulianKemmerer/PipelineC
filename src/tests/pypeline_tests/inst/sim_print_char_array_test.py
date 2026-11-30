# pyright: reportInvalidTypeForm=none
"""Compare character-array text in native and GHDL simulation.

The nul case prints padded, full-width, all-NUL and embedded-NUL arrays.
The element_store case prints full-width arrays after constant- and runtime-index
writes to registers, a local, a nested row and a struct field. The
whole_assignment case checks that a local, register and parameter keep their
declared capacity after a short string assignment and that a bare array can
clear another array. The line_buffer case drains a byte ROM through a character
register with newline, CRLF, full, overfull and empty lines.

Registered in native_vs_vhdl_sim_tests.py. pypeline_sim_debug.py compares
the debug probes cycle by cycle.
"""

from typing import NamedTuple

from pypeline import (
    MAIN,
    Reg,
    char_t,
    hw_func,
    param,
    sim_finish,
    sim_print,
    struct,
    uint1_t,
    uint2_t,
    uint3_t,
    uint4_t,
    uint8_t,
)
from ram import make_ram

# One registration per case, so a mismatch names the value producer it covers.
CASE = param(
    name="CASE",
    default="nul",
    choices=("nul", "element_store", "whole_assignment", "line_buffer"),
)

# The console receives one byte per cycle. Use a ROM to hold its input.
console_input = list(b"AB\nCD\r\n12345678\nabcdefghi\n\n")
line_rom = make_ram(
    uint8_t, len(console_input), ports=("r",), read_latency=0, init=console_input
)


@struct
class record_t(NamedTuple):
    name: char_t[4]


@hw_func
def terminated_text(embedded: uint1_t) -> char_t[4]:
    text: char_t[4]
    if embedded:
        filled: char_t[4] = "ABCD"
        text = filled
        text[1] = 0
    return text


@hw_func
def fill_parameter(text: char_t[4]) -> char_t[4]:
    text = "PA"
    text[2] = ord("S")
    text[3] = ord("S")
    return text


@MAIN
def print_chars():
    cycle: Reg[uint3_t]
    reg_text: Reg[char_t[4]]
    indexed: Reg[char_t[4]]
    line: Reg[char_t[8]]
    length: Reg[uint4_t]
    position: Reg[line_rom.addr_t]
    if CASE == "nul":
        padded: char_t[4] = "AB"
        full: char_t[4] = "ABCD"
        empty: char_t[4] = terminated_text(0)
        embedded: char_t[4] = terminated_text(1)
        if cycle == 1:
            sim_print(f"<{padded}> <{full}> <{empty}> <{embedded}>", debug=True)
        if cycle == 2:
            sim_finish()
    elif CASE == "element_store":
        local_text: char_t[4] = "ABCD"
        local_text[3] = ord("E")
        grid: char_t[2][4]
        grid[1][0] = ord("R")
        grid[1][1] = ord("O")
        grid[1][2] = ord("W")
        grid[1][3] = ord("S")
        rec: record_t
        rec.name = "RECD"
        rec.name[1] = ord("A")
        if cycle == 0:
            reg_text[0] = ord("A")
            reg_text[1] = ord("B")
            reg_text[2] = ord("C")
            reg_text[3] = ord("D")
        if cycle < 4:
            index: uint2_t = cycle
            indexed[index] = ord("A") + index
        if cycle == 4:
            sim_print(
                f"register=<{reg_text}> local=<{local_text}> indexed=<{indexed}> "
                f"row=<{grid[1]}> field=<{rec.name}>",
                debug=True,
            )
            sim_finish()
    elif CASE == "whole_assignment":
        assigned: char_t[4]
        assigned = "AB"
        assigned[2] = ord("C")
        assigned[3] = ord("D")
        blank: char_t[4]
        cleared: char_t[4] = "WXYZ"
        cleared = blank
        cleared[0] = ord("D")
        cleared[1] = ord("O")
        cleared[2] = ord("N")
        cleared[3] = ord("E")
        empty_literal: char_t[4] = "WXYZ"
        empty_literal = ""
        for i in range(4):
            empty_literal[i] = ord("A") + i
        parameter: char_t[4] = fill_parameter("INIT")
        if cycle == 0:
            reg_text = "AB"
        if cycle == 1:
            reg_text[2] = ord("C")
            reg_text[3] = ord("D")
            sim_print(
                f"chars=<{assigned}> register=<{reg_text}> "
                f"parameter=<{parameter}> cleared=<{cleared}> "
                f"empty-literal=<{empty_literal}>",
                debug=True,
            )
            sim_finish()
    elif CASE == "line_buffer":
        blank_line: char_t[8]
        rx = line_rom(line_rom.p0_in_t(addr=position, valid=1))
        byte: uint8_t = rx.p0.rd_data
        if byte != ord("\r"):
            if byte == ord("\n") or length == 8:
                sim_print(f"line=<{line}>", debug=True)
                line = blank_line
                length = 0
            if byte != ord("\n"):
                line[length] = byte
                length += 1
        if position == line_rom.size - 1:
            sim_finish()
        position += 1
    cycle += 1
