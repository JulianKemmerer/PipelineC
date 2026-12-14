"""IF, ID and MEM logic before and after their memories, for any RV32I core.

Neither half depends on when its memory answers. See
pypeline_riscv_guide.md#the-datapath.

EX also has a one-request unit for cores that pipeline execute.
"""

from types import SimpleNamespace
from typing import NamedTuple

from pypeline import *

from cpu.mem_map_port import (
    address_in_range,
    mem_map_req_t,
    mem_map_rsp_t,
    region_offset,
)
from riscv import rv32i
from riscv.rv32i import decode, decoded_t, imm_gen, reg_write_t
from riscv.rv32i import execute_shared_units


@struct
class if_out_t(NamedTuple):
    pc: uint32_t  # the instruction's address, for the stages that need it
    instr: uint32_t
    pc_plus4: uint32_t
    fetch_fault: uint1_t


@struct
class id_request_t(NamedTuple):
    decoded: decoded_t
    imm: int32_t


@struct
class id_out_t(NamedTuple):
    decoded: decoded_t  # the instruction's fields and control signals
    imm: int32_t
    read_data1: uint32_t
    read_data2: uint32_t


@struct
class ex_request_t(NamedTuple):
    pc: uint32_t
    pc_plus4: uint32_t
    decoded: decoded_t
    imm: int32_t
    read_data1: uint32_t
    read_data2: uint32_t


@hw_func
def ex_unit(request: ex_request_t) -> uint32_t:
    """Compute execute's result for one instruction."""
    return execute_shared_units(
        request.pc,
        request.pc_plus4,
        request.decoded,
        request.imm,
        request.read_data1,
        request.read_data2,
    )


@struct
class mem_access_t(NamedTuple):
    aligned: uint1_t  # the address is naturally aligned for the access width
    in_ram: uint1_t  # the address is inside the data RAM region
    in_mmio: uint1_t  # the address is inside the MMIO region


@struct
class mem_answer_t(NamedTuple):
    read_data: uint32_t
    mem_out_of_range: uint1_t
    misaligned: uint1_t


