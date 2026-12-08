"""Device request, response and byte-address arithmetic for memory-mapped CPU ports.

A core sends one `mem_map_req_t` per cycle to its memory map and reads back one
`mem_map_rsp_t` in the same cycle. The legacy PipelineC cores call these types
`riscv_mem_map_mod_in_t` and `riscv_mem_map_mod_out_t`.
"""

from typing import NamedTuple

from pypeline import *


@struct
class mem_map_req_t(NamedTuple):
    """A device request. Every byte enable is 0 on an idle cycle."""

    addr: uint32_t  # the accessed word's byte address, bits 1:0 zero
    wr_data: uint32_t  # store data, shifted to its little-endian byte lanes
    wr_byte_ens: uint1_t[4]  # the byte lanes a store writes
    rd_byte_ens: uint1_t[4]  # the byte lanes a load reads


@struct
class mem_map_rsp_t(NamedTuple):
    """A device response, both fields 0 when the device ignores the request."""

    addr_is_mapped: uint1_t  # the device claims the access
    rd_data: uint32_t  # the whole word for a load, read in the same cycle


@hw_func
def address_in_range(addr: uint32_t, base: uint32_t, last: uint32_t) -> uint1_t:
    """1 when base <= addr <= last. An inclusive last reaches 0xffffffff."""
    return (addr >= base) & (addr <= last)


@hw_func
def region_offset(addr: uint32_t, base: uint32_t) -> uint32_t:
    """The byte offset of addr from a region's base."""
    return addr - base
