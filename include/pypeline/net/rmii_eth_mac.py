# pyright: reportInvalidTypeForm=none
"""Ethernet media access controller for an RMII PHY (like the LAN8720), 8 bit
AXI-Stream on the user side. Ported statement for statement from old
PipelineC's `include/net/rmii_eth_mac.h`.

The old PipelineC wiki describes its use on the pico-ice, with I2S audio, in
https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC#pico-ice-audio---ethernet

RMII moves 2 bits per 50 MHz clock cycle, least significant bits first, with
a valid (CRS_DV on receive, TX_EN on transmit): an `rmii_dibits_t` stream.
Both MACs run on that clock:

  rmii_rx_mac: finds the preamble and start of frame, then outputs the payload
      bytes (tlast marks the last one). The frame check sequence is skipped
      without being checked.
  rmii_tx_mac: sends the preamble, start of frame delimiter, the bytes it
      takes from its input stream, then the CRC32 frame check sequence. There
      is no inter-packet gap.

The tx MAC's input is a stream interface port, `axis_in_if`. It takes its
next input byte only when its `ready` is 1, and does not wait for a valid
input once a frame has started: its input stream has to keep `valid` high
from the first byte to tlast.

The CRC32 nibble table solution is from
https://www.edaboard.com/threads/crc32-implementation-in-ethernet-exact-way.120700/
and gives the same value as the usual CRC32 (zlib.crc32) of the frame bytes
from the destination MAC to the last payload byte, sent least significant
byte first.
"""

from enum import auto
from typing import NamedTuple

from pypeline import (
    PypelineEnum,
    Reg,
    concat,
    enum,
    hs_xfer,
    hw_func,
    struct,
    uint1_t,
    uint2_t,
    uint3_t,
    uint4_t,
    uint6_t,
    uint8_t,
    uint30_t,
    uint32_t,
)

from stream import make_stream_t

from net.eth_8 import axis8_if_t, axis8_t

# Two bits per clock and their valid, either way between a MAC and the PHY
rmii_dibits_t = make_stream_t(uint2_t)

# The data valid signal is deasserted two 4b nibbles (a byte) after the data of
# the frame (which includes 4 bytes of CRC), per the LAN8720 datasheet figure
# 3-3. Need delay regs long enough for CRC and the last byte before valid is
# deasserted (5 bytes total) to detect the tlast end of payload data
# appropriately.
RMII_ETH_MAC_N_INPUT_REGS = (5 * 8) // 2  # 5 bytes, 2b words


@enum
class rmii_rx_mac_state_t(PypelineEnum):
    RX_IDLE = auto()
    RX_PREAMBLE = auto()
    RX_DATA = auto()
    RX_FCS = auto()


# RX-MAC Outputs
@struct
class rmii_rx_mac_t(NamedTuple):
    rx_mac_axis_out: axis8_t
    rx_mac_error: uint1_t