def make_rv32i_stage_logic(layout, with_traps, imem_addr_t, dmem_addr_t):
    """Build the stage functions for an address map, trap option and RAM index types."""
    # The first instruction runs from the IMEM base.
    reset_vector = layout.imem_base
    # A RAM's word index is bits hi:2 of the byte offset from its base; bits
    # 1:0 pick the byte within the word.
    imem_hi = 1 + len(imem_addr_t)
    dmem_hi = 1 + len(dmem_addr_t)
    # A power-of-two DMEM uses every index value, so any address can index it.
    # Otherwise an address past the end needs guarding before it indexes the RAM.
    full_index_range = (
        layout.dmem_size > 4 and layout.dmem_size & (layout.dmem_size - 1) == 0
    )

    @struct
    class if_request_t(NamedTuple):
        index: imem_addr_t
        fetch_fault: uint1_t

    @struct
    class mem_request_t(NamedTuple):
        ram_index: dmem_addr_t
        ram_write: uint4_t  # the byte lanes the RAM writes
        lane_data: uint32_t  # the shifted store data
        mem_map_req: mem_map_req_t
        access: mem_access_t

    @hw_func
    def if_request(pc: uint32_t) -> if_request_t:
        offset: uint32_t = region_offset(addr=pc, base=reset_vector)
        in_rom = address_in_range(addr=pc, base=reset_vector, last=layout.imem_last)
        rv: if_request_t
        rv.index = offset[imem_hi:2]
        rv.fetch_fault = ~(in_rom & (pc[1:0] == 0))
        return rv

    @hw_func
    def if_answer(pc: uint32_t, fetch_fault: uint1_t, instr: uint32_t) -> if_out_t:
        pc_plus4: uint32_t = pc + 4
        rv: if_out_t
        rv.pc = pc
        rv.instr = instr
        rv.pc_plus4 = pc_plus4
        rv.fetch_fault = fetch_fault
        if not with_traps:
            sim_assert(
                ~rv.fetch_fault, f"invalid fetch pc={hex(pc)} instr={hex(rv.instr)}"
            )
        return rv

    @hw_func
    def id_request(pc: uint32_t, instr: uint32_t) -> id_request_t:
        rv: id_request_t
        rv.decoded = decode(instr)
        if not with_traps:
            sim_assert(
                ~rv.decoded.illegal_instruction,
                f"illegal instruction pc={hex(pc)} instr={hex(instr)}",
            )
        rv.imm = imm_gen(instr)
        return rv

    @hw_func
    def id_answer(
        request: id_request_t, read_data1: uint32_t, read_data2: uint32_t
    ) -> id_out_t:
        """Register x0 always reads zero."""
        rv: id_out_t
        rv.decoded = request.decoded
        rv.imm = request.imm
        if request.decoded.rs1 != 0:
            rv.read_data1 = read_data1
        if request.decoded.rs2 != 0:
            rv.read_data2 = read_data2
        return rv

    @hw_func
    def rd_write_enable(rd_write: reg_write_t, running: uint1_t) -> uint1_t:
        """Register x0 is never written, and a halted core writes nothing."""
        return running & rd_write.reg_write & (rd_write.rd != 0)

    @hw_func
    def mem_request(
        address: uint32_t, write_data: uint32_t, decoded: decoded_t, running: uint1_t
    ) -> mem_request_t:
        """Compute the RAM and device requests for a load or store.

        Memory is 32 bits wide. A byte or halfword access uses some byte lanes
        of the word at `address` with its low two bits cleared: a store
        shifts its data and byte mask up to the lanes it writes, and a load
        selects its lanes from the word it reads.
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
        if full_index_range:
            index = ram_offset[dmem_hi:2]
        elif in_ram:
            index = ram_offset[dmem_hi:2]
        ram_write: uint4_t = 0
        if running & aligned & in_ram & decoded.mem_write:
            ram_write = lanes

        # The request goes to the caller each cycle. Only an aligned MMIO
        # access while the core runs enables any byte lane.
        device_write: uint4_t = 0
        device_read: uint4_t = 0
        if running & aligned & in_mmio:
            if decoded.mem_write:
                device_write = lanes
            if decoded.mem_read:
                device_read = lanes
        rv: mem_request_t
        rv.ram_index = index
        rv.ram_write = ram_write
        rv.lane_data = lane_data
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
    def mem_answer(
        pc: uint32_t,
        address: uint32_t,
        decoded: decoded_t,
        running: uint1_t,
        access: mem_access_t,
        ram_data: uint32_t,
        mem_map_rsp: mem_map_rsp_t,
    ) -> mem_answer_t:
        rv: mem_answer_t
        rv.mem_out_of_range = (
            running
            & (decoded.mem_read | decoded.mem_write)
            & ~(
                access.aligned
                & (access.in_ram | (access.in_mmio & mem_map_rsp.addr_is_mapped))
            )
        )
        rv.misaligned = running & ~access.aligned
        if not with_traps:
            sim_assert(
                ~rv.mem_out_of_range,
                f"bad data address={hex(address)} pc={hex(pc)}",
            )
        # A load picks its byte or halfword out of the word, then extends it
        # to 32 bits with copies of its sign bit or with zeros.
        word: uint32_t = mem_map_rsp.rd_data if access.in_mmio else ram_data
        byte_offset = address[1:0]
        mask = decoded.mem_byte_mask
        rv.read_data = word
        match mask:
            case rv32i.BYTE_MASK:
                bytes_of_word: uint8_t[4] = uint_to_array_le(word, 8)
                byte_val: uint8_t = bytes_of_word[byte_offset]
                rv.read_data = byte_val
                if decoded.mem_sign_extend:
                    rv.read_data = int32_t(int8_t(byte_val))
            case rv32i.HALF_MASK:
                halves_of_word: uint16_t[2] = uint_to_array_le(word, 16)
                half_val = halves_of_word[address[1]]
                rv.read_data = half_val
                if decoded.mem_sign_extend:
                    rv.read_data = int32_t(int16_t(half_val))
        return rv

    return SimpleNamespace(
        if_request_t=if_request_t,
        mem_request_t=mem_request_t,
        if_request=if_request,
        if_answer=if_answer,
        id_request=id_request,
        id_answer=id_answer,
        rd_write_enable=rd_write_enable,
        mem_request=mem_request,
        mem_answer=mem_answer,
    )
