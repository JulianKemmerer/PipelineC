"""RV32I decode, immediate generation, execute and the two datapath muxes.

These combinational blocks are the boxes of the textbook single-cycle datapath:
Patterson & Hennessy, "Computer Organization and Design, RISC-V Edition",
chapter 4, and Harris & Harris, "Digital Design and Computer Architecture,
RISC-V Edition", chapter 7. Signal names follow those books: `reg_write` is
RegWrite, `result_src` is ResultSrc, `pc_src` is PCSrc and so on. A core
connects the blocks to its own PC, register file and memories;
`riscv.single_cycle` connects them for one instruction per clock.

RV32I instruction formats. Every format that has the opcode, rd, funct3, rs1,
rs2 or funct7 field keeps it at the same bits, so decode can slice all of them
before it knows the format. The immediate's bits move around between formats;
bit 31 is always its sign bit.

             31          25 24   20 19   15 14    12 11           7 6      0
    R-type  | funct7       | rs2   | rs1   | funct3 | rd           | opcode |
    I-type  | imm[11:0]            | rs1   | funct3 | rd           | opcode |
    S-type  | imm[11:5]    | rs2   | rs1   | funct3 | imm[4:0]     | opcode |
    B-type  | imm[12|10:5] | rs2   | rs1   | funct3 | imm[4:1|11]  | opcode |
    U-type  | imm[31:12]                            | rd           | opcode |
    J-type  | imm[20|10:1|11|19:12]                 | rd           | opcode |
"""

from enum import IntEnum
from typing import NamedTuple

from pypeline import *

# A `case` compares with a dotted name such as enc.FUNCT3_SLL. A bare name in a
# case would capture the value instead, as in Python, so the cases use `enc.`
# (docs/pypeline_guide.md#match--ifelif-chain).
from riscv import encoding as enc
from riscv.encoding import (
    FUNCT3_LB,
    FUNCT3_LH,
    FUNCT7_ADD,
    FUNCT7_SRA,
    FUNCT7_SRL,
    FUNCT7_SUB,
    opcode_t,
)

# The two SYSTEM instructions a core without CSRs recognizes, as whole words.
INST_ECALL = 0x00000073
INST_EBREAK = 0x00100073
# The other two SYSTEM instructions distinguished by their full encoding.
INST_MRET = 0x30200073
INST_WFI = 0x10500073

# Which bytes of a 32-bit memory word a load or store uses, one bit per byte
# with bit 0 the lowest address. The memory stage shifts the mask left by the
# address's byte offset.
BYTE_MASK = 0b0001
HALF_MASK = 0b0011
WORD_MASK = 0b1111


@enum
class result_src_t(IntEnum):
    """ResultSrc: which value the write-back stage writes to rd.

    Members are not named like result_mux's ports (#358).
    """

    ALU = 0  # execute's result: arithmetic, LUI and AUIPC
    MEMORY = 1  # the loaded value from data memory
    PC_PLUS_4 = 2  # the return address of JAL and JALR


@struct
class system_decoded_t(NamedTuple):
    """The SYSTEM instructions that only a core with traps runs."""

    csr: uint1_t  # CSRRW, CSRRS, CSRRC or an immediate variant
    csr_addr: uint12_t
    csr_write: uint1_t  # it also writes the CSR
    csr_illegal: uint1_t  # an unknown CSR, or a write to a read-only one
    mret: uint1_t
    wfi: uint1_t


@struct
class decoded_t(NamedTuple):
    # Instruction fields, at the bits shown in the module docstring.
    opcode: uint7_t
    rd: uint5_t
    funct3: uint3_t
    rs1: uint5_t
    rs2: uint5_t
    funct7: uint7_t
    # Control signals. Each is 0 unless the instruction needs it.
    reg_write: uint1_t  # RegWrite: write the result to rd
    result_src: result_src_t  # ResultSrc: which result rd gets
    mem_read: uint1_t  # MemRead: a load
    mem_write: uint1_t  # MemWrite: a store
    mem_byte_mask: uint4_t  # bytes a load or store uses (BYTE_, HALF_, WORD_MASK)
    mem_sign_extend: uint1_t  # LB and LH sign-extend; LBU and LHU do not
    pc_src: uint1_t  # PCSrc: the next PC is execute's result, not PC + 4
    # Environment instructions and encodings this decoder does not implement.
    is_ecall: uint1_t
    is_ebreak: uint1_t
    illegal_instruction: uint1_t
    system: system_decoded_t  # for the trap unit, which accepts these encodings


