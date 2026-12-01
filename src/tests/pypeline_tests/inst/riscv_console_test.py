# pyright: reportInvalidTypeForm=none
"""Boot hello or echo and check the serial bytes after both console FIFOs."""

from pathlib import Path

from cpu.console import add_console, make_console
from cpu.mem_map import AddressMap, MemoryMap
from cpu.mem_map_port import mem_map_req_t, mem_map_rsp_t
from pypeline import (
    MAIN,
    Feedback,
    Reg,
    Wire,
    array_to_uint_le,
    hw_func,
    param,
    sim_assert,
    sim_finish,
    sim_print,
    uint1_t,
    uint32_t,
)
from riscv import firmware
from riscv.tohost import tohost_out_t
from riscv.single_cycle import make_rv32i_single_cycle_core
from uart_text_design import make_text_check, make_text_source

# The two programs cover the formatting and bidirectional data paths.
PROGRAM = param(name="PROGRAM", default="hello", choices=("hello", "echo"))
# Exercise the shortest bit period in both simulators.
CLKS_PER_BIT = 2
# Use the example's smaller CPU window with enough DMEM for constants and stack.
layout = AddressMap(dmem_size=128)
# Keep a stuck device from running indefinitely.
DEADLINE = 4020


@hw_func
def mailbox(req: mem_map_req_t) -> tohost_out_t:
    exit_code: Reg[uint32_t]
    rv: tohost_out_t
    wr = array_to_uint_le(req.wr_byte_ens)
    rd = array_to_uint_le(req.rd_byte_ens)
    rv.rsp.addr_is_mapped = (
        (req.addr == layout.tohost) | (req.addr == layout.tohost + 4)
    ) & ((wr | rd) != 0)
    if (req.addr == layout.tohost) & (wr != 0):
        sim_assert(wr == 15, "partial TOHOST store")
        sim_print(f"TOHOST code={req.wr_data}", debug=True)
        sim_assert(req.wr_data == 1, f"TOHOST failure code={req.wr_data}")
        exit_code = req.wr_data
        rv.halt = 1
    rv.outputs.exit_code = exit_code
    return rv


# Match the shared top's console handshakes and keep the mailbox alive to
# observe exit while the TX FIFO finishes draining.
mm = MemoryMap(layout=layout)
mm.add("tohost", mailbox, base=layout.tohost, size=8)
add_console(mm)
mem_map = mm.build()
console = make_console(clks_per_bit=CLKS_PER_BIT)
software = Path(__file__).resolve().parents[4] / "examples/pypeline/riscv/software"
fw = firmware.build(sources=(software / (PROGRAM + ".c"),), layout=layout, mem_map=mm)
core = make_rv32i_single_cycle_core(
    layout=layout, imem_init=fw.imem_init, dmem_init=fw.dmem_init
)

# Mirror the text in examples/pypeline/riscv/software/hello.c and echo.c.
banner = "Hello from Pypeline CPU!\n"
if PROGRAM == "echo":
    stimulus = "AbzZ!?\n"
    assert len(stimulus) <= console.rx_capacity_beats + 1
    send_text = make_text_source(stimulus, CLKS_PER_BIT)
    check_text = make_text_check(banner + stimulus.swapcase(), CLKS_PER_BIT)
else:
    check_text = make_text_check(
        banner + "-2147483648 0 1234567890 DEADBEEF\n", CLKS_PER_BIT
    )

# Use the same plain stream halves as the example's console MAIN.
uart_if = console.stream_if_t
uart_tx_stream: Wire[uart_if.stream_t]
uart_tx_ready: Wire[uint1_t]
uart_rx_stream: Wire[uart_if.stream_t]
uart_rx_ready: Wire[uint1_t]
uart_txd: Wire[uint1_t]
firmware_exit: Wire[uint32_t]


@MAIN
def console_main():
    rx: uint1_t = 1
    if PROGRAM == "echo":
        rx = send_text()
    ports = console(
        uart_tx_if=uart_if.fwd_t(stream=uart_tx_stream),
        uart_rx_if=uart_if.fb_t(ready=uart_rx_ready),
        rx=rx,
    )
    sim_assert(ports.rx_overflow == 0, "console RX overflow")
    uart_tx_ready = ports.uart_tx_if.ready
    uart_rx_stream = ports.uart_rx_if.stream
    uart_txd = ports.tx


@MAIN
def riscv():
    mem_map_rsp: Feedback[mem_map_rsp_t]
    device_halt: Feedback[uint1_t]
    cpu = core(mem_map_rsp=mem_map_rsp, device_halt=device_halt)
    mem_map_inputs = mem_map.inputs_t(
        uart_tx=uart_if.fb_t(ready=uart_tx_ready),
        uart_rx=uart_if.fwd_t(stream=uart_rx_stream),
    )
    mem_map_result = mem_map(req=cpu.mem_map_req, mem_map_inputs=mem_map_inputs)
    mem_map_rsp = mem_map_result.rsp
    device_halt = mem_map_result.halt
    mem_map_outputs = mem_map_result.mem_map_outputs
    uart_tx_stream = mem_map_outputs.uart_tx.stream
    uart_rx_ready = mem_map_outputs.uart_rx.ready
    firmware_exit = mem_map_outputs.tohost.exit_code


# Native sim stops at sim_finish, so run the final checker after the CPU.
@MAIN
def check_console():
    cycle: Reg[uint32_t]
    done = check_text(rx=uart_txd)
    if PROGRAM == "hello":
        done = done & (firmware_exit == 1)
    else:
        sim_assert(firmware_exit == 0, "echo firmware exited")
    sim_assert(cycle < DEADLINE, f"console timed out at {cycle}")
    if done:
        sim_finish()
    cycle += 1
