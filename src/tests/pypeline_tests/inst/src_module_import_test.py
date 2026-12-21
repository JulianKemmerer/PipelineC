#!/usr/bin/env python3
"""Import-structure checks for the compiler modules in src/.

  - Every src module imports cleanly as the FIRST import of a fresh interpreter.
    The modules import each other in cycles (SYN <-> tool backends, VHDL <->
    AUTO_PIPELINE, C_TO_LOGIC <-> C_TO_FSM, ...), which only works while no module
    reads another's attributes during its own import; a new import-time read
    shows up here as "partially initialized module".
  - Every src module imports with the stdlib `distutils` unavailable, as on
    Python 3.12, which removed it.
  - A Python design builds with no C preprocessor on PATH (#363): only the C
    front end runs cpp, and it checks for cpp when it first runs it
    (C_TO_LOGIC.REQUIRE_CPP), not when C_TO_LOGIC is imported.
  - A C design without cpp still stops with the cpp message.
  - A build with no synthesis tool installed for its part continues as
    --comb --no_synth, with a warning, and re-elaborates a design that read a
    start_latency= .latency (served by the synthesizing first parse) so the
    read becomes 0.
  - Explicit --no_synth writes the same final VHDL list with Vivado present
    or absent, without the automatic fallback warning (#407).

Run standalone: python3 src_module_import_test.py
"""

import glob
import os
from pathlib import Path
import subprocess
import sys
import tempfile

INST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(INST_DIR, "..", "..", "..", ".."))
SRC_DIR = os.path.join(REPO_ROOT, "src")
PIPELINEC = os.path.join(SRC_DIR, "pipelinec")

# Generated parser tables, not compiler modules
_NOT_MODULES = {"__init__", "lextab", "yacctab"}


def _src_modules():
    names = [os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(SRC_DIR, "*.py"))]
    return sorted(n for n in names if n not in _NOT_MODULES)


