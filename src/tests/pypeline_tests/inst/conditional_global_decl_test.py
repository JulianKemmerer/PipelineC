"""Compare elaboration and native discovery of conditional global declarations."""

import sys
from pathlib import Path

DESIGN = Path(__file__).with_name("conditional_global_decl_design.py")
sys.path.insert(0, str(DESIGN.resolve().parents[3]))

import PY_TO_LOGIC
import pypeline
import pypeline_sim


def _discover_both(**params):
    pypeline.SET_DESIGN_PARAMS(params)
    try:
        state = PY_TO_LOGIC.PARSE_FILE(str(DESIGN))
        module = pypeline_sim.import_design(str(DESIGN))
        native = pypeline_sim._discover_wire_names(module)
        return state, module, native
    finally:
        pypeline.SET_DESIGN_PARAMS({})


def _names(native):
    wires, _insts = native
    return {name.rsplit(".", 1)[1] for name, _ctype in wires}


def test_output_declared_in_module_level_if_is_a_port():
    state, module, native = _discover_both()
    assert "led" in state.output_wires
    assert "led" in state.FuncLogicLookupTable["top"].write_only_global_wires
    assert f"{module.__name__}.led" in native.ports


def test_taken_if_declares_wires_ports_instances_and_fifos():
    state, module, native = _discover_both(WITH_WIRING="true")
    assert "pin_in" in state.input_wires
    assert "pin_out" in state.output_wires
    assert "link" in state.FuncLogicLookupTable["writer"].write_only_global_wires
    assert "link" in state.FuncLogicLookupTable["reader"].read_only_global_wires
    assert {"cell_INST", "queue_FIFO"} <= state.main_mhz.keys()
    assert {"cell", "queue"} == set(state.pypeline_global_insts)
    assert {"pin_in", "pin_out", "link", "cell", "queue"} <= _names(native)
    assert {
        f"{module.__name__}.{name}" for name in ("pin_in", "pin_out")
    } <= native.ports
    _wires, instances = native
    assert {name for _mod, name, _ann in instances} == {"cell", "queue"}


def test_untaken_if_declares_nothing():
    state, module, native = _discover_both()
    absent = {"pin_in", "pin_out", "link", "cell", "queue"}
    assert absent.isdisjoint(pypeline._module_annotations(vars(module)))
    assert absent.isdisjoint(state.global_vars)
    assert absent.isdisjoint(_names(native))
    assert {"cell_INST", "queue_FIFO"}.isdisjoint(state.main_mhz)


def test_if_else_selects_the_live_width_and_source():
    # buttons is an array: its type is a new object on every evaluation
    for wide, led_t, buttons_t in (
        ("true", "uint4_t", "uint1_t[4]"),
        ("false", "uint3_t", "uint1_t[3]"),
    ):
        state, module, native = _discover_both(WIDE=wide)
        wires = dict(native[0])
        for name, kind, type_name in (
            ("led", "Output", led_t),
            ("buttons", "Input", buttons_t),
        ):
            assert state.global_vars[name].type_name == type_name
            assert wires[f"{module.__name__}.{name}"].__name__ == type_name
            line = int(state.pypeline_wire_decls[name].loc.rsplit(":", 1)[1])
            assert DESIGN.read_text().splitlines()[line - 1].strip() == (
                f"{name}: {kind}[{type_name}]"
            )


def test_try_and_except_only_declare_the_pin_that_ran():
    for raises, present, absent in (
        ("false", "try_pin", "except_pin"),
        ("true", "except_pin", "try_pin"),
    ):
        state, module, native = _discover_both(RAISE_IN_TRY=raises)
        assert present in state.input_wires
        assert f"{module.__name__}.{present}" in native.ports
        assert absent not in pypeline._module_annotations(vars(module))
        assert absent not in state.global_vars
        assert absent not in _names(native)


def test_taken_if_binds_clock_and_reset_pins():
    state, module, native = _discover_both(WITH_BINDINGS="true")
    assert state.clk_mhz["board_clk_pin"] == 100.0
    assert "board_rst_pin" in state.input_wires
    assert state.pypeline_resets["board_rst_pin"].kind == "Input"
    assert module.board_clock in native.clocks
    assert native.resets == (
        (f"{module.__name__}.board_rst_pin", module.board_rst_pin, "Input"),
    )


def test_branches_mixing_bare_and_reset_forms_are_refused():
    for wide in ("true", "false"):
        pypeline.SET_DESIGN_PARAMS({"MIXED_RESET_FORMS": "true", "WIDE": wide})
        try:
            PY_TO_LOGIC.PARSE_FILE(str(DESIGN))
        except PY_TO_LOGIC.ElaborationError as error:
            assert "'board_rst'" in str(error)
            assert "mix bare and initialized forms" in str(error)
        else:
            raise AssertionError("mixed declaration forms were not refused")
        finally:
            pypeline.SET_DESIGN_PARAMS({})


def test_function_and_class_declarations_are_ignored():
    state, _module, native = _discover_both()
    assert {"function_pin", "class_pin"}.isdisjoint(state.global_vars)
    assert {"function_pin", "class_pin"}.isdisjoint(_names(native))


def test_main_inside_module_level_if_is_registered_when_taken():
    for enabled in ("true", "false"):
        state, _module, _native = _discover_both(WITH_MAIN=enabled)
        assert ("conditional_main" in state.main_mhz) == (enabled == "true")
        native_mains = {fn._pypeline_main.name for fn in pypeline.HARDWARE_MAINS()}
        assert ("conditional_main" in native_mains) == (enabled == "true")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
