"""Build an RV32I core by name (pypeline_riscv_guide.md#cores-and-configurations)."""

from cpu.mem_map import AddressMap
from riscv.fsm_core import make_rv32i_fsm_core
from riscv.single_cycle import make_rv32i_single_cycle_core
from riscv.staged_core import make_rv32i_staged_core

# The names a CORE parameter takes.
CORES = ("single_cycle", "fsm", "staged")


def make_rv32i_core(
    core,
    imem_init,
    dmem_init,
    table,
    layout=AddressMap(),
    with_traps=False,
    mem_map=None,
):
    """Build the selected core.

    The single-cycle core has no configuration and ignores table.
    """
    if core == "single_cycle":
        return make_rv32i_single_cycle_core(
            imem_init, dmem_init, layout, with_traps, mem_map
        )
    if core == "fsm":
        return make_rv32i_fsm_core(
            imem_init, dmem_init, table, layout, with_traps, mem_map
        )
    if core == "staged":
        return make_rv32i_staged_core(
            imem_init, dmem_init, table, layout, with_traps, mem_map
        )
    raise ValueError(f"unknown core {core!r}; choose from {CORES}")