@hw_func
def rmii_rx_mac(
    # RX-MAC Input
    rmii_rx: rmii_dibits_t,
) -> rmii_rx_mac_t:
    last: uint1_t = 0
    valid: uint1_t = 0
    err: uint1_t = 0
    data_in_regs: Reg[uint2_t[RMII_ETH_MAC_N_INPUT_REGS]]
    data_in_valid_regs: Reg[uint1_t[RMII_ETH_MAC_N_INPUT_REGS]]
    data_in_delayed: uint2_t = data_in_regs[RMII_ETH_MAC_N_INPUT_REGS - 1]
    data_in_valid_delayed: uint1_t = data_in_valid_regs[RMII_ETH_MAC_N_INPUT_REGS - 1]
    data_out_reg: Reg[uint8_t]
    state: Reg[rmii_rx_mac_state_t]
    bit_counter: Reg[uint3_t]
    byte_counter: Reg[uint2_t]
    fcs_reg: Reg[uint32_t]
    o: rmii_rx_mac_t

    bit_end: uint1_t = bit_counter == 6
    preamble_bits: uint1_t = data_in_valid_delayed & (data_in_delayed == 0b01)
    sfd_bits: uint1_t = data_in_valid_delayed & (data_in_delayed == 0b11)

    match state:
        case rmii_rx_mac_state_t.RX_IDLE:  # IDLE (Find Preamble)
            last = 0
            valid = 0
            data_out_reg = 0
            bit_counter = 0
            fcs_reg = 0
            if preamble_bits:  # preamble start
                err = 0  # reset error ?
                state = rmii_rx_mac_state_t.RX_PREAMBLE  # Goto Preamble
        case rmii_rx_mac_state_t.RX_PREAMBLE:  # PREAMBLE (Find SFD)
            if preamble_bits:
                state = rmii_rx_mac_state_t.RX_PREAMBLE  # Repeat Preamble
            elif sfd_bits:
                state = rmii_rx_mac_state_t.RX_DATA  # Found SFD goto DATA
            else:
                state = rmii_rx_mac_state_t.RX_IDLE  # ERROR
                err = 1
        case rmii_rx_mac_state_t.RX_DATA:  # DATA
            if data_in_valid_delayed:
                out_low6: uint6_t = data_out_reg[7:2]
                data_out_reg = concat(data_in_delayed, out_low6)
                valid = bit_end
                if bit_end:
                    bit_counter = 0
                    # Frame end
                    # If no more bits next cycle
                    # (checking not register delayed version of valid)
                    # then this was last byte this cycle
                    # Note: not checking length or FCS
                    if ~rmii_rx.valid:
                        last = 1
                        bit_counter = 0  # reset for crc
                        state = rmii_rx_mac_state_t.RX_FCS  # Goto FCS
                else:
                    bit_counter += 2
        case rmii_rx_mac_state_t.RX_FCS:
            # Just wait through CRC bytes
            # save data for debug only
            fcs_shifted: uint30_t = fcs_reg >> 2
            fcs_reg = concat(data_in_delayed, fcs_shifted)
            data_out_reg = 0
            if bit_end:
                if byte_counter == 3:
                    state = rmii_rx_mac_state_t.RX_IDLE  # Goto IDLE
                    byte_counter = 0
                else:
                    byte_counter += 1
                bit_counter = 0
            else:
                bit_counter += 2

    # Input delay registers
    for i in range(RMII_ETH_MAC_N_INPUT_REGS - 1, 0, -1):
        data_in_regs[i] = data_in_regs[i - 1]
        data_in_valid_regs[i] = data_in_valid_regs[i - 1]
    data_in_regs[0] = rmii_rx.data
    data_in_valid_regs[0] = rmii_rx.valid

    # AXIS Output
    o.rx_mac_axis_out.data.frag.data[0] = data_out_reg
    o.rx_mac_axis_out.data.eod[0] = last
    o.rx_mac_axis_out.data.frag.keep[0] = valid
    o.rx_mac_axis_out.valid = valid

    o.rx_mac_error = err
    return o


@enum
class rmii_tx_mac_state_t(PypelineEnum):
    TX_IDLE = auto()
    TX_PREAMBLE = auto()
    TX_SFD = auto()
    TX_DATA = auto()
    TX_FCS = auto()
    # TODO IPG


# AXI-S 8bit TX-MAC Outputs
@struct
class rmii_tx_mac_t(NamedTuple):
    rmii_tx: rmii_dibits_t
    axis_in_if: axis8_if_t.fb_t


# Bits of the data and CRC are sent 2 at a time
INC = 2
# 7 bytes of preamble PLUS extra 3 2b words of SFD
PREAMBLE_CTR_END = ((7 * 8) + (3 * 2)) - INC
FCS_CTR_END = (4 * 8) - INC  # 4 bytes
LAST_BITS_OF_BYTE = 6

# CRC32 nibble table
CRC_TABLE = [
    0x4DBDF21C, 0x500AE278, 0x76D3D2D4, 0x6B64C2B0,
    0x3B61B38C, 0x26D6A3E8, 0x000F9344, 0x1DB88320,
    0xA005713C, 0xBDB26158, 0x9B6B51F4, 0x86DC4190,
    0xD6D930AC, 0xCB6E20C8, 0xEDB71064, 0xF0000000,
]  # fmt: skip


