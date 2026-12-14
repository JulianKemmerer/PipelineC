"""Where a multi-cycle RV32I core's clock edges fall: its named configurations.

Build a multi-cycle core with one of the CONFIGURATIONS below, for example
`-D CORE=fsm -D CORE_CONFIG=MOST_BARS` on the example top. A configuration is written
as instruction lines: the blocks an instruction passes through, in order, with a bar
`|` at each clock edge. Every instruction is on the `other` line except loads and
stores, which also pass through the data memory (MEM). parse_configuration checks the
lines and turns them into the CoreTable both cores read, and TABLES holds the table of
each named configuration. pypeline_riscv_guide.md#cores-and-configurations lists the
cycles each takes and the hardware each bar becomes; docs/cpu_planning.md#configurations
gives the checks and their reasons.
"""

from dataclasses import dataclass


# Instruction lines for each named configuration. Add an entry to make a new name
# for -D CORE_CONFIG.
CONFIGURATIONS = {
    # The register file in LUTs or flip-flops, read in decode's cycle: the fewest bars.
    "REGFILE_COMB": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start REG_RD$end EXE$start EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # The register file in block RAM, which reads on a clock edge. The default.
    "REGFILE_BRAM": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # REGFILE_BRAM with one pipeline register inside execute.
    "EXE_LATENCY_1": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # REGFILE_BRAM with two pipeline registers inside execute.
    "EXE_LATENCY_2": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start | | EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # REGFILE_BRAM with an output register on the IMEM, register file and data memory.
    "MEM_OUT_REGS": (
        "other:       $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end EXE$start EXE$end MEM$start | | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # REGFILE_BRAM with a register in front of the data memory, on loads and stores.
    "DMEM_FRONT_REG": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end | MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC $end"
    ),
    # StreamSoC's core without its execute registers: REGFILE_BRAM and a PC register.
    "STREAMSOC_COMB_EXE": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end WRITE_BACK TRAP NEXT_PC | $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE$start EXE$end MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC | $end"
    ),
    # StreamSoC's core: registers before and after execute, and a PC register.
    "STREAMSOC": (
        "other:       $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE$start EXE$end | WRITE_BACK TRAP NEXT_PC | $end\n"
        "load, store: $start FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE$start EXE$end | MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC | $end"
    ),
    # STREAMSOC with two pipeline registers inside execute and an output register on
    # each memory: a bar at every place the cores build one.
    "MOST_BARS": (
        "other:       $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start | | EXE$end | WRITE_BACK TRAP NEXT_PC | $end\n"
        "load, store: $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start | | EXE$end | MEM$start | | MEM$end WRITE_BACK TRAP NEXT_PC | $end"
    ),
    # MOST_BARS with no bars inside execute, which the pico-ice can build (#446).
    "MOST_BARS_EXE_LATENCY_0": (
        "other:       $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start EXE$end | WRITE_BACK TRAP NEXT_PC | $end\n"
        "load, store: $start FETCH$start | | FETCH$end DECODE REG_RD$start | | REG_RD$end | EXE$start EXE$end | MEM$start | | MEM$end WRITE_BACK TRAP NEXT_PC | $end"
    ),
}


@dataclass(frozen=True)
class CoreTable:
    """What a configuration's bars become: each unit's latency and each register."""

    name: str
    imem_out_regs: int  # FETCH always reads on an edge, plus these registers.
    regfile_read_latency: int  # 1 for block RAM, 0 for LUT RAM or flip-flops.
    regfile_out_regs: int  # REG_RD adds these registers to the read latency.
    exe_latency: int  # AUTO_PIPELINE registers between EXE$start and EXE$end.
    exe_input_reg: bool  # A bar right before EXE$start, on every line.
    exe_output_reg: bool  # A bar right after EXE$end, on every line.
    dmem_out_regs: int  # DMEM always reads on an edge, plus these registers.
    mem_front_bar: bool  # A bar before MEM$start on the load and store line.
    pc_register: bool  # A bar between NEXT_PC and $end, on every line.

    @property
    def other_cycles(self):
        """Bars on the other line, with each unit at its fixed latency."""
        return (
            1
            + self.imem_out_regs
            + self.regfile_read_latency
            + self.regfile_out_regs
            + self.exe_input_reg
            + self.exe_latency
            + self.exe_output_reg
            + self.pc_register
        )

    @property
    def memory_cycles(self):
        """Bars on the load and store line, with the map at the DMEM's latency."""
        return self.other_cycles + self.mem_front_bar + 1 + self.dmem_out_regs

    @property
    def cycles_per_instruction(self):
        """Bars on the longest line, with each unit at its fixed latency."""
        return max(self.other_cycles, self.memory_cycles)


