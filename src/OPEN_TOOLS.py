"""Open-source synthesis backend: GHDL + yosys + nextpnr (ECP5, ice40, and OpenXC7 for
Xilinx 7-series), the --yosys_json export, the yosys/GHDL helpers other backends and
simulators share, and the ECP5 DSP primitive text. See docs/SYN_DESIGN.md, "Choosing a tool" and "The backend contract".
"""

import functools
import json
import os
import re
import shlex
import subprocess
import sys

import SYN
import VHDL
from utilities import (
    DEFAULT_OSS_CAD_SUITE_PATH,
    GET_SHELL_CMD_OUTPUT,
    GET_TOOL_PATH,
    OSS_CAD_SUITE_ENV_PATH,
)

# Tool names
YOSYS_EXE = "yosys"
NEXT_PNR_EXE = "nextpnr-ecp5"
GHDL_EXE = "ghdl"
ICEPACK_EXE = "icepack"


def _YOSYS_PLUGIN_WORKS(yosys_bin_path, plugin=None):
    """True if yosys starts and recognizes `ghdl` (built-in when plugin is None,
    or loaded via `-m <plugin>`)."""
    if yosys_bin_path is None:
        return False
    yosys_exe = os.path.join(yosys_bin_path, YOSYS_EXE)
    if not os.path.exists(yosys_exe):
        return False
    cmd = [yosys_exe]
    if plugin is not None:
        cmd += ["-m", plugin]
    cmd += ["-p", "ghdl --help"]
    try:
        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
        )
        out = result.stdout
        return (
            b"Running command" in out
            and b"No such command: ghdl" not in out
            and b"ERROR: Can't load module" not in out
        )
    except Exception:
        return False


def _YOSYS_SUPPORTS_GHDL(yosys_bin_path):
    """True if this yosys can load ghdl (built-in, via PYPELINEC_YOSYS_GHDL_PLUGIN,
    or via `-m ghdl`)."""
    if _YOSYS_PLUGIN_WORKS(yosys_bin_path, None):
        return True
    env_plugin = os.environ.get("PYPELINEC_YOSYS_GHDL_PLUGIN")
    if env_plugin and _YOSYS_PLUGIN_WORKS(yosys_bin_path, env_plugin):
        return True
    return _YOSYS_PLUGIN_WORKS(yosys_bin_path, "ghdl")


def _RESOLVE_BIN_PATH(exe_name, validator=None):
    """Resolve executable directory: explicit OSS_CAD_SUITE env var first, then
    PATH (preferring a tool passing validator), then the default OSS CAD Suite
    fallback path, then an unvalidated PATH match."""
    if OSS_CAD_SUITE_ENV_PATH:
        env_bin = os.path.join(OSS_CAD_SUITE_ENV_PATH, "bin")
        if os.path.exists(os.path.join(env_bin, exe_name)):
            return env_bin
    path_exe = GET_TOOL_PATH(exe_name)
    path_bin = None
    if path_exe is not None:
        path_bin = os.path.abspath(os.path.dirname(path_exe))
        if validator is None or validator(path_bin):
            return path_bin
    default_bin = os.path.join(DEFAULT_OSS_CAD_SUITE_PATH, "bin")
    if os.path.exists(os.path.join(default_bin, exe_name)):
        return default_bin
    return path_bin


