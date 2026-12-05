# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue #423: a keyword argument for a parameter that Pypeline renames
does not elaborate.

Pypeline renames a parameter whose name is not a legal VHDL identifier
(pypeline._sanitize_vhdl_name): a reserved word or `reset` gets `_v`
appended, and leading, trailing and repeated underscores are removed. The
callee's input ports carry the new name, but FuncElaborator._elab_call
matches a keyword argument by its Python name against those ports, and stops
with "call to 'add_one' got an unexpected keyword argument 'report'". A
positional argument binds by position and elaborates, and native simulation
runs both. One form per -D FORM=..., since the first error ends the run:

- reserved (default): a parameter named `report`, a VHDL reserved word.
- underscore: a parameter named `value_`, with a trailing underscore.

Build each --comb --no_synth: while the bug is present elaboration stops with
the error; once fixed it writes the VHDL.
"""

from pypeline import *

FORM = param("FORM", "reserved", choices=("reserved", "underscore"))

result: Output[uint8_t]

if FORM == "reserved":

    @hw_func
    def add_one(report: uint8_t) -> uint8_t:
        return report + 1

    @MAIN
    def top():
        x: uint8_t = 3
        result = add_one(report=x)

else:

    @hw_func
    def add_one(value_: uint8_t) -> uint8_t:
        return value_ + 1

    @MAIN
    def top():
        x: uint8_t = 3
        result = add_one(value_=x)