# The blocks in instruction order; only memory instructions use MEM.
BLOCKS = (
    "$start",
    "FETCH$start",
    "FETCH$end",
    "DECODE",
    "REG_RD$start",
    "REG_RD$end",
    "EXE$start",
    "EXE$end",
    "MEM$start",
    "MEM$end",
    "WRITE_BACK",
    "TRAP",
    "NEXT_PC",
    "$end",
)
# Instruction classes understood by the multi-cycle cores.
CLASSES = ("other", "load", "store")
# Block order for each class.
CLASS_BLOCKS = {
    kind: tuple(
        b for b in BLOCKS if kind != "other" or b not in ("MEM$start", "MEM$end")
    )
    for kind in CLASSES
}
# Places where units may have any number of latency bars.
UNIT_PLACES = (
    ("FETCH$start", "FETCH$end"),
    ("REG_RD$start", "REG_RD$end"),
    ("EXE$start", "EXE$end"),
    ("MEM$start", "MEM$end"),
)
# Places outside units where the cores can build a single register.
REGISTER_PLACES = (
    ("REG_RD$end", "EXE$start"),
    ("EXE$end", "WRITE_BACK"),
    ("EXE$end", "MEM$start"),
    ("NEXT_PC", "$end"),
)
# Explanation of the common-bars rule.
BARS_HELP = "docs/cpu_planning.md#bars-on-only-some-lines"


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

    # Check each line on its own, and count the bars between each pair of blocks.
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
        for token in tokens:
            if token != "|" and token not in BLOCKS:
                raise ValueError(f"{name}: unknown token {token!r}: {line!r}")
        blocks = [token for token in tokens if token != "|"]
        if (
            any(tuple(blocks) != CLASS_BLOCKS[kind] for kind in kinds)
            or not tokens
            or tokens[0] != "$start"
            or tokens[-1] != "$end"
        ):
            raise ValueError(
                f"{name}: incorrect block sequence or bar outside the line: {line!r}"
            )
        counts = {}
        previous = None
        bars = 0
        for token in tokens:
            if token == "|":
                bars += 1
            else:
                if previous is not None:
                    counts[previous, token] = bars
                previous, bars = token, 0
        if counts.get(("$start", "FETCH$start"), 0):
            raise ValueError(
                f"{name}: no bar after $start; a PC register's bar sits before the previous instruction's $end: {line!r}"
            )
        for place, count in counts.items():
            if not count or place in UNIT_PLACES:
                continue
            if place not in REGISTER_PLACES:
                raise ValueError(
                    f"{name}: {place[0]} to {place[1]}: the cores build no register there: {line!r}"
                )
            if count > 1:
                raise ValueError(
                    f"{name}: {place[0]} to {place[1]} takes at most one bar: {line!r}"
                )
        for place, memory in (
            (UNIT_PLACES[0], "IMEM"),
            (UNIT_PLACES[3], "data memory"),
        ):
            if place in counts and not counts[place]:
                raise ValueError(
                    f"{name}: {memory} reads on a clock edge and needs a bar: {line!r}"
                )
        parsed.append((kinds, counts, line))

    # Check the lines against each other: one line per class, with each unit's
    # latency the same on every line, and bars outside execute's output the same.
    by_class = {}
    for kinds, counts, line in parsed:
        for kind in kinds:
            if kind in by_class:
                raise ValueError(f"{name}: duplicate class {kind!r}: {line!r}")
            by_class[kind] = (counts, line)
    for kind in CLASSES:
        if kind not in by_class:
            raise ValueError(f"{name}: missing class {kind!r}")
    other, other_line = by_class["other"]
    for unit in UNIT_PLACES:
        users = ("load", "store") if unit[0] == "MEM$start" else CLASSES
        first, first_line = by_class[users[0]]
        for kind in users[1:]:
            counts, line = by_class[kind]
            if first[unit] != counts[unit]:
                raise ValueError(
                    f"{name}: {unit[0]} to {unit[1]} latency differs: {first_line!r}; {line!r}"
                )
    for kind in ("load", "store"):
        counts, line = by_class[kind]
        for place in other:
            if place not in counts:
                continue
            if place[0] == "EXE$end":
                continue
            if other[place] != counts[place]:
                raise ValueError(
                    f"{name}: bars differ at {place[0]} to {place[1]} ({BARS_HELP}): {other_line!r}; {line!r}"
                )
        if other[("EXE$end", "WRITE_BACK")] and not counts[("EXE$end", "MEM$start")]:
            raise ValueError(
                f"{name}: execute's output register must be on every line ({BARS_HELP}): {other_line!r}; {line!r}"
            )
    load, load_line = by_class["load"]
    store, store_line = by_class["store"]
    if load != store:
        raise ValueError(
            f"{name}: load and store bars differ: {load_line!r}; {store_line!r}"
        )
    # The table: one bar on the register file is its block RAM read, and the rest
    # are output registers. Each memory's first bar is its registered read.
    regfile_bars = other[UNIT_PLACES[1]]
    exe_output = bool(other[("EXE$end", "WRITE_BACK")])
    return CoreTable(
        name=name,
        imem_out_regs=other[UNIT_PLACES[0]] - 1,
        regfile_read_latency=int(regfile_bars > 0),
        regfile_out_regs=max(0, regfile_bars - 1),
        exe_latency=other[UNIT_PLACES[2]],
        exe_input_reg=bool(other[("REG_RD$end", "EXE$start")]),
        exe_output_reg=exe_output,
        dmem_out_regs=load[UNIT_PLACES[3]] - 1,
        mem_front_bar=bool(load[("EXE$end", "MEM$start")]) and not exe_output,
        pc_register=bool(other[("NEXT_PC", "$end")]),
    )