@struct
class reg_write_t(NamedTuple):
    """The register file's write port: write `write_data` to `rd` if `reg_write`."""

    rd: uint5_t
    write_data: uint32_t
    reg_write: uint1_t


@hw_func
def decode_system(instr: uint32_t) -> system_decoded_t:
    """Recognize the SYSTEM instructions outside the base decoder.

    What depends on the instruction alone is decided here, with the rest of decode, so
    that the trap unit starts from a register in a core with one after DECODE.
    """
    rv: system_decoded_t
    rv.mret = instr == INST_MRET
    rv.wfi = instr == INST_WFI
    rv.csr_addr = instr[31:20]
    funct3 = instr[14:12]
    if instr[6:0] == opcode_t.SYSTEM:
        match funct3:
            case enc.FUNCT3_CSRRW | enc.FUNCT3_CSRRWI:
                rv.csr = 1
                rv.csr_write = 1
            case (
                enc.FUNCT3_CSRRS
                | enc.FUNCT3_CSRRC
                | enc.FUNCT3_CSRRSI
                | enc.FUNCT3_CSRRCI
            ):
                rv.csr = 1
                # RS and RC read without writing when rs1/uimm is zero.
                rv.csr_write = instr[19:15] != 0
    csr_known: uint1_t = 0
    match rv.csr_addr:
        case (
            enc.CSR_MSTATUS
            | enc.CSR_MISA
            | enc.CSR_MTVEC
            | enc.CSR_MSCRATCH
            | enc.CSR_MEPC
            | enc.CSR_MCAUSE
            | enc.CSR_MIE
            | enc.CSR_MSTATUSH
            | enc.CSR_MTVAL
            | enc.CSR_MIP
            | enc.CSR_MVENDORID
            | enc.CSR_MARCHID
            | enc.CSR_MIMPID
            | enc.CSR_MHARTID
        ):
            csr_known = 1
    csr_read_only = rv.csr_addr[11:10] == 3
    rv.csr_illegal = rv.csr & (~csr_known | (rv.csr_write & csr_read_only))
    return rv


@hw_func
def decode(instr: uint32_t) -> decoded_t:
    """Control unit: slice the instruction's fields and set the control signals.

    A field left unset is 0, so each opcode sets only the signals it needs.
    Any encoding RV32I does not define sets `illegal_instruction` and
    no write or memory access.
    """
    rv: decoded_t
    rv.opcode = instr[6:0]
    rv.rd = instr[11:7]
    rv.funct3 = instr[14:12]
    rv.rs1 = instr[19:15]
    rv.rs2 = instr[24:20]
    rv.funct7 = instr[31:25]
    match rv.opcode:
        case opcode_t.OP:
            # Only ADD/SUB and SRL/SRA accept the alternate funct7.
            match rv.funct3:
                case enc.FUNCT3_ADD_SUB | enc.FUNCT3_SRL_SRA:
                    rv.reg_write = (rv.funct7 == FUNCT7_ADD) | (rv.funct7 == FUNCT7_SUB)
                case _:
                    rv.reg_write = rv.funct7 == 0
            rv.illegal_instruction = ~rv.reg_write
        case opcode_t.OP_IMM:
            # Only shifts constrain the top seven bits of the immediate.
            match rv.funct3:
                case enc.FUNCT3_SLL:
                    rv.reg_write = rv.funct7 == 0
                case enc.FUNCT3_SRL_SRA:
                    rv.reg_write = (rv.funct7 == FUNCT7_SRL) | (rv.funct7 == FUNCT7_SRA)
                case _:
                    rv.reg_write = 1
            rv.illegal_instruction = ~rv.reg_write
        case opcode_t.LUI | opcode_t.AUIPC:
            # rd = imm (LUI) or PC + imm (AUIPC), computed by execute.
            rv.reg_write = 1
        case opcode_t.JAL:
            # Jump to PC + imm and write the return address PC + 4 to rd.
            rv.pc_src = 1
            rv.reg_write = 1
            rv.result_src = result_src_t.PC_PLUS_4
        case opcode_t.JALR if rv.funct3 == 0:
            # Jump to rs1 + imm and write the return address PC + 4 to rd.
            rv.pc_src = 1
            rv.reg_write = 1
            rv.result_src = result_src_t.PC_PLUS_4
        case opcode_t.BRANCH:
            # Execute compares rs1 with rs2 and supplies the next PC either way.
            match rv.funct3:
                case 0b010 | 0b011:
                    rv.illegal_instruction = 1
                case _:
                    rv.pc_src = 1
        case opcode_t.LOAD:
            # rd = memory[rs1 + imm], extended to 32 bits.
            match rv.funct3:
                case enc.FUNCT3_LW:
                    rv.mem_byte_mask = WORD_MASK
                case enc.FUNCT3_LH | enc.FUNCT3_LHU:
                    rv.mem_byte_mask = HALF_MASK
                    rv.mem_sign_extend = rv.funct3 == FUNCT3_LH
                case enc.FUNCT3_LB | enc.FUNCT3_LBU:
                    rv.mem_byte_mask = BYTE_MASK
                    rv.mem_sign_extend = rv.funct3 == FUNCT3_LB
                case _:
                    rv.illegal_instruction = 1
            if ~rv.illegal_instruction:
                rv.mem_read = 1
                rv.reg_write = 1
                rv.result_src = result_src_t.MEMORY
        case opcode_t.STORE:
            # memory[rs1 + imm] = the low bytes of rs2.
            match rv.funct3:
                case enc.FUNCT3_SW:
                    rv.mem_byte_mask = WORD_MASK
                case enc.FUNCT3_SH:
                    rv.mem_byte_mask = HALF_MASK
                case enc.FUNCT3_SB:
                    rv.mem_byte_mask = BYTE_MASK
                case _:
                    rv.illegal_instruction = 1
            rv.mem_write = ~rv.illegal_instruction
        case opcode_t.MISC_MEM:
            # FENCE is a no-op on this in-order core. FENCE.I is unsupported.
            rv.illegal_instruction = rv.funct3 != 0
        case opcode_t.SYSTEM:
            rv.is_ecall = instr == INST_ECALL
            rv.is_ebreak = instr == INST_EBREAK
            rv.illegal_instruction = ~(rv.is_ecall | rv.is_ebreak)
        case _:
            rv.illegal_instruction = 1
    rv.system = decode_system(instr)
    return rv


