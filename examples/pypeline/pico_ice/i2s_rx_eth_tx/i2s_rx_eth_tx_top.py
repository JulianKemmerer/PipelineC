# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""pico-ice / pico2-ice: I2S receive, Ethernet transmit. Digilent Pmod I2S2 audio
samples are sent as ethernet frames, one frame per stereo sample pair.

The Pypeline version of old PipelineC's
`examples/pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c`
(https://github.com/JulianKemmerer/PipelineC/blob/master/examples/pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c),
converted function by function, so it reads next to the C. The old design and
its receiving side are described in the PipelineC wiki:
  - pico-ice audio to Ethernet, in StreamSoC:
    https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC#pico-ice-audio---ethernet
  - I2S audio: https://github.com/JulianKemmerer/PipelineC/wiki/Example:-I2S-Audio
  - Ethernet: https://github.com/JulianKemmerer/PipelineC/wiki/Example:-Ethernet
The device that decodes these frames is old PipelineC's
`examples/stream_soc/eth_to_i2s/hardware/device.c`.

Build with the Makefile next to this directory's parent, see README.md:

    make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 \\
        NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py"

Each frame carries an `i2s_sample_in_mem_t`, 8 bytes: the left then the right
sample as little endian int32. Another device decodes the frames, so those
bytes cannot change, see `i2s/i2s_32b.py`.

Data flow, with the clock of each part:

  I2S PMOD -> i2s_main -> type_to_axis -> i2s_rx_to_eth_tx_fifo -> eth_tx_main
      (pll_clk, the I2S master clock rate)  ...  -> eth_tx_mac_fifo
      -> rmii_tx_mac_instance -> RMII PHY on PMOD0 (rmii_clk, 50 MHz)

The I2S master clock rate is the PLL output clock: `PLL_CLK_MHZ` has to be
`I2S_MCLK_MHZ` for the Pmod I2S2's 44.1 kHz sample rate.
"""

from pypeline import *

from axi.type_axis import make_type_to_axis
from stream.skid_buffer import make_skid_buffer

from i2s.i2s_32b import i2s_sample_in_mem_t, i2s_samples_in_mem
from i2s.i2s_mac import I2S_MCLK_MHZ, i2s_mac, i2s_to_app_t
from i2s.i2s_samples import i2s_samples_if_t, i2s_samples_stream_t
from net.eth_8 import axis8_data_t, axis8_if_t, axis8_t, eth8_frame_if_t, eth_8_tx
from net.rmii_eth_mac import rmii_dibits_t, rmii_rx_mac, rmii_tx_mac

# I2S PMOD on PMOD1 and the RGB LED
import board.pico_ice.i2s_pmod1 as i2s_pins
import board.pico_ice.rgb_led as led_pins

PART("ICE40UP5K-SG48")  # iCE40 UltraPlus 5K, on both the pico-ice and pico2-ice

# The board's PMOD0 pins for the RMII PHY, as old PipelineC's BOARD=PICO and
# BOARD=PICO2 (make BOARD=PICO2). Only the module that is imported is built.
BOARD = param("BOARD", "PICO", choices=("PICO", "PICO2"), help="pico-ice or pico2-ice")
if BOARD == "PICO2":
    import board.pico2_ice.rmii_pmod0 as rmii_pins
else:
    import board.pico_ice.rmii_pmod0 as rmii_pins

# PLL output rate. The Makefile passes the rate it asks icepll for as
# -D PLL_CLK_MHZ=..., and param() reads it.
PLL_CLK_MHZ = param(
    "PLL_CLK_MHZ", I2S_MCLK_MHZ, help="PLL output clock rate in MHz: I2S master clock"
)
# Plain Python check at elaboration time: the PLL has to make the I2S master clock
if PLL_CLK_MHZ != I2S_MCLK_MHZ:
    raise ValueError(
        f"The Pmod I2S2 needs a {I2S_MCLK_MHZ} MHz master clock, "
        f"build with make PLL_CLK_MHZ={I2S_MCLK_MHZ} "
        f"(pypelinec -D PLL_CLK_MHZ={I2S_MCLK_MHZ})"
    )

# Clock input from the PLL in top.sv. make_clock() gives the port a fixed name
# to match the wrapper, instead of a rate-derived name like clk_22p579.
pll_clk: Input[uint1_t] = make_clock(PLL_CLK_MHZ)
# PLL 'locked' signal, used as the I2S MAC's reset_n (an ordinary signal)
pll_locked: Input[uint1_t]
# The 50 MHz RMII clock, from the PHY
rmii_clk = rmii_pins.rmii_clk

# MAC address info we want the fpga to have (shared with software, as old
# PipelineC's examples/net/fpga_mac.h). Network, big endian, byte order:
# MAC0 is most significant byte, MAC5 is least significant byte "0:1:2:3:4:5"
FPGA_MAC_BYTES = (0xA0, 0xB1, 0xC2, 0xD3, 0xE4, 0xF5)
FPGA_MAC = int.from_bytes(bytes(FPGA_MAC_BYTES), "big")

# Function for converting 32b aligned I2S samples to 8b AXIS
i2s_to_8b_axis = make_type_to_axis(i2s_sample_in_mem_t, 1)

# Global FIFO for moving samples (as 8b AXIS) from i2s receive to eth transmit
i2s_rx_to_eth_tx_fifo: Fifo[axis8_data_t] = global_sync_fifo(4)

# Ethernet media access controller configured to use RMII wires and 8b AXIS
# with clock crossing fifos (with skid buffers), as old PipelineC's
# include/net/rmii_eth_mac.c with RMII_ETH_MAC_RX_SKID_IN_FIFO_DEPTH and
# RMII_ETH_MAC_TX_SKID_OUT_FIFO_DEPTH 4.
# Skid buffer in path from RX MAC OUT -> RX FIFO WR IN
rmii_eth_mac_rx_fifo: Fifo[axis8_data_t] = global_sync_fifo(4)
rmii_eth_mac_rx_skid_in = make_skid_buffer(axis8_if_t)
# Skid buffer in path from TX FIFO RD OUT -> TX MAC IN
rmii_eth_mac_tx_fifo: Fifo[axis8_data_t] = global_async_fifo(4)
rmii_eth_mac_tx_skid_out = make_skid_buffer(axis8_if_t)

# Globally visible outputs of the RX MAC
eth_rx_mac_axis_out: Wire[axis8_t]
eth_rx_mac_error: Wire[uint1_t]
# Globally visible input port of the TX MAC: the stream in, its ready back
eth_tx_mac_axis_in_if: Wire[axis8_if_t]


# I2S MAC Loopback
@MAIN(pll_clk)
def i2s_main():
    # Send and receive i2s sample streams via I2S MAC

    # Read I2S PMOD inputs
    from_i2s = i2s_to_app_t(rx_data=i2s_pins.i2s_rx_data)

    # Instance of I2S MAC
    i2s_reset_n: uint1_t = pll_locked  # Needed?
    #  RX Data+Valid,Ready handshake
    mac_rx_samples_ready: Feedback[uint1_t]
    #  TX Ready,Data+Valid handshake
    mac_tx_samples: i2s_samples_stream_t  # NO TX FOR NOW
    mac = i2s_mac(
        i2s_reset_n,
        i2s_samples_if_t.fb_t(mac_rx_samples_ready),
        i2s_samples_if_t.fwd_t(mac_tx_samples),
        from_i2s,
    )

    # Write I2S PMOD outputs
    i2s_pins.i2s_tx_mclk = pll_clk  # i2s_mclk
    i2s_pins.i2s_tx_lrck = mac.to_i2s.tx_lrck
    i2s_pins.i2s_tx_sclk = mac.to_i2s.tx_sclk
    i2s_pins.i2s_tx_data = mac.to_i2s.tx_data
    i2s_pins.i2s_rx_mclk = pll_clk  # i2s_mclk
    i2s_pins.i2s_rx_lrck = mac.to_i2s.rx_lrck
    i2s_pins.i2s_rx_sclk = mac.to_i2s.rx_sclk

    # Convert to 32b aligned data type
    sample_in_mem: i2s_sample_in_mem_t = i2s_samples_in_mem(
        mac.rx_samples_if.stream.data
    )

    # Convert to 8b AXIS, connected to FIFO
    in_stream: i2s_to_8b_axis.in_if_t.stream_t
    in_stream.data.frag = sample_in_mem
    in_stream.valid = mac.rx_samples_if.stream.valid
    to_axis = i2s_to_8b_axis(
        i2s_to_8b_axis.in_if_t.fwd_t(in_stream),
        i2s_to_8b_axis.axis_fb_t(i2s_rx_to_eth_tx_fifo.wr.ready),
    )
    mac_rx_samples_ready = to_axis.stream_in_if.ready  # FEEDBACK
    i2s_rx_to_eth_tx_fifo.wr.stream = to_axis.axis_out_if.stream


# Structured as separate RX and TX MAINs
# since typical to have different clocks for RX and TX
# (only one clock in this example though, could write as one MAIN)

# NO ETH RX FOR NOW
# @MAIN(pll_clk)
# def eth_rx_main(): ...


@MAIN(pll_clk)
def eth_tx_main():
    # Wire up the ETH frame to send
    frame: eth8_frame_if_t.stream_t
    # Header hard coded
    frame.data.header.dst_mac = FPGA_MAC  # To other FPGA
    frame.data.header.src_mac = 0  # Source not important
    frame.data.header.ethertype = 0xFFFF
    # Payload is the i2s rx data from FIFO
    frame.data.payload = i2s_rx_to_eth_tx_fifo.rd.stream.data
    frame.valid = i2s_rx_to_eth_tx_fifo.rd.stream.valid

    # The tx 'building' module, connected to TX MAC
    eth_tx = eth_8_tx(
        eth8_frame_if_t.fwd_t(frame), axis8_if_t.fb_t(eth_tx_mac_axis_in_if.ready)
    )
    i2s_rx_to_eth_tx_fifo.rd.ready = eth_tx.frame_if.ready
    eth_tx_mac_axis_in_if.stream = eth_tx.mac_axis_if.stream


# Globals to TX FIFO write input. A bare @MAIN, on the clock of eth_tx_main
# through the wires.
@MAIN
def rmii_tx_mac_fifo_connect():
    rmii_eth_mac_tx_fifo.wr.stream = eth_tx_mac_axis_in_if.stream
    eth_tx_mac_axis_in_if.ready = rmii_eth_mac_tx_fifo.wr.ready


# Instance of rmii_tx_mac connected to the wires
@MAIN(rmii_clk)
def rmii_tx_mac_instance():
    # FIFO read output, through a skid buffer, into MAC
    mac_input_ready: Feedback[uint1_t]
    skid = rmii_eth_mac_tx_skid_out(
        rmii_eth_mac_tx_skid_out.fwd_t(rmii_eth_mac_tx_fifo.rd.stream),
        rmii_eth_mac_tx_skid_out.fb_t(mac_input_ready),
    )
    rmii_eth_mac_tx_fifo.rd.ready = skid.stream_in_if.ready
    mac_out = rmii_tx_mac(skid.stream_out_if)
    mac_input_ready = mac_out.axis_in_if.ready
    rmii_pins.rmii_tx = mac_out.rmii_tx.data
    rmii_pins.rmii_tx_en = mac_out.rmii_tx.valid


# Instance of rmii_rx_mac connected to the wires
@MAIN(rmii_clk)
def rmii_rx_mac_instance():
    mac_out = rmii_rx_mac(rmii_dibits_t(rmii_pins.rmii_rx, rmii_pins.rmii_crs_dv))
    # MAC output connects, through a skid buffer, into FIFO write
    skid = rmii_eth_mac_rx_skid_in(
        rmii_eth_mac_rx_skid_in.fwd_t(mac_out.rx_mac_axis_out),
        rmii_eth_mac_rx_skid_in.fb_t(rmii_eth_mac_rx_fifo.wr.ready),
    )
    rmii_eth_mac_rx_fifo.wr.stream = skid.stream_out_if.stream
    eth_rx_mac_error = mac_out.rx_mac_error


@MAIN(rmii_clk)
def rmii_rx_mac_fifo_connect():
    # FIFO read output connects to globals
    eth_rx_mac_axis_out = rmii_eth_mac_rx_fifo.rd.stream
    rmii_eth_mac_rx_fifo.rd.ready = 1  # No flow control, overflows


# Santy check RMII clock is working with blinking LED
@MAIN(rmii_clk)
def blinky_main():
    counter: Reg[uint25_t]
    led_pins.led_r = 1
    led_pins.led_g = 1
    led_pins.led_b = counter[24]
    counter += 1
