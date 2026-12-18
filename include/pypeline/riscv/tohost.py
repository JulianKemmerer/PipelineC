"""The riscv-tests exit mailbox: a store to `tohost` reports the program's result and
halts the core. pypeline_riscv_guide.md#core-and-device-port describes the exit codes,
the device's registers and its simulation checks.
"""

from typing import NamedTuple

from pypeline import *

from cpu.mem_map import MEM_MAP_BASE_ADDR, mem_map_req_t, mem_map_rsp_t

# Low word of the riscv-tests exit mailbox.
TOHOST = MEM_MAP_BASE_ADDR
# Cycles after the verdict before simulation ends, for registered observers.
FINISH_DELAY_CYCLES = 2
# Simulation-model state has the same width as the delayed VHDL event.
finish_delay_t = make_uint_t(FINISH_DELAY_CYCLES)
# Vivado can retain sim-only registers; see
# [#457](../../../docs/issues_inventory.md#issue-457).
# translate_off keeps this state out of hardware.
_FINISH_EVENTS_VHDL = f"""
signal events : unsigned(1 downto 0) := to_unsigned(0, 2);
-- synthesis translate_off
signal exit_seen : std_logic := '0';
signal delayed : unsigned({FINISH_DELAY_CYCLES - 1} downto 0) := (others => '0');
-- synthesis translate_on
begin
return_output <= events;
-- synthesis translate_off
events(0) <= start(0) when wait_for_completion(0) = '0' else
             exit_seen and completed(0);
events(1) <= delayed({FINISH_DELAY_CYCLES - 1});
process(clk)
begin
    if rising_edge(clk) then
        if RESET = '1' then
            exit_seen <= '0';
            delayed <= (others => '0');
        elsif CLOCK_ENABLE(0) = '1' then
            exit_seen <= exit_seen or start(0);
            delayed <= shift_left(delayed, 1) or resize(events(0 downto 0), delayed'length);
        end if;
    end if;
end process;
-- synthesis translate_on
"""


@hw_func
def _finish_events(
    start: uint1_t, completed: uint1_t, wait_for_completion: uint1_t
) -> uint2_t:
    """Simulation verdict and delayed-finish events, with no hardware state."""
    vhdl(_FINISH_EVENTS_VHDL, reset="sync")


@sim_model(_finish_events)
@hw_func
def _finish_events_model(
    start: uint1_t, completed: uint1_t, wait_for_completion: uint1_t
) -> uint2_t:
    exit_seen: Reg[uint1_t]
    delayed: Reg[finish_delay_t]
    verdict: uint1_t = start
    if wait_for_completion:
        verdict = exit_seen & completed
    finish = delayed[FINISH_DELAY_CYCLES - 1]
    delayed = (delayed << 1) | verdict
    exit_seen = exit_seen | start
    return concat(finish, verdict)


@struct
class tohost_inputs_t(NamedTuple):
    completed: uint1_t  # the core finished an instruction this cycle


@struct
class tohost_outputs_t(NamedTuple):
    exit_code: uint32_t  # the last full-word store to the low word, 0 before it


@struct
class tohost_out_t(NamedTuple):
    rsp: mem_map_rsp_t
    halt: uint1_t  # a store to the low word this cycle
    outputs: tohost_outputs_t


def make_tohost_device(tohost=TOHOST, end_at_completion=False):
    """Build the exit mailbox at the linker's tohost address.

    The store saves the exit code and requests a halt in both modes.
    With end_at_completion=True, the exit line and verdict wait for
    inputs.completed. Use this for cores whose stores finish at their response,
    a cycle or more after the access. The default gives the verdict in the
    store's cycle. Simulation ends FINISH_DELAY_CYCLES later so registered
    observers can process the halt. See pypeline_riscv_guide.md#core-and-device-port.
    """

    @struct
    class tohost_access_t(NamedTuple):
        rsp: mem_map_rsp_t
        halt: uint1_t
        save_code: uint1_t

    @hw_func
    def decode_access(req: mem_map_req_t) -> tohost_access_t:
        rv: tohost_access_t
        wr = array_to_uint_le(req.wr_byte_ens)
        rd = array_to_uint_le(req.rd_byte_ens)
        rv.rsp.addr_is_mapped = ((req.addr == tohost) | (req.addr == tohost + 4)) & (
            (wr | rd) != 0
        )
        rv.halt = (req.addr == tohost) & (wr != 0)
        rv.save_code = rv.halt & (wr == 15)
        if rv.halt:
            sim_assert(wr == 15, f"partial TOHOST store, byte enables {wr}")
        return rv

    @hw_func
    def finish_run(
        start: uint1_t, completed: uint1_t, wait_for_completion: uint1_t, code: uint32_t
    ):
        events = _finish_events(start, completed, wait_for_completion)
        if events[0]:
            return_value: uint32_t = code >> 1
            sim_print(f"TOHOST code={code} return_value={return_value}", debug=True)
            sim_assert(code == 1, f"TOHOST failure code={code} return_value={return_value}")
        if events[1]:
            sim_finish()

    if end_at_completion:

        @hw_func
        def tohost_device_at_completion(
            req: mem_map_req_t, inputs: tohost_inputs_t
        ) -> tohost_out_t:
            exit_code: Reg[uint32_t]
            access_result = decode_access(req)
            # Only a store accepted in an earlier cycle can give a verdict here.
            finish_run(access_result.save_code, inputs.completed, uint1_t(1), exit_code)
            if access_result.save_code:
                exit_code = req.wr_data
            return tohost_out_t(
                access_result.rsp, access_result.halt, tohost_outputs_t(exit_code)
            )

        device = tohost_device_at_completion
    else:

        @hw_func
        def tohost_device(req: mem_map_req_t) -> tohost_out_t:
            exit_code: Reg[uint32_t]
            access_result = decode_access(req)
            if access_result.save_code:
                exit_code = req.wr_data
            finish_run(access_result.halt, uint1_t(0), uint1_t(0), req.wr_data)
            return tohost_out_t(
                access_result.rsp, access_result.halt, tohost_outputs_t(exit_code)
            )

        device = tohost_device

    device.base = tohost
    device.size = 8
    # Both mailbox words decode their address before any response or state update.
    device.decodes_own_address = True
    return device
