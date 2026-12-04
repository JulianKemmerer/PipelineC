"""RV32I and machine-mode instruction field encodings used by the hardware decoders."""

from enum import IntEnum

from pypeline import enum


@enum
class opcode_t(IntEnum):
    """Instruction bits 6:0. The raw instruction can also contain reserved codes."""

    LUI = 0b0110111  # U: LUI
    AUIPC = 0b0010111  # U: AUIPC
    JAL = 0b1101111  # J: JAL
    JALR = 0b1100111  # I: JALR
    BRANCH = 0b1100011  # B: BEQ BNE BLT BGE BLTU BGEU
    LOAD = 0b0000011  # I: LB LH LW LBU LHU
    STORE = 0b0100011  # S: SB SH SW
    OP_IMM = 0b0010011  # I: ADDI SLTI SLTIU XORI ORI ANDI SLLI SRLI SRAI
    OP = 0b0110011  # R: ADD SUB SLL SLT SLTU XOR SRL SRA OR AND
    MISC_MEM = 0b0001111  # I: FENCE
    SYSTEM = 0b1110011  # I: ECALL EBREAK


# ALU operations of OP and OP-IMM, instruction bits 14:12 (funct3). The
# register and immediate forms share a code: ADD and ADDI are both 000.
FUNCT3_ADD_SUB = 0b000
FUNCT3_SLL = 0b001
FUNCT3_SLT = 0b010
FUNCT3_SLTU = 0b011
FUNCT3_XOR = 0b100
FUNCT3_SRL_SRA = 0b101
FUNCT3_OR = 0b110
FUNCT3_AND = 0b111
# Instruction bits 31:25 (funct7) pick SUB over ADD and SRA over SRL. For
# SRLI and SRAI the same bits are the top of the immediate.
FUNCT7_ADD = 0b0000000
FUNCT7_SUB = 0b0100000
FUNCT7_SRL = 0b0000000
FUNCT7_SRA = 0b0100000

# Branch comparisons, funct3 of OP_BRANCH. Codes 010 and 011 are unused.
FUNCT3_BEQ = 0b000
FUNCT3_BNE = 0b001
FUNCT3_BLT = 0b100
FUNCT3_BGE = 0b101
FUNCT3_BLTU = 0b110
FUNCT3_BGEU = 0b111

# Access widths, funct3 of OP_LOAD and OP_STORE. Bit 2 set means a load
# zero-extends its result instead of sign-extending it.
FUNCT3_LB = 0b000
FUNCT3_LH = 0b001
FUNCT3_LW = 0b010
FUNCT3_LBU = 0b100
FUNCT3_LHU = 0b101
FUNCT3_SB = 0b000
FUNCT3_SH = 0b001
FUNCT3_SW = 0b010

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
