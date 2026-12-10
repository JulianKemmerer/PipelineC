# Pypeline Gaps for Recreating StreamSoC

What Pypeline HDL ([pypeline_guide.md](pypeline_guide.md)) is missing before it can
recreate the PipelineC StreamSoC design
([examples/stream_soc/cpu/hardware/top.c](../examples/stream_soc/cpu/hardware/top.c),
[wiki page](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC)), ranked
from the largest missing effort to the smallest. Hardware and software are both covered.

Multiple clock domains are left out on purpose. Pypeline supports them
([Part IV of the guide](pypeline_guide.md#part-iv--multiple-clock-domains)), with the
limits that guide lists, but every gap below is described as if the SoC ran on one clock.
The CPU part (gaps 4, 8 and 9) is built as a single-cycle core
([RISC-V guide](../include/pypeline/riscv/pypeline_riscv_guide.md)), and
[cpu_planning.md](cpu_planning.md) plans what remains.
Statements rechecked against commit `b88f7600` say so.

## Table of Contents

- [Summary ranking](#summary-ranking)
- [What already maps](#what-already-maps)
- [1. Python software on the CPU](#1-python-software-on-the-cpu)
- [2. Shared resource bus and AXI memory-mapped library](#2-shared-resource-bus-and-axi-memory-mapped-library)
- [3. Generating module-level hardware from Python code](#3-generating-module-level-hardware-from-python-code)
- [4. RISC-V CPU, memory map and firmware memories](#4-risc-v-cpu-memory-map-and-firmware-memories)
- [5. Dataflow device libraries](#5-dataflow-device-libraries)
- [6. Functions shared by hardware and software](#6-functions-shared-by-hardware-and-software)
- [7. Simulating a whole SoC](#7-simulating-a-whole-soc)
- [8. Register map builder](#8-register-map-builder)
- [9. Exporting the hardware interface to C software](#9-exporting-the-hardware-interface-to-c-software)
- [10. Board support and vendor IP](#10-board-support-and-vendor-ip)
- [11. Small language gaps and bugs](#11-small-language-gaps-and-bugs)
- [Suggested order of work](#suggested-order-of-work)

## Summary ranking

Sizes are rough estimates of one person's effort, not measurements:
**XL** more than 6 weeks, **L** 3 to 6 weeks, **M** 1 to 3 weeks, **S** a few days to a
week, **XS** hours. "Required" means StreamSoC cannot be rebuilt in Pypeline without it;
"No" means there is a workaround or it is an improvement over what the C version does.
The RISC-V CPU work closed gaps 8 and 9 and most of gap 4, which keep their numbers.

| Rank | Gap | Kind | Size | Required |
|---|---|---|---|---|
| 1 | [Python software on the CPU](#1-python-software-on-the-cpu) (MicroPython-like) | Software + hardware | XL | No: C firmware keeps working |
| 2 | [Shared resource bus and AXI memory-mapped library](#2-shared-resource-bus-and-axi-memory-mapped-library) | Library | L to XL | Yes |
| 3 | [Generating module-level hardware from Python code](#3-generating-module-level-hardware-from-python-code) (library-made wires and instances, instance arrays; factory MAINs are done) | Compiler | M | No: hand-written wiring works, but every library in 2 and 4 needs boilerplate |
| 4 | [RISC-V CPU, memory map and firmware memories](#4-risc-v-cpu-memory-map-and-firmware-memories) | Library | M left: the single-cycle core is done | Yes |
| 5 | [Dataflow device libraries](#5-dataflow-device-libraries) (Ethernet, FFT, camera, video, GPU) | Library | M each, L total | Yes |
| 6 | [Functions shared by hardware and software](#6-functions-shared-by-hardware-and-software) | Compiler or tooling | M to L | No: duplicate the code by hand |
| 7 | [Simulating a whole SoC](#7-simulating-a-whole-soc) | Simulation | M | For verification |
| 8 | [Register map builder](#8-register-map-builder) | Library | Done, apart from gap 2's AXI windows | Yes |
| 9 | [Exporting the hardware interface to C software](#9-exporting-the-hardware-interface-to-c-software) | Tooling | Done | Yes, while firmware is C |
| 10 | [Board support and vendor IP](#10-board-support-and-vendor-ip) | Library + small compiler fixes | S | Partly |
| 11 | [Small language gaps and bugs](#11-small-language-gaps-and-bugs) | Compiler | XS each | Workarounds exist |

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
| `GLOBAL_STREAM_FIFO` on one clock | `Fifo[T] = global_fifo(n)` at module level, or `make_stream_fifo` in a wiring `@MAIN` |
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
| `#ifdef` device selection | `param()` and module-level conditional `import` |

What follows is what does not map.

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
  that `src/pypeline_host.py` already uses (see gap 9), so this part is small.

Recommendation: keep C firmware for the first Pypeline StreamSoC (gap 9 makes that work)
and treat MicroPython as a later project. It is mostly a CPU and memory-system project, not
an HDL one.

## 2. Shared resource bus and AXI memory-mapped library

**Size L to XL. Required.**

The DDR3 memory is shared by six hosts through PipelineC's shared resource bus: the CPU,
the camera frame-buffer writer (`fb_pos_main`), the GPU (`gpu_main`), the power-spectrum
writer (`power_to_ddr_connect`), the Ethernet audio writer, and a high-priority VGA read
port. Pypeline has none of this; it has AXI-Stream only. The C code to replace is about
4,500 lines: `include/shared_resource_bus.h` (1,534), `shared_resource_bus_decl.h`
(1,219, mostly repetition), `multi_host_clk_shared_resource_bus_decl.h`,
`include/axi/axi_shared_bus.h` (1,149) and `include/axi/axi.h` (369). Pieces needed:

- **Bus types.** The generic five-channel bus (write request, write data, write response,
  read request, read data; each data, id, valid, ready) built from user payload types, and
  the AXI4 memory-mapped payload types (`axi_write_req_t` ... `axi_read_data_t`,
  `axi32_host_to_dev_t`). Struct factories cover this well.
- **The arbiter.** `dev_arb_pipelined`, the multiple-in-flight round-robin arbiter from M
  hosts to N device ports, with id tagging and response routing by id.
- **Host-side helpers.** `write_start_logic`, `read_start_logic` and the finish halves:
  the small FSMs a host calls each cycle to issue one transfer.
- **Device adapters.** `axi_shared_bus_dev_ctrl_pipelined` (bus to the MIG's AXI port),
  `rd_pri_port_arb` (the VGA read-priority 2:1 arbiter), and `DECL_AXI_SHARED_BUS_CSR_DEV`
  (an AXI-Lite register device, used by the buttons).
- **Data movers.** `u32_stream_to_axi_writes` and `axi_reads_to_u32_stream`: stream to
  DDR3 writes driven by descriptors, which carry the audio and power data.
- **Descriptor helpers** for software: `axi_descriptor_t` and the `mm_axi_desc_*` macros.

Two language points make this harder than a straight port:

- **Several writers of one host port (`INST_ARRAY`).** Four different MAINs write
  `host_to_dev(axi_xil_mem, cpu)`. C resolves that with `#pragma INST_ARRAY`, which gives
  each writer its own element of `..._host_to_dev_wires_on_host_clk[4]`. Pypeline requires
  exactly one writer instance per wire leaf. Writers may split a compound wire by
  *constant* index, so today each host has to name its own port number
  (`axi_xil_mem.host_to_dev[2]` inside the GPU), and the bus has to be told the count. The
  translation guide maps `INST_ARRAY` to "factory function + Python list/loop"
  ([pipelinec_to_pypeline.md](pipelinec_to_pypeline.md#11-synthesis-pragmas)), which only
  works when every host is a distinct function that knows its index. Automatic port
  allocation is part of gap 3.
- **A bus is a bundle of global wires plus an arbiter MAIN.** A library factory cannot
  declare those (gap 3), so every bus instance needs a hand-written wiring module.

On the CPU side, a bus attaches as a window of the [memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map),
through an adapter on the core's fixed memory port. That port answers in the same cycle
today. A window that answers later needs a way to wait: the CPU plan's
[M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) gives the port
StreamSoC's valid/ready handshake.

A single-clock version of the bus can be built and tested before the multi-clock work
lands.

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
  guide's Limitations table lists "Global FIFOs and instances made by library code".
- **No instance arrays.** There is no way to say "each instance that writes this wire gets
  its own element of this array", which is what `INST_ARRAY` does for the shared bus
  (gap 2).

Today's workaround is to write out each bus's wires (or `Inst[f]` declarations) in the
design module, with made `@MAIN`s for the repeated parts. That is workable for one SoC but
makes the bus and the memory map partly copy-paste code. The RISC-V example works this
way: each device module declares its own wires, and the SoC module connects them to the
memory map ([Adding a device](../examples/pypeline/riscv/README.md#adding-a-device)).

What closing it probably looks like: wires, ports, FIFOs and instances that register
themselves by value when constructed (for example `bus = make_shared_bus(...)` returning
an object that owns its wires and arbiter MAIN), names derived from the construction site
so they stay a pure function of the source, and a per-instance port allocation for
multi-writer wires.

## 4. RISC-V CPU, memory map and firmware memories

**Size M left. Required.**

The single-cycle part is built. It is an RV32I core with optional machine-mode traps, the
memory map (gap 8), firmware that GCC compiles during the design import into the IMEM
and DMEM contents (gap 9), the riscv-tests, a UART console, and board tops for the Arty
and the pico-ice ([RISC-V guide](../include/pypeline/riscv/pypeline_riscv_guide.md),
[example](../examples/pypeline/riscv/README.md)). The port needed no new language
feature, only workarounds for a few known bugs
([CPU plan](cpu_planning.md#known-issues-on-the-cpus-path)). It replaced `risc-v.h`'s
decode and RV32I execute, `reg_file.h`, `mem_decl.h`'s combinational memories,
`mem_map.h`, `bin2vhdl.py` and the `*_mem_init.h` headers.

StreamSoC's CPU needs more:

- **The multi-cycle core.** StreamSoC runs the FSM core of `fsm_riscv_decl.h`
  (357 lines) at 62.5 MHz. The single-cycle core's estimate on the Arty is below that
  ([baselines](cpu_planning.md#single-cycle-baselines)).
  [M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) plans two
  multi-cycle cores, one per coding style.
- **Memories that read on a clock edge.** StreamSoC's 64 KiB instruction ROM and 32 KiB
  of data RAM are block RAM. They use `mem_decl.h`'s registered-read memories, which a
  multi-cycle core fits. The single-cycle core's memories read combinationally.
- **AXI windows** for the DDR3 and the shared bus: gap 2.
- **Risk:** the elaboration and synthesis time of a CPU-sized FSM have not been tried in
  Pypeline.

## 5. Dataflow device libraries

**Size M each, L in total. Required.**

Library code the SoC's devices use that has no Pypeline version. The language supports all
of it; this is porting work.

| Device | C to port | Notes |
|---|---|---|
| Ethernet frame RX/TX | `include/net/eth_32.c` (410 lines), MAC filter, `axis32_max_len_limiter` | Width converters and struct-from-AXIS already exist. The 8 bit TX framing (`eth_8_tx`) and the RMII MACs are ported in [`include/pypeline/net`](../include/pypeline/net); `eth_8_rx` and `eth_32.c` are not |
| Audio over Ethernet | `include/i2s/i2s_32b.h` (91), `eth_to_i2s/hardware/device.c` | Sample types and the deserializer glue. The I2S MAC, the sample types and the transmit side (the [pico-ice example](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet)) are ported in [`include/pypeline/i2s`](../include/pypeline/i2s); the receiving device (`eth_to_i2s`) is not |
| FFT engine | `fft/hardware/device.c` (521: FSM, RAM 2:1 packing, butterfly), the shared parts of `fft/software/fft.h` | Omega ROM can be computed in Python; `rev()` needs a bit-reverse helper (gap 11) |
| Power spectrum | `power/software/power.h` (`fixed_sqrt`, 111) | `limited_while` loops become `for` loops with an exit flag; `dsp/magnitude.py` computes I²+Q² but has no square root |
| Camera control | `include/sccb/sccb.h` (571), `sccb/hardware/device.c` | I²C-like FSM; SIO_D needs separate `_o`/`_i`/`_t` ports (gap 10) |
| Camera video | `dvp/hardware/dvp.h` decoder (113) | Small |
| Video pipeline | `frame_decoder`, `crop2d`, `scale2d`, `fb_pos` (about 330) | Straightforward; the writes into DDR3 need gap 2 |
| GPU | `gpu/hardware/device.c` (90) | Rectangle FSM; DDR3 writes need gap 2 |
| VGA from DDR3 | `vga/hardware/device.c` reader (205) | Uses the priority read port from gap 2 |
| LEDs, buttons, switches, cycle counter | a few lines each | Done as the RISC-V example's `gpio` and `clock` devices. Their memory-mapped register banks take the place of StreamSoC's AXI-Lite button device |

## 6. Functions shared by hardware and software

**Size M to L. Not required.**

StreamSoC compiles some C both as hardware and as CPU software. `fft/software/fft.h` holds
`fft_2pt_w_omega_lut`, `next_iters`, `rev` and the fixed-point helpers; the CPU version
`compute_fft_cc` and the hardware FSM run the same iterator code, and `power.h`'s
`sample_power` is the same. The memory-map header is also shared (gap 9). Pypeline
hardware is Python, so a C program cannot call it. Options:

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
- **Speed.** The native simulator's own benchmark is a small VGA design: a 1280x720 frame
  (about 1.2 million cycles) takes about 3 s in raw mode and 15 s in strict mode
  ([pypeline_sim_DESIGN.md](pypeline_sim_DESIGN.md)). StreamSoC has dozens of MAINs and a
  CPU that needs millions of cycles just for camera setup (each `wait_ms(3)` is 187,500
  cycles), so native simulation will probably be far slower than that. This has not been
  measured for StreamSoC, but the single-cycle CPU's top alone runs only a few cycles
  per second natively ([CPU plan](cpu_planning.md#simulation-and-test-cost)). The
  generated-VHDL flows (`--verilator`, `--cxxrtl`) exist and are the likely route, but their conversion to Verilog or C++ drops `sim_print` output and
  `sim_finish()` ([Other HDL simulators](README.md#other-hdl-simulators)), and
  `--verilator --run all` crashes ([#406](https://github.com/JulianKemmerer/PipelineC/issues/406)). CPU output
  there needs a C++ driver that prints the console device's ports.

## 8. Register map builder

**Done, apart from the AXI windows of gap 2. Required.**

The CPU's memory-mapped registers are one `mm_regs_t` struct assembled from per-device
fragments (`#include "../i2s/i2s_mm_regs.h"` inside the struct), and devices hook into it
with macros: `MM_STREAM`, `HANDSHAKE_MM_READ`/`_WRITE`, `STRUCT_MM_ENTRY_NEW` (a
byte-addressed read and byte-enabled write of the whole struct), and
`MM_SHARED_AXI_TO_FROM_HOST`.

The [RISC-V memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map) covers all but the last.

- Each device has its own control and status structs, which the map places in the MMIO
  window and maps whole through bytes, as `STRUCT_MM_ENTRY_NEW` does.
- Its handshake registers keep `MM_STREAM`'s valid/ready handshake and the C
  `mm_handshake_*` helpers.
- The map and its handshake devices use string subscripts to select fields whose names
  are known at elaboration.

`MM_SHARED_AXI_TO_FROM_HOST` waits for gap 2.

## 9. Exporting the hardware interface to C software

**Done. Required while firmware is C.**

In C StreamSoC, `cpu/mem_map.h` and each device's `mem_map.h` are compiled by both
PipelineC and gcc, so the register layout, addresses and constants (`FRAME_WIDTH`, `NFFT`,
`MM_ENTRIES`, `draw_rect_t`, `axi_descriptor_t` ...) cannot drift. With Pypeline hardware
there is no shared source, so the RISC-V library generates the C side during the design
import ([C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header), [Building firmware](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware)):

- **A C header**, `mem_map.h`, with typedefs, register addresses, the constants devices
  register (`MemoryMap.add_constant`) and the handshake helpers.
  - It is the fourth consumer of the leaf walk in `src/pypeline_host.py`, beside
    `host_export`'s Python module.
  - Its structs use natural alignment, not `-fpack-struct=1`. GCC 12.1 (`-march=rv32i`)
    writes a `uint32_t` field of a packed struct through a pointer as four byte reads
    and four byte writes, while a constant address keeps one `sw`. A register with side
    effects would see each access.
  - StreamSoC's register structs need explicit padding where they are not naturally
    aligned.
- **The linker script and startup code** come from the same address layout as the
  hardware. `link.ld` no longer repeats the IMEM and DMEM sizes by hand ("TODO how to
  share variables?").
- **The software build runs on each design import.** It supplies the RAM words before
  elaboration and declares its sources with `depends_on`, so editing them makes the next
  build build again.

## 10. Board support and vendor IP

**Size S. Partly required.**

- **No general Arty board module.** `include/board/arty.h` lets each device pick pin
  directions with `#define JA_0_OUT` and friends, including `_o`/`_i`/`_t` triples for the
  camera's bidirectional SIO_D pin. Pypeline has `board.arty.part35t`/`part100t`,
  `board.arty.clocks` (the 100 MHz pin as a named clock), fixed modules for two VGA PMOD
  pairs and for the on-board LEDs, RGB LED 0, switches, buttons and USB-UART
  (`board.arty.leds`, `rgb_led0`, `switches`, `buttons`, `usb_uart`), plus `examples/pypeline/arty` (an MMCM in
  `board.vhd`, with the PLL lock made into a reset). A device can declare its own `Input`/`Output` ports with the board pin
  names, but that ties the device to specific pins.
- **Board tops can choose ports by condition.** Declare the selected pins inside a
  [module-level `if`](pypeline_guide.md#choosing-board-pins).
- **No `FUNC_BLACKBOX`.** The TEMAC Ethernet IP is a `__vhdl__` component in C, marked
  `FUNC_BLACKBOX` so timing synthesis replaces it with IO registers. Pypeline has no such
  marker. Vendor primitives inside `vhdl()` (a PLL and its `BUFG`) resolve in Vivado and
  nextpnr and are timed ([bitstream planning](bitstream_planning.md#spikes)), but what
  timing synthesis does with an IP core whose files are not in the run has not been
  tested. The workaround is the one the DDR3 already uses: instantiate
  the IP in the board's `board.vhd` and connect it through `@MAIN` ports.

## 11. Small language gaps and bugs

**Size XS each.** The [issues inventory](issues_inventory.md) tracks
[#405](https://github.com/JulianKemmerer/PipelineC/issues/405) and its
`reversed_bit_slice_known_issue` reproducer.

| Item | Status | Workaround |
|---|---|---|
| `Output[T]` or another global declaration inside a module-level `if` | **Fixed ([#404](https://github.com/JulianKemmerer/PipelineC/issues/404)).** Elaboration and native simulation include the declarations from the branch that runs | — |
| Reversed bit slice `x[0:7]`, which FFT `rev()` uses in C as `v(0, 31)` | **Bug ([#405](https://github.com/JulianKemmerer/PipelineC/issues/405)):** hardware silently emits `x(7 downto 0)`, not reversed; native simulation raises `ValueError: negative shift count` | Split to bits with `uint_to_array_le`, reverse them in a loop, rejoin with `array_to_uint_le` (native simulation and GHDL agree). A `bit_reverse()` helper would be better |
| `limited_while(cond, i, N)` loops with a hardware condition (`fixed_sqrt`) | Not supported, as documented | `for i in range(N):` with an exit flag |
| Selecting a struct field by name string in hardware | Supported with `record[name]` when the name is known at elaboration | — |

## Suggested order of work

1. Gap 11 fixes as the port reaches them. Gaps 8 and 9 and the single-cycle half of
   gap 4 are done: a CPU runs C firmware with clock, LED, switch and button devices.
2. The rest of gap 4: a multi-cycle core with block-RAM memories, as
   [cpu_planning.md](cpu_planning.md)'s milestones plan.
3. Gap 2 on one clock, written with hand-made wiring. Writing it shows exactly which parts
   of gap 3 matter.
4. Gap 3, scoped by what step 3 needed.
5. Gap 5 devices one at a time, then gap 7 for whole-SoC testing.
6. Gaps 6 and 1 last, as their own projects.
