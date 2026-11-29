# pyright: reportInvalidTypeForm=none
"""pico-ice I2S PMOD (Digilent Pmod I2S2) on PMOD1. Pin mapping and register
placement from old PipelineC's `include/i2s/i2s_regs.c` and the PMOD1 defines
of `examples/pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c`.

The PMOD carries two I2S codecs, so there is one set of signals each way:

    PMOD1 a  o1  tx_mclk  ICE_43     PMOD1 b  o1  rx_mclk  ICE_42
             o2  tx_lrck  ICE_38              o2  rx_lrck  ICE_36
             o3  tx_sclk  ICE_34              o3  rx_sclk  ICE_32
             o4  tx_data  ICE_31              i4  rx_data  ICE_28

Output port names are the ICE_XX physical pin names matching top.sv and
ice40.pcf. The design uses the wires below instead of the pins:

  i2s_tx_mclk, i2s_rx_mclk  to the pins directly, no register
  i2s_tx_lrck, i2s_tx_sclk, i2s_tx_data, i2s_rx_lrck, i2s_rx_sclk
                            to the pins through one register each
  i2s_rx_data               from the pin through one register

The wires have no clock of their own: this module's bare @MAIN takes the clock
of the @MAIN that uses them.

ICE_28 is a pico-ice PMOD pin that is also an input. The pico2-ice has the
same PMOD1 pins, which this module has not been checked against (the old
`include/board/pico2_ice.h` does not declare an input on PMOD1b).
"""

from pypeline import *

# Wires the design uses, named as in the C code
i2s_tx_mclk: Wire[uint1_t]
i2s_tx_lrck: Wire[uint1_t]
i2s_tx_sclk: Wire[uint1_t]
i2s_tx_data: Wire[uint1_t]
i2s_rx_mclk: Wire[uint1_t]
i2s_rx_lrck: Wire[uint1_t]
i2s_rx_sclk: Wire[uint1_t]
i2s_rx_data: Wire[uint1_t]

# PMOD1 a
ICE_43: Output[uint1_t]  # tx_mclk
ICE_38: Output[uint1_t]  # tx_lrck
ICE_34: Output[uint1_t]  # tx_sclk
ICE_31: Output[uint1_t]  # tx_data
# PMOD1 b
ICE_42: Output[uint1_t]  # rx_mclk
ICE_36: Output[uint1_t]  # rx_lrck
ICE_32: Output[uint1_t]  # rx_sclk
ICE_28: Input[uint1_t]  # rx_data


@MAIN
def i2s_pmod1_connect():
    tx_lrck_reg: Reg[uint1_t]
    tx_sclk_reg: Reg[uint1_t]
    tx_data_reg: Reg[uint1_t]
    rx_lrck_reg: Reg[uint1_t]
    rx_sclk_reg: Reg[uint1_t]
    rx_data_reg: Reg[uint1_t]

    # No register on the master clocks
    ICE_43 = i2s_tx_mclk
    ICE_42 = i2s_rx_mclk

    ICE_38 = tx_lrck_reg
    tx_lrck_reg = i2s_tx_lrck
    ICE_34 = tx_sclk_reg
    tx_sclk_reg = i2s_tx_sclk
    ICE_31 = tx_data_reg
    tx_data_reg = i2s_tx_data
    ICE_36 = rx_lrck_reg
    rx_lrck_reg = i2s_rx_lrck
    ICE_32 = rx_sclk_reg
    rx_sclk_reg = i2s_rx_sclk

    i2s_rx_data = rx_data_reg
    rx_data_reg = ICE_28