@hw_func
def imm_gen(instr: uint32_t) -> int32_t:
    """Immediate generator: gather the immediate's bits and sign-extend them.

    Each format scatters the immediate differently (see the module
    docstring). B and J immediates are byte offsets with bit 0 always zero.
    U immediates fill the upper 20 bits. Instructions without an immediate
    get the I-type bits, which nothing uses.
    """
    opcode = instr[6:0]
    i_imm: int12_t = instr[31:20]
    s_imm: int12_t = concat(instr[31:25], instr[11:7])
    b_imm: int13_t = concat(instr[31], instr[7], instr[30:25], instr[11:8], uint1_t(0))
    u_imm: uint32_t = concat(instr[31:12], uint12_t(0))
    j_imm: int21_t = concat(
        instr[31], instr[19:12], instr[20], instr[30:21], uint1_t(0)
    )
    imm: int32_t = i_imm
    match opcode:
        case opcode_t.STORE:
            imm = s_imm
        case opcode_t.BRANCH:
            imm = b_imm
        case opcode_t.LUI | opcode_t.AUIPC:
            imm = u_imm
        case opcode_t.JAL:
            imm = j_imm
    return imm


@hw_func
def execute(
    pc: uint32_t,
    pc_plus4: uint32_t,
    decoded: decoded_t,
    imm: int32_t,
    read_data1: uint32_t,
    read_data2: uint32_t,
) -> uint32_t:
    """ALU and branch unit: compute the instruction's one 32-bit result.

    The result is the arithmetic value for OP, OP-IMM, LUI and AUIPC, the
    memory address for a load or store, and the next PC for a jump or branch.
    A branch compares rs1 with rs2 here and returns its target if taken and
    PC + 4 if not, so `pc_src` can select the result for every branch.

    Each instruction has an operator of its own here, as the ISA manual lists
    them: separate adders, comparators and shifters for the register and
    immediate forms, and a comparator for each branch. No core instantiates it.
    The cores instantiate `execute_shared_units`, which computes the same results
    in fewer cells (pypeline_riscv_guide.md#the-datapath).
    """
    result: uint32_t = 0
    # The same register bits read as two's-complement numbers, for SLT,
    # SLTI, SRA, SRAI, BLT and BGE.
    signed1: int32_t = read_data1
    signed2: int32_t = read_data2
    imm_bits: uint32_t = imm
    # Shifts use only the low five bits of rs2 or of the immediate.
    shamt_reg: uint5_t = read_data2[4:0]
    shamt_imm: uint5_t = imm_bits[4:0]
    # PCTarget: the branch, JAL and AUIPC adder.
    pc_plus_imm: uint32_t = pc + imm_bits
    match decoded.opcode:
        case opcode_t.OP:
            match decoded.funct3:
                case enc.FUNCT3_ADD_SUB:
                    if decoded.funct7 == FUNCT7_SUB:
                        result = read_data1 - read_data2
                    else:
                        result = read_data1 + read_data2
                case enc.FUNCT3_SLT:
                    result = signed1 < signed2
                case enc.FUNCT3_SLTU:
                    result = read_data1 < read_data2
                case enc.FUNCT3_AND:
                    result = read_data1 & read_data2
                case enc.FUNCT3_OR:
                    result = read_data1 | read_data2
                case enc.FUNCT3_XOR:
                    result = read_data1 ^ read_data2
                case enc.FUNCT3_SLL:
                    result = read_data1 << shamt_reg
                case enc.FUNCT3_SRL_SRA:
                    if decoded.funct7 == FUNCT7_SRA:
                        result = signed1 >> shamt_reg
                    else:
                        result = read_data1 >> shamt_reg
        case opcode_t.OP_IMM:
            match decoded.funct3:
                case enc.FUNCT3_ADD_SUB:
                    result = read_data1 + imm_bits
                case enc.FUNCT3_AND:
                    result = read_data1 & imm_bits
                case enc.FUNCT3_OR:
                    result = read_data1 | imm_bits
                case enc.FUNCT3_XOR:
                    result = read_data1 ^ imm_bits
                case enc.FUNCT3_SLL:
                    result = read_data1 << shamt_imm
                case enc.FUNCT3_SLT:
                    result = signed1 < imm
                case enc.FUNCT3_SLTU:
                    result = read_data1 < imm_bits
                case enc.FUNCT3_SRL_SRA:
                    if decoded.funct7 == FUNCT7_SRA:
                        result = signed1 >> shamt_imm
                    else:
                        result = read_data1 >> shamt_imm
        case opcode_t.AUIPC | opcode_t.JAL:
            result = pc_plus_imm
        case opcode_t.LUI:
            result = imm_bits
        case opcode_t.BRANCH:
            taken: uint1_t = 0
            match decoded.funct3:
                case enc.FUNCT3_BLT:
                    taken = signed1 < signed2
                case enc.FUNCT3_BLTU:
                    taken = read_data1 < read_data2
                case enc.FUNCT3_BGE:
                    taken = signed1 >= signed2
                case enc.FUNCT3_BGEU:
                    taken = read_data1 >= read_data2
                case enc.FUNCT3_BEQ:
                    taken = read_data1 == read_data2
                case enc.FUNCT3_BNE:
                    taken = read_data1 != read_data2
            result = pc_plus_imm if taken else pc_plus4
        case opcode_t.JALR:
            # JALR clears bit 0 of the sum, so the target is always even.
            target: uint32_t = read_data1 + imm_bits
            target[0] = 0
            result = target
        case opcode_t.LOAD | opcode_t.STORE:
            # The memory address.
            result = read_data1 + imm_bits
    return result


