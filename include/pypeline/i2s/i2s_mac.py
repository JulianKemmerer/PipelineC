# pyright: reportInvalidTypeForm=none
"""I2S MAC: send and receive I2S stereo samples as streams. Ported
statement for statement from old PipelineC's `include/i2s/i2s_mac.c`, except
the sample ports: each is a stream interface port (`i2s_samples_if_t`), where
the C passes a stream one way and its ready the other.

Old PipelineC's wiki page on I2S audio:
https://github.com/JulianKemmerer/PipelineC/wiki/Example:-I2S-Audio

Quick start of the Digilent Pmod I2S2 (it runs as a slave of the signals
generated here), from
https://reference.digilentinc.com/pmod/pmodi2s2/reference-manual :
  1. A master clock (MCLK) at a frequency of approximately 22.579 MHz.
  2. A serial clock (SCLK), which fully toggles once per 8 MCLK periods.
  3. A Left/Right Word Select signal, which fully toggles once per 64 SCLK
     periods.

This configuration does not exactly match the I2S spec, which allows back to
back sample data. As in the Digilent docs, sample data is padded with trailing
zeros for several cycles before the next channel's sample begins.

`reset_n` is an ordinary signal here, as in the C code: while it is 0 the
state machines are held in their start state. Nothing about it uses
Pypeline's reset feature.
"""

from enum import auto
from typing import NamedTuple

from pypeline import (
    PypelineEnum,
    Reg,
    array_to_uint_le,
    enum,
    hw_func,
    int24_t,
    struct,
    uint1_t,
    uint3_t,
    uint5_t,
    uint6_t,
    uint24_t,
    uint_to_array_le,
)

from i2s.i2s_samples import (
    SAMPLE_BITWIDTH,
    i2s_samples_if_t,
    i2s_samples_stream_t,
    q0_23_t,
)

# Master clock rate that makes the 44.1 kHz sample rate
I2S_MCLK_MHZ = 22.579
SCLK_PERIOD_MCLKS = 8
LR_PERIOD_SCLKS = 64
LEFT = 0
RIGHT = 1


# Both RX and TX are dealing with the I2S protocol
@enum
class i2s_state_t(PypelineEnum):
    RL_WAIT = auto()  # Sync up to the R->L I2S start of frame, left sample data
    LR_WAIT = auto()  # Sync up to the L->R start of right sample data
    SAMPLE = auto()  # Bits for a sample


# I2S signals to/from the PMOD
@struct
class i2s_to_app_t(NamedTuple):
    rx_data: uint1_t


@struct
class app_to_i2s_t(NamedTuple):
    tx_lrck: uint1_t
    tx_sclk: uint1_t
    tx_data: uint1_t
    rx_lrck: uint1_t
    rx_sclk: uint1_t


# Logic to receive I2S stereo samples
@struct
class i2s_rx_t(NamedTuple):
    samples_if: i2s_samples_if_t.fwd_t
    overflow: uint1_t


