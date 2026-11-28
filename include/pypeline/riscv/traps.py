"""Machine-mode trap entry, return and CSR write-back.

See "Exceptions" in chapter 4 of Patterson & Hennessy's "Computer Organization
and Design, RISC-V Edition" and "Exceptions" in Harris & Harris's "Digital
Design and Computer Architecture, RISC-V Edition". See also the RISC-V
privileged specification's Machine-Level ISA and the unprivileged Zicsr chapter.

CSR              Address      Value and write behavior
mstatus          0x300        MIE and MPIE writable, MPP fixed to M
misa             0x301        0x40000100 (RV32I), writes ignored
mie              0x304        Zero, writes ignored
mtvec            0x305        Writable base, MODE fixed to direct (0)
mstatush         0x310        Zero, writes ignored
mscratch         0x340        Full-width software scratch register
mepc             0x341        Writable, low two bits fixed to zero
mcause           0x342        Writable, records the exception cause
mtval, mip       0x343-344    Zero, writes ignored
Machine IDs      0xF11-F14    Read-only zero (vendor, arch, impl, hart)

Cause  Exception in decreasing priority
1      Instruction access fault
2      Illegal instruction or CSR access
0      Instruction address misaligned
3      Breakpoint (EBREAK)
11     Machine environment call (ECALL)
4, 6   Load, store address misaligned
5, 7   Load, store access fault
"""

from typing import NamedTuple

from pypeline import *
from riscv.rv32i import OP_SYSTEM, decoded_t, reg_write_t

# SYSTEM instructions distinguished by their full encoding.
INST_MRET = 0x30200073
INST_WFI = 0x10500073
# SYSTEM funct3 values for the six Zicsr instructions.
FUNCT3_CSRRW = 0b001
FUNCT3_CSRRS = 0b010
FUNCT3_CSRRC = 0b011
FUNCT3_CSRRWI = 0b101
FUNCT3_CSRRSI = 0b110
FUNCT3_CSRRCI = 0b111

# Machine information CSRs.
CSR_MVENDORID = 0xF11
CSR_MARCHID = 0xF12
CSR_MIMPID = 0xF13
CSR_MHARTID = 0xF14
# Machine configuration, trap setup and trap handling CSRs.
CSR_MSTATUS = 0x300
CSR_MISA = 0x301
CSR_MIE = 0x304
CSR_MTVEC = 0x305
CSR_MSTATUSH = 0x310
CSR_MSCRATCH = 0x340
CSR_MEPC = 0x341
CSR_MCAUSE = 0x342
CSR_MTVAL = 0x343
CSR_MIP = 0x344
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
class system_decoded_t(NamedTuple):
    csr: uint1_t
    csr_addr: uint12_t
    csr_write: uint1_t
    mret: uint1_t
    wfi: uint1_t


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


@hw_func
def decode_system(instr: uint32_t) -> system_decoded_t:
    """Recognize the SYSTEM instructions outside the base decoder."""
    rv: system_decoded_t
    rv.mret = instr == INST_MRET
    rv.wfi = instr == INST_WFI
    rv.csr_addr = instr[31:20]
    funct3 = instr[14:12]
    if instr[6:0] == OP_SYSTEM:
        rv.csr = (
            (funct3 == FUNCT3_CSRRW)
            | (funct3 == FUNCT3_CSRRS)
            | (funct3 == FUNCT3_CSRRC)
            | (funct3 == FUNCT3_CSRRWI)
            | (funct3 == FUNCT3_CSRRSI)
            | (funct3 == FUNCT3_CSRRCI)
        )
        # RS and RC read without writing when the rs1/uimm field is zero.
        rv.csr_write = rv.csr & (
            (funct3 == FUNCT3_CSRRW) | (funct3 == FUNCT3_CSRRWI) | (instr[19:15] != 0)
        )
    return rv


def make_trap_unit(*, reset_vector):
    """Build the machine CSRs and the core's final PC and write-back muxes."""

    @hw_func
    def trap_unit(
        pc: uint32_t,
        instr: uint32_t,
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

        system = decode_system(instr=instr)
        csr_addr = system.csr_addr
        csr_read_data: uint32_t = 0
        csr_known: uint1_t = 1
        if csr_addr == CSR_MSTATUS:
            csr_read_data = mstatus
        elif csr_addr == CSR_MISA:
            csr_read_data = 0x40000100
        elif csr_addr == CSR_MTVEC:
            csr_read_data = mtvec
        elif csr_addr == CSR_MSCRATCH:
            csr_read_data = mscratch
        elif csr_addr == CSR_MEPC:
            csr_read_data = mepc
        elif csr_addr == CSR_MCAUSE:
            csr_read_data = mcause
        else:
            csr_known = (
                (csr_addr == CSR_MIE)
                | (csr_addr == CSR_MSTATUSH)
                | (csr_addr == CSR_MTVAL)
                | (csr_addr == CSR_MIP)
                | (csr_addr == CSR_MVENDORID)
                | (csr_addr == CSR_MARCHID)
                | (csr_addr == CSR_MIMPID)
                | (csr_addr == CSR_MHARTID)
            )
        csr_illegal = system.csr & (
            ~csr_known | (system.csr_write & (csr_addr[11:10] == 3))
        )
        csr_source: uint32_t = read_data1
        if decoded.funct3[2]:
            csr_source = decoded.rs1
        csr_write_data: uint32_t = csr_source
        if decoded.funct3[1:0] == FUNCT3_CSRRS:
            csr_write_data = csr_read_data | csr_source
        elif decoded.funct3[1:0] == FUNCT3_CSRRC:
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
                | csr_illegal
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
            if csr_addr == CSR_MSTATUS:
                mstatus = MSTATUS_MPP | (csr_write_data & (MSTATUS_MIE | MSTATUS_MPIE))
            elif csr_addr == CSR_MTVEC:
                mtvec = csr_write_data & 0xFFFFFFFC
            elif csr_addr == CSR_MSCRATCH:
                mscratch = csr_write_data
            elif csr_addr == CSR_MEPC:
                mepc = csr_write_data & 0xFFFFFFFC
            elif csr_addr == CSR_MCAUSE:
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
