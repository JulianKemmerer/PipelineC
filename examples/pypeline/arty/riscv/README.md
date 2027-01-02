# Arty A7-100T RISC-V board top

[riscv_top.py](riscv_top.py) runs the [single-cycle RISC-V core](../../riscv/README.md)
on a Digilent Arty A7-100T, in the PipelineC Arty Vivado project
[examples/arty/arty_100t.xpr](../../../arty/arty_100t.xpr). Its
[board.vhd](../../../arty/board.vhd) makes the 25 MHz clock with Clocking Wizard IP, and
the core, its devices and the VGA output all run on it.

Each program is its own bitstream, because the firmware is in the memories' contents.
After a program halts, the board shows its
[run report](../../../../include/pypeline/cpu/run_report.py) on RGB LED 0 and a monitor
([VGA display](../../../../include/pypeline/cpu/run_report.py)):

- **RGB LED 0** is blue while the CPU runs, green after a pass (exit code 1) and red after
  any other halt.
- **A monitor on the 12-bit VGA PMOD in JA and JB** shows five rows of eight hex digits
  on a background in the LED's colors. The cycle count includes every executed cycle
  through the halt. From top to bottom the rows show the exit code, cycle count, signature,
  halt PC and retired count. The signature folds in the PC of each executed cycle:
  `sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc`, starting from 0. A
  program that hangs shows the PCs of its loop. The retired count includes finished
  instructions such as the exit store and excludes instructions that enter a trap.
- **The four green LEDs** show the `gpio` LED register, and the switches and buttons
  feed its status register.

The CPU leaves reset when the Clocking Wizard locks. No button resets it: reprogram the
board to run the program again. The console connects to the Arty's USB-UART at
115,200 baud through `uart_rxd_out` (FPGA TX) and `uart_txd_in` (FPGA RX), so the
console programs (`-D PROGRAM=console/software/hello.c`, `echo.c`) print on its
serial port. The checklist below does not cover them.

## Commands

Run these from the repository root, with `OUT` a scratch directory outside the source
tree and the RISC-V GCC installed as the [example](../../riscv/README.md) describes.

```sh
./src/pypelinec examples/pypeline/arty/riscv/riscv_top.py --comb --no_synth --out_dir "$OUT/arty_checksum" <arguments>
```

writes the VHDL and `read_vhdl.tcl` into the output directory. The arguments select the
program, as on the simulation top:

| Program | Arguments |
|---|---|
| Blinky | `-D PROGRAM=gpio/software/blinky.c` |
| Switches and buttons | `-D PROGRAM=gpio/software/switches.c` |
| Checksum | none |
| FIFO loopback | `-D PROGRAM=fifo_loopback/software/loopback.c` |
| ECALL trap | `-D PROGRAM=software/traps.c` |
| Loads and stores in every byte lane | `-D ISA_TEST=rv32ui/ld_st` |

Replace `--comb --no_synth` with `--sim --comb --run all` to run the same build in native
simulation. A program with an exit code prints its run report one cycle after the halt, which the
board must show. For the checksum demo:

```
exit=00000001 cycles=000002AD sig=D8638AC7 pc=00000038 retired=000002AD
```

Blinky and the switches program never halt. Run them for a set number of cycles, such
as `--run 500` with `-D BLINK_CYCLES=100` for blinky, and read the `LEDs` changes that
the gpio device prints, LED 3 first. In simulation the switches and buttons step
through every value, one step every 64 cycles.

## Measurement top

[`measure_top.py`](measure_top.py) builds each core under one set of conditions, for
comparing cores and configurations. `CLK100MHZ` clocks the SoC directly
at 100 MHz, and a two-register power-on reset holds it in reset for the first
two cycles. The top builds `software/capacity.c` with traps, 64 KiB of IMEM and
32 KiB of DMEM. Other values for the program, traps or sizes stop the build with
an error. `GOAL_MHZ` defaults to 100 and sets the synthesis target; it does not
change the 100 MHz `CLK100MHZ` input or the generated clock port. To measure the
highest clock of a configuration, use `-D GOAL_MHZ=1000`, a goal nothing meets: with a
reachable goal, Vivado's estimate depends on the goal. Select a
multi-cycle core with `-D CORE=fsm` or `-D CORE=staged`.
Select its [configuration](../../../../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations)
with `-D CORE_CONFIG=NAME`. The multi-cycle SoC registers map requests, adding one
cycle to an MMIO access.

The shortest configuration found that meets the 100 MHz pin clock depends on the tool. In
Vivado it is `REGFILE_BRAM_OTHER_EXE_REG`, for both cores, after routing the capacity
design with the Arty board pins. Synthesize it at a 1 GHz goal (`-D GOAL_MHZ=1000`) and
place and route it at 100 MHz: the FSM core synthesized at 100 MHz missed the clock after
routing. Through OpenXC7 (`--syn_tool open_tools`) that configuration misses. The FSM
core's `EXE_IO_LATENCY_4_WB_REG` met the clock by a very small margin and now misses it,
so no configuration is known to meet it through OpenXC7.

RGB LED 0 shows the run state; this top doesn't show the counts and signature on
VGA. The console uses the same USB-UART pins as the board top. The bench Arty's
USB-UART does not work.

