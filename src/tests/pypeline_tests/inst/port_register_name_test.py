#!/usr/bin/env python3
"""A timing report names a MAIN's port register with its port, whatever the tool
calls it: x.a's, y.a's and the result's field `a` are three registers. The names
are in Vivado's and Quartus's (and Efinity's) forms; no synthesis tool runs.

Run: python3 port_register_name_test.py
"""

import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import AUTO_PIPELINE
import PY_TO_LOGIC
import SYN
import VHDL

DESIGN = Path(__file__).with_name("port_register_name_design.py")


def main():
    with (
        tempfile.TemporaryDirectory() as out,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", out),
        redirect_stdout(io.StringIO()),
    ):
        state = PY_TO_LOGIC.PARSE_FILE(str(DESIGN))
    lookup = {
        inst: AUTO_PIPELINE.TimingParams(inst, logic)
        for inst, logic in state.LogicInstLookupTable.items()
    }
    entity = VHDL.GET_ENTITY_NAME(
        "port_names", state.LogicInstLookupTable["port_names"], lookup, state
    )
    names = SYN.TimingNames(state, lookup)
    forms = {
        "Vivado": "{entity}_{register}_reg[a][3]",
        "Quartus and Efinity": "{entity}_{register}.a[3]",
    }
    wrong = []
    for tool, form in forms.items():
        for register in ("x_input_reg", "y_input_reg", "return_output_output_reg"):
            cell = form.format(entity=entity, register=register)
            got = names.register({"name": cell}, is_launch=True)["register"]
            if got != f"{register}.a":
                wrong.append(f"{tool}: {cell} is named {got!r}, not {register}.a")
    assert not wrong, "\n".join(wrong)
    print("port_register_name_test: all PASS")


if __name__ == "__main__":
    main()
