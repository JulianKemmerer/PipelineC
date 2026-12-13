"""Where a multi-cycle RV32I core's clock edges fall.

Both multi-cycle cores read this table. See docs/cpu_planning.md#configurations
for the instruction lines, their bars and the hardware each bar becomes.
TABLES names the tables selected by the CORE_CONFIG parameter.
"""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class CoreTable:
    name: str
    imem_out_regs: int  # FETCH always reads on an edge, plus these registers.
    regfile_read_latency: int  # 1 for block RAM, 0 for LUT RAM or flip-flops.
    regfile_out_regs: int  # REG_RD adds these registers to the read latency.
    exe_latency: int  # AUTO_PIPELINE registers between EXE_START and EXE_END.
    exe_input_reg: bool  # A bar right before EXE_START, on every line.
    exe_output_reg: bool  # A bar right after EXE_END, on every line.
    dmem_out_regs: int  # DMEM always reads on an edge, plus these registers.
    mem_front_bar: bool  # A bar before MEM_START on the load and store line.
    pc_register: bool  # A bar between NEXT_PC and INST_END, on every line.

    def __post_init__(self):
        # Both bars occupy the same position on a line.
        # See docs/cpu_planning.md#bars-on-only-some-lines.
        if self.mem_front_bar and self.exe_output_reg:
            raise ValueError(
                f"{self.name}: mem_front_bar and exe_output_reg cannot both be set"
            )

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


# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
REGFILE_BRAM = CoreTable(
    name="REGFILE_BRAM",
    imem_out_regs=0,
    regfile_read_latency=1,
    regfile_out_regs=0,
    exe_latency=0,
    exe_input_reg=False,
    exe_output_reg=False,
    dmem_out_regs=0,
    mem_front_bar=False,
    pc_register=False,
)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START REG_RD_END EXE_START EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START REG_RD_END EXE_START EXE_END MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
REGFILE_COMB = replace(REGFILE_BRAM, name="REGFILE_COMB", regfile_read_latency=0)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START | EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START | EXE_END MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
EXE_LATENCY_1 = replace(REGFILE_BRAM, name="EXE_LATENCY_1", exe_latency=1)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START | | EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START | | EXE_END MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
EXE_LATENCY_2 = replace(REGFILE_BRAM, name="EXE_LATENCY_2", exe_latency=2)

# other:       INST_START FETCH_START | | FETCH_END DECODE REG_RD_START | | REG_RD_END EXE_START EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | | FETCH_END DECODE REG_RD_START | | REG_RD_END EXE_START EXE_END MEM_START | | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
MEM_OUT_REGS = replace(
    REGFILE_BRAM,
    name="MEM_OUT_REGS",
    imem_out_regs=1,
    regfile_out_regs=1,
    dmem_out_regs=1,
)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END WRITE_BACK TRAP NEXT_PC INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END | MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC INST_END
DMEM_FRONT_REG = replace(REGFILE_BRAM, name="DMEM_FRONT_REG", mem_front_bar=True)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END WRITE_BACK TRAP NEXT_PC | INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END EXE_START EXE_END MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC | INST_END
STREAMSOC_COMB_EXE = replace(REGFILE_BRAM, name="STREAMSOC_COMB_EXE", pc_register=True)

# other:       INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END | EXE_START EXE_END | WRITE_BACK TRAP NEXT_PC | INST_END
# load, store: INST_START FETCH_START | FETCH_END DECODE REG_RD_START | REG_RD_END | EXE_START EXE_END | MEM_START | MEM_END WRITE_BACK TRAP NEXT_PC | INST_END
STREAMSOC = replace(
    STREAMSOC_COMB_EXE, name="STREAMSOC", exe_input_reg=True, exe_output_reg=True
)

# other:       INST_START FETCH_START | | FETCH_END DECODE REG_RD_START | | REG_RD_END | EXE_START | | EXE_END | WRITE_BACK TRAP NEXT_PC | INST_END
# load, store: INST_START FETCH_START | | FETCH_END DECODE REG_RD_START | | REG_RD_END | EXE_START | | EXE_END | MEM_START | | MEM_END WRITE_BACK TRAP NEXT_PC | INST_END
# No mem_front_bar: exe_output_reg already puts a bar at that position.
MOST_BARS = replace(
    STREAMSOC,
    name="MOST_BARS",
    exe_latency=2,
    imem_out_regs=1,
    regfile_out_regs=1,
    dmem_out_regs=1,
)

# The tables a CORE_CONFIG parameter picks from.
TABLES = {
    table.name: table
    for table in (
        REGFILE_COMB,
        REGFILE_BRAM,
        EXE_LATENCY_1,
        EXE_LATENCY_2,
        MEM_OUT_REGS,
        DMEM_FRONT_REG,
        STREAMSOC_COMB_EXE,
        STREAMSOC,
        MOST_BARS,
    )
}
