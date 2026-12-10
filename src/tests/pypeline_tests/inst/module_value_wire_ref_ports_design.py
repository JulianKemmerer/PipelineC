"""Fixture for module_value_wire_ref_design.py: a module holding a wire, which
the design reaches through a Python value (#429).

It imports only the names it uses: a factory closing over a module that
imports all of pypeline never finishes building (#428), which would hide the
closure form.
"""

from pypeline import Wire, uint8_t

# Written by the design's writer MAIN through a module held in a Python value.
port: Wire[uint8_t]
