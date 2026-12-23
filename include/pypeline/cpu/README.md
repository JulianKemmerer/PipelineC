# CPU library

The parts of a Pypeline CPU and SoC that no instruction set owns. The
[RV32I cores](../riscv/pypeline_riscv_guide.md) use them, and the
[example SoC](../../../examples/pypeline/riscv/README.md) shows them together.

## Table of Contents

- [Files](#files)
- [Run report](#run-report)
- [Memory map and console](#memory-map-and-console)

## Files

| File | What it holds |
|---|---|
| [`mem_map.py`](mem_map.py) | The device port types, the memory map with register banks and handshake registers, its stream adapter, and the C header |
| [`console.py`](console.py), [`console.c`](console.c), [`console.h`](console.h) | A UART console device and its C library |
| [`run_report.py`](run_report.py) | The run report, and the UART line and VGA display that show it |

## Run report

A board bring-up aid: it counts and signs what a core executes, holds the values at the
first halt and shows them, so a board can be compared with simulation. Instantiate
`run_report(rst, halt, pc, exit_code, completed, retired)` in a `@MAIN` with that reset
and `reset_registers="all"`, passing the core's
[`completed` and `retired` outputs](../riscv/pypeline_riscv_guide.md#status-and-halting).

| Value | What it counts |
|---|---|
| `cycles` | Every active cycle, from the reset's release through the first halt, wait cycles included |
| `signature` | The PC of each completed instruction, a faulting one included |
| `retired` | Instructions that finish without entering a trap, following the RISC-V convention: the exit store and MRET included, and with traps off an ECALL or EBREAK that stops the core |

The report also holds the exit code and the PC of the halt cycle. It samples all its
inputs together, prints the halt-cycle values one cycle after the halt, and exposes the
held result two cycles after it.

The signature starts at 0, and each completed instruction updates it:
`sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc`. A program whose control flow
doesn't depend on timing gets the same signature on every core and
[configuration](../riscv/pypeline_riscv_guide.md#cores-and-configurations), while its
cycle count differs. It is a cheap bench check, not a proof: the PC lists 0, 4, 32, 52
and 0, 12, 48, 52 both give `00000064`. Equal signatures don't locate a stall, nor catch
wrong data on an unchanged path of PCs.

A program's cycles per retired instruction can exceed its configuration's cycles per
instruction with no stall, from its start and its halt.

Two displays show the record:

- [`make_report_uart(repeat_cycles=...)`](run_report.py) builds a function whose return
  bit drives a UART TX pin, and sends the values as one text line, repeated.
- [`report_vga(results)`](run_report.py) returns 640x480 VGA pins that show them as hex
  digits, instantiated in a `@MAIN` on the 25 MHz pixel clock.

The [Arty board top](../../../examples/pypeline/arty/riscv/README.md) always builds the
report. The [pico-ice board top](../../../examples/pypeline/pico_ice/riscv/README.md)
builds it for ISA tests only, and `-D RUN_REPORT=0` or `1` overrides that.

## Memory map and console

The RV32I guide covers these:

- [Memory map](../riscv/pypeline_riscv_guide.md#memory-map): devices, register kinds and
  the stream adapter.
- [Core and device port](../riscv/pypeline_riscv_guide.md#core-and-device-port): the
  request and response a device sees.
- [Console](../riscv/pypeline_riscv_guide.md#console): the UART device and its C
  functions.
- [C header](../riscv/pypeline_riscv_guide.md#c-header): the generated `mem_map.h`.
