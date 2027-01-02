"""Where a multi-cycle RV32I core's clock edges fall: its named configurations.

Build a multi-cycle core with one of the CONFIGURATIONS below, for example
`-D CORE=fsm -D CORE_CONFIG=MOST_REGISTERS` on the example top. A configuration is
written as instruction lines: the blocks an instruction passes through, in order, from
the PC to the next PC, with a `|` at each register stage, a clock edge the instruction
waits for. Every instruction is on the `other` line except loads and stores, which
also pass through the data memory (MEM). parse_configuration checks the lines and
turns them into the CoreTable both cores read, and TABLES holds the table of each named
configuration. pypeline_riscv_guide.md#cores-and-configurations lists the cycles each
takes and the hardware each register stage becomes.
"""

from dataclasses import dataclass


# Instruction lines for each named configuration. Add an entry to make a new name
# for -D CORE_CONFIG.
CONFIGURATIONS = {
    # The register file in LUTs or flip-flops, read in decode's cycle: the fewest
    # register stages.
    "REGFILE_COMB": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD EXE WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_COMB with a register after execute on the `other` line only, where loads and
    # stores wait for the data memory's own.
    "REGFILE_COMB_OTHER_EXE_REG": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD EXE | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # The register file in block RAM, which reads on a clock edge. The default.
    "REGFILE_BRAM": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with a register after execute on the `other` line only.
    "REGFILE_BRAM_OTHER_EXE_REG": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with an output register after combinational execute.
    "REGFILE_BRAM_EXE_OUT": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE | MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with one pipeline register inside execute.
    "EXE_LATENCY_1": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with two pipeline registers inside execute.
    "EXE_LATENCY_2": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # A register on execute's request and one on its result, four pipeline registers
    # inside it and a write-back register before trap selection. Chosen for the Arty's
    # --pins builds; it no longer meets 100 MHz through OpenXC7 (docs/cpu_planning.md).
    "EXE_IO_LATENCY_4_WB_REG": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$input | EXE$start | | | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$input | EXE$start | | | | EXE$end | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with an output register on the IMEM, register file and data memory.
    "MEM_OUT_REGS": (
        "other:       PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC"
    ),
    # REGFILE_BRAM with an input register on the memory stage, for loads and stores.
    "MEM_INPUT_REG": (
        "other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE | MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # StreamSoC's core without its execute registers: REGFILE_BRAM, with the IMEM
    # reading the PC register.
    "STREAMSOC_COMB_EXE": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # StreamSoC's core: registers before and after execute, with the IMEM reading the
    # PC register.
    "STREAMSOC": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE | MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC"
    ),
    # STREAMSOC with two pipeline registers inside execute and an output register on
    # each memory. The original configuration before the write-back register option.
    "MOST_REGISTERS": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC"
    ),
    # MOST_REGISTERS with a combinational execute.
    "MOST_REGISTERS_COMB_EXE": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE | WRITE_BACK TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE | MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC"
    ),
    # MOST_REGISTERS with a register between write-back and trap selection.
    "MOST_REGISTERS_WB_REG": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK | TRAP NEXT_PC"
    ),
    # One more pipeline register inside execute for the staged Arty core.
    "MOST_REGISTERS_WB_REG_EXE3": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE$start | | | EXE$end | MEM$start | MEM$end | WRITE_BACK | TRAP NEXT_PC"
    ),
    # MOST_REGISTERS_WB_REG with one register-file output stage instead of two.
    "WB_REG_RF1": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE$start | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF1 with a third register inside execute.
    "WB_REG_RF1_EXE3": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE$start | | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | EXE$start | | | EXE$end | MEM$start | MEM$end | WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF1 without register-file or data RAM output stages.
    "WB_REG_RF0_DM0": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF0_DM0 with one internal execute register.
    "WB_REG_RF0_DM0_EXE1": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF0_DM0 with combinational execute.
    "WB_REG_RF0_DM0_EXE0": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF0_DM0_EXE0 with the next PC forwarded directly to the IMEM.
    "WB_REG_RF0_DM0_EXE0_PC_BYPASS": (
        "other:       PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF0_DM0_EXE0_PC_BYPASS with the execute result held only for memory requests.
    "WB_REG_MEM_IN_PC_BYPASS": (
        "other:       PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_RF1 with the execute request registered at execute's input.
    "WB_REG_EXE_INPUT": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE$start | | EXE$end | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE$start | | EXE$end | MEM$start | MEM$end | WRITE_BACK | TRAP NEXT_PC"
    ),
    # Combinational execute with both boundary registers and no data RAM output stage.
    "WB_REG_EXE_IO_DM0": (
        "other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_EXE_IO_DM0 with the next PC forwarded directly to the IMEM.
    "WB_REG_EXE_IO_DM0_PC_BYPASS": (
        "other:       PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE | WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
    # WB_REG_MEM_IN_PC_BYPASS with the execute request registered at execute's input.
    "WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS": (
        "other:       PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE WRITE_BACK | TRAP NEXT_PC\n"
        "load, store: PC FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end EXE$input | EXE | MEM$start | MEM$end WRITE_BACK | TRAP NEXT_PC"
    ),
}


@dataclass(frozen=True)
class CoreTable:
    """What a configuration's register stages become: unit latencies and registers."""

    name: str
    imem_addr_from_pc_reg: bool  # The IMEM reads the PC register's output.
    imem_out_regs: int  # FETCH$end | ...: registers after the IMEM's registered read.
    regfile_read_latency: int  # 1 in block RAM (REG_RD$start | REG_RD$end), 0 in LUTs.
    regfile_out_regs: int  # REG_RD$end | ...: registers after the register file.
    exe_latency: int  # EXE$start | ... EXE$end: execute's AUTO_PIPELINE registers.
    exe_output_reg: bool  # EXE$end |: execute's output register, on every line.
    mem_input_reg: bool  # EXE | MEM$start on the load and store lines only.
    dmem_out_regs: int  # MEM$end | ...: registers after the data memory's read.
    write_back_reg: bool = False  # WRITE_BACK |: save the result before trap selection.
    exe_input_reg: bool = False  # EXE$input |: save the entire execute request.
    other_exe_reg: bool = False  # EXE$end | on the other line only.

    @property
    def other_cycles(self):
        """Register stages on the other line, with each unit at its fixed latency."""
        return (
            self.imem_addr_from_pc_reg
            + 1
            + self.imem_out_regs
            + self.regfile_read_latency
            + self.regfile_out_regs
            + self.exe_input_reg
            + self.exe_latency
            + self.exe_output_reg
            + self.other_exe_reg
            + self.write_back_reg
        )

    @property
    def cycles_outside_mem(self):
        """Register stages on the load and store lines before MEM$start and after MEM.

        A load or store takes these and its data memory's or device's latency.
        """
        return self.other_cycles - self.other_exe_reg + self.mem_input_reg

    @property
    def memory_cycles(self):
        """Register stages on the load and store line, the map at the DMEM's latency."""
        return self.cycles_outside_mem + 1 + self.dmem_out_regs

    @property
    def cycles_per_instruction(self):
        """Register stages on the longest line, with each unit at its fixed latency."""
        return max(self.other_cycles, self.memory_cycles)


# The blocks in instruction order. EXE$input is optional, and only memory instructions use MEM.
BLOCKS = (
    "PC",
    "FETCH",
    "DECODE",
    "REG_RD",
    "EXE$input",
    "EXE",
    "MEM",
    "WRITE_BACK",
    "TRAP",
    "NEXT_PC",
)
# Instruction classes understood by the multi-cycle cores.
CLASSES = ("other", "load", "store")
# Block order for each class.
CLASS_BLOCKS = {
    kind: tuple(b for b in BLOCKS if kind != "other" or b != "MEM") for kind in CLASSES
}
# The units and the register stages each one's own latency can have, between NAME$start
# and NAME$end: the PC can bypass to fetch, the memories read on one clock edge, the
# register file on one or none, and execute's AUTO_PIPELINE on any number.
UNIT_LATENCIES = {
    "PC": (0, 1),
    "FETCH": (1, 1),
    "REG_RD": (0, 1),
    "EXE": (0, None),
    "MEM": (1, 1),
}
# What each unit is called in a diagnostic.
_UNIT_NAMES = {
    "PC": "the PC register",
    "FETCH": "the IMEM",
    "REG_RD": "the register file",
    "EXE": "execute",
    "MEM": "the data memory",
}
# The register stages the cores can build after each block, at most; the other line can
# add a second stage after EXE for non-memory instructions.
AFTER_LIMITS = {
    "PC": 0,
    "FETCH": None,  # IMEM output registers
    "DECODE": 0,
    "REG_RD": None,  # register file output registers
    "EXE$input": 1,  # execute's input register, on every line
    "EXE": 1,  # execute's output register, or the memory stage's input register
    "MEM": None,  # data memory output registers
    "WRITE_BACK": 1,  # register the default write-back and next PC before TRAP
    "TRAP": 0,
    "NEXT_PC": 0,
}
# Where the guide explains which lines may differ.
LINES_HELP = "include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations"


def parse_configuration(name, text):
    """Turn instruction lines into the table read by the cores."""
    # Join each line's continuations, and skip blank and comment lines.
    lines = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        if ":" in raw:
            lines.append(raw)
        elif lines:
            lines[-1] += " " + raw
        else:
            raise ValueError(
                f"{name}: continuation before a class line: {' '.join(raw.split())!r}"
            )

    # Check each line on its own, and count the register stages inside each unit and
    # after each block.
    known = {"|", *BLOCKS}
    known.update(f"{unit}${end}" for unit in UNIT_LATENCIES for end in ("start", "end"))
    parsed = []
    for raw in lines:
        line = " ".join(raw.split())
        label, body = line.split(":", 1)
        kinds = [part.strip() for part in label.split(",")]
        for kind in kinds:
            if kind not in CLASSES:
                raise ValueError(
                    f"{name}: unknown class {kind!r}; choose from {CLASSES}: {line!r}"
                )
        tokens = body.split()
        # Accept the original spelling of the PC register stage.
        if tokens[:2] == ["PC", "|"]:
            tokens[:2] = ["PC$start", "|", "PC$end"]
        for token in tokens:
            if token not in known:
                raise ValueError(
                    f"{name}: unknown token {token!r}; a line runs from PC to NEXT_PC: {line!r}"
                )
        if any(CLASS_BLOCKS[kind] != CLASS_BLOCKS[kinds[0]] for kind in kinds):
            raise ValueError(
                f"{name}: {', '.join(kinds)} pass through different blocks; give them separate lines: {line!r}"
            )
        inside, after = _count_stages(name, tokens, CLASS_BLOCKS[kinds[0]], line)
        for unit, (fewest, most) in UNIT_LATENCIES.items():
            if unit not in inside:
                continue
            if inside[unit] < fewest:
                raise ValueError(
                    f"{name}: {_UNIT_NAMES[unit]} reads on a clock edge: write {unit}$start | {unit}$end: {line!r}"
                )
            if most is not None and inside[unit] > most:
                if unit == "PC":
                    raise ValueError(
                        f"{name}: {_UNIT_NAMES[unit]} takes at most one register stage: {line!r}"
                    )
                raise ValueError(
                    f"{name}: {_UNIT_NAMES[unit]} reads on at most {most} clock edge; put its output registers after {unit}$end: {line!r}"
                )
        for block, count in after.items():
            most = 2 if block == "EXE" and "other" in kinds else AFTER_LIMITS[block]
            if most is None or count <= most:
                continue
            if block == "NEXT_PC":
                raise ValueError(
                    f"{name}: no register stage after NEXT_PC; for the IMEM to read the PC register, start the line with PC$start | PC$end: {line!r}"
                )
            if most == 0:
                raise ValueError(
                    f"{name}: {block} |: the cores build no register there: {line!r}"
                )
            raise ValueError(
                f"{name}: {block} | takes at most {most} register stage: {line!r}"
            )
        parsed.append((kinds, inside, after, line))

    # Check the lines against each other: one line per class, each unit's latency the
    # same on every line, and the register stages after each block the same on every
    # line except after EXE, where the other line may add a non-memory stage and the
    # memory lines may instead add the memory stage's input register.
    by_class = {}
    for kinds, inside, after, line in parsed:
        for kind in kinds:
            if kind in by_class:
                raise ValueError(f"{name}: duplicate class {kind!r}: {line!r}")
            by_class[kind] = (inside, after, line)
    for kind in CLASSES:
        if kind not in by_class:
            raise ValueError(f"{name}: missing class {kind!r}")
    for unit in UNIT_LATENCIES:
        users = ("load", "store") if unit == "MEM" else CLASSES
        first_inside, _, first_line = by_class[users[0]]
        for kind in users[1:]:
            inside, _, line = by_class[kind]
            if first_inside[unit] != inside[unit]:
                raise ValueError(
                    f"{name}: {unit} latency differs: {first_line!r}; {line!r}"
                )
    _, other, other_line = by_class["other"]
    for kind in ("load", "store"):
        _, after, line = by_class[kind]
        for block in other:
            if block != "EXE" and other[block] != after[block]:
                raise ValueError(
                    f"{name}: register stages after {block} differ ({LINES_HELP}): {other_line!r}; {line!r}"
                )
        if (other["EXE"], after["EXE"]) not in {
            (0, 0),
            (0, 1),
            (1, 0),
            (1, 1),
            (2, 1),
        }:
            raise ValueError(
                f"{name}: register stages after EXE must be shared, memory-only or one extra on the other line ({LINES_HELP}): {other_line!r}; {line!r}"
            )
    load_inside, load, load_line = by_class["load"]
    store_inside, store, store_line = by_class["store"]
    if (load_inside, load) != (store_inside, store):
        raise ValueError(
            f"{name}: load and store register stages differ: {load_line!r}; {store_line!r}"
        )

    other_inside = by_class["other"][0]
    exe_output = bool(other["EXE"] and load["EXE"])
    other_exe = other["EXE"] > load["EXE"]
    return CoreTable(
        name=name,
        imem_addr_from_pc_reg=bool(other_inside["PC"]),
        imem_out_regs=other["FETCH"],
        regfile_read_latency=other_inside["REG_RD"],
        regfile_out_regs=other["REG_RD"],
        exe_latency=other_inside["EXE"],
        exe_output_reg=exe_output,
        mem_input_reg=bool(load["EXE"]) and not other["EXE"],
        dmem_out_regs=load["MEM"],
        write_back_reg=bool(other["WRITE_BACK"]),
        exe_input_reg=bool(other["EXE$input"]),
        other_exe_reg=other_exe,
    )


def _count_stages(name, tokens, blocks, line):
    """Count the register stages inside each unit and after each block of one line."""
    inside = {}
    after = {}
    pos = 0

    def register_stages():
        nonlocal pos
        count = 0
        while pos < len(tokens) and tokens[pos] == "|":
            count += 1
            pos += 1
        return count

    for block in blocks:
        token = tokens[pos] if pos < len(tokens) else None
        if block == "EXE$input" and token != block:
            after[block] = 0
            continue
        if token == block:
            pos += 1
            if block in UNIT_LATENCIES:
                inside[block] = 0
        elif block in UNIT_LATENCIES and token == f"{block}$start":
            pos += 1
            inside[block] = register_stages()
            if pos >= len(tokens) or tokens[pos] != f"{block}$end":
                raise ValueError(
                    f"{name}: {block}$start without its {block}$end: {line!r}"
                )
            pos += 1
        else:
            raise ValueError(
                f"{name}: expected {block} at {token or 'the end of the line'!r}; the blocks run {' '.join(blocks)}: {line!r}"
            )
        after[block] = register_stages()
        if block == "EXE$input" and not after[block]:
            raise ValueError(
                f"{name}: EXE$input needs a register stage: write EXE$input |: {line!r}"
            )
    if pos != len(tokens):
        raise ValueError(f"{name}: {tokens[pos]!r} after NEXT_PC: {line!r}")
    return inside, after


def configuration_lines(table):
    """Render the table as normalized instruction lines."""

    def unit(block, latency):
        if not latency:
            return [block]
        return [f"{block}$start", *["|"] * latency, f"{block}$end"]

    def render(kind):
        words = unit("PC", table.imem_addr_from_pc_reg)
        words += [*unit("FETCH", 1), *["|"] * table.imem_out_regs, "DECODE"]
        words += [*unit("REG_RD", table.regfile_read_latency)]
        words += ["|"] * table.regfile_out_regs
        if table.exe_input_reg:
            words += ["EXE$input", "|"]
        words += unit("EXE", table.exe_latency)
        if kind == "other":
            words += ["|"] * (table.exe_output_reg + table.other_exe_reg)
        else:
            words += ["|"] * (table.exe_output_reg or table.mem_input_reg)
            words += [*unit("MEM", 1), *["|"] * table.dmem_out_regs]
        words += ["WRITE_BACK", *["|"] * table.write_back_reg, "TRAP", "NEXT_PC"]
        return " ".join(words)

    return ("other:       " + render("other"), "load, store: " + render("load"))


def configuration_log(table):
    """Describe normalized lines and the hardware of each register stage."""
    rows = [
        f"Configuration {table.name}: other {table.other_cycles} cycles, load and store {table.memory_cycles}",
        *("  " + line for line in configuration_lines(table)),
    ]
    regfile_end = "REG_RD$end" if table.regfile_read_latency else "REG_RD"
    exe_end = "EXE$end" if table.exe_latency else "EXE"

    def add(place, count, description):
        if count:
            rows.append(
                f"  {place.replace('|', ' '.join(['|'] * count))}: {description}"
            )

    def registers(count, what):
        return f"{count} {what} output register" + ("s" if count != 1 else "")

    add(
        "PC$start | PC$end",
        table.imem_addr_from_pc_reg,
        "the IMEM reads the PC register (imem_addr_from_pc_reg)",
    )
    add("FETCH$start | FETCH$end", 1, "the IMEM's registered read")
    add(
        "FETCH$end |",
        table.imem_out_regs,
        f"{registers(table.imem_out_regs, 'IMEM')} (imem_out_regs={table.imem_out_regs})",
    )
    add(
        "REG_RD$start | REG_RD$end",
        table.regfile_read_latency,
        "the register file's block RAM read (regfile_read_latency=1)",
    )
    add(
        f"{regfile_end} |",
        table.regfile_out_regs,
        f"{registers(table.regfile_out_regs, 'register file')} (regfile_out_regs={table.regfile_out_regs})",
    )
    add(
        "EXE$input |",
        table.exe_input_reg,
        "register the entire execute request (exe_input_reg)",
    )
    add(
        "EXE$start | EXE$end",
        table.exe_latency,
        f"execute's AUTO_PIPELINE(latency={table.exe_latency}) (exe_latency={table.exe_latency})",
    )
    add(
        f"{exe_end} |",
        table.exe_output_reg,
        "execute's output register, on every line (exe_output_reg)",
    )
    if table.other_exe_reg:
        after_exe = table.exe_output_reg + 1
        place = " ".join([exe_end, *["|"] * after_exe])
        rows.append(f"  {place}: register other instructions only (other_exe_reg)")
    add(
        f"{exe_end} | MEM$start",
        table.mem_input_reg,
        "the memory stage's input register, on the load and store lines (mem_input_reg)",
    )
    add("MEM$start | MEM$end", 1, "the data memory's registered read")
    add(
        "MEM$end |",
        table.dmem_out_regs,
        f"{registers(table.dmem_out_regs, 'data memory')} (dmem_out_regs={table.dmem_out_regs})",
    )
    add(
        "WRITE_BACK |",
        table.write_back_reg,
        "register the default write-back, next PC and memory faults before TRAP (write_back_reg)",
    )
    return "\n".join(rows)


# The parsed tables a CORE_CONFIG parameter picks from.
TABLES = {
    name: parse_configuration(name, text) for name, text in CONFIGURATIONS.items()
}
