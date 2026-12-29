# Pypeline Gaps for Recreating StreamSoC

What Pypeline HDL ([pypeline_guide.md](pypeline_guide.md)) is missing before it can
recreate the PipelineC StreamSoC design
([examples/stream_soc/cpu/hardware/top.c](../examples/stream_soc/cpu/hardware/top.c),
[wiki page](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC)), ranked
from the largest missing effort to the smallest. Hardware and software are both covered.

StreamSoC runs on nine clocks. [Clock domains](#clock-domains) lists them and their
crossings, which Pypeline's multi-clock features cover
([Part IV of the guide](pypeline_guide.md#part-iv--multiple-clock-domains)), and the gaps
below include the work the clocks add. The CPU's single-cycle core, memory map and firmware build are done
([RISC-V guide](../include/pypeline/riscv/pypeline_riscv_guide.md)) and listed under
[What already maps](#what-already-maps). [cpu_planning.md](cpu_planning.md) plans the
multi-cycle core of gap 4. The statements about Pypeline were checked against commit
`9724e1e5`, and those of gap 2 against `613accad`.

This document becomes the plan of StreamSoC's port, `pypeline_stream_soc_planning.md`, once the
bus of gap 2 works on the board with a CPU as a host. It then takes over what
[the bus's plan](shared_resource_bus_planning.md#phases) still holds, and that plan is deleted.

## Table of Contents

- [Summary ranking](#summary-ranking)
- [What already maps](#what-already-maps)
- [Clock domains](#clock-domains)
- [1. Python software on the CPU](#1-python-software-on-the-cpu)
- [2. Shared resource bus and AXI memory-mapped library](#2-shared-resource-bus-and-axi-memory-mapped-library)
  - [Descriptors and data movers](#descriptors-and-data-movers)
- [3. Generating module-level hardware from Python code](#3-generating-module-level-hardware-from-python-code)
- [4. Multi-cycle RISC-V CPU and block-RAM memories](#4-multi-cycle-risc-v-cpu-and-block-ram-memories)
- [5. Dataflow device libraries](#5-dataflow-device-libraries)
- [6. Functions shared by hardware and software](#6-functions-shared-by-hardware-and-software)
- [7. Simulating a whole SoC](#7-simulating-a-whole-soc)
- [8. Board support and vendor IP](#8-board-support-and-vendor-ip)
- [9. Small language gaps and bugs](#9-small-language-gaps-and-bugs)
- [Suggested order of work](#suggested-order-of-work)

## Summary ranking

Sizes are rough estimates of one person's effort, not measurements:
**XL** more than 6 weeks, **L** 3 to 6 weeks, **M** 1 to 3 weeks, **S** a few days to a
week, **XS** hours. "Required" means StreamSoC cannot be rebuilt in Pypeline without it;
"No" means there is a workaround or it is an improvement over what the C version does.

| Rank | Gap | Kind | Size | Required |
|---|---|---|---|---|
| 1 | [Python software on the CPU](#1-python-software-on-the-cpu) (MicroPython-like) | Software + hardware | XL | No: C firmware keeps working |
| 2 | [Shared resource bus and AXI memory-mapped library](#2-shared-resource-bus-and-axi-memory-mapped-library) | Library | L to XL | Yes |
| 3 | [Generating module-level hardware from Python code](#3-generating-module-level-hardware-from-python-code) (library-made wires, FIFOs and instances, instance arrays; factory MAINs are done) | Compiler | M | No for one clock. Gap 2's bus on several clocks needs the FIFOs declared by the compiler, or by hand for each stream |
| 4 | [Multi-cycle RISC-V CPU and block-RAM memories](#4-multi-cycle-risc-v-cpu-and-block-ram-memories) | Library | M | Yes |
| 5 | [Dataflow device libraries](#5-dataflow-device-libraries) (Ethernet, FFT, camera, video, GPU) | Library | M each, L total | Yes |
| 6 | [Functions shared by hardware and software](#6-functions-shared-by-hardware-and-software) | Compiler or tooling | M to L | No: duplicate the code by hand |
| 7 | [Simulating a whole SoC](#7-simulating-a-whole-soc) | Simulation | M | For verification |
| 8 | [Board support and vendor IP](#8-board-support-and-vendor-ip) | Library + small compiler fixes | S | Partly |
| 9 | [Small language gaps and bugs](#9-small-language-gaps-and-bugs) | Compiler | XS each | Workarounds exist |

## What already maps

Most of the language StreamSoC needs is already in Pypeline. These parts port without new
features:

| StreamSoC uses (C) | Pypeline today |
|---|---|
| `#pragma PART`, `board/arty.h` part | `PART()`, `board.arty.part100t` |
| `DECL_INPUT`/`DECL_OUTPUT`, `_REG` variants | `Input[T]`/`Output[T]`, plus a `Reg[T]` |
| `MAIN` with struct args/return for the MIG DDR3 ports (`xil_mem_module`) | `@MAIN` args become `<main>_<arg>` ports, the return becomes `<main>_return_output` |
| `static` registers, `#pragma FEEDBACK`, `DECL_FEEDBACK_WIRE` | `Reg[T]` (same blocking read-after-write semantics the CPU FSM relies on), `Feedback[T]` |
| Global wires between MAINs, cross-device dataflow MAINs (`video_dataflow` etc.) | `Wire[T]`, `module.wire` access, compound wires split by leaf across writers |
| `GLOBAL_VALID_READY_PIPELINE_INST` (FFT butterfly, power, fb_pos address) | `make_stream_auto_pipeline` in a wiring `@MAIN` |
| `GLOBAL_PIPELINE_INST_W_VALID_ID` (CPU execute stage) | `AUTO_PIPELINE` (or a plain call) in a wiring `@MAIN` |
| `GLOBAL_STREAM_FIFO` | `Fifo[T] = global_fifo(n)` at module level, or `make_stream_fifo` in a wiring `@MAIN` on one clock. Between two clocks, `global_fifo(n)` or `global_async_fifo(n)` builds an async FIFO ([clock-crossing FIFOs](pypeline_guide.md#clock-crossing-fifos)): `xpm_fifo_async` on Vivado, with a minimum depth of 16, as in C |
| `GLOBAL_FUNC_INST` | `Inst[f]` at module level |
| `FIFO_FWFT` (VGA reads, scaler line FIFO) | `make_fifo` / `make_stream_fifo` |
| `DECL_STREAM_RAM_DP_W_R_1` (FFT RAM) | `make_stream_ram` |
| `DECL_RAM_TP_R_R_W_1` (register file), `DECL_4BYTE_RAM_SP_RF_1` (DMEM), IMEM ROM | `make_ram` with `ports=("r", "r", "w")`, `byte_write_enables=True`, `init=` |
| `FUNC_LATENCY` ROM (FFT omega table) | `make_ram(init=...)`, and the table can be computed in Python |
| `stream(T)`, `ndarray(2, pixel_t)` video | `make_stream_t`, `make_ndarray_fragment_t` (field `.frag`, not `.data`) |
| `axis8_to_axis32`, `axis32_to_axis8`, `axis_packet_to_type`, length limiter | `make_dwidth_widen`/`_narrow`, `make_axis_to_type` (limiter built in) |
| `type_byte_serializer`, `T_to_bytes`/`bytes_to_T` | `make_serializer`, `make_type_to_bytes`/`make_type_from_bytes` |
| `vga_timing.h`, VGA PMOD wires | `make_vga_timing`, `board.arty.vga_pmod_ja_jb` |
| `cordic.h` | `dsp/cordic.py` |
| `printf` in hardware | `sim_print` |
| `__vhdl__` | `vhdl()` with `@sim_model` |
| `#ifdef` device and pin selection | `param()`, and a module-level `if` around imports or port declarations ([choosing board pins](pypeline_guide.md#choosing-board-pins)) |
| `risc-v.h`'s decode and RV32I execute, `reg_file.h`, `mem_decl.h`'s combinational memories | The single-cycle RV32I core ([the datapath](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath)). StreamSoC's multi-cycle core is gap 4 |
| `mm_regs_t` assembled from per-device fragments (`#include "../i2s/i2s_mm_regs.h"` inside the struct); `STRUCT_MM_ENTRY_NEW`, a byte-addressed read and byte-enabled write of a whole struct; `MM_STREAM` and `HANDSHAKE_MM_READ`/`_WRITE` | `MemoryMap` ([memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map)): each device's control and status structs, mapped whole through bytes, and handshake registers with `MM_STREAM`'s valid/ready handshake. `MM_SHARED_AXI_TO_FROM_HOST` is gap 2 |
| Field names pasted in macros (`regs.hs_name##_valid`) | `record[name]`, with the name known at elaboration |
| `cpu/mem_map.h` and each device's `mem_map.h`, compiled by both PipelineC and gcc so the layout, addresses and constants (`FRAME_WIDTH`, `NFFT`, `MM_ENTRIES`, `draw_rect_t`, `axi_descriptor_t` ...) cannot drift | `mem_map.h`, generated from the map during the design import ([C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header)), with `MemoryMap.add_constant` constants and the C `mm_handshake_*` helpers. Its structs use natural alignment, not `-fpack-struct=1`, so StreamSoC's register structs need explicit padding where they are not naturally aligned |
| `bootstrap.S`, `link.ld`, the firmware Makefile, `bin2vhdl.py`, the `*_mem_init.h` headers | `firmware.build` on each design import ([building firmware](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware)). Its linker script takes the hardware's address layout, where StreamSoC's `link.ld` repeats the IMEM and DMEM sizes by hand ("TODO how to share variables?") |
| LEDs, buttons, switches, cycle counter | The RISC-V example's `gpio` and `clock` devices ([example](../examples/pypeline/riscv/README.md)). Their register banks take the place of StreamSoC's AXI-Lite button device |
| `MAIN_MHZ`, and `MAIN_MHZ_GROUP` with `CLK_MHZ_GROUP` for clocks of one rate (the TEMAC's 25 MHz receive and transmit clocks) | `@MAIN(rate)`, and `make_clock(rate, name=...)` ([declaring a clock](pypeline_guide.md#declaring-a-clock-make_clock)): a name tells apart clocks of one rate, as a group does in C. The camera's pixel clock can then keep its real rate, where C declares 26 MHz to tell it from the 24 and 25 MHz clocks |
| `CLK_MHZ` on an input (the camera's pixel and system clocks) or on a wire an IP drives (the TEMAC's receive and transmit clocks) | An `Input[uint1_t]` bound to a clock, which a `@MAIN` can also read to send the clock out of another pin, as StreamSoC does with the camera's system clock ([clock pins](pypeline_guide.md#clock-pins-and-board-clocks)); a `Wire[uint1_t]` bound to a clock and written by the `@MAIN` that holds the IP ([clocks made by logic](pypeline_guide.md#clocks-made-by-logic)) |
| `#pragma MAIN` with no rate (`video_dataflow`, `fb_pos_main`, `gpu_main`, `power_to_ddr_connect` ...) | A bare `@MAIN`, which takes the clock of the functions it shares plain wires, pins and global instances with ([which clock a bare `@MAIN` gets](pypeline_guide.md#which-clock-a-bare-main-gets)) |
| `ASYNC_WIRE` (`cam_init_done`, `cam_frame_size_valid`, `xil_mem_rst_done`, the TEMAC's port bundles) | `Wire[T, ASYNC]` ([async wires](pypeline_guide.md#async-wires-wiret-async)) |
| `xil_cdc2_bit` (Xilinx `xpm_cdc_array_single`) on async flags and on `cpu_top`'s `areset` | Two registers in the reader ([synchronizing in the reader](pypeline_guide.md#synchronizing-in-the-reader)), or `xpm_cdc_single` wrapped in a `vhdl()` function; no Pypeline library offers a synchronizer function. A reset synchronized this way drives a reset `Wire` ([resets and clocks](pypeline_guide.md#resets-and-clocks)) |

The numbered gaps after [Clock domains](#clock-domains) are what does not map.

## Clock domains

StreamSoC runs on nine clocks, and every pair is asynchronous. A clock with no source in
the table below is a clock port of the generated top, driven by the wrapper Vivado
project that also holds the MIG
([wiki page](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC)).

| Clock (C) | Rate | Source | What runs on it |
|---|---|---|---|
| `CPU_CLK_MHZ` | 62.5 MHz | | The CPU and its memory map, the video and power pipelines, the GPU, and four of the DDR3 bus's hosts |
| `XIL_MEM_MHZ` | 83.33 MHz | The MIG's user-interface clock | The MIG's ports, the bus arbiter, the VGA frame-buffer reader |
| 25 MHz, no group | 25 MHz | | The TEMAC instance, whose reference clock it is, and the VGA pixel output: one clock in C, since they share a rate and no group |
| `xil_temac_rx` group | 25 MHz | The TEMAC's receive clock output | Ethernet receive, and the audio writer, the bus's fifth host |
| `xil_temac_tx` group | 25 MHz | The TEMAC's transmit clock output | Ethernet transmit |
| `FFT_CLK_MHZ` | 110 MHz | | The FFT's state machine |
| `FFT_CLK_2X_MHZ` | 220 MHz | | The FFT's RAM |
| `CAM_PCLK_MHZ` | 26 MHz as declared | The camera, on a PMOD pin | The DVP decoder |
| `CAM_SYS_CLK_MHZ` | 24 MHz | | The SCCB controller; sent out to the camera's clock pin |

Data crosses between them through async FIFOs and async wires. No crossing uses
PipelineC's integer-ratio (`volatile`) crossings: even the FFT's double-rate RAM clock
sits behind async FIFOs, so Pypeline's lack of related clocks
([Limitations](pypeline_guide.md#limitations--not-yet-supported)) costs nothing here.

- **Async FIFOs** (`GLOBAL_STREAM_FIFO` between clocks, or a library's own):
  - audio samples, Ethernet receive to FFT;
  - the FFT RAM's read requests, read responses and write requests, between the two FFT
    clocks;
  - FFT results, to the power pipeline on the CPU clock;
  - audio descriptors to write and written, between the CPU and Ethernet receive;
  - camera video, pixel clock to CPU clock;
  - SCCB operations started and finished, between the CPU and the camera's system clock;
  - VGA pixels, from the reader on the MIG's clock to the pixel output, 256 deep,
    declared by the C VGA library (`vga_pmod_async_pixels_fifo.c`);
  - the DDR3 bus's five channels per host port, 25 FIFOs (gap 2).
- **Async wires:** `cam_init_done` (CPU to pixel clock) and `cam_frame_size_valid` (back),
  each synchronized by `xil_cdc2_bit` where it is read; `xil_mem_rst_done`, the MIG's
  ready flag; and the TEMAC's four port bundles, between the instance on its reference
  clock and its receive and transmit clocks.
- **Reset:** `cpu_top` synchronizes its `areset` input with `xil_cdc2_bit`. The wrapper drives
  that input from three things: the MIG's reset, its `init_calib_complete`, and the I2S clock's
  reset. So the CPU, and the software that uses the DDR3, starts once the memory is calibrated.
  The generated VHDL has the same information in `xil_mem_rst_done`, which none of StreamSoC's
  hosts reads. In the port the CPU's reset reads it, and the wrapper only resets the MIG
  ([the MIG's reset](shared_resource_bus_planning.md#the-migs-reset)).

Each of these maps ([What already maps](#what-already-maps)), and the
[pico-ice I2S-to-Ethernet example](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet)
is already a Pypeline design on two clocks with an async FIFO between them. What the
clocks add to the port:

- **FIFOs a library declares in C,** the bus's and the VGA library's: a Pypeline library
  can't declare a `Fifo[T]` (gaps 2 and 3).
- **Simulation:** native simulation and the generated cocotb testbenches run one clock
  (gap 7).
- **Clock sources:** the MIG, the TEMAC and the wrapper make the clocks outside the
  generated VHDL, as in C (gap 8).
- **Synthesis tests:** DEVICE_MODELS, the test suite's default tool, stops on a design
  with more than one clock ([Limitations](pypeline_guide.md#limitations--not-yet-supported)),
  so a test of a multi-clock top synthesizes with Vivado or the open tools, as the
  `multi_clock` tests do ([categories](pypeline_TESTS.md#categories)).

## 1. Python software on the CPU

**Size XL. Not required.**

All StreamSoC software is C: `main.c`, the per-device `software/device.h` helpers,
`bootstrap.S`, `link.ld`, and a `riscv32-unknown-elf-gcc -march=rv32i -fpack-struct=1`
Makefile. Running Python on the CPU instead, for example MicroPython, needs much more than
a Pypeline feature:

- **Memory.** MicroPython's own description gives 256 KiB of code space and 16 KiB of
  RAM as the floor ([micropython.org](https://micropython.org/),
  [FAQ](https://github.com/micropython/micropython/wiki/FAQ)). StreamSoC has a 64 KiB
  instruction ROM and 32 KiB of data RAM, both block RAM. That means several times more
  block RAM, or a CPU that can fetch instructions from DDR3 through the shared bus, which
  is gap 2 plus CPU changes. Both "runtime loading of CPU memory" and "larger off-chip
  memory" are already on the wiki's future-work list.
- **The CPU.** The core is a multi-cycle rv32i at 62.5 MHz with no M or C extension.
  MicroPython's RISC-V work targets RV32IMC, rv32i code is larger, and an interpreter on a
  slow multi-cycle core may not keep up with the drawing loop in `main.c` (about 1,500 GPU
  rectangle commands per audio buffer). Adding M, and maybe C, to the core is likely part
  of this.
- **A MicroPython port** for this SoC: startup code, linker script, HAL glue, and a console.
  StreamSoC has no UART. Either the Pypeline CPU's
  [console device](../include/pypeline/riscv/pypeline_riscv_guide.md#console) serves a REPL, or scripts are frozen into the firmware
  with no REPL.
- **Register access from Python.** MicroPython's `uctypes` can lay a struct over an address.
  The layout descriptions can be generated from the Pypeline types with the same leaf walk
  that `src/pypeline_host.py` and the generated `mem_map.h` already use
  ([one walk, four consumers](pypeline_DESIGN.md#one-walk-four-consumers)), so this part
  is small.

Recommendation: keep C firmware for the first Pypeline StreamSoC (the generated
`mem_map.h` and the firmware build make that work) and treat MicroPython as a later
project. It is mostly a CPU and memory-system project, not an HDL one.

## 2. Shared resource bus and AXI memory-mapped library

**Size L to XL. Required.**

The DDR3 memory is shared by six hosts through PipelineC's shared resource bus: the CPU,
the camera frame-buffer writer (`fb_pos_main`), the GPU (`gpu_main`), the power-spectrum
writer (`power_to_ddr_connect`), the Ethernet audio writer, and a high-priority VGA read
port. Pypeline has none of this; it has AXI-Stream only. The C code to replace is about
4,500 lines: `include/shared_resource_bus.h` (1,534), `shared_resource_bus_decl.h`
(1,219, mostly repetition), `multi_host_clk_shared_resource_bus_decl.h`,
`include/axi/axi_shared_bus.h` (1,149) and `include/axi/axi.h` (369). Pieces needed:

- **Bus types.** C's bus always has five channels (write request, write data, write
  response, read request, read data; each data, id, valid, ready), built from user
  payload types. The Pypeline bus has the request/response channels a design declares,
  so a read-only or one-channel bus carries no dummy write channels. Each host's port
  has only the channels it uses, and no id field: only the device's port has ids
  ([bus types](shared_resource_bus_planning.md#bus-types)). Also the AXI4 memory-mapped
  payload types (`axi_write_req_t` ... `axi_read_data_t`, `axi32_host_to_dev_t`), made of the
  same types as AXI-Stream's so that bursts can follow
  ([AXI bursts](shared_resource_bus_planning.md#axi-bursts-as-axi-stream)). Struct
  factories cover this well.
- **The arbiter.** `dev_arb_pipelined`, the multiple-in-flight round-robin arbiter from M
  hosts to N device ports, with id tagging and response routing by id, or without ids for a
  simple device that answers in order
  ([whose response it is](shared_resource_bus_planning.md#whose-response-it-is)).
- **Host-side helpers.** `write_start_logic`, `read_start_logic` and the finish halves:
  the small FSMs a host calls each cycle to issue one transfer.
- **Device adapters.** `axi_shared_bus_dev_ctrl_pipelined` (bus to the MIG's AXI port)
  and `rd_pri_port_arb` (the VGA read-priority 2:1 arbiter, which becomes a priority in the
  bus's one arbiter). StreamSoC's third,
  `DECL_AXI_SHARED_BUS_CSR_DEV`, is the AXI-Lite register device behind its buttons,
  which the memory map's register banks replace.
- **Data mover and descriptors.** `u32_stream_to_axi_writes` and the `mm_axi_desc_*` macros
  ([below](#descriptors-and-data-movers)).
- **The MIG's IP core.** StreamSoC's `ddr_axi_32b` isn't in the repository. The bus's plan adds
  it with its memory test
  ([the MIG's settings](shared_resource_bus_planning.md#the-ddr3s-rate)).

Two language points make this harder than a straight port:

- **Several writers of one host port (`INST_ARRAY`).** Four different MAINs write
  `host_to_dev(axi_xil_mem, cpu)`. C resolves that with `#pragma INST_ARRAY`, which gives
  each writer its own element of `..._host_to_dev_wires_on_host_clk[4]`. Pypeline requires
  exactly one writer instance per wire leaf. Writers may split a compound wire by
  *constant* index, so with one array wire for the bus each host names its own port
  number (`axi_xil_mem.host_to_dev[2]` inside the GPU), and the bus has to be told the
  count. The translation guide maps `INST_ARRAY` to "factory function + Python list/loop"
  ([pipelinec_to_pypeline.md](pipelinec_to_pypeline.md#11-synthesis-pragmas)), which only
  works when every host is a distinct function that knows its index. A plain wire per
  host avoids the numbers: each host module declares its own port, and the SoC's bus
  module connects them
  ([bus plan](shared_resource_bus_planning.md#the-host-table)).
- **A C bus is a bundle of global wires and FIFOs plus an arbiter MAIN.** A library factory
  cannot declare those (gap 3). On one clock it doesn't have to: the whole bus fits in one
  `@hw_func` ([the bus on one clock](shared_resource_bus_planning.md#the-bus-on-one-clock)).
  Hosts on other clocks also need FIFOs, which the compiler is to add (gap 3). StreamSoC's bus
  is a global `Inst`, since its hosts are on three clocks. Most other wiring of the SoC is
  clearer as a `@MAIN` that calls functions, as C's connecting `MAIN`s do.

On the CPU side, StreamSoC's `MM_SHARED_AXI_TO_FROM_HOST` maps the DDR3 bus into the
CPU's address space. In Pypeline, a bus attaches as a window of the
[memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map), through an
adapter on the core's memory port. Both multi-cycle cores can already wait on a device that
answers late; the adapter is what is missing
([the CPU window](shared_resource_bus_planning.md#the-cpu-window)).

The bus spans three clocks ([Clock domains](#clock-domains)): four hosts on the CPU
clock, the audio writer on the Ethernet receive clock, and the arbiter, the VGA reader and
the MIG adapter on the MIG's clock. C crosses each host port through five async FIFOs, 25
in all, which the bus's macros declare. In the bus plan the four hosts on the CPU clock share
their crossings, and only streams that a host uses get a FIFO, 8 in all. That costs no rate
with single words, as in C, since the limit is then the MIG's AXI port
([the DDR3's rate](shared_resource_bus_planning.md#the-ddr3s-rate)). For write bursts, an
option gives each host port its own crossings, 15 FIFOs in all
([throughput or area](shared_resource_bus_planning.md#throughput-or-area)).
A Pypeline library can't declare a `Fifo[T]` (gap 3), so the plan's compiler features for
crossings come before the bus is used on several clocks.

[shared_resource_bus_planning.md](shared_resource_bus_planning.md) plans the bus: first the
[fixes and features](shared_resource_bus_planning.md#fix-first) that would otherwise leave
workarounds in the source, then the bus on one clock with a block RAM and with the DDR3,
several clocks, and a CPU as a host. StreamSoC's own hosts come after it.

### Descriptors and data movers

Audio and power data go to the DDR3 in buffers that the software hands out. A descriptor,
`axi_descriptor_t`, says where a buffer is and how long: `{addr, num_words}`. The software
writes one to a handshake register in its memory map, the device's data mover fills the
buffer, and the same descriptor comes back through a second register:

```text
 CPU: firmware and memory map                 device                        DDR3 bus

 mm_axi_desc_write                    +-------------------------+
   *_desc_to_write  ----------------->| u32_stream_to_axi_writes|
                                      |  1. take a descriptor   |    writes
              samples or powers ----->|  2. write num_words     |-------------> one host port
 mm_axi_desc_try_read                 |  3. give it back        |
   *_desc_written   <-----------------|                         |
        |                             +-------------------------+
        v
 read the buffer through the CPU's window onto the DDR3
```

| Device | Descriptor streams | Between the CPU and the data mover | Bus port |
|---|---|---|---|
| Ethernet audio, [`eth_to_i2s/hardware/device.c`](../examples/stream_soc/eth_to_i2s/hardware/device.c) | `i2s_rx_desc_to_write`, `i2s_rx_desc_written` | two 16-deep async FIFOs, `i2s_rx_desc_to_write_fifo` and `i2s_rx_descriptors_monitor_fifo` | on the Ethernet receive clock |
| Power, [`power/hardware/device.c`](../examples/stream_soc/power/hardware/device.c) | `power_desc_to_write`, `power_desc_written` | nothing: both are on the CPU's clock | on the CPU's clock |

| In C | In Pypeline |
|---|---|
| `MM_STREAM(axi_descriptor_t, ...)` with `HANDSHAKE_MM_WRITE` and `_READ` | A `MemoryMap` handshake register whose type is `axi_descriptor_t`. Works today |
| `u32_stream_to_axi_writes`, whose FSM has the states `DESCRIPTOR_IN`, `DO_TRANSFER` and `DESCRIPTOR_OUT` | [`make_stream_to_writes`](shared_resource_bus_planning.md#sending-requests-and-moving-data), in the bus library |
| `GLOBAL_STREAM_FIFO(axi_descriptor_t, ...)` | `Fifo[axi_descriptor_t]`. Works today |
| `power_to_ddr_connect`, `rx_main`: `MAIN`s that call the serializer and the data mover | An [interface function](shared_resource_bus_planning.md#sending-requests-and-moving-data) that joins the two, and a `@MAIN` that joins its ports to the wires and the bus |
| `mm_axi_desc_write`, `_sized_write`, `_read` and `_try_read`, which turn a pointer and a number of elements into a descriptor and back, and wrap `mm_handshake_*` | The same macros in a software header of the bus library. `mem_map.h` already has the struct, once the map uses it, and the `mm_handshake_*` helpers |

- **The audio writer can't wait.** The Ethernet receive path has no flow control, so in C words
  that come while the data mover has no descriptor are lost without a sign. In the port a
  `sim_assert` reports them.
- **The reverse, `axi_reads_to_u32_stream`,** has no user in StreamSoC.

## 3. Generating module-level hardware from Python code

**Size M, compiler work. Not strictly required, but needed for reusable libraries.**

This is the Pypeline counterpart of the C macros that declare MAINs, global wires and FIFOs:
`GLOBAL_*_INST`, `GLOBAL_STREAM_FIFO`, `SHARED_BUS_DECL`, `SHARED_BUS_ARB_PIPELINED`,
`DECL_INPUT` inside device headers. Part of it is done:

- **`@MAIN`s made by code work.** `MAIN(fn, name=...)` makes one from a factory, a loop or
  generated source ([MAINs made in code](pypeline_guide.md#mains-made-in-code-mainfn-name)).
  A made `@MAIN` uses the wires of its function's own module and of the modules that
  module imports, so a factory in a library cannot reach the wires of the design that
  calls it.
- **Global instances and FIFOs exist** as module-level declarations: `Inst[f]`
  ([global instances](pypeline_guide.md#instf--global-instances)) replaces
  `GLOBAL_FUNC_INST`, and `Fifo[T]` ([global FIFOs](pypeline_guide.md#fifot--global-fifos))
  replaces `GLOBAL_STREAM_FIFO`, on one clock or across two.

Still missing:

- **Wires, ports, instances and FIFOs declared by library code.** Global wires are found by
  scanning module-scope declarations, including those in a module-level block that ran.
  A factory cannot declare a `Wire[T]`, `Input[T]`, `Output[T]`, `Inst[f]` or `Fifo[T]`. The
  guide's Limitations table lists "Global FIFOs and instances made by library code". In
  StreamSoC that includes clock-crossing FIFOs the C libraries declare: the shared bus's
  (gap 2) and the VGA library's pixel FIFO. A module on one clock doesn't need this: a
  library returns it as one `@hw_func`, which the design calls in a `@MAIN`.
- **No instance arrays.** There is no way to say "each instance that writes this wire gets
  its own element of this array", which is what `INST_ARRAY` does for the shared bus
  (gap 2). The [bus plan](shared_resource_bus_planning.md#the-host-table) does without
  them: each host has its own part of the bus's `hosts_if` port, named or numbered.

Today's workaround is to write out the wires, FIFOs and `Inst[f]` declarations in the
design module, with made `@MAIN`s for the repeated parts. That is workable for one SoC but
makes each clock crossing partly copy-paste code. The RISC-V example works this way: each
device module declares its own wires, and the SoC module connects them to the memory map
([Adding a device](../examples/pypeline/riscv/README.md#adding-a-device)).

What closing it probably looks like: for clock crossings, an `Inst` whose ports may be used
on other clocks, with the compiler adding the FIFOs, as the bus plan proposes
([compiler features](shared_resource_bus_planning.md#compiler-features)). That covers both
of StreamSoC's cases. Ports that vary with a library's settings need no feature: the factory
makes them the fields of one struct or interface, or the elements of an array
([#479](issues_inventory.md#issue-479)).

In general, library-made wires, ports, FIFOs and instances would
register themselves by value when constructed, with names derived from the construction
site so they stay a pure function of the source. A per-instance port allocation for
multi-writer wires would be a large change that the bus plan does not need.

## 4. Multi-cycle RISC-V CPU and block-RAM memories

**Size M. Required.**

The single-cycle core and its SoC are done and listed under
[What already maps](#what-already-maps): an RV32I core with optional machine-mode traps,
the riscv-tests, a UART console, and board tops for the Arty and the pico-ice
([RISC-V guide](../include/pypeline/riscv/pypeline_riscv_guide.md),
[example](../examples/pypeline/riscv/README.md)). That port needed no new language
feature, only workarounds for a few known bugs
([CPU plan](cpu_planning.md#known-issues-on-the-cpus-path)).

StreamSoC's CPU needs more:

- **The multi-cycle core.** StreamSoC runs the FSM core of `fsm_riscv_decl.h`
  (357 lines) at 62.5 MHz. The single-cycle core's estimate on the Arty is below that
  ([baselines](cpu_planning.md#single-cycle-baselines)).
  [M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) has an
  [FSM core](../include/pypeline/riscv/fsm_core.py) in the same style and a
  [staged core](../include/pypeline/riscv/staged_core.py) using the same units.
- **Memories that read on a clock edge.** StreamSoC's 64 KiB instruction ROM and 32 KiB
  of data RAM are block RAM. They use `mem_decl.h`'s registered-read memories, which a
  multi-cycle core fits. The single-cycle core's memories read combinationally.
- **AXI windows** for the DDR3 and the shared bus: gap 2.
- **A clock of its own.** M6 and M7 run each RISC-V board top on the board's pin clock.
  StreamSoC's CPU runs on a 62.5 MHz clock from the wrapper (gap 8), and devices on other
  clocks reach its memory map through FIFOs on handshake registers (SCCB operations,
  audio descriptors) and through async flags, synchronized where they are read
  (`cam_init_done`, `cam_frame_size_valid`). In Pypeline those are `Fifo[T]` ends and
  `Wire[T, ASYNC]` wires, used on the CPU clock by the `@MAIN` that connects the map.
- **Build cost:** see the measurements for both styles under
  [Builds and their cost](cpu_planning.md#measuring-and-testing).

## 5. Dataflow device libraries

**Size M each, L in total. Required.**

Library code the SoC's devices use that has no Pypeline version. The language supports all
of it; this is porting work. Each device keeps its C clock and crossings
([Clock domains](#clock-domains)); the VGA reader's async pixel FIFO, which the C VGA
library declares, moves to the design module (gap 3).

| Device | C to port | Notes |
|---|---|---|
| Ethernet frame RX/TX | `include/net/eth_32.c` (410 lines), MAC filter, `axis32_max_len_limiter` | Width converters and struct-from-AXIS already exist. The 8 bit TX framing (`eth_8_tx`) and the RMII MACs are ported in [`include/pypeline/net`](../include/pypeline/net); `eth_8_rx` and `eth_32.c` are not |
| Audio over Ethernet | `include/i2s/i2s_32b.h` (91), `eth_to_i2s/hardware/device.c` | Sample types and the deserializer glue. The I2S MAC, the sample types and the transmit side (the [pico-ice example](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet)) are ported in [`include/pypeline/i2s`](../include/pypeline/i2s); the receiving device (`eth_to_i2s`) is not |
| FFT engine | `fft/hardware/device.c` (521: FSM, RAM 2:1 packing, butterfly), the shared parts of `fft/software/fft.h` | Omega ROM can be computed in Python; `rev()` and the butterfly's shift need two fixes (gap 9) |
| Power spectrum | `power/software/power.h` (`fixed_sqrt`, 111) | `limited_while` loops become `for` loops with an exit flag; `dsp/magnitude.py` computes I²+Q² but has no square root |
| Camera control | `include/sccb/sccb.h` (571), `sccb/hardware/device.c` | I²C-like FSM; SIO_D needs separate `_o`/`_i`/`_t` ports (gap 8) |
| Camera video | `dvp/hardware/dvp.h` decoder (113) | Small |
| Video pipeline | `frame_decoder`, `crop2d`, `scale2d`, `fb_pos` (about 330) | Straightforward; the writes into DDR3 need gap 2 |
| GPU | `gpu/hardware/device.c` (90) | Rectangle FSM; DDR3 writes need gap 2 |
| VGA from DDR3 | `vga/hardware/device.c` reader (205) | Uses the priority read port from gap 2 |

## 6. Functions shared by hardware and software

**Size M to L. Not required.**

StreamSoC compiles some C both as hardware and as CPU software. `fft/software/fft.h` holds
`fft_2pt_w_omega_lut`, `next_iters`, `rev` and the fixed-point helpers; the CPU version
`compute_fft_cc` and the hardware FSM run the same iterator code, and `power.h`'s
`sample_power` is the same. The memory-map header is shared too, and Pypeline generates
its C version ([C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header)).
Pypeline hardware is Python, so a C program cannot call it. Options:

- Duplicate the functions in C by hand. Cheapest, and drift is caught only by testing.
- Emit C from Pypeline functions. The elaborated function bodies are typed and loop-free,
  so a C printer for plain combinational functions is plausible, but it is new tooling with
  its own testing burden.
- Run them as Python on the CPU, which needs gap 1, plus a small runtime for the
  `uintN_t` types on MicroPython.

## 7. Simulating a whole SoC

**Size M. Needed for verification.**

- **Models for vendor IP.** The MIG DDR3 controller and the Xilinx TEMAC sit outside the
  generated VHDL. A testbench needs `@sim_model` versions: an AXI memory model and an
  Ethernet frame source.
- **Several clocks.** Native simulation and the generated cocotb testbenches run one clock
  ([simulation across clocks](pypeline_guide.md#simulation-across-clocks)). The bus plan's
  one-clock build ([testing several clocks](shared_resource_bus_planning.md#testing-several-clocks))
  extends to the whole SoC: a `param()` puts every `@MAIN` on one clock, and crossings
  declared with `global_fifo`, not `global_async_fifo`, become synchronous FIFOs. That
  checks function but not the rates: the FFT's RAM, for one, no longer runs at twice the
  FFT's rate. The real clocks need a generated-VHDL simulator and a testbench that drives
  each clock, as the suite's `multi_clock_ghdl_test` does for two clocks in GHDL. Only
  Vivado elaborates `xpm_fifo_async`, so there the async FIFOs are the built-in ones
  (`impl="builtin"`).
- **Speed.** The native simulator's own benchmark is a small VGA design: a 1280x720 frame
  (about 1.2 million cycles) takes about 3 s in raw mode and 15 s in strict mode
  ([pypeline_sim_DESIGN.md](pypeline_sim_DESIGN.md)). StreamSoC has dozens of MAINs and a
  CPU that needs millions of cycles just for camera setup (each `wait_ms(3)` is 187,500
  cycles), so native simulation will probably be far slower than that. This has not been
  measured for StreamSoC, but a multi-cycle CPU's top alone runs only about ten cycles
  per second natively ([CPU plan](cpu_planning.md#simulation-and-test-cost)). The
  generated-VHDL flows (`--verilator`, `--cxxrtl`) exist and are the likely route, but their conversion to Verilog or C++ drops `sim_print` output and
  `sim_finish()` ([Other HDL simulators](README.md#other-hdl-simulators)), and
  `--verilator --run all` crashes ([#406](https://github.com/JulianKemmerer/PipelineC/issues/406)). CPU output
  there needs a C++ driver that prints the console device's ports.

## 8. Board support and vendor IP

**Size S. Partly required.**

- **No general Arty board module.** `include/board/arty.h` lets each device pick pin
  directions with `#define JA_0_OUT` and friends, including `_o`/`_i`/`_t` triples for the
  camera's bidirectional SIO_D pin. Pypeline has `board.arty.part35t`/`part100t`,
  `board.arty.clocks` (the 100 MHz pin as a named clock), fixed modules for two VGA PMOD
  pairs and for the on-board LEDs, RGB LED 0, switches, buttons and USB-UART
  (`board.arty.leds`, `rgb_led0`, `switches`, `buttons`, `usb_uart`), plus `examples/pypeline/arty` (an MMCM in
  `board.vhd`, with the PLL lock made into a reset). A device can declare its own `Input`/`Output` ports with the board pin
  names, but that ties the device to specific pins. The RISC-V example instead gives
  each device one pin file per board, which connects the device's wires to the board's
  pin modules ([Adding a device](../examples/pypeline/riscv/README.md#adding-a-device)).
  Pypeline ports are one-directional, so a tristate pin needs a wrapper or a new port
  kind ([bitstream planning](bitstream_planning.md#programming-and-io-primitives)).
- **No `FUNC_BLACKBOX`.** The TEMAC Ethernet IP is a `__vhdl__` component in C, marked
  `FUNC_BLACKBOX` so timing synthesis replaces it with IO registers. Pypeline has no such
  marker. Vendor primitives inside `vhdl()` (a PLL and its `BUFG`) resolve in Vivado and
  nextpnr and are timed ([bitstream planning](bitstream_planning.md#one-pll)), but what
  timing synthesis does with an IP core whose files are not in the run has not been
  tested. The workaround is the one the DDR3 already uses: instantiate
  the IP in the board's `board.vhd` and connect it through `@MAIN` ports. Its receive and
  transmit clocks then arrive as clock pins, and its data ports as pins on those clocks
  (`Input[T, clk]`, [pins with a stated clock](pypeline_guide.md#pins-with-a-stated-clock)),
  with no async wires.
- **Clock sources.** StreamSoC's clocks come from outside the generated VHDL: the MIG
  makes its user-interface clock, the TEMAC its receive and transmit clocks, and the
  wrapper project the rest ([Clock domains](#clock-domains)). A Pypeline port can keep
  that split, as `examples/pypeline/arty`'s MMCM in `board.vhd` does. PLLs
  written in Pypeline are future work ([bitstream planning](bitstream_planning.md#one-pll)).

## 9. Small language gaps and bugs

**Size XS each.** The [issues inventory](issues_inventory.md) tracks the two bugs and their
reproducers. The FFT needs both. They are fixed before it is ported, so that its source
doesn't work around them.

| Item | Status | Workaround |
|---|---|---|
| Reversed bit slice `x[0:7]`, which FFT `rev()` uses in C as `v(0, 31)` | **Bug ([#405](https://github.com/JulianKemmerer/PipelineC/issues/405)):** hardware silently emits `x(7 downto 0)`, not reversed; native simulation raises `ValueError: negative shift count` | Split to bits with `uint_to_array_le`, reverse them in a loop, rejoin with `array_to_uint_le` (native simulation and GHDL agree). A `bit_reverse()` helper would be better |
| Shift by an amount wider than needed, which the FFT uses in C as `(uint16_t)1 << s` with a 16 bit `s` | **Bug ([#443](https://github.com/JulianKemmerer/PipelineC/issues/443)):** the VHDL is invalid unless the amount has ceil(log2(width)) bits, and native simulation truncates a wider one | Cast the amount to that many bits. Keep the type on the `1`: a plain `1 << s` is one bit wide in hardware ([#480](https://github.com/JulianKemmerer/PipelineC/issues/480)) |
| `limited_while(cond, i, N)` loops with a hardware condition (`fixed_sqrt`) | Not supported, as documented | `for i in range(N):` with an exit flag |

## Suggested order of work

Fixes and compiler features come before the code that would work around them, so that ported
code isn't revisited.

1. Gap 4: a multi-cycle core with block-RAM memories, as
   [cpu_planning.md](cpu_planning.md)'s milestones plan.
2. Gap 2, in the order of the bus plan's [phases](shared_resource_bus_planning.md#phases):
   the bus on one clock with a block RAM and then the DDR3,
   several clocks, and the CPU's test of both memories. Its compiler features are the parts of
   gap 3 that StreamSoC needs. This document is then renamed to a plan.
3. Gap 9's two bugs, before the FFT.
4. Gap 5's devices one at a time, each with its host of the bus: the VGA reader, the GPU and the
   frame-buffer writer first, then power and audio with their
   [descriptors and data movers](#descriptors-and-data-movers).
5. The rest of gap 3, scoped by what these devices turn out to need, and gap 7 for whole-SoC
   testing.
6. Gaps 6 and 1 last, as their own projects.