def GET_GHDL_PREFIX(ghdl_bin_path):
    """The GHDL_PREFIX under which yosys's ghdl plugin finds the VHDL standard
    libraries (`std`, `ieee`) of the ghdl in ghdl_bin_path. OSS CAD Suite keeps
    them in <bin>/../lib/ghdl; Debian and Ubuntu keep them in
    lib/ghdl/<backend>/vhdl (such as /usr/lib/ghdl/mcode/vhdl), so that ghdl is
    asked where its libraries are. Without a library directory found, falls back
    to <bin>/../lib/ghdl."""
    suite_prefix = os.path.abspath(os.path.join(ghdl_bin_path, "..", "lib", "ghdl"))
    if os.path.isdir(os.path.join(suite_prefix, "std")):
        return suite_prefix
    # A GHDL_PREFIX already in the environment would be echoed back, not ghdl's own.
    env = {k: v for k, v in os.environ.items() if k != "GHDL_PREFIX"}
    try:
        out = subprocess.run(
            [os.path.join(ghdl_bin_path, GHDL_EXE), "--disp-config"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
            env=env,
            text=True,
        ).stdout
    except Exception:
        return suite_prefix
    for line in out.splitlines():
        if line.startswith("library prefix:"):
            prefix = line.split(":", 1)[1].strip()
            if os.path.isdir(os.path.join(prefix, "std")):
                return prefix
    return suite_prefix


# Exe paths: explicit OSS_CAD_SUITE env var, else PATH, else default OSS CAD Suite fallback.
YOSYS_BIN_PATH = _RESOLVE_BIN_PATH(YOSYS_EXE, validator=_YOSYS_SUPPORTS_GHDL)
GHDL_BIN_PATH = _RESOLVE_BIN_PATH(GHDL_EXE)
NEXTPNR_BIN_PATH = _RESOLVE_BIN_PATH(NEXT_PNR_EXE)
GHDL_PREFIX = None
if GHDL_BIN_PATH is not None:
    GHDL_PREFIX = GET_GHDL_PREFIX(GHDL_BIN_PATH)
elif YOSYS_BIN_PATH is not None:
    candidate_prefix = os.path.abspath(os.path.join(YOSYS_BIN_PATH, "..", "lib", "ghdl"))
    if os.path.exists(candidate_prefix):
        GHDL_PREFIX = candidate_prefix


# Part used when this tool is selected without a part (--syn_tool/SYN_TOOL()
# with no --part/PART()). See SYN.RESOLVE_PART_AND_TOOL.
DEFAULT_PART = "LFE5U-85F-6BG381C"


def _GHDL_PLUGIN_IS_BUILT_IN(yosys_bin_path):
    """Real probe (not a hardcoded guess) for whether this yosys build
    recognizes the `ghdl` command on its own, without the separate `-m ghdl`
    plugin flag some builds need to load it (e.g. oss-cad-suite's, which
    ships yosys and the ghdl plugin as separate pieces joined at runtime).

    Every yosys this codebase has been run against so far has needed
    `-m ghdl` -- that was previously just hardcoded, never actually checked.
    Tries `ghdl --help` with no `-m` flag and looks for yosys's specific
    "command not found" error, the one unambiguous signal that the plugin
    isn't loaded: any other ghdl-side error (e.g. an unrecognized ghdl flag)
    still proves the `ghdl` command itself is registered and just objected
    to `--help` -- that counts as built in. Fails safe to False (fall back
    to `-m ghdl`, today's universal case) on any doubt: stdin closed and a
    bounded timeout, same pattern as every other yosys invocation in this
    codebase, so a hung/misbehaving yosys can't stall startup.
    """
    return _YOSYS_PLUGIN_WORKS(yosys_bin_path, None)


GHDL_PLUGIN_BUILT_IN = _GHDL_PLUGIN_IS_BUILT_IN(YOSYS_BIN_PATH)


def GET_GHDL_PLUGIN_FLAGS():
    if GHDL_PLUGIN_BUILT_IN:
        return ""
    plugin = os.environ.get("PYPELINEC_YOSYS_GHDL_PLUGIN", "ghdl")
    if (
        "PYPELINEC_YOSYS_GHDL_PLUGIN" in os.environ
        and not _YOSYS_PLUGIN_WORKS(YOSYS_BIN_PATH, plugin)
        and _YOSYS_PLUGIN_WORKS(YOSYS_BIN_PATH, "ghdl")
    ):
        plugin = "ghdl"
    return f"-m {shlex.quote(plugin)} "


def WRITE_YOSYS_SCRIPT(commands, script_path):
    """Write a list of yosys commands (one per line) to script_path and
    return the "-s <script_path>" argv fragment to use in place of
    "-p '<commands joined by ;>'".

    A design's full VHDL file list, inlined into a single `ghdl ... -e top`
    command passed via `-p`, can exceed Linux's MAX_ARG_STRLEN (any one
    argv/envp string is capped at PAGE_SIZE * 32 = 131072 bytes, independent
    of the much larger overall ARG_MAX) -- putting the same commands in a
    script file sidesteps that entirely, since the file's contents never
    become one shell/exec argument.
    """
    with open(script_path, "w") as f:
        f.write("\n".join(commands) + "\n")
    return f"-s {shlex.quote(script_path)}"


# yosys shells out to a SEPARATE abc executable for its `abc` pass -- it is not
# built into the yosys binary. It looks for `yosys-abc` next to its own exe
# (what oss-cad-suite and most distro packages ship), unless built with
# ABCEXTERNAL, in which case that compiled-in path (commonly a plain `abc` on
# PATH) is used instead. A yosys install missing abc runs `synth` fine and only
# fails once something actually reaches an `abc` pass -- which is why a plain
# "is yosys installed" check can pass while DEVICE_MODELS (the only SYN_TOOL
# here whose recipe calls `abc -liberty`) fails and PyRTL's own yosys use keeps
# working.
ABC_EXE = "yosys-abc"


def FIND_ABC_EXE(yosys_bin_path=None):
    """Best-effort locate the abc executable yosys would use. None if not found
    (which does NOT prove abc is unavailable -- an ABCEXTERNAL-built yosys can
    point anywhere -- so treat None as 'likely missing', not proof)."""
    yosys_bin_path = yosys_bin_path or YOSYS_BIN_PATH
    if yosys_bin_path is not None:
        beside_yosys = os.path.join(yosys_bin_path, ABC_EXE)
        if os.path.exists(beside_yosys):
            return beside_yosys
    for exe in (ABC_EXE, "abc"):
        found = GET_TOOL_PATH(exe)
        if found is not None:
            return found
    return None


def _RUNS_OK(argv, timeout=15):
    """True if argv executes at all (any exit code). False if it can't run --
    missing, not executable, wrong arch/ABI, hung."""
    try:
        subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        return True
    except Exception:
        return False


# Flag to skip pnr
YOSYS_JSON_ONLY = False

# Xilinx 7-series open-source flow (Yosys + nextpnr-xilinx + Project X-Ray).
XC7_NEXTPNR_EXE = "nextpnr-xilinx"
XC7_FASM2FRAMES_EXE = "fasm2frames"
XC7_FRAMES2BIT_EXE = "xc7frames2bit"

# Root of a self-contained OpenXC7 install. Keep this separate from
# OSS_CAD_SUITE: it is useful (and common) to take Yosys/GHDL from OSS CAD
# Suite while taking nextpnr-xilinx, Project X-Ray and the matching chipdb from
# an OpenXC7/Apio bundle.
# https://github.com/FPGAwars/tools-openxc7/releases/
# Download, extract, set env var or path here
OPENXC7_ENV_PATH = os.environ.get("OPENXC7")
if OPENXC7_ENV_PATH:
    OPENXC7_PATH = OPENXC7_ENV_PATH
else:
    OPENXC7_PATH = "/media/1TB/Programs/Linux/openxc7-2026-09-15"


def IS_XC7_PART(part_str):
    return bool(part_str) and part_str.lower().startswith("xc7")


def XC7_CHIPDB_NAME(part_str):
    """The nextpnr-xilinx chipdb file for a part: its base part (device and
    package, no speed grade), ex. xc7a35tcpg236-1 -> xc7a35tcpg236.bin.

    A chipdb holds one package's pin map, so a device-only file such as
    xc7a35t.bin is never searched for: it may be another package's. Point
    OPENXC7_CHIPDB at such a file to use it anyway.
    """
    return part_str.lower().split("-", 1)[0] + ".bin"


def GET_XC7_TOOL_PATH(exe_name):
    """Find an XC7-specific executable, preferring the OpenXC7 root."""
    if OPENXC7_PATH:
        candidate = os.path.join(OPENXC7_PATH, "bin", exe_name)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return GET_TOOL_PATH(exe_name)


def GET_XC7_CHIPDB_PATH(part_str):
    value = os.environ.get("OPENXC7_CHIPDB")
    search_paths = []
    if value:
        if os.path.isfile(value):
            return value
        search_paths.append(value)
    if OPENXC7_PATH:
        search_paths.extend(
            [
                os.path.join(OPENXC7_PATH, "chipdb"),
                os.path.join(OPENXC7_PATH, "share", "nextpnr", "chipdb"),
            ]
        )
    for directory in search_paths:
        candidate = os.path.join(directory, XC7_CHIPDB_NAME(part_str))
        if os.path.isfile(candidate):
            return candidate
    return None


def _XC7_DATABASE_FAMILY(part_str):
    family_prefix = part_str.lower()[:4]
    return {
        "xc7a": "artix7",
        "xc7k": "kintex7",
        "xc7s": "spartan7",
        "xc7v": "virtex7",
        "xc7z": "zynq7",
    }.get(family_prefix)


def GET_XC7_PRJXRAY_DB_DIR(part_str):
    """Return the family database directory for a full XC7 part name."""
    family = _XC7_DATABASE_FAMILY(part_str)
    if family is None:
        return None

    roots = []
    env_root = os.environ.get("PRJXRAY_DB_DIR")
    if env_root:
        roots.append(env_root)
    if OPENXC7_PATH:
        # Apio/prebuilt layout, then the openXC7 source-installer layout.
        roots.extend(
            [
                os.path.join(
                    OPENXC7_PATH, "share", "nextpnr", "external", "prjxray-db"
                ),
                os.path.join(OPENXC7_PATH, "share", "nextpnr", "prjxray-db"),
            ]
        )

    for root in roots:
        candidate = os.path.join(root, family)
        if os.path.isdir(candidate):
            return candidate
    return None


def XC7_SYNTH_XILINX_COMMAND(top_entity_name, is_final_top):
    """Return the Yosys synth_xilinx command for an XC7 timing/final top."""
    iopad_arg = "" if is_final_top else " -noiopad"
    return (
        f"synth_xilinx -flatten -abc9 -arch xc7{iopad_arg} "
        f"-top {top_entity_name}"
    )


def XC7_YOSYS_COMMANDS(vhdl_files_texts, top_entity_name, is_final_top):
    """The Yosys script for an XC7 timing/final top, one command per line.

    Characterization tops are synthetic register-to-register timing shells, not
    board interfaces. -noiopad keeps I/O buffers out of them, and delete -port
    turns their ports into plain wires: otherwise nextpnr-xilinx makes a
    package PAD of every top-level port, which it rejects without a pin and
    IOSTANDARD constraint. Final tops keep normal I/O for the --pins XDC.
    """
    commands = [
        f"ghdl --std=08 -frelaxed {vhdl_files_texts} -e {top_entity_name}",
        XC7_SYNTH_XILINX_COMMAND(top_entity_name, is_final_top),
    ]
    if not is_final_top:
        commands.append(f"delete -port {top_entity_name}")
    commands.append(f"write_json {top_entity_name}.json")
    return commands


def LATTICE_YOSYS_COMMANDS(
    vhdl_files_texts, top_entity_name, is_ice40, is_function_top
):
    """The Yosys script for an iCE40 or ECP5 top, one command per line.

    nextpnr-ice40 has no out-of-context mode: it gives every port bit of the
    top a package pin, and a wide function has more of them than a small
    package has pins. So the top that times one function between registers
    (is_function_top) loses its ports before the netlist is written, as in
    XC7_YOSYS_COMMANDS. nextpnr-ecp5 is run --out-of-context instead
    (PART_TO_CMD_LINE_OPTS). A whole design's top keeps its ports.
    """
    if is_ice40:
        synth = "synth_ice40 -abc9 -dsp"
    else:
        synth = "synth_ecp5 -abc9 -nowidelut"
    commands = [
        f"ghdl --std=08 -frelaxed {vhdl_files_texts} -e {top_entity_name}",
        f"{synth} -top {top_entity_name}",
    ]
    if is_ice40 and is_function_top:
        commands.append(f"delete -port {top_entity_name}")
    commands.append(f"write_json {top_entity_name}.json")
    commands.append(f"write_edif -top {top_entity_name} {top_entity_name}.edf")
    return commands


def BITSTREAM_FILES(part):
    """What a --pins build writes, relative to the top's output directory, the
    bitstream last. Empty for a part whose open flow stops at place and route
    (SYN.CHECK_BITSTREAM_TARGET)."""
    top = SYN.TOP_LEVEL_MODULE
    if IS_XC7_PART(part):
        return (f"{top}.fasm", f"{top}.frames", f"{top}.bit")
    if SYN.PART_IS_ICE40(part):
        return (f"{top}.asc", f"{top}.bin")
    return ()


def CHECK_BITSTREAM_TOOLS(part):
    """Raise when a program or database that turns `part`'s place and route result
    into a bitstream is missing."""
    if IS_XC7_PART(part):
        GET_XC7_BITSTREAM_TOOLS_AND_DB(part)
    else:
        GET_ICEPACK_PATH()


def GET_ICEPACK_PATH():
    """Project IceStorm's icepack, beside nextpnr in the OSS CAD Suite, else on PATH."""
    beside_nextpnr = os.path.join(NEXTPNR_BIN_PATH or "", ICEPACK_EXE)
    if NEXTPNR_BIN_PATH and os.path.exists(beside_nextpnr):
        return beside_nextpnr
    on_path = GET_TOOL_PATH(ICEPACK_EXE)
    if on_path is None:
        raise Exception(
            "icepack not found: an iCE40 --pins build needs it to write the "
            "bitstream. It is part of the OSS CAD Suite."
        )
    return on_path


def GET_XC7_BITSTREAM_TOOLS_AND_DB(part_str):
    """Resolve all Project X-Ray inputs needed after XC7 place-and-route.

    Kept as one preflight so a --pins build can fail before spending time in
    synthesis/P&R, while GENERATE_BITSTREAM also calls it for the paths.
    """
    fasm2frames = GET_XC7_TOOL_PATH(XC7_FASM2FRAMES_EXE)
    frames2bit = GET_XC7_TOOL_PATH(XC7_FRAMES2BIT_EXE)
    missing = []
    if fasm2frames is None:
        missing.append(XC7_FASM2FRAMES_EXE)
    if frames2bit is None:
        missing.append(XC7_FRAMES2BIT_EXE)

    architecture_db = GET_XC7_PRJXRAY_DB_DIR(part_str)
    if architecture_db is None:
        missing.append("Project X-Ray database")

    part_name = part_str.lower()
    part_yaml = None
    if architecture_db is not None:
        part_yaml = os.path.join(architecture_db, part_name, "part.yaml")
        if not os.path.isfile(part_yaml):
            missing.append("Project X-Ray part file " + part_yaml)

    if missing:
        raise Exception(
            "OpenXC7 bitstream prerequisites incomplete for "
            + part_str
            + ": missing "
            + ", ".join(missing)
            + ". Put the conversion tools/database below OPENXC7, or put the "
            + "tools on PATH and set PRJXRAY_DB_DIR."
        )
    return fasm2frames, frames2bit, architecture_db, part_yaml


# Derive cmd line options from part
def PART_TO_CMD_LINE_OPTS(part_str, is_final_top=False):
    opts = ""
    if part_str.lower().startswith("lfe5u"):
        # Ex. LFE5UM5G-85F-8BG756C
        toks = part_str.split("-")
        part = toks[0]
        size = toks[1]
        pkg = toks[2]
        """
    --12k                             set device type to LFE5U-12F
    --25k                             set device type to LFE5U-25F
    --45k                             set device type to LFE5U-45F
    --85k                             set device type to LFE5U-85F
    --um-25k                          set device type to LFE5UM-25F
    --um-45k                          set device type to LFE5UM-45F
    --um-85k                          set device type to LFE5UM-85F
    --um5g-25k                        set device type to LFE5UM5G-25F
    --um5g-45k                        set device type to LFE5UM5G-45F
    --um5g-85k                        set device type to LFE5UM5G-85F
    --package arg                     select device package (defaults to 
                                      CABGA381)
    --speed arg                       select device speedgrade (6, 7 or 8)
    """
        opts = ""
        opts += "--"
        if part == "LFE5UM":
            opts += "um-"
        elif part == "LFE5UM5G":
            opts += "um5g-"

        size_num = size.strip("F")
        opts += size_num + "k "

        speed_num = pkg[0]
        opts += "--speed " + speed_num + " "
        opts += "--out-of-context"

    elif part_str.lower().startswith("ice"):
        # Ex. ICE40UP5K-SG48
        toks = part_str.split("-")
        part = toks[0]
        pkg = toks[1]
        """
    --lp384                           set device type to iCE40LP384
    --lp1k                            set device type to iCE40LP1K
    --lp4k                            set device type to iCE40LP4K
    --lp8k                            set device type to iCE40LP8K
    --hx1k                            set device type to iCE40HX1K
    --hx4k                            set device type to iCE40HX4K
    --hx8k                            set device type to iCE40HX8K
    --up3k                            set device type to iCE40UP3K
    --up5k                            set device type to iCE40UP5K
    --u1k                             set device type to iCE5LP1K
    --u2k                             set device type to iCE5LP2K
    --u4k                             set device type to iCE5LP4K
    """
        if part_str.upper().startswith("ICE40LP384"):
            opts += "--lp384"
        elif part_str.upper().startswith("ICE40LP1K"):
            opts += "--lp1k"
        elif part_str.upper().startswith("ICE40LP4K"):
            opts += "--lp4k"
        elif part_str.upper().startswith("ICE40LP8K"):
            opts += "--lp8k"
        elif part_str.upper().startswith("ICE40HX1K"):
            opts += "--hx1k"
        elif part_str.upper().startswith("ICE40HX4K"):
            opts += "--hx4k"
        elif part_str.upper().startswith("ICE40HX8K"):
            opts += "--hx8k"
        elif part_str.upper().startswith("ICE40UP3K"):
            opts += "--up3k"
        elif part_str.upper().startswith("ICE40UP5K"):
            opts += "--up5k"
        elif part_str.upper().startswith("ICE5LP1K"):
            opts += "--u1k"
        elif part_str.upper().startswith("ICE5LP2K"):
            opts += "--u2k"
        elif part_str.upper().startswith("ICE5LP4K"):
            opts += "--u4k"

        if is_final_top:
            # A port that the pin file leaves out is an error, not a pin of
            # nextpnr's choice: the board may drive that pin.
            opts += " --package " + pkg.lower()
        else:
            opts += " --pcf-allow-unconstrained"

    return opts


# Convert nextpnr style paths with . /
def NODE_TO_ELEM(node_str):
    # Struct dot is "\."  ?
    node_str = node_str.replace("\\.", "|")
    # Regualr modules is .
    node_str = node_str.replace(".", "/")
    # Fix structs
    node_str = node_str.replace("|", ".")
    # print("node_str",node_str)
    return node_str


class ParsedTimingReport:
    def __init__(self, syn_output):
        self.orig_text = syn_output
        import re

        self.ram_resources = {
            name: int(count)
            for name, count in re.findall(
                r"Info:\s+(DP16KD|TRELLIS_SLICE|TRELLIS_FF|LUT4):\s+(\d+)/", syn_output
            )
        }
        for label, key in (("Total LUT4s", "LUT4"), ("Total DFFs", "DFF")):
            match = re.search(r"Info:\s+" + label + r":\s+(\d+)/", syn_output)
            if match:
                self.ram_resources[key] = int(match[1])
        # Clocks reported once at end
        clock_to_act_tar_mhz = {}
        tok1 = "Max frequency for clock"
        for line in syn_output.split("\n"):
            if tok1 in line:
                clk_str = line.split(tok1, 1)[1]
                # Synthesized clock net names may themselves contain colons
                # (for example Yosys auto names). The final colon is the
                # delimiter before nextpnr's frequency text.
                clk_name, freqs_str = clk_str.rsplit(":", 1)
                clk_name = clk_name.strip().strip("'")
                # print("clk_str",clk_str)
                # print("freqs_str",freqs_str)
                actual_mhz = float(freqs_str.split("MHz")[0])
                target_mhz = float(freqs_str.split("at ")[1].replace(" MHz)", ""))
                # print(clk_name, actual_mhz, target_mhz)
                clock_to_act_tar_mhz[clk_name] = (actual_mhz, target_mhz)

        # nextpnr-xilinx times each clock on the net past its IBUF/BUFG, named
        # by synthesis (ex. main_0clk_1234.clk), where nextpnr-ecp5 reports the
        # constrained clock port (clk_25p0). It logs how each such net got its
        # constraint:
        #   Info: constraining clock net 'clk_25p0' to 25.00 MHz
        #   Info:     derived 25.0 MHz for net 'main_0clk_1234.clk' (through BUFG ...)
        # Report a derived net under the constrained clock with its frequency
        # (derived is rounded to 0.1 MHz), if exactly one constrained clock has it.
        constrained_mhz = {
            name: float(mhz)
            for name, mhz in re.findall(
                r"Info: constraining clock net '([^']+)' to ([0-9.]+) MHz", syn_output
            )
        }
        clock_aliases = {}
        for mhz, net in re.findall(
            r"Info:\s+derived ([0-9.]+) MHz for net '([^']+)'", syn_output
        ):
            sources = [
                name
                for name, constrained in constrained_mhz.items()
                if abs(constrained - float(mhz)) <= 0.05 + 1e-6
            ]
            if len(sources) == 1:
                clock_aliases[net] = sources[0]
        # nextpnr-ecp5 merges a constrained clock net that only renames a
        # top-level input (a clock bound to a pin: clk_125p0_eth_rx <=
        # ETH_RX_CLK(0)) into the input's net, and reports the clock by the
        # input's name:
        #   Info: constraining clock net 'clk_125p0_eth_rx' to 125.00 MHz
        #   Info: Max frequency for clock 'ETH_RX_CLK': 239.35 MHz (PASS at 125.00 MHz)
        # Report it under the constrained name, if exactly one constrained
        # clock that nextpnr does not report has its target frequency (to
        # 0.1%: nextpnr rounds the period, an 85 MHz goal reads 85.01 MHz).
        unreported = [n for n in constrained_mhz if n not in clock_to_act_tar_mhz]
        for clk_name, (_actual_mhz, target_mhz) in clock_to_act_tar_mhz.items():
            if clk_name in constrained_mhz or clk_name in clock_aliases:
                continue
            sources = [
                name
                for name in unreported
                if abs(constrained_mhz[name] - target_mhz)
                <= 0.001 * constrained_mhz[name] + 0.005
            ]
            if len(sources) == 1:
                clock_aliases[clk_name] = sources[0]

        self.path_reports = {}
        self.diagnostic_paths = []
        reported_net = {}  # path_reports key -> the clock net nextpnr named
        PATH_SPLIT = "Info: Critical path report for "
        maybe_path_texts = syn_output.split(PATH_SPLIT)
        for path_text in maybe_path_texts:
            if "ns logic" not in path_text:
                continue
            path_report = PathReport(path_text)
            if "(posedge -> posedge)" not in path_text:
                path_report.scope = "cross_domain"
                if path_report.clock_relationship is None:
                    path_report.clock_relationship = "cross_domain_or_async"
                self.diagnostic_paths.append(path_report)
                continue
            path_report.scope = "clock_worst"
            path_report.check_type = "setup"
            path_report.launch_clock = path_report.tool_clock_name
            path_report.capture_clock = path_report.tool_clock_name
            path_report.launch_edge = "rise"
            path_report.capture_edge = "rise"
            path_report.clock_relationship = "same_clock"
            # Set things only parsed once not per report
            path_report.path_delay_ns = (
                1000.0 / clock_to_act_tar_mhz[path_report.tool_clock_name][0]
            )
            path_report.frequency_mhz = clock_to_act_tar_mhz[
                path_report.tool_clock_name
            ][0]
            # Lolz really slow clocks come back as zero
            # nextpnr reports with two decimals 0.00 MHz
            tar_mhz = clock_to_act_tar_mhz[path_report.tool_clock_name][1]
            if tar_mhz < 0.01:
                tar_mhz = 0.01
            # Save in dict, under the constrained clock's name when known
            net = path_report.tool_clock_name
            path_report.target_mhz = (
                tar_mhz if net in constrained_mhz or net in clock_aliases else None
            )
            path_report.source_ns_per_clock = 1000.0 / tar_mhz
            path_report.requirement_ns = path_report.source_ns_per_clock
            key = clock_aliases.get(net, net)
            path_report.path_group = key
            prev = self.path_reports.get(key)
            if (
                prev is not None
                and reported_net[key] != net
                and prev.path_delay_ns >= path_report.path_delay_ns
            ):
                # Another derived net of the same clock was slower
                continue
            self.path_reports[key] = path_report
            reported_net[key] = net

        if len(self.path_reports) == 0:
            print("Bad synthesis log?:", syn_output)
            sys.exit(-1)

        # Evidence for reports only, from _APPEND_REGISTER_TIMING
        self.register_inputs = []
        registers, path_cells = {}, {}
        for line in syn_output.splitlines():
            kind, *cols = line.split("\t")
            if kind == "PYPELINEC_REGISTER_NAME" and len(cols) == 4:
                registers[cols[0]] = cols[1:]
            elif kind == "PYPELINEC_PATH_CELL" and len(cols) == 3:
                path_cells[cols[0]] = cols[1:]
            elif kind == "PYPELINEC_REGISTER_INPUT" and len(cols) == 7:
                clock, delay, count, cell, cell_type, pin, name = cols
                self.register_inputs.append(
                    {
                        "clock": clock_aliases.get(clock, clock),
                        "delay_ns": float(delay),
                        "count": int(count),
                        "cell": cell,
                        "cell_type": cell_type,
                        "pin": pin,
                        "name": name,
                    }
                )
        for path_report in self.path_reports.values():
            for end in ("start", "end"):
                cell = getattr(path_report, end + "_cell_name")
                if cell in registers:
                    cell_type, name, length = registers[cell]
                    # Not start_cell_type: AUTO_MULTI_CYCLE acts on that one.
                    setattr(path_report, end + "_report_cell_type", cell_type or None)
                    setattr(path_report, end + "_aliases", [name] if name else [])
                    if int(length) > 1:
                        setattr(
                            path_report, end + "_shift_register_length", int(length)
                        )
            for step in path_report.path_elements:
                # Not delay_type: AUTO_FSM acts on that one.
                cell = step.get("cell")
                if cell in registers:
                    step["reported_cell_type"] = registers[cell][0] or None
                elif cell in path_cells:
                    cell_type, name = path_cells[cell]
                    step["reported_cell_type"] = cell_type or None
                    if name:
                        step["design_name"] = name


@functools.lru_cache(maxsize=None)
def _NEXTPNR_REPORT_ARGS(nextpnr_exe, report_file):
    """Options for a JSON report with the delay to every register input. Empty
    where nextpnr can't write one: nextpnr-xilinx, and releases before 0.2."""
    try:
        listed = subprocess.run(
            [nextpnr_exe, "--help"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=30,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    if b"--detailed-timing-report" not in listed:
        return ""
    return f" --report {shlex.quote(report_file)} --detailed-timing-report"


class NetlistNames:
    """The design's names for the cells of a routed design, from Yosys's netlist.

    A net has a name in every function it passes through, and nextpnr's log uses
    whichever Yosys gave the cell. `names` is the build's SYN.TimingNames.
    """

    def __init__(self, netlist_path, names):
        with open(netlist_path) as f:
            modules = json.load(f)["modules"]
        top = next(
            module
            for module in modules.values()
            if int(str(module.get("attributes", {}).get("top", "0")), 2)
        )
        self.names = names
        self.cells = top["cells"]
        self.net_names = {}  # net -> every name the design has for it
        for name, row in top["netnames"].items():
            if row.get("hide_name"):
                continue
            whole = not name.endswith(".manual_registers_r")
            for i, bit in enumerate(row["bits"]):
                self.net_names.setdefault(bit, []).append(
                    name if whole else names.raw_hdl_stage(name, i, len(row["bits"]))
                )
        self.stored_in = {}  # net -> the registers' output nets it is the data input of
        for cell in self.cells.values():
            pins = cell["connections"]
            if "D" in pins and "Q" in pins:
                self.stored_in.setdefault(pins["D"][0], []).append(pins["Q"][0])
        self._registers = {}  # cell -> register()

    def cell(self, name):
        """The netlist's cell behind one of the routed design, or None."""
        # nextpnr-ice40 packs a LUT and the register it feeds as LUT_LC, a
        # register alone as REGISTER_DFFLC, a memory as NAME_RAM.
        packed = re.sub(r"_(DFFLC|LC|RAM)$", "", name)
        return self.cells.get(name) or self.cells.get(packed)

    def _names_of(self, nets):
        return [name for net in nets for name in self.net_names.get(net, ())]

    def register(self, name):
        """(primitive, net name of the design's register) of a cell."""
        if name not in self._registers:
            cell = self.cell(name)
            found = "", ""
            if cell is not None:
                pins = cell["connections"]
                if "Q" in pins:
                    nets = [pins["Q"][0]]
                else:
                    nets = self.stored_in.get(next(iter(pins.get("O") or ()), None), [])
                register = self.names.register_name(self._names_of(nets))
                found = cell["type"], register or ""
            self._registers[name] = found
        return self._registers[name]

    def shift_register_length(self, name):
        """How many registers in a row a cell holds. An SRL16E or SRLC32E has several:
        its constant address picks the one that drives Q."""
        cell = self.cell(name)
        if cell is None or not cell["type"].startswith("SRL"):
            return 1
        pins = cell["connections"]
        address = pins.get("A") or [pins[f"A{i}"][0] for i in range(4)]
        return 1 + sum(1 << i for i, bit in enumerate(address) if bit == "1")

    def logic(self, name):
        """(primitive, net name of the design's call that computes it) of a cell."""
        cell = self.cell(name)
        if cell is None:
            # nextpnr adds LUTs that only pass a net on to a carry chain.
            return ("LUT" if re.search(r"\$LUT\$\d+$", name) else ""), ""
        nets = [
            net
            for pin, nets in cell["connections"].items()
            if cell["port_directions"][pin] == "output"
            for net in nets
        ]
        return cell["type"], self.names.logic_name(self._names_of(nets)) or ""


def _APPEND_REGISTER_TIMING(log_path, netlist_path, report_path, names):
    """Add to a whole design's log what its text leaves out: the design's names
    for the registers and logic on each reported path, their primitives, and the
    slowest arrival at every register input. In the log, so that a reused one has
    them too.

    Evidence for reports only (PathReport's start/end aliases, its steps'
    design_name and reported_cell_type, and ParsedTimingReport.register_inputs).
    """
    with open(log_path) as f:
        log_text = f.read()
    netlist = NetlistNames(netlist_path, names)
    lines = []
    ends, cells = set(), set()
    for path in ParsedTimingReport(log_text).path_reports.values():
        ends.update((path.start_cell_name, path.end_cell_name))
        cells.update(step.get("cell") for step in path.path_elements)
    for cell in sorted(filter(None, ends)):
        lines.append(
            "\t".join(
                [
                    "PYPELINEC_REGISTER_NAME",
                    cell,
                    *netlist.register(cell),
                    str(netlist.shift_register_length(cell)),
                ]
            )
        )
    for cell in sorted(filter(None, cells - ends)):
        lines.append("\t".join(["PYPELINEC_PATH_CELL", cell, *netlist.logic(cell)]))
    if os.path.exists(report_path):
        with open(report_path) as f:
            report = json.load(f)
        os.remove(report_path)  # tens of MB for a large design
        slowest = {}
        for net in report.get("detailed_net_timings", ()):
            for end in net["endpoints"]:
                # Setup paths of one clock, as in the log's critical paths
                if net["event"] != end["event"] or "posedge " not in end["event"]:
                    continue
                kind, name = netlist.register(end["cell"])
                clock = end["event"].removeprefix("posedge ")
                # One line for all bits of a register's data, enable or reset,
                # and for each input of a cell the design has no name for.
                control = end["port"] in ("CE", "CEN", "LSR", "SR") or not name
                key = clock, name or end["cell"], end["port"] if control else ""
                rows = slowest.setdefault(key, {})
                # An iCE40 cell has a delay for every input of its LUT.
                rows[end["cell"]] = max(
                    rows.get(end["cell"], (0.0,)),
                    (max(end["delay"]), end["cell"], kind, end["port"], name),
                )
        for (clock, *_key), rows in sorted(slowest.items()):
            delay, *rest = max(rows.values())
            lines.append(
                "\t".join(
                    [
                        "PYPELINEC_REGISTER_INPUT",
                        clock,
                        f"{delay:.3f}",
                        str(len(rows)),
                        *rest,
                    ]
                )
            )
    with open(log_path, "a") as f:
        f.write("\n" + "\n".join(lines) + "\n")


def _OPEN_TOOLS_PARSE_ENDPOINT(text):
    name = text.strip().split()[0] if text.strip() else ""
    cell, dot, pin = name.rpartition(".")
    return {"name": name, "cell": cell if dot else name, "pin": pin if dot else None}


class PathReport:
    def __init__(self, path_report_text):
        self.path_delay_ns = None  # nanoseconds, set by ParsedTimingReport
        self.frequency_mhz = None
        self.target_mhz = None
        self.source_ns_per_clock = None
        self.requirement_ns = None
        self.path_group = None  # Constrained clock, after alias resolution
        self.tool_clock_name = None
        self.scope = None
        self.check_type = None
        self.launch_clock = None
        self.capture_clock = None
        self.launch_edge = None
        self.capture_edge = None
        self.clock_relationship = None
        self.netlist_resources = set()
        self.start_reg_name = None
        self.end_reg_name = None
        # Legacy sweep names remain the first and last routed nets.
        self.start_net_name = None
        self.end_net_name = None
        self.start_cell_name = None
        self.start_pin_name = None
        self.end_cell_name = None
        self.end_pin_name = None
        self.launch_clock_to_q_ns = None
        self.setup_ns = None
        self.last_sink = None
        self.endpoint_consistency = None
        self.path_elements = []
        self.coverage_status = {"steps": "complete"}
        self.logic_includes_endpoints = True
        self.step_precision_ns = 0.01

        in_netlist_resources = False
        number = r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))"
        typed_row = re.compile(
            r"Info:\s*(clk-to-q|routing|logic|setup)\s+"
            + number
            + r"\s+"
            + number
            + r"\s+(Source|Net)\s+(.+)$"
        )
        older_row = re.compile(
            r"Info:\s*" + number + r"\s+" + number + r"\s+(Source|Setup|Net)\s+(.+)$"
        )
        for line in path_report_text.split("\n"):
            if "(posedge -> posedge)" in line:
                match = re.search(r"clock '([^']+)'", line)
                if match:
                    self.tool_clock_name = match.group(1)
            elif "cross-domain path" in line:
                match = re.search(r"cross-domain path '([^']+)' -> '([^']+)'", line)
                if match:
                    self.launch_clock, self.capture_clock = match.groups()
                    self.clock_relationship = (
                        "asynchronous"
                        if "<async>" in self.capture_clock
                        else "cross_domain"
                    )
                    self.check_type = "cross_domain"
            typed = typed_row.match(line)
            older = older_row.match(line) if typed is None else None
            if typed is not None:
                kind, increment, arrival, source_kind, resource = typed.groups()
            elif older is not None:
                increment, arrival, source_kind, resource = older.groups()
                kind = {"Source": "source", "Setup": "setup", "Net": "routing"}[
                    source_kind
                ]
            else:
                kind = None
            if kind is not None:
                increment = float(increment)
                arrival = float(arrival)
                raw_resource = resource.strip()
                if source_kind == "Net":
                    net_name = re.split(r"\s+(?:budget|\()", raw_resource, maxsplit=1)[
                        0
                    ]
                    element = {
                        "kind": "routing" if kind == "routing" else kind,
                        "resource_kind": "net",
                        "resource": net_name,
                        "increment_ns": increment,
                        "arrival_ns": arrival,
                        "raw": raw_resource,
                    }
                    self.netlist_resources.add(NODE_TO_ELEM(net_name))
                    if self.start_net_name is None:
                        self.start_net_name = net_name
                        self.start_reg_name = NODE_TO_ELEM(net_name)
                    self.end_net_name = net_name
                    self.end_reg_name = NODE_TO_ELEM(net_name)
                    in_netlist_resources = True
                else:
                    endpoint = _OPEN_TOOLS_PARSE_ENDPOINT(raw_resource)
                    element = {
                        "kind": kind,
                        "resource_kind": "cell_pin",
                        "resource": endpoint["name"],
                        "cell": endpoint["cell"],
                        "pin": endpoint["pin"],
                        "increment_ns": increment,
                        "arrival_ns": arrival,
                    }
                    if kind in ("clk-to-q", "source") and self.start_cell_name is None:
                        self.start_cell_name = endpoint["cell"]
                        self.start_pin_name = endpoint["pin"]
                        self.launch_clock_to_q_ns = increment
                    if kind == "setup":
                        self.end_cell_name = endpoint["cell"]
                        self.end_pin_name = endpoint["pin"]
                        self.setup_ns = increment
                    in_netlist_resources = False
                self.path_elements.append(element)
            if in_netlist_resources and " Sink " in line:
                sink = _OPEN_TOOLS_PARSE_ENDPOINT(line.split(" Sink ", 1)[1])
                self.last_sink = sink
                if self.path_elements:
                    self.path_elements[-1]["sink"] = sink
            if "ns logic," in line and "ns routing" in line:
                match = re.search(
                    r"([-+]?\d+(?:\.\d+)?) ns logic,\s*"
                    r"([-+]?\d+(?:\.\d+)?) ns routing",
                    line,
                )
                if match:
                    self.logic_delay = float(match.group(1))
                    self.routing_delay_ns = float(match.group(2))
            # Older versions used the same row layout under "curr total".
            if "curr total" in line:
                in_netlist_resources = True

        if not self.path_elements:
            self.coverage_status = {"steps": "empty_unverified"}
        if self.path_elements and self.path_elements[0]["kind"] == "source":
            # Older tables lack the type column. The initial Source launches data.
            self.path_elements[0]["phase"] = "launch"
        if self.end_cell_name is not None and self.last_sink is not None:
            self.endpoint_consistency = (
                "match"
                if self.end_cell_name.lower() == self.last_sink["cell"].lower()
                and self.end_pin_name == self.last_sink["pin"]
                else "mismatch"
            )
        elif self.end_cell_name is not None:
            self.endpoint_consistency = "setup_endpoint_only"
        else:
            self.endpoint_consistency = "unavailable"


def _CACHE_TOOL_PATHS(part, is_xc7):
    """Executables (and the XC7 chipdb) whose installation identifies a run
    for SYN.SYNTHESIS_INPUT_MANIFEST. Missing tools are recorded as missing, not raised here:
    a run raises if it actually needs one."""
    paths = [os.path.join(YOSYS_BIN_PATH or "", "yosys")]
    if GHDL_BIN_PATH:
        paths.append(os.path.join(GHDL_BIN_PATH, "ghdl"))
    if is_xc7:
        paths.append(GET_XC7_TOOL_PATH(XC7_NEXTPNR_EXE))
        paths.append(GET_XC7_CHIPDB_PATH(part))
    else:
        exe_ext = "ice40" if part.lower().startswith("ice") else "ecp5"
        paths.append(os.path.join(NEXTPNR_BIN_PATH or "", "nextpnr-" + exe_ext))
    return paths


# Returns parsed timing report
def SYN_AND_REPORT_TIMING(
    inst_name,
    Logic,
    parser_state,
    TimingParamsLookupTable,
    total_latency=None,
    hash_ext=None,
    use_existing_log_file=True,
    is_final_top=False,
):
    import AUTO_PIPELINE

    multimain_timing_params = AUTO_PIPELINE.MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = TimingParamsLookupTable
    return SYN_AND_REPORT_TIMING_NEW(
        parser_state,
        multimain_timing_params,
        inst_name,
        total_latency,
        hash_ext,
        use_existing_log_file,
        is_final_top,
    )


# Returns parsed timing report
def SYN_AND_REPORT_TIMING_MULTIMAIN(parser_state, multimain_timing_params):
    return SYN_AND_REPORT_TIMING_NEW(parser_state, multimain_timing_params)


def SYN_AND_REPORT_TIMING_FINAL_TOP(parser_state, multimain_timing_params):
    """Implement and time the already-written board-facing final top.

    SYN.WRITE_FINAL_FILES owns creation of final VHDL. This operation consumes
    those files, runs synthesis/place-and-route with the board's pins, and
    leaves the implementation (XC7 FASM, iCE40 .asc) on disk;
    bitstream-format conversion remains a separate backend step.
    """
    return SYN_AND_REPORT_TIMING_NEW(
        parser_state,
        multimain_timing_params,
        use_existing_log_file=False,
        is_final_top=True,
    )


# iCE40 whole-design netlists that this process synthesized for its timing runs:
# netlist path -> the VHDL files it was made from, besides the top entity's
_TIMED_NETLIST_SOURCES = {}


def _VHDL_FILES_BESIDES_TOP(vhdl_files_texts, top_entity_name):
    top_file = top_entity_name + VHDL.VHDL_FILE_EXT
    return [
        path for path in vhdl_files_texts.split() if os.path.basename(path) != top_file
    ]


def _TIMED_NETLIST_FOR_FINAL_TOP(
    parser_state, output_directory, hash_ext, vhdl_files_texts, top_entity_name
):
    """The timing run's iCE40 netlist when it is also the final top's, else None.

    An iCE40 timing run has normal I/O buffers, so its netlist differs from the
    final top's only in the registers it adds to @MAIN arguments and return values
    and in black boxes. Only a netlist this process wrote counts: a reused timing
    log says nothing about the netlist beside it.
    """
    netlist = f"{output_directory}/{SYN.TOP_LEVEL_MODULE}{hash_ext}.json"
    mains = [parser_state.LogicInstLookupTable[main] for main in parser_state.main_mhz]
    if any(main.inputs or main.outputs for main in mains):
        return None
    if parser_state.func_marked_blackbox:
        return None
    sources = _VHDL_FILES_BESIDES_TOP(vhdl_files_texts, top_entity_name)
    if _TIMED_NETLIST_SOURCES.get(netlist) != sources:
        return None
    return netlist


# MULTIMAIN OR SINGLE INSTANCE
# Returns parsed timing report
def SYN_AND_REPORT_TIMING_NEW(
    parser_state,
    multimain_timing_params,
    inst_name=None,
    total_latency=None,
    hash_ext=None,
    use_existing_log_file=True,
    is_final_top=False,
):
    is_xc7 = IS_XC7_PART(parser_state.part)

    # Single inst
    if inst_name:
        Logic = parser_state.LogicInstLookupTable[inst_name]

        # Timing params for this logic
        timing_params = multimain_timing_params.TimingParamsLookupTable[inst_name]

        # First create syn/imp directory for this logic
        output_directory = SYN.GET_OUTPUT_DIRECTORY(Logic)

        # Set log path
        if hash_ext is None:
            hash_ext = timing_params.GET_HASH_EXT(
                multimain_timing_params.TimingParamsLookupTable, parser_state
            )
        if total_latency is None:
            total_latency = timing_params.GET_TOTAL_LATENCY(
                parser_state, multimain_timing_params.TimingParamsLookupTable
            )
        entity_file_ext = "_" + str(total_latency) + "CLK" + hash_ext
        log_file_name = "open_tools" + entity_file_ext + ".log"
    else:
        # Multimain
        # First create directory for this logic
        output_directory = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE

        # Set log path
        # Hash for multi main is just hash of main pipes
        hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)
        log_file_name = (
            "open_tools_final.log" if is_final_top else "open_tools" + hash_ext + ".log"
        )

    if not os.path.exists(output_directory):
        os.makedirs(output_directory)

    nextpnr_seed = int(os.environ.get("PYPELINEC_OPEN_TOOLS_SEED", "1"))
    if nextpnr_seed < 1:
        raise ValueError("PYPELINEC_OPEN_TOOLS_SEED must be a positive integer")
    if nextpnr_seed != 1:
        log_file_name = log_file_name[:-4] + f"_seed{nextpnr_seed}.log"
    log_path = output_directory + "/" + log_file_name

    if (is_final_top or YOSYS_JSON_ONLY) and os.path.exists(log_path):
        # Always re-run (never cached, below), and the script appends (&>>):
        # start from an empty log so a run never parses an earlier run's report.
        os.remove(log_path)

    # Render this run's inputs first: whether a log may be reused depends on
    # them (SYN.REUSE_SYNTHESIS_LOG)
    if inst_name:
        VHDL.WRITE_LOGIC_ENTITY(
            inst_name,
            Logic,
            output_directory,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
        )
        VHDL.WRITE_LOGIC_TOP(
            inst_name,
            Logic,
            output_directory,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
        )
    else:
        # The final implementation builds the board-facing top that
        # SYN.WRITE_FINAL_FILES already wrote, not a hashed characterization top.
        if not is_final_top:
            VHDL.WRITE_MULTIMAIN_TOP(
                parser_state, multimain_timing_params, False
            )

    # Constraints
    # Write clock xdc and include it
    constraints_filepath = SYN.WRITE_CLK_CONSTRAINTS_FILE(
        multimain_timing_params, parser_state, inst_name
    )
    clk_to_mhz, constraints_filepath = SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(
        parser_state, inst_name
    )

    # Which vhdl files?
    vhdl_files_texts, top_entity_name = SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP(
        multimain_timing_params, parser_state, inst_name, is_final_top
    )

    # The final implementation produces the user bitstream and must not be
    # silently replaced by a cached characterization/multimain result. A
    # --yosys_json run exists to write its netlist, which a reused log (above
    # all one from the --syn_cache store) would not; it always runs too.
    manifest = None
    log_text = None
    if not YOSYS_JSON_ONLY:
        manifest = SYN.SYNTHESIS_INPUT_MANIFEST(
            "open_tools",
            parser_state.part,
            top_entity_name,
            vhdl_files_texts,
            [constraints_filepath],
            tool_paths=_CACHE_TOOL_PATHS(parser_state.part, is_xc7),
            recipe_modules=[sys.modules[__name__]],
            extra={"nextpnr_seed": nextpnr_seed},
        )
        if not is_final_top:
            log_text = SYN.REUSE_SYNTHESIS_LOG(
                "open_tools", log_path, manifest, use_existing_log_file
            )
    cache_hit = log_text is not None
    if not cache_hit:
        if GHDL_PREFIX is None:
            raise Exception("ghdl not installed?")
        if YOSYS_BIN_PATH is None:
            raise Exception("yosys not installed?")
        if is_xc7:
            nextpnr_exe = GET_XC7_TOOL_PATH(XC7_NEXTPNR_EXE)
            chipdb_path = GET_XC7_CHIPDB_PATH(parser_state.part)
            if nextpnr_exe is None:
                raise Exception("nextpnr-xilinx not installed? Put it on PATH.")
            if chipdb_path is None:
                raise Exception(
                    "No nextpnr-xilinx chipdb "
                    + XC7_CHIPDB_NAME(parser_state.part)
                    + " for "
                    + parser_state.part
                    + ". Put it in the OPENXC7 chipdb directory, or set "
                    "OPENXC7_CHIPDB to the chipdb file or its directory."
                )
        elif NEXTPNR_BIN_PATH is None:
            raise Exception("nextpnr not installed?")

        # A single shell script build .sh
        m_ghdl = GET_GHDL_PLUGIN_FLAGS()
        optional_router2 = ""  # Always default router for now...
        # optional_router2 = "--router router2"
        # if inst_name:
        #    # Dont use router two for small single instances
        #    # Only use router two for multi main top level no inst_name
        #    optional_router2 = ""
        json_file = top_entity_name + ".json"
        sh_file = top_entity_name + ".sh"
        sh_path = output_directory + "/" + sh_file
        f = open(sh_path, "w")
        # -v --debug
        if not YOSYS_JSON_ONLY:
            if is_xc7:
                yosys_script_arg = WRITE_YOSYS_SCRIPT(
                    XC7_YOSYS_COMMANDS(vhdl_files_texts, top_entity_name, is_final_top),
                    output_directory + "/" + top_entity_name + "_yosys.ys",
                )
                f.write(
                    """
#!/usr/bin/env bash
set -e
export GHDL_PREFIX="""
                    + GHDL_PREFIX
                    + f"""
# Elab+Syn (json is output)
{YOSYS_BIN_PATH}/yosys {m_ghdl} {yosys_script_arg} &>> {shlex.quote(log_file_name)}
"""
                )

                xdc_arg = ""
                if is_final_top and SYN.PIN_CONSTRAINTS_FILE:
                    xdc_arg = " --xdc " + shlex.quote(SYN.PIN_CONSTRAINTS_FILE)

                fasm_arg = ""
                if is_final_top:
                    fasm_arg = " --fasm " + shlex.quote(top_entity_name + ".fasm")
                f.write(
                    shlex.quote(nextpnr_exe)
                    + " --chipdb "
                    + shlex.quote(chipdb_path)
                    + xdc_arg
                    + " --json "
                    + shlex.quote(top_entity_name + ".json")
                    + " --pre-pack "
                    + shlex.quote(constraints_filepath)
                    + " --timing-allow-fail --seed "
                    + str(nextpnr_seed)
                    + fasm_arg
                    + " &>> "
                    + shlex.quote(log_file_name)
                    + "\n"
                )

            else:
                # ECP5/iCE40 open-tools flow.
                is_ice40 = SYN.PART_IS_ICE40(parser_state.part)
                exe_ext = "ice40" if is_ice40 else "ecp5"
                report_args = ""
                if inst_name is None:
                    report_args = _NEXTPNR_REPORT_ARGS(
                        f"{NEXTPNR_BIN_PATH}/nextpnr-{exe_ext}",
                        top_entity_name + "_report.json",
                    )
                final_args = ""
                timed_netlist = None
                if is_final_top:  # iCE40 only: BITSTREAM_FILES
                    final_args = (
                        f" --pcf {shlex.quote(SYN.PIN_CONSTRAINTS_FILE)}"
                        f" --asc {top_entity_name}.asc"
                    )
                    timed_netlist = _TIMED_NETLIST_FOR_FINAL_TOP(
                        parser_state,
                        output_directory,
                        hash_ext,
                        vhdl_files_texts,
                        top_entity_name,
                    )
                elif is_ice40 and inst_name is None:
                    _TIMED_NETLIST_SOURCES[f"{output_directory}/{json_file}"] = (
                        _VHDL_FILES_BESIDES_TOP(vhdl_files_texts, top_entity_name)
                    )
                yosys_script_arg = WRITE_YOSYS_SCRIPT(
                    LATTICE_YOSYS_COMMANDS(
                        vhdl_files_texts,
                        top_entity_name,
                        is_ice40,
                        is_function_top=inst_name is not None,
                    ),
                    output_directory + "/" + top_entity_name + "_yosys.ys",
                )
                yosys_text = f"""
# Elab+Syn (json is output) $MODULE -g
{YOSYS_BIN_PATH}/yosys {m_ghdl} {yosys_script_arg} &>> {log_file_name}"""
                if timed_netlist is not None:
                    json_file = os.path.basename(timed_netlist)
                    yosys_text = """
# The timing run's netlist is the final top's: only place and route again"""
                    print(
                        "Reusing the timing run's netlist:", timed_netlist, flush=True
                    )
                f.write(
                    """
#!/usr/bin/env bash
set -e
export GHDL_PREFIX="""
                    + GHDL_PREFIX
                    + yosys_text
                    + f"""
# P&R
{NEXTPNR_BIN_PATH}/nextpnr-"""
                    + exe_ext
                    + " "
                    + PART_TO_CMD_LINE_OPTS(parser_state.part, is_final_top)
                    + " --json "
                    + json_file
                    + " --pre-pack "
                    + constraints_filepath
                    + " --timing-allow-fail "
                    + f" --seed {nextpnr_seed} "
                    + optional_router2
                    + report_args
                    + final_args
                    + " &>> "
                    + log_file_name
                    + """
"""
                )
        else:
            # YOSYS_JSON_ONLY
            yosys_script_arg = WRITE_YOSYS_SCRIPT(
                [
                    f"ghdl --std=08 -frelaxed {vhdl_files_texts} -e {top_entity_name}",
                    f"synth -top {top_entity_name}",
                    f"write_json {top_entity_name}.json",
                ],
                output_directory + "/" + top_entity_name + "_yosys.ys",
            )
            f.write(
                """
# Only output yosys json
#!/usr/bin/env bash
export GHDL_PREFIX="""
                + GHDL_PREFIX
                + f"""
# Elab+Syn (json is output) $MODULE -g
{YOSYS_BIN_PATH}/yosys {m_ghdl} {yosys_script_arg} &>> """
                + log_file_name
                + """
"""
            )
        f.close()

        # Execute the command
        syn_imp_bash_cmd = "bash " + sh_file
        print("Running:", log_path, flush=True)
        GET_SHELL_CMD_OUTPUT(syn_imp_bash_cmd, cwd=output_directory)
        if inst_name is None and not YOSYS_JSON_ONLY:
            try:
                _APPEND_REGISTER_TIMING(
                    log_path,
                    f"{output_directory}/{json_file}",
                    f"{output_directory}/{top_entity_name}_report.json",
                    SYN.TimingNames(
                        parser_state, multimain_timing_params.TimingParamsLookupTable
                    ),
                )
            except Exception as error:
                print(f"WARNING: could not name registers in {log_path}: {error}")
        f = open(log_path, "r")
        log_text = f.read()
        f.close()
        if manifest is not None and not is_final_top:
            SYN.RECORD_SYNTHESIS_LOG("open_tools", log_path, manifest)

        # If just outputting json have to stop now?
        if YOSYS_JSON_ONLY:
            print("Stopping after json output in:", output_directory)
            sys.exit(0)

    return SYN.WITH_TIMING_LOG(
        ParsedTimingReport(log_text), log_path, manifest, cache_hit
    )


