# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""A Vivado build of a MAIN whose registers are reached only through paths with
no timing requirement completes.

VIVADO.EXTRA_PATHS_TCL asks Vivado for the worst path into each MAIN's
sequential cells. When every such path is unconstrained but starts on a clock,
Vivado reports it in path group "(none)" with an empty SLACK and REQUIREMENT,
and VIVADO.PARSE_EXTRA_PATHS must skip that row: converting the empty text
stops the build with "ValueError: could not convert string to float: ''"
(issue #420). Two forms, chosen with -D FORM=...:

- async_wire (default): led_out's only register samples an async wire written
  on another clock. Paths between different clocks are cut, so the one path
  into that register has no requirement.
- mmcm: a MAIN whose only sequential cell is an MMCME2_BASE (raw vhdl(), the
  way a board design brings its PLL into Pypeline). The MMCM's feedback path,
  CLKFBOUT to CLKFBIN, has no requirement.

Build --comb with Vivado. The clock of the other MAIN gets a PASS line; the
unconstrained MAIN's clock has no path to time and is reported as missing.
"""

from typing import NamedTuple

from pypeline import *

FORM = param("FORM", "async_wire", help="async_wire or mmcm")

if FORM == "async_wire":
    flag: Wire[uint1_t, ASYNC]
    LED: Output[uint1_t]

    @MAIN(100.0)
    def toggler():
        t: Reg[uint1_t]
        t = ~t
        flag = t

    @MAIN(25.0)
    def led_out():
        r: Reg[uint1_t]
        LED = r
        r = flag

elif FORM == "mmcm":
    clk100 = make_clock(100.0)
    CLK100MHZ: Input[uint1_t] = clk100
    clk25 = make_clock(25.0)
    clk25_wire: Wire[uint1_t] = clk25
    LED: Output[uint1_t]

    @struct
    class mmcm_out_t(NamedTuple):
        clk_out: uint1_t
        locked: uint1_t

    @hw_func
    def mmcme2_base() -> mmcm_out_t:
        vhdl("""
            component MMCME2_BASE is
              generic (
                CLKIN1_PERIOD : real := 0.0;
                DIVCLK_DIVIDE : integer := 1;
                CLKFBOUT_MULT_F : real := 5.0;
                CLKOUT0_DIVIDE_F : real := 1.0
              );
              port (
                CLKIN1 : in std_logic;
                CLKFBIN : in std_logic;
                CLKFBOUT : out std_logic;
                CLKOUT0 : out std_logic;
                LOCKED : out std_logic;
                PWRDWN : in std_logic;
                RST : in std_logic
              );
            end component;
            component BUFG is
              port (I : in std_logic; O : out std_logic);
            end component;
            signal clk_fb : std_logic;
            signal clk_out_unbuf : std_logic;
            signal clk_out_buf : std_logic;
            signal lock : std_logic;
            begin
            mmcm_inst : MMCME2_BASE
              generic map (CLKIN1_PERIOD => 10.0, DIVCLK_DIVIDE => 1,
                           CLKFBOUT_MULT_F => 10.0, CLKOUT0_DIVIDE_F => 40.0)
              port map (CLKIN1 => clk, CLKFBIN => clk_fb, CLKFBOUT => clk_fb,
                        CLKOUT0 => clk_out_unbuf, LOCKED => lock, PWRDWN => '0', RST => '0');
            bufg_inst : BUFG port map (I => clk_out_unbuf, O => clk_out_buf);
            return_output.clk_out(0) <= clk_out_buf;
            return_output.locked(0) <= lock;
            """)

    # 100 MHz in, 25 MHz out: the MMCM is this MAIN's only sequential cell
    @MAIN(clk100)
    def mmcm_main():
        o = mmcme2_base()
        clk25_wire = o.clk_out

    @MAIN(clk25)
    def blinky():
        r: Reg[uint1_t]
        LED = r
        r = ~r

else:
    raise ValueError(f"FORM={FORM!r}: give async_wire or mmcm")
