"""Gowin synthesis backend (gw_sh), including the PipelineC ":<version>" part suffix.
See docs/SYN_DESIGN.md, "Choosing a tool" and "The backend contract".
"""

import os
import sys
import xml.etree.ElementTree as ET

import SYN
import VHDL
from utilities import GET_SHELL_CMD_OUTPUT, GET_TOOL_PATH

TOOL_EXE = "gw_sh"
# Default to env if there
ENV_TOOL_PATH = GET_TOOL_PATH(TOOL_EXE)
if ENV_TOOL_PATH:
    GOWIN_PATH = ENV_TOOL_PATH
else:
    GOWIN_PATH = "/usr/local/share/gowin/IDE/bin/gw_sh"
# Part used when this tool is selected without a part (--syn_tool/SYN_TOOL()
# with no --part/PART()). See SYN.RESOLVE_PART_AND_TOOL.
DEFAULT_PART = "GW2AR-LV18QN88PC8:C"


# Do full place and route for timing results
# for "all" modules
DO_PNR = None  # None|"all"


class ParsedHTMLTimingReport:
    def __init__(self, syn_output):
        self.path_reports = {}
        # fixing GowinSynthesis timing output html one error at a time,
        # and massaging it to be readable by python's default XML parser.
        syn_output = syn_output.replace("<br>", "<br/>").replace(
            "</br>", "<br/>"
        )  # fixing html5 auto-closing tags (including badly-formed ones)
        syn_output = syn_output.replace("&nbsp;", " ").replace(
            "&nbsp", " "
        )  # fixing space entities (including badly-formed ones)
        syn_output = syn_output.replace("<1%", "&lt;1%")  # WTH gowin?
        syn_out_root = ET.fromstring(syn_output).find("body").find("div")[1]
        current_path_nodes = None
        path_nodes = []
        # split the main report node based on the <h3> items in it
        for path_report_node in syn_out_root:
            if path_report_node.tag == "h3":
                if current_path_nodes:
                    path_nodes += [current_path_nodes]
                current_path_nodes = []
                # print(f"h3: {path_report_node.text}")
            elif current_path_nodes is not None:
                current_path_nodes += [path_report_node]
                # print(f"path node: {path_report_node.tag}")
        path_nodes += [current_path_nodes]
        for path_node_items in path_nodes:
            if path_node_items is None:
                continue
            path_report = PathHTMLReport(path_node_items)
            # Only take first path from each group/clock domain
            if path_report.path_group not in self.path_reports:
                self.path_reports[path_report.path_group] = path_report
        # print(path_nodes)
        # raise Exception(f"Parsed HTML Root: {syn_out_root.tag} {syn_out_root.attrib}")
        if len(self.path_reports) == 0:
            raise Exception(f"Bad synthesis log?:\n{syn_output}")


class PathHTMLReport:
    def __init__(self, path_node_items):
        self.path_delay_ns = None  # nanoseconds
        self.slack_ns = None
        self.source_ns_per_clock = None
        self.path_group = None  # Clock name?
        self.netlist_resources = set()  # Set of strings
        self.start_reg_name = None
        self.end_reg_name = None
        looking_for = ""
        for node in path_node_items:
            if node.tag == "b":
                looking_for = (
                    node.text
                )  # will be "Path Summary:", "Data Arrival Path:", etc
            elif node.tag == "table":
                if looking_for == "Path Summary:":
                    self.slack_ns = float(node[0][1].text)
                    self.source_ns_per_clock = float(node[2][1].text)
                    self.start_reg_name = node[3][1].text
                    self.end_reg_name = node[4][1].text
                    self.path_group = node[5][1].text
                    self.path_delay_ns = (
                        self.source_ns_per_clock - self.slack_ns
                    )  # TODO use requirement time with mcp ratio instead of ns per clock
                elif looking_for == "Data Arrival Path:":
                    for row in node:
                        if row[5].tag != "th":
                            self.netlist_resources.add(row[5].text)