```sh
./src/pypelinec examples/pypeline/arty/riscv/measure_top.py --sim --comb --run all \
  -D PROGRAM=software/capacity.c -D IMEM_SIZE=65536 -D DMEM_SIZE=32768 \
  --out_dir "$OUT/arty_measure_sim"
```

```
exit=00000001 cycles=000000C1 sig=BD7D9385 pc=00000038 retired=000000C0
```

For the Vivado synthesis estimate, run:

```sh
./src/pypelinec examples/pypeline/arty/riscv/measure_top.py --comb \
  -D PROGRAM=software/capacity.c -D IMEM_SIZE=65536 -D DMEM_SIZE=32768 \
  --out_dir "$OUT/arty_measure_synth"
```

A `--pins` build with the board's [XDC](../../../arty/Arty-A7-100-Master.xdc) places and
routes the design with the board's pins through OpenXC7. It writes a bitstream when the
design meets 100 MHz, and otherwise stops with the clock's achieved rate, as this
configuration does now:

```sh
./src/pypelinec examples/pypeline/arty/riscv/measure_top.py --comb --syn_tool open_tools \
  --pins examples/arty/Arty-A7-100-Master.xdc \
  -D CORE=fsm -D CORE_CONFIG=EXE_IO_LATENCY_4_WB_REG \
  -D PROGRAM=software/capacity.c -D IMEM_SIZE=65536 -D DMEM_SIZE=32768 \
  --out_dir "$OUT/arty_measure_pins"
```

## Vivado

In `examples/arty/arty_100t.xpr`:

1. Once: replace `top_inst`'s port map at the end of `board.vhd` with this one. Its
   formals are the ports of the generated `top`, its actuals the `board` entity's
   signals:

   ```vhdl
   top_inst : entity work.top port map (
       -- The clock of every @MAIN: 25 MHz, the 640x480 pixel clock
       clk_25p0 => clk_25,
       -- The clock wizard's lock releases the CPU's reset
       pll_locked(0) => clks_ready,
       -- Green LEDs, switches and buttons: the gpio device
       std_logic_vector(led) => led,
       sw => unsigned(sw),
       btn => unsigned(btn),
       -- The USB-UART bridge
       uart_rxd_out(0) => uart_rxd_out,
       uart_txd_in(0) => uart_txd_in,
       -- RGB LED 0: the run report's state
       led0_r(0) => led0_r,
       led0_g(0) => led0_g,
       led0_b(0) => led0_b,
       -- 12-bit VGA PMOD on JA and JB: the run report's digits
       ja(0)(0) => ja(0),
       ja(1)(0) => ja(1),
       ja(2)(0) => ja(2),
       ja(3)(0) => ja(3),
       ja(4)(0) => ja(4),
       ja(5)(0) => ja(5),
       ja(6)(0) => ja(6),
       ja(7)(0) => ja(7),
       jb(0)(0) => jb(0),
       jb(1)(0) => jb(1),
       jb(2)(0) => jb(2),
       jb(3)(0) => jb(3),
       jb(4)(0) => jb(4),
       jb(5)(0) => jb(5),
       jb(6)(0) => jb(6),
       jb(7)(0) => jb(7)
   );
   ```

   Also uncomment the `led0_b`, `led0_g` and `led0_r` lines under `## RGB LEDs` in
   [Arty-A7-100-Master.xdc](../../../arty/Arty-A7-100-Master.xdc): without pin
   constraints, Vivado stops at the bitstream on the unconstrained RGB LED outputs.
2. Per program, in the Tcl console: remove the previous program's VHDL, then add the new
   program's:

   ```tcl
   remove_files [get_files -filter {NAME =~ "*/arty_checksum/*"}]
   source /path/to/out/arty_loopback/read_vhdl.tcl
   ```

   `read_vhdl.tcl` also adds Vivado's `fixed_pkg_2008.vhd`, which the project already
   has; Vivado skips it with a warning.
3. Generate the bitstream, then program the board from the Hardware Manager. Check
   the synthesis log for `TIMING LOOPS!`
   ([#318](https://github.com/JulianKemmerer/PipelineC/issues/318)).

## Checklist

| Program | Passes when |
|---|---|
| Blinky | the green LEDs toggle together every 0.2 s (`BLINK_CYCLES`, 5,000,000 cycles at 25 MHz); RGB LED 0 stays blue |
| Switches and buttons | each switch and each button flips its LED: LED i is switch i XOR button i |
| Every program with an exit code | RGB LED 0 and the background are green, and the monitor shows its line below |

The run reports of the board top's native simulation, with the firmware built by
riscv32-unknown-elf-gcc 12.1.0. Another compiler can produce other code, and so another
cycle count and signature: then the board must match the line its own native
simulation prints.

| Program | Exit code | Cycles | Signature | PC | Retired |
|---|---|---|---|---|---|
| Checksum | `00000001` | `000002AD` | `D8638AC7` | `00000038` | `000002AD` |
| FIFO loopback | `00000001` | `00000090` | `FA15BAAA` | `00000038` | `00000090` |
| ECALL trap | `00000001` | `00000033` | `9DA29A36` | `00000038` | `00000032` |
| `rv32ui/ld_st` | `00000001` | `000003EC` | `D33109E9` | `00000040` | `000003E7` |
