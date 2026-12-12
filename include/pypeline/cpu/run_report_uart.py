# pyright: reportInvalidTypeForm=none
"""The run report as a line on a UART, as used by the pico-ice board top.

`make_report_uart(clks_per_bit, repeat_cycles)` builds a hardware function
from the run report to a UART TX bit. After the first halt it sends

    exit=XXXXXXXX cycles=XXXXXXXX sig=XXXXXXXX pc=XXXXXXXX retired=XXXXXXXX

with CR LF, the text of the report's sim_print line, then sends it again
every `repeat_cycles` cycles, so a terminal opened after programming still
sees it. Before the halt it sends nothing, and the line idles high.

`report_char` is the formatter: a character index walks a fixed template
(LINE_CODES), whose entries are constant characters or hex digits of the
report's values, the most significant digit first.
"""

from pypeline import *

from stream import make_stream_interface
from uart.uart_mac import make_uart_tx_mac
from cpu.run_report import run_report_t

# The line's labels and the report fields they show, in the sim_print order.
_FIELDS = (
    ("exit", "exit_code"),
    ("cycles", "cycles"),
    ("sig", "signature"),
    ("pc", "pc"),
    ("retired", "retired"),
)
# The line, with X for each hex digit.
LINE = " ".join(f"{label}={'X' * 8}" for label, _ in _FIELDS) + "\r\n"
LINE_CHARS = len(LINE)
# A hex digit's code: bit 7 set, bits 5:3 the field (_FIELDS order), bits 2:0
# the digit, 0 for the most significant. Any other code is the character.
HEX_CODE = 0x80


def _line_codes():
    codes = [ord(char) for char in LINE]
    start = 0
    for field, (label, _) in enumerate(_FIELDS):
        start = LINE.index(label + "=", start) + len(label) + 1
        for digit in range(8):
            codes[start + digit] = HEX_CODE | (field << 3) | digit
    return codes


# The template ROM, one code per character of the line.
LINE_CODES = _line_codes()
index_t = make_uint_t((LINE_CHARS - 1).bit_length())
byte_stream_if_t = make_stream_interface(uint8_t)


@hw_func
def report_char(index: index_t, results: run_report_t) -> uint8_t:
    """The character at `index` of the report's line."""
    codes: uint8_t[LINE_CHARS] = LINE_CODES
    code = codes[index]
    field: uint3_t = code[5:3]
    value: uint32_t = results.retired
    if field == 0:
        value = results.exit_code
    elif field == 1:
        value = results.cycles
    elif field == 2:
        value = results.signature
    elif field == 3:
        value = results.pc
    nibbles: uint4_t[8] = uint_to_array_le(value, 4)
    nibble_index: uint3_t = 7 - code[2:0]
    nibble = nibbles[nibble_index]
    char: uint8_t = code
    if code[7]:
        if nibble < 10:
            char = nibble + ord("0")
        else:
            char = nibble + (ord("A") - 10)
    return char


def make_report_uart(clks_per_bit, repeat_cycles):
    """The report's line on a UART at `clks_per_bit` clocks per bit, sent at
    the first halt and then every `repeat_cycles` cycles after a line ends."""
    if type(repeat_cycles) is not int or repeat_cycles < 1:
        raise ValueError("repeat_cycles must be a positive integer")
    tx_mac = make_uart_tx_mac(clks_per_bit)
    countdown_t = make_uint_t(max(repeat_cycles - 1, 1).bit_length())

    @hw_func
    def report_uart(results: run_report_t) -> uint1_t:
        sending: Reg[uint1_t]
        index: Reg[index_t]
        countdown: Reg[countdown_t]
        char = report_char(index, results)
        stream = byte_stream_if_t.stream_t(data=char, valid=sending)
        sender = tx_mac(byte_stream_if_t.fwd_t(stream))
        if sending:
            if sender.in_stream_if.ready:
                if index == LINE_CHARS - 1:
                    index = 0
                    sending = 0
                    countdown = repeat_cycles - 1
                else:
                    index += 1
        elif results.halted:
            if countdown == 0:
                sending = 1
            else:
                countdown -= 1
        return sender.tx

    return report_uart
