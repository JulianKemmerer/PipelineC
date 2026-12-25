"""Check RV32I encoding legality before the trap unit can suppress side effects."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "include/pypeline")]

from pypeline import sim_call
from riscv.rv32i import decode, result_src_t


def check_encoding(word, legal):
    decoded = sim_call(decode, instr=word)
    assert decoded.illegal_instruction == int(not legal), hex(word)
    if not legal:
        assert not any(
            (
                decoded.reg_write,
                decoded.pc_src,
                decoded.mem_read,
                decoded.mem_write,
                decoded.mem_byte_mask,
                decoded.mem_sign_extend,
                decoded.is_ecall,
                decoded.is_ebreak,
            )
        ), (hex(word), decoded)
        assert decoded.result_src == result_src_t.ALU, (hex(word), decoded)


def test_base_decoder_legality():
    # Independent ISA encodings also catch a misnumbered constant in the decoder.
    opcodes = {0x03, 0x0F, 0x13, 0x17, 0x23, 0x33, 0x37, 0x63, 0x67, 0x6F, 0x73}
    for opcode in range(128):
        check_encoding(opcode, opcode in opcodes)

    for funct3 in range(8):
        fields = funct3 << 12
        check_encoding(fields | 0x03, funct3 in (0, 1, 2, 4, 5))  # loads
        check_encoding(fields | 0x23, funct3 in (0, 1, 2))  # stores
        check_encoding(fields | 0x63, funct3 not in (2, 3))  # branches
        check_encoding(fields | 0x67, funct3 == 0)  # JALR
        check_encoding(fields | 0x0F, funct3 == 0)  # FENCE
        for funct7 in range(128):
            upper = fields | (funct7 << 25)
            # On OP, only SUB and SRA select funct7=0x20.
            check_encoding(
                upper | 0x33, funct7 == 0 or (funct7 == 0x20 and funct3 in (0, 5))
            )
            # On OP-IMM, only shifts constrain the immediate's upper bits.
            check_encoding(
                upper | 0x13,
                funct3 not in (1, 5) or funct7 == 0 or (funct3 == 5 and funct7 == 0x20),
            )

    for word in (0x00000073, 0x00100073):  # ECALL and EBREAK require the exact word
        check_encoding(word, True)
        for bit in (7, 12, 15, 21, 31):
            check_encoding(word ^ (1 << bit), False)


def test_csr_access_legality():
    # The machine CSRs the guide lists, by the privileged specification's addresses.
    read_write = {0x300, 0x301, 0x304, 0x305, 0x310, 0x340, 0x341, 0x342, 0x343, 0x344}
    read_only = {0xF11, 0xF12, 0xF13, 0xF14}
    csrrs, csrrw, rs1 = 0b010 << 12, 0b001 << 12, 1 << 15
    for address in range(4096):
        word = address << 20 | 0x73
        read = sim_call(decode, instr=word | csrrs).system
        known = address in read_write | read_only
        assert (read.csr, read.csr_write, read.csr_illegal) == (1, 0, not known), hex(
            address
        )
    for address in read_write | read_only | {0x7C0, 0xC00}:
        word = address << 20 | 0x73
        for write in (csrrw, csrrs | rs1):
            system = sim_call(decode, instr=word | write).system
            assert system.csr_write & system.csr
            assert system.csr_illegal == int(address not in read_write), hex(address)


def test_other_system_instructions():
    for word, name in ((0x30200073, "mret"), (0x10500073, "wfi")):
        for bit in (None, 7, 15, 21, 31):  # both require the exact word
            system = sim_call(
                decode, instr=word ^ (0 if bit is None else 1 << bit)
            ).system
            assert getattr(system, name) == int(bit is None), (name, bit)
            assert not (system.csr or system.csr_illegal), (name, bit)


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
