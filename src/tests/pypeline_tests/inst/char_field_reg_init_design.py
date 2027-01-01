"""Design under test for issue #492, a ``char_t`` field in a register's initial value.

The build takes each character's integer value for a character. A value of one digit
becomes that digit's character, so a 0 starts at 48 (``'0'``) in hardware with no error.
Any other value is invalid VHDL. Native simulation is right.

-D FORM=text      a string, which GHDL rejects
-D FORM=left_out  the field left out, which starts at 48 instead of 0
"""

from pypeline import *

FORM = param("FORM", "text", choices=("text", "left_out"))


@struct
class config_t(NamedTuple):
    offset: uint8_t
    name: char_t[4]


TEXT = FORM == "text"
INITIAL = config_t(offset=9, name="abc") if TEXT else config_t(offset=9)
EXPECTED = (97, 98, 99, 0) if TEXT else (0, 0, 0, 0)


@MAIN
def main():
    config: Reg[config_t] = INITIAL
    for i in range(4):
        letter: uint8_t = config.name[i]
        sim_print(f"name[{i}]: {letter}", debug=True)
        sim_assert(letter == EXPECTED[i], "a character's initial value")
    sim_finish()
