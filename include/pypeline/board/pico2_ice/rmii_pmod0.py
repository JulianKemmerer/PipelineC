# pyright: reportInvalidTypeForm=none
"""pico2-ice RMII PHY (LAN8720 board) on PMOD0: the same design as
`board/pico_ice/rmii_pmod0.py`, with the pico2-ice pin mapping of old
PipelineC's `include/board/pico2_ice.h`. That header swaps the PMOD0 pins of
rmii_tx_en and rmii_tx1, and puts rmii_rx1 on ICE_44.

The LAN8720 board is not a real standard PMOD, so it is inserted offset in the
PMOD connector. Only the required RMII signals are connected (VCC and GND pins
connected with extra jumper wires):

    PMOD0 a (top/inner row, pin 1-6)      PMOD0 b (bottom/outer row, pin 7-12)
      io1  rmii_clk     ICE_4  in            io1  rmii_crs_dv  ICE_3   in
      io2  rmii_rx0     ICE_2  in            io2  rmii_rx1     ICE_44  in
      io3  rmii_tx_en   ICE_45 out           io3  rmii_tx0     ICE_46  out
      io4  rmii_tx1     ICE_47 out           io4  no connect

These pins follow `pico2_ice.h`; they have not been tried on hardware.

Output port names are the ICE_XX physical pin names matching top.sv and
ice40.pcf. The design uses the wires below instead of the pins:

  rmii_tx, rmii_tx_en  to the pins through one register each
  rmii_rx, rmii_crs_dv from the pins through one register each
                       (rmii_rx is {rmii_rx1, rmii_rx0})

and the clock `rmii_clk`, which comes directly from the PHY on ICE_4 with no
register. The wires are on that clock: this module's @MAIN runs on it.
"""

from pypeline import *

RMII_CLK_MHZ = 50.0

# The 50 MHz RMII reference clock, on the pin ICE_4. A design needs a @MAIN on
# this clock, with @MAIN(rmii_pmod0.rmii_clk).
rmii_clk = make_clock(RMII_CLK_MHZ)
ICE_4: Input[uint1_t] = rmii_clk

# Wires the design uses, named as in the C code
rmii_tx: Wire[uint2_t]  # Output
rmii_tx_en: Wire[uint1_t]  # Output
rmii_rx: Wire[uint2_t]  # Input
rmii_crs_dv: Wire[uint1_t]  # Input

ICE_2: Input[uint1_t]  # rmii_rx0
ICE_3: Input[uint1_t]  # rmii_crs_dv
ICE_44: Input[uint1_t]  # rmii_rx1
ICE_46: Output[uint1_t]  # rmii_tx0
ICE_45: Output[uint1_t]  # rmii_tx_en
ICE_47: Output[uint1_t]  # rmii_tx1


# Connect individual top level bits to wires
@MAIN(rmii_clk)
def rmii_connect():
    # No reg on the clock signal

    rmii_tx_reg: Reg[uint2_t]
    ICE_46 = rmii_tx_reg[0]
    ICE_47 = rmii_tx_reg[1]
    rmii_tx_reg = rmii_tx

    rmii_tx_en_reg: Reg[uint1_t]
    ICE_45 = rmii_tx_en_reg
    rmii_tx_en_reg = rmii_tx_en

    rmii_rx_reg: Reg[uint2_t]
    rmii_rx = rmii_rx_reg
    rmii_rx_reg = concat(ICE_44, ICE_2)

    rmii_crs_dv_reg: Reg[uint1_t]
    rmii_crs_dv = rmii_crs_dv_reg
    rmii_crs_dv_reg = ICE_3
