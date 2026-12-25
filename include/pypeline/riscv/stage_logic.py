"""The logic around the IMEM and the data memory, for any RV32I core.

check_fetch_address finds the IMEM word a PC selects. route_load_store prepares a load
or store for the data RAM or a device, extend_load extends the byte or halfword a load
reads, and check_mem_access finds a load or store's faults. None of them depends on
when a memory responds, so the single-cycle core and both multi-cycle cores use the
same functions. See pypeline_riscv_guide.md#the-datapath.
"""

from types import SimpleNamespace
from typing import NamedTuple

from pypeline import *

from cpu.mem_map import address_in_range, mem_map_req_t, region_offset
from riscv import rv32i
from riscv.rv32i import decoded_t, reg_write_t


@struct
class fetch_out_t(NamedTuple):
    pc: uint32_t  # the instruction's address, for the stages that need it
    instr: uint32_t
    pc_plus4: uint32_t
    fetch_fault: uint1_t  # the PC is outside the IMEM or not a multiple of 4


@struct
class mem_access_t(NamedTuple):
    aligned: uint1_t  # the address is naturally aligned for the access width
    in_ram: uint1_t  # the address is inside the data RAM region
    in_mmio: uint1_t  # the address is inside the MMIO region


@struct
class mem_faults_t(NamedTuple):
    mem_out_of_range: uint1_t  # misaligned, or no RAM or device takes the address
    misaligned: uint1_t


@struct
class write_back_result_t(NamedTuple):
    rd_write: reg_write_t
    next_pc: uint32_t
    faults: mem_faults_t