def configuration_lines(table):
    """Render the table as normalized instruction lines."""

    def render(kind):
        places = {
            UNIT_PLACES[0]: 1 + table.imem_out_regs,
            UNIT_PLACES[1]: table.regfile_read_latency + table.regfile_out_regs,
            UNIT_PLACES[2]: table.exe_latency,
            UNIT_PLACES[3]: 1 + table.dmem_out_regs,
            ("REG_RD$end", "EXE$start"): int(table.exe_input_reg),
            ("EXE$end", "WRITE_BACK"): int(table.exe_output_reg),
            ("EXE$end", "MEM$start"): int(table.exe_output_reg or table.mem_front_bar),
            ("NEXT_PC", "$end"): int(table.pc_register),
        }
        blocks = CLASS_BLOCKS[kind]
        words = [blocks[0]]
        for previous, block in zip(blocks, blocks[1:]):
            words.extend(["|"] * places.get((previous, block), 0))
            words.append(block)
        return " ".join(words)

    return ("other:       " + render("other"), "load, store: " + render("load"))


def configuration_log(table):
    """Describe normalized lines and the hardware at each occupied place."""
    rows = [
        f"Configuration {table.name}: other {table.other_cycles} cycles, load and store {table.memory_cycles}",
        *("  " + line for line in configuration_lines(table)),
    ]

    def add(left, right, count, description):
        if count:
            place = " ".join((left, *(["|"] * count), right)).rstrip()
            rows.append(f"  {place}: {description}")

    def outputs(count):
        return (
            f" and {count} output register" + ("s" if count != 1 else "")
            if count
            else ""
        )

    add(
        "FETCH$start",
        "FETCH$end",
        1 + table.imem_out_regs,
        f"the IMEM's registered read{outputs(table.imem_out_regs)} (imem_out_regs={table.imem_out_regs})",
    )
    reg_count = table.regfile_read_latency + table.regfile_out_regs
    if reg_count:
        add(
            "REG_RD$start",
            "REG_RD$end",
            reg_count,
            f"the register file's block RAM read{outputs(table.regfile_out_regs)} (regfile_read_latency={table.regfile_read_latency}, regfile_out_regs={table.regfile_out_regs})",
        )
    add(
        "REG_RD$end",
        "EXE$start",
        table.exe_input_reg,
        "execute's input register (exe_input_reg)",
    )
    add(
        "EXE$start",
        "EXE$end",
        table.exe_latency,
        f"execute's AUTO_PIPELINE(latency={table.exe_latency}) (exe_latency={table.exe_latency})",
    )
    if table.exe_output_reg:
        add(
            "EXE$end",
            "",
            1,
            "execute's output register, on every line (exe_output_reg)",
        )
    elif table.mem_front_bar:
        add(
            "EXE$end",
            "MEM$start",
            1,
            "the register in front of the data memory, on the load and store lines (mem_front_bar)",
        )
    add(
        "MEM$start",
        "MEM$end",
        1 + table.dmem_out_regs,
        f"the data memory's registered read{outputs(table.dmem_out_regs)} (dmem_out_regs={table.dmem_out_regs})",
    )
    add("NEXT_PC", "$end", table.pc_register, "the PC register (pc_register)")
    return "\n".join(rows)


# The parsed tables a CORE_CONFIG parameter picks from.
TABLES = {
    name: parse_configuration(name, text) for name, text in CONFIGURATIONS.items()
}
