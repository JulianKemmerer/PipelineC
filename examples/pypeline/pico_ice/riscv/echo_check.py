#!/usr/bin/env python3
"""Check the pico-ice echo_loop build over the board's USB serial port.

Sends `Hello World` and a newline and expects them back with the letter case
swapped, `hELLO wORLD`, as examples/pypeline/riscv/console/software/echo_loop.c
does. The pico-ice's RP2040 bridges its second USB serial interface ("iCE40 UART")
to the FPGA's UART pins at 115200 baud. On Linux, with no other USB serial devices
plugged in, that is /dev/ttyACM1 (the first, /dev/ttyACM0, carries the RP2040's own log).
`ls /dev/serial/by-id/` shows both. Needs pyserial (`pip3 install pyserial`).

    python3 echo_check.py [/dev/ttyACM1]

Exits 0 when the reply matches, 1 otherwise.
"""

import argparse
import sys

try:
    import serial
except ImportError:
    sys.exit("echo_check.py needs pyserial: pip3 install pyserial")

SENT = b"Hello World\n"
EXPECTED = SENT.swapcase()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "port", nargs="?", default="/dev/ttyACM1", help="the iCE40 UART's serial port"
    )
    parser.add_argument(
        "--timeout", type=float, default=2.0, help="seconds to wait for the reply"
    )
    args = parser.parse_args()
    with serial.Serial(args.port, baudrate=115200, timeout=args.timeout) as port:
        port.reset_input_buffer()
        port.write(SENT)
        port.flush()
        received = port.read(len(EXPECTED))
    print(f"sent     {SENT!r}")
    print(f"received {received!r}")
    if received != EXPECTED:
        print(f"FAIL: expected {EXPECTED!r}")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
