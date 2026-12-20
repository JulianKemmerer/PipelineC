"""Instruction timing from a core's configuration.

See include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations.
"""

from typing import NamedTuple

# The default memory-map adapter responds one cycle after it accepts a request.
MAP_RESPONSE_CYCLES = 1


class InstructionSchedule(NamedTuple):
    fetch: int
    request: int | None
    completion: int


def line_cycles(table, access):
    if access not in (None, "ram", "device", "no_request"):
        raise ValueError(f"unknown access {access!r}")
    if table is None:
        return 1
    if access is None:
        return table.other_cycles
    if access == "ram":
        return table.memory_cycles
    if access == "device":
        return table.other_cycles + table.mem_input_reg + MAP_RESPONSE_CYCLES
    if access == "no_request":
        return table.other_cycles + table.mem_input_reg


def schedule(table, accesses, first_fetch):
    """Schedule straight-line instructions from their first fetch."""
    result = []
    fetch = first_fetch
    for access in accesses:
        duration = line_cycles(table, access)
        if table is None:
            request = fetch if access not in (None, "no_request") else None
            completion = fetch
            next_fetch = fetch + 1
        else:
            request = None
            if access not in (None, "no_request"):
                request = (
                    fetch
                    + table.other_cycles
                    - table.imem_addr_from_pc_reg
                    - table.write_back_reg
                    + table.mem_input_reg
                )
            completion = fetch + duration - table.imem_addr_from_pc_reg
            next_fetch = completion + table.imem_addr_from_pc_reg
        result.append(InstructionSchedule(fetch, request, completion))
        fetch = next_fetch
    return result


def execute_reset_cycle(table, load_request):
    """Reset after the load enters an execute pipeline with at least two registers."""
    latency = table.exe_input_reg + table.exe_latency + table.exe_output_reg
    if latency < 2:
        raise ValueError(
            f"{table.name}: execute reset requires at least two pipeline cycles"
        )
    return load_request - table.mem_input_reg - latency + 1
