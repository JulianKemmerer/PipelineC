"""Compare RV32I instruction records independently of their cycle numbers.

A record is the instruction trace and its optional trap, MRET or CSR line.
Fields the instruction does not use are ignored. For example, the address
on an ADD has no memory meaning and need not agree between cores.
"""

from pathlib import Path
import sys
from typing import NamedTuple

from _riscv_cycles import line_cycles

# Import the simulation driver's tagged-line parser.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from pypeline_sim_debug import _cycles_of_debug_lines


class InstructionRecord(NamedTuple):
    instruction: str
    trap: str | None = None

    @property
    def fields(self):
        return _fields(self.instruction)

    @property
    def opcode(self):
        return int(self.fields["instr"], 16) & 0x7F


def _fields(line):
    return dict(item.split("=", 1) for item in line.split())


def _payload(line):
    if line.startswith("[SIM DEBUG PRINT: "):
        return line.split("]: ", 1)[1]
    return line


def read_records(text):
    records = []
    for line in map(_payload, text.splitlines()):
        if line.startswith("pc="):
            records.append(InstructionRecord(line))
        elif line.startswith("trap="):
            assert records and records[-1].trap is None, f"unpaired trap line: {line}"
            records[-1] = InstructionRecord(records[-1].instruction, line)
    return records


def record_cycles(text):
    return [
        cycle
        for cycle, lines in _cycles_of_debug_lines(text).items()
        for line in lines
        if _payload(line).startswith("pc=")
    ]


def record_access(record, mmio):
    if record.opcode not in (0x03, 0x23):
        return None
    trap = _fields(record.trap) if record.trap is not None else {}
    fault = trap.get("trap") == "1"
    if int(record.fields["addr"], 16) in mmio and (
        not fault or int(trap["cause"], 0) in (5, 7)
    ):
        return "device"
    if fault and int(trap["cause"], 0) == 2:
        return None  # an illegal word with a load's or store's opcode
    # Any other fault reads the data RAM, and takes a load's cycles.
    return "ram"


def check_distances(records, cycles, table, first_fetch, mmio, extra_device_cycles=0):
    """Check the cycles between completions against the configuration's lines.

    Mapped devices respond independently of the data memory's output registers.
    extra_device_cycles accounts for a registered map request.
    A fetch fault counts as the instruction its aliased word holds, so one on an illegal
    word with a load's or store's opcode isn't covered by this check.
    """
    assert len(records) == len(cycles), "records without cycles"
    previous = first_fetch - table.imem_addr_from_pc_reg
    for index, (record, cycle) in enumerate(zip(records, cycles)):
        access = record_access(record, mmio)
        distance = line_cycles(table, access)
        if access == "device":
            distance += extra_device_cycles
        assert (
            cycle == previous + distance
        ), f"record {index} at cycle {cycle}, expected {previous + distance}"
        previous = cycle


def _compare_fields(index, lhs, rhs, expected, actual, fields):
    for field in fields:
        assert (
            expected[field] == actual[field]
        ), f"record {index} differs in {field}\nexpected: {lhs}\n  actual: {rhs}"


def compare_records(expected, actual):
    for index, (lhs, rhs) in enumerate(zip(expected, actual)):
        a, b = lhs.fields, rhs.fields
        fields = ["pc", "instr", "reg_write"]
        if a["reg_write"] == "1":
            fields.extend(("rd", "data"))
        if lhs.opcode == 0x03:
            fields.extend(("addr", "mask"))
        elif lhs.opcode == 0x23:
            fields.extend(("mem_write", "addr", "store", "mask"))
        _compare_fields(index, lhs.instruction, rhs.instruction, a, b, fields)
        if lhs.trap is not None or rhs.trap is not None:
            assert lhs.trap is not None and rhs.trap is not None, (
                f"record {index} differs in trap line\n"
                f"expected: {lhs}\n  actual: {rhs}"
            )
            a, b = _fields(lhs.trap), _fields(rhs.trap)
            fields = ["trap", "mret", "next_pc", "csr_write"]
            if a["trap"] == "1":
                fields.append("cause")
            if a["csr_write"] == "1":
                fields.extend(("csr", "csr_data"))
            _compare_fields(index, lhs.trap, rhs.trap, a, b, fields)
    assert len(expected) == len(
        actual
    ), f"record count differs: expected {len(expected)}, got {len(actual)}"
