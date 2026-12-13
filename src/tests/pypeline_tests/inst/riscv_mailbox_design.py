"""Mailbox wiring for the fixtures' exit store.

See docs/cpu_planning.md#when-an-instruction-finishes.
"""

from pypeline import *

from cpu.mem_map_port import mem_map_req_t
from riscv.tohost import make_tohost_device, tohost_inputs_t


def make_fixture_mailbox(layout, core_style):
    mailbox = make_tohost_device(
        layout.tohost, end_at_resolve=core_style != "single_cycle"
    )
    if core_style != "single_cycle":
        return mailbox

    # A map needs an input even when its sole device does not use one.
    @hw_func
    def mailbox_with_input(
        req: mem_map_req_t, inputs: tohost_inputs_t
    ) -> mailbox.return_t:
        return mailbox(req)

    mailbox_with_input.base = mailbox.base
    mailbox_with_input.size = mailbox.size
    return mailbox_with_input


def make_mailbox_core(core, mem_map):
    @hw_func
    def mailbox_core(mem_map_inputs: mem_map.inputs_t) -> core.return_t:
        # Declare feedback at function scope (#146); its assignment is unconditional.
        resolved: Feedback[uint1_t]
        mem_map_inputs.tohost.resolved = resolved
        cpu = core(mem_map_inputs)
        resolved = cpu.resolved
        return cpu

    return mailbox_core