@hw_func
def i2s_rx(
    data: uint1_t,
    lr: uint1_t,
    sclk_rising_edge: uint1_t,
    samples_if: i2s_samples_if_t.fb_t,
    reset_n: uint1_t,
) -> i2s_rx_t:
    # Registers
    state: Reg[i2s_state_t]
    last_lr: Reg[uint1_t]
    curr_sample_bits: Reg[uint1_t[SAMPLE_BITWIDTH]]
    curr_sample_bit_count: Reg[uint5_t]
    output_reg: Reg[i2s_samples_stream_t]
    l_sample_valid: Reg[uint1_t]
    r_sample_valid: Reg[uint1_t]

    # Output signal
    rv: i2s_rx_t
    # Defaults
    rv.samples_if.stream = output_reg  # Output reg directly drives return value
    rv.overflow = 0  # Not overflowing
    # Output reg cleared if was ready for samples
    if samples_if.ready:
        output_reg.valid = 0

    # FSM Logic:

    # Everything occuring relative to sclk rising edges
    if sclk_rising_edge:
        # Waiting for R->L transition start of I2S frame, left sample data
        match state:
            case i2s_state_t.RL_WAIT:
                if (last_lr == RIGHT) & (lr == LEFT):
                    # Next SCLK rising edge starts sample bits
                    state = i2s_state_t.SAMPLE
            # Waiting for L->R transition start of right sample data
            case i2s_state_t.LR_WAIT:
                if (last_lr == LEFT) & (lr == RIGHT):
                    # Next SCLK rising edge starts sample bits
                    state = i2s_state_t.SAMPLE
            # Sampling data bit
            case i2s_state_t.SAMPLE:
                # Data is MSB first, put data into bottom/lsb such that
                # after N bits the first bit is in correct positon at MSB
                for i in range(SAMPLE_BITWIDTH - 1, 0, -1):
                    curr_sample_bits[i] = curr_sample_bits[i - 1]
                curr_sample_bits[0] = data

                # Was this the last bit?
                if curr_sample_bit_count == (SAMPLE_BITWIDTH - 1):
                    # Form the current full sample
                    curr_sample: q0_23_t
                    curr_sample.qmn = int24_t(array_to_uint_le(curr_sample_bits))
                    curr_sample_bit_count = 0  # Reset count
                    # Overflow if there is sample still in the output buffer
                    rv.overflow = output_reg.valid

                    # Were these bits L or R data?
                    # Last LR since last bit LR switched at falling edge for next channel potentially
                    if last_lr == LEFT:
                        output_reg.data.l_data = curr_sample
                        l_sample_valid = 1
                        # Right sample next
                        state = i2s_state_t.LR_WAIT
                    else:
                        output_reg.data.r_data = curr_sample
                        r_sample_valid = 1
                        # Left sample next
                        state = i2s_state_t.RL_WAIT

                    # Enough to output stream data of both LR samples?
                    if l_sample_valid & r_sample_valid:
                        output_reg.valid = 1
                        # Clear individual LR valid for next time
                        l_sample_valid = 0
                        r_sample_valid = 0
                else:
                    # More bits coming
                    curr_sample_bit_count += 1

        # Remember lr value for next iter
        last_lr = lr

    # Resets
    if reset_n == 0:
        state = i2s_state_t.RL_WAIT
        last_lr = lr
        curr_sample_bit_count = 0
        l_sample_valid = 0
        r_sample_valid = 0

    return rv


# Logic to transmit I2S samples
@struct
class i2s_tx_t(NamedTuple):
    samples_if: i2s_samples_if_t.fb_t
    data: uint1_t


@hw_func
def i2s_tx(
    samples_if: i2s_samples_if_t.fwd_t,
    lr: uint1_t,
    sclk_falling_edge: uint1_t,
    reset_n: uint1_t,
) -> i2s_tx_t:
    # Registers
    state: Reg[i2s_state_t]
    last_lr: Reg[uint1_t]
    curr_sample_bits: Reg[uint1_t[SAMPLE_BITWIDTH]]
    curr_sample_bit_count: Reg[uint5_t]
    input_reg: Reg[i2s_samples_stream_t]
    l_sample_done: Reg[uint1_t]
    r_sample_done: Reg[uint1_t]
    output_data_reg: Reg[uint1_t]

    # Defaults
    rv: i2s_tx_t
    rv.data = output_data_reg
    rv.samples_if.ready = ~input_reg.valid  # Ready for new samples if have none

    # FSM Logic:

    # Everything occuring relative to sclk falling edges
    if sclk_falling_edge:
        # Waiting for R->L transition start of I2S frame, left sample data
        match state:
            case i2s_state_t.RL_WAIT:
                output_data_reg = 0  # No out data until next sample
                if (last_lr == RIGHT) & (lr == LEFT):
                    # Must have valid sample to start I2S frame
                    if input_reg.valid:
                        # Next SCLK falling edge starts sample bits
                        state = i2s_state_t.SAMPLE
                        # Make sure output reg has left data
                        curr_sample_bits = uint_to_array_le(
                            uint24_t(input_reg.data.l_data.qmn), 1
                        )
                        # Data is MSB first, output bit from top of array
                        output_data_reg = curr_sample_bits[SAMPLE_BITWIDTH - 1]
            # Waiting for L->R transition start of right sample data
            case i2s_state_t.LR_WAIT:
                output_data_reg = 0  # No out data until next sample
                if (last_lr == LEFT) & (lr == RIGHT):
                    # Input samples assumed valid at this point, now done with them, reset
                    input_reg.valid = 0
                    # Next SCLK falling edge starts sample bits
                    state = i2s_state_t.SAMPLE
                    # Make sure output reg has right data
                    curr_sample_bits = uint_to_array_le(
                        uint24_t(input_reg.data.r_data.qmn), 1
                    )
                    # Data is MSB first, output bit from top of array
                    output_data_reg = curr_sample_bits[SAMPLE_BITWIDTH - 1]
            # Transmitting sample data bits
            case i2s_state_t.SAMPLE:
                # Current bit is output is from reg above
                # Then shift bits up and out for next bit in MSB
                for i in range(SAMPLE_BITWIDTH - 1, 0, -1):
                    curr_sample_bits[i] = curr_sample_bits[i - 1]
                # Next data output bit from top of array
                output_data_reg = curr_sample_bits[SAMPLE_BITWIDTH - 1]

                # Was this the last bit?
                if curr_sample_bit_count == (SAMPLE_BITWIDTH - 1):
                    curr_sample_bit_count = 0  # Reset count
                    # Were these bits L or R data?
                    # Last LR since last bit LR switched at falling edge for next channel potentially
                    if last_lr == LEFT:
                        l_sample_done = 1
                        # Right sample next
                        state = i2s_state_t.LR_WAIT
                    else:
                        r_sample_done = 1
                        # Left sample next
                        state = i2s_state_t.RL_WAIT

                    # Done outputting both LR samples?
                    if l_sample_done & r_sample_done:
                        # Clear individual LR done for next time
                        l_sample_done = 0
                        r_sample_done = 0
                else:
                    # More bits coming
                    curr_sample_bit_count += 1

        # Remember lr value for next iter
        last_lr = lr

    # Data into input reg when ready
    if rv.samples_if.ready:
        input_reg = samples_if.stream

    # Resets
    if reset_n == 0:
        state = i2s_state_t.RL_WAIT
        last_lr = lr
        curr_sample_bit_count = 0
        input_reg.valid = 0
        l_sample_done = 0
        r_sample_done = 0
        output_data_reg = 0

    return rv