def GENERATE_BITSTREAM(parser_state, multimain_timing_params, meets_timing):
    """Write the final FPGA bitstream (--pins) and return the final run's timing report.

    Physical implementation is separate from bitstream-format conversion.
    Implement the final board-facing top after PipelineC's normal final-file
    pass, then, unless meets_timing(report) says that the routed design misses a
    goal, convert the result: iCE40 through icepack, XC7 FASM through Project X-Ray.
    """
    output_directory = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE
    paths = [
        os.path.join(output_directory, name)
        for name in BITSTREAM_FILES(parser_state.part)
    ]
    timing_report = SYN_AND_REPORT_TIMING_FINAL_TOP(
        parser_state, multimain_timing_params
    )
    if not meets_timing(timing_report):
        return timing_report
    if not os.path.isfile(paths[0]):
        raise Exception("The final implementation did not produce: " + paths[0])

    if not IS_XC7_PART(parser_state.part):
        asc_path, bin_path = paths
        subprocess.run([GET_ICEPACK_PATH(), asc_path, bin_path], check=True)
        return timing_report

    fasm_path, frames_path, bit_path = paths
    fasm2frames, frames2bit, architecture_db, part_yaml = (
        GET_XC7_BITSTREAM_TOOLS_AND_DB(parser_state.part)
    )
    part_name = parser_state.part.lower()
    with open(frames_path, "w") as frames_file:
        subprocess.run(
            [
                fasm2frames,
                "--part",
                part_name,
                "--db-root",
                architecture_db,
                fasm_path,
            ],
            cwd=output_directory,
            stdout=frames_file,
            check=True,
        )
    subprocess.run(
        [
            frames2bit,
            "--part_file",
            part_yaml,
            "--part_name",
            part_name,
            "--frm_file",
            frames_path,
            "--output_file",
            bit_path,
        ],
        cwd=output_directory,
        check=True,
    )
    return timing_report