def _no_cpp_env(bin_dir):
    # PATH holds only a python3 link: no cpp (and no EDA tools, unused by --no_synth)
    os.symlink(sys.executable, os.path.join(bin_dir, "python3"))
    env = dict(os.environ, PATH=bin_dir, PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    return env


def test_every_src_module_imports_first():
    failures = []
    for mod in _src_modules():
        p = subprocess.run(
            [sys.executable, "-c", f"import {mod}"],
            cwd=SRC_DIR,
            env=dict(os.environ, PYTHONPATH=SRC_DIR, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if p.returncode != 0:
            failures.append(f"{mod}: {p.stdout.strip().splitlines()[-1]}")
    assert not failures, "src modules that fail as the first import:\n  " + "\n  ".join(failures)


def test_src_modules_import_without_distutils():
    # A None entry in sys.modules makes `import distutils` (and any
    # `from distutils.x import y`) raise ImportError, as it does on Python 3.12.
    code = (
        "import importlib, sys\n"
        "sys.modules['distutils'] = None\n"
        "failures = []\n"
        f"for mod in {_src_modules()!r}:\n"
        "    try:\n"
        "        importlib.import_module(mod)\n"
        "    except Exception as e:\n"
        "        failures.append(f'{mod}: {type(e).__name__}: {e}')\n"
        "print('\\n'.join(failures))\n"
        "sys.exit(1 if failures else 0)\n"
    )
    p = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SRC_DIR,
        env=dict(os.environ, PYTHONPATH=SRC_DIR, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert p.returncode == 0, "src modules that need distutils:\n  " + p.stdout.strip().replace("\n", "\n  ")


def test_python_build_without_cpp():
    with tempfile.TemporaryDirectory() as tmp:
        env = _no_cpp_env(tmp)
        out_dir = os.path.join(tmp, "out")
        p = subprocess.run(
            [sys.executable, PIPELINEC, os.path.join(REPO_ROOT, "examples", "pypeline", "counter.py"), "--comb", "--no_synth", "--out_dir", out_dir],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert p.returncode == 0, p.stdout[-3000:]
        assert os.path.isfile(os.path.join(out_dir, "vhdl_files.txt")), p.stdout[-3000:]


def test_c_build_without_cpp_names_cpp():
    with tempfile.TemporaryDirectory() as tmp:
        env = _no_cpp_env(tmp)
        p = subprocess.run(
            [sys.executable, PIPELINEC, os.path.join(REPO_ROOT, "examples", "blink.c"), "--comb", "--no_synth", "--out_dir", os.path.join(tmp, "out")],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        assert p.returncode != 0, p.stdout[-3000:]
        assert "'cpp' C preprocessor is not installed!" in p.stdout, p.stdout[-3000:]


def _xc7_build(design, out_dir, env, *options):
    return subprocess.run(
        [
            sys.executable,
            PIPELINEC,
            design,
            "--part",
            "xc7a35tcpg236-1",
            "--out_dir",
            out_dir,
            *options,
        ],
        cwd=os.path.dirname(out_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _no_syn_tool_build(design):
    # PATH holds only python3 (no Vivado on it) and XILINX_VIVADO names a missing
    # install, so the xc7 part's tool is not installed on any machine
    with tempfile.TemporaryDirectory() as tmp:
        env = _no_cpp_env(tmp)
        env["XILINX_VIVADO"] = os.path.join(tmp, "no_vivado")
        out_dir = os.path.join(tmp, "out")
        p = _xc7_build(design, out_dir, env)
        wrote_vhdl = os.path.isfile(os.path.join(out_dir, "vhdl_files.txt"))
    return p, wrote_vhdl


# The warning for a build that requested synthesis but could only write HDL
_NO_SYN_TOOL_WARNING = "WARNING: No synthesis tool install detected based on PART."


def test_no_synth_final_files_with_and_without_vivado():
    design = Path(REPO_ROOT) / "examples" / "pypeline" / "counter.py"
    top = "counter_dut"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = _no_cpp_env(tmp)
        # Finalization queries the version to write read_vhdl.tcl. A synthesis
        # invocation would fail, and no machine-local Vivado is visible on PATH.
        vivado = root / "installed" / "bin" / "vivado"
        vivado.parent.mkdir(parents=True)
        vivado.write_text('#!/bin/sh\n[ "$*" = "-version" ] && echo "Vivado v2022.2"\n')
        vivado.chmod(0o755)

        manifests = {}
        for install in ("installed", "missing"):
            env["XILINX_VIVADO"] = str(root / install)
            out_dir = root / ("out_" + install)
            p = _xc7_build(design, out_dir, env, "--no_synth", "--top", top)
            assert p.returncode == 0, p.stdout
            assert ("Using VIVADO synthesizing" in p.stdout) == (
                install == "installed"
            ), p.stdout
            manifest = out_dir / "vhdl_files.txt"
            assert manifest.is_file(), p.stdout
            files = [Path(entry) for entry in manifest.read_text().split()]
            assert out_dir / top / (top + ".vhd") in files, files
            assert all(path.is_file() for path in files), files
            assert _NO_SYN_TOOL_WARNING not in p.stdout, p.stdout
            manifests[install] = [path.relative_to(out_dir) for path in files]
        assert manifests["installed"] == manifests["missing"], manifests


def test_no_syn_tool_falls_back_to_comb_no_synth():
    p, wrote_vhdl = _no_syn_tool_build(os.path.join(REPO_ROOT, "examples", "pypeline", "counter.py"))
    assert p.returncode == 0, p.stdout[-3000:]
    assert _NO_SYN_TOOL_WARNING in p.stdout, p.stdout[-3000:]
    assert wrote_vhdl, p.stdout[-3000:]
    assert "Re-elaborating:" not in p.stdout, p.stdout[-3000:]


def test_no_syn_tool_fallback_re_elaborates_start_latency():
    p, _ = _no_syn_tool_build(os.path.join(INST_DIR, "no_syn_tool_fallback_design.py"))
    assert p.returncode == 0, p.stdout[-3000:]
    out = p.stdout
    first = out.find("no_syn_tool_fallback_design: .latency=1")
    reelab = out.find("Re-elaborating: AUTO_PIPELINE start_latency=")
    second = out.find("no_syn_tool_fallback_design: .latency=0")
    assert 0 <= first < reelab < second, out[-3000:]


def test_syn_cache_helpers_handle_none_syn_tool():
    code = (
        "import types\n"
        "import SYN\n"
        "SYN.SYN_TOOL = None\n"
        "parser_state = types.SimpleNamespace(part=None)\n"
        "logic = types.SimpleNamespace(func_name='f', inputs=[], outputs=[], is_c_built_in=True, wire_to_c_type={})\n"
        "assert SYN.GET_PATH_DELAY_CACHE_DIR(parser_state=parser_state) is None\n"
        "assert SYN.GET_CACHED_PATH_DELAY_FILE_PATH(logic, parser_state=parser_state) is None\n"
        "assert SYN.GET_CACHED_PATH_DELAY_COMPONENTS_FILE_PATH(logic, parser_state=parser_state) is None\n"
        "assert SYN.GET_CACHED_PATH_DELAY(logic, parser_state=parser_state) is None\n"
        "assert SYN.GET_CACHED_PATH_DELAY_COMPONENTS(logic, parser_state) is None\n"
    )
    p = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SRC_DIR,
        env=dict(os.environ, PYTHONPATH=SRC_DIR, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert p.returncode == 0, p.stdout


def test_default_build_without_pyrtl_falls_back_cleanly():
    with tempfile.TemporaryDirectory() as tmp:
        env = _no_cpp_env(tmp)
        env["OSS_CAD_SUITE"] = os.path.join(tmp, "no_oss_cad_suite")
        env["XILINX_VIVADO"] = os.path.join(tmp, "no_vivado")
        # Hide pyrtl without breaking stdlib/pyparsing imports on the host interpreter.
        fake_site = Path(tmp) / "fake_site"
        fake_site.mkdir()
        (fake_site / "sitecustomize.py").write_text(
            "import importlib.util\n"
            "_orig_find_spec = importlib.util.find_spec\n"
            "def _find_spec(name, package=None):\n"
            "    if name == 'pyrtl' or name.startswith('pyrtl.'):\n"
            "        return None\n"
            "    return _orig_find_spec(name, package)\n"
            "importlib.util.find_spec = _find_spec\n"
        )
        env["PYTHONPATH"] = str(fake_site)
        out_dir = os.path.join(tmp, "out")
        p = subprocess.run(
            [
                sys.executable,
                PIPELINEC,
                os.path.join(INST_DIR, "no_syn_tool_fallback_design.py"),
                "--out_dir",
                out_dir,
            ],
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        assert p.returncode == 0, p.stdout[-3000:]
        assert _NO_SYN_TOOL_WARNING in p.stdout, p.stdout[-3000:]
        assert os.path.isfile(os.path.join(out_dir, "vhdl_files.txt")), p.stdout[-3000:]


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
