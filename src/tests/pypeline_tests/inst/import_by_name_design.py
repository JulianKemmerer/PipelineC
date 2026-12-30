"""A module's clock, wire or global instance, used through names imported from it.

`from module import name` leaves the module itself unnamed in the design. Native
simulation finds global wires, resets and global instances by following the
modules a design names, so it misses this module's (issue #419). HDL generation
takes both import forms.

-D FORM=reset|wire|inst selects what the design uses. -D BY_NAME=0 imports the
module by its own name instead, which works.
"""

from pypeline import *

FORM = param("FORM", "reset")
BY_NAME = param("BY_NAME", 1)

if not BY_NAME:
    import import_by_name_module_design as module

if FORM == "reset":
    if BY_NAME:
        from import_by_name_module_design import clk
    else:
        clk = module.clk

    @MAIN(clk)
    def top():
        count: Reg[uint8_t, RESET] = 5
        ran: Reg[uint8_t]
        # The reset pulse holds count at 5 through cycle 0's clock edge.
        sim_print(f"ran={ran} count={count}", debug=True)
        if ran == 3:
            sim_assert(count == 7, "count should start again from 5")
            sim_finish()
        count = count + 1
        ran = ran + 1

elif FORM == "wire":
    if BY_NAME:
        from import_by_name_module_design import read_level, write_level
    else:
        read_level = module.read_level
        write_level = module.write_level

    # Runs before the writer, so it reads the wire before anything wrote it.
    @MAIN(100.0)
    def reader():
        seen = read_level()
        sim_assert(seen == 3, "the wire should carry 3")
        sim_finish()

    @MAIN(100.0)
    def writer():
        write_level(3)

elif FORM == "inst":
    if BY_NAME:
        from import_by_name_module_design import through_inst
    else:
        through_inst = module.through_inst

    @MAIN(100.0)
    def top():
        sim_assert(through_inst(3) == 5, "the instance should add 2")
        sim_finish()
