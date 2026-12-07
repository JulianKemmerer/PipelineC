"""Registers shared by the GPIO device and the CPU firmware."""

from typing import NamedTuple

from pypeline import struct, uint4_t, uint8_t


@struct
class gpio_ctrl_regs_t(NamedTuple):
    led: uint4_t  # drives the leds wire
    padding: uint8_t[3]


@struct
class gpio_status_regs_t(NamedTuple):
    buttons: uint4_t
    switches: uint4_t
    padding: uint8_t[2]
