"""Instruction timing from docs/cpu_planning.md#where-the-clock-edges-fall."""

from typing import NamedTuple

# The memory-map adapter answers one cycle after it accepts a request.
MAP_ANSWER_CYCLES = 1


class InstructionSchedule(NamedTuple):
    fetch: int
    request: int | None
    resolve: int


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
        return table.other_cycles + table.mem_front_bar + MAP_ANSWER_CYCLES
    if access == "no_request":
        return table.other_cycles + table.mem_front_bar


def schedule(table, accesses, first_fetch):
    """Schedule straight-line instructions from their first fetch."""
    result = []
    fetch = first_fetch
    for access in accesses:
        duration = line_cycles(table, access)
        if table is None:
            request = fetch if access not in (None, "no_request") else None
            resolve = fetch
            next_fetch = fetch + 1
        else:
            request = None
            if access not in (None, "no_request"):
                request = (
                    fetch + table.other_cycles - table.pc_register + table.mem_front_bar
                )
            resolve = fetch + duration - table.pc_register
            next_fetch = resolve + table.pc_register
        result.append(InstructionSchedule(fetch, request, resolve))
        fetch = next_fetch
    return result


def execute_reset_cycle(table, load_request):
    """Reset after the load enters an execute pipeline with at least two bars."""
    latency = table.exe_input_reg + table.exe_latency + table.exe_output_reg
    if latency < 2:
        raise ValueError(
            f"{table.name}: execute reset requires at least two pipeline cycles"
        )
    return load_request - table.mem_front_bar - latency + 1
