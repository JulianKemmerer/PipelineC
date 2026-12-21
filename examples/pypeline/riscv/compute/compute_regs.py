"""Registers shared by the byte-swap device and the CPU firmware."""

from typing import NamedTuple

from pypeline import struct, uint32_t


@struct
class compute_ctrl_regs_t(NamedTuple):
    operand: uint32_t


@struct
class compute_status_regs_t(NamedTuple):
    swapped: uint32_t  # operand with its four bytes in reverse order