# Based on available devices and checked against device_list.csv inside Gowin tools v1.9.9
# might not be entirely comprehensive, but one can apply sensible defaults based on this
# (won't copy data from that list as it would not fit the license)
GOWIN_PART_PACKAGES_GRADES_VERSIONS = {
    "GW1N": [
        [
            ["LV1S", "LV1"],  # device variants
            ["CS30", "QN32", "QN48", "LQ100"],  # packages
            ["C6/I5", "C5/I4"],  # grades
            ["NA"],
        ],  # versions
        [
            ["LV1P5", "UV1P5"],  # device variants
            ["LQ100X", "LQ100", "QN48X"],  # packages
            ["C7/I6", "C6/I5"],  # grades
            ["NA", "B", "C"],
        ],  # versions
        [
            ["LV2", "UV2"],  # device variants
            [
                "LQ100X",
                "LQ144X",
                "LQ100",
                "LQ144",
                "CS42H",
                "CS42",
                "CS100H",
                "CS100",
                "MG121X",
                "MG121",
                "MG132X",
                "MG132H",
                "MG132",
                "MG49",
                "QN32X",
                "QN32",
                "QN48E",
                "QN48H",
                "QN48",
                "QN32X",
                "QN32",
            ],  # packages
            ["C7/I6", "C6/I5"],  # grades
            ["NA", "B", "C"],
        ],  # versions
        [
            ["LV4", "UV4"],  # device variants
            [
                "QN32",
                "QN48",
                "QN88",
                "CS72",
                "LQ100",
                "LQ144",
                "MG132X",
                "MG160",
                "PG256M",
                "PG256",
            ],  # packages
            ["C7/I6", "C6/I5", "C5/I4", "A4"],  # grades
            ["NA", "B", "D"],
        ],  # versions
        [
            ["LV9", "UV9"],  # device variants
            [
                "CM64",
                "CS81M",
                "QN48",
                "QN60",
                "QN88",
                "LQ100",
                "LQ144",
                "LQ176",
                "MG160",
                "MG196",
                "PG256",
                "PG332",
                "UG169",
                "UG256",
                "UG332",
            ],  # packages
            ["C6/I5", "C5/I4", "ES"],  # grades
            ["NA", "B", "C"],
        ],  # versions
    ],
    "GW1NZ": [
        [
            ["LV1", "ZV1"],  # device variants
            ["FN24", "FN32", "FN32F", "CS16", "CG25", "QN48"],  # packages
            ["C6/I5", "C5/I4", "I3", "I2", "ES", "A3"],  # grades
            ["NA", "C"],
        ],  # versions
        [
            ["LV2", "ZV2"],  # device variants
            ["CS100H", "QN48", "CS42"],  # packages
            ["C6/I5", "C5/I4", "I3", "I2"],  # grades
            ["NA", "B", "C"],
        ],  # versions
    ],
    "GW1NR": [
        [
            ["LV1"],  # device variants
            ["FN32G", "EQ144G", "QN32X", "QN48G", "QN48X", "LQ100G"],  # packages
            ["C6/I5", "C5/I4", "ES"],  # grades
            ["NA"],
        ],  # versions
        [
            ["LV2", "UV2"],  # device variants
            ["MG49P", "MG49PG", "MG49G"],  # packages
            ["C7/I6", "C6/I5"],  # grades
            ["NA", "B", "C"],
        ],  # versions
        [
            ["LV4", "UV4"],  # device variants
            ["QN88P", "QN88", "MG81P"],  # packages
            ["C7/I6", "C6/I5", "C5/I4", "ES"],  # grades
            ["NA", "B", "C"],
        ],  # versions
        [
            ["LV9", "UV9"],  # device variants
            ["QN88P", "QN88", "LQ144P", "MG100P"],  # packages
            ["C7/I6", "C6/I5", "C5/I4", "ES"],  # grades
            ["NA", "C"],
        ],  # versions
    ],
    "GW1NS": [
        [
            ["LV4C"],  # device variants
            ["QN32", "QN48", "CS49", "MG64"],  # packages
            ["C7/I6", "C6/I5", "C5/I4", "ES"],  # grades
            ["NA"],
        ]  # versions
    ],
    "GW1NSR": [
        [
            ["LV4C"],  # device variants
            ["QN48G", "QN48P", "MG64P"],  # packages
            ["C7/I6", "C6/I5", "C5/I4"],  # grades
            ["NA"],
        ]  # versions
    ],
    "GW1NSER": [
        [
            ["LV4C"],  # device variants
            ["QN48G", "QN48P"],  # packages
            ["C7/I6", "C6/I5", "C5/I4"],  # grades
            ["NA"],
        ]  # versions
    ],
    "GW1NRF": [
        [
            ["LV4", "UV4"],  # device variants
            ["QN48E", "QN48"],  # packages
            ["C6/I5", "C5/I4"],  # grades
            ["NA"],
        ]  # versions
    ],
    "GW2A": [
        [
            ["LV18"],  # device variants
            [
                "PG256CF",
                "PG256SF",
                "PG256S",
                "PG256C",
                "PG256E",
                "PG256",
                "PG484C",
                "PG484",
                "MG195",
                "EQ144",
                "UG484",
                "UG324",
                "QN88",
            ],  # packages
            ["C9/I8", "C8/I7", "C7/I6", "A6", "ES"],  # grades
            ["NA", "C"],
        ],  # versions
        [
            ["LV55"],  # device variants
            [
                "PG484S",
                "PG484",
                "PG1156",
                "UG324D",
                "UG324F",
                "UG324",
                "UG484S",
                "UG676",
            ],  # packages
            ["C9/I8", "C8/I7", "C7/I6", "ES"],  # grades
            ["NA", "C"],
        ],  # versions
    ],
    "GW2AR": [
        [
            ["LV18"],  # device variants
            ["QN88PF", "QN88P", "QN88", "EQ144P", "EQ144", "EQ176"],  # packages
            ["C9/I8", "C8/I7", "C7/I6", "ES"],  # grades
            ["NA", "C"],
        ]  # versions
    ],
    "GW2ANR": [
        [
            ["LV18"],  # device variants
            ["QN88"],  # packages
            ["C9/I8", "C8/I7", "C7/I6", "ES"],  # grades
            ["C"],
        ]  # versions
    ],
    "GW2AN": [
        [
            ["LV9", "EV9"],  # device variants
            ["PG256", "UG324", "UG400", "UG484"],  # packages
            ["C7/I6"],  # grades
            ["NA"],
        ],  # versions
        [
            ["LV18", "EV18"],  # device variants
            [
                "PG256",
                "PG484",
                "UG256",
                "UG324",
                "UG332",
                "UG400",
                "UG484",
                "UG676",
            ],  # packages
            ["C7/I6"],  # grades
            ["NA"],
        ],  # versions
        [
            ["LV55"],  # device variants
            ["UG676"],  # packages
            ["C9/I8", "C8/I7", "C7/I6"],  # grades
            ["C"],
        ],  # versions
    ],
    "GW5A": [
        [
            ["LV138"],  # device variants
            ["UG324A"],  # packages
            ["C2/I1", "C1/I0", "ES"],
            ["B"],
        ],  # versions
        [
            ["LV25", "EV25"],  # device variants
            [
                "MG121N",
                "MG196S",
                "UG225S",
                "UG256C",
                "UG324",
                "PG256S",
                "PG256C",
                "PG256",
                "LQ100",
                "LQ144",
            ],  # packages
            ["C2/I1", "C1/I0", "ES", "A0"],  # grades
            ["A"],
        ],  # versions
    ],
    "GW5AR": [
        [
            ["LV25"],  # device variants
            ["UG256P"],  # packages
            ["C2/I1", "C1/I0", "ES"],  # grades
            ["A"],
        ]  # versions
    ],
    "GW5AS": [
        [
            ["LV138"],  # device variants
            ["UG324A"],  # packages
            ["C2/I1", "C1/I0", "ES"],  # grades
            ["B"],
        ],  # versions
        [
            ["EV25"],  # device variants
            ["UG256"],  # packages
            ["C2/I1", "C1/I0", "ES"],  # grades
            ["A"],
        ],  # versions
    ],
    "GW5AST": [
        [
            ["LV138F", "LV138"],  # device variants
            ["PG484A", "PG676A"],  # packages
            ["C2/I1", "C1/I0", "ES"],  # grades
            ["B"],
        ]  # versions
    ],
    "GW5AT": [[["LV75"], ["UG484"], ["ES"], ["B"]]],
}


