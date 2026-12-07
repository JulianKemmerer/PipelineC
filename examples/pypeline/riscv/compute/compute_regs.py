"""Registers shared by the population-count device and the CPU firmware."""

from typing import NamedTuple

from pypeline import struct, uint32_t


@struct
class compute_ctrl_regs_t(NamedTuple):
    operand: uint32_t


@struct
class compute_status_regs_t(NamedTuple):
    popcount: uint32_t  # the number of 1 bits in operand
