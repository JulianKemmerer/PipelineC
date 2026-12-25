"""Machine-mode trap entry, return and CSR write-back.

pypeline_riscv_guide.md#traps-and-csrs lists the CSRs and the exceptions in priority
order. See "Exceptions" in chapter 4 of Patterson & Hennessy's "Computer Organization
and Design, RISC-V Edition" and "Exceptions" in Harris & Harris's "Digital Design and
Computer Architecture, RISC-V Edition". See also the RISC-V privileged specification's
Machine-Level ISA and the unprivileged Zicsr chapter.
"""

from typing import NamedTuple

from pypeline import *

from riscv import encoding as enc
from riscv.rv32i import decoded_t, reg_write_t

# The M-mode interrupt-enable stack and the fixed previous privilege.
MSTATUS_MIE = 0x00000008
MSTATUS_MPIE = 0x00000080
MSTATUS_MPP = 0x00001800
# Synchronous exception codes from riscv-tests' env/encoding.h.
CAUSE_MISALIGNED_FETCH = 0
CAUSE_FETCH_ACCESS = 1
CAUSE_ILLEGAL_INSTRUCTION = 2
CAUSE_BREAKPOINT = 3
CAUSE_MISALIGNED_LOAD = 4
CAUSE_LOAD_ACCESS = 5
CAUSE_MISALIGNED_STORE = 6
CAUSE_STORE_ACCESS = 7
CAUSE_MACHINE_ECALL = 11


@struct
class trap_out_t(NamedTuple):
    next_pc: uint32_t
    rd_write: reg_write_t
    illegal_instruction: uint1_t
    trap: uint1_t
    cause: uint4_t
    mret: uint1_t
    csr_write: uint1_t
    csr_addr: uint12_t
    csr_write_data: uint32_t


def make_trap_unit(reset_vector):
    """Build the machine CSRs and the core's final PC and write-back muxes."""

    @hw_func
    def trap_unit(
        pc: uint32_t,
        fetch_fault: uint1_t,
        decoded: decoded_t,
        read_data1: uint32_t,
        next_pc: uint32_t,
        misaligned: uint1_t,
        mem_out_of_range: uint1_t,
        rd_write: reg_write_t,
        running: uint1_t,
    ) -> trap_out_t:
        mstatus: Reg[uint32_t] = MSTATUS_MPP
        mtvec: Reg[uint32_t] = reset_vector
        mepc: Reg[uint32_t]
        mcause: Reg[uint32_t]
        mscratch: Reg[uint32_t]

        system = decoded.system
        csr_addr = system.csr_addr
        csr_read_data: uint32_t = 0
        match csr_addr:
            case enc.CSR_MSTATUS:
                csr_read_data = mstatus
            case enc.CSR_MISA:
                csr_read_data = 0x40000100
            case enc.CSR_MTVEC:
                csr_read_data = mtvec
            case enc.CSR_MSCRATCH:
                csr_read_data = mscratch
            case enc.CSR_MEPC:
                csr_read_data = mepc
            case enc.CSR_MCAUSE:
                csr_read_data = mcause
            # The other CSRs that decode_system knows read as 0.
        csr_source: uint32_t = read_data1
        if decoded.funct3[2]:
            csr_source = decoded.rs1
        csr_write_data: uint32_t = csr_source
        match decoded.funct3[1:0]:
            case enc.FUNCT3_CSRRS:
                csr_write_data = csr_read_data | csr_source
            case enc.FUNCT3_CSRRC:
                csr_write_data = csr_read_data & ~csr_source

        rv: trap_out_t
        rv.next_pc = next_pc
        rv.rd_write = rd_write
        rv.csr_addr = csr_addr
        rv.csr_write_data = csr_write_data
        rv.illegal_instruction = (
            running
            & ~fetch_fault
            & (
                (decoded.illegal_instruction & ~(system.csr | system.mret | system.wfi))
                | system.csr_illegal
            )
        )
        if running:
            rv.trap = 1
            if fetch_fault:
                rv.cause = CAUSE_FETCH_ACCESS
            elif rv.illegal_instruction:
                rv.cause = CAUSE_ILLEGAL_INSTRUCTION
            elif decoded.pc_src & (next_pc[1:0] != 0):
                rv.cause = CAUSE_MISALIGNED_FETCH
            elif decoded.is_ebreak:
                rv.cause = CAUSE_BREAKPOINT
            elif decoded.is_ecall:
                rv.cause = CAUSE_MACHINE_ECALL
            elif misaligned & decoded.mem_read:
                rv.cause = CAUSE_MISALIGNED_LOAD
            elif misaligned & decoded.mem_write:
                rv.cause = CAUSE_MISALIGNED_STORE
            elif mem_out_of_range & decoded.mem_read:
                rv.cause = CAUSE_LOAD_ACCESS
            elif mem_out_of_range & decoded.mem_write:
                rv.cause = CAUSE_STORE_ACCESS
            else:
                rv.trap = 0

        # Only an instruction that reaches retirement can write a CSR or return.
        rv.mret = running & ~rv.trap & system.mret
        rv.csr_write = running & ~rv.trap & system.csr_write
        if running & ~rv.trap & system.csr:
            rv.rd_write.write_data = csr_read_data
            rv.rd_write.reg_write = 1
        if rv.csr_write:
            match csr_addr:
                case enc.CSR_MSTATUS:
                    mstatus = MSTATUS_MPP | (
                        csr_write_data & (MSTATUS_MIE | MSTATUS_MPIE)
                    )
                case enc.CSR_MTVEC:
                    mtvec = csr_write_data & 0xFFFFFFFC
                case enc.CSR_MSCRATCH:
                    mscratch = csr_write_data
                case enc.CSR_MEPC:
                    mepc = csr_write_data & 0xFFFFFFFC
                case enc.CSR_MCAUSE:
                    mcause = csr_write_data
        if rv.mret:
            rv.next_pc = mepc
            mstatus[3] = mstatus[7]
            mstatus[7] = 1
        if rv.trap:
            rv.next_pc = mtvec
            rv.rd_write.reg_write = 0
            mepc = pc & 0xFFFFFFFC
            mcause = rv.cause
            mstatus[7] = mstatus[3]
            mstatus[3] = 0
        return rv

    return trap_unit