def PART_GRADE_TO_TOOL_GRADE(part_grade, grades):
    if len(part_grade) == 2 or len(part_grade) == 5:
        for grade in grades:
            if grade.find(part_grade) != -1:
                return grade
    raise Exception(f"Cannot derive part grade from part subsection: {part_grade}")


def PART_TO_DEVICE_VERSIONS(part_str):
    """
    Returns the allowed device version strings - which are expected
    by gw_sh, otherwise it won't synthesize for that part number.
    """
    split_part = part_str.upper().split("-")
    if split_part[0] in GOWIN_PART_PACKAGES_GRADES_VERSIONS:
        subparts = GOWIN_PART_PACKAGES_GRADES_VERSIONS[split_part[0]]
        for [prefixes, packages, grades, versions] in subparts:
            for package_prefix in prefixes:
                if split_part[1].startswith(package_prefix):
                    l = len(package_prefix)
                    for package in packages:
                        if split_part[1].startswith(package, l):
                            l += len(package)
                            grade = PART_GRADE_TO_TOOL_GRADE(split_part[1][l:], grades)
                            return (
                                f"{split_part[0]}-{split_part[1][:l]}{grade}",
                                versions,
                            )
    raise Exception(
        f"Cannot derive device versions from part string {part_str} - please check GOWIN.py if part exists"
    )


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
    # Which vhdl files?
    vhdl_files_texts, top_entity_name = SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP(
        multimain_timing_params, parser_state, inst_name, is_final_top
    )

    # Single instance
    if inst_name:
        Logic = parser_state.LogicInstLookupTable[inst_name]

        # Timing params for this logic
        timing_params = multimain_timing_params.TimingParamsLookupTable[inst_name]

        # First create syn/imp directory for this logic
        output_directory = SYN.GET_OUTPUT_DIRECTORY(Logic)

        # Set log path
        # if hash_ext is None:
        #    hash_ext = timing_params.GET_HASH_EXT(
        #        multimain_timing_params.TimingParamsLookupTable, parser_state
        #    )
    else:
        # Multimain
        # First create directory for this logic
        output_directory = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE
        # Set log path
        # Hash for multi main is just hash of main pipes
        # hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)

    if not os.path.exists(output_directory):
        os.makedirs(output_directory)
    log_path = f"{output_directory}/impl/gwsynthesis/{top_entity_name}_syn.rpt.html"
    # log_path = f"{output_directory}/impl/pnr/{top_entity_name}.tr"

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
        VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params)

    # Generate files for this SYN

    # Constraints
    # Write clock xdc and include it
    constraints_filepath = SYN.WRITE_CLK_CONSTRAINTS_FILE(
        multimain_timing_params, parser_state, inst_name
    )
    clk_to_mhz, constraints_filepath = SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(
        parser_state, inst_name
    )

    # Which VHDL files?
    vhdl_files_texts, top_entity_name = SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP(
        multimain_timing_params, parser_state, inst_name, is_final_top
    )

    # A final (bitstream) build always runs
    manifest = None
    if not is_final_top:
        manifest = SYN.SYNTHESIS_INPUT_MANIFEST(
            "gowin",
            parser_state.part,
            top_entity_name,
            vhdl_files_texts,
            [constraints_filepath],
            tool_paths=[GOWIN_PATH],
            recipe_modules=[sys.modules[__name__]],
        )
        log_text = SYN.REUSE_SYNTHESIS_LOG(
            "gowin", log_path, manifest, use_existing_log_file, read_errors="replace"
        )
        if log_text is not None:
            return ParsedHTMLTimingReport(log_text)

    # Generate TCL file
    tcl_file = top_entity_name + ".tcl"
    tcl_path = output_directory + "/" + tcl_file

    # parse part name to direct the synthesis
    part_name_parts = parser_state.part.split(":")
    if len(part_name_parts) > 1:
        part_name, device_version = part_name_parts
    else:
        part_name = part_name_parts[0]
        device_version = None
    tool_part_name, device_versions = PART_TO_DEVICE_VERSIONS(part_name)

    with open(tcl_path, "w") as f:
        if device_version:
            f.write(f"set_device --device_version {device_version} {tool_part_name}\n")
        elif len(device_versions) > 1:
            f.write(
                f"set_device --device_version {device_versions[-1]} {tool_part_name}\n"
            )
        else:
            f.write(f"set_device {tool_part_name}\n")
        for vhdl_file_text in vhdl_files_texts.split(" "):
            vhdl_file_text = vhdl_file_text.strip()
            if vhdl_file_text != "":
                f.write(f"add_file -type vhdl {vhdl_file_text}\n")
        if is_final_top and SYN.PIN_CONSTRAINTS_FILE:
            f.write(f"add_file -type cst {SYN.PIN_CONSTRAINTS_FILE}\n")
        f.write(
            f"""
add_file -type sdc {constraints_filepath}
set_option -output_base_name {top_entity_name}
set_option -top_module {top_entity_name}
set_option -vhdl_std vhd2008
set_option -gen_text_timing_rpt 1
run {"all" if is_final_top else "syn"}
"""
        )
    syn_imp_bash_cmd = f"{GOWIN_PATH} {tcl_path}"
    print("Running:", log_path, flush=True)
    GET_SHELL_CMD_OUTPUT(syn_imp_bash_cmd, cwd=output_directory)

    # Read and parse log
    with open(log_path, "r", errors="replace") as f:
        log_text = f.read()
    if manifest is not None:
        SYN.RECORD_SYNTHESIS_LOG("gowin", log_path, manifest)
    return ParsedHTMLTimingReport(log_text)


def BITSTREAM_FILES(part):
    """What a --pins build writes, relative to the top's output directory
    (SYN.CHECK_BITSTREAM_TARGET)."""
    return (f"impl/pnr/{SYN.TOP_LEVEL_MODULE}.fs",)


def GENERATE_BITSTREAM(parser_state, multimain_timing_params, meets_timing):
    """Build the final top with the board's pins and return its timing report.

    The Gowin tool writes the bitstream in the same run as the timing, so a run
    that meets_timing(report) rejects has its bitstream removed. The report is the
    synthesis estimate, not the routed design's (issue #499)."""
    timing_report = SYN_AND_REPORT_TIMING(
        None,
        None,
        parser_state,
        multimain_timing_params.TimingParamsLookupTable,
        is_final_top=True,
    )
    if not meets_timing(timing_report):
        SYN.REMOVE_OLD_BITSTREAM(sys.modules[__name__], parser_state.part)
    return timing_report


def FUNC_IS_PRIMITIVE(func_name):
    return func_name in []


def GET_PRIMITIVE_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    pass
