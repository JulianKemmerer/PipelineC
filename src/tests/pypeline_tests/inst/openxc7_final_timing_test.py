#!/usr/bin/env python3
"""When an OpenXC7 --pins build fails its timing, and that it then has no bitstream.

Real builds of blink with a nextpnr-xilinx that runs the installed one and changes only
the maximum frequency it reports. Four cases: the final run (the one that places the
pins) misses, with --comb and after a sweep that met the goal; the sweep misses, which
stops the build before the final run; and --comb, where only the final run decides.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DESIGN = ROOT / "examples/pypeline/blink.py"
XDC = Path(__file__).resolve().parents[1] / "constraints/openxc7_basys3_blink.xdc"
PYPELINEC = ROOT / "src/pypelinec"
PART = "xc7a35tcpg236-1"

sys.path.insert(0, str(ROOT / "src"))
import C_TO_LOGIC  # Establish PipelineC's normal module-import order.
import OPEN_TOOLS


def linked_bundle(bundle, destination):
    """Link the installed bundle, replacing only nextpnr-xilinx with a shim."""
    destination.mkdir()
    real_nextpnr = Path(OPEN_TOOLS.GET_XC7_TOOL_PATH("nextpnr-xilinx")).resolve()
    for entry in bundle.iterdir():
        target = destination / entry.name
        if entry.name != "bin":
            target.symlink_to(entry, target_is_directory=entry.is_dir())
            continue
        target.mkdir()
        for binary in entry.iterdir():
            if binary.name != "nextpnr-xilinx":
                (target / binary.name).symlink_to(
                    binary, target_is_directory=binary.is_dir()
                )
                continue
            shim = target / binary.name
            shim.write_text(
                "#!/usr/bin/env python3\n"
                "import os, re, subprocess, sys\n"
                f"real = {str(real_nextpnr)!r}\n"
                "result = subprocess.run([real, *sys.argv[1:]], stdout=subprocess.PIPE, "
                "stderr=subprocess.STDOUT, text=True)\n"
                "pattern = re.compile(\n"
                "    r'(?m)^(Info: Max frequency for clock .*?: )'\n"
                "    r'([0-9.]+) MHz(?: \\((?:PASS|FAIL) at ([0-9.]+) MHz\\))?$'\n"
                ")\n"
                "is_final = '--fasm' in sys.argv[1:]\n"
                "key = 'PIPELINEC_TEST_FINAL_MHZ' if is_final else 'PIPELINEC_TEST_BASE_MHZ'\n"
                "mhz = float(os.environ[key])\n"
                "def replace(match):\n"
                "    target = match.group(3)\n"
                "    if target is None:\n"
                "        return match.group(1) + f'{mhz:.2f} MHz'\n"
                "    verdict = 'PASS' if mhz >= float(target) else 'FAIL'\n"
                "    return match.group(1) + f'{mhz:.2f} MHz ({verdict} at {target} MHz)'\n"
                "output, count = pattern.subn(replace, result.stdout)\n"
                "sys.stdout.write(output)\n"
                "if result.returncode == 0 and count == 0:\n"
                "    sys.exit('nextpnr-xilinx did not report a maximum frequency')\n"
                "sys.exit(result.returncode)\n"
            )
            shim.chmod(0o755)
    return destination


def run_case(out_dir, name, flags, base_mhz, final_mhz, passes, final_run=True):
    """Build blink, which asks for 25 MHz. Without pins nextpnr reports base_mhz, and in
    the final run final_mhz."""
    case_dir = out_dir / name
    case_dir.mkdir()
    bundle = (
        Path(OPEN_TOOLS.GET_XC7_TOOL_PATH("nextpnr-xilinx")).resolve().parent.parent
    )
    linked = linked_bundle(bundle, case_dir / "openxc7")
    env = dict(
        os.environ,
        OPENXC7=str(linked),
        PIPELINEC_TEST_BASE_MHZ=str(base_mhz),
        PIPELINEC_TEST_FINAL_MHZ=str(final_mhz),
    )
    command = [
        sys.executable,
        str(PYPELINEC),
        str(DESIGN),
        "--part",
        PART,
        "--syn_tool",
        "open_tools",
        "--pins",
        str(XDC),
        "--out_dir",
        str(case_dir / "build"),
        *flags,
    ]
    result = subprocess.run(command, env=env, text=True, capture_output=True)
    output = result.stdout + result.stderr
    print(output, flush=True)
    assert (result.returncode == 0) is passes, (
        name,
        result.returncode,
        output[-5000:],
    )

    build_dir = case_dir / "build"
    top_bit = build_dir / "top" / "top.bit"
    built_hardware = build_dir / "built_hardware.json"
    reports = [
        json.loads(path.read_text()) for path in build_dir.rglob("*.timing.json")
    ]
    purposes = {record["run"]["purpose"] for record in reports}
    assert ("final_implementation" in purposes) is final_run, (name, purposes)
    if not passes:
        (error,) = [line for line in output.splitlines() if "TIMING NOT MET: " in line]
        assert "achieved 10.00 MHz vs 25.00 MHz" in error, error
        assert ("(final --pins run)" in error) is final_run, error
    if passes:
        assert top_bit.is_file(), f"{name}: successful build has no top.bit"
        assert (
            built_hardware.is_file()
        ), f"{name}: successful build has no built_hardware.json"
    else:
        assert not top_bit.exists(), f"{name}: failed final timing left top.bit"
        assert (
            not built_hardware.exists()
        ), f"{name}: failed final timing wrote built_hardware.json"

    return build_dir


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    run_case(out_dir, "comb_final_miss", ("--comb",), 50.0, 10.0, False)
    run_case(out_dir, "sweep_final_miss", (), 50.0, 10.0, False)
    run_case(out_dir, "sweep_miss", (), 10.0, 50.0, False, final_run=False)
    passing = run_case(out_dir, "comb_final_pass", ("--comb",), 10.0, 50.0, True)

    # sweep_history.json describes the unpinned sweep measurement. The final
    # routed report decides the build exit code, independently of that record.
    history_path = passing / "top" / "sweep_history.json"
    history = json.loads(history_path.read_text())
    final_rows = [
        row.get("final")
        for row in history.get("mains", {}).values()
        if row.get("final") is not None
    ]
    assert final_rows and all(
        row.get("met") is None and row.get("achieved_mhz") == 10.0 for row in final_rows
    ), history


if __name__ == "__main__":
    main()