# The sample ports and the I2S signals (the C returns i2s_rx_t and i2s_tx_t
# whole, whose tx data is also to_i2s.tx_data)
@struct
class i2s_mac_t(NamedTuple):
    rx_samples_if: i2s_samples_if_t.fwd_t
    rx_overflow: uint1_t
    tx_samples_if: i2s_samples_if_t.fb_t
    to_i2s: app_to_i2s_t


@hw_func
def i2s_mac(
    reset_n: uint1_t,
    rx_samples_if: i2s_samples_if_t.fb_t,
    tx_samples_if: i2s_samples_if_t.fwd_t,
    from_i2s: i2s_to_app_t,
) -> i2s_mac_t:
    # Registers to produce clocking common to RX and TX
    sclk_counter: Reg[uint3_t]
    sclk: Reg[uint1_t]
    lr_counter: Reg[uint6_t]
    lr: Reg[uint1_t]

    # Output signals
    rv: i2s_mac_t

    # Outputs clks from registers
    rv.to_i2s.tx_sclk = sclk
    rv.to_i2s.rx_sclk = sclk
    rv.to_i2s.tx_lrck = lr
    rv.to_i2s.rx_lrck = lr

    # SCLK toggling at half period count on MCLK rising edge
    sclk_half_toggle: uint1_t = sclk_counter == ((SCLK_PERIOD_MCLKS // 2) - 1)
    sclk_rising_edge: uint1_t = sclk_half_toggle & (sclk == 0)
    sclk_falling_edge: uint1_t = sclk_half_toggle & (sclk == 1)

    # Receive I2S samples
    rx = i2s_rx(from_i2s.rx_data, lr, sclk_rising_edge, rx_samples_if, reset_n)
    rv.rx_samples_if = rx.samples_if
    rv.rx_overflow = rx.overflow

    # Transmit I2S samples
    tx = i2s_tx(tx_samples_if, lr, sclk_falling_edge, reset_n)
    rv.to_i2s.tx_data = tx.data
    rv.tx_samples_if = tx.samples_if

    # Drive I2S clocking derived from current MCLK domain
    if sclk_half_toggle:
        # Do toggle and reset counter
        sclk = ~sclk
        sclk_counter = 0
    else:
        # No toggle yet, keep counting
        sclk_counter += 1

    # LR counting SCLK falling edges
    if sclk_falling_edge:
        # LR toggle at half period count
        if lr_counter == ((LR_PERIOD_SCLKS // 2) - 1):
            # Do toggle and reset counter
            lr = ~lr
            lr_counter = 0
        else:
            # No toggle yet, keep counting
            lr_counter += 1

    # Resets
    if reset_n == 0:
        sclk_counter = 0
        sclk = 0
        lr_counter = 0
        lr = 0

    return rv