def RENDER_FINAL_TOP_VERILOG(multimain_timing_params, parser_state):
    output_dir = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE
    out_file = f"{output_dir}/{SYN.TOP_LEVEL_MODULE}.v"
    print("Rendering top level Verilog with GHDL/Yosys...", flush=True)
    # Identify tool versions
    if not os.path.exists(f"{GHDL_BIN_PATH}/ghdl"):
        raise Exception("ghdl executable not found!")
    if not os.path.exists(f"{YOSYS_BIN_PATH}/yosys"):
        raise Exception("yosys executable not found!")

    # Write a shell script to execute
    m_ghdl = GET_GHDL_PLUGIN_FLAGS()

    # GHDL --out=verilog produces duplicate wires
    # https://github.com/ghdl/ghdl/issues/2491
    """{GHDL_BIN_PATH}/ghdl synth --std=08 -frelaxed --out=verilog `cat ../vhdl_files.txt` -e {SYN.TOP_LEVEL_MODULE} > {SYN.TOP_LEVEL_MODULE}.v"""
    sh_text = f"""
{GHDL_BIN_PATH}/ghdl -i --std=08 -frelaxed @../vhdl_files.txt && \
{GHDL_BIN_PATH}/ghdl -m --std=08 -frelaxed {SYN.TOP_LEVEL_MODULE} && \
{YOSYS_BIN_PATH}/yosys -g {m_ghdl} -p "ghdl --std=08 -frelaxed {SYN.TOP_LEVEL_MODULE}; proc; opt; fsm; opt; memory; opt; write_verilog {SYN.TOP_LEVEL_MODULE}.v"
"""

    sh_path = output_dir + "/" + "convert_to_verilog.sh"
    f = open(sh_path, "w")
    f.write(sh_text)
    f.close()

    # Run command
    bash_cmd = f"bash {sh_path}"
    print("Conversion script:", sh_path, flush=True)
    log_text = GET_SHELL_CMD_OUTPUT(bash_cmd, cwd=output_dir)
    # print(log_text)
    print(f"Top level Verilog file: {out_file}", flush=True)


