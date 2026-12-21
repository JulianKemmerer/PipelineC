# pyright: reportInvalidTypeForm=none
"""i2s/i2s_mac.py -- the receive half of the I2S MAC decodes sample pairs.

A hardware model of the ADC on the Digilent Pmod I2S2 (a slave of the SCLK and
LRCK the MAC makes) sends a left and a right sample, MSB first, one SCLK after
each LRCK change. The MAC has to give back the same pair, as sign extended
24 bit values: the right sample here is negative.

Native simulation, one clock. Run: pypeline_sim.py i2s_mac_rx_test.py --run 6000
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

from pypeline import (
    MAIN,
    Feedback,
    Reg,
    final,
    sim_assert,
    sim_finish,
    sim_output,
    sim_print,
    uint1_t,
    uint5_t,
    uint8_t,
    uint32_t,
)

from i2s.i2s_mac import i2s_mac, i2s_to_app_t
from i2s.i2s_samples import i2s_samples_if_t, i2s_samples_stream_t

L_SAMPLE = 0x123456
R_SAMPLE = 0xA5C3F1  # negative as an int24
L_BITS = [(L_SAMPLE >> i) & 1 for i in range(24)]
R_BITS = [(R_SAMPLE >> i) & 1 for i in range(24)]
R_SIGNED = R_SAMPLE - (1 << 24)
PAIRS_TO_CHECK = 3

# Pairs the MAC has given back, counted in this process
PAIRS_SEEN = []


@sim_output
def count_pair(valid):
    if valid:
        PAIRS_SEEN.append(1)


@final
def check_pairs_seen():
    # Without this a MAC that never outputs a pair would run out the cycles and pass
    assert len(PAIRS_SEEN) >= PAIRS_TO_CHECK, f"only {len(PAIRS_SEEN)} sample pairs"


@MAIN
def i2s_mac_rx_test():
    cycles: Reg[uint32_t]
    # ADC model state: reacts to the SCLK/LRCK signal edges the MAC produced
    last_sclk: Reg[uint1_t]
    last_lr: Reg[uint1_t]
    adc_data: Reg[uint1_t]
    started: Reg[uint1_t]
    idx: Reg[uint5_t]
    cur_is_right: Reg[uint1_t]
    got: Reg[uint8_t]
    sclk_w: Feedback[uint1_t]
    lr_w: Feedback[uint1_t]

    l_bits: uint1_t[24] = L_BITS
    r_bits: uint1_t[24] = R_BITS

    # reset_n is an ordinary signal: held low for the first cycles
    reset_n: uint1_t = cycles > 3
    tx_in: i2s_samples_stream_t
    mac = i2s_mac(
        reset_n,
        i2s_samples_if_t.fb_t(ready=1),
        i2s_samples_if_t.fwd_t(tx_in),
        i2s_to_app_t(rx_data=adc_data),
    )
    sclk_w = mac.to_i2s.rx_sclk
    lr_w = mac.to_i2s.rx_lrck

    fall: uint1_t = last_sclk & ~sclk_w
    if fall:
        adc_data = 0
        if lr_w != last_lr:
            # LRCK changed: the MSB comes out on the NEXT falling edge
            started = 1
            idx = 23
            cur_is_right = lr_w
        elif started:
            if cur_is_right:
                adc_data = r_bits[idx]
            else:
                adc_data = l_bits[idx]
            if idx == 0:
                started = 0
            else:
                idx = idx - 1
    last_sclk = sclk_w
    last_lr = lr_w
    cycles += 1

    samples = mac.rx_samples_if.stream
    count_pair(samples.valid)
    if samples.valid:
        sim_assert(samples.data.l_data.qmn == L_SAMPLE, "left sample mismatch")
        sim_assert(samples.data.r_data.qmn == R_SIGNED, "right sample mismatch")
        sim_assert(mac.rx_overflow == 0, "overflow")
        sim_print(f"rx pair l={samples.data.l_data.qmn} r={samples.data.r_data.qmn}")
        got += 1
        if got == PAIRS_TO_CHECK:
            sim_finish()