def make_rv32i_stage_logic(layout, imem_addr_t, dmem_addr_t):
    """Build the functions for an address map and the memories' word index types."""
    # The first instruction runs from the IMEM base.
    RESET_VECTOR = layout.imem_base
    # A RAM's word index is bits hi:2 of the byte offset from its base; bits
    # 1:0 pick the byte within the word.
    IMEM_HI = 1 + len(imem_addr_t)
    DMEM_HI = 1 + len(dmem_addr_t)
    # A power-of-two DMEM uses every index value, so any address can index it.
    # Otherwise an address past the end needs guarding before it indexes the RAM.
    FULL_INDEX_RANGE = (
        layout.dmem_size > 4 and layout.dmem_size & (layout.dmem_size - 1) == 0
    )

    @struct
    class fetch_address_t(NamedTuple):
        imem_index: imem_addr_t  # the IMEM word the PC selects
        fault: uint1_t  # the PC is outside the IMEM or not a multiple of 4

    @struct
    class mem_request_t(NamedTuple):
        ram_index: dmem_addr_t
        ram_write: uint4_t  # the byte lanes the RAM writes
        lane_data: uint32_t  # the shifted store data
        to_device: uint1_t  # an access for the device port, not the data RAM
        mem_map_req: mem_map_req_t
        access: mem_access_t

    @hw_func
    def check_fetch_address(pc: uint32_t) -> fetch_address_t:
        """Find the IMEM word a PC selects, and whether fetching from the PC faults."""
        offset: uint32_t = region_offset(addr=pc, base=RESET_VECTOR)
        in_rom = address_in_range(addr=pc, base=RESET_VECTOR, last=layout.imem_last)
        rv: fetch_address_t
        rv.imem_index = offset[IMEM_HI:2]
        rv.fault = ~(in_rom & (pc[1:0] == 0))
        return rv

    @hw_func
    def route_load_store(
        address: uint32_t, write_data: uint32_t, decoded: decoded_t, running: uint1_t
    ) -> mem_request_t:
        """Compute the RAM and device requests for a load or store.

        Memory is 32 bits wide. A byte or halfword access uses some byte lanes
        of the word at `address` with its low two bits cleared: a store
        shifts its data and byte mask up to the lanes it writes, and a load
        selects its lanes from the word it reads (extend_load).
        """
        # Which bytes of the word: the decoder's mask moved up by the byte
        # offset, and store data moved up by eight bits per byte of offset.
        byte_offset = address[1:0]
        mask = decoded.mem_byte_mask
        lanes: uint4_t = mask << byte_offset
        shift: uint5_t = concat(byte_offset, uint3_t(0))
        lane_data: uint32_t = write_data << shift
        # Natural alignment: a word at a multiple of 4, a halfword at an even
        # address. mask[3] is set only for a word, mask[1] for a halfword or word.
        aligned = ~((mask[3] & (byte_offset != 0)) | (mask[1] & address[0]))
        in_ram = address_in_range(
            addr=address, base=layout.dmem_base, last=layout.dmem_last
        )
        in_mmio = address_in_range(
            addr=address, base=layout.mmio_base, last=layout.mmio_last
        )

        # The data RAM. The read address can change freely; only an aligned
        # store inside the RAM, while the core runs, writes it.
        ram_offset: uint32_t = region_offset(addr=address, base=layout.dmem_base)
        index: dmem_addr_t = 0
        if FULL_INDEX_RANGE:
            index = ram_offset[DMEM_HI:2]
        elif in_ram:
            index = ram_offset[DMEM_HI:2]
        ram_write: uint4_t = 0
        if running & aligned & in_ram & decoded.mem_write:
            ram_write = lanes

        # The device request. Only an aligned MMIO access while the core runs
        # enables any byte lane.
        to_device = running & aligned & in_mmio
        device_write: uint4_t = 0
        device_read: uint4_t = 0
        if to_device:
            if decoded.mem_write:
                device_write = lanes
            if decoded.mem_read:
                device_read = lanes
        rv: mem_request_t
        rv.ram_index = index
        rv.ram_write = ram_write
        rv.lane_data = lane_data
        rv.to_device = to_device
        rv.mem_map_req = mem_map_req_t(
            addr=concat(address[31:2], uint2_t(0)),
            wr_data=lane_data,
            wr_byte_ens=uint_to_array_le(device_write, 1),
            rd_byte_ens=uint_to_array_le(device_read, 1),
        )
        rv.access.aligned = aligned
        rv.access.in_ram = in_ram
        rv.access.in_mmio = in_mmio
        return rv

    @hw_func
    def extend_load(address: uint32_t, decoded: decoded_t, word: uint32_t) -> uint32_t:
        """Pick a load's byte or halfword out of the word read, and extend it to 32 bits.

        A signed load extends with copies of its sign bit, an unsigned one with zeros.
        """
        byte_offset = address[1:0]
        mask = decoded.mem_byte_mask
        read_data = word
        match mask:
            case rv32i.BYTE_MASK:
                bytes_of_word: uint8_t[4] = uint_to_array_le(word, 8)
                byte_val: uint8_t = bytes_of_word[byte_offset]
                read_data = byte_val
                if decoded.mem_sign_extend:
                    read_data = int32_t(int8_t(byte_val))
            case rv32i.HALF_MASK:
                halves_of_word: uint16_t[2] = uint_to_array_le(word, 16)
                half_val = halves_of_word[address[1]]
                read_data = half_val
                if decoded.mem_sign_extend:
                    read_data = int32_t(int16_t(half_val))
        return read_data

    @hw_func
    def check_mem_access(
        decoded: decoded_t,
        running: uint1_t,
        access: mem_access_t,
        addr_is_mapped: uint1_t,
    ) -> mem_faults_t:
        """Find whether a load or store faults: misaligned, or reaching no RAM or device.

        addr_is_mapped is the device's claim, for an address in the MMIO region.
        """
        rv: mem_faults_t
        rv.mem_out_of_range = (
            running
            & (decoded.mem_read | decoded.mem_write)
            & ~(access.aligned & (access.in_ram | (access.in_mmio & addr_is_mapped)))
        )
        rv.misaligned = running & ~access.aligned
        return rv

    return SimpleNamespace(
        fetch_address_t=fetch_address_t,
        mem_request_t=mem_request_t,
        check_fetch_address=check_fetch_address,
        route_load_store=route_load_store,
        extend_load=extend_load,
        check_mem_access=check_mem_access,
    )