def FUNC_IS_PRIMITIVE(func_name):
    if func_name.startswith("ECP5_MUL"):
        return True
    return False


def GET_PRIMITIVE_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    if Logic.func_name.startswith("ECP5_MUL"):
        mul_size_strs = Logic.func_name.replace("ECP5_MUL", "").split("X")
    else:
        raise Exception("TODO other prims!")
    # Assume equal size for now
    if len(mul_size_strs) != 2 or mul_size_strs[0] != mul_size_strs[1]:
        raise Exception("Bad mult size", mul_size_strs)
    width = int(mul_size_strs[0])
    needs_clk = VHDL.LOGIC_NEEDS_CLOCK(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    timing_params = TimingParamsLookupTable[inst_name]

    # IO regs
    n_extra_input_regs = 0
    n_extra_output_regs = 0
    if timing_params._has_input_regs:
        n_extra_input_regs = 1
    if timing_params._has_output_regs:
        n_extra_output_regs = 1

    # Simple mapping of any slicing?
    in_reg = "NONE"
    pipe_reg = "NONE"
    out_reg = "NONE"
    # TODO UPDATE TO USE timing_params._has regs flags
    # 0 slices = comb
    if len(timing_params._slices) == 0:
        pass
    # 1 slice > 50% is output, < means input
    elif len(timing_params._slices) == 1:
        if timing_params._slices[0] > 0.5:
            out_reg = "CLK0"
        else:
            in_reg = "CLK0"
    # 2 slice is in and out
    elif len(timing_params._slices) == 2:
        out_reg = "CLK0"
        in_reg = "CLK0"
    # 3 slice is in,pipline,out regs
    elif len(timing_params._slices) == 3:
        out_reg = "CLK0"
        in_reg = "CLK0"
        pipe_reg = "CLK0"
    else:
        # 4+= determine additions to n_extra_input_regs n_extra_output_regs
        # Start with all 3 pipeline regs and do in,out extra regs evenly
        slice_latency = len(timing_params._slices)
        out_reg = "CLK0"
        in_reg = "CLK0"
        pipe_reg = "CLK0"
        slice_latency -= 3
        while slice_latency > 0:
            if slice_latency > 0:
                n_extra_input_regs += 1
                slice_latency -= 1
            if slice_latency > 0:
                n_extra_output_regs += 1
                slice_latency -= 1

    text = f"""
  component MULT{width}X{width}D is
  generic (
    REG_INPUTA_CLK : string := "NONE";
    REG_INPUTA_CE : string := "CE0";
    REG_INPUTA_RST : string := "RST0";
    --
    REG_INPUTB_CLK : string := "NONE";
    REG_INPUTB_CE : string := "CE0";
    REG_INPUTB_RST : string := "RST0";
    --
    REG_INPUTC_CLK : string := "NONE";
    --reg_inputc_ce : string := "CE0";
    --reg_inputc_rst : string := "RST0";
    --
    REG_PIPELINE_CLK : string := "NONE";
    REG_PIPELINE_CE : string := "CE0";
    REG_PIPELINE_RST : string := "RST0";
    --
    REG_OUTPUT_CLK : string := "NONE";
    --reg_output_ce : string := "CE0";
    --reg_output_rst : string := "RST0";
    --
    CLK0_DIV : string := "ENABLED";
    CLK1_DIV : string := "ENABLED";
    CLK2_DIV : string := "ENABLED";
    CLK3_DIV : string := "ENABLED";
    --
    --highspeed_clk : string := "NONE";
    GSR : string := "ENABLED";
    --Cas_match_reg : string := "FALSE";
    SOURCEB_MODE : string := "B_SHIFT";
    --mult_bypass : string := "DISABLED";
    RESETMODE : string := "SYNC"  );
  port ("""
    if width > 9:
        text += """
    A17 :   in  std_logic;
    A16 :   in  std_logic;
    A15 :   in  std_logic;
    A14 :   in  std_logic;
    A13 :   in  std_logic;
    A12 :   in  std_logic;
    A11 :   in  std_logic;
    A10 :   in  std_logic;
    A9 :   in  std_logic;"""
    text += """
    A8 :   in  std_logic;
    A7 :   in  std_logic;
    A6 :   in  std_logic;
    A5 :   in  std_logic;
    A4 :   in  std_logic;
    A3 :   in  std_logic;
    A2 :   in  std_logic;
    A1 :   in  std_logic;
    A0 :   in  std_logic;"""
    if width > 9:
        text += """
    B17 :   in  std_logic;
    B16 :   in  std_logic;
    B15 :   in  std_logic;
    B14 :   in  std_logic;
    B13 :   in  std_logic;
    B12 :   in  std_logic;
    B11 :   in  std_logic;
    B10 :   in  std_logic;
    B9 :   in  std_logic;"""
    text += """
    B8 :   in  std_logic;
    B7 :   in  std_logic;
    B6 :   in  std_logic;
    B5 :   in  std_logic;
    B4 :   in  std_logic;
    B3 :   in  std_logic;
    B2 :   in  std_logic;
    B1 :   in  std_logic;
    B0 :   in  std_logic;"""
    if width > 9:
        text += """
    C17 :   in  std_logic;
    C16 :   in  std_logic;
    C15 :   in  std_logic;
    C14 :   in  std_logic;
    C13 :   in  std_logic;
    C12 :   in  std_logic;
    C11 :   in  std_logic;
    C10 :   in  std_logic;
    C9 :   in  std_logic;"""
    text += """
    C8 :   in  std_logic;
    C7 :   in  std_logic;
    C6 :   in  std_logic;
    C5 :   in  std_logic;
    C4 :   in  std_logic;
    C3 :   in  std_logic;
    C2 :   in  std_logic;
    C1 :   in  std_logic;
    C0 :   in  std_logic;
    SIGNEDA :   in  std_logic;
    SIGNEDB :   in  std_logic;
    SOURCEA :   in  std_logic;
    SOURCEB :   in  std_logic;
    CLK3 :   in  std_logic;
    CLK2 :   in  std_logic;
    CLK1 :   in  std_logic;
    CLK0 :   in  std_logic;
    CE3 :   in  std_logic;
    CE2 :   in  std_logic;
    CE1 :   in  std_logic;
    CE0 :   in  std_logic;
    RST3 :   in  std_logic;
    RST2 :   in  std_logic;
    RST1 :   in  std_logic;
    RST0 :   in  std_logic;"""
    if width > 9:
        text += """
    --SRIA17 :   in  std_logic;
    --SRIA16 :   in  std_logic;
    --SRIA15 :   in  std_logic;
    --SRIA14 :   in  std_logic;
    --SRIA13 :   in  std_logic;
    --SRIA12 :   in  std_logic;
    --SRIA11 :   in  std_logic;
    --SRIA10 :   in  std_logic;
    --SRIA9 :   in  std_logic;"""
    text += """
    --SRIA8 :   in  std_logic;
    --SRIA7 :   in  std_logic;
    --SRIA6 :   in  std_logic;
    --SRIA5 :   in  std_logic;
    --SRIA4 :   in  std_logic;
    --SRIA3 :   in  std_logic;
    --SRIA2 :   in  std_logic;
    --SRIA1 :   in  std_logic;
    --SRIA0 :   in  std_logic;"""
    if width > 9:
        text += """
    --SRIB17 :   in  std_logic;
    --SRIB16 :   in  std_logic;
    --SRIB15 :   in  std_logic;
    --SRIB14 :   in  std_logic;
    --SRIB13 :   in  std_logic;
    --SRIB12 :   in  std_logic;
    --SRIB11 :   in  std_logic;
    --SRIB10 :   in  std_logic;
    --SRIB9 :   in  std_logic;"""
    text += """
    --SRIB8 :   in  std_logic;
    --SRIB7 :   in  std_logic;
    --SRIB6 :   in  std_logic;
    --SRIB5 :   in  std_logic;
    --SRIB4 :   in  std_logic;
    --SRIB3 :   in  std_logic;
    --SRIB2 :   in  std_logic;
    --SRIB1 :   in  std_logic;
    --SRIB0 :   in  std_logic;"""
    if width > 9:
        text += """
    SROA17 :   out  std_logic;
    SROA16 :   out  std_logic;
    SROA15 :   out  std_logic;
    SROA14 :   out  std_logic;
    SROA13 :   out  std_logic;
    SROA12 :   out  std_logic;
    SROA11 :   out  std_logic;
    SROA10 :   out  std_logic;
    SROA9 :   out  std_logic;"""
    text += """
    SROA8 :   out  std_logic;
    SROA7 :   out  std_logic;
    SROA6 :   out  std_logic;
    SROA5 :   out  std_logic;
    SROA4 :   out  std_logic;
    SROA3 :   out  std_logic;
    SROA2 :   out  std_logic;
    SROA1 :   out  std_logic;
    SROA0 :   out  std_logic;"""
    if width > 9:
        text += """
    SROB17 :   out  std_logic;
    SROB16 :   out  std_logic;
    SROB15 :   out  std_logic;
    SROB14 :   out  std_logic;
    SROB13 :   out  std_logic;
    SROB12 :   out  std_logic;
    SROB11 :   out  std_logic;
    SROB10 :   out  std_logic;
    SROB9 :   out  std_logic;"""
    text += """
    SROB8 :   out  std_logic;
    SROB7 :   out  std_logic;
    SROB6 :   out  std_logic;
    SROB5 :   out  std_logic;
    SROB4 :   out  std_logic;
    SROB3 :   out  std_logic;
    SROB2 :   out  std_logic;
    SROB1 :   out  std_logic;
    SROB0 :   out  std_logic;"""
    if width > 9:
        text += """
    ROA17 :   out  std_logic;
    ROA16 :   out  std_logic;
    ROA15 :   out  std_logic;
    ROA14 :   out  std_logic;
    ROA13 :   out  std_logic;
    ROA12 :   out  std_logic;
    ROA11 :   out  std_logic;
    ROA10 :   out  std_logic;
    ROA9 :   out  std_logic;"""
    text += """
    ROA8 :   out  std_logic;
    ROA7 :   out  std_logic;
    ROA6 :   out  std_logic;
    ROA5 :   out  std_logic;
    ROA4 :   out  std_logic;
    ROA3 :   out  std_logic;
    ROA2 :   out  std_logic;
    ROA1 :   out  std_logic;
    ROA0 :   out  std_logic;"""
    if width > 9:
        text += """
    ROB17 :   out  std_logic;
    ROB16 :   out  std_logic;
    ROB15 :   out  std_logic;
    ROB14 :   out  std_logic;
    ROB13 :   out  std_logic;
    ROB12 :   out  std_logic;
    ROB11 :   out  std_logic;
    ROB10 :   out  std_logic;
    ROB9 :   out  std_logic;"""
    text += """  
    ROB8 :   out  std_logic;
    ROB7 :   out  std_logic;
    ROB6 :   out  std_logic;
    ROB5 :   out  std_logic;
    ROB4 :   out  std_logic;
    ROB3 :   out  std_logic;
    ROB2 :   out  std_logic;
    ROB1 :   out  std_logic;
    ROB0 :   out  std_logic;"""
    if width > 9:
        text += """
    ROC17 :   out  std_logic;
    ROC16 :   out  std_logic;
    ROC15 :   out  std_logic;
    ROC14 :   out  std_logic;
    ROC13 :   out  std_logic;
    ROC12 :   out  std_logic;
    ROC11 :   out  std_logic;
    ROC10 :   out  std_logic;
    ROC9 :   out  std_logic;"""
    text += """
    ROC8 :   out  std_logic;
    ROC7 :   out  std_logic;
    ROC6 :   out  std_logic;
    ROC5 :   out  std_logic;
    ROC4 :   out  std_logic;
    ROC3 :   out  std_logic;
    ROC2 :   out  std_logic;
    ROC1 :   out  std_logic;
    ROC0 :   out  std_logic;"""
    if width > 9:
        text += """
    P35 :   out  std_logic;
    P34 :   out  std_logic;
    P33 :   out  std_logic;
    P32 :   out  std_logic;
    P31 :   out  std_logic;
    P30 :   out  std_logic;
    P29 :   out  std_logic;
    P28 :   out  std_logic;
    P27 :   out  std_logic;
    P26 :   out  std_logic;
    P25 :   out  std_logic;
    P24 :   out  std_logic;
    P23 :   out  std_logic;
    P22 :   out  std_logic;
    P21 :   out  std_logic;
    P20 :   out  std_logic;
    P19 :   out  std_logic;
    P18 :   out  std_logic;"""
    text += (
        """
    P17 :   out  std_logic;
    P16 :   out  std_logic;
    P15 :   out  std_logic;
    P14 :   out  std_logic;
    P13 :   out  std_logic;
    P12 :   out  std_logic;
    P11 :   out  std_logic;
    P10 :   out  std_logic;
    P9 :   out  std_logic;
    P8 :   out  std_logic;
    P7 :   out  std_logic;
    P6 :   out  std_logic;
    P5 :   out  std_logic;
    P4 :   out  std_logic;
    P3 :   out  std_logic;
    P2 :   out  std_logic;
    P1 :   out  std_logic;
    P0 :   out  std_logic;
    SIGNEDP :   out  std_logic  
    );
end component; 

  constant N_EXTRA_INPUT_REGS : integer := """
        + str(n_extra_input_regs)
        + """;
  constant N_EXTRA_OUTPUT_REGS : integer := """
        + str(n_extra_output_regs)
        + f""";
  type input_array_t is array(0 to N_EXTRA_INPUT_REGS-1) of unsigned({width-1} downto 0);
  type output_array_t is array(0 to N_EXTRA_OUTPUT_REGS-1) of unsigned({(width*2)-1} downto 0);

  signal a_in_r : input_array_t;
  signal b_in_r : input_array_t;
  signal p_out_r : output_array_t;

  -- Mult instance ports
  signal a_i : unsigned({width-1} downto 0);
  signal b_i : unsigned({width-1} downto 0);
  signal p_o : unsigned({(width*2)-1} downto 0);

  -- Maybe with extra io regs
  --signal a_c : unsigned({width-1} downto 0);
  --signal b_c : unsigned({width-1} downto 0);
  --signal return_output_c : unsigned({(width*2)-1} downto 0);

  begin

  """
    )

    if n_extra_input_regs > 0:
        text += """
    -- Delay regs
    process(clk) is
    begin
      if rising_edge(clk) then
        a_in_r(0) <= a;
        b_in_r(0) <= b;
        for i in 1 to N_EXTRA_INPUT_REGS-1 loop
          a_in_r(i) <= a_in_r(i-1);
          b_in_r(i) <= b_in_r(i-1);
        end loop;
      end if;
    end process;
    a_i <= a_in_r(N_EXTRA_INPUT_REGS-1);
    b_i <= b_in_r(N_EXTRA_INPUT_REGS-1);
    """
    else:
        text += """
    -- No extra regs
    a_i <= a;
    b_i <= b;
    """

    text += (
        f'''
  mult{width}x{width}d_inst : MULT{width}X{width}D
  generic map (
    REG_INPUTA_CLK => "'''
        + in_reg
        + '''",
    REG_INPUTA_CE => "CE0",
    REG_INPUTA_RST => "RST0",
    --
    REG_INPUTB_CLK => "'''
        + in_reg
        + '''",
    REG_INPUTB_CE => "CE0",
    REG_INPUTB_RST => "RST0",
    --
    REG_INPUTC_CLK => "NONE",
    --reg_inputc_ce => "CE0",
    --reg_inputc_rst => "RST0",
    --
    REG_PIPELINE_CLK => "'''
        + pipe_reg
        + '''",
    REG_PIPELINE_CE => "CE0",
    REG_PIPELINE_RST => "RST0",
    --
    REG_OUTPUT_CLK => "'''
        + out_reg
        + """",
    --reg_output_ce => "CE0",
    --reg_output_rst => "RST0",
    --
    CLK0_DIV => "DISABLED",
    CLK1_DIV => "DISABLED",
    CLK2_DIV => "DISABLED",
    CLK3_DIV => "DISABLED",
    --
    --highspeed_clk => "NONE",
    GSR => "DISABLED",
    --Cas_match_reg => "FALSE",
    --SOURCEB_MODE => "B_SHIFT",
    --mult_bypass => "DISABLED",
    RESETMODE => "ASYNC"  
  )
  port map("""
    )
    if width > 9:
        text += """
    A17 => a_i(17),
    A16 => a_i(16),
    A15 => a_i(15),
    A14 => a_i(14),
    A13 => a_i(13),
    A12 => a_i(12),
    A11 => a_i(11),
    A10 => a_i(10),
    A9 => a_i(9),"""
    text += """
    A8 => a_i(8),
    A7 => a_i(7),
    A6 => a_i(6),
    A5 => a_i(5),
    A4 => a_i(4),
    A3 => a_i(3),
    A2 => a_i(2),
    A1 => a_i(1),
    A0 => a_i(0),"""
    if width > 9:
        text += """
    B17 => b_i(17),
    B16 => b_i(16),
    B15 => b_i(15),
    B14 => b_i(14),
    B13 => b_i(13),
    B12 => b_i(12),
    B11 => b_i(11),
    B10 => b_i(10),
    B9 => b_i(9),"""
    text += """
    B8 => b_i(8),
    B7 => b_i(7),
    B6 => b_i(6),
    B5 => b_i(5),
    B4 => b_i(4),
    B3 => b_i(3),
    B2 => b_i(2),
    B1 => b_i(1),
    B0 => b_i(0),"""
    if width > 9:
        text += """
    C17 => '0',
    C16 => '0',
    C15 => '0',
    C14 => '0',
    C13 => '0',
    C12 => '0',
    C11 => '0',
    C10 => '0',
    C9 => '0',"""
    text += """
    C8 => '0',
    C7 => '0',
    C6 => '0',
    C5 => '0',
    C4 => '0',
    C3 => '0',
    C2 => '0',
    C1 => '0',
    C0 => '0',
    SIGNEDA => '0',
    SIGNEDB => '0',
    SOURCEA => '0',
    SOURCEB => '0',
    CLK3 => '0',
    CLK2 => '0',
    CLK1 => '0',
    """
    if needs_clk:
        text += """
    CLK0 => clk,
    """
    else:
        text += """
    CLK0 => '0',
    """
    text += """
    CE3 => '1',
    CE2 => '1',
    CE1 => '1',
    CE0 => '1',
    RST3 => '0',
    RST2 => '0',
    RST1 => '0',
    RST0 => '0',"""
    if width > 9:
        text += """
    --SRIA17 => '0',
    --SRIA16 => '0',
    --SRIA15 => '0',
    --SRIA14 => '0',
    --SRIA13 => '0',
    --SRIA12 => '0',
    --SRIA11 => '0',
    --SRIA10 => '0',
    --SRIA9 => '0',"""
    text += """
    --SRIA8 => '0',
    --SRIA7 => '0',
    --SRIA6 => '0',
    --SRIA5 => '0',
    --SRIA4 => '0',
    --SRIA3 => '0',
    --SRIA2 => '0',
    --SRIA1 => '0',
    --SRIA0 => '0',"""
    if width > 9:
        text += """
    --SRIB17 => '0',
    --SRIB16 => '0',
    --SRIB15 => '0',
    --SRIB14 => '0',
    --SRIB13 => '0',
    --SRIB12 => '0',
    --SRIB11 => '0',
    --SRIB10 => '0',
    --SRIB9 => '0',"""
    text += """
    --SRIB8 => '0',
    --SRIB7 => '0',
    --SRIB6 => '0',
    --SRIB5 => '0',
    --SRIB4 => '0',
    --SRIB3 => '0',
    --SRIB2 => '0',
    --SRIB1 => '0',
    --SRIB0 => '0',"""
    if width > 9:
        text += """
    SROA17 => open,
    SROA16 => open,
    SROA15 => open,
    SROA14 => open,
    SROA13 => open,
    SROA12 => open,
    SROA11 => open,
    SROA10 => open,
    SROA9 => open,"""
    text += """
    SROA8 => open,
    SROA7 => open,
    SROA6 => open,
    SROA5 => open,
    SROA4 => open,
    SROA3 => open,
    SROA2 => open,
    SROA1 => open,
    SROA0 => open,"""
    if width > 9:
        text += """
    SROB17 => open,
    SROB16 => open,
    SROB15 => open,
    SROB14 => open,
    SROB13 => open,
    SROB12 => open,
    SROB11 => open,
    SROB10 => open,
    SROB9 => open,"""
    text += """
    SROB8 => open,
    SROB7 => open,
    SROB6 => open,
    SROB5 => open,
    SROB4 => open,
    SROB3 => open,
    SROB2 => open,
    SROB1 => open,
    SROB0 => open,"""
    if width > 9:
        text += """
    ROA17 => open,
    ROA16 => open,
    ROA15 => open,
    ROA14 => open,
    ROA13 => open,
    ROA12 => open,
    ROA11 => open,
    ROA10 => open,
    ROA9 => open,"""
    text += """
    ROA8 => open,
    ROA7 => open,
    ROA6 => open,
    ROA5 => open,
    ROA4 => open,
    ROA3 => open,
    ROA2 => open,
    ROA1 => open,
    ROA0 => open,"""
    if width > 9:
        text += """
    ROB17 => open,
    ROB16 => open,
    ROB15 => open,
    ROB14 => open,
    ROB13 => open,
    ROB12 => open,
    ROB11 => open,
    ROB10 => open,
    ROB9 => open,
    ROB8 => open,"""
    text += """
    ROB7 => open,
    ROB6 => open,
    ROB5 => open,
    ROB4 => open,
    ROB3 => open,
    ROB2 => open,
    ROB1 => open,
    ROB0 => open,"""
    if width > 9:
        text += """
    ROC17 => open,
    ROC16 => open,
    ROC15 => open,
    ROC14 => open,
    ROC13 => open,
    ROC12 => open,
    ROC11 => open,
    ROC10 => open,
    ROC9 => open,
    """
    text += """
    ROC8 => open,
    ROC7 => open,
    ROC6 => open,
    ROC5 => open,
    ROC4 => open,
    ROC3 => open,
    ROC2 => open,
    ROC1 => open,
    ROC0 => open,"""
    if width > 9:
        text += """
    P35 => p_o(35),
    P34 => p_o(34),
    P33 => p_o(33),
    P32 => p_o(32),
    P31 => p_o(31),
    P30 => p_o(30),
    P29 => p_o(29),
    P28 => p_o(28),
    P27 => p_o(27),
    P26 => p_o(26),
    P25 => p_o(25),
    P24 => p_o(24),
    P23 => p_o(23),
    P22 => p_o(22),
    P21 => p_o(21),
    P20 => p_o(20),
    P19 => p_o(19),
    P18 => p_o(18),"""
    text += """
    P17 => p_o(17),
    P16 => p_o(16),
    P15 => p_o(15),
    P14 => p_o(14),
    P13 => p_o(13),
    P12 => p_o(12),
    P11 => p_o(11),
    P10 => p_o(10),
    P9 => p_o(9),
    P8 => p_o(8),
    P7 => p_o(7),
    P6 => p_o(6),
    P5 => p_o(5),
    P4 => p_o(4),
    P3 => p_o(3),
    P2 => p_o(2),
    P1 => p_o(1),
    P0 => p_o(0),
    SIGNEDP => open
  );
  """

    if n_extra_output_regs > 0:
        text += """
    -- Delay regs
    process(clk) is
    begin
      if rising_edge(clk) then
        p_out_r(0) <= p_o;
        for i in 1 to N_EXTRA_OUTPUT_REGS-1 loop
          p_out_r(i) <= p_out_r(i-1);
        end loop;
      end if;
    end process;
    return_output <= p_out_r(N_EXTRA_OUTPUT_REGS-1);
    """
    else:
        text += """
    -- No extra regs
    return_output <= p_o;
    """

    return text