@hw_func
def reverse_bits(x: uint32_t) -> uint32_t:
    """x with its bit order reversed: bit 0 moves to bit 31 and bit 31 to bit 0.

    The slice x[0:31] would say this, but it builds as x[31:0] (#405).
    """
    bits: uint1_t[32] = uint_to_array_le(x, 1)
    reversed_bits: uint1_t[32]
    for i in range(32):
        reversed_bits[i] = bits[31 - i]
    return array_to_uint_le(reversed_bits)


@hw_func
def execute_shared_units(
    pc: uint32_t,
    pc_plus4: uint32_t,
    decoded: decoded_t,
    imm: int32_t,
    read_data1: uint32_t,
    read_data2: uint32_t,
) -> uint32_t:
    """ALU and branch unit: compute the instruction's one 32-bit result.

    The result is the arithmetic value for OP, OP-IMM, LUI and AUIPC, the
    memory address for a load or store, and the next PC for a jump or branch.
    A branch compares rs1 with rs2 here and returns its target if taken and
    PC + 4 if not, so `pc_src` can select the result for every branch.

    As in the textbook ALU, the instructions share one adder, one subtractor
    and one shifter. Their second operand, SrcB, is rs2 for OP and BRANCH and
    the immediate for the rest. The subtractor's sign answers every less-than,
    signed or unsigned, so only BEQ and BNE compare for equality on their own.
    A left shift is a right shift of the bit-reversed value, so SLL, SRL and SRA
    share one shifter: the reversal is wiring, and only its muxes cost cells.

    `execute` computes the same results with an operator for each instruction.
    Sharing the units is the larger of the two cuts that let both multi-cycle
    cores fit the pico-ice (pypeline_riscv_guide.md#the-datapath).
    """
    result: uint32_t = 0
    imm_bits: uint32_t = imm
    # SrcB: rs2 or the immediate.
    src_b: uint32_t = imm_bits
    if (decoded.opcode == opcode_t.OP) | (decoded.opcode == opcode_t.BRANCH):
        src_b = read_data2
    # The adder: ADD, ADDI, JALR and the load and store address.
    added: uint32_t = read_data1 + src_b
    # PCTarget: the branch, JAL and AUIPC adder.
    pc_plus_imm: uint32_t = pc + imm_bits

    # The subtractor: rs1 - SrcB in 33 bits, both sign-extended for a signed
    # comparison and zero-extended for SLTU, SLTIU, BLTU and BGEU, so the top
    # bit is rs1 < SrcB. The low 32 bits are SUB's result.
    is_unsigned: uint1_t = decoded.funct3[0]
    if decoded.opcode == opcode_t.BRANCH:
        is_unsigned = decoded.funct3[1]
    left_ext: uint33_t = concat(read_data1[31] & ~is_unsigned, read_data1)
    right_ext: uint33_t = concat(src_b[31] & ~is_unsigned, src_b)
    difference: uint33_t = left_ext - right_ext
    subtracted: uint32_t = difference
    less: uint1_t = difference[32]

    # The shifter shifts right by the low five bits of SrcB. SRA and SRAI shift
    # in copies of rs1's sign bit, and a left shift reverses the bits on the
    # way in and on the way out. The amount has the 33-bit shifter's six bits (#443).
    shamt: uint6_t = src_b[4:0]
    shift_left: uint1_t = decoded.funct3 == enc.FUNCT3_SLL
    reversed_rs1 = reverse_bits(read_data1)
    shift_in: uint32_t = read_data1
    if shift_left:
        shift_in = reversed_rs1
    fill: uint1_t = read_data1[31] & (decoded.funct7 == FUNCT7_SRA) & ~shift_left
    shift_wide: int33_t = concat(fill, shift_in)
    shifted_wide: int33_t = shift_wide >> shamt
    shifted: uint32_t = shifted_wide
    reversed_shifted = reverse_bits(shifted)
    shift_result: uint32_t = shifted
    if shift_left:
        shift_result = reversed_shifted

    match decoded.opcode:
        case opcode_t.OP | opcode_t.OP_IMM:
            match decoded.funct3:
                case enc.FUNCT3_ADD_SUB:
                    result = added
                    if (decoded.opcode == opcode_t.OP) & (decoded.funct7 == FUNCT7_SUB):
                        result = subtracted
                case enc.FUNCT3_SLT | enc.FUNCT3_SLTU:
                    result = less
                case enc.FUNCT3_AND:
                    result = read_data1 & src_b
                case enc.FUNCT3_OR:
                    result = read_data1 | src_b
                case enc.FUNCT3_XOR:
                    result = read_data1 ^ src_b
                case enc.FUNCT3_SLL | enc.FUNCT3_SRL_SRA:
                    result = shift_result
        case opcode_t.AUIPC | opcode_t.JAL:
            result = pc_plus_imm
        case opcode_t.LUI:
            result = imm_bits
        case opcode_t.BRANCH:
            taken: uint1_t = 0
            match decoded.funct3:
                case enc.FUNCT3_BLT | enc.FUNCT3_BLTU:
                    taken = less
                case enc.FUNCT3_BGE | enc.FUNCT3_BGEU:
                    taken = ~less
                case enc.FUNCT3_BEQ:
                    taken = read_data1 == read_data2
                case enc.FUNCT3_BNE:
                    taken = read_data1 != read_data2
            result = pc_plus_imm if taken else pc_plus4
        case opcode_t.JALR:
            # JALR clears bit 0 of the sum, so the target is always even.
            target: uint32_t = added
            target[0] = 0
            result = target
        case opcode_t.LOAD | opcode_t.STORE:
            # The memory address.
            result = added
    return result


@hw_func
def result_mux(
    decoded: decoded_t, alu_result: uint32_t, read_data: uint32_t, pc_plus4: uint32_t
) -> uint32_t:
    """The ResultSrc mux: choose the value written to rd."""
    result = alu_result
    match decoded.result_src:
        case result_src_t.MEMORY:
            result = read_data
        case result_src_t.PC_PLUS_4:
            result = pc_plus4
    return result


@hw_func
def next_pc_mux(
    decoded: decoded_t, alu_result: uint32_t, pc_plus4: uint32_t
) -> uint32_t:
    """The PCSrc mux: jumps and branches take execute's result, the rest PC + 4."""
    return alu_result if decoded.pc_src else pc_plus4