@hw_func
def rmii_tx_mac(
    # AXI-S 8bit TX-MAC Input
    axis_in_if: axis8_if_t.fwd_t,
) -> rmii_tx_mac_t:
    # AXI-S TX-MAC FSM
    # Gen. full Eth Frame
    # Appends PREAMBLE + SFD
    # Appends Data
    # Appends FCS
    state: Reg[rmii_tx_mac_state_t]
    bit_counter: Reg[uint6_t]
    crc: Reg[uint32_t]  # reg for compute
    crc_shift_reg: Reg[uint32_t]  # for output onto wire
    data_reg: Reg[uint8_t]
    last_byte_reg: Reg[uint1_t]
    o: rmii_tx_mac_t
    preamble_ctr_end: uint1_t = bit_counter == PREAMBLE_CTR_END
    fcs_ctr_end: uint1_t = bit_counter == FCS_CTR_END
    last_bits_of_byte: uint1_t = bit_counter == LAST_BITS_OF_BYTE

    o.rmii_tx.data = 0
    o.rmii_tx.valid = 0
    o.axis_in_if.ready = 0
    reset_crc: uint1_t = 0
    match state:
        case rmii_tx_mac_state_t.TX_IDLE:  # IDLE
            reset_crc = 1
            if axis_in_if.stream.valid:
                state = rmii_tx_mac_state_t.TX_PREAMBLE  # Send preamble if ready
        case rmii_tx_mac_state_t.TX_PREAMBLE:  # PREAMBLE
            o.rmii_tx.data = 0b01
            o.rmii_tx.valid = 1
            if preamble_ctr_end:
                state = rmii_tx_mac_state_t.TX_SFD  # Goto SFD
                bit_counter = 0
            else:
                bit_counter += INC
        case rmii_tx_mac_state_t.TX_SFD:  # SFD
            o.rmii_tx.valid = 1
            o.rmii_tx.data = 0b11
            state = rmii_tx_mac_state_t.TX_DATA  # Goto DATA
            # Take input data this cycle to serialize next cycle
            data_reg = axis_in_if.stream.data.frag.data[0]
            last_byte_reg = axis_in_if.stream.data.eod[0]
            o.axis_in_if.ready = 1
            bit_counter = 0
        case rmii_tx_mac_state_t.TX_DATA:  # DATA
            # Output bottom two bits of data reg
            o.rmii_tx.data = data_reg[1:0]
            o.rmii_tx.valid = 1
            # Update crc shift reg
            crc_shift_reg = crc
            # Last two bits of data byte?
            last_bits_of_last_byte: uint1_t = last_bits_of_byte & last_byte_reg
            if last_bits_of_byte:
                if last_bits_of_last_byte:
                    bit_counter = 0
                    state = rmii_tx_mac_state_t.TX_FCS  # Goto FCS
                else:
                    # Next byte coming
                    # Take input data this cycle to serialize next
                    data_reg = axis_in_if.stream.data.frag.data[0]
                    last_byte_reg = axis_in_if.stream.data.eod[0]
                    o.axis_in_if.ready = 1
                    bit_counter = 0
            else:
                # Next two bits of byte
                bit_counter += INC
                data_reg = data_reg >> 2
        case rmii_tx_mac_state_t.TX_FCS:  # FCS
            # Output bottom two bits of 32b CRC data
            o.rmii_tx.data = crc_shift_reg[1:0]
            o.rmii_tx.valid = 1
            # Last two bits of CRC bytes?
            if fcs_ctr_end:
                state = rmii_tx_mac_state_t.TX_IDLE  # Goto IDLE
                bit_counter = 0
            else:
                # Next two bits of word
                bit_counter += INC
                crc_shift_reg = crc_shift_reg >> 2

    # Compute CRC as axis in data is registered (SFD and DATA states)
    # (with extra regs to help meet tight timing)
    axis_in_data_reg: Reg[uint8_t]
    axis_in_data_reg_valid: Reg[uint1_t]
    data_n: uint8_t = axis_in_data_reg
    crc_table: uint32_t[16] = CRC_TABLE
    if axis_in_data_reg_valid:  # For each input data byte
        # Low nibble first, then the high nibble
        crc_lo: uint32_t = crc ^ data_n
        crc_lo_index: uint4_t = crc_lo[3:0]
        crc = (crc >> 4) ^ crc_table[crc_lo_index]
        crc_hi: uint32_t = crc ^ (data_n >> 4)
        crc_hi_index: uint4_t = crc_hi[3:0]
        crc = (crc >> 4) ^ crc_table[crc_hi_index]
    if reset_crc:
        crc = 0
    axis_in_data_reg = axis_in_if.stream.data.frag.data[0]
    axis_in_data_reg_valid = hs_xfer(axis_in_if, o.axis_in_if)

    return o
