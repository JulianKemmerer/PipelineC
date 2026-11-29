# pyright: reportInvalidTypeForm=none
"""Ethernet header type, ported from old PipelineC's `include/net/eth.h`."""

from typing import NamedTuple

from pypeline import struct, uint16_t, uint48_t


@struct
class eth_header_t(NamedTuple):
    src_mac: uint48_t
    dst_mac: uint48_t
    ethertype: uint16_t


# Bytes in a MAC address and in the length/type field
MAC_LEN = 6
ETHERTYPE_LEN = 2
