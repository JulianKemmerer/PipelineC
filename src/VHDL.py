#!/usr/bin/env python

import hashlib
import math
import os
import re
import shutil
import sys
from typing import NamedTuple, Optional

import C_TO_LOGIC
import LOGIC
import QUARTUS
import RAW_VHDL
import SYN
import VIVADO
from pycparser import c_ast
from utilities import DISPLAY_SOURCE, REPO_ABS_DIR

VHDL_FILE_EXT = ".vhd"
VHDL_PKG_EXT = ".pkg" + VHDL_FILE_EXT


def EMITTED_NAME(name, owner):
    names = getattr(owner, "pypeline_emission_names", None)
    return names.identifier(name) if names is not None else name


def RENDER_TEXT(text, parser_state):
    """Translate identifiers at the shared backend's emission boundary.

    Keep logical C type/operator keys intact throughout lowering. The lexer
    leaves string/character literals, comments and extended identifiers alone.
    Classic C builds have no registry and take the unchanged path.
    """
    names = getattr(parser_state, "pypeline_emission_names", None)
    return names.text(text) if names is not None else text


def WRITE_TEXT_IF_CHANGED(path, text):
    """Write a generated file only when its text differs from what is there.

    SYN's thread pool renders leaves in parallel, and a leaf's VHDL inputs
    include entity files other threads re-render. open(path, "w") truncates
    first, so a byte-identical re-render could be read mid-write: empty by
    DEVICE_MODELS' input hash (a needless re-synthesis), or truncated by
    GHDL. Every re-render of an existing entity name produces the same text
    (the name carries the timing hash), so skipping identical writes leaves
    one version of each file per run.
    """
    if os.path.exists(path):
        with open(path) as f:
            if f.read() == text:
                return
    with open(path, "w") as f:
        f.write(text)


# VHDL strings (including doubled quotes), comments, extended identifiers,
# character literals, and basic identifiers. A rewrite that changes only the
# last alternative leaves diagnostics/string payloads and user comments
# verbatim. Shared by PY_TO_LOGIC.EmissionNames and NAMESPACE_VHDL_FILES.
VHDL_TOKEN_RE = re.compile(
    r'"(?:[^"\n]|"")*"|--[^\n]*|\\[^\\\n]*\\|\'[^\n]\'|[A-Za-z][A-Za-z0-9_]*'
)

# The library design units a VHDL file declares: `entity X is` and
# `package X is` (`package body X is` declares nothing new: `body` is not
# followed by `is`)
VHDL_UNIT_DECL_RE = re.compile(
    r"^\s*(entity|package)\s+(\w+)\s+is\b", re.IGNORECASE | re.MULTILINE
)

# A name prefix that keeps `prefix + name` a basic identifier: starts with a
# letter, no double or leading underscore (a trailing one joins it to the name)
MODULE_PREFIX_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)*_?")

# Longest file name the build's file systems accept, in bytes
MAX_FILE_NAME_BYTES = 255


def GET_DECLARED_UNITS(text):
    """The (kind, name) of every entity and package VHDL text declares, with
    kind lowercased."""
    return [(m.group(1).lower(), m.group(2)) for m in VHDL_UNIT_DECL_RE.finditer(text)]


def MODULE_PREFIX_ERROR(prefix):
    """Why prefix cannot start a VHDL identifier, or None when it can."""
    if MODULE_PREFIX_RE.fullmatch(prefix):
        return None
    return (
        f"'{prefix}' cannot start a VHDL identifier: use a letter first, then "
        "letters, digits and single underscores (for example enc_)"
    )


def NAMESPACE_VHDL_FILES(file_paths, prefix, top_name, dest_dir):
    """Write the VHDL files into dest_dir with the name of every design unit
    they declare, and every reference to it, starting with prefix.

    Only the unit named top_name keeps its name (its file name too): it is
    what a project instantiates. Everything else a build declares goes through
    this one rename: generated entities, the clock crossing entities, the
    built-in FIFOs and both packages, so the files of builds with different
    prefixes can share one project and one library. The rename is token by
    token (VHDL_TOKEN_RE): comments, strings and extended identifiers are
    untouched, VHDL is case-insensitive so names match without case, and a
    renamed token keeps the case it was written in.

    Returns the new paths, in the order of file_paths. dest_dir ends up
    holding exactly those files.
    """
    error = MODULE_PREFIX_ERROR(prefix)
    if error:
        raise Exception(error)
    texts = []
    units = set()
    top_files = set()
    for path in file_paths:
        with open(path) as f:
            text = f.read()
        texts.append(text)
        for _, name in GET_DECLARED_UNITS(text):
            if name.casefold() == top_name.casefold():
                top_files.add(path)
            else:
                units.add(name.casefold())

    if not top_files:
        raise Exception(
            f"None of the final VHDL files declares the top entity {top_name}, "
            "so --module_prefix cannot tell it from the other units"
        )

    # Every identifier the files hold, to refuse a rename onto one of them
    seen = set()

    def rename(match):
        word = match.group(0)
        if not word[0].isalpha():
            return word
        key = word.casefold()
        seen.add(key)
        return prefix + word if key in units else word

    renamed = [VHDL_TOKEN_RE.sub(rename, text) for text in texts]
    clashes = sorted(u for u in units if (prefix + u).casefold() in seen)
    if clashes:
        raise Exception(
            f"--module_prefix {prefix} would rename {clashes[0]} onto a name "
            f"the design already uses ({prefix + clashes[0]}); "
            f"{len(clashes)} such names. Choose a different prefix."
        )

    os.makedirs(dest_dir, exist_ok=True)
    new_paths = []
    for path in file_paths:
        base = os.path.basename(path)
        new_base = base if path in top_files else prefix + base
        if len(new_base.encode()) > MAX_FILE_NAME_BYTES:
            raise Exception(
                f"--module_prefix {prefix} makes the file name {new_base} longer "
                f"than {MAX_FILE_NAME_BYTES} bytes. Use a shorter prefix."
            )
        new_paths.append(os.path.join(dest_dir, new_base))
    if len(set(new_paths)) != len(new_paths):
        raise Exception(
            "Two of the final VHDL files share a file name, so they cannot "
            f"go in one directory ({dest_dir})"
        )
    for new_path, text in zip(new_paths, renamed):
        WRITE_TEXT_IF_CHANGED(new_path, text)
    # The directory is this one list: drop files an earlier build left
    keep = set(new_paths)
    for name in os.listdir(dest_dir):
        stale = os.path.join(dest_dir, name)
        if os.path.isfile(stale) and stale not in keep:
            os.remove(stale)
    return new_paths


def SOURCE_COMMENT(name, parser_state):
    names = getattr(parser_state, "pypeline_emission_names", None)
    if names is None:
        return ""
    comment = names.source_comment(name)
    if not comment:
        logic = parser_state.FuncLogicLookupTable.get(name)
        meta = getattr(logic, "ast_meta", None)
        # A C built-in operator entity (BIN_OP_AND_uint1_t_uint1_t, ...) is
        # shared by every call site; its ast_meta is just whichever call
        # site a parse pass elaborated first. Naming it would make the
        # entity file differ between passes of one run.
        if meta is not None and not logic.is_c_built_in:
            comment = f"-- Source: {DISPLAY_SOURCE(meta.src_file)}:{meta.line}\n"
    return comment


def WIRE_TO_VHDL_TYPE_STR(wire_name, logic, parser_state=None):
    c_type_str = logic.wire_to_c_type[wire_name]
    return C_TYPE_STR_TO_VHDL_TYPE_STR(c_type_str, parser_state)


def WIRE_TO_VHDL_NULL_STR(global_wire, logic, parser_state):
    c_type_str = logic.wire_to_c_type[global_wire]
    return C_TYPE_STR_TO_VHDL_NULL_STR(c_type_str, parser_state)


def INIT_C_AST_NODE_TO_VHDL_INIT_STR(c_ast_init, c_type, logic, parser_state):
    # Single item / not list
    if type(c_ast_init) == c_ast.Constant:
        return CONST_VAL_STR_TO_VHDL(
            str(c_ast_init.value), c_type, parser_state, ast_node=c_ast_init
        )
    elif (
        type(c_ast_init) == c_ast.UnaryOp
        and str(c_ast_init.op) == "-"
        and (type(c_ast_init.expr) is c_ast.Constant)
    ):
        negated_str = "-" + str(c_ast_init.expr.value)
        return CONST_VAL_STR_TO_VHDL(
            negated_str, c_type, parser_state, ast_node=c_ast_init
        )
    elif type(c_ast_init) == c_ast.ID and C_TO_LOGIC.ID_IS_ENUM_CONST(
        c_ast_init, logic, "", parser_state
    ):
        return CONST_VAL_STR_TO_VHDL(
            str(c_ast_init.name), c_type, parser_state, ast_node=c_ast_init
        )

    # Each thing in init list is either position based, [index], .member
    pos = 0
    # Shared logic for 1 or more init exprs
    if type(c_ast_init) == c_ast.InitList:
        init_exprs = c_ast_init.exprs
    else:
        print(
            "Unsupported initializer for state variable in func",
            logic.func_name,
            type(c_ast_init).__name__,
            c_ast_init.coord,
        )
        sys.exit(-1)
    index_to_vhdl_str = {}
    member_to_vhdl_str = {}
    for init_expr in init_exprs:
        # What is expected for this expression given type?
        ref_toks = None
        expr_node = None
        if type(c_ast_init) == c_ast.InitList and LOGIC.C_TYPE_IS_ARRAY(c_type):
            # Array
            elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type)
            expr_node = init_expr
            expr_type_dims = dims[1:]
            expr_type = elem_t
            for expr_type_dim in expr_type_dims:
                expr_type += "[" + str(expr_type_dim) + "]"
            # Assign this pos in array, or specified pos
            if type(init_expr) == c_ast.NamedInitializer:
                # pos name
                pos = int(init_expr.name[0].value)
                expr_node = init_expr.expr
            index_to_vhdl_str[pos] = INIT_C_AST_NODE_TO_VHDL_INIT_STR(
                expr_node, expr_type, logic, parser_state
            )

        elif type(c_ast_init) == c_ast.InitList and LOGIC.C_TYPE_IS_STRUCT(
            c_type, parser_state
        ):
            # Struct
            field_type_dict = parser_state.struct_to_field_type_dict[c_type]
            field_names_list = list(field_type_dict.keys())
            field_types_list = list(field_type_dict.values())
            expr_node = init_expr
            # Assign to specified member or by pos in member list
            if type(init_expr) == c_ast.NamedInitializer:
                # Field name based
                member_name = init_expr.name[0].name
                pos = field_names_list.index(member_name)
                expr_type = field_type_dict[member_name]
                expr_node = init_expr.expr
            else:
                # Position based
                expr_type = field_types_list[pos]
                member_name = field_names_list[pos]
            member_to_vhdl_str[member_name] = INIT_C_AST_NODE_TO_VHDL_INIT_STR(
                expr_node, expr_type, logic, parser_state
            )

        # Update for next expr
        pos += 1

    # Assemble text
    text = "(\n"
    if LOGIC.C_TYPE_IS_ARRAY(c_type):
        for array_index in index_to_vhdl_str:
            text += str(array_index) + " => " + index_to_vhdl_str[array_index] + ",\n"
        text += (
            "others => " + C_TYPE_STR_TO_VHDL_NULL_STR(expr_type, parser_state) + ",\n"
        )
    elif LOGIC.C_TYPE_IS_STRUCT(c_type, parser_state):
        field_type_dict = parser_state.struct_to_field_type_dict[c_type]
        field_names_list = list(field_type_dict.keys())
        field_types_list = list(field_type_dict.values())
        for member_name in field_names_list:
            if member_name in member_to_vhdl_str:
                text += member_name + " => " + member_to_vhdl_str[member_name] + ",\n"
            else:
                text += (
                    str(array_index)
                    + " => "
                    + C_TYPE_STR_TO_VHDL_NULL_STR(
                        field_type_dict[member_name], parser_state
                    )
                    + ",\n"
                )
    text = text.strip("\n").strip(",")
    text += ")\n"
    return text


def INIT_PYTHON_VAL_TO_VHDL_INIT_STR(py_val, c_type, logic, parser_state):
    """Convert a Python init value (int/list/dict/NamedTuple) to a VHDL initializer string.
    Used by STATE_REG_TO_VHDL_INIT_STR for Pypeline Reg[T] = val declarations.
    Mirrors INIT_C_AST_NODE_TO_VHDL_INIT_STR but takes Python values instead of C AST nodes.
    SimVal (from @struct construction) subclasses int, so the scalar branch handles it.
    """
    # A Python bool is an int whose string spelling is not a numeric literal.
    # Convert each leaf, including booleans inside arrays and records.
    if isinstance(py_val, bool):
        py_val = int(py_val)
    # Enum: its member's VHDL literal, found by value (an IntEnum member's
    # str() is "color_t.BLUE", which VHDL cannot name)
    if isinstance(py_val, int) and LOGIC.C_TYPE_IS_ENUM(c_type, parser_state):
        members = parser_state.enum_info_dict[c_type].id_to_int_val
        literal = next(m for m, v in members.items() if v == int(py_val))
        return CONST_VAL_STR_TO_VHDL(literal, c_type, parser_state)

    # Scalar integer — also covers SimVal (subclass of int) and negatives (str(-5)=="-5")
    if isinstance(py_val, int):
        return CONST_VAL_STR_TO_VHDL(str(py_val), c_type, parser_state)

    # Array: list or plain tuple of values
    if (
        isinstance(py_val, (list, tuple))
        and not hasattr(py_val, "_fields")
        and LOGIC.C_TYPE_IS_ARRAY(c_type)
    ):
        elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type)
        sub_elem_type = elem_t
        for d in dims[1:]:
            sub_elem_type += f"[{d}]"
        index_to_vhdl = {}
        for i, elem in enumerate(py_val):
            index_to_vhdl[i] = INIT_PYTHON_VAL_TO_VHDL_INIT_STR(
                elem, sub_elem_type, logic, parser_state
            )
        text = "(\n"
        for idx, vhdl in index_to_vhdl.items():
            text += str(idx) + " => " + vhdl + ",\n"
        text += (
            "others => "
            + C_TYPE_STR_TO_VHDL_NULL_STR(sub_elem_type, parser_state)
            + ",\n"
        )
        text = text.strip("\n").strip(",")
        text += ")\n"
        return text

    # Struct: NamedTuple instance — constructor style: my_struct_t(field1=0, field2=5)
    if (
        isinstance(py_val, tuple)
        and hasattr(py_val, "_fields")
        and LOGIC.C_TYPE_IS_STRUCT(c_type, parser_state)
    ):
        field_type_dict = parser_state.struct_to_field_type_dict[c_type]
        member_to_vhdl = {}
        for field_name in py_val._fields:
            field_val = getattr(py_val, field_name)
            field_type = field_type_dict[field_name]
            member_to_vhdl[field_name] = INIT_PYTHON_VAL_TO_VHDL_INIT_STR(
                field_val, field_type, logic, parser_state
            )
        text = "(\n"
        for member_name, member_type in field_type_dict.items():
            if member_name in member_to_vhdl:
                text += member_name + " => " + member_to_vhdl[member_name] + ",\n"
            else:
                text += (
                    member_name
                    + " => "
                    + C_TYPE_STR_TO_VHDL_NULL_STR(member_type, parser_state)
                    + ",\n"
                )
        text = text.strip("\n").strip(",")
        text += ")\n"
        return text

    # Struct: dict style — {"field1": 0, "field2": 5}
    if isinstance(py_val, dict) and LOGIC.C_TYPE_IS_STRUCT(c_type, parser_state):
        field_type_dict = parser_state.struct_to_field_type_dict[c_type]
        member_to_vhdl = {}
        for field_name, field_val in py_val.items():
            field_type = field_type_dict[field_name]
            member_to_vhdl[field_name] = INIT_PYTHON_VAL_TO_VHDL_INIT_STR(
                field_val, field_type, logic, parser_state
            )
        text = "(\n"
        for member_name, member_type in field_type_dict.items():
            if member_name in member_to_vhdl:
                text += member_name + " => " + member_to_vhdl[member_name] + ",\n"
            else:
                text += (
                    member_name
                    + " => "
                    + C_TYPE_STR_TO_VHDL_NULL_STR(member_type, parser_state)
                    + ",\n"
                )
        text = text.strip("\n").strip(",")
        text += ")\n"
        return text

    raise NotImplementedError(
        f"Cannot convert Python init value {py_val!r} to VHDL for type {c_type}"
    )


# Could be volatile state too
def STATE_REG_TO_VHDL_INIT_STR(wire, logic, parser_state):
    parser_state.existing_logic = logic
    # Does this wire have an init?
    leaf = LOGIC.LEAF_NAME(wire, True)
    c_type = logic.wire_to_c_type[wire]
    init = None
    if leaf in logic.state_regs:
        init = logic.state_regs[leaf].init
    # print(logic.func_name,logic.state_regs,logic.state_regs[leaf].init)
    resolved_const_str = None
    if leaf in logic.state_regs:
        resolved_const_str = logic.state_regs[leaf].resolved_const_str

    # If none use null
    if init is None:
        return WIRE_TO_VHDL_NULL_STR(wire, logic, parser_state)

    # Python value stored by Pypeline _declare_state_reg (int/list/tuple/dict/NamedTuple)
    if isinstance(init, (int, list, tuple, dict)):
        return INIT_PYTHON_VAL_TO_VHDL_INIT_STR(init, c_type, logic, parser_state)

    # Raw VHDL init string?
    if type(init) is str:
        init_file = init
        # Ugh need to todo some kind of relative file path support
        f = open(init_file)
        text = f.read()
        f.close()
        return text

    # Try to use resolved to a constant string? ugh
    if resolved_const_str is not None:
        # print("resolved_const_str", resolved_const_str, logic.func_name,init.coord)
        return CONST_VAL_STR_TO_VHDL(
            resolved_const_str, c_type, parser_state, wire_name=wire
        )

    # Default handle c code
    return INIT_C_AST_NODE_TO_VHDL_INIT_STR(init, c_type, logic, parser_state)


def CLK_MHZ_GROUP_TEXT(mhz, group):
    num = mhz
    text = ""
    if num is not None:
        unit = ""  # assumed MHz, todo always have units, dont assume
        if num < 1.0:
            num = mhz * 1e3
            unit = "khz"
            if num < 1.0:
                num = mhz * 1e6
                unit = "hz"
        text += str(num).replace(".", "p") + unit
    else:
        text += str(num)  # None

    # Maybe add clock group
    if group:
        text += "_" + group

    return text


def CLK_EXT_STR(main_func, parser_state):
    mhz = parser_state.main_mhz[main_func]
    group = parser_state.main_clk_group[main_func]
    return CLK_MHZ_GROUP_TEXT(mhz, group)


def BUILD_MULTI_WRITER_REGIONS(base_c_type, writer_to_driven_paths, parser_state):
    """Split a multi-writer global wire's type tree into the coarsest list of
    regions each owned by exactly one writer function (or by nobody -> zeros).

    writer_to_driven_paths: {writer_func_name: set(path_tuple)}, each path tuple
    struct-field strs / constant array index ints, root->leaf (PY_TO_LOGIC's
    Logic.global_wire_driven_paths, already validated pairwise non-overlapping
    across writers by _check_no_overlapping_driven_paths). Returns a list of
    (vhdl_suffix, region_c_type, owner_func_or_None) covering every leaf of
    base_c_type exactly once: a claimed path becomes one region at exactly its
    own depth; structs/arrays with claims strictly below recurse per field /
    per constant element; subtrees nobody claims become owner=None for the
    caller to zero-fill. Per-region concurrent sub-element assignment from
    distinct writer instances is legal VHDL because every region suffix is a
    distinct static prefix (the INST_ARRAY per-element global wiring above is
    the in-repo precedent)."""
    regions = []

    def recurse(c_type, path, suffix):
        for writer, paths in writer_to_driven_paths.items():
            if path in paths:
                regions.append((suffix, c_type, writer))
                return
        n = len(path)
        has_deeper = any(
            len(p) > n and p[:n] == path
            for paths in writer_to_driven_paths.values()
            for p in paths
        )
        if not has_deeper:
            regions.append((suffix, c_type, None))
            return
        if LOGIC.C_TYPE_IS_STRUCT(c_type, parser_state):
            for field, field_type in parser_state.struct_to_field_type_dict[
                c_type
            ].items():
                recurse(field_type, path + (field,), suffix + "." + field)
        elif LOGIC.C_TYPE_IS_ARRAY(c_type):
            elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type)
            sub_t = elem_t
            for d in dims[1:]:
                sub_t += f"[{d}]"
            for i in range(dims[0]):
                recurse(sub_t, path + (i,), suffix + f"({i})")
        else:
            raise Exception(
                f"Global wire driven paths descend below scalar type {c_type} "
                f"at {path}? Should be unreachable after PY_TO_LOGIC validation."
            )

    recurse(base_c_type, (), "")
    return regions


def GLOBAL_WIRE_INST_FIELD_TEXT(func_inst, field, parser_state):
    """`<MAIN>.<instance path>.<field>`: where `field` (a global wire, or a
    writer's readback input) sits in the module_to_global / global_to_module
    record of the function instance `func_inst`, after that record's name."""
    text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(func_inst, parser_state)
    for tok in func_inst.split(LOGIC.SUBMODULE_MARKER)[1:]:
        text += "." + WIRE_TO_VHDL_NAME(tok)
    return text + "." + field


class TopAssignment(NamedTuple):
    """One concurrent assignment of the top level's global wire connections:
    `target <= source;`, or zeros of `c_type` when `source` is None."""

    target: str  # The VHDL name assigned
    source: Optional[str]  # The VHDL expression that drives it; None: zeros
    c_type: str  # The C type of the target, for zeros


class GlobalWireConnection(NamedTuple):
    """The top level's connections of one shared global wire
    (GLOBAL_WIRE_CONNECTIONS)."""

    wire: str
    insts: tuple  # Sorted instances of its writers and readers: one clock, unless async or checked per leaf
    assignments: tuple  # TopAssignments in emission order: its Output port, each reader, each readback input


def GLOBAL_WIRE_CONNECTIONS(parser_state):
    """Plan the top level's global wire section from
    ParserState.global_wire_access (LOGIC.GLOBAL_WIRE_WRITERS / _READERS).
    Returns ([GlobalWireConnection of each shared wire, sorted by name],
    [TopAssignment zeroing the readback input of each writer of an unshared
    wire]).

    A shared wire (LOGIC.GLOBAL_VAR_IS_SHARED, not an instance array's) is
    driven by its writer instance's module_to_global field, by its Input pin
    when nothing writes it, or, with several writer functions, region by
    region (BUILD_MULTI_WRITER_REGIONS), a region nobody drives being zero. It
    drives its Output port if it is one, the global_to_module field of each
    instance that reads it (sorted) and each writer's readback input: zero in
    the regions the writer drives itself, the owner's live value in the others
    (flattened-leaf semantics for a writer reading foreign leaves).

    A wire only its one writer uses has no shared record field, but a writer
    that reads it back still has the readback input in its global_to_module
    record: all zeros, as no other writer exists and the writer's own regions
    read zero."""
    shared = set()
    for var_name in parser_state.global_vars:
        part_of_inst_array = (var_name in parser_state.inst_array_dict.keys()) or (
            var_name in parser_state.inst_array_dict.values()
        )
        if LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state) and not part_of_inst_array:
            shared.add(var_name)

    connections = []
    for var_name in sorted(shared):
        var_info = parser_state.global_vars[var_name]
        writers = LOGIC.GLOBAL_WIRE_WRITERS(parser_state, var_name)
        writer_inst = {}  # writer function -> its one instance
        for use in writers:
            if len(use.insts) > 1:
                raise Exception(
                    f"More than one instance trying to write to global {var_name}: {list(use.insts)}!"
                )
            writer_inst[use.func] = use.insts[0]

        def inst_text(func_inst, field=var_name):
            return GLOBAL_WIRE_INST_FIELD_TEXT(func_inst, field, parser_state)

        # regions: None for one writer or none (byte-identical to the original
        # single-writer emission); else BUILD_MULTI_WRITER_REGIONS' list of
        # (vhdl_suffix, region_c_type, owner_func_or_None) covering the wire's
        # whole type tree. Several writer functions of one compound global are
        # legal iff each one's driven leaf paths are pairwise disjoint, which
        # PY_TO_LOGIC's wire rules have already checked; C never has them.
        regions = None
        writer_write_text = {}  # writer function -> "module_to_global.<inst path>"
        write_text = None  # the whole wire's driver, without regions
        if len(writers) > 1:
            for use in writers:
                writer_write_text[use.func] = "module_to_global." + inst_text(
                    writer_inst[use.func]
                )
            regions = BUILD_MULTI_WRITER_REGIONS(
                var_info.type_name,
                {use.func: set(use.driven) for use in writers},
                parser_state,
            )
        elif len(writers) == 1:
            write_text = "module_to_global." + inst_text(writer_inst[writers[0].func])
        elif var_name in parser_state.input_wires:
            # No write side driving this global wire: last chance is a top
            # level input
            write_text = var_name
        else:
            raise Exception(
                f"Looks like variable {var_name} is never written? Maybe missing a #pragma MAIN somewhere?"
            )

        def drive(target, zero_owner=None):
            """The assignments of the whole wire's `target` from its writers:
            one per region of a split wire (zero where nobody, or `zero_owner`,
            drives it), else one."""
            if regions is None:
                return [TopAssignment(target, write_text, var_info.type_name)]
            return [
                TopAssignment(
                    target + suffix,
                    writer_write_text[owner] + suffix
                    if owner is not None and owner != zero_owner
                    else None,
                    region_type,
                )
                for suffix, region_type, owner in regions
            ]

        assignments = []
        # One reader of the wire might be an output port
        if var_name in parser_state.output_wires:
            assignments += drive(var_name)
        read_insts = sorted(
            {
                inst
                for use in LOGIC.GLOBAL_WIRE_READERS(parser_state, var_name)
                for inst in use.insts
            }
        )
        for read_inst in read_insts:
            assignments += drive("global_to_module." + inst_text(read_inst))
        # Writers that read their own wire back
        for use in writers:
            if use.readback is None:
                continue
            rb_text = "global_to_module." + inst_text(writer_inst[use.func], use.readback)
            if regions is None:
                assignments.append(TopAssignment(rb_text, None, var_info.type_name))
            else:
                assignments += drive(rb_text, zero_owner=use.func)
        connections.append(
            GlobalWireConnection(
                var_name,
                tuple(sorted(set(writer_inst.values()) | set(read_insts))),
                tuple(assignments),
            )
        )

    unshared_feeds = []
    for var_name, var_info in parser_state.global_vars.items():
        if var_name in shared:
            continue
        for use in parser_state.global_wire_access.get(var_name, {}).values():
            if use.readback is None:
                continue
            for func_inst in use.insts:
                unshared_feeds.append(
                    TopAssignment(
                        "global_to_module."
                        + GLOBAL_WIRE_INST_FIELD_TEXT(
                            func_inst, use.readback, parser_state
                        ),
                        None,
                        var_info.type_name,
                    )
                )
    return connections, unshared_feeds


def TOP_ASSIGNMENT_TEXT(assignment, parser_state):
    """The VHDL line of a TopAssignment."""
    source = assignment.source
    if source is None:
        source = C_TYPE_STR_TO_VHDL_NULL_STR(assignment.c_type, parser_state)
    return f"{assignment.target} <= {source};\n"


def MAIN_RESET_SOURCE_TEXT(main_func, parser_state):
    """The top-level std_logic a MAIN instance's RESET port maps to: its
    reset pin's bit, or the bit its reset Wire's one writer instance drives
    into module_to_global (the routing user clock wires take)."""
    key = parser_state.main_resets[main_func].source
    if key in parser_state.input_wires:
        return key + "(0)"
    insts = sorted(
        inst
        for use in LOGIC.GLOBAL_WIRE_WRITERS(parser_state, key)
        for inst in use.insts
    )
    if len(insts) != 1:
        raise Exception(f"Reset wire {key} needs one writer instance, has {insts}")
    return (
        "module_to_global."
        + GLOBAL_WIRE_INST_FIELD_TEXT(insts[0], key, parser_state)
        + "(0)"
    )


def WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params, is_final_top=False):
    text = ""
    text += "library ieee;" + "\n"
    text += "use ieee.std_logic_1164.all;" + "\n"
    text += "use ieee.numeric_std.all;" + "\n"

    # Include C defined structs
    text += "use work.c_structs_pkg.all;\n"
    # Include clock cross types
    if NEEDS_GLOBAL_WIRES_VHDL_PACKAGE(parser_state):
        text += "use work.global_wires_pkg.all;\n"

    # Hash for multi main is just hash of main pipes
    hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)

    # Entity and file name
    entity_name = ""
    if not is_final_top:
        entity_name = SYN.TOP_LEVEL_MODULE + hash_ext
    else:
        entity_name = SYN.TOP_LEVEL_MODULE
    filename = entity_name + VHDL_FILE_EXT

    text += (
        """
  entity """
        + entity_name
        + """ is
port(
-- All clocks
"""
    )
    # All user generated clocks
    all_user_clks = SYN.GET_ALL_USER_CLOCKS(parser_state)

    # All the clocks
    all_clks = set()
    for main_func in parser_state.main_mhz:
        clk_ext_str = CLK_EXT_STR(main_func, parser_state)
        clk_name = "clk_" + clk_ext_str
        all_clks.add(clk_name)
    for clk_name in sorted(list(all_clks)):
        # User clocks declared internally and are no longer output...
        if clk_name in all_user_clks:
            pass  # text += clk_name + "_out : out std_logic;\n"
        else:
            # Regular clocks are inputs
            text += clk_name + " : in std_logic;\n"

    # Top level port shared global wires
    global_io_text = ""
    for var_name, var_info in parser_state.global_vars.items():
        if var_name in parser_state.output_wires:
            vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(var_info.type_name, parser_state)
            global_io_text += var_name + " : out " + vhdl_type + ";\n"
        if var_name in parser_state.input_wires:
            vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(var_info.type_name, parser_state)
            global_io_text += var_name + " : in " + vhdl_type + ";\n"
    if global_io_text != "":
        text += (
            """
-- Global wires marked as top level IO
"""
            + global_io_text
        )

    main_func_io_text = ""
    # IO
    for main_func in parser_state.main_mhz:
        main_func_logic = parser_state.LogicInstLookupTable[main_func]
        # Inputs
        for input_port in main_func_logic.inputs:
            c_type = main_func_logic.wire_to_c_type[input_port]
            vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
            main_func_io_text += (
                main_func + "_" + input_port + " : in " + vhdl_type + ";\n"
            )
        # Outputs
        for output_port in main_func_logic.outputs:
            c_type = main_func_logic.wire_to_c_type[output_port]
            vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
            main_func_io_text += (
                main_func + "_" + output_port + " : out " + vhdl_type + ";\n"
            )

    if main_func_io_text != "":
        text += (
            """
-- IO for each main func
"""
            + main_func_io_text
        )

    # Remove last two chars
    text = text[0 : len(text) - 2]

    text += (
        """
  );
end """
        + entity_name
        + """;
architecture arch of """
        + entity_name
        + """ is

attribute syn_keep : boolean;
attribute keep : string;
attribute dont_touch : string;

"""
    )

    # User defined clocks
    if len(all_user_clks) > 0:
        text += """-- User defined clocks\n"""
        for clk_name in sorted(list(all_user_clks)):
            text += "signal " + clk_name + " : std_logic;\n"
            text += "attribute syn_keep of " + clk_name + """: signal is true;\n"""
            text += "attribute keep of " + clk_name + """: signal is "true";\n"""
            text += "attribute dont_touch of " + clk_name + """: signal is "true";\n"""

    # Clock cross wires
    has_global_to_module = False
    has_module_to_global = False
    for main_func in parser_state.main_mhz:
        main_func_logic = parser_state.LogicInstLookupTable[main_func]
        if LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(main_func_logic, parser_state):
            has_global_to_module = True
        if LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(main_func_logic, parser_state):
            has_module_to_global = True
    if has_module_to_global:
        text += """
-- Global/clock crossing wires from modules to global area
signal module_to_global : module_to_global_t;"""
    if has_global_to_module:
        text += """
-- Global/clock crossing wires from the global area to modules
signal global_to_module : global_to_module_t;
"""

    # Clock cross output intermediate wires
    # (since can have multiple read side connections)
    for var_name in parser_state.clk_cross_var_info:
        write_func, read_func = parser_state.clk_cross_var_info[
            var_name
        ].write_read_funcs
        if read_func in parser_state.FuncLogicLookupTable:  # Might be unused read side
            read_func_logic = parser_state.FuncLogicLookupTable[read_func]
            for out_port in read_func_logic.outputs:
                vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                    out_port, read_func_logic, parser_state
                )
                text += (
                    "signal clk_cross_"
                    + var_name
                    + "_"
                    + out_port
                    + " : "
                    + vhdl_type_str
                    + ";\n"
                )

    # Dont touch IO
    if not is_final_top:
        # IO
        for main_func in parser_state.main_mhz:
            main_func_logic = parser_state.LogicInstLookupTable[main_func]
            main_entity_name = GET_ENTITY_NAME(
                main_func,
                main_func_logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            # The inputs regs of the logic
            for input_name in main_func_logic.inputs:
                # Get type for input
                vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                    input_name, main_func_logic, parser_state
                )
                text += (
                    "signal "
                    + main_entity_name
                    + "_"
                    + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                    + "_input_reg : "
                    + vhdl_type_str
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(input_name, main_func_logic, parser_state)
                    + ";"
                    + "\n"
                )
                if not is_final_top:
                    # Dont touch
                    text += (
                        "attribute syn_keep of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                        + """_input_reg : signal is true;\n"""
                    )
                    text += (
                        "attribute keep of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                        + """_input_reg : signal is "true";\n"""
                    )
                    text += (
                        "attribute dont_touch of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                        + """_input_reg : signal is "true";\n"""
                    )

            text += "\n"

            # Output regs and signals
            for output_port in main_func_logic.outputs:
                output_vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                    output_port, main_func_logic, parser_state
                )
                text += (
                    "signal "
                    + main_func
                    + "_"
                    + WIRE_TO_VHDL_NAME(output_port, main_func_logic)
                    + "_output : "
                    + output_vhdl_type_str
                    + ";"
                    + "\n"
                )
                text += (
                    "signal "
                    + main_entity_name
                    + "_"
                    + WIRE_TO_VHDL_NAME(output_port, main_func_logic)
                    + "_output_reg : "
                    + output_vhdl_type_str
                    + ";"
                    + "\n"
                )
                if not is_final_top:
                    # Dont touch
                    text += (
                        "attribute syn_keep of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(output_port, main_func_logic)
                        + """_output_reg : signal is true;\n"""
                    )
                    text += (
                        "attribute keep of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(output_port, main_func_logic)
                        + """_output_reg : signal is "true";\n"""
                    )
                    text += (
                        "attribute dont_touch of "
                        + main_entity_name
                        + "_"
                        + WIRE_TO_VHDL_NAME(output_port, main_func_logic)
                        + """_output_reg : signal is "true";\n"""
                    )

        text += "\n"

    text += """
begin
"""

    # Connect user defined clocks from clock crossing wires
    if len(parser_state.clk_mhz) > 0:
        text += "-- User defined clocks\n"
        for clk_var_name, clk_mhz in parser_state.clk_mhz.items():
            # Get info on this var
            clk_group = None
            if clk_var_name in parser_state.clk_group:
                clk_group = parser_state.clk_group[clk_var_name]
            clk_name = "clk_" + CLK_MHZ_GROUP_TEXT(clk_mhz, clk_group)
            if clk_var_name in parser_state.clk_cross_var_info:
                raise Exception(
                    f"User defined clock wire {clk_var_name} should not be marked as clock crossing! Use simple global wires instead."
                )
            # Get info on write side (no read side)
            writers = LOGIC.GLOBAL_WIRE_WRITERS(parser_state, clk_var_name)
            if len(writers) > 1:
                raise Exception(
                    f"More than one function trying to write to global {clk_var_name}: {[use.func for use in writers]}!"
                )
            if len(writers) > 0:
                write_insts = writers[0].insts
                if len(write_insts) > 1:
                    raise Exception(
                        f"More than one instance trying to write to global {clk_var_name}: {list(write_insts)}!"
                    )
                # Assemble driver write wire text
                write_text = (
                    "module_to_global."
                    + GLOBAL_WIRE_INST_FIELD_TEXT(
                        write_insts[0], clk_var_name, parser_state
                    )
                    + "(0)"
                )
            else:
                # No write side found, last chance is if a top level input
                if clk_var_name in parser_state.input_wires:
                    write_text = clk_var_name + "(0)"
                else:
                    raise Exception(
                        f"User defined clock {clk_var_name} is not driven/assigned anywhere?"
                    )

            # Is struct wrapped array of 1 unsigned 0 downto 0
            text += clk_name + " <= " + write_text + ";\n"
            # No longer connect to output...
            # text += clk_name + "_out <= " + clk_name + ";\n"

    # IO regs
    if not is_final_top:
        text += "\n"
        text += " " + "-- IO regs\n"

        for main_func in parser_state.main_mhz:
            clk_ext_str = CLK_EXT_STR(main_func, parser_state)
            text += " " + "process(clk_" + clk_ext_str + ") is" + "\n"
            text += " " + "begin" + "\n"
            text += " " + " " + "if rising_edge(clk_" + clk_ext_str + ") then" + "\n"
            main_func_logic = parser_state.LogicInstLookupTable[main_func]
            main_entity_name = GET_ENTITY_NAME(
                main_func,
                main_func_logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            # Register inputs
            for input_name in main_func_logic.inputs:
                # Get type for input
                vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                    input_name, main_func_logic, parser_state
                )
                text += (
                    " "
                    + " "
                    + " "
                    + main_entity_name
                    + "_"
                    + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                    + "_input_reg <= "
                    + main_func
                    + "_"
                    + WIRE_TO_VHDL_NAME(input_name, main_func_logic)
                    + ";"
                    + "\n"
                )

            # Output regs
            for out_wire in main_func_logic.outputs:
                text += (
                    " "
                    + " "
                    + " "
                    + main_entity_name
                    + "_"
                    + WIRE_TO_VHDL_NAME(out_wire, main_func_logic)
                    + "_output_reg <= "
                    + main_func
                    + "_"
                    + WIRE_TO_VHDL_NAME(out_wire, main_func_logic)
                    + "_output;"
                    + "\n"
                )

            text += " " + " " + "end if;" + "\n"
            text += " " + "end process;" + "\n"

    # Output wire connection
    if not is_final_top:
        for main_func in parser_state.main_mhz:
            main_func_logic = parser_state.LogicInstLookupTable[main_func]
            main_entity_name = GET_ENTITY_NAME(
                main_func,
                main_func_logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            # Connect to top output port
            for out_wire in main_func_logic.outputs:
                text += (
                    " "
                    + main_func
                    + "_"
                    + WIRE_TO_VHDL_NAME(out_wire, main_func_logic)
                    + " <= "
                    + main_entity_name
                    + "_"
                    + WIRE_TO_VHDL_NAME(out_wire, main_func_logic)
                    + "_output_reg;"
                    + "\n"
                )

    text += """
-- Instantiate each main
-- main functions are always clock enabled, always running
"""
    # Main instances
    for main_func in parser_state.main_mhz:
        main_func_logic = parser_state.LogicInstLookupTable[main_func]
        main_entity_name = GET_ENTITY_NAME(
            main_func,
            main_func_logic,
            multimain_timing_params.TimingParamsLookupTable,
            parser_state,
        )
        clk_ext_str = CLK_EXT_STR(main_func, parser_state)

        # ENTITY
        main_needs_clk = LOGIC_NEEDS_CLOCK(
            main_func,
            main_func_logic,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
        )
        main_needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
            main_func_logic, parser_state
        )
        main_needs_reset = LOGIC_NEEDS_RESET(
            main_func,
            main_func_logic,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
        )
        main_needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
            main_func_logic, parser_state
        )  # , multimain_timing_params.TimingParamsLookupTable)
        main_needs_module_to_global = LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(
            main_func_logic, parser_state
        )  # , multimain_timing_params.TimingParamsLookupTable)

        text += main_entity_name + " : entity work." + main_entity_name + " "
        port_start_text = "port map (\n"
        port_text = ""
        port_text += port_start_text
        # Clock
        if main_needs_clk:
            port_text += "clk_" + clk_ext_str + ",\n"
        # Clock enable
        if main_needs_clk_en:
            port_text += "to_unsigned(1,1),\n"
        # Reset
        if main_needs_reset:
            port_text += MAIN_RESET_SOURCE_TEXT(main_func, parser_state) + ",\n"
        # Clock cross in
        if main_needs_global_to_module:
            port_text += "global_to_module." + main_func + ",\n"
        # Clock cross out
        if main_needs_module_to_global:
            port_text += "module_to_global." + main_func + ",\n"
        # Inputs
        for in_port in main_func_logic.inputs:
            if is_final_top:
                in_wire = main_func + "_" + in_port
            else:
                in_wire = main_entity_name + "_" + in_port + "_input_reg"
            port_text += WIRE_TO_VHDL_NAME(in_wire, main_func_logic)
            port_text += ",\n"
        # Outputs
        for out_port in main_func_logic.outputs:
            out_wire = main_func + "_" + out_port
            port_text += WIRE_TO_VHDL_NAME(out_wire, main_func_logic)
            if not is_final_top:
                port_text += "_output"
            port_text += ",\n"

        if port_text != port_start_text:
            # Remove last two chars
            port_text = port_text[0 : len(port_text) - 2]
            port_text += ")"
            text += port_text

        text += ";\n\n"

    # Code very similar code gen to below instantiating special arb clock crossings
    # Arb crossings
    if len(parser_state.arb_handshake_infos) > 0:
        text += """
-- Instantiate each arbitrated handshake clock crossing
"""
    for arb_handshake_info in parser_state.arb_handshake_infos:
        # Get info on the two vars
        # Input
        input_state_reg_info = parser_state.global_vars[
            arb_handshake_info.input_var_name
        ]
        input_flow_control = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].flow_control
        input_write_func, input_read_func = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].write_read_funcs
        input_write_mains, input_read_mains = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].write_read_main_funcs
        # Output
        output_state_reg_info = parser_state.global_vars[
            arb_handshake_info.output_var_name
        ]
        output_flow_control = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].flow_control
        output_write_func, output_read_func = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].write_read_funcs
        output_write_mains, output_read_mains = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].write_read_main_funcs
        # Only single clock arb for now
        clk_ext_str = None
        all_mains = (
            input_write_mains
            | input_read_mains
            | output_write_mains
            | output_read_mains
        )
        # Check read side is all one clock domain
        if len(all_mains) > 0:
            clk_ext_strs = set()
            for main_i in all_mains:
                clk_ext_str_i = CLK_EXT_STR(main_i, parser_state)
                if clk_ext_str_i not in clk_ext_strs and (len(clk_ext_strs) > 0):
                    raise Exception(
                        f"Cannot have multiple clock domains on the arbitrated clock crossing pair {arb_handshake_info.input_var_name} {arb_handshake_info.output_var_name} {all_mains} {clk_ext_strs} doesnt match other main clock for {main_i}={clk_ext_str_i}!"
                    )
                clk_ext_strs.add(clk_ext_str_i)
            # if len(clk_ext_strs) > 1:
            #  raise Exception(f"Cannot have multiple clock domains on the arbitrated clock crossing pair {arb_handshake_info.input_var_name} {arb_handshake_info.output_var_name} {clk_ext_strs}!")
            clk_ext_str = list(clk_ext_strs)[0]

        arb_inst_name = (
            arb_handshake_info.input_var_name
            + """_"""
            + arb_handshake_info.output_var_name
        )
        text += (
            arb_inst_name
            + """ : entity work.arb_clk_cross_"""
            + arb_inst_name
            + """ port map
(
"""
        )
        text += "clk => clk_" + clk_ext_str + ",\n"

        var_names = [
            (arb_handshake_info.input_var_name, "input_arb_"),
            (arb_handshake_info.output_var_name, "output_arb_"),
        ]
        for var_name, io_prefix in var_names:
            # Get info on this var
            var_info = parser_state.global_vars[var_name]
            flow_control = parser_state.clk_cross_var_info[var_name].flow_control
            write_func, read_func = parser_state.clk_cross_var_info[
                var_name
            ].write_read_funcs
            write_func_insts = parser_state.FuncToInstances[write_func]
            write_mains, read_mains = parser_state.clk_cross_var_info[
                var_name
            ].write_read_main_funcs
            write_func_logic = parser_state.FuncLogicLookupTable[write_func]
            read_func_logic = parser_state.FuncLogicLookupTable[read_func]
            read_func_insts = parser_state.FuncToInstances[read_func]
            for write_func_inst_i, write_func_inst in enumerate(
                sorted(write_func_insts)
            ):
                write_func_inst_toks = write_func_inst.split(
                    LOGIC.SUBMODULE_MARKER
                )
                # Start with main func then apply hier instances
                write_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    write_func_inst, parser_state
                )
                for write_func_inst_tok in write_func_inst_toks[
                    1 : len(write_func_inst_toks) - 1
                ]:
                    write_func_inst_str = WIRE_TO_VHDL_NAME(write_func_inst_tok)
                    write_text += "." + write_func_inst_str
                write_text += "." + write_func
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(write_func_logic, parser_state):
                    # Clk in enable
                    text += (
                        io_prefix
                        + "in_clk_en_"
                        + str(write_func_inst_i)
                        + " => module_to_global."
                        + write_text
                        + "_"
                        + LOGIC.CLOCK_ENABLE_NAME
                        + ",\n"
                    )
                # Clk cross in data from pipeline output
                for input_port in write_func_logic.inputs:
                    text += (
                        io_prefix
                        + input_port
                        + "_"
                        + str(write_func_inst_i)
                        + " => "
                        + "module_to_global."
                        + write_text
                        + "_"
                        + input_port
                        + ",\n"
                    )
                for output_port in write_func_logic.outputs:
                    text += (
                        io_prefix
                        + "wr_"
                        + output_port
                        + "_"
                        + str(write_func_inst_i)
                        + " => "
                        + "global_to_module."
                        + write_text
                        + "_"
                        + output_port
                        + ",\n"
                    )
            # Clk cross out data to pipeline input
            for read_func_inst_i, read_func_inst in enumerate(sorted(read_func_insts)):
                read_func_inst_toks = read_func_inst.split(LOGIC.SUBMODULE_MARKER)
                # Start with main func then apply hier instances
                read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    read_func_inst, parser_state
                )
                for read_func_inst_tok in read_func_inst_toks[
                    1 : len(read_func_inst_toks) - 1
                ]:
                    read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                    read_text += "." + read_func_inst_str
                read_text += "." + read_func
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(read_func_logic, parser_state):
                    # Clk out enable
                    text += (
                        io_prefix
                        + "out_clk_en_"
                        + str(read_func_inst_i)
                        + " => module_to_global."
                        + read_text
                        + "_"
                        + LOGIC.CLOCK_ENABLE_NAME
                        + ",\n"
                    )
                for input_port in read_func_logic.inputs:
                    text += (
                        io_prefix
                        + input_port
                        + "_"
                        + str(read_func_inst_i)
                        + " => "
                        + "module_to_global."
                        + read_text
                        + "_"
                        + input_port
                        + ",\n"
                    )
                # Output ports
                for output_port in read_func_logic.outputs:
                    text += (
                        io_prefix
                        + "rd_"
                        + output_port
                        + "_"
                        + str(read_func_inst_i)
                        + " => "
                        + "global_to_module."
                        + read_text
                        + "_"
                        + output_port
                        + ",\n"
                    )

        text = text.strip("\n").strip(",")
        text += """
);
"""

    # Clock crossings
    non_arb_clk_cross_vars = {}
    for var_name, var_info in parser_state.clk_cross_var_info.items():
        if not var_info.is_part_of_arb_handshake:
            non_arb_clk_cross_vars[var_name] = var_info
    if len(non_arb_clk_cross_vars) > 0:
        text += """
-- Instantiate each unidirectional data clock crossing
"""
        for var_name in non_arb_clk_cross_vars:
            # Get info on this var
            var_info = parser_state.global_vars[var_name]
            flow_control = parser_state.clk_cross_var_info[var_name].flow_control
            write_func, read_func = parser_state.clk_cross_var_info[
                var_name
            ].write_read_funcs
            write_mains, read_mains = parser_state.clk_cross_var_info[
                var_name
            ].write_read_main_funcs
            write_func_insts = parser_state.FuncToInstances[write_func]

            # Defaults for disconnected read side
            read_clk_ext_str = None
            # Check read side is all one clock domain
            if len(read_mains) > 0:
                read_clk_ext_strs = set()
                for read_main in read_mains:
                    read_clk_ext_str = CLK_EXT_STR(read_main, parser_state)
                    read_clk_ext_strs.add(read_clk_ext_str)
                if len(read_clk_ext_strs) > 1:
                    raise Exception(
                        f"Cannot have multiple clock domains on the read side of clock crossing {var_name}!"
                    )
                read_clk_ext_str = list(read_clk_ext_strs)[0]

            # Default disconnected write side
            write_clk_ext_str = None
            # Check write side is all one clock domain
            if len(write_mains) > 0:
                write_clk_ext_strs = set()
                for write_main in write_mains:
                    write_clk_ext_str = CLK_EXT_STR(write_main, parser_state)
                    write_clk_ext_strs.add(write_clk_ext_str)
                if len(write_clk_ext_strs) > 1:
                    raise Exception(
                        f"Cannot have multiple clock domains on the write side of clock crossing {var_name}!"
                    )
                write_clk_ext_str = list(write_clk_ext_strs)[0]
            # Disconnected read side
            if read_clk_ext_str is None:
                read_clk_ext_str = write_clk_ext_str

            # Try to resolve multiple matches
            if var_info.path_id is not None:
                internal_path_id = var_info.path_id.replace(
                    "/", LOGIC.SUBMODULE_MARKER
                )
                # Try to resolve to a specific instance
                matching_insts = []
                for write_func_inst in write_func_insts:
                    if internal_path_id in write_func_inst:
                        matching_insts.append(write_func_inst)
                write_func_insts = matching_insts

            # Cant have multiple write sides
            if len(write_func_insts) > 1:
                print("More than one use of", write_func)
                print(write_func_insts)
                print("Missing #pragma ID_INST?")
                sys.exit(-1)

            write_func_logic = parser_state.FuncLogicLookupTable[write_func]

            # Read
            # Do not even write instance if dont have read side func
            if read_func in parser_state.FuncToInstances:
                read_func_logic = parser_state.FuncLogicLookupTable[read_func]
                read_func_insts = parser_state.FuncToInstances[read_func]
                if len(read_func_insts) > 1 and flow_control:
                    print(
                        "More than one use of flow controlled clock crossing func",
                        read_func,
                    )
                    sys.exit(-1)

                text += (
                    var_name
                    + """ : entity work.clk_cross_"""
                    + var_name
                    + """ port map
(
"""
                )
                # Clk in input
                text += "in_clk => clk_" + write_clk_ext_str + ",\n"
                for write_func_inst in write_func_insts:
                    write_func_inst_toks = write_func_inst.split(
                        LOGIC.SUBMODULE_MARKER
                    )
                    # Start with main func then apply hier instances
                    write_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                        write_func_inst, parser_state
                    )
                    for write_func_inst_tok in write_func_inst_toks[
                        1 : len(write_func_inst_toks) - 1
                    ]:
                        write_func_inst_str = WIRE_TO_VHDL_NAME(write_func_inst_tok)
                        write_text += "." + write_func_inst_str
                    write_text += "." + write_func
                    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
                        write_func_logic, parser_state
                    ):
                        # Clk in enable
                        text += (
                            "in_clk_en => module_to_global."
                            + write_text
                            + "_"
                            + LOGIC.CLOCK_ENABLE_NAME
                            + ",\n"
                        )
                    # Clk cross in data from pipeline output
                    for input_port in write_func_logic.inputs:
                        text += (
                            input_port
                            + " => "
                            + "module_to_global."
                            + write_text
                            + "_"
                            + input_port
                            + ",\n"
                        )
                    for output_port in write_func_logic.outputs:
                        text += (
                            "wr_"
                            + output_port
                            + " => "
                            + "global_to_module."
                            + write_text
                            + "_"
                            + output_port
                            + ",\n"
                        )
                # Clk out input
                text += "out_clk => clk_" + read_clk_ext_str + ",\n"
                # Clk cross out data to pipeline input
                for read_func_inst in read_func_insts:
                    read_func_inst_toks = read_func_inst.split(
                        LOGIC.SUBMODULE_MARKER
                    )
                    # Start with main func then apply hier instances
                    read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                        read_func_inst, parser_state
                    )
                    for read_func_inst_tok in read_func_inst_toks[
                        1 : len(read_func_inst_toks) - 1
                    ]:
                        read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                        read_text += "." + read_func_inst_str
                    read_text += "." + read_func
                    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
                        read_func_logic, parser_state
                    ):
                        # Clk out enable
                        text += (
                            "out_clk_en => module_to_global."
                            + read_text
                            + "_"
                            + LOGIC.CLOCK_ENABLE_NAME
                            + ",\n"
                        )
                    for input_port in read_func_logic.inputs:
                        text += (
                            input_port
                            + " => "
                            + "module_to_global."
                            + read_text
                            + "_"
                            + input_port
                            + ",\n"
                        )
                # Output port intermediate wire
                for output_port in read_func_logic.outputs:
                    text += (
                        "rd_"
                        + output_port
                        + " => clk_cross_"
                        + var_name
                        + "_"
                        + output_port
                        + ",\n"
                    )
                text = text.strip("\n").strip(",")
                text += """
);
"""
                # Outputs wires
                # Can have multiple outputs/read funcs
                for read_func_inst in read_func_insts:
                    read_func_inst_toks = read_func_inst.split(
                        LOGIC.SUBMODULE_MARKER
                    )
                    # Start with main func then apply hier instances
                    read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                        read_func_inst, parser_state
                    )
                    for read_func_inst_tok in read_func_inst_toks[
                        1 : len(read_func_inst_toks) - 1
                    ]:
                        read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                        read_text += "." + read_func_inst_str
                    read_text += "." + read_func
                    for output_port in read_func_logic.outputs:
                        text += (
                            "global_to_module."
                            + read_text
                            + "_"
                            + output_port
                            + " <= clk_cross_"
                            + var_name
                            + "_"
                            + output_port
                            + ";\n"
                        )
                text += "\n"

    # Connections for normal global regs used in multiple funcs
    # (excluded special instance array multi driver vars etc)
    connections, unshared_feeds = GLOBAL_WIRE_CONNECTIONS(parser_state)
    if len(connections) > 0:
        text += """
-- Directly connected global wires
"""
    for connection in connections:
        # The functions of a shared global run on one clock, unless it is an
        # async wire or the front end checked its clocks leaf by leaf
        clk_names = {
            CLK_EXT_STR(
                LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(inst, parser_state),
                parser_state,
            )
            for inst in connection.insts
        }
        if (
            len(clk_names) > 1
            and connection.wire not in parser_state.async_wires
            and connection.wire not in parser_state.wire_clocks_checked
        ):
            raise Exception(
                f"Cannot have multiple clock domains for shared global {connection.wire}! {sorted(clk_names)} {list(connection.insts)}"
            )
        for assignment in connection.assignments:
            text += TOP_ASSIGNMENT_TEXT(assignment, parser_state)
        text += "\n"
    # Readback feeds for UNSHARED wires: the writer's entity still has a
    # <var>_PYPELINE_READBACK global_to_module input that must be driven
    for assignment in unshared_feeds:
        text += TOP_ASSIGNMENT_TEXT(assignment, parser_state)

    # WRITE SIDE connections for instance array special multi driver global wires, etc
    write_inst_array_vars = set()
    for var_name, var_info in parser_state.global_vars.items():
        if LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state) and (
            var_name in parser_state.inst_array_dict.keys()
        ):
            # "Write"-like if not used as read only
            is_wr_like = True
            for func_name in var_info.used_in_funcs:
                # Must be used in a func that has instance, not just defined
                if func_name not in parser_state.FuncToInstances:
                    continue
                func_logic = parser_state.FuncLogicLookupTable[func_name]
                if var_name in func_logic.read_only_global_wires:
                    is_wr_like = False
                    # print(var_name, "not wr like, read only in ",func_logic.func_name)
                    break
            if is_wr_like:
                write_inst_array_vars.add(var_name)
    if len(write_inst_array_vars) > 0:
        text += f"""
-- Multiple write-side global shared variable instances driving read only wires array {write_inst_array_vars}
"""
    for wr_var_name in write_inst_array_vars:
        wr_var_info = parser_state.global_vars[wr_var_name]
        # Global var with one or more write wires
        write_funcs = set()
        for func_name in wr_var_info.used_in_funcs:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            if wr_var_name in func_logic.state_regs:
                write_funcs.add(func_name)
            if wr_var_name in func_logic.write_only_global_wires:
                write_funcs.add(func_name)

        # Find all write instances
        write_insts = set()
        for write_func in write_funcs:
            write_insts |= parser_state.FuncToInstances[write_func]

        # Find the many read funcs that read the special array version of variable
        rd_var_name = parser_state.inst_array_dict[wr_var_name]
        rd_var_info = parser_state.global_vars[rd_var_name]
        if not LOGIC.C_TYPE_IS_ARRAY(rd_var_info.type_name):
            raise Exception(
                f"Instance array read variable {rd_var_name} is not an array!"
            )
        elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(
            rd_var_info.type_name
        )
        if len(dims) != 1:
            raise Exception(
                f"Instance array read variable {rd_var_name} is not a 1D array!"
            )
        if len(write_insts) != dims[0]:
            raise Exception(
                f"{write_insts}\nInstance array read variable {rd_var_name} is defined with array sized {dims[0]} when actually has {len(write_insts)} write-side instances to wr var {wr_var_name}!"
            )
        read_funcs = set()
        for func_name in rd_var_info.used_in_funcs:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            if rd_var_name in func_logic.read_only_global_wires:
                read_funcs.add(func_name)

        # Find the many read insts
        read_insts = set()
        for read_func_name in read_funcs:
            if read_func_name in parser_state.FuncToInstances:
                read_insts |= parser_state.FuncToInstances[read_func_name]
            # else:
            #    raise Exception(f"No instances of reader func {read_func_name} which is reading side of INST_ARRAY var {rd_var_name}!? Also read in {read_funcs}")

        # Find main funcs for all insts
        # Find clock names for all main funcs, can only be one clock
        rw_func_insts = set()
        rw_func_insts |= read_insts
        rw_func_insts |= write_insts
        rw_clk_names = set()
        for rw_func_inst in rw_func_insts:
            rw_main_func = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                rw_func_inst, parser_state
            )
            rw_clk_name = CLK_EXT_STR(rw_main_func, parser_state)
            rw_clk_names.add(rw_clk_name)
            if len(rw_clk_names) > 1:
                raise Exception(
                    f"Cannot have multiple clock domains for write shared instance array global {wr_var_name}! {rw_clk_names}"
                )

        # Each read instance is a read of the N multiple drivers
        # if len(read_insts) == 0:
        #    raise Exception(f"No instances of reader funcs {read_funcs} which is reading sides of INST_ARRAY var {wr_var_name}!?")
        for read_func_inst in read_insts:
            # Assemble driven read wire text
            read_func_inst_toks = read_func_inst.split(LOGIC.SUBMODULE_MARKER)
            # Start with main func then apply hier instances
            read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                read_func_inst, parser_state
            )
            for read_func_inst_tok in read_func_inst_toks[1 : len(read_func_inst_toks)]:
                read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                read_text += "." + read_func_inst_str
            read_text += "." + rd_var_name

            # Assemble driver write wire text
            write_insts_list = sorted(list(write_insts))
            for write_inst_i in range(0, len(write_insts_list)):
                write_func_inst = write_insts_list[write_inst_i]
                write_func_inst_toks = write_func_inst.split(
                    LOGIC.SUBMODULE_MARKER
                )
                # Start with main func then apply hier instances
                write_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    write_func_inst, parser_state
                )
                for write_func_inst_tok in write_func_inst_toks[
                    1 : len(write_func_inst_toks)
                ]:
                    write_func_inst_str = WIRE_TO_VHDL_NAME(write_func_inst_tok)
                    write_text += "." + write_func_inst_str
                write_text += "." + wr_var_name

                text += (
                    "global_to_module."
                    + read_text
                    + "("
                    + str(write_inst_i)
                    + ")"
                    + " <= module_to_global."
                    + write_text
                    + ";\n"
                )

        text += "\n"

    # READ SIDE connections for instance array special multi driver global wires, etc
    read_inst_array_vars = set()
    for var_name, var_info in parser_state.global_vars.items():
        if LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state) and (
            var_name in parser_state.inst_array_dict.keys()
        ):
            is_rd_only = True
            for func_name in var_info.used_in_funcs:
                func_logic = parser_state.FuncLogicLookupTable[func_name]
                if var_name not in func_logic.read_only_global_wires:
                    is_rd_only = False
                    # print(var_name, "not read only in ",func_logic.func_name)
                    break
            if is_rd_only:
                read_inst_array_vars.add(var_name)
    if len(read_inst_array_vars) > 0:
        text += f"""
-- Array of global read only variable write-side wires for multiple read side instances {read_inst_array_vars}
"""
    for rd_var_name in read_inst_array_vars:
        rd_var_info = parser_state.global_vars[rd_var_name]
        # Find all read funcs
        read_funcs = set()
        for func_name in rd_var_info.used_in_funcs:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            if rd_var_name in func_logic.read_only_global_wires:
                read_funcs.add(func_name)

        # Find all read instances
        read_insts = set()
        for read_func in read_funcs:
            if read_func in parser_state.FuncToInstances:
                read_insts |= parser_state.FuncToInstances[read_func]
            # else:
            #    raise Exception(f"No instances of reader func {read_func} which is reading side of INST_ARRAY var {rd_var_name}!? Also read in {read_funcs}")

        # Find single write func inst that is driving the array
        wr_var_name = parser_state.inst_array_dict[rd_var_name]
        wr_var_info = parser_state.global_vars[wr_var_name]

        if not LOGIC.C_TYPE_IS_ARRAY(wr_var_info.type_name):
            raise Exception(
                f"Instance array write variable {wr_var_name} is not an array!"
            )
        elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(
            wr_var_info.type_name
        )
        if len(dims) != 1:
            raise Exception(
                f"Instance array write variable {wr_var_name} is not a 1D array!"
            )
        if len(read_insts) != dims[0]:
            raise Exception(
                f"{read_insts}\nInstance array write variable {wr_var_name} is defined with array sized {dims[0]} when actually has {len(read_insts)} read-side instances of rd var {rd_var_name}!"
            )

        write_funcs = set()
        for func_name in wr_var_info.used_in_funcs:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            if wr_var_name not in func_logic.read_only_global_wires:
                write_funcs.add(func_name)
        if len(write_funcs) > 1:
            raise Exception(
                f"More than one function trying to write to instance array global {wr_var_name}: {write_funcs}!"
            )
        write_func = list(write_funcs)[0]
        # Find the one write inst
        write_insts = parser_state.FuncToInstances[write_func]
        if len(write_insts) > 1:
            raise Exception(
                f"More than one instance trying to write to instance array global {wr_var_name}: {write_insts}!"
            )
        write_func_inst = list(write_insts)[0]

        # Find main funcs for all insts
        # Find clock names for all main funcs, can only be one clock
        rw_func_insts = set()
        rw_func_insts |= read_insts
        rw_func_insts.add(write_func_inst)
        rw_clk_names = set()
        for rw_func_inst in rw_func_insts:
            rw_main_func = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                rw_func_inst, parser_state
            )
            rw_clk_name = CLK_EXT_STR(rw_main_func, parser_state)
            rw_clk_names.add(rw_clk_name)
            if len(rw_clk_names) > 1:
                raise Exception(
                    f"Cannot have multiple clock domains for read shared instance array global {rd_var_name}! {rw_clk_names}"
                )

        # Determine write side array element text
        write_func_inst_toks = write_func_inst.split(LOGIC.SUBMODULE_MARKER)
        # Start with main func then apply hier instances
        write_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
            write_func_inst, parser_state
        )
        for write_func_inst_tok in write_func_inst_toks[1 : len(write_func_inst_toks)]:
            write_func_inst_str = WIRE_TO_VHDL_NAME(write_func_inst_tok)
            write_text += "." + write_func_inst_str
        write_text += "." + wr_var_name
        # Each read instance is reads from one of the write side array
        read_insts_list = sorted(list(read_insts))
        for read_inst_i in range(0, len(read_insts_list)):
            read_func_inst = read_insts_list[read_inst_i]
            # Assemble driven read wire text
            read_func_inst_toks = read_func_inst.split(LOGIC.SUBMODULE_MARKER)
            # Start with main func then apply hier instances
            read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                read_func_inst, parser_state
            )
            for read_func_inst_tok in read_func_inst_toks[1 : len(read_func_inst_toks)]:
                read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                read_text += "." + read_func_inst_str
            read_text += "." + rd_var_name

            # Assemble driver text
            text += (
                "global_to_module."
                + read_text
                + " <= module_to_global."
                + write_text
                + "("
                + str(read_inst_i)
                + ")"
                + ";\n"
            )

        text += "\n"

    text += """
end arch;
"""
    output_dir = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    WRITE_TEXT_IF_CHANGED(output_dir + "/" + filename, RENDER_TEXT(text, parser_state))


def GET_BLACKBOX_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    rv = "-- BLACKBOX\n"

    # Dont touch IO
    rv += "attribute syn_keep : boolean;\n"
    if SYN.SYN_TOOL is QUARTUS:
        rv += "attribute keep : boolean;\n"
    else:
        rv += "attribute keep : string;\n"
    rv += "attribute dont_touch : string;\n"

    # The inputs regs of the logic
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)
        rv += (
            "signal "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + "_input_reg : "
            + vhdl_type_str
            + " := "
            + WIRE_TO_VHDL_NULL_STR(input_name, Logic, parser_state)
            + ";"
            + "\n"
        )
        # Dont touch
        rv += (
            "attribute syn_keep of "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + """_input_reg : signal is true;\n"""
        )
        rv += "attribute keep of " + WIRE_TO_VHDL_NAME(input_name, Logic)
        if SYN.SYN_TOOL is QUARTUS:
            rv += """_input_reg : signal is true;\n"""
        else:
            rv += """_input_reg : signal is "true";\n"""
        rv += (
            "attribute dont_touch of "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + """_input_reg : signal is "true";\n"""
        )

    rv += "\n"

    # Output regs and signals
    for output_port in Logic.outputs:
        output_vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(output_port, Logic, parser_state)
        rv += (
            "signal "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + "_output_reg : "
            + output_vhdl_type_str
            + ";"
            + "\n"
        )
        # Dont touch
        rv += (
            "attribute syn_keep of "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + """_output_reg : signal is true;\n"""
        )
        rv += "attribute keep of " + WIRE_TO_VHDL_NAME(output_port, Logic)
        if SYN.SYN_TOOL is QUARTUS:
            rv += """_output_reg : signal is true;\n"""
        else:
            rv += """_output_reg : signal is "true";\n"""

        rv += (
            "attribute dont_touch of "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + """_output_reg : signal is "true";\n"""
        )

    rv += "\n"

    rv += "begin" + "\n"

    # No instance
    # IO regs only
    rv += " " + "-- IO regs\n"
    rv += " " + "process(clk) is" + "\n"
    rv += " " + "begin" + "\n"
    rv += (
        " "
        + " "
        + "if rising_edge(clk) then\n"
        + "   if "
        + LOGIC.CLOCK_ENABLE_NAME
        + "(0)='1' then"
        + "\n"
    )

    # Register inputs
    if needs_reset:
        rv += "   " + RESET_PORT_NAME + "_input_reg <= " + RESET_PORT_NAME + ";\n"
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)
        rv += (
            " "
            + " "
            + " "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + "_input_reg <= "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + ";"
            + "\n"
        )

    # Make output register?
    for out_wire in Logic.outputs:
        rv += (
            "   "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + "_output_reg <= "
            + WIRE_TO_VHDL_NULL_STR(out_wire, Logic, parser_state)
            + ";"
            + "\n"
        )

    rv += " " + " " + " end if;" + "\n"
    rv += " " + " " + "end if;" + "\n"
    rv += " " + "end process;" + "\n"

    # Connect to top output port
    for out_wire in Logic.outputs:
        rv += (
            " "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + " <= "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + "_output_reg;"
            + "\n"
        )

    return rv


def WRITE_LOGIC_TOP(
    inst_name,
    Logic,
    output_directory,
    parser_state,
    TimingParamsLookupTable,
    is_final_top=False,
):
    timing_params = TimingParamsLookupTable[inst_name]
    latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
    needs_clk = LOGIC_NEEDS_CLOCK(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state)
    needs_reset = LOGIC_NEEDS_RESET(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
        Logic, parser_state
    )  # , TimingParamsLookupTable)
    needs_module_to_global = LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(
        Logic, parser_state
    )  # , TimingParamsLookupTable)
    entity_name = GET_ENTITY_NAME(
        inst_name, Logic, TimingParamsLookupTable, parser_state
    )

    # Appending the wrapper suffix can exceed the identifier budget even
    # when the body name fits. Select, declare and name its file consistently.
    top_entity_name = EMITTED_NAME(
        entity_name + "_top" if not is_final_top else Logic.func_name, parser_state
    )
    filename = top_entity_name + ".vhd"

    rv = ""
    rv += "library ieee;" + "\n"
    rv += "use ieee.std_logic_1164.all;" + "\n"
    rv += "use ieee.numeric_std.all;" + "\n"
    # Include C defined structs
    rv += "use work.c_structs_pkg.all;\n"
    if needs_global_to_module or needs_module_to_global:
        # Include clock cross types
        rv += "use work.global_wires_pkg.all;\n"

    rv += "entity " + top_entity_name + " is" + "\n"

    rv += "port(" + "\n"
    rv += " clk : in std_logic;" + "\n"
    # Reset, registered like an input below so synthesis keeps the reset logic
    if needs_reset:
        rv += " " + RESET_PORT_NAME + " : in std_logic;\n"

    # Clock cross as needed
    if needs_global_to_module:
        rv += " global_to_module : in " + Logic.func_name + "_global_to_module_t;\n"
    if needs_module_to_global:
        rv += " module_to_global : out " + Logic.func_name + "_module_to_global_t;\n"

    # The inputs of the logic
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)
        rv += (
            " "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + " : in "
            + vhdl_type_str
            + ";"
            + "\n"
        )

    # Output is type of return wire
    for output_port in Logic.outputs:
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(output_port, Logic, parser_state)
        rv += (
            " "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + " : out "
            + vhdl_type_str
            + ";"
            + "\n"
        )

    rv = rv.strip("\n").strip(";")
    rv += ");" + "\n"

    rv += "end " + top_entity_name + ";" + "\n"
    rv += "architecture arch of " + top_entity_name + " is" + "\n"

    # Dont touch IO
    if not is_final_top:
        rv += "attribute syn_keep : boolean;\n"
        rv += "attribute keep : string;\n"
        rv += "attribute dont_touch : string;\n"

    # Keep clock?
    # rv += '''
    # attribute dont_touch of clk : signal is "true";
    # attribute keep of clk : signal is "true";
    # attribute syn_keep of clk : signal is true;
    #'''

    # The inputs regs of the logic
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)
        rv += (
            "signal "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + "_input_reg : "
            + vhdl_type_str
            + " := "
            + WIRE_TO_VHDL_NULL_STR(input_name, Logic, parser_state)
            + ";"
            + "\n"
        )
        if not is_final_top:
            # Dont touch
            rv += (
                "attribute syn_keep of "
                + WIRE_TO_VHDL_NAME(input_name, Logic)
                + """_input_reg : signal is true;\n"""
            )
            rv += (
                "attribute keep of "
                + WIRE_TO_VHDL_NAME(input_name, Logic)
                + """_input_reg : signal is "true";\n"""
            )
            rv += (
                "attribute dont_touch of "
                + WIRE_TO_VHDL_NAME(input_name, Logic)
                + """_input_reg : signal is "true";\n"""
            )

    if needs_reset:
        rv += "signal " + RESET_PORT_NAME + "_input_reg : std_logic := '0';\n"
        if not is_final_top:
            for attr, val in (("syn_keep", "true"), ("keep", '"true"'), ("dont_touch", '"true"')):
                rv += f"attribute {attr} of {RESET_PORT_NAME}_input_reg : signal is {val};\n"

    rv += "\n"

    # Output regs and signals
    for output_port in Logic.outputs:
        output_vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(output_port, Logic, parser_state)
        rv += (
            "signal "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + "_output : "
            + output_vhdl_type_str
            + ";"
            + "\n"
        )
        rv += (
            "signal "
            + WIRE_TO_VHDL_NAME(output_port, Logic)
            + "_output_reg : "
            + output_vhdl_type_str
            + ";"
            + "\n"
        )
        if not is_final_top:
            # Dont touch
            rv += (
                "attribute syn_keep of "
                + WIRE_TO_VHDL_NAME(output_port, Logic)
                + """_output_reg : signal is true;\n"""
            )
            rv += (
                "attribute keep of "
                + WIRE_TO_VHDL_NAME(output_port, Logic)
                + """_output_reg : signal is "true";\n"""
            )
            rv += (
                "attribute dont_touch of "
                + WIRE_TO_VHDL_NAME(output_port, Logic)
                + """_output_reg : signal is "true";\n"""
            )

    rv += "\n"

    # Clock cross regs and signals
    if needs_global_to_module:
        rv += (
            "signal global_to_module_input_reg : "
            + Logic.func_name
            + "_global_to_module_t;"
            + "\n"
        )
        if not is_final_top:
            # Dont touch
            rv += """attribute syn_keep of global_to_module_input_reg : signal is true;\n"""
            rv += (
                """attribute keep of global_to_module_input_reg : signal is "true";\n"""
            )
            rv += """attribute dont_touch of global_to_module_input_reg : signal is "true";\n"""
    if needs_module_to_global:
        rv += (
            "signal module_to_global_output : "
            + Logic.func_name
            + "_module_to_global_t;"
            + "\n"
        )
        rv += (
            "signal module_to_global_output_reg : "
            + Logic.func_name
            + "_module_to_global_t;"
            + "\n"
        )
        if not is_final_top:
            # Dont touch
            rv += """attribute syn_keep of module_to_global_output_reg : signal is true;\n"""
            rv += """attribute keep of module_to_global_output_reg : signal is "true";\n"""
            rv += """attribute dont_touch of module_to_global_output_reg : signal is "true";\n"""

    # Write vhdl func if needed
    if Logic.is_vhdl_func:
        rv += GET_VHDL_FUNC_DECL(inst_name, Logic, parser_state, timing_params)

    rv += "begin" + "\n"

    # Instantiate main
    # As entity or as function?
    if Logic.is_vhdl_func:
        # FUNCTION INSTANCE
        for output_port in Logic.outputs:
            rv += (
                WIRE_TO_VHDL_NAME(output_port, Logic)
                + "_output <= "
                + Logic.func_name
                + "(\n"
            )
        # Inputs from regs
        for in_port in Logic.inputs:
            rv += WIRE_TO_VHDL_NAME(in_port, Logic) + "_input_reg" + ",\n"
        # Remove last two chars
        rv = rv[0 : len(rv) - len(",\n")]
        rv += ");\n"
    else:
        # ENTITY
        rv += "-- Instantiate entity\n"
        rv += "-- Top level funcs always synthesized as clock enabled\n"
        rv += entity_name + " : entity work." + entity_name + " "
        port_text = ""
        port_start_text = "port map (\n"
        port_text += port_start_text
        if needs_clk:
            port_text += "clk,\n"
        if needs_clk_en:
            port_text += "to_unsigned(1,1),\n"
        if needs_reset:
            port_text += RESET_PORT_NAME + "_input_reg,\n"
        # Clock cross as needed
        if needs_global_to_module:
            port_text += " global_to_module_input_reg,\n"
        if needs_module_to_global:
            port_text += " module_to_global_output,\n"
        # Inputs from regs
        for in_port in Logic.inputs:
            port_text += WIRE_TO_VHDL_NAME(in_port, Logic) + "_input_reg" + ",\n"
        # Outputs to signal
        for out_port in Logic.outputs:
            port_text += WIRE_TO_VHDL_NAME(out_port, Logic) + "_output" + ",\n"

        if port_text != port_start_text:
            # Remove last two chars
            port_text = port_text[0 : len(port_text) - len(",\n")]
            rv += port_text
            rv += ")"
        rv += ";\n"

    rv += "\n"
    rv += " " + "-- IO regs\n"
    rv += " " + "process(clk) is" + "\n"
    rv += " " + "begin" + "\n"
    rv += " " + " " + "if rising_edge(clk) then" + "\n"

    # Register inputs
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)
        rv += (
            " "
            + " "
            + " "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + "_input_reg <= "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + ";"
            + "\n"
        )

    # Output regs
    for out_wire in Logic.outputs:
        rv += (
            " "
            + " "
            + " "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + "_output_reg <= "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + "_output;"
            + "\n"
        )

    # Clock cross registers
    if needs_global_to_module:
        rv += " " + " " + " " + "global_to_module_input_reg <= global_to_module;" + "\n"
    if needs_module_to_global:
        rv += (
            " "
            + " "
            + " "
            + "module_to_global_output_reg <= module_to_global_output;"
            + "\n"
        )

    rv += " " + " " + "end if;" + "\n"
    rv += " " + "end process;" + "\n"

    # Connect to top output port
    for out_wire in Logic.outputs:
        rv += (
            " "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + " <= "
            + WIRE_TO_VHDL_NAME(out_wire, Logic)
            + "_output_reg;"
            + "\n"
        )

    # Connect to top clk cross outputs
    if needs_module_to_global:
        rv += " " + "module_to_global <= module_to_global_output_reg;" + "\n"

    rv += "end arch;" + "\n"

    if not os.path.exists(output_directory):
        os.makedirs(output_directory)

    # print "NOT WRIT TOP"
    WRITE_TEXT_IF_CHANGED(output_directory + "/" + filename, RENDER_TEXT(rv, parser_state))


def GET_ENTITY_PROCESS_STAGES_TEXT(
    inst_name, logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
):
    LogicInstLookupTable = parser_state.LogicInstLookupTable

    timing_params = TimingParamsLookupTable[inst_name]
    package_file_text = ""
    # Raw hdl logic is static in the stages code here but coded as generic
    if LOGIC.LOGIC_IS_RAW_HDL(logic, parser_state):  # not in parser_state.main_mhz:
        package_file_text = RAW_VHDL.GET_RAW_HDL_ENTITY_PROCESS_STAGES_TEXT(
            inst_name, logic, parser_state, timing_params
        )
    else:
        package_file_text = GET_C_ENTITY_PROCESS_STAGES_TEXT(
            inst_name, logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
        )

    return package_file_text


def CLK_CROSS_USES_XPM(var_name, parser_state):
    """True if the async FIFO of crossing `var_name` is Xilinx's
    xpm_fifo_async: on Vivado, unless its ClkCrossVarInfo.async_impl is
    "builtin" (Pypeline global_fifo(n, impl="builtin")). Every other case,
    including no synthesis tool at all, builds the built-in
    pipelinec_async_fifo_fwft. Also read by the Pypeline crossing report."""
    info = parser_state.clk_cross_var_info.get(var_name)
    if info is not None and getattr(info, "async_impl", None) == "builtin":
        return False
    return SYN.SYN_TOOL is VIVADO


def CLK_CROSS_RETURN_VHDL_TYPE(func_logic, default_type, parser_state):
    """The VHDL type of a crossing function's return value, which is also
    its clk_cross entity's wr_/rd_return_output port: the function's own
    return type, or `default_type` (C's <var>_write_t / <var>_read_t) when
    the function is absent (a read side never called)."""
    if func_logic is None or LOGIC.RETURN_WIRE_NAME not in func_logic.wire_to_c_type:
        return default_type
    return C_TYPE_STR_TO_VHDL_TYPE_STR(
        func_logic.wire_to_c_type[LOGIC.RETURN_WIRE_NAME], parser_state
    )


def WRITE_CLK_CROSS_ENTITIES(parser_state, multimain_timing_params):
    if (
        len(parser_state.clk_cross_var_info) <= 0
        and len(parser_state.arb_handshake_infos) <= 0
    ):
        return

    text = ""

    for arb_handshake_info in parser_state.arb_handshake_infos:
        # Get info on the two vars
        # Input
        input_state_reg_info = parser_state.global_vars[
            arb_handshake_info.input_var_name
        ]
        input_flow_control = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].flow_control
        input_write_func, input_read_func = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].write_read_funcs
        input_write_mains, input_read_mains = parser_state.clk_cross_var_info[
            arb_handshake_info.input_var_name
        ].write_read_main_funcs
        # Output
        output_state_reg_info = parser_state.global_vars[
            arb_handshake_info.output_var_name
        ]
        output_flow_control = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].flow_control
        output_write_func, output_read_func = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].write_read_funcs
        output_write_mains, output_read_mains = parser_state.clk_cross_var_info[
            arb_handshake_info.output_var_name
        ].write_read_main_funcs
        # Only single clock arb for now
        clk_ext_str = None
        all_mains = (
            input_write_mains
            | input_read_mains
            | output_write_mains
            | output_read_mains
        )
        # Check read side is all one clock domain
        if len(all_mains) > 0:
            clk_ext_strs = set()
            for main_i in all_mains:
                clk_ext_str_i = CLK_EXT_STR(main_i, parser_state)
                clk_ext_strs.add(clk_ext_str_i)
            if len(clk_ext_strs) > 1:
                raise Exception(
                    f"Cannot have multiple clock domains on the arbitrated clock crossing pair {arb_handshake_info.input_var_name} {arb_handshake_info.output_var_name}!"
                )
            clk_ext_str = list(clk_ext_strs)[0]

        arb_inst_name = (
            arb_handshake_info.input_var_name
            + """_"""
            + arb_handshake_info.output_var_name
        )

        # N ARB how many?
        var_name = arb_handshake_info.input_var_name
        write_func, read_func = parser_state.clk_cross_var_info[
            var_name
        ].write_read_funcs
        write_func_insts = parser_state.FuncToInstances[write_func]
        n_arb = len(write_func_insts)

        text += """
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use ieee.numeric_std.all;
use work.c_structs_pkg.all; -- User types
"""

        text += (
            """entity arb_clk_cross_"""
            + arb_inst_name
            + """ is port
(
"""
        )
        text += "clk : in std_logic;\n"

        var_names = [
            (arb_handshake_info.input_var_name, "input_arb_"),
            (arb_handshake_info.output_var_name, "output_arb_"),
        ]
        for var_name, io_prefix in var_names:
            # Get info on this var
            var_info = parser_state.global_vars[var_name]
            flow_control = parser_state.clk_cross_var_info[var_name].flow_control
            write_func, read_func = parser_state.clk_cross_var_info[
                var_name
            ].write_read_funcs
            write_func_insts = parser_state.FuncToInstances[write_func]
            write_mains, read_mains = parser_state.clk_cross_var_info[
                var_name
            ].write_read_main_funcs
            write_func_logic = parser_state.FuncLogicLookupTable[write_func]
            read_func_logic = parser_state.FuncLogicLookupTable[read_func]
            read_func_insts = parser_state.FuncToInstances[read_func]
            for write_func_inst_i, write_func_inst in enumerate(write_func_insts):
                write_func_inst_toks = write_func_inst.split(
                    LOGIC.SUBMODULE_MARKER
                )
                # Start with main func then apply hier instances
                write_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    write_func_inst, parser_state
                )
                for write_func_inst_tok in write_func_inst_toks[
                    1 : len(write_func_inst_toks) - 1
                ]:
                    write_func_inst_str = WIRE_TO_VHDL_NAME(write_func_inst_tok)
                    write_text += "." + write_func_inst_str
                write_text += "." + write_func
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(write_func_logic, parser_state):
                    # Clk in enable
                    text += (
                        io_prefix
                        + "in_clk_en_"
                        + str(write_func_inst_i)
                        + " : in unsigned(0 downto 0);\n"
                    )
                # Clk cross in data from pipeline output
                for input_port in write_func_logic.inputs:
                    vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                        input_port, write_func_logic, parser_state
                    )
                    text += (
                        io_prefix
                        + input_port
                        + "_"
                        + str(write_func_inst_i)
                        + " : in "
                        + vhdl_type_str
                        + ";\n"
                    )
                for output_port in write_func_logic.outputs:
                    vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                        output_port, write_func_logic, parser_state
                    )
                    text += (
                        io_prefix
                        + "wr_"
                        + output_port
                        + "_"
                        + str(write_func_inst_i)
                        + " : out "
                        + vhdl_type_str
                        + ";\n"
                    )
            # Clk cross out data to pipeline input
            for read_func_inst_i, read_func_inst in enumerate(read_func_insts):
                read_func_inst_toks = read_func_inst.split(LOGIC.SUBMODULE_MARKER)
                # Start with main func then apply hier instances
                read_text = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
                    read_func_inst, parser_state
                )
                for read_func_inst_tok in read_func_inst_toks[
                    1 : len(read_func_inst_toks) - 1
                ]:
                    read_func_inst_str = WIRE_TO_VHDL_NAME(read_func_inst_tok)
                    read_text += "." + read_func_inst_str
                read_text += "." + read_func
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(read_func_logic, parser_state):
                    # Clk out enable
                    text += (
                        io_prefix
                        + "out_clk_en_"
                        + str(read_func_inst_i)
                        + " : in unsigned(0 downto 0);\n"
                    )
                for input_port in read_func_logic.inputs:
                    vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                        input_port, read_func_logic, parser_state
                    )
                    text += (
                        io_prefix
                        + input_port
                        + "_"
                        + str(read_func_inst_i)
                        + " : in "
                        + vhdl_type_str
                        + ";\n"
                    )
                # Output ports
                for output_port in read_func_logic.outputs:
                    vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                        output_port, read_func_logic, parser_state
                    )
                    text += (
                        io_prefix
                        + "rd_"
                        + output_port
                        + "_"
                        + str(read_func_inst_i)
                        + " : out "
                        + vhdl_type_str
                        + ";\n"
                    )
        text = text.strip("\n").strip(";")
        text += (
            """
);
end arb_clk_cross_"""
            + arb_inst_name
            + """;
architecture arch of arb_clk_cross_"""
            + arb_inst_name
            + """ is

  constant N_ARB : integer := """
            + str(n_arb)
            + """;
  signal arb_state_r : integer range 0 to (N_ARB-1) := 0;
  signal arb_state_waiting_for_done_r : std_logic := '0'; -- Like a valid for arb_state_r
  signal input_arb_in_input_valids : std_logic_vector(0 to (N_ARB-1));
  signal input_arb_in_output_readys : std_logic_vector(0 to (N_ARB-1));
  signal output_arb_in_output_valid : std_logic;
  signal output_arb_in_input_ready : std_logic;
  signal priority_arb_r : integer range 0 to (N_ARB-1) := 0;
  signal priority_arb_state_c : integer range 0 to (N_ARB-1);
  
  type priority_list_t is array(0 to (N_ARB-1)) of integer;
  type priority_lists_t is array(0 to (N_ARB-1)) of priority_list_t;
  function priority_list_func(constant priority_state : integer) return priority_list_t is 
    variable pos : integer;
    variable rv: priority_list_t;
  begin
     pos := 0;
     for i in priority_state to (N_ARB-1) loop
        rv(pos) := i;
        pos := pos + 1;
     end loop;
     for i in 0 to (priority_state-1) loop
        rv(pos) := i;
        pos := pos + 1;
     end loop;
     return rv;
  end function;
  
  function priority_func(priority_state : integer; valids : std_logic_vector) return integer is
    variable priority_lists : priority_lists_t;
    variable priority_list : priority_list_t;
    variable chosen_index : integer range 0 to (N_ARB-1);
  begin
    -- Compute all priority arrangements
    for i in 0 to (N_ARB-1) loop
      priority_lists(i) := priority_list_func(i);
    end loop;
    -- Choose the current one
    priority_list :=  priority_lists(priority_state);
    -- case(priority_state) is
    --   when 0 =>
    --     priority_list := priority_lists(0);
    --   when 1 =>
    --     priority_list := priority_lists(1);
    --   when 2 =>
    --     priority_list := priority_lists(2);
    --   when 3 =>
    --     priority_list := priority_lists(3);
    -- end case;
    -- Pick individial arb based on current priority list
    chosen_index := 0;
    for i in 0 to (N_ARB-1) loop
      if valids(priority_list(i)) = '1' then
        chosen_index := priority_list(i);
        exit;
      end if;
    end loop;
    return chosen_index;
  end function;

begin

  -- Apply clock enables
  -- Multiple inputs
"""
        )
        for i in range(0, n_arb):
            text += f"""
  input_arb_in_input_valids({i}) <= input_arb_in_data_{i}.data(0).input_valid(0) and input_arb_in_clk_en_{i}(0);
  input_arb_in_output_readys({i}) <= input_arb_in_data_{i}.data(0).output_ready(0) and input_arb_in_clk_en_{i}(0);"""
        text += """
  -- Single output
  output_arb_in_output_valid <= output_arb_in_data_0.data(0).output_valid(0) and output_arb_in_clk_en_0(0);
  output_arb_in_input_ready <= output_arb_in_data_0.data(0).input_ready(0) and output_arb_in_clk_en_0(0);
    
  -- Process for intermediate priority state
  process(all) is
  begin
    -- Default arb state this cycle is signalled current state
    priority_arb_state_c <= arb_state_r;
    -- But if not waiting for done, use priority to choose
    -- Given priority state and input valids, what is actual arb state this cycle
    if arb_state_waiting_for_done_r='0' then
      priority_arb_state_c <= priority_func(priority_arb_r, input_arb_in_input_valids);
    end if;
  end process;
  
  -- Process connecting ports
  process(all) is
  begin
    -- Default all invalid and not ready
    -- Single output of inputs to shared region
    input_arb_rd_return_output_0.data(0).input_valid(0) <= '0';
    input_arb_rd_return_output_0.data(0).output_ready(0) <= '0';
    -- Multiple outputs back to instances\n"""
        for i in range(0, n_arb):
            text += (
                """
    -- """
                + str(i)
                + """
    output_arb_rd_return_output_"""
                + str(i)
                + """ <= output_arb_in_data_0;
    output_arb_rd_return_output_"""
                + str(i)
                + """.data(0).output_valid(0) <= '0';
    output_arb_rd_return_output_"""
                + str(i)
                + """.data(0).input_ready(0) <= '0';\n"""
            )

        text += """
    case(priority_arb_state_c) is
      -- Mux each arb\n"""
        for i in range(0, n_arb):
            text += (
                """
      when """
                + str(i)
                + """ =>
        -- Inputs w/ valid+ready gated by clock enable
        input_arb_rd_return_output_0 <= input_arb_in_data_"""
                + str(i)
                + """;
        input_arb_rd_return_output_0.data(0).input_valid(0) <= input_arb_in_input_valids("""
                + str(i)
                + """);
        input_arb_rd_return_output_0.data(0).output_ready(0) <= input_arb_in_output_readys("""
                + str(i)
                + """);
        -- Outputs w/ valid+ready gated by clock enable
        output_arb_rd_return_output_"""
                + str(i)
                + """.data(0).output_valid(0) <= output_arb_in_output_valid;
        output_arb_rd_return_output_"""
                + str(i)
                + """.data(0).input_ready(0) <= output_arb_in_input_ready;\n"""
            )

        text += """
    end case;
  end process;

  -- Process changing states
  process(clk) is

    procedure next_state(
      signal arb_state_in : in integer range 0 to (N_ARB-1);
      signal waiting_for_done : inout std_logic;
      input_valid : in std_logic;
      input_ready : in std_logic;
      output_valid : in std_logic; 
      output_ready : in std_logic;
      signal arb_state_out : out integer range 0 to (N_ARB-1)
    ) is
      variable waiting_for_done_var : std_logic;
    begin
      -- Begin waiting for done if input valid+ready
      waiting_for_done_var := waiting_for_done;
      if(waiting_for_done_var='0') then
        if(input_valid='1' and input_ready='1') then
          arb_state_out <= arb_state_in; -- Signal state being arbitrated now
          waiting_for_done_var := '1';
        end if;
      end if;
      -- If waiting for done then 
      -- Stay in current state and look for outputs
      if(waiting_for_done_var='1') then
        -- Go to next arb state if output valid+ready
        if(output_valid='1' and output_ready='1') then
          waiting_for_done_var := '0';
        end if;
      end if;
      waiting_for_done <= waiting_for_done_var;
    end procedure;
    
    variable selected_input_valid : std_logic;
    variable selected_output_ready : std_logic;

  begin
    if rising_edge(clk) then 
      -- Priority state only changes when 
      -- not stopped waiting for one arb to finish
      if arb_state_waiting_for_done_r='0' then
        if(priority_arb_r=(N_ARB-1)) then
          priority_arb_r <= 0;
        else 
          priority_arb_r <= priority_arb_r + 1;
        end if;
      end if;
      
      -- Do next state based on which arb input chosen this cycle 
      selected_input_valid := input_arb_in_input_valids(priority_arb_state_c);
      selected_output_ready := input_arb_in_output_readys(priority_arb_state_c);
      next_state(
          priority_arb_state_c,
          arb_state_waiting_for_done_r,
          selected_input_valid,
          output_arb_in_input_ready,
          output_arb_in_output_valid,
          selected_output_ready,
          arb_state_r
        );
      
    end if;
  end process;

end arch;
"""

    ##########################################################################################
    #
    #
    #
    # Collect non arb clk crossings
    #
    #
    #
    non_arb_clock_crossings = {}
    for var_name in parser_state.clk_cross_var_info:
        var_info = parser_state.clk_cross_var_info[var_name]
        if not var_info.is_part_of_arb_handshake:
            non_arb_clock_crossings[var_name] = var_info
    # Write uni dir data clock crossings
    for var_name in non_arb_clock_crossings:
        flow_control = parser_state.clk_cross_var_info[var_name].flow_control
        flow_control_is_async = False
        read_mains, write_mains = parser_state.clk_cross_var_info[
            var_name
        ].write_read_main_funcs
        all_mains = read_mains | write_mains
        clk_ext_strs = set()
        for main_i in all_mains:
            clk_ext_str_i = CLK_EXT_STR(main_i, parser_state)
            clk_ext_strs.add(clk_ext_str_i)
        if len(clk_ext_strs) > 1:
            flow_control_is_async = True
        # xpm_fifo_async or the built-in async FIFO (CLK_CROSS_USES_XPM)
        uses_xpm = flow_control and flow_control_is_async and CLK_CROSS_USES_XPM(
            var_name, parser_state
        )
        write_size, read_size = parser_state.clk_cross_var_info[
            var_name
        ].write_read_sizes
        write_func, read_func = parser_state.clk_cross_var_info[
            var_name
        ].write_read_funcs

        write_func_logic = parser_state.FuncLogicLookupTable[write_func]
        # None read func is disconnected, can assume things hacky
        read_func_logic = None
        if read_func in parser_state.FuncLogicLookupTable:
            read_func_logic = parser_state.FuncLogicLookupTable[read_func]

        # TODO OTHER SIZES
        if flow_control:
            if write_size != read_size:
                raise Exception(
                    "Only equal read and write sizes for async fifos for now, TODO!",
                    var_name,
                )

        if not flow_control:
            if write_size >= read_size:
                clk_ratio = write_size / read_size
            else:
                clk_ratio = read_size / write_size
            if int(clk_ratio) != clk_ratio:
                print("TODO: non int ratio clks")
                sys.exit(-1)
            clk_ratio = int(clk_ratio)
            CLK_RATIO = str(clk_ratio)
            CLK_RATIO_MINUS1 = str(clk_ratio - 1)

            if var_name in parser_state.global_vars:
                c_type = parser_state.global_vars[var_name].type_name
            data_vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)

            in_t = c_type + "_array_" + str(write_size) + "_t"
            in_vhdl_t = C_TYPE_STR_TO_VHDL_TYPE_STR(in_t, parser_state)
            out_t = c_type + "_array_" + str(read_size) + "_t"
            out_vhdl_t = C_TYPE_STR_TO_VHDL_TYPE_STR(out_t, parser_state)
        else:
            # With flow control
            array_type = parser_state.global_vars[var_name].type_name
            c_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(array_type)
            if len(dims) > 1:
                print("More than 1 dim for async flow control!?", var_name)
                sys.exit(-1)
            depth = dims[0]
            if uses_xpm and depth < 16:
                depth = 16
                print(
                    "WARNING:",
                    var_name,
                    "Xilinx async fifo depth increased to minimum allowed =",
                    depth,
                )
            elif flow_control_is_async and depth < 4:
                depth = 4
                print(
                    "WARNING:",
                    var_name,
                    "async fifo depth increased to minimum allowed =",
                    depth,
                )
            elif depth < 2:
                depth = 2
                print(
                    "WARNING:",
                    var_name,
                    "fifo depth increased to minimum allowed =",
                    depth,
                )
            in_t = c_type + "[" + str(write_size) + "]"
            in_vhdl_t = C_TYPE_STR_TO_VHDL_TYPE_STR(in_t, parser_state)
            out_t = c_type + "[" + str(read_size) + "]"
            out_vhdl_t = C_TYPE_STR_TO_VHDL_TYPE_STR(out_t, parser_state)

        text += """
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use ieee.numeric_std.all;
use work.c_structs_pkg.all; -- User types
"""

        if uses_xpm:
            text += """
library xpm;
use xpm.vcomponents.all;
"""

        text += (
            """
    entity clk_cross_"""
            + var_name
            + """ is
    port(
      in_clk : in std_logic;
"""
        )
        if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(write_func_logic, parser_state):
            text += """
      in_clk_en : in unsigned(0 downto 0);
"""
        if flow_control:
            text += (
                """
      write_data : in """
                + in_vhdl_t
                + """;
      write_enable : in unsigned(0 downto 0);
      wr_return_output: out """
                + CLK_CROSS_RETURN_VHDL_TYPE(write_func_logic, var_name + "_write_t", parser_state)
                + """;
"""
            )
        else:
            text += (
                """
      in_data : in """
                + in_vhdl_t
                + """;
"""
            )
        text += """
      out_clk : in std_logic;
"""
        if read_func_logic is not None and LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
            read_func_logic, parser_state
        ):
            text += """
      out_clk_en : in unsigned(0 downto 0);
"""
        if flow_control:
            text += (
                """
      read_enable: in unsigned(0 downto 0);
      rd_return_output : out """
                + CLK_CROSS_RETURN_VHDL_TYPE(read_func_logic, var_name + "_read_t", parser_state)
                + """
"""
            )
        else:
            text += (
                """
      rd_return_output : out """
                + out_vhdl_t
                + """
"""
            )
        text += (
            """
    );
    end clk_cross_"""
            + var_name
            + """;
    architecture arch of clk_cross_"""
            + var_name
            + """ is
    """
        )

        if not flow_control:
            text += (
                """
      constant CLK_RATIO : integer := """
                + CLK_RATIO
                + """;
      constant CLK_RATIO_MINUS1 : integer := """
                + CLK_RATIO_MINUS1
                + """;
      """
            )

        if flow_control:
            text += (
                """
      signal full : std_logic;
      signal wr_rst_busy : std_logic;
      signal rd_rst_busy : std_logic;
      signal ready : std_logic;
      signal valid : std_logic;
      signal fifo_rd_enable : std_logic;
      signal fifo_wr_en : std_logic;
      signal wr_power_on_reset : std_logic := '1';
      signal rd_power_on_reset : std_logic := '1';
      signal din_slv : std_logic_vector(("""
                + C_TYPE_STR_TO_VHDL_SLV_LEN_STR(in_t, parser_state)
                + """)-1 downto 0);
      signal dout_slv : std_logic_vector(("""
                + C_TYPE_STR_TO_VHDL_SLV_LEN_STR(out_t, parser_state)
                + """)-1 downto 0);
      """
            )
        # Need some regs
        elif write_size != read_size:
            # A counter
            text += """
      signal fast_clk_counter_r : integer range 0 to CLK_RATIO_MINUS1 := CLK_RATIO_MINUS1;"""
            # Output register in fast domain
            text += (
                """
      signal o_fast_r : """
                + out_vhdl_t
                + """;"""
            )
            # A slow toggling N regs
            # Write > read means slow->fast
            if write_size > read_size:
                text += (
                    """
        signal slow_array_r : """
                    + in_vhdl_t
                    + """;"""
                )
                # Input register in slow domain
                text += (
                    """
        signal i_slow_r : """
                    + in_vhdl_t
                    + """;
        signal i_slow_valid_r : std_logic := '0';
        """
                )
            elif write_size < read_size:
                # Write < read means fast->slow
                text += (
                    """
        signal slow_array_r : """
                    + out_vhdl_t
                    + """;"""
                )
                # Output register in slow domain
                text += (
                    """
        signal o_slow_r : """
                    + out_vhdl_t
                    + """;
        """
                )

            # N valid bits
            text += """
      signal slow_array_valids_r : std_logic_vector(0 to CLK_RATIO_MINUS1) := (others => '0');
      """
        else:
            # Same clock domain only need reg for clock enable
            text += (
                """
      signal clock_disabled_value_r : """
                + in_vhdl_t
                + """ := """
                + C_TYPE_STR_TO_VHDL_NULL_STR(in_t, parser_state)
                + """;"""
            )

        text += """
    begin
    """

        to_slv_toks = VHDL_TYPE_TO_SLV_TOKS(in_vhdl_t, parser_state)
        from_slv_toks = VHDL_TYPE_FROM_SLV_TOKS(out_vhdl_t, parser_state)

        # Flow control is async fifo
        if flow_control:
            text += (
                """din_slv <= """
                + to_slv_toks[0]
                + """write_data"""
                + to_slv_toks[1]
                + """;
    rd_return_output.data <= """
                + from_slv_toks[0]
                + """dout_slv"""
                + from_slv_toks[1]
                + """;"""
            )
        if uses_xpm:
            text += """
wr_power_on_reset <= '0' when rising_edge(in_clk);
fifo_wr_en <= write_enable(0) and in_clk_en(0) and not wr_rst_busy and not wr_power_on_reset;
wr_return_output.ready(0) <= not full and not wr_rst_busy and not wr_power_on_reset;
rd_power_on_reset <= '0' when rising_edge(out_clk);
fifo_rd_enable <= read_enable(0) and not rd_rst_busy and not rd_power_on_reset"""
            if read_func_logic is not None and LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
                read_func_logic, parser_state
            ):
                text += """ and out_clk_en(0)"""
            text += (
                """;
rd_return_output.valid(0) <= valid and not rd_rst_busy and not rd_power_on_reset;
rd_return_output.data <= """
                + from_slv_toks[0]
                + """dout_slv"""
                + from_slv_toks[1]
                + """;
      
-- xpm_fifo_async: Asynchronous FIFO
-- Xilinx Parameterized Macro, version 2019.1
xpm_fifo_async_inst : xpm_fifo_async
generic map (
  CDC_SYNC_STAGES => 2, -- DECIMAL
  DOUT_RESET_VALUE => "0", -- String
  ECC_MODE => "no_ecc", -- String
  FIFO_MEMORY_TYPE => "auto", -- String
  FIFO_READ_LATENCY => 0, -- DECIMAL
  FIFO_WRITE_DEPTH => """
                + str(depth)
                + """, -- DECIMAL
  FULL_RESET_VALUE => 0, -- DECIMAL
  PROG_EMPTY_THRESH => 10, -- DECIMAL
  PROG_FULL_THRESH => 10, -- DECIMAL
  RD_DATA_COUNT_WIDTH => 1, -- DECIMAL
  READ_DATA_WIDTH => """
                + C_TYPE_STR_TO_VHDL_SLV_LEN_STR(out_t, parser_state)
                + """, -- DECIMAL , READ_DATA_WIDTH should be equal to
                   -- WRITE_DATA_WIDTH if FIFO_MEMORY_TYPE is set to "auto"
  READ_MODE => "fwft", -- String
  RELATED_CLOCKS => 0, -- DECIMAL
  SIM_ASSERT_CHK => 0, -- DECIMAL; 0=disable simulation messages, 1=enable simulation messages
  USE_ADV_FEATURES => "1000", -- String
                      -- Setting USE_ADV_FEATURES[12] to 1 enables data_valid flag;
                      -- 1<<12 = 4096 = 0x1000
  WAKEUP_TIME => 0, -- DECIMAL
  WRITE_DATA_WIDTH => """
                + C_TYPE_STR_TO_VHDL_SLV_LEN_STR(in_t, parser_state)
                + """, -- DECIMAL
  WR_DATA_COUNT_WIDTH => 1 -- DECIMAL
)
port map (
  --almost_empty => almost_empty, -- 1-bit output: Almost Empty : When asserted, this signal indicates that
  -- only one more read can be performed before the FIFO goes to empty.
  --almost_full => almost_full, -- 1-bit output: Almost Full: When asserted, this signal indicates that
  -- only one more write can be performed before the FIFO is full.
  
  data_valid => valid, -- 1-bit output: Read Data Valid: When asserted, this signal indicates
  -- that valid data is available on the output bus (dout).
  
  --dbiterr => dbiterr, -- 1-bit output: Double Bit Error: Indicates that the ECC decoder
  -- detected a double-bit error and data in the FIFO core is corrupted.
  
  dout => dout_slv, -- READ_DATA_WIDTH-bit output: Read Data: The output data bus is driven
  -- when reading the FIFO
  
  --empty => empty, -- 1-bit output: Empty Flag: When asserted, this signal indicates that
  -- the FIFO is empty. Read requests are ignored when the FIFO is empty,
  -- initiating a read while empty is not destructive to the FIFO.
  full => full, -- 1-bit output: Full Flag: When asserted, this signal indicates that the
  -- FIFO is full. Write requests are ignored when the FIFO is full,
  -- initiating a write when the FIFO is full is not destructive to the
  -- contents of the FIFO.
  --overflow => overflow, -- 1-bit output: Overflow: This signal indicates that a write request
  -- (wren) during the prior clock cycle was rejected, because the FIFO is
  -- full. Overflowing the FIFO is not destructive to the contents of the
  -- FIFO.
  --prog_empty => prog_empty, -- 1-bit output: Programmable Empty: This signal is asserted when the
  -- number of words in the FIFO is less than or equal to the programmable
  -- empty threshold value. It is de-asserted when the number of words in
  -- the FIFO exceeds the programmable empty threshold value.
  --prog_full => prog_full, -- 1-bit output: Programmable Full: This signal is asserted when the
  -- number of words in the FIFO is greater than or equal to the
  -- programmable full threshold value. It is de-asserted when the number
  -- of words in the FIFO is less than the programmable full threshold
  -- value.
  --rd_data_count => rd_data_count, -- RD_DATA_COUNT_WIDTH-bit output: Read Data Count: This bus indicates
  -- the number of words read from the FIFO.
  
  rd_rst_busy => rd_rst_busy, -- 1-bit output: Read Reset Busy: Active-High indicator that the FIFO
  -- read domain is currently in a reset state.
  
  --sbiterr => sbiterr, -- 1-bit output: Single Bit Error: Indicates that the ECC decoder
  -- detected and fixed a single-bit error.
  --underflow => underflow, -- 1-bit output: Underflow: Indicates that the read request (rd_en)
  -- during the previous clock cycle was rejected because the FIFO is
  -- empty. Under flowing the FIFO is not destructive to the FIFO.
  --wr_ack => wr_ack, -- 1-bit output: Write Acknowledge: This signal indicates that a write
  -- request (wr_en) during the prior clock cycle is succeeded.
  --wr_data_count => wr_data_count, -- WR_DATA_COUNT_WIDTH-bit output: Write Data Count: This bus indicates
  -- the number of words written into the FIFO.
  
  wr_rst_busy => wr_rst_busy, -- 1-bit output: Write Reset Busy: Active-High indicator that the FIFO
  -- write domain is currently in a reset state.
  
  din => din_slv, -- WRITE_DATA_WIDTH-bit input: Write Data: The input data bus used when
  -- writing the FIFO.
  
  injectdbiterr => '0', -- 1-bit input: Double Bit Error Injection: Injects a double bit error if
  -- the ECC feature is used on block RAMs or UltraRAM macros.
  injectsbiterr => '0', -- 1-bit input: Single Bit Error Injection: Injects a single bit error if
  -- the ECC feature is used on block RAMs or UltraRAM macros.
  
  rd_clk => out_clk, -- 1-bit input: Read clock: Used for read operation. rd_clk must be a
  -- free running clock.
  
  rd_en => fifo_rd_enable, -- 1-bit input: Read Enable: If the FIFO is not empty, asserting this
  -- signal causes data (on dout) to be read from the FIFO. Must be held
  -- active-low when rd_rst_busy is active high.
  
  rst => '0', -- 1-bit input: Reset: Must be synchronous to wr_clk. The clock(s) can be
  -- unstable at the time of applying reset, but reset must be released
  -- only after the clock(s) is/are stable.
  
  sleep => '0', -- 1-bit input: Dynamic power saving: If sleep is High, the memory/fifo
  -- block is in power saving mode.
  
  wr_clk => in_clk, -- 1-bit input: Write clock: Used for write operation. wr_clk must be a
  -- free running clock.
  
  wr_en => fifo_wr_en -- 1-bit input: Write Enable: If the FIFO is not full, asserting this
  -- signal causes data (on din) to be written to the FIFO. Must be held     
  -- active-low when rst or wr_rst_busy is active high.
  
);
-- End of xpm_fifo_async_inst instantiation     
"""
            )
        # Built in fifo sync or async looks similar
        elif flow_control:
            text += """
pipelinec_fifo_fwft_inst : entity work."""
            if not flow_control_is_async:
                text += "pipelinec_fifo_fwft"
            else:
                text += "pipelinec_async_fifo_fwft"
            text += (
                """
generic map (
    DEPTH_LOG2 => """
                + str(math.ceil(math.log(depth, 2)))
                + """,
    DATA_WIDTH => """
                + C_TYPE_STR_TO_VHDL_SLV_LEN_STR(in_t, parser_state)
                + """
)
port map
(
"""
            )
            if flow_control_is_async:
                text += "    in_clk => in_clk,\n"
            else:
                text += "    clk => in_clk,\n"
            text += """
    valid_in  => write_enable(0) and in_clk_en(0),
    ready_out => wr_return_output.ready(0),
    data_in   => din_slv,
    """
            if flow_control_is_async:
                text += "    out_clk => out_clk,\n"
            text += """
    valid_out => rd_return_output.valid(0),
    ready_in  => read_enable(0) and out_clk_en(0),
    data_out  => dout_slv
);
"""

        # BELOW CROSSINGS CANNOT USE OUTPUT CLOCK ENABLES
        # - DO NOT HAVE FIFO BUFFERS
        #  - ARE NOT FLOW CONTROLABLE
        # (input clock enables are just extra enable inputs + fine)

        # Write > read means slow->fast
        elif write_size > read_size:
            text += (
                """
      
      -- input reg in slow domain
      process(in_clk) is
      begin
      if rising_edge(in_clk) then
        i_slow_r <= in_data;
        i_slow_valid_r <= in_clk_en(0);
      end if;
      end process;
      
      -- slow->fast, need fast domain logic
      process(out_clk) is
      begin
      if rising_edge(out_clk) then
  
        -- Always shifting out serial fast data
        for i in 0 to """
                + str(clk_ratio - 2)
                + """ loop 
          slow_array_r.data(i) <= slow_array_r.data(i+1);
          slow_array_valids_r(i) <= slow_array_valids_r(i+1);
        end loop;
        -- Output data null by default
        o_fast_r.data(0) <= """
                + C_TYPE_STR_TO_VHDL_NULL_STR(c_type, parser_state)
                + """;
        -- If valid data then output from front of array
        if slow_array_valids_r(0) = '1' then
          o_fast_r.data(0) <= slow_array_r.data(0);
        end if;        
        
        -- Counter roll over is slow clk enable logic in fast domain
        -- Incoming slow data registered 
        if fast_clk_counter_r = CLK_RATIO_MINUS1 then
          fast_clk_counter_r <= 0;
          slow_array_valids_r <= (others => i_slow_valid_r);
          slow_array_r <= i_slow_r;
        else
          -- Counter
          fast_clk_counter_r <= fast_clk_counter_r + 1;
        end if;
      
      end if;
      end process;
      rd_return_output <= o_fast_r;
      """
            )
        elif write_size < read_size:
            # Write < read means fast->slow
            text += (
                """
      
      -- fast->slow ,need fast domain logic
      process(in_clk) is
      begin
      if rising_edge(in_clk) then
      
        -- Always shifting in serial fast data
        for i in 0 to """
                + str(clk_ratio - 2)
                + """ loop 
          slow_array_r.data(i) <= slow_array_r.data(i+1);
          slow_array_valids_r(i) <= slow_array_valids_r(i+1);
        end loop;
        slow_array_r.data(CLK_RATIO_MINUS1) <= in_data.data(0);
        slow_array_valids_r(CLK_RATIO_MINUS1) <= in_clk_en(0);        
        
        -- Counter roll over is slow clk enable logic in fast domain
        if fast_clk_counter_r = CLK_RATIO_MINUS1 then
          fast_clk_counter_r <= 0;
        
          -- Output datas null by default
          for i in 0 to CLK_RATIO_MINUS1 loop
            o_fast_r.data(i) <= """
                + C_TYPE_STR_TO_VHDL_NULL_STR(c_type, parser_state)
                + """;
            -- If valid data then output data
            if slow_array_valids_r(i) = '1' then
              o_fast_r.data(i) <= slow_array_r.data(i);
            end if;
          end loop;
        else
          -- Counter
          fast_clk_counter_r <= fast_clk_counter_r + 1;
        end if;
            
      end if;
      end process;
      
      -- output reg on slow output clock
      process(out_clk) is
      begin
      if rising_edge(out_clk) then
        o_slow_r <= o_fast_r;
      end if;
      end process;
      rd_return_output <= o_slow_r;
      """
            )

        elif write_size == read_size:
            text += """   
      -- Same clock with clock disabled past value holding reg
      process(in_clk, in_clk_en) is
      begin
        if rising_edge(in_clk) and in_clk_en(0) = '1' then
          clock_disabled_value_r <= in_data;
        end if;
      end process;
      
      -- Mux current in value or past value
      process(in_data,in_clk_en,clock_disabled_value_r) is
      begin
        if in_clk_en(0) = '1' then
          rd_return_output <= in_data;
        else
          rd_return_output <= clock_disabled_value_r;
        end if;
      end process;
      """

        text += """    
    end arch;
    """

    if not os.path.exists(SYN.SYN_OUTPUT_DIRECTORY):
        os.makedirs(SYN.SYN_OUTPUT_DIRECTORY)
    path = SYN.SYN_OUTPUT_DIRECTORY + "/" + "clk_cross_entities" + VHDL_FILE_EXT

    WRITE_TEXT_IF_CHANGED(path, RENDER_TEXT(text, parser_state))


def NEEDS_GLOBAL_WIRES_VHDL_PACKAGE(parser_state):
    """Whether the design has global_wires_pkg: it has a clock crossing or a
    shared global, or some MAIN has a global_to_module / module_to_global record
    (LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE: a writer that reads its own wire back
    has the readback input even when no wire is shared), which the top level
    and the entities' ports use. Asked of the multi-MAIN design only: its
    main_mhz names MAIN functions (an AUTO_FSM measurement state's names a root
    instance)."""
    if len(parser_state.clk_cross_var_info) > 0:
        return True
    for global_var_name in parser_state.global_vars:
        if LOGIC.GLOBAL_VAR_IS_SHARED(global_var_name, parser_state):
            return True
    for main_func in parser_state.main_mhz:
        main_logic = parser_state.FuncLogicLookupTable[main_func]
        if LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
            main_logic, parser_state
        ) or LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(main_logic, parser_state):
            return True
    return False


def WRITE_GLOBAL_WIRES_VHDL_PACKAGE(parser_state):
    if not NEEDS_GLOBAL_WIRES_VHDL_PACKAGE(parser_state):
        return
    text = ""
    text += """
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use ieee.numeric_std.all;
use work.c_structs_pkg.all; -- User types
-- Clock crossings
package global_wires_pkg is
"""

    # Type for each func, with hierarchy
    # could do recursive but ...dumb
    read_funcs_written = set()
    write_funcs_written = set()
    # Collect funcs that dont need clk cross first
    # And funcs that are themselves the clock crossing (dont need port)
    for func_name in parser_state.FuncLogicLookupTable:
        func_logic = parser_state.FuncLogicLookupTable[func_name]
        if not LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(func_logic, parser_state):
            read_funcs_written.add(func_name)
        if not LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(func_logic, parser_state):
            write_funcs_written.add(func_name)
        if func_logic.is_clock_crossing:
            if "_READ" in func_name:
                read_funcs_written.add(func_name)
            if "_WRITE" in func_name:
                write_funcs_written.add(func_name)

    # Dumb loop
    still_writing = True
    while still_writing:
        still_writing = False

        # READ
        for func_name in parser_state.FuncLogicLookupTable:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            # Read?
            if not LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(func_logic, parser_state):
                continue
            # Done already?
            if func_name in read_funcs_written:
                continue
            # All submodule funcs written?
            all_subs_written = True
            for sub_inst in func_logic.submodule_instances:
                sub_func_name = func_logic.submodule_instances[sub_inst]
                if sub_func_name not in read_funcs_written:
                    all_subs_written = False
                    break
            if not all_subs_written:
                continue
            #
            # global wires _t for this func
            text += (
                """
  type """
                + func_name
                + """_global_to_module_t is record
    """
            )
            # Clock cross READ+WRITE OUTPUTS
            # Which submodules are clock crossings, get var name from sub
            for sub_inst in func_logic.submodule_instances:
                sub_func = func_logic.submodule_instances[sub_inst]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func]
                if sub_logic.is_clock_crossing:
                    for output_port in sub_logic.outputs:
                        # submodule instance name == Func name for clk cross since single instance?
                        # output_port_wire = sub_func + LOGIC.SUBMODULE_MARKER + output_port
                        c_type = sub_logic.wire_to_c_type[output_port]
                        text += (
                            "     "
                            + sub_func
                            + "_"
                            + output_port
                            + " : "
                            + C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                            + ";\n"
                        )

            # Read only global regs
            for glob_var_name, var_info in func_logic.read_only_global_wires.items():
                text += (
                    "     "
                    + glob_var_name
                    + " : "
                    + C_TYPE_STR_TO_VHDL_TYPE_STR(var_info.type_name, parser_state)
                    + ";\n"
                )

            # Then include types for submodules (not clock crossing submodules)
            for sub_inst in func_logic.submodule_instances:
                sub_func = func_logic.submodule_instances[sub_inst]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func]
                if sub_logic.is_clock_crossing:
                    continue
                if LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(sub_logic, parser_state):
                    text += (
                        """
    """
                        + WIRE_TO_VHDL_NAME(sub_inst)
                        + " : "
                        + sub_func
                        + "_global_to_module_t;"
                    )

            text += """
  end record;
"""
            still_writing = True
            read_funcs_written.add(func_name)

        # WRITE
        for func_name in parser_state.FuncLogicLookupTable:
            func_logic = parser_state.FuncLogicLookupTable[func_name]
            # Write?
            if not LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(func_logic, parser_state):
                continue
            # Done already?
            if func_name in write_funcs_written:
                continue
            # All submodule funcs written?
            all_subs_written = True
            for sub_inst in func_logic.submodule_instances:
                sub_func_name = func_logic.submodule_instances[sub_inst]
                if sub_func_name not in write_funcs_written:
                    all_subs_written = False
                    break
            if not all_subs_written:
                continue
            #
            # global wires _t for this func
            text += (
                """
  type """
                + func_name
                + """_module_to_global_t is record
    """
            )
            # Clock cross READ+WRITE CLOCK EN + INPUTS
            # Which submodules are clock crossings, get var name from sub
            for sub_inst in func_logic.submodule_instances:
                sub_func = func_logic.submodule_instances[sub_inst]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func]
                if sub_logic.is_clock_crossing:
                    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(sub_logic, parser_state):
                        c_type = sub_logic.wire_to_c_type[LOGIC.CLOCK_ENABLE_NAME]
                        text += (
                            "     "
                            + sub_func
                            + "_"
                            + LOGIC.CLOCK_ENABLE_NAME
                            + " : "
                            + C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                            + ";\n"
                        )
                    # var_name = LOGIC.CLK_CROSS_FUNC_TO_VAR_NAME(sub_logic.func_name)
                    # clk_cross_info = parser_state.clk_cross_var_info[var_name]
                    for input_port in sub_logic.inputs:
                        # submodule instance name == Func name for clk cross since single instance?
                        # input_port_wire = sub_func + LOGIC.SUBMODULE_MARKER + input_port
                        c_type = sub_logic.wire_to_c_type[input_port]
                        text += (
                            "     "
                            + sub_func
                            + "_"
                            + input_port
                            + " : "
                            + C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                            + ";\n"
                        )

            # Global reg output for multiple read only consumers
            for var_name, var_info in func_logic.state_regs.items():
                if (
                    var_info in parser_state.global_vars.values()
                    and LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state)
                ):
                    text += (
                        "     "
                        + var_name
                        + " : "
                        + C_TYPE_STR_TO_VHDL_TYPE_STR(var_info.type_name, parser_state)
                        + ";\n"
                    )
            for var_name, var_info in func_logic.write_only_global_wires.items():
                if LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state):
                    text += (
                        "     "
                        + var_name
                        + " : "
                        + C_TYPE_STR_TO_VHDL_TYPE_STR(var_info.type_name, parser_state)
                        + ";\n"
                    )

            # Then include types for submodules (not clock crossing submodules)
            for sub_inst in func_logic.submodule_instances:
                sub_func = func_logic.submodule_instances[sub_inst]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func]
                if sub_logic.is_clock_crossing:
                    continue
                if LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(sub_logic, parser_state):
                    text += (
                        """
    """
                        + WIRE_TO_VHDL_NAME(sub_inst)
                        + " : "
                        + sub_func
                        + "_module_to_global_t;"
                    )

            text += """
  end record;
  
"""
            still_writing = True
            write_funcs_written.add(func_name)

    # Done writing hierarchy, write multimain top types
    read_text = ""
    for main_func in parser_state.main_mhz:
        main_logic = parser_state.FuncLogicLookupTable[main_func]
        if LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(main_logic, parser_state):
            read_text += (
                """
    """
                + WIRE_TO_VHDL_NAME(main_func)
                + " : "
                + main_func
                + "_global_to_module_t;"
            )
    if read_text != "":
        text += """type global_to_module_t is record"""
        text += read_text
        text += """
  end record;
  
  """

    write_text = ""
    for main_func in parser_state.main_mhz:
        main_logic = parser_state.FuncLogicLookupTable[main_func]
        if LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(main_logic, parser_state):
            write_text += (
                """
    """
                + WIRE_TO_VHDL_NAME(main_func)
                + " : "
                + main_func
                + "_module_to_global_t;"
            )
    if write_text != "":
        text += """type module_to_global_t is record"""
        text += write_text
        text += """
  end record;
  
  """

    text += """
end global_wires_pkg;
"""

    if not os.path.exists(SYN.SYN_OUTPUT_DIRECTORY):
        os.makedirs(SYN.SYN_OUTPUT_DIRECTORY)

    path = SYN.SYN_OUTPUT_DIRECTORY + "/" + "global_wires_pkg" + VHDL_PKG_EXT

    WRITE_TEXT_IF_CHANGED(path, RENDER_TEXT(text, parser_state))


def WRITE_C_DEFINED_VHDL_STRUCTS_PACKAGE(parser_state):
    text = ""
    pkg_body_text = ""

    text += """
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use ieee.numeric_std.all;
-- All structs defined in C code

package c_structs_pkg is
"""
    # Type defs defining. ex. unsigned(31 downto 0)==uint32_t
    max_bit_width = 2048  # Widest uintN_t/intN_t subtype declared
    for i in range(max_bit_width):
        text += f"subtype uint{i+1}_t is unsigned({i} downto 0);\n"
        text += (
            "constant uint"
            + str(i + 1)
            + "_t_SLV_LEN : integer := "
            + str(i + 1)
            + ";\n"
        )
        to_slv_func_sig = (
            "function uint"
            + str(i + 1)
            + "_t_to_slv(x : uint"
            + str(i + 1)
            + "_t) return std_logic_vector"
        )
        to_slv_func_pkg_body_text = f"""  variable rv : std_logic_vector({str(i)} downto 0);
begin
  rv := std_logic_vector(x);
  return rv;
end function;
"""
        text += to_slv_func_sig + ";\n"
        pkg_body_text += to_slv_func_sig + " is\n"
        pkg_body_text += to_slv_func_pkg_body_text
        slv_to_func_sig = (
            "function slv_to_uint"
            + str(i + 1)
            + "_t(x : std_logic_vector) return uint"
            + str(i + 1)
            + "_t"
        )
        slv_to_func_pkg_body_text = f"""  variable rv : uint{str(i + 1)}_t;
begin
    rv := unsigned(x);
    return rv;
end function;
"""
        text += slv_to_func_sig + ";\n"
        pkg_body_text += slv_to_func_sig + " is\n"
        pkg_body_text += slv_to_func_pkg_body_text
        if i > 0:
            text += f"subtype int{i+1}_t is signed({i} downto 0);\n"
            text += (
                "constant int"
                + str(i + 1)
                + "_t_SLV_LEN : integer := "
                + str(i + 1)
                + ";\n"
            )
            to_slv_func_sig = (
                "function int"
                + str(i + 1)
                + "_t_to_slv(x : int"
                + str(i + 1)
                + "_t) return std_logic_vector"
            )
            text += to_slv_func_sig + ";\n"
            pkg_body_text += to_slv_func_sig + " is\n"
            pkg_body_text += to_slv_func_pkg_body_text
            slv_to_func_sig = (
                "function slv_to_int"
                + str(i + 1)
                + "_t(x : std_logic_vector) return int"
                + str(i + 1)
                + "_t"
            )
            slv_to_func_pkg_body_text = f"""  variable rv : int{str(i + 1)}_t;
begin
    rv := signed(x);
    return rv;
end function;
"""
            text += slv_to_func_sig + ";\n"
            pkg_body_text += slv_to_func_sig + " is\n"
            pkg_body_text += slv_to_func_pkg_body_text

    # Char to from slv since user C type char macros for raw VHDL
    text += """
    subtype char is unsigned(7 downto 0);
    constant char_SLV_LEN : integer := 8;
    function char_to_slv(x : char) return std_logic_vector;
    function slv_to_char(x : std_logic_vector) return char;
    """
    pkg_body_text += """
    function char_to_slv(x : char) return std_logic_vector is
    begin
        return std_logic_vector(x);
    end function;
    function slv_to_char(x : std_logic_vector) return char is
    begin
        return unsigned(x);
    end function;
    """

    # Byte array type to be sub typed for u8 and char array
    # TODO for all other array types
    text += """
  type byte_array_t is array (natural range <>) of unsigned(7 downto 0);
  function to_byte_array(s : string; constant len : natural) return byte_array_t;
  """

    # String to byte array func
    pkg_body_text += """
  function to_byte_array(s : string; constant len : natural) return byte_array_t is
    variable rv : byte_array_t(0 to len-1) := (others=> (others=>'0'));
  begin
    for i in 0 to s'length-1 loop
        -- i+1 since strings start at index 1
        rv(i) := to_unsigned(character'pos(s(i+1)), 8);
    end loop;
    return rv;
  end function;
  """

    # Float resizing func
    # resize_float_e_m_t(", f",{r_e},{r_m},{l_e},{l_m})"]
    text += """
  function resize_float_e_m_t(
    x : std_logic_vector; 
    in_exponent_width : integer;
    in_mantissa_width : integer;
    out_exponent_width : integer;
    out_mantissa_width : integer) return std_logic_vector; 
   """
    pkg_body_text += """
  function resize_float_e_m_t(
    x : std_logic_vector; 
    in_exponent_width : integer;
    in_mantissa_width : integer;
    out_exponent_width : integer;
    out_mantissa_width : integer) return std_logic_vector
  is
    variable x_s : std_logic;
    variable x_e : signed(in_exponent_width-1 downto 0);
    variable x_m : unsigned(in_mantissa_width-1 downto 0);
    variable x_bias : integer := (2**(in_exponent_width-1)) - 1;
    variable rv_s : std_logic;
    variable rv_e : signed(out_exponent_width-1 downto 0);
    variable rv_m : unsigned(out_mantissa_width-1 downto 0);
    variable rv_bias : integer := (2**(out_exponent_width-1)) - 1;
    variable rv : std_logic_vector((1+out_exponent_width+out_mantissa_width)-1 downto 0);
  begin
    x_s := x(in_exponent_width+in_mantissa_width);
    x_e := signed(x((in_exponent_width+in_mantissa_width)-1 downto in_mantissa_width));
    x_m := unsigned(x(in_mantissa_width-1 downto 0));
    
    -- Default zero
    rv_s := x_s;
    rv_e := (others => '0');
    rv_m := (others => '0');
    
    -- Check if non zero
    if not(x_e = to_signed(0, in_exponent_width)) then
      -- Exponent change bias
      rv_e := resize(signed('0' & x_e) - x_bias, out_exponent_width); -- De-bias
      rv_e := rv_e + rv_bias; -- Re-bias
            
      -- Top left n bits of mantissa
      if out_mantissa_width <= in_mantissa_width then
        rv_m := x_m(in_mantissa_width-1 downto (in_mantissa_width-out_mantissa_width));
      else
        -- All bits padded with zeros on right
        rv_m := x_m & to_unsigned(0, out_mantissa_width-in_mantissa_width);
      end if;
    end if;
    
    rv := rv_s & std_logic_vector(rv_e) & std_logic_vector(rv_m);
    return rv;
  end function;"""

    # Do this stupid dumb loop to resolve dependencies
    # Hacky resolve dependencies
    types_written = []
    # Uhh sooopppaa hacky - act a fool
    for i in range(1, max_bit_width + 1):
        types_written.append("uint" + str(i) + "_t")
        types_written.append("int" + str(i) + "_t")
    for e in range(0, 24):
        for m in range(0, 24):
            types_written.append("float_" + str(e) + "_" + str(m) + "_t")
    # Oh dont forget to be extra dumb
    types_written.append("float")
    # Oh hey adding to the dumb
    types_written.append("char")

    # Write structs
    # (declared VHDL type name, where its declarations start in text, where
    # they start in pkg_body_text) for each dependency-resolved type -- see
    # _WRITE_GROW_ONLY_C_STRUCTS_PACKAGE.
    type_chunk_marks = []
    done = False
    while not done:
        done = True

        # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~   ENUMS  ~~~~~~~~~~~~~~~~~~~~~~~~~~#
        # Enum types
        for enum_name in list(parser_state.enum_info_dict.keys()):
            if enum_name not in types_written:
                is_one_hot = enum_name in parser_state.marked_onehot
                enum_info = parser_state.enum_info_dict[enum_name]
                width = LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(enum_info.int_c_type)
                done = False
                types_written.append(enum_name)
                type_chunk_marks.append((enum_name, len(text), len(pkg_body_text)))
                # Type
                text += (
                    """
  type """
                    + enum_name
                    + """ is (
    """
                )
                ids_list = parser_state.enum_info_dict[enum_name].id_to_int_val.keys()
                for field in ids_list:
                    text += (
                        """
      """
                        + field
                        + ""","""
                    )

                text = text.strip(",")
                text += """
  );
  """
                # to integer
                func_decl_text = ""
                func_body_text = ""
                func_decl_text += (
                    """
function """
                    + enum_name
                    + """_to_slv(e : """
                    + enum_name
                    + """) return std_logic_vector"""
                )
                func_body_text += (
                    """ is
    variable rv: std_logic_vector("""
                    + str(width - 1)
                    + """ downto 0) := (others => '0');
begin
case(e) is\n"""
                )
                for id_str, int_val in enum_info.id_to_int_val.items():
                    func_body_text += """when """ + id_str
                    if is_one_hot:
                        bit_index = int(math.log(int_val, 2))
                        func_body_text += " => rv(" + str(bit_index) + ") := '1';\n"
                    else:
                        if int_val < 0:
                            func_body_text += (
                                " => rv := std_logic_vector(to_signed("
                                + str(int_val)
                                + ", "
                                + str(width)
                                + "));\n"
                            )
                        else:
                            func_body_text += (
                                " => rv := std_logic_vector(to_unsigned("
                                + str(int_val)
                                + ", "
                                + str(width)
                                + "));\n"
                            )

                func_body_text += """
end case;
return rv;
end function;
    """
                text += func_decl_text + ";\n"
                pkg_body_text += func_decl_text + func_body_text

                # from integer - should be unused for enums for now
                '''
                func_decl_text = ""
                func_body_text = ""
                func_decl_text += (
                    """
function """
                    + enum_name
                    + """_from_slv(s : std_logic_vector) return """
                    + enum_name
                )
                func_body_text += """ is
begin
"""
                var_text = "s" # s(""" + str(width-1) + """ downto 0))
                if_text = "if "
                default_id = list(enum_info.id_to_int_val.keys())[0]
                for id_str, int_val in enum_info.id_to_int_val.items():
                    func_body_text += "  " + if_text + var_text + " = " + enum_name + "_to_slv(" + id_str + ")" + " then\n"
                    func_body_text += "      return " + id_str + ";\n"
                    if_text = "elsif "

                func_body_text += "  else \n"
                func_body_text += ('    assert False report "bits " & to_hstring(s) & " to '
                    + enum_name
                    + """ failed! Returning """
                    + default_id
                    + """." severity ERROR;\n    return """
                    + default_id
                    + """;\n""")
                func_body_text += "  end if;\n"
                func_body_text += "end function;\n"
                text += func_decl_text + ";\n"
                pkg_body_text += func_decl_text + func_body_text
                '''

        # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~   ARRAYS  ~~~~~~~~~~~~~~~~~~~~~~~~~~#
        # C arrays are multidimensional and single element type
        # Find all array types - need to do this since array types are not (right now)
        # declared/typedef individually like structs
        array_types = []
        for func_name in parser_state.FuncLogicLookupTable:
            logic = parser_state.FuncLogicLookupTable[func_name]
            for wire in logic.wire_to_c_type:
                c_type = logic.wire_to_c_type[wire]
                if (
                    (c_type not in types_written)
                    and LOGIC.C_TYPE_IS_ARRAY(c_type)
                    and (c_type not in array_types)
                ):
                    elem_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(
                        c_type
                    )
                    if elem_type in types_written:
                        array_types.append(c_type)
        # Get array types declared in structs
        for struct_name in parser_state.struct_to_field_type_dict:
            field_type_dict = parser_state.struct_to_field_type_dict[struct_name]
            for field_name in field_type_dict:
                field_type = field_type_dict[field_name]
                if (
                    (field_type not in types_written)
                    and LOGIC.C_TYPE_IS_ARRAY(field_type)
                    and field_type not in array_types
                ):
                    elem_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(
                        field_type
                    )
                    if elem_type in types_written:
                        array_types.append(field_type)

        # Write VHDL type for each
        for array_type in array_types:
            vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(array_type, parser_state)
            elem_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(array_type)
            # type uint64_t_3_4 is array(0 to 2) of uint64_t_4;
            for i in range(len(dims) - 1, -1, -1):
                # Build type
                new_dims = dims[i:]
                new_type = elem_type
                for new_dim in new_dims:
                    new_type += "[" + str(new_dim) + "]"

                # Write the type if nto already written
                if new_type not in types_written:
                    types_written.append(new_type)
                    new_vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(new_type, parser_state)
                    type_chunk_marks.append((new_vhdl_type, len(text), len(pkg_body_text)))
                    done = False
                    inner_type_dims = new_dims[1:]
                    inner_type = elem_type
                    for inner_type_dim in inner_type_dims:
                        inner_type += "[" + str(inner_type_dim) + "]"
                    inner_vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(
                        inner_type, parser_state
                    )
                    # Type def
                    # Use subtype if elem is byte - TODO prob need this for more than just byte elements right?
                    if inner_vhdl_type == "unsigned(7 downto 0)":
                        line = (
                            "subtype "
                            + new_vhdl_type
                            + " is byte_array_t(0 to "
                            + str(new_dims[0] - 1)
                            + ");\n"
                        )
                    else:
                        line = (
                            "type "
                            + new_vhdl_type
                            + " is array(0 to "
                            + str(new_dims[0] - 1)
                            + ") of "
                            + inner_vhdl_type
                            + ";\n"
                        )
                    text += line
                    # SLV LEN
                    inner_size_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(
                        inner_type, parser_state
                    )
                    text += (
                        """constant """
                        + new_vhdl_type
                        + """_SLV_LEN : integer := """
                        + inner_size_str
                        + """ * """
                        + str(new_dims[0])
                        + """;\n"""
                    )
                    # type_to_slv
                    func_decl_text = ""
                    func_decl_text += (
                        """
      function """
                        + new_vhdl_type
                        + """_to_slv(data : """
                        + new_vhdl_type
                        + """) return std_logic_vector"""
                    )
                    func_body_text = ""
                    func_body_text += (
                        """ is
        variable rv : std_logic_vector("""
                        + new_vhdl_type
                        + """_SLV_LEN-1 downto 0);
        variable pos : integer := 0;
      begin
    """
                    )
                    vhdl_slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(
                        inner_type, parser_state
                    )
                    to_slv_toks = VHDL_TYPE_TO_SLV_TOKS(inner_vhdl_type, parser_state)
                    for i in range(0, new_dims[0]):
                        func_body_text += (
                            """
            rv((pos+"""
                            + vhdl_slv_len_str
                            + """)-1 downto pos) := """
                            + to_slv_toks[0]
                            + "data("
                            + str(i)
                            + ")"
                            + to_slv_toks[1]
                            + """;
            pos := pos + """
                            + vhdl_slv_len_str
                            + """;
    """
                        )
                    func_body_text += """
          return rv;
      end function;
    """
                    text += func_decl_text + ";\n"
                    pkg_body_text += func_decl_text + func_body_text

                    # slv to type
                    func_decl_text = ""
                    func_decl_text += (
                        """
      function slv_to_"""
                        + new_vhdl_type
                        + """(data : std_logic_vector) return """
                        + new_vhdl_type
                    )
                    func_body_text = ""
                    # Need intermediate 'downto 0' elem_slv for passing into from_slv func
                    func_body_text += (
                        """ is
        variable rv : """
                        + new_vhdl_type
                        + """;
        variable elem_slv : std_logic_vector("""
                        + inner_size_str
                        + """-1 downto 0);
        variable pos : integer := 0;
      begin
    """
                    )
                    vhdl_slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(
                        inner_type, parser_state
                    )
                    from_slv_toks = VHDL_TYPE_FROM_SLV_TOKS(
                        inner_vhdl_type, parser_state
                    )
                    for i in range(0, new_dims[0]):
                        func_body_text += (
                            """
            elem_slv := data((pos+"""
                            + vhdl_slv_len_str
                            + """)-1 downto pos);
            rv("""
                            + str(i)
                            + """) := """
                            + from_slv_toks[0]
                            + """elem_slv"""
                            + from_slv_toks[1]
                            + """;
            pos := pos + """
                            + vhdl_slv_len_str
                            + """;
    """
                        )
                    func_body_text += """
          return rv;
      end function;
    """
                    text += func_decl_text + ";\n"
                    pkg_body_text += func_decl_text + func_body_text

        # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~   STRUCTS  ~~~~~~~~~~~~~~~~~~~~~~~~~~#
        for struct_name in parser_state.struct_to_field_type_dict:
            # print "STRUCT",struct_name, struct_name in types_written
            # When to stop?
            if struct_name in types_written:
                continue

            # Resolve dependencies:
            # Check if all the types for this struct are written or not structs
            field_type_dict = parser_state.struct_to_field_type_dict[struct_name]
            field_types_written = True
            for field in field_type_dict:
                c_type = field_type_dict[field]
                if c_type not in types_written:
                    # print c_type, "NOT IN TYPES WRITTEN"
                    field_types_written = False
                    break
            if not field_types_written:
                continue

            # Write type
            types_written.append(struct_name)
            type_chunk_marks.append((struct_name, len(text), len(pkg_body_text)))
            done = False

            text += SOURCE_COMMENT(struct_name, parser_state)

            text += (
                """
  type """
                + struct_name
                + """ is record
  """
            )
            for field in field_type_dict:
                c_type = field_type_dict[field]
                vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                text += (
                    """
    """
                    + field
                    + """ : """
                    + vhdl_type
                    + """;"""
                )

            text += """
  end record;
  """

            # Null value
            text += (
                """
  constant """
                + struct_name
                + """_NULL : """
                + struct_name
                + """ := (
  """
            )
            for field in field_type_dict:
                c_type = field_type_dict[field]
                vhdl_null_str = C_TYPE_STR_TO_VHDL_NULL_STR(c_type, parser_state)
                text += (
                    """
    """
                    + field
                    + """ => """
                    + vhdl_null_str
                    + ""","""
                )

            text = text.strip(",")

            text += """
  );
  """

            # SLV LENGTH
            text += (
                """
  constant """
                + struct_name
                + """_SLV_LEN : integer := (
  """
            )
            for field in field_type_dict:
                c_type = field_type_dict[field]
                slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(c_type, parser_state)
                text += slv_len_str + "+"
            text = text.strip("+")
            text += """
  );
  """

            # type_to_slv
            func_decl_text = ""
            func_decl_text += (
                """
  function """
                + struct_name
                + """_to_slv(data : """
                + struct_name
                + """) return std_logic_vector"""
            )
            func_body_text = ""
            func_body_text += (
                """ is
    variable rv : std_logic_vector("""
                + struct_name
                + """_SLV_LEN-1 downto 0);
    variable pos : integer := 0;
  begin
"""
            )
            for field in field_type_dict:
                c_type = field_type_dict[field]
                vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                vhdl_slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(c_type, parser_state)
                to_slv_toks = VHDL_TYPE_TO_SLV_TOKS(vhdl_type, parser_state)
                func_body_text += (
                    """
        rv((pos+"""
                    + vhdl_slv_len_str
                    + """)-1 downto pos) := """
                    + to_slv_toks[0]
                    + "data."
                    + field
                    + to_slv_toks[1]
                    + """;
        pos := pos + """
                    + vhdl_slv_len_str
                    + """;
"""
                )
            func_body_text += """
      return rv;
  end function;
"""
            text += func_decl_text + ";\n"
            pkg_body_text += func_decl_text + func_body_text

            # slv to type
            func_decl_text = ""
            func_decl_text += (
                """
  function slv_to_"""
                + struct_name
                + """(data : std_logic_vector) return """
                + struct_name
            )
            func_body_text = ""
            func_body_text += (
                """ is
    variable rv : """
                + struct_name
                + """;
    variable pos : integer := 0;"""
            )
            # Need intermediate 'downto 0' slv slices for passing into from_slv func for each field
            for field in field_type_dict:
                c_type = field_type_dict[field]
                vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                vhdl_slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(c_type, parser_state)
                from_slv_toks = VHDL_TYPE_FROM_SLV_TOKS(vhdl_type, parser_state)
                func_body_text += (
                    """
    variable """
                    + field
                    + """_slv : std_logic_vector("""
                    + vhdl_slv_len_str
                    + """-1 downto 0);"""
                )
            # Rest of func body
            func_body_text += """
  begin
"""
            for field in field_type_dict:
                c_type = field_type_dict[field]
                vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type, parser_state)
                vhdl_slv_len_str = C_TYPE_STR_TO_VHDL_SLV_LEN_STR(c_type, parser_state)
                from_slv_toks = VHDL_TYPE_FROM_SLV_TOKS(vhdl_type, parser_state)
                func_body_text += (
                    """
        """
                    + field
                    + """_slv := data((pos+"""
                    + vhdl_slv_len_str
                    + """)-1 downto pos);
        rv."""
                    + field
                    + """ := """
                    + from_slv_toks[0]
                    + field
                    + """_slv"""
                    + from_slv_toks[1]
                    + """;
        pos := pos + """
                    + vhdl_slv_len_str
                    + """;
"""
                )
            func_body_text += """
      return rv;
  end function;
"""
            text += func_decl_text + ";\n"
            pkg_body_text += func_decl_text + func_body_text

    ######################
    # End dumb while loop
    _WRITE_GROW_ONLY_C_STRUCTS_PACKAGE(
        text, pkg_body_text, type_chunk_marks, parser_state
    )


C_STRUCTS_PKG_CHUNKS_FILE = "c_structs_pkg.chunks.json"
# Layout version of C_STRUCTS_PKG_CHUNKS_FILE. An index in any other format
# is not merged; the package starts over. Format 1 keyed chunks by logical C
# type and could hold two declarations of one VHDL name.
C_STRUCTS_PKG_CHUNKS_FORMAT = 2


def _WRITE_GROW_ONLY_C_STRUCTS_PACKAGE(text, pkg_body_text, type_chunk_marks, parser_state):
    """Write c_structs_pkg so that, within one output directory, it only grows.

    Each parse pass regenerates the package from that pass's types, and the
    type set can differ between passes of one run (ex. an AUTO_FSM schedule
    pass elaborates a new FSM whose operand muxes use a new array type). Every
    synthesized leaf lists the package among its inputs, so a package that
    changes back and forth invalidates cached leaf results, even on a warm
    rerun.

    The declarations are split into one chunk per type (type_chunk_marks,
    in dependency order), rendered, and merged with the chunks this output
    directory already has (C_STRUCTS_PKG_CHUNKS_FILE). A chunk is keyed by
    its emitted VHDL type name, lowercased because VHDL names are
    case-insensitive. Emitted names are unique only within one pass: a
    factory struct whose field is sized by something other than a factory
    parameter (ex. an AUTO_PIPELINE .latency) keeps its emitted name while
    its logical C type and layout change between passes.
    - Every current type already present with identical text: keep all
      previous chunks in their order and append only the new ones. A new
      type depends only on earlier chunks, so the order stays valid. Types
      no longer used stay; no other chunk declares their names, so they are
      still valid VHDL.
    - Otherwise (a VHDL type name's declaration changed, the fixed preamble
      changed, or the index isn't C_STRUCTS_PKG_CHUNKS_FORMAT): start over
      from this pass's chunks.
    The file is only rewritten when its text changes.
    """
    import json

    text_end = len(text)
    body_end = len(pkg_body_text)
    starts = [(t, b) for _name, t, b in type_chunk_marks]
    ends = starts[1:] + [(text_end, body_end)]
    prefix = [
        RENDER_TEXT(text[: starts[0][0] if starts else text_end], parser_state),
        RENDER_TEXT(pkg_body_text[: starts[0][1] if starts else body_end], parser_state),
    ]
    chunks = []
    emitted = {}  # key -> (declared VHDL name before rendering, emitted name)
    for (name, t0, b0), (t1, b1) in zip(type_chunk_marks, ends):
        emitted_name = RENDER_TEXT(name, parser_state)
        key = emitted_name.lower()
        if key in emitted:
            raise Exception(
                f"c_structs_pkg: types {emitted[key][0]} and {name} both declare "
                f"VHDL type {emitted_name} (VHDL names are case-insensitive)"
            )
        emitted[key] = (name, emitted_name)
        chunks.append(
            [
                key,
                RENDER_TEXT(text[t0:t1], parser_state),
                RENDER_TEXT(pkg_body_text[b0:b1], parser_state),
            ]
        )

    if not os.path.exists(SYN.SYN_OUTPUT_DIRECTORY):
        os.makedirs(SYN.SYN_OUTPUT_DIRECTORY)
    path = SYN.SYN_OUTPUT_DIRECTORY + "/" + "c_structs_pkg" + VHDL_PKG_EXT
    chunks_path = SYN.SYN_OUTPUT_DIRECTORY + "/" + C_STRUCTS_PKG_CHUNKS_FILE

    previous = None
    if os.path.exists(path) and os.path.exists(chunks_path):
        try:
            with open(chunks_path) as f:
                previous = json.load(f)
        except (OSError, ValueError):
            previous = None
    if previous is not None and previous.get("format") != C_STRUCTS_PKG_CHUNKS_FORMAT:
        previous = None
    merged = chunks
    if previous is not None and previous.get("prefix") == prefix:
        previous_by_key = {c[0]: c for c in previous["chunks"]}
        redefined = [c[0] for c in chunks if previous_by_key.get(c[0], c) != c]
        if len(previous_by_key) != len(previous["chunks"]):
            pass  # Duplicate keys: not written by this function, start over.
        elif not redefined:
            merged = previous["chunks"] + [
                c for c in chunks if c[0] not in previous_by_key
            ]
        else:
            print(
                f"c_structs_pkg: {len(redefined)} VHDL type(s) declared differently "
                f"than in the package so far (ex. {emitted[redefined[0]][1]}); "
                "writing it from this pass's types only",
                flush=True,
            )

    rendered = RENDER_C_STRUCTS_PACKAGE(prefix, merged, parser_state)

    WRITE_TEXT_IF_CHANGED(path, rendered)
    if previous is None or previous.get("chunks") != merged or previous.get("prefix") != prefix:
        with open(chunks_path, "w") as f:
            json.dump(
                {
                    "format": C_STRUCTS_PKG_CHUNKS_FORMAT,
                    "prefix": prefix,
                    "chunks": merged,
                },
                f,
            )


def RENDER_C_STRUCTS_PACKAGE(prefix, chunks, parser_state):
    """Package text from its fixed prefix and (key, decl, body) type chunks."""
    body = prefix[1] + "".join(c[2] for c in chunks)
    rendered = prefix[0] + "".join(c[1] for c in chunks)
    rendered += RENDER_TEXT("""
end c_structs_pkg;
""", parser_state)
    if body != "":
        rendered += RENDER_TEXT("package body c_structs_pkg is\n", parser_state)
        rendered += body
        rendered += RENDER_TEXT("end package body c_structs_pkg;\n", parser_state)
    return rendered


C_STRUCTS_PKG_SCOPED_DIR = "c_structs_pkg_scoped"
_VHDL_IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_DECLARED_NAME_RE = re.compile(r"\b(?:type|subtype|constant|function|procedure)\s+([A-Za-z]\w*)", re.I)
_ENUM_LITERALS_RE = re.compile(r"\btype\s+\w+\s+is\s*\(([^)]*)\)", re.I)
_SCOPED_INDEX = {}  # chunks file -> ((mtime_ns, size), prefix, chunks, name -> chunk)


def SCOPED_C_STRUCTS_PACKAGE(vhdl_paths, parser_state):
    """Path of a c_structs_pkg holding only the type chunks these files use.

    An isolated synthesis lists the type package among its inputs, and the
    package holds every type of the design: a latency-sized type changing
    between passes invalidated every cached leaf and helper result, even
    for functions that never use it. This package keeps the fixed prefix
    and the chunks whose declared names (types, constants, conversion
    functions, enum literals) appear in the given files, closed over the
    chunks' own references, in package order. It is still named
    c_structs_pkg. The file name is a hash of its text, so it is written
    once and never changes. A missing chunk index or unreadable input
    returns None: the caller keeps the full package.
    """
    import json
    import threading

    chunks_path = SYN.SYN_OUTPUT_DIRECTORY + "/" + C_STRUCTS_PKG_CHUNKS_FILE
    try:
        stat = os.stat(chunks_path)
    except OSError:
        return None
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _SCOPED_INDEX.get(chunks_path)
    if cached is None or cached[0] != stamp:
        try:
            with open(chunks_path) as f:
                index = json.load(f)
        except (OSError, ValueError):
            return None
        if index.get("format") != C_STRUCTS_PKG_CHUNKS_FORMAT:
            return None
        declared = {}
        for n, (_key, decl, _body) in enumerate(index["chunks"]):
            names = _DECLARED_NAME_RE.findall(decl)
            for literals in _ENUM_LITERALS_RE.findall(decl):
                names += [lit.strip() for lit in literals.split(",")]
            for name in names:
                declared.setdefault(name.lower(), n)
        cached = (stamp, index["prefix"], index["chunks"], declared)
        _SCOPED_INDEX[chunks_path] = cached
    _stamp, prefix, chunks, declared = cached

    frontier = []
    for path in vhdl_paths:
        try:
            with open(path) as f:
                frontier.append(f.read())
        except OSError:
            return None
    needed = set()
    while frontier:
        for token in set(_VHDL_IDENTIFIER_RE.findall(frontier.pop())):
            n = declared.get(token.lower())
            if n is not None and n not in needed:
                needed.add(n)
                frontier.append(chunks[n][1] + chunks[n][2])
    rendered = RENDER_C_STRUCTS_PACKAGE(
        prefix, [c for n, c in enumerate(chunks) if n in needed], parser_state
    )
    digest = hashlib.sha256(rendered.encode()).hexdigest()[:16]
    directory = SYN.SYN_OUTPUT_DIRECTORY + "/" + C_STRUCTS_PKG_SCOPED_DIR
    path = directory + "/c_structs_pkg_" + digest + VHDL_PKG_EXT
    if not os.path.exists(path):
        # Readers may already be analyzing an identical file: never truncate.
        os.makedirs(directory, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w") as f:
            f.write(rendered)
        os.replace(tmp, path)
    return path


def LOGIC_NEEDS_CLOCK(inst_name, Logic, parser_state, TimingParamsLookupTable):
    timing_params = TimingParamsLookupTable[inst_name]
    latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
    i_need_clk = (
        LOGIC_NEEDS_REGS(inst_name, Logic, parser_state, TimingParamsLookupTable)
        or Logic.vhdl_module_text is not None
        or (Logic.is_c_built_in and LOGIC.IS_SIM_CTRL_FUNC_NAME(Logic.func_name))
    )
    needs_clk = i_need_clk
    # No need ot check subs if self needs already
    if needs_clk:
        return needs_clk

    # Check submodules too
    for inst in Logic.submodule_instances:
        instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
        submodule_logic_name = Logic.submodule_instances[inst]
        submodule_logic = parser_state.LogicInstLookupTable[instance_name]
        needs_clk = needs_clk or LOGIC_NEEDS_CLOCK(
            instance_name, submodule_logic, parser_state, TimingParamsLookupTable
        )
        if needs_clk:  # got set
            break

    return needs_clk


# Version of the reset logic an entity's text holds. It is part of the name of
# every entity with a RESET port (AUTO_PIPELINE's entity hash), so changing
# what the reset logic renders renames those entities and their caches.
RESET_IMPLEMENTATION_VERSION = 1
# The synchronous reset port of an entity that resets (LOGIC_NEEDS_RESET)
RESET_PORT_NAME = "RESET"


def GET_INST_RESET_POLICY(inst_name, parser_state):
    """The reset_registers policy of the MAIN above `inst_name` ("all" or
    "requested"), or None when that MAIN has no reset (Pypeline
    _assign_resets; always None for the C front end)."""
    main_resets = getattr(parser_state, "main_resets", None)
    if not main_resets:
        return None
    entry = main_resets.get(inst_name.split(LOGIC.SUBMODULE_MARKER)[0])
    return None if entry is None else entry.policy


def STATE_REG_RESETS(state_reg, Logic, policy):
    """True if the state register resets under `policy`: Reg[T, RESET]
    always, a plain Reg[T] under "all", Reg[T, NO_RESET] never."""
    mode = getattr(Logic.state_regs[state_reg], "reset_mode", None)
    if mode == "reset":
        return policy is not None
    return mode is None and policy == "all"


def _LOGIC_HAS_RESET_STATE(inst_name, Logic, policy, parser_state, TimingParamsLookupTable):
    """True if the instance or one below it holds state that resets under
    `policy` (LOGIC_NEEDS_RESET)."""
    if Logic.is_vhdl_func or Logic.is_vhdl_expr or Logic.is_clock_crossing:
        return False
    if Logic.is_c_built_in and LOGIC.IS_SIM_CTRL_FUNC_NAME(Logic.func_name):
        return False
    if Logic.vhdl_module_text is not None:
        return policy == "all" and getattr(Logic, "vhdl_reset", None) == "sync"
    if SYN.FUNC_IS_PRIMITIVE(Logic.func_name, parser_state) or LOGIC.IS_MEM(Logic):
        return False
    if any(STATE_REG_RESETS(r, Logic, policy) for r in Logic.state_regs):
        return True
    if policy == "all":
        latency = TimingParamsLookupTable[inst_name].GET_TOTAL_LATENCY(
            parser_state, TimingParamsLookupTable
        )
        if latency > 0:
            return True
    for inst in Logic.submodule_instances:
        instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
        submodule_logic = parser_state.LogicInstLookupTable[instance_name]
        if _LOGIC_HAS_RESET_STATE(
            instance_name, submodule_logic, policy, parser_state, TimingParamsLookupTable
        ):
            return True
    return False


def LOGIC_NEEDS_RESET(inst_name, Logic, parser_state, TimingParamsLookupTable):
    """True if the instance's entity has a RESET port: something in or below
    it resets under its MAIN's reset_registers policy. Under "all": any
    register (pipeline stage, IO, raw operator or Reg[T] state, not
    Reg[T, NO_RESET]) or raw vhdl(..., reset="sync"); under "requested":
    a Reg[T, RESET]. Per instance: one function under two MAINs can need it
    in one and not the other, and its entity name says which
    (AUTO_PIPELINE's entity hash)."""
    policy = GET_INST_RESET_POLICY(inst_name, parser_state)
    if policy is None:
        return False
    return _LOGIC_HAS_RESET_STATE(
        inst_name, Logic, policy, parser_state, TimingParamsLookupTable
    )


def LOGIC_NEEDS_REGS(inst_name, Logic, parser_state, TimingParamsLookupTable):
    timing_params = TimingParamsLookupTable[inst_name]
    return (
        timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable) > 0
        or len(Logic.state_regs) > 0
        or Logic.func_name.startswith(LOGIC.ACCUM_FUNC_NAME + "_")  # hacky temp?
    )


def C_CONST_STR_TO_VHDL_CONST_STR(c_str):
    vhdl = c_str[:]
    vhdl = vhdl.replace("\\n", '"&LF&"')
    vhdl = vhdl.replace("\\t", '"&HT&"')
    return vhdl


# %s conversion of a byte array up to its first NUL, declared by every module
# that prints a format string (GET_PRINTF_MODULE_TEXT, GET_SIM_ASSERT_MODULE_TEXT).
# Only their translate_off processes call it.
PRINTF_TO_STRING_FUNC_TEXT = """-- synthesis translate_off
  function to_string(bytes : byte_array_t) return string is
    variable rv : string(1 to bytes'length) := (others => NUL);
  begin
    for i in 0 to bytes'length - 1 loop
      if to_integer(bytes(i)) = 0 then
        return rv(1 to i);
      end if;
      rv(i + 1) := character'val(to_integer(bytes(i)));
    end loop;
    return rv;
  end function;
-- synthesis translate_on
"""

# Decimal image of an unsigned/signed of any width, declared after
# PRINTF_TO_STRING_FUNC_TEXT by a module whose %d/%u argument does not fit
# VHDL's integer (PRINTF_INT_FITS_VHDL_INTEGER). to_01 maps a value with
# metavalues to 0, which is what integer'image(to_integer(x)) prints for one.
# Only the translate_off print process calls it, so synthesis never sees it.
PRINTF_DEC_STRING_FUNCS_TEXT = """-- synthesis translate_off
  function to_dec_string(v : unsigned) return string is
    variable n : unsigned(v'length - 1 downto 0) := to_01(v);
    variable digits : string(1 to v'length / 3 + 1);
    variable i : natural := digits'high;
  begin
    loop
      digits(i) := character'val(character'pos('0') + to_integer(resize(n mod 10, 4)));
      n := n / 10;
      exit when n = 0;
      i := i - 1;
    end loop;
    return digits(i to digits'high);
  end function;
  function to_dec_string(v : signed) return string is
    variable s : signed(v'length downto 0) := resize(to_01(v), v'length + 1);
  begin
    if s(s'high) = '1' then
      return "-" & to_dec_string(unsigned(-s));
    end if;
    return to_dec_string(unsigned(s));
  end function;
-- synthesis translate_on
"""


def PRINTF_INT_FITS_VHDL_INTEGER(c_type):
    """Whether integer'image(to_integer(x)) can print every value of c_type.
    VHDL's integer is 32-bit signed, so a uint32_t of 2**31 or more, or any
    wider integer, stopped GHDL with "overflow detected" (#360). Types other
    than intN/uintN keep their format's conversion."""
    if LOGIC.C_TYPE_IS_INT_N(c_type):
        return LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(c_type) <= 32
    if LOGIC.C_TYPE_IS_UINT_N(c_type):
        return LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(c_type) <= 31
    return True


def _PRINTF_LITERAL_TO_VHDL(c_text):
    # Literal text between specifiers: "%%" prints one "%".
    return C_CONST_STR_TO_VHDL_CONST_STR(c_text.replace("%%", "%"))


def PRINTF_FORMAT_TO_VHDL_STRING(format_string, Logic, arg_suffix=""):
    """The VHDL string expression that renders a C-quoted printf-style format
    string (a printf/sim_print format, or a sim_assert message) with the
    module's input ports: the i-th specifier, left to right, prints port argi,
    or the signal named argi + arg_suffix (a sim_assert message prints the
    copies its clocked process took, GET_SIM_ASSERT_MODULE_TEXT).
    Returns (expression, whether it calls to_dec_string). A %d/%u argument whose
    type does not fit VHDL's integer prints through to_dec_string, which the
    module then declares (PRINTF_DEC_STRING_FUNCS_TEXT)."""
    formats = LOGIC.PRTINTF_STRING_TO_FORMATS(format_string)
    pieces = []
    needs_dec_string = False
    pos = 0
    for i, f in enumerate(formats):
        arg = "arg" + str(i)
        to_string_toks = f.vhdl_to_string_toks
        if f.base == 10 and not PRINTF_INT_FITS_VHDL_INTEGER(Logic.wire_to_c_type[arg]):
            to_string_toks = ["to_dec_string(", ")"]
            needs_dec_string = True
        pieces.append(_PRINTF_LITERAL_TO_VHDL(format_string[pos : f.index]))
        pieces.append(
            '"&' + to_string_toks[0] + arg + arg_suffix + to_string_toks[1] + '&"'
        )
        pos = f.index + len(f.specifier)
    pieces.append(_PRINTF_LITERAL_TO_VHDL(format_string[pos:]))
    return "".join(pieces), needs_dec_string


def GET_PRINTF_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    vhdl_format_string, needs_dec_string = PRINTF_FORMAT_TO_VHDL_STRING(
        Logic.printf_format_string, Logic
    )

    text = ""
    text += PRINTF_TO_STRING_FUNC_TEXT
    if needs_dec_string:
        text += PRINTF_DEC_STRING_FUNCS_TEXT

    text += "\nbegin\n"
    # Clocked process, fires once per enabled clock cycle regardless of whether
    # the arg values changed since last cycle (matches native sim's semantics:
    # a sim_print/printf statement prints every time it executes while enabled,
    # not only when its printed values differ from the previous cycle).
    text += "-- synthesis translate_off\n"
    text += "process(clk) is \nbegin\n"
    text += "if rising_edge(clk) then\n"
    text += (
        """
if """
        + LOGIC.CLOCK_ENABLE_NAME
        + """(0) = '1' then
  write(output, """
        + vhdl_format_string
        + """);
  flush(output);
  --report """
        + vhdl_format_string
        + """;
end if;\n"""
    )
    text += "end if;\n"
    text += "end process;\n"
    text += "-- synthesis translate_on\n"
    return text


def GET_SIM_ASSERT_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    # An assert of severity failure stops the simulator inside the delta cycle
    # that runs it, like std.env.finish (see GET_SIM_FINISH_MODULE_TEXT): a
    # sim_print of the failing cycle that GHDL has not run yet never prints. So the
    # clocked process only records the failure, with a copy of each message
    # argument as it was at that clock edge, and a postponed process, which
    # runs after every delta cycle of the time step, asserts.
    msg_format_string = Logic.sim_assert_msg
    cond_port = WIRE_TO_VHDL_NAME("cond", Logic)
    # The message's i-th specifier prints port argi (PRINTF_FORMAT_TO_VHDL_STRING)
    msg_args = []
    if msg_format_string is not None:
        msg_args = [
            "arg" + str(i)
            for i in range(len(LOGIC.PRTINTF_STRING_TO_FORMATS(msg_format_string)))
        ]

    text = ""
    text += "-- synthesis translate_off\n"
    text += "signal assert_failed : std_logic := '0';\n"
    for arg in msg_args:
        text += (
            "signal "
            + arg
            + "_q : "
            + WIRE_TO_VHDL_TYPE_STR(arg, Logic, parser_state)
            + ";\n"
        )
    text += "-- synthesis translate_on\n"
    if msg_format_string is not None:
        vhdl_msg_string, needs_dec_string = PRINTF_FORMAT_TO_VHDL_STRING(
            msg_format_string, Logic, arg_suffix="_q"
        )
        # _build_sim_fmt_string always auto-appends a trailing newline (like sim_print),
        # which C_CONST_STR_TO_VHDL_CONST_STR renders as a trailing `&LF&""` concatenation
        # -- strip it since an `assert ... report` message shouldn't end with one.
        if vhdl_msg_string.endswith('&LF&""'):
            vhdl_msg_string = vhdl_msg_string[: -len('&LF&""')]

        text += PRINTF_TO_STRING_FUNC_TEXT
        if needs_dec_string:
            text += PRINTF_DEC_STRING_FUNCS_TEXT
    else:
        vhdl_msg_string = '"sim_assert failed"'

    text += "\nbegin\n"
    # Clocked process, checks once per enabled clock cycle (matches native sim's
    # sim_assert semantics). The enable, the condition and the arguments are
    # sampled at the clock edge: by the postponed phase the edge's register
    # updates have moved them on, hence the copies.
    text += "-- synthesis translate_off\n"
    text += "process(clk) is \nbegin\n"
    text += "if rising_edge(clk) then\n"
    text += (
        """
if """
        + LOGIC.CLOCK_ENABLE_NAME
        + """(0) = '1' then
  if """
        + cond_port
        + """(0) /= '1' then
    assert_failed <= '1';
"""
    )
    for arg in msg_args:
        text += "    " + arg + "_q <= " + arg + ";\n"
    text += "  end if;\n"
    text += "end if;\n"
    text += "end if;\n"
    text += "end process;\n"
    # The report expression is evaluated only when the assertion fails, so
    # the copies' initial 'U's are never printed.
    text += "postponed process(assert_failed) is \nbegin\n"
    text += (
        "  assert assert_failed = '0' report "
        + vhdl_msg_string
        + " severity failure;\n"
    )
    text += "end process;\n"
    text += "-- synthesis translate_on\n"
    return text


def GET_SIM_FINISH_MODULE_TEXT(inst_name, Logic, parser_state, TimingParamsLookupTable):
    # std.env.finish stops the simulator inside the delta cycle that calls it:
    # a process it has not run yet at that clock edge never runs. Calling it
    # from the clocked process lost any sim_print of the same cycle that GHDL
    # happened to run later (#361). So the clocked process only requests the
    # finish, and a postponed process finishes one resolution unit (1 fs in
    # GHDL by default) after that clock edge, once every process on the edge
    # has run. Not in the edge's own postponed phase: a sim_assert failing on
    # the same cycle reports from a postponed process too
    # (GET_SIM_ASSERT_MODULE_TEXT), and the simulator picks the order of
    # postponed processes, so a finish there could end the run with exit 0
    # before the failure was reported.
    text = ""
    text += "-- synthesis translate_off\n"
    text += "signal finish_requested : std_logic := '0';\n"
    text += "-- synthesis translate_on\n"
    text += "\nbegin\n"
    # Clocked process, fires once per enabled clock cycle (matches native sim's
    # sim_finish semantics) -- see GET_PRINTF_MODULE_TEXT for why the enable
    # must be sampled by a plain process(clk), not a postponed process.
    text += "-- synthesis translate_off\n"
    text += "process(clk) is \nbegin\n"
    text += "if rising_edge(clk) then\n"
    text += (
        """
if """
        + LOGIC.CLOCK_ENABLE_NAME
        + """(0) = '1' then
  finish_requested <= '1';
end if;\n"""
    )
    text += "end if;\n"
    text += "end process;\n"
    text += "postponed process is \nbegin\n"
    text += "  wait until finish_requested = '1';\n"
    text += "  wait for std.env.resolution_limit;\n"
    text += "  std.env.finish;\n"
    text += "end process;\n"
    text += "-- synthesis translate_on\n"
    return text


def GET_ARCH_DECL_TEXT(
    inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
):
    if LOGIC.IS_MEM(Logic):
        return RAW_VHDL.GET_MEM_ARCH_DECL_TEXT(
            Logic, parser_state, TimingParamsLookupTable
        )
    else:
        return GET_PIPELINE_ARCH_DECL_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
        )


def GET_VHDL_FUNC_SUBMODULE_DECLS(
    inst_name, Logic, parser_state, TimingParamsLookupTable
):
    rv = ""
    vhdl_funcs = []
    for inst in Logic.submodule_instances:
        instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
        submodule_logic_name = Logic.submodule_instances[inst]
        timing_params = TimingParamsLookupTable[instance_name]
        submodule_logic = parser_state.LogicInstLookupTable[instance_name]
        if submodule_logic.is_vhdl_func and submodule_logic.func_name not in vhdl_funcs:
            vhdl_funcs.append(submodule_logic.func_name)
            rv += GET_VHDL_FUNC_DECL(
                instance_name, submodule_logic, parser_state, timing_params
            )
            rv += "\n"
    return rv


def GET_VHDL_FUNC_DECL(inst_name, vhdl_func_logic, parser_state, timing_params):
    # Modelsim doesnt like 'subtype' names in funcs?
    # (vcom-1115) Subtype indication found where type mark is required.
    def modeldumbsim(vhdl_type_str):
        return VHDL_SCALAR_BASE(vhdl_type_str) or vhdl_type_str

    rv = SOURCE_COMMENT(vhdl_func_logic.func_name, parser_state) + (
        """
function """
        + vhdl_func_logic.func_name
        + """("""
    )
    # The inputs of the Logic
    for input_name in vhdl_func_logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, vhdl_func_logic, parser_state)
        vhdl_type_str = modeldumbsim(vhdl_type_str)
        rv += (
            " "
            + WIRE_TO_VHDL_NAME(input_name, vhdl_func_logic)
            + " : "
            + vhdl_type_str
            + ";\n"
        )

    # Remove last line and semi
    rv = rv.strip("\n")
    rv = rv.strip(";")

    # Output is type of return wire
    vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
        vhdl_func_logic.outputs[0], vhdl_func_logic, parser_state
    )
    vhdl_type_str = modeldumbsim(vhdl_type_str)

    # Finish params
    rv += ") return " + vhdl_type_str + " is\n"

    # Wires (abusing existing function)
    rv += RAW_VHDL.GET_RAW_HDL_WIRES_DECL_TEXT(
        inst_name, vhdl_func_logic, parser_state, timing_params
    )

    # Func logic (abuse existing logic)
    rv += "\n"
    rv += "begin\n"
    rv += RAW_VHDL.GET_RAW_HDL_ENTITY_PROCESS_STAGES_TEXT(
        inst_name, vhdl_func_logic, parser_state, timing_params
    )
    rv += "\n"
    # End func
    rv += """end function;\n"""

    return rv


# Tools tools tools
# Animal Collective - Banshee Beat
def GET_FIXED_FLOAT_PKG_INCLUDE_TEXT():
    text = ""

    # Default no fixed for now
    """
  # Fixed pkg
  if SYN.SYN_TOOL is VIVADO:
    text +=  "library ieee_proposed;\n"
    text +=  "use ieee_proposed.fixed_pkg.all;\n"
  else:
    pass
    #text += "library ieee_proposed;\n"
    #text += "use ieee_proposed.fixed_pkg.all;\n"
  """

    # Float pkg
    if SYN.SYN_TOOL is QUARTUS:
        # hacky do copy into out dir here for now
        # Lite version doesnt support vhdl 08
        # IEEE proposed since quartus lite doesnt include vhdl 2008
        ieee_pro_dir = SYN.SYN_OUTPUT_DIRECTORY + "/ieee_proposed"
        os.makedirs(ieee_pro_dir, exist_ok=True)
        # Copy files from repo to output
        pro_files = [
            "ieee_proposed.fixed_float_types.vhdl",
            "ieee_proposed.fixed_pkg.vhdl",
            "ieee_proposed.float_pkg.vhdl",
        ]
        for f in pro_files:
            shutil.copy(
                f"{REPO_ABS_DIR()}/src/vhdl/ieee/{f}",
                ieee_pro_dir + "/" + f"{f}",
            )
        # And write vhdl using those proposed files
        text += """library ieee_proposed;
use ieee_proposed.float_pkg.all;\n"""

    else:
        # Default use ieee package
        text += "use ieee.float_pkg.all;\n"

    return text


        # for wire in self.wire_to_reg_stage_start_end:
        #    print("wire, start, end", wire, self.wire_to_reg_stage_start_end[wire])


def WRITE_LOGIC_ENTITY(
    inst_name,
    Logic,
    output_directory,
    parser_state,
    TimingParamsLookupTable,
    is_final_files=False,
    return_text=False,
):
    import AUTO_PIPELINE

    # Sanity check until complete sanity has been 100% ensured with absolute certainty ~~~
    if Logic.is_vhdl_func or Logic.is_vhdl_expr:
        print("Why write vhdl func/expr entity?")
        print(0 / 0)
        sys.exit(-1)

    if inst_name not in TimingParamsLookupTable:
        print("Missing timing params for instance:", inst_name)
        print("has instances:")
        for inst_i, params_i in TimingParamsLookupTable.items():
            print(inst_i)
        print(0 / 0, flush=True)
        sys.exit(-1)
    timing_params = TimingParamsLookupTable[inst_name]
    filename = (
        GET_ENTITY_NAME(inst_name, Logic, TimingParamsLookupTable, parser_state)
        + ".vhd"
    )
    needs_clk = LOGIC_NEEDS_CLOCK(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state)
    needs_reset = LOGIC_NEEDS_RESET(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
        Logic, parser_state
    )  # , TimingParamsLookupTable)
    needs_module_to_global = LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(
        Logic, parser_state
    )  # , TimingParamsLookupTable)

    rv = ""
    rv += SOURCE_COMMENT(Logic.func_name, parser_state)
    # Only physical params: an entity file's text must be a function of its
    # name. params_are_fixed is a planner flag the name's timing hash leaves
    # out, so printing it let one entity name render two ways.
    rv += "-- Timing params:\n"
    rv += "--   Pipeline Slices: " + str(timing_params._slices) + "\n"
    rv += "--   Input regs?: " + str(timing_params._has_input_regs) + "\n"
    rv += "--   Output regs?: " + str(timing_params._has_output_regs) + "\n"
    for submodule_inst, stage in sorted(
        timing_params._submodule_to_start_stage.items()
    ):
        rv += f"--   Held until stage {stage}: {submodule_inst}\n"
    if timing_params._least_stages > 1:
        rv += (
            f"--   Stages, with empty ones at the end: {timing_params._least_stages}\n"
        )
    rv += "library std;\n"
    rv += "use std.textio.all;\n"
    # std.env is VHDL-2008 only, and the one thing that needs it is
    # sim_finish's std.env.finish (GET_SIM_FINISH_MODULE_TEXT). Emitting it in
    # every module made VHDL-93 flows reject the whole design: Quartus
    # compiles as VHDL-93 (that is why ieee_proposed is bundled for
    # fixed/float), so "design library std does not contain primary unit env"
    # failed the very first leaf of any build, sim_finish or not.
    if Logic.is_c_built_in and Logic.func_name.startswith(
        LOGIC.SIM_FINISH_FUNC_NAME
    ):
        rv += "use std.env.all;\n"
    rv += "library ieee;" + "\n"
    rv += "use ieee.std_logic_1164.all;" + "\n"
    rv += "use ieee.numeric_std.all;" + "\n"
    rv += GET_FIXED_FLOAT_PKG_INCLUDE_TEXT()
    # Include C defined structs
    rv += "use work.c_structs_pkg.all;\n"
    # Include clock crossing type
    if needs_global_to_module or needs_module_to_global:
        rv += "use work.global_wires_pkg.all;\n"

    # Debug
    if Logic.vhdl_module_text is None:
        num_non_vhdl_expr_submodules = 0
        for submodule_inst in Logic.submodule_instances:
            submodule_func_name = Logic.submodule_instances[submodule_inst]
            submodule_logic = parser_state.FuncLogicLookupTable[submodule_func_name]
            if (
                not submodule_logic.is_vhdl_expr
                and not submodule_logic.func_name == LOGIC.VHDL_FUNC_NAME
            ):
                num_non_vhdl_expr_submodules = num_non_vhdl_expr_submodules + 1
        rv += "-- Submodules: " + str(num_non_vhdl_expr_submodules) + "\n"

    rv += (
        "entity "
        + GET_ENTITY_NAME(inst_name, Logic, TimingParamsLookupTable, parser_state)
        + " is"
        + "\n"
    )

    port_text = ""
    port_start_text = "port(" + "\n"
    port_text += port_start_text

    # Clock?
    if needs_clk:
        port_text += " clk : in std_logic;" + "\n"

    # Clock enable
    if needs_clk_en:
        port_text += (
            " " + LOGIC.CLOCK_ENABLE_NAME + " : in unsigned(0 downto 0);" + "\n"
        )

    # Synchronous reset
    if needs_reset:
        port_text += " " + RESET_PORT_NAME + " : in std_logic;" + "\n"

    # Clock cross inputs?
    if needs_global_to_module:
        port_text += (
            " global_to_module : in " + Logic.func_name + "_global_to_module_t;" + "\n"
        )

    # Clock cross outputs?
    if needs_module_to_global:
        port_text += (
            " module_to_global : out " + Logic.func_name + "_module_to_global_t;" + "\n"
        )

    # The inputs of the Logic
    for input_name in Logic.inputs:
        # Get type for input
        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_name, Logic, parser_state)

        port_text += (
            " "
            + WIRE_TO_VHDL_NAME(input_name, Logic)
            + " : in "
            + vhdl_type_str
            + ";"
            + "\n"
        )

    # Output is type of return wire
    if len(Logic.outputs) > 0:
        for out_port in Logic.outputs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(out_port, Logic, parser_state)
            port_text += (
                " "
                + WIRE_TO_VHDL_NAME(out_port, Logic)
                + " : out "
                + vhdl_type_str
                + ";"
                + "\n"
            )

    if port_text != port_start_text:
        port_text = port_text.strip("\n").strip(";")
        port_text += ");" + "\n"
        rv += port_text

    rv += (
        "end "
        + GET_ENTITY_NAME(inst_name, Logic, TimingParamsLookupTable, parser_state)
        + ";"
        + "\n"
    )

    rv += (
        "architecture arch of "
        + GET_ENTITY_NAME(inst_name, Logic, TimingParamsLookupTable, parser_state)
        + " is"
        + "\n"
    )

    # Blackboxes replaced with io regs only for timing paths, until final files
    if not is_final_files and Logic.func_name in parser_state.func_marked_blackbox:
        rv += GET_BLACKBOX_MODULE_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
    # Tool specific hard macros replace entire arch decl and body
    elif SYN.FUNC_IS_PRIMITIVE(Logic.func_name, parser_state):
        rv += SYN.SYN_TOOL.GET_PRIMITIVE_MODULE_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
    # VHDL func replaces arch decl and body
    elif Logic.vhdl_module_text is not None:
        # vhdl(text, reset="sync") reads RESET: the port, or reset never asserted
        if getattr(Logic, "vhdl_reset", None) == "sync" and not needs_reset:
            rv += "constant " + RESET_PORT_NAME + " : std_logic := '0';\n"
        rv += Logic.vhdl_module_text
    # Printf another special case woo?
    # `is_c_built_in` guard is required, not just the name-prefix check: these
    # generated entity names are always "printf_<coord>..."/"sim_assert_<coord>..."/
    # "sim_finish_<coord>..." (see PY_TO_LOGIC.py's _elab_sim_print_stmt etc.), but a
    # user is free to name their own @MAIN/@hw_func anything, including e.g.
    # `printf_something_else` -- without this guard, that real user function's own
    # Logic gets misrouted into GET_PRINTF_MODULE_TEXT (which expects an actual
    # generated printf submodule with `printf_format_string` set) and crashes with a
    # TypeError deep in PRTINTF_STRING_TO_FORMATS on `format_string=None`.
    elif Logic.is_c_built_in and Logic.func_name.startswith(
        LOGIC.PRINTF_FUNC_NAME
    ):
        rv += GET_PRINTF_MODULE_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
    elif Logic.is_c_built_in and Logic.func_name.startswith(
        LOGIC.SIM_ASSERT_FUNC_NAME
    ):
        rv += GET_SIM_ASSERT_MODULE_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
    elif Logic.is_c_built_in and Logic.func_name.startswith(
        LOGIC.SIM_FINISH_FUNC_NAME
    ):
        rv += GET_SIM_FINISH_MODULE_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
    else:
        # Get declarations for this arch
        pipeline_map = AUTO_PIPELINE.GET_PIPELINE_MAP(
            inst_name, Logic, parser_state, TimingParamsLookupTable
        )
        pipeline_hdl_params = AUTO_PIPELINE.PiplineHDLParams(
            inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_map
        )
        latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
        rv += GET_ARCH_DECL_TEXT(
            inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
        )

        rv += "begin" + "\n"

        rv += "\n"
        # Connect submodules
        if len(Logic.submodule_instances) > 0:
            # Port maps are joined, not trimmed: slicing the trailing ",\n" off
            # the growing rv copied it once per submodule (quadratic)
            submodule_instance_text = ["-- SUBMODULE INSTANCES \n"]
            for inst in Logic.submodule_instances:
                instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
                submodule_logic_name = Logic.submodule_instances[inst]
                submodule_logic = parser_state.FuncLogicLookupTable[
                    submodule_logic_name
                ]

                # Skip VHDL
                if submodule_logic.is_vhdl_func or submodule_logic.is_vhdl_expr:
                    continue
                # Skip clock crossing
                if submodule_logic.is_clock_crossing:
                    continue

                # ENTITY
                submodule_timing_params = TimingParamsLookupTable[instance_name]
                submodule_latency = timing_params.GET_SUBMODULE_LATENCY(
                    instance_name, parser_state, TimingParamsLookupTable
                )
                new_inst_name = WIRE_TO_VHDL_NAME(inst, Logic)
                submodule_instance_text.append(
                    "-- " + new_inst_name + f" : {submodule_latency} clocks latency\n"
                )
                submodule_needs_clk = LOGIC_NEEDS_CLOCK(
                    instance_name,
                    submodule_logic,
                    parser_state,
                    TimingParamsLookupTable,
                )
                submodule_needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
                    submodule_logic, parser_state
                )
                submodule_needs_reset = LOGIC_NEEDS_RESET(
                    instance_name,
                    submodule_logic,
                    parser_state,
                    TimingParamsLookupTable,
                )
                submodule_needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
                    submodule_logic, parser_state
                )
                submodule_needs_module_to_global = LOGIC.LOGIC_NEEDS_MODULE_TO_GLOBAL(
                    submodule_logic, parser_state
                )
                submodule_instance_text.append(
                    new_inst_name
                    + " : entity work."
                    + GET_ENTITY_NAME(
                        instance_name,
                        submodule_logic,
                        TimingParamsLookupTable,
                        parser_state,
                    )
                    + " port map (\n"
                )
                port_map_items = []
                if submodule_needs_clk:
                    port_map_items.append("clk")
                if submodule_needs_clk_en:
                    ce_wire = (
                        inst
                        + LOGIC.SUBMODULE_MARKER
                        + LOGIC.CLOCK_ENABLE_NAME
                    )
                    port_map_items.append(WIRE_TO_VHDL_NAME(ce_wire, Logic))
                # Reset: the parent's, straight through (not clock enabled)
                if submodule_needs_reset:
                    port_map_items.append(RESET_PORT_NAME)
                # Clock cross in
                if submodule_needs_global_to_module:
                    port_map_items.append(
                        "global_to_module." + WIRE_TO_VHDL_NAME(inst)
                    )
                # Clock cross out
                if submodule_needs_module_to_global:
                    port_map_items.append(
                        "module_to_global." + WIRE_TO_VHDL_NAME(inst)
                    )
                # Inputs
                for in_port in submodule_logic.inputs:
                    in_wire = inst + LOGIC.SUBMODULE_MARKER + in_port
                    port_map_items.append(WIRE_TO_VHDL_NAME(in_wire, Logic))
                # Outputs
                for out_port in submodule_logic.outputs:
                    out_wire = inst + LOGIC.SUBMODULE_MARKER + out_port
                    port_map_items.append(WIRE_TO_VHDL_NAME(out_wire, Logic))
                submodule_instance_text.append(",\n".join(port_map_items))
                submodule_instance_text.append(");\n\n")
            rv += "".join(submodule_instance_text)

        # Get the text that is actually the pipeline logic in this entity
        rv += "\n"
        # Special case logic that does not do usage pipeline
        if LOGIC.IS_MEM(Logic):
            rv += RAW_VHDL.GET_MEM_PIPELINE_LOGIC_TEXT(
                Logic, parser_state, TimingParamsLookupTable
            )
        else:
            # Regular comb logic pipeline
            rv += GET_PIPELINE_LOGIC_COMB_PROCESS_TEXT(
                inst_name,
                Logic,
                parser_state,
                TimingParamsLookupTable,
                pipeline_hdl_params,
            )

    # Done with entity
    rv += "\n" + "end arch;" + "\n"

    if return_text:
        return RENDER_TEXT(rv, parser_state)

    if not os.path.exists(output_directory):
        os.makedirs(output_directory)

    # print "NOT WRITE ENTITY"
    WRITE_TEXT_IF_CHANGED(output_directory + "/" + filename, RENDER_TEXT(rv, parser_state))


def LOGIC_NEEDS_MANUAL_REGS(inst_name, Logic, parser_state, TimingParamsLookupTable):
    timing_params = TimingParamsLookupTable[inst_name]
    if LOGIC.LOGIC_IS_RAW_HDL(Logic, parser_state) and LOGIC_NEEDS_REGS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    ):
        return True
    return False


def VHDL_SCALAR_BASE(vhdl_type):
    """'unsigned', 'signed' or 'std_logic_vector' for those VHDL scalar types
    (written 'unsigned(7 downto 0)'), else None. Not a prefix test: a record
    named signed_payload_t_from_... is not a signed."""
    base = vhdl_type.split("(")[0].strip()
    if base in ("unsigned", "signed", "std_logic_vector"):
        return base
    return None


# Sufjan Stevens - Adlai Stevenson
# Similar to TYPE_RESOLVE_ASSIGNMENT_RHS
def VHDL_TYPE_TO_SLV_TOKS(vhdl_type, parser_state):
    scalar = VHDL_SCALAR_BASE(vhdl_type)
    if scalar == "std_logic_vector":
        return ["", ""]
    elif scalar is not None:
        return ["std_logic_vector(", ")"]
    elif LOGIC.C_TYPE_IS_ENUM(
        vhdl_type, parser_state
    ):  # same name as c type hacky
        width = LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(
            parser_state.enum_info_dict[vhdl_type].int_c_type
        )
        return [vhdl_type + "_to_slv(", ")"]
    else:
        return [vhdl_type + "_to_slv(", ")"]


def VHDL_TYPE_FROM_SLV_TOKS(vhdl_type, parser_state):
    scalar = VHDL_SCALAR_BASE(vhdl_type)
    if scalar == "std_logic_vector":
        return ["", ""]
    elif scalar is not None:
        return [scalar + "(", ")"]
    elif LOGIC.C_TYPE_IS_ENUM(
        vhdl_type, parser_state
    ):  # Shouldnt be used anymore?
        raise Exception("VHDL enum types are no longer used!")
        # return [vhdl_type + "_from_slv(", ")"]
    else:
        return ["slv_to_" + vhdl_type + "(", ")"]


def TYPE_RESOLVE_ASSIGNMENT_RHS(RHS, logic, driving_wire, driven_wire, parser_state):
    # Need conversion from right to left?
    right_type = logic.wire_to_c_type[driving_wire]
    # print "driving_wire",driving_wire, right_type
    left_type = logic.wire_to_c_type[driven_wire]
    if left_type == right_type:
        return RHS
    if LOGIC.C_FLOAT_TYPES_ARE_EQUAL([right_type, left_type]):
        return RHS

    # DO VHDL CONVERSION FUNCTIONS
    resize_toks = []

    # Enums are encoded as u/int so include with logic for u/int stuff
    left_is_int = LOGIC.WIRES_ARE_INT_N([driven_wire], logic)
    left_is_uint = LOGIC.WIRES_ARE_UINT_N([driven_wire], logic)
    if LOGIC.C_TYPE_IS_ENUM(left_type, parser_state):
        enum_int_c_type = parser_state.enum_info_dict[left_type].int_c_type
        left_is_int = LOGIC.C_TYPE_IS_INT_N(enum_int_c_type)
        left_is_uint = LOGIC.C_TYPE_IS_UINT_N(enum_int_c_type)
    right_is_int = LOGIC.WIRES_ARE_INT_N([driving_wire], logic)
    right_is_uint = LOGIC.WIRES_ARE_UINT_N([driving_wire], logic)
    if LOGIC.C_TYPE_IS_ENUM(right_type, parser_state):
        enum_int_c_type = parser_state.enum_info_dict[right_type].int_c_type
        right_is_int = LOGIC.C_TYPE_IS_INT_N(enum_int_c_type)
        right_is_uint = LOGIC.C_TYPE_IS_UINT_N(enum_int_c_type)
    uint_driving_int = left_is_int and right_is_uint
    int_driving_uint = left_is_uint and right_is_int

    # If both are of same signedness type then VHDL resize should work
    if (left_is_int and right_is_int) or (left_is_uint and right_is_uint):
        # Do integer promotion conversion
        right_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, right_type)
        left_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, left_type)
        if right_width == left_width:
            return RHS
        elif left_is_int and right_is_int and left_width < right_width:
            # SIGNED narrowing: numeric_std.resize(SIGNED, N) is sign-preserving
            # (copies the sign bit into the new MSB, keeps the low N-1 bits) --
            # not what C's implicit truncation does (take the low N bits of the
            # two's complement representation, regardless of sign). Route through
            # unsigned first so the truncation is a plain bit-select, matching
            # both C and Pypeline's native-sim _sim_cast.
            resize_toks = [
                "signed(std_logic_vector(resize(unsigned(std_logic_vector(",
                ")), " + str(left_width) + ")))",
            ]
        else:
            resize_toks = ["resize(", ", " + str(left_width) + ")"]

    # Otherwise need to resize and change signedness
    # UINT driving INT
    elif uint_driving_int:
        right_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, right_type)
        left_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, left_type)
        # Just need to add sign bit
        # signed(std_logic_vector(resize(x,left_width)))
        resize_toks = [
            "signed(std_logic_vector(resize(",
            ", " + str(left_width) + ")))",
        ]

    # INT driving UINT
    elif int_driving_uint:
        right_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, right_type)
        left_width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, left_type)

        # Dont infer sign extend - why not past me? Were you smarter? Does this break mult?
        if left_width > right_width:
            resize_toks = [
                "unsigned(std_logic_vector(resize(",
                "," + str(left_width) + ")))",
            ]
        else:
            # Cast int to slv then to unsigned then resize
            # resize(unsigned(std_logic_vector(x)),31)
            # signed(std_logic_vector(resize(x,left_width)))
            resize_toks = [
                "resize(unsigned(std_logic_vector(",
                "))," + str(left_width) + ")",
            ]

    # float_e_m_t types
    elif LOGIC.C_TYPES_ARE_FLOAT_TYPES([left_type, right_type]):
        l_e, l_m = LOGIC.C_FLOAT_E_M_TYPE_TO_E_M(left_type)
        r_e, r_m = LOGIC.C_FLOAT_E_M_TYPE_TO_E_M(right_type)
        resize_toks = ["resize_float_e_m_t(", f",{r_e},{r_m},{l_e},{l_m})"]

    # Making yourself sad to work around issues you didnt forsee is ok
    elif LOGIC.C_TYPE_IS_ARRAY_STRUCT(left_type, parser_state):
        # Assigning to dumb , dumb = (data => value);  -- no others in struct
        resize_toks = ["(data => ", ")"]
    elif LOGIC.C_TYPE_IS_ARRAY_STRUCT(right_type, parser_state):
        # Assigning to arry from dumb
        # array = dumb.data
        resize_toks = ["", ".data"]

    elif LOGIC.C_TYPE_IS_ARRAY(left_type) and LOGIC.C_TYPE_IS_ARRAY(
        right_type
    ):
        lhs_elem_t, lhs_dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(left_type)
        rhs_elem_t, rhs_dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(right_type)

        # Only exact type elems for now, allow char uint8
        if (
            len(lhs_dims) != 1
            or len(rhs_dims) != 1
            or (
                lhs_elem_t != rhs_elem_t
                and not (
                    (lhs_elem_t == "char" and rhs_elem_t == "uint8_t")
                    or (rhs_elem_t == "char" and lhs_elem_t == "uint8_t")
                )
            )
        ):
            # Unhandled
            print(
                "Unhandled array assignment vhdl type resolve:",
                rhs_elem_t,
                "drives",
                lhs_elem_t,
            )
            sys.exit(-1)
        left_size = lhs_dims[0]
        right_size = rhs_dims[0]
        resize_toks = ["", ""]
        if left_size > right_size:
            resize_toks = ["", ""]
            resize_toks = [
                "(0 to " + str(right_size - 1) + " => ",
                ", others => "
                + C_TYPE_STR_TO_VHDL_NULL_STR(lhs_elem_t, parser_state)
                + ")",
            ]
            # resize_toks = ["(0 to " + str(right_size-1) + " => ", ", others => to_unsigned(0,8))"]
    else:
        print("Cant support this assignment in vhdl?")
        print(driving_wire, right_type)
        print("DRIVING")
        print(driven_wire, left_type)
        # print(0/0)
        sys.exit(-1)

    # APPPLY CONVERSION
    RHS = resize_toks[0] + RHS + resize_toks[1]

    return RHS


def GET_RHS(
    driving_wire_to_handle, inst_name, logic, parser_state, TimingParamsLookupTable
):
    timing_params = TimingParamsLookupTable[inst_name]
    RHS = ""

    # Feedback vars wires
    if driving_wire_to_handle in logic.feedback_vars:
        RHS = "feedback_vars." + WIRE_TO_VHDL_NAME(driving_wire_to_handle, logic)

    # State regs?

    # GLOBAL?
    elif (
        driving_wire_to_handle in logic.state_regs
        and not logic.state_regs[driving_wire_to_handle].is_volatile
    ):
        # Globals are special since can contain backwards logic, ex.
        # To clarify whats going on read directly from reg vhdl name
        RHS = WIRE_TO_VHDL_NAME(driving_wire_to_handle, logic)

    # Shared read only globals like other wires read into pipeline at start (not read from clk cross here)
    # elif driving_wire_to_handle in logic.read_only_global_wires:
    #  # Read directly from read only ports
    #  RHS = "global_to_module."+WIRE_TO_VHDL_NAME(driving_wire_to_handle, logic)

    # Volatile globals are like regular wires
    # elif

    else:
        # Otherwise use regular wire connection
        RHS = GET_WRITE_PIPE_WIRE_VHDL(driving_wire_to_handle, logic, parser_state)

    return RHS


def GET_LHS(driven_wire_to_handle, logic, parser_state):
    LHS = ""
    # SUBMODULE PORT?
    if LOGIC.WIRE_IS_SUBMODULE_PORT(driven_wire_to_handle, logic):
        LHS = GET_WRITE_PIPE_WIRE_VHDL(driven_wire_to_handle, logic, parser_state)

    # FEEDBACK WIRE?
    elif driven_wire_to_handle in logic.feedback_vars:
        LHS = "feedback_vars." + WIRE_TO_VHDL_NAME(driven_wire_to_handle, logic)

    # GLOBAL?
    elif (
        driven_wire_to_handle in logic.state_regs
        and not logic.state_regs[driven_wire_to_handle].is_volatile
    ):
        # Use write side as expected
        LHS = "REG_VAR_" + WIRE_TO_VHDL_NAME(driven_wire_to_handle, logic)

    # Volatile globals are are driven from last stage always
    elif (
        driven_wire_to_handle in logic.state_regs
        and logic.state_regs[driven_wire_to_handle].is_volatile
    ):
        raise Exception("Volatile state regs shouldnt auto render LHS!?")
        # LHS = GET_WRITE_PIPE_WIRE_VHDL(driven_wire_to_handle, logic, parser_state)
        # LHS = "-- Volatile final write delayed to last stage: " + LHS
    else:
        # Otherwise use regular wire connection
        LHS = GET_WRITE_PIPE_WIRE_VHDL(driven_wire_to_handle, logic, parser_state)

    return LHS


def CONST_VAL_STR_TO_VHDL(val_str, c_type, parser_state, wire_name=None, ast_node=None):
    is_negated = val_str.startswith("-")
    no_neg_val_str = val_str.strip("-")

    # Special null token = {0}
    if val_str == LOGIC.COMPOUND_NULL:
        # Use VHDL null expression
        return C_TYPE_STR_TO_VHDL_NULL_STR(c_type, parser_state)

    # Enums need conversion to u/int
    if LOGIC.C_TYPE_IS_ENUM(c_type, parser_state):
        if is_negated:
            print("TODO negated enums?")
            sys.exit(-1)
        enum_int_type = parser_state.enum_info_dict[c_type].int_c_type
        if LOGIC.C_TYPE_IS_INT_N(enum_int_type):
            return "signed(" + c_type + "_to_slv(" + val_str + "))"
        else:
            return "unsigned(" + c_type + "_to_slv(" + val_str + "))"

    # Chars
    if c_type == "char":
        if is_negated:
            print("TODO negated chars?")
            sys.exit(-1)
        val_str = val_str.strip("'")
        vhdl_char_str = "'" + val_str + "'"
        if val_str == "\\n":
            vhdl_char_str = "LF"
        # HAHA have fun filling this in dummy
        return "to_unsigned(character'pos(" + vhdl_char_str + "), 8)"

    # Strings
    if LOGIC.C_TYPE_IS_ARRAY(c_type):
        elem_t, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type)
        if (elem_t != "char" and elem_t != "uint8_t") or len(dims) != 1:
            # Unhandled
            print("Unhandled array const:", val_str, elem_t, dims)
            sys.exit(-1)
        elem_t = "char"
        size = dims[0]
        return "to_byte_array(" + C_CONST_STR_TO_VHDL_CONST_STR(val_str) + f", {size})"

    expected_c_type = c_type
    (
        value_num,
        unused_c_type_str,
    ) = C_TO_LOGIC.NON_ENUM_CONST_VALUE_STR_TO_VALUE_AND_C_TYPE(
        no_neg_val_str, None, is_negated, expected_c_type
    )
    # c_type_str is small gen'd type based on constant literal
    # c_type is what ever...user?...upper level intended and already knows - use that
    # if c_type_str != c_type:
    #  print("Oh no!",val_str, c_type_str, c_type, parser_state.existing_logic.c_ast_node.coord)
    #  sys.exit(-1)

    if LOGIC.C_TYPE_IS_UINT_N(c_type):
        width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type)
        # Hack hacky?
        # A VHDL integer is defined from range -2147483648 to +2147483647
        if value_num > 2147483647:
            # print("wire_name",wire_name)
            # print("c_type",c_type)
            # print("width",width)
            hex_str = str(hex(value_num)).replace("0x", "")
            need_resize = len(hex_str) * 4 != width
            hex_str = 'X"' + hex_str + '"'
            # print("hex_str",hex_str)
            # sys.exit(0)
            if need_resize:
                return (
                    "resize(unsigned'(" + hex_str + "), " + str(width) + ")"
                )  # Extra resize needed
            else:
                return "unsigned'(" + hex_str + ")"  # No extra resizing needed
        else:
            return "to_unsigned(" + str(value_num) + ", " + str(width) + ")"
    elif LOGIC.C_TYPE_IS_INT_N(c_type):
        width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type)
        if not -2147483648 <= value_num <= 2147483647:
            # numeric_std.to_signed takes a VHDL integer, even when its result
            # is wider. Emit the two's-complement bits for wide constants.
            bits = format(int(value_num) & ((1 << width) - 1), f"0{width}b")
            return f'signed\'("{bits}")'
        return "to_signed(" + str(value_num) + ", " + str(width) + ")"
    elif LOGIC.C_TYPE_IS_FLOAT_TYPE(c_type):
        e, m = LOGIC.C_FLOAT_E_M_TYPE_TO_E_M(c_type)
        f_str = str(value_num)
        # VHDL needs dot for float literal
        if "." not in f_str:
            # Scientific notation?
            if "e" in f_str.lower():
                f_str = "{:e}".format(value_num)
            else:
                f_str = "{:.1f}".format(value_num)
            # print("new f_str",f_str,"was",value_num)
        return "to_slv(to_float(" + f_str + ", " + str(e) + ", " + str(m) + "))"
    else:
        coord_str = ""
        if ast_node:
            coord_str = str(ast_node.coord)
        print(
            "Error: How to give const",
            val_str,
            "generated VHDL?",
            "When used for to type",
            c_type,
            "but looks like",
            unused_c_type_str,
            coord_str,
            wire_name,
        )
        sys.exit(-1)


def GET_WRITE_PIPE_WIRE_VHDL(wire_name, Logic, parser_state):
    # If a constant
    if LOGIC.WIRE_IS_CONSTANT(wire_name):
        # Use type to cast value string to type
        c_type = Logic.wire_to_c_type[wire_name]
        val_str = LOGIC.GET_VAL_STR_FROM_CONST_WIRE(wire_name, Logic, parser_state)
        return CONST_VAL_STR_TO_VHDL(val_str, c_type, parser_state, wire_name=wire_name)
    else:
        # print wire_name, "IS NOT CONSTANT"
        return "VAR_" + WIRE_TO_VHDL_NAME(wire_name, Logic)


def WIRE_TO_VHDL_NAME(wire_name, Logic=None):
    """Render a wire using the optional Logic/parser-state naming registry."""
    rv = (
        wire_name.replace(LOGIC.SUBMODULE_MARKER, "_")
        .replace("_*", "_STAR")
        .replace("[*]", "_STAR")
        .replace(".", "_")
        .replace("[", "_")
        .replace("]", "")
        .replace("-", "_")
    )
    return EMITTED_NAME(rv, Logic)


def GET_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
    submodule_latency_from_container_logic,
):
    if submodule_logic.is_vhdl_expr:
        return GET_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
        )
    elif submodule_logic.is_vhdl_func:
        return GET_VHDL_FUNC_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
        )
    elif submodule_logic.is_clock_crossing:
        return GET_CLOCK_CROSS_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
        )
    else:
        return GET_NORMAL_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
            submodule_latency_from_container_logic,
        )


def GET_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
):
    if submodule_logic.func_name.startswith(LOGIC.CONST_REF_RD_FUNC_NAME_PREFIX):
        return GET_CONST_REF_RD_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
        )
    else:
        print("VHDL EXPR connection text for", submodule_logic.func_name)
        sys.exit(-1)


def GET_CONST_REF_RD_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
):
    input_port_wire = (
        submodule_inst + LOGIC.SUBMODULE_MARKER + submodule_logic.inputs[0]
    )
    driver_of_input = logic.wire_driven_by[input_port_wire]
    output_port_wire = (
        submodule_inst + LOGIC.SUBMODULE_MARKER + submodule_logic.outputs[0]
    )

    # What is the simple expression to append?
    ref_toks = logic.ref_submodule_instance_to_ref_toks[submodule_inst]
    vhdl_ref_str = ""
    for ref_tok in ref_toks[1:]:  # Skip base var name
        if type(ref_tok) is int:
            vhdl_ref_str += "(" + str(ref_tok) + ")"
        elif type(ref_tok) is str:
            vhdl_ref_str += "." + ref_tok
        else:
            raise Exception(f"What const ref tok? {logic.c_ast_node.coord}")

    text = ""
    RHS = GET_RHS(
        driver_of_input, inst_name, logic, parser_state, TimingParamsLookupTable
    )
    TYPE_RESOLVED_RHS = TYPE_RESOLVE_ASSIGNMENT_RHS(
        RHS, logic, driver_of_input, input_port_wire, parser_state
    )
    text += (
        "     "
        + GET_LHS(output_port_wire, logic, parser_state)
        + " := "
        + TYPE_RESOLVED_RHS
        + vhdl_ref_str
        + ";\n"
    )

    return text


def VHDL_FUNC_INST_CAN_BE_EXPR(
    containing_func_logic, submodule_logic, submodule_inst, parser_state
):
    # But some const ref funcs can be replaced can also be VHDL expressions if the syntax feeling is right
    if not submodule_logic.func_name.startswith(
        LOGIC.CONST_REF_RD_FUNC_NAME_PREFIX
    ):
        return False
    # The feeling is not right if trying to dereference a NULL array constant
    has_null_array_inputs = False
    for input_name in submodule_logic.inputs:
        input_wire_name = submodule_inst + LOGIC.SUBMODULE_MARKER + input_name
        c_type = submodule_logic.wire_to_c_type[input_name]
        if LOGIC.C_TYPE_IS_ARRAY(c_type):
            const_driver = LOGIC.FIND_CONST_DRIVING_WIRE(
                input_wire_name, containing_func_logic
            )
            if const_driver is not None:
                const_val_str = LOGIC.GET_VAL_STR_FROM_CONST_WIRE(
                    const_driver, containing_func_logic, parser_state
                )
                if const_val_str == LOGIC.COMPOUND_NULL:
                    has_null_array_inputs = True
                    break
    if not has_null_array_inputs:
        # Needs just one input
        driven_ref_toks_list = (
            containing_func_logic.ref_submodule_instance_to_input_port_driven_ref_toks[
                submodule_inst
            ]
        )
        if len(driven_ref_toks_list) == 1:
            driven_ref_toks = driven_ref_toks_list[0]
            # Driving the base variable
            if len(driven_ref_toks) == 1:
                return True
    return False


def GET_VHDL_FUNC_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
):
    # VHDL func can be replaced with expression instead
    if VHDL_FUNC_INST_CAN_BE_EXPR(logic, submodule_logic, submodule_inst, parser_state):
        return GET_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
        )
    rv = "     "
    # FUNC INSTANCE
    out_wire = submodule_inst + LOGIC.SUBMODULE_MARKER + submodule_logic.outputs[0]
    rv += (
        GET_LHS(out_wire, logic, parser_state)
        + " := "
        + submodule_logic.func_name
        + "(\n"
    )
    for in_port in submodule_logic.inputs:
        in_wire = submodule_inst + LOGIC.SUBMODULE_MARKER + in_port
        driver_of_input = logic.wire_driven_by[in_wire]
        RHS = GET_RHS(
            driver_of_input, inst_name, logic, parser_state, TimingParamsLookupTable
        )
        TYPE_RESOLVED_RHS = TYPE_RESOLVE_ASSIGNMENT_RHS(
            RHS, logic, driver_of_input, in_wire, parser_state
        )
        rv += "     " + TYPE_RESOLVED_RHS + ",\n"
    # Remove last two chars
    rv = rv[0 : len(rv) - 2]
    rv += ");\n"

    return rv


def GET_CLOCK_CROSS_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
):
    # Use logic to write vhdl
    timing_params = TimingParamsLookupTable[inst_name]
    text = ""

    var_name = LOGIC.CLK_CROSS_FUNC_TO_VAR_NAME(submodule_logic.func_name)
    clk_cross_info = parser_state.clk_cross_var_info[var_name]

    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(submodule_logic, parser_state):
        text += "     -- Clock enable" + "\n"
        ce_port_wire = (
            submodule_inst + LOGIC.SUBMODULE_MARKER + LOGIC.CLOCK_ENABLE_NAME
        )
        text += (
            "     module_to_global."
            + submodule_logic.func_name
            + "_"
            + LOGIC.CLOCK_ENABLE_NAME
            + " <= "
            + GET_WRITE_PIPE_WIRE_VHDL(ce_port_wire, logic, parser_state)
            + ";\n"
        )

    if len(submodule_logic.inputs) > 0:
        text += "     -- Inputs" + "\n"
    for input_port in submodule_logic.inputs:
        input_port_wire = submodule_inst + LOGIC.SUBMODULE_MARKER + input_port
        text += (
            "     module_to_global."
            + submodule_logic.func_name
            + "_"
            + input_port
            + " <= "
            + GET_WRITE_PIPE_WIRE_VHDL(input_port_wire, logic, parser_state)
            + ";\n"
        )

    if len(submodule_logic.outputs) > 0:
        text += "     -- Outputs" + "\n"
    for output_port in submodule_logic.outputs:
        output_port_wire = submodule_inst + LOGIC.SUBMODULE_MARKER + output_port
        text += (
            "     "
            + GET_WRITE_PIPE_WIRE_VHDL(output_port_wire, logic, parser_state)
            + " := global_to_module."
            + submodule_logic.func_name
            + "_"
            + output_port
            + ";\n"
        )

    return text


def GET_NORMAL_ENTITY_CONNECTION_TEXT(
    submodule_logic,
    submodule_inst,
    inst_name,
    logic,
    TimingParamsLookupTable,
    parser_state,
    submodule_latency_from_container_logic,
):
    # Use logic to write vhdl
    timing_params = TimingParamsLookupTable[inst_name]
    text = ""

    # Maybe drive clock enable
    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(submodule_logic, parser_state):
        text += "     -- Clock enable" + "\n"
        ce_port_wire = (
            submodule_inst + LOGIC.SUBMODULE_MARKER + LOGIC.CLOCK_ENABLE_NAME
        )
        text += (
            "     "
            + WIRE_TO_VHDL_NAME(ce_port_wire, logic)
            + " <= "
            + GET_WRITE_PIPE_WIRE_VHDL(ce_port_wire, logic, parser_state)
            + ";\n"
        )

    # Drive input ports
    text += "     -- Inputs" + "\n"
    for input_port in submodule_logic.inputs:
        input_port_wire = submodule_inst + LOGIC.SUBMODULE_MARKER + input_port
        text += (
            "     "
            + WIRE_TO_VHDL_NAME(input_port_wire, logic)
            + " <= "
            + GET_WRITE_PIPE_WIRE_VHDL(input_port_wire, logic, parser_state)
            + ";\n"
        )

    # Only do output connection now if zero clk
    if submodule_latency_from_container_logic == 0:
        text += "     -- Outputs" + "\n"
        for output_port in submodule_logic.outputs:
            output_port_wire = (
                submodule_inst + LOGIC.SUBMODULE_MARKER + output_port
            )
            text += (
                "     "
                + GET_WRITE_PIPE_WIRE_VHDL(output_port_wire, logic, parser_state)
                + " := "
                + WIRE_TO_VHDL_NAME(output_port_wire, logic)
                + ";\n"
            )

    return text


def GET_TOP_ENTITY_NAME(
    parser_state, multimain_timing_params, inst_name=None, is_final_top=False
):
    if inst_name:
        Logic = parser_state.LogicInstLookupTable[inst_name]
        top_entity_name = (
            GET_ENTITY_NAME(
                inst_name,
                Logic,
                multimain_timing_params.TimingParamsLookupTable,
                parser_state,
            )
            + "_top"
        )
    else:
        if is_final_top:
            top_entity_name = SYN.TOP_LEVEL_MODULE
        else:
            # Hash for multi main is just hash of main pipes
            hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)
            # Entity and file name
            top_entity_name = SYN.TOP_LEVEL_MODULE + hash_ext

    return EMITTED_NAME(top_entity_name, parser_state)


# FUCK? Really need to pull latency calculation out of pipeline map and file names and wtf help
def GET_ENTITY_NAME(inst_name, Logic, TimingParamsLookupTable, parser_state):
    # Sanity check?
    if Logic.is_vhdl_func or Logic.is_vhdl_expr:
        print("Why entity for vhdl func?")
        print(0 / 0)
        sys.exit(-1)

    timing_params = TimingParamsLookupTable[inst_name]
    latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
    if latency < 0:
        raise Exception(f"Bad latency? {inst_name}")
    return EMITTED_NAME(
        Logic.func_name
        + "_"
        + str(latency)
        + "CLK"
        + timing_params.GET_HASH_EXT(TimingParamsLookupTable, parser_state),
        parser_state,
    )


def C_ARRAY_TYPE_STR_TO_VHDL_TYPE_STR(c_array_type_str):
    # Just replace brackets with _
    # And add array
    c_array_type_str = c_array_type_str.replace("]", "")
    vhdl_type = c_array_type_str.replace("[", "_")
    # Like fuck it for now, dont think about it
    return vhdl_type


def C_TYPE_STR_TO_VHDL_TYPE_STR(c_type_str, parser_state):
    # Check for int types
    if LOGIC.C_TYPE_IS_INT_N(c_type_str):
        # Get bit width
        width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type_str)
        return "signed(" + str(width - 1) + " downto 0)"
    elif LOGIC.C_TYPE_IS_UINT_N(c_type_str):
        # Get bit width
        width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type_str)
        return "unsigned(" + str(width - 1) + " downto 0)"
    elif c_type_str == LOGIC.BOOL_C_TYPE:
        return "unsigned(0 downto 0)"
    elif LOGIC.C_TYPE_IS_FLOAT_TYPE(c_type_str):
        e, m = LOGIC.C_FLOAT_E_M_TYPE_TO_E_M(c_type_str)
        return "std_logic_vector(" + str((1 + e + m) - 1) + " downto 0)"
    elif LOGIC.C_TYPE_IS_STRUCT(c_type_str, parser_state):
        # Use same type from C
        return c_type_str
    elif LOGIC.C_TYPE_IS_ENUM(c_type_str, parser_state):
        # Manually use integer encoding type for enum
        enum_info = parser_state.enum_info_dict[c_type_str]
        return C_TYPE_STR_TO_VHDL_TYPE_STR(enum_info.int_c_type, parser_state)
    elif LOGIC.C_TYPE_IS_ARRAY(c_type_str):
        return C_ARRAY_TYPE_STR_TO_VHDL_TYPE_STR(c_type_str)
    else:
        print("Unknown VHDL type for C type: '" + c_type_str + "'")
        # print 0/0
        sys.exit(-1)


def C_TYPE_STR_TO_VHDL_SLV_LEN_STR(c_type_str, parser_state):
    width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type_str, allow_fail=True)
    if width is not None:
        return str(width)
    if LOGIC.C_TYPE_IS_STRUCT(c_type_str, parser_state):
        return c_type_str + "_SLV_LEN"
    elif LOGIC.C_TYPE_IS_ARRAY(c_type_str):
        vhdl_type = C_TYPE_STR_TO_VHDL_TYPE_STR(c_type_str, parser_state)
        return vhdl_type + "_SLV_LEN"
    else:
        print("Unknown VHDL slv len str for C type: '" + c_type_str + "'")
        sys.exit(-1)


# Oh boy lets recurse a bunch because otherwise is calculated in vhdl compile time fuck lazy past me
# Past me is like not so bad...
#   God? - The Dodos
def C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(c_type_str, parser_state):
    width = LOGIC.GET_WIDTH_FROM_C_TYPE_STR(parser_state, c_type_str, allow_fail=True)
    if width is not None:
        return width
    if LOGIC.C_TYPE_IS_STRUCT(c_type_str, parser_state):
        width = 0
        field_type_dict = parser_state.struct_to_field_type_dict[c_type_str]
        for field in field_type_dict:
            field_c_type = field_type_dict[field]
            field_width = C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(field_c_type, parser_state)
            width = width + field_width
        return width
    elif LOGIC.C_TYPE_IS_ARRAY(c_type_str):
        elem_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type_str)
        elem_slv_width = C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(elem_type, parser_state)
        width = elem_slv_width
        for dim in dims:
            width = width * dim
        return width
    else:
        print("Unknown VHDL slv len value for C type: '" + c_type_str + "'")
        sys.exit(-1)


def C_TYPE_STR_TO_VHDL_NULL_STR(c_type_str, parser_state):
    # Check for int types
    if LOGIC.C_TYPE_IS_INT_N(c_type_str):
        width = LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(c_type_str)
        return f"to_signed(0, {width})"
    elif LOGIC.C_TYPE_IS_UINT_N(c_type_str):
        width = LOGIC.GET_WIDTH_FROM_C_N_BITS_INT_TYPE_STR(c_type_str)
        return f"to_unsigned(0, {width})"
    elif LOGIC.C_TYPE_IS_FLOAT_TYPE(c_type_str):
        e, m = LOGIC.C_FLOAT_E_M_TYPE_TO_E_M(c_type_str)
        width = 1 + e + m
        return f"std_logic_vector(to_unsigned(0, {width}))"
    elif LOGIC.C_TYPE_IS_STRUCT(c_type_str, parser_state):
        # Use same type from C
        return c_type_str + "_NULL"
    elif LOGIC.C_TYPE_IS_ENUM(c_type_str, parser_state):
        # Preserve the first declared encoding without calling a package-body
        # function from a package-declaration constant (VHDL elaboration order).
        enum_info = parser_state.enum_info_dict[c_type_str]
        first_value = next(iter(enum_info.id_to_int_val.values()))
        return CONST_VAL_STR_TO_VHDL(
            str(first_value), enum_info.int_c_type, parser_state
        )
    elif LOGIC.C_TYPE_IS_ARRAY(c_type_str):
        elem_type, dims = LOGIC.C_ARRAY_TYPE_TO_ELEM_TYPE_AND_DIMS(c_type_str)
        text = ""
        for dim in dims:
            text += "(others => "
        # Null type
        elem_null = C_TYPE_STR_TO_VHDL_NULL_STR(elem_type, parser_state)
        text += elem_null
        # Close parens
        for dim in dims:
            text += ")"
        return text
    else:
        print("Unknown VHDL null str for C type: '" + c_type_str + "'")
        print(0 / 0)
        sys.exit(-1)


# ─────────────────────────────────────────────
# Pipelined VHDL architecture text: stage records and signals, the combinational
# stage process, stage-to-stage and IO registers, and submodule instances placed
# at their stage. Rendered from the decisions AUTO_PIPELINE.py makes (TimingParams,
# GET_PIPELINE_MAP, PiplineHDLParams register lifetimes, aligned global wires).
# ─────────────────────────────────────────────


def GLOBAL_IO_REG_NAME(wire, Logic):
    # Prefixed so a global can never collide with an argument of the same name
    return "global_" + WIRE_TO_VHDL_NAME(wire, Logic)


def IO_REG_BANKS(timing_params, Logic, parser_state, pipeline_hdl_params):
    """(input bank exists, output bank exists): a bank exists only when the sweep
    placed it and it holds something (args/clock enable/aligned global reads, or
    return/aligned global writes). One definition for declarations and logic."""
    import AUTO_PIPELINE

    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state)
    has_in = timing_params._has_input_regs and (
        len(Logic.inputs) > 0
        or needs_clk_en
        or len(AUTO_PIPELINE.ALIGNED_GLOBAL_READS(Logic, pipeline_hdl_params)) > 0
    )
    has_out = timing_params._has_output_regs and (
        len(Logic.outputs) > 0 or len(AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(Logic, parser_state)) > 0
    )
    return has_in, has_out


def GET_PIPELINE_ARCH_DECL_TEXT(
    inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
):
    import AUTO_MULTI_CYCLE
    import AUTO_PIPELINE

    timing_params = TimingParamsLookupTable[inst_name]
    total_latency = timing_params.GET_TOTAL_LATENCY(
        parser_state, TimingParamsLookupTable
    )
    pipeline_latency = timing_params.GET_PIPELINE_LOGIC_ADDED_LATENCY(
        parser_state, TimingParamsLookupTable
    )
    needs_clk = LOGIC_NEEDS_CLOCK(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state)
    needs_regs = LOGIC_NEEDS_REGS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    is_raw_hdl = LOGIC.LOGIC_IS_RAW_HDL(Logic, parser_state)
    needs_manual_regs = LOGIC_NEEDS_MANUAL_REGS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )

    rv = ""
    # Stuff originally in package
    rv += "-- Types and such\n"
    rv += "-- Declarations\n"
    rv += "attribute mark_debug : string;\n"
    mcp_endpoint_regs = AUTO_MULTI_CYCLE.MCP_ENDPOINT_REGS(Logic)
    if mcp_endpoint_regs:
        rv += "attribute dont_touch : string;\n"

    # Declare latency for just the pipeline portion of logic, not io regs
    rv += (
        "constant ADDED_PIPELINE_LATENCY : integer := " + str(pipeline_latency) + ";\n"
    )

    # TODO built in raw vhdl still uses write pipe stuff

    # Raw HDL functions are done differently
    # Raw vhdl still uses write pipe
    wrote_variables_t = False
    wrote_variables_NULL = False
    raw_hdl_wires_decl_text = ""  # the fields of raw_hdl_variables_t
    if is_raw_hdl:
        # Type for wires/variables
        varables_t_pre = ""
        varables_t_pre += "\n"
        varables_t_pre += "-- One struct to represent this modules variables\n"
        varables_t_pre += "type raw_hdl_variables_t is record\n"
        varables_t_pre += " -- All of the wires in function\n"
        text = RAW_VHDL.GET_RAW_HDL_WIRES_DECL_TEXT(
            inst_name, Logic, parser_state, timing_params
        )
        if text != "":
            rv += varables_t_pre
            rv += text
            rv += "end record;\n"
            wrote_variables_t = True
            raw_hdl_wires_decl_text = text
        rv += """
-- Type for this modules register pipeline
type raw_hdl_register_pipeline_t is array(0 to ADDED_PIPELINE_LATENCY) of raw_hdl_variables_t;
  """
    else:
        # For each stage make reg and comb signal as needed
        rv += "-- All of the wires/regs in function\n"
        for stage in range(0, pipeline_latency):
            rv += f"-- Stage {stage}\n"
            for prefix in ["REG", "COMB"]:
                for wire_name in pipeline_hdl_params.wires_to_decl:
                    (
                        start_stage,
                        end_stage,
                    ) = pipeline_hdl_params.wire_to_reg_stage_start_end[wire_name]
                    if start_stage is None or end_stage is None:
                        continue
                    if stage in range(start_stage, end_stage + 1):
                        # print("wire_name", wire_name)
                        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                            wire_name, Logic, parser_state
                        )
                        # print "wire_name",wire_name
                        write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, Logic)
                        sig_name = (
                            prefix
                            + "_"
                            + "STAGE"
                            + str(stage)
                            + "_"
                            + write_pipe_wire_var_vhdl
                        )
                        rv += "signal " + sig_name + " : " + vhdl_type_str + ";\n"
                        # Mark debug?
                        local_mark_debug = False
                        if wire_name in Logic.debug_names:
                            local_mark_debug = True
                        if wire_name in Logic.alias_to_orig_var_name:
                            orig_var_name = Logic.alias_to_orig_var_name[wire_name]
                            if orig_var_name in Logic.debug_names:
                                local_mark_debug = True
                        global_mark_debug = (
                            Logic.func_name in parser_state.func_marked_debug
                        )
                        if (local_mark_debug or global_mark_debug) and prefix == "REG":
                            rv += (
                                """attribute mark_debug of """
                                + sig_name
                                + """ : signal is "true";\n"""
                            )
    # Input registers
    if timing_params._has_input_regs:
        in_regs_rec = ""
        for input_port in Logic.inputs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_port, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(input_port, Logic)
            in_regs_rec += " " + vhdl_name + " : " + vhdl_type_str + ";\n"
        if needs_clk_en:
            in_regs_rec += (
                " " + LOGIC.CLOCK_ENABLE_NAME + " : unsigned(0 downto 0);\n"
            )
        # Aligned global reads are sampled with the args
        for global_wire in AUTO_PIPELINE.ALIGNED_GLOBAL_READS(Logic, pipeline_hdl_params):
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(global_wire, Logic, parser_state)
            in_regs_rec += (
                " " + GLOBAL_IO_REG_NAME(global_wire, Logic) + " : " + vhdl_type_str + ";\n"
            )
        if in_regs_rec != "":
            rv += """
-- Type holding all input registers
type input_registers_t is record\n"""
            rv += in_regs_rec
            rv += "end record;\n"

    # Output registers
    if timing_params._has_output_regs:
        out_regs_rec = ""
        for output_port in Logic.outputs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(output_port, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(output_port, Logic)
            out_regs_rec += " " + vhdl_name + " : " + vhdl_type_str + ";\n"
        # Aligned global writes are published with the return
        for global_wire in AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(Logic, parser_state):
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(global_wire, Logic, parser_state)
            out_regs_rec += (
                " " + GLOBAL_IO_REG_NAME(global_wire, Logic) + " : " + vhdl_type_str + ";\n"
            )
        if out_regs_rec != "":
            rv += """
-- Type holding all output registers
type output_registers_t is record\n"""
            rv += out_regs_rec
            rv += "end record;\n"

    # State registers
    if len(Logic.state_regs) > 0:
        rv += """
-- All user state registers\n"""
        for state_reg in Logic.state_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += (
                "signal "
                + vhdl_name
                + " : "
                + vhdl_type_str
                + " := "
                + STATE_REG_TO_VHDL_INIT_STR(state_reg, Logic, parser_state)
                + ";\n"
            )
            if state_reg in mcp_endpoint_regs:
                rv += f'attribute dont_touch of {vhdl_name} : signal is "true";\n'
            # Mark debug?
            local_mark_debug = state_reg in Logic.debug_names
            global_mark_debug = Logic.func_name in parser_state.func_marked_debug
            if local_mark_debug or global_mark_debug:
                rv += (
                    """attribute mark_debug of """
                    + vhdl_name
                    + """ : signal is "true";\n"""
                )
        for state_reg in Logic.state_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += "signal " + "REG_COMB_" + vhdl_name + " : " + vhdl_type_str + ";\n"
        rv += "\n"

    # Feedback wires
    if len(Logic.feedback_vars) > 0:
        rv += """
-- Type holding all locally declared (feedback) wires of the func 
type feedback_vars_t is record"""
        rv += """
  -- Feedback vars\n"""
        for feedback_var in Logic.feedback_vars:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(feedback_var, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(feedback_var, Logic)
            rv += " " + vhdl_name + " : " + vhdl_type_str + ";\n"
        rv += "end record;\n"

    has_in_regs, has_out_regs = IO_REG_BANKS(
        timing_params, Logic, parser_state, pipeline_hdl_params
    )
    has_io_regs = has_in_regs or has_out_regs
    if has_io_regs:
        record_text = ""
        # Input regs
        if has_in_regs:
            record_text += """
    input_regs : input_registers_t;"""
        # Output regs
        if has_out_regs:
            record_text += """
    output_regs : output_registers_t;"""
        if record_text != "":
            rv += """ 
  -- Type holding all IO regs (not part of body slicing)
  type io_registers_t is record"""
            rv += record_text
            # End
            rv += """ 
  end record;
  """

    # ALL MANUAL REGISTERS
    if needs_manual_regs:
        record_text = ""
        # Self regs
        if wrote_variables_t and is_raw_hdl:
            record_text += """
    raw_hdl_pipeline : raw_hdl_register_pipeline_t;"""
        if record_text != "":
            rv += """ 
  -- Type holding all manually (not auto generated in pipelining) registers for this function
  --  RAW HDL pipeline, user state regs
  type manual_registers_t is record"""
            rv += record_text
            # End
            rv += """ 
  end record;
  """

    # Func for nulling out IO regs
    if has_io_regs:
        func_text = ""
        # Input regs
        if timing_params._has_input_regs:
            for input_port in Logic.inputs:
                func_text += (
                    " rv.input_regs."
                    + WIRE_TO_VHDL_NAME(input_port, Logic)
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(input_port, Logic, parser_state)
                    + ";\n"
                )
            # Clock enable
            if needs_clk_en:
                func_text += (
                    " rv.input_regs."
                    + LOGIC.CLOCK_ENABLE_NAME
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(
                        LOGIC.CLOCK_ENABLE_NAME, Logic, parser_state
                    )
                    + ";\n"
                )
            for global_wire in AUTO_PIPELINE.ALIGNED_GLOBAL_READS(Logic, pipeline_hdl_params):
                func_text += (
                    " rv.input_regs."
                    + GLOBAL_IO_REG_NAME(global_wire, Logic)
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(global_wire, Logic, parser_state)
                    + ";\n"
                )

        # Output regs
        if timing_params._has_output_regs:
            for output_port in Logic.outputs:
                func_text += (
                    " rv.output_regs."
                    + WIRE_TO_VHDL_NAME(output_port, Logic)
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(output_port, Logic, parser_state)
                    + ";\n"
                )
            for global_wire in AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(Logic, parser_state):
                func_text += (
                    " rv.output_regs."
                    + GLOBAL_IO_REG_NAME(global_wire, Logic)
                    + " := "
                    + WIRE_TO_VHDL_NULL_STR(global_wire, Logic, parser_state)
                    + ";\n"
                )
        # Function to null out IO regs
        rv += "\n-- Function to null out IO regs \n"
        rv += "function io_registers_NULL return io_registers_t is\n"
        rv += """ variable rv : io_registers_t;
  begin
"""
        rv += func_text
        rv += """
  return rv;
end function;\n
"""
    # Special resolved to be input reg or not internal clock enable
    if needs_clk_en:
        rv += "-- Resolved maybe from input reg clock enable\n"
        rv += "signal clk_en_internal : std_logic;\n"

    if has_io_regs:
        rv += """-- IO regs and signals for this function\n"""
        # Comb signal
        rv += "signal " + "io_registers : io_registers_t;\n"
        # Regs nulled out
        rv += "signal " + "io_registers_r : io_registers_t := io_registers_NULL;\n"
        # Mark debug?
        if Logic.func_name in parser_state.func_marked_debug:
            rv += """attribute mark_debug of io_registers_r : signal is "true";\n"""
        rv += "\n"

    # Func for nulling out manual regs
    if needs_manual_regs:
        func_text = ""
        # Raw hdl regs
        if wrote_variables_NULL and is_raw_hdl:
            func_text += "-- Not nulling raw hdl\n"
        # Function to null out manual regs
        rv += "\n-- Function to null out manual regs \n"
        rv += "function manual_registers_NULL return manual_registers_t is\n"
        rv += """ variable rv : manual_registers_t;
  begin
"""
        rv += func_text
        rv += """
  return rv;
end function;\n
"""
        if (
            wrote_variables_t
            and GET_INST_RESET_POLICY(inst_name, parser_state) == "all"
            and LOGIC_NEEDS_RESET(inst_name, Logic, parser_state, TimingParamsLookupTable)
        ):
            rv += GET_MANUAL_REGISTERS_RESET_FUNC_TEXT(
                raw_hdl_wires_decl_text, Logic, parser_state
            )

    if needs_manual_regs:
        rv += """-- Manual (not auto pipeline) registers and signals for this function\n"""
        # Comb signal of main regs
        rv += "signal " + "manual_registers : manual_registers_t;\n"
        # Main regs nulled out
        rv += (
            "signal "
            + "manual_registers_r : manual_registers_t := manual_registers_NULL;\n"
        )
        # Mark debug?
        if Logic.func_name in parser_state.func_marked_debug:
            rv += """attribute mark_debug of manual_registers_r : signal is "true";\n"""
        rv += "\n"

    if len(Logic.feedback_vars) > 0:
        rv += """-- Feedback vars in the func\n"""
        rv += "signal " + "feedback_vars : feedback_vars_t;\n"

    # Signals for submodule ports
    if len(Logic.submodule_instances) > 0:
        rv += """-- Each function instance gets signals\n"""
    for inst in Logic.submodule_instances:
        instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
        submodule_logic_name = Logic.submodule_instances[inst]
        submodule_logic = parser_state.LogicInstLookupTable[instance_name]
        submodule_logic_needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(
            submodule_logic, parser_state
        )

        # Skip VHDL
        if submodule_logic.is_vhdl_func or submodule_logic.is_vhdl_expr:
            continue
        # Skip clock cross
        if submodule_logic.is_clock_crossing:
            continue

        rv += "-- " + inst + "\n"
        # Clock enable
        if submodule_logic_needs_clk_en:
            ce_wire = inst + LOGIC.SUBMODULE_MARKER + LOGIC.CLOCK_ENABLE_NAME
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(ce_wire, Logic, parser_state)
            rv += (
                "signal "
                + WIRE_TO_VHDL_NAME(ce_wire, Logic)
                + " : "
                + vhdl_type_str
                + ";\n"
            )
        # Inputs
        for in_port in submodule_logic.inputs:
            in_wire = inst + LOGIC.SUBMODULE_MARKER + in_port
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(in_wire, Logic, parser_state)
            rv += (
                "signal "
                + WIRE_TO_VHDL_NAME(in_wire, Logic)
                + " : "
                + vhdl_type_str
                + ";\n"
            )
        # Outputs
        for out_port in submodule_logic.outputs:
            out_wire = inst + LOGIC.SUBMODULE_MARKER + out_port
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(out_wire, Logic, parser_state)
            rv += (
                "signal "
                + WIRE_TO_VHDL_NAME(out_wire, Logic)
                + " : "
                + vhdl_type_str
                + ";\n"
            )
        rv += "\n"

    # Certain submodules are always 0 delay "IS_VHDL_FUNC"
    rv += GET_VHDL_FUNC_SUBMODULE_DECLS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )

    rv += "\n"

    return rv


# TODO raw vhdl parts of this are a mess
# Hey Ya! - OutKast
def GET_PIPELINE_LOGIC_COMB_PROCESS_TEXT(
    inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
):
    import AUTO_PIPELINE

    # Comb Logic pipeline
    timing_params = TimingParamsLookupTable[inst_name]
    total_latency = timing_params.GET_TOTAL_LATENCY(
        parser_state, TimingParamsLookupTable
    )
    pipeline_latency = timing_params.GET_PIPELINE_LOGIC_ADDED_LATENCY(
        parser_state, TimingParamsLookupTable
    )
    needs_clk = LOGIC_NEEDS_CLOCK(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state)
    needs_regs = LOGIC_NEEDS_REGS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    is_raw_hdl = LOGIC.LOGIC_IS_RAW_HDL(Logic, parser_state)
    needs_manual_regs = LOGIC_NEEDS_MANUAL_REGS(
        inst_name, Logic, parser_state, TimingParamsLookupTable
    )
    needs_global_to_module = LOGIC.LOGIC_NEEDS_GLOBAL_TO_MODULE(
        Logic, parser_state
    )  # , TimingParamsLookupTable)
    # needs_module_to_global = LOGIC_NEEDS_MODULE_TO_GLOBAL(Logic, parser_state)#, TimingParamsLookupTable)
    has_in_regs, has_out_regs = IO_REG_BANKS(
        timing_params, Logic, parser_state, pipeline_hdl_params
    )
    has_io_regs = has_in_regs or has_out_regs
    aligned_global_reads = AUTO_PIPELINE.ALIGNED_GLOBAL_READS(Logic, pipeline_hdl_params)
    aligned_global_writes = AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(Logic, parser_state)
    rv = ""
    rv += "\n"

    # Resolve what clock enable to use for user logic
    # the clock enable port, of input delayed reg version
    if needs_clk_en:
        rv += "-- Resolve what clock enable to use for user logic\n"
        if timing_params._has_input_regs:
            rv += (
                "clk_en_internal <= io_registers_r.input_regs."
                + LOGIC.CLOCK_ENABLE_NAME
                + "(0);\n"
            )
        else:
            rv += "clk_en_internal <= " + LOGIC.CLOCK_ENABLE_NAME + "(0);\n"

    rv += "-- Combinatorial process for pipeline stages\n"
    rv += "process "
    process_sens_list = ""
    if needs_clk_en:
        process_sens_list += "CLOCK_ENABLE,\n"
        process_sens_list += "clk_en_internal,\n"
    if len(Logic.inputs) > 0:
        process_sens_list += " -- Inputs\n"
        for input_wire in Logic.inputs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(input_wire, Logic, parser_state)
            process_sens_list += " " + WIRE_TO_VHDL_NAME(input_wire, Logic) + ",\n"
    if len(Logic.feedback_vars) > 0:
        process_sens_list += " -- Feedback vars\n"
        process_sens_list += " " + "feedback_vars,\n"
    if needs_regs:
        process_sens_list += " -- Registers\n"
        # User state registers
        for state_reg in Logic.state_regs:
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            process_sens_list += " " + vhdl_name + ",\n"
        # Auto gen pipeline regs?
        if not is_raw_hdl:
            for stage in range(0, pipeline_latency):
                process_sens_list += f" -- Stage {stage}\n"
                for wire_name in pipeline_hdl_params.wires_to_decl:
                    (
                        start_stage,
                        end_stage,
                    ) = pipeline_hdl_params.wire_to_reg_stage_start_end[wire_name]
                    if start_stage is None or end_stage is None:
                        continue
                    if stage in range(start_stage, end_stage + 1):
                        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                            wire_name, Logic, parser_state
                        )
                        write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, Logic)
                        process_sens_list += (
                            " "
                            + "REG_STAGE"
                            + str(stage)
                            + "_"
                            + write_pipe_wire_var_vhdl
                            + ",\n"
                        )
        if has_io_regs:
            process_sens_list += " " + "io_registers_r,\n"
        if needs_manual_regs:
            process_sens_list += " " + "manual_registers_r,\n"
    if needs_global_to_module:
        process_sens_list += " -- Clock cross input\n"
        process_sens_list += " " + "global_to_module,\n"
    submodule_text = ""
    has_submodules_to_print = False
    if len(Logic.submodule_instances) > 0:
        submodule_text += " -- All submodule outputs\n"
        # All submodules
        for inst in Logic.submodule_instances:
            instance_name = inst_name + LOGIC.SUBMODULE_MARKER + inst
            submodule_logic_name = Logic.submodule_instances[inst]
            submodule_logic = parser_state.FuncLogicLookupTable[submodule_logic_name]

            # Skip vhdl
            if submodule_logic.is_vhdl_func or submodule_logic.is_vhdl_expr:
                continue
            # Skip clock cross
            if submodule_logic.is_clock_crossing:
                continue

            new_inst_name = LOGIC.LEAF_NAME(instance_name, do_submodule_split=True)
            if len(submodule_logic.outputs) > 0:
                has_submodules_to_print = True
                # submodule_text += " -- " + new_inst_name + "\n"
                # Outputs
                for out_port in submodule_logic.outputs:
                    out_wire = inst + LOGIC.SUBMODULE_MARKER + out_port
                    submodule_text += " " + WIRE_TO_VHDL_NAME(out_wire, Logic) + ",\n"

    if has_submodules_to_print:
        process_sens_list += submodule_text

    if process_sens_list != "":
        rv += "(\n"
        # Remove last two chars
        process_sens_list = process_sens_list[0 : len(process_sens_list) - 2]
        rv += process_sens_list
        rv += ")\n"
    else:
        # Some tools assume wait is needed if empty sens list
        # Use all in sens list if nothing else
        # GHDL->Yosys needs?
        # if (SIM.SIM_TOOL == VERILATOR) or (SIM.SIM_TOOL == CXXRTL):
        rv += "(all)\n"

    rv += "is \n"

    # Variables for between pipeline stages
    # Raw vhdl still uses write pipe
    if is_raw_hdl:
        # READ PIPE
        rv += " -- Read and write variables to do register transfers per clock\n"
        rv += " -- from the previous to next stage\n"
        rv += " " + "variable read_pipe : raw_hdl_variables_t;\n"
        rv += " " + "variable write_pipe : raw_hdl_variables_t;\n"
        # Self regs
        rv += """
 -- This modules self pipeline registers read once per clock
 variable read_raw_hdl_pipeline_regs : raw_hdl_register_pipeline_t;
 variable write_raw_hdl_pipeline_regs : raw_hdl_register_pipeline_t;
  """
    else:
        if len(pipeline_hdl_params.wires_to_decl) > 0:
            rv += " " + "-- All of the wires in function\n"
            for wire_name in pipeline_hdl_params.wires_to_decl:
                vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(wire_name, Logic, parser_state)
                write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, Logic)
                rv += (
                    " "
                    + "variable VAR_"
                    + write_pipe_wire_var_vhdl
                    + " : "
                    + vhdl_type_str
                    + ";\n"
                )

    # State regs
    if len(Logic.state_regs) > 0:
        rv += " " + "-- State registers comb logic variables\n"
        for state_reg in Logic.state_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += "variable REG_VAR_" + vhdl_name + " : " + vhdl_type_str + ";\n"

    # BEGIN BEGIN BEGIN
    rv += "begin\n"

    # Input regs
    if timing_params._has_input_regs:
        rv += " -- Input regs\n"
        for input_port in Logic.inputs:
            rv += (
                """ io_registers.input_regs."""
                + WIRE_TO_VHDL_NAME(input_port, Logic)
                + """ <= """
                + WIRE_TO_VHDL_NAME(input_port, Logic)
                + """;\n"""
            )
        if needs_clk_en:
            rv += (
                """ io_registers.input_regs."""
                + LOGIC.CLOCK_ENABLE_NAME
                + """ <= """
                + LOGIC.CLOCK_ENABLE_NAME
                + """;\n"""
            )
        for global_wire in aligned_global_reads:
            rv += (
                """ io_registers.input_regs."""
                + GLOBAL_IO_REG_NAME(global_wire, Logic)
                + """ <= global_to_module."""
                + WIRE_TO_VHDL_NAME(global_wire, Logic)
                + """;\n"""
            )

    if is_raw_hdl and needs_regs:
        # Raw hdl regs
        rv += """
 -- Raw hdl REGS
 -- Default read raw hdl regs once per clock
 read_raw_hdl_pipeline_regs := manual_registers_r.raw_hdl_pipeline;
 -- Default write contents of raw hdl regs
 write_raw_hdl_pipeline_regs := read_raw_hdl_pipeline_regs;
  """

    # Globals
    if len(Logic.state_regs) > 0:
        rv += """
  -- STATE REGS
  -- Default read regs into vars\n"""
        for state_reg in Logic.state_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += "  REG_VAR_" + vhdl_name + " := " + vhdl_name + ";\n"

    # Is there a pseudo stage of constant prop?
    if pipeline_hdl_params.pipeline_map.const_network_stage_info is not None:
        const_stage_info = pipeline_hdl_params.pipeline_map.const_network_stage_info
        rv += " " + "-- Constants and things derived from constants alone\n"
        # Write the text for each submodule level ~logic level in this stage
        for submodule_level_info in const_stage_info.submodule_level_infos:
            rv += GET_SUBMODULE_LEVEL_TEXT(
                inst_name,
                Logic,
                parser_state,
                TimingParamsLookupTable,
                submodule_level_info,
                pipeline_hdl_params,
            )

    # Is there a pseudo stage of non vol read only global prop?
    if pipeline_hdl_params.pipeline_map.read_only_global_network_stage_info is not None:
        nonvol_ro_stage_info = (
            pipeline_hdl_params.pipeline_map.read_only_global_network_stage_info
        )
        rv += " " + "-- Reads from global variables\n"
        # Read each global into VAR_ variable
        for ro_var in Logic.read_only_global_wires:
            # Trimming can leave no variable for an unused read (ex. readback)
            if (
                not is_raw_hdl
                and ro_var not in pipeline_hdl_params.wire_to_reg_stage_start_end
            ):
                continue
            # Aligned reads sampled with the args go through the input regs too
            if has_in_regs and ro_var in aligned_global_reads:
                source = "io_registers_r.input_regs." + GLOBAL_IO_REG_NAME(ro_var, Logic)
            else:
                source = "global_to_module." + WIRE_TO_VHDL_NAME(ro_var, Logic)
            rv += (
                "     "
                + "VAR_"
                + WIRE_TO_VHDL_NAME(ro_var, Logic)
                + " := "
                + source
                + ";\n"
            )
        # Write the text for each submodule level ~logic level in this stage
        for submodule_level_info in nonvol_ro_stage_info.submodule_level_infos:
            rv += GET_SUBMODULE_LEVEL_TEXT(
                inst_name,
                Logic,
                parser_state,
                TimingParamsLookupTable,
                submodule_level_info,
                pipeline_hdl_params,
            )

    # The stages of pipeline
    rv += "\n"
    rv += " -- Loop to construct simultaneous register transfers for each of the pipeline stages\n"
    rv += " -- LATENCY=0 is combinational Logic\n"
    rv += " " + "for STAGE in 0 to ADDED_PIPELINE_LATENCY loop\n"

    # Raw hdl still write pipe
    if is_raw_hdl:
        rv += " " + " " + "-- Input to first stage are inputs to function\n"
        rv += " " + " " + "if STAGE=0 then\n"

        if needs_clk_en:
            rv += " " + " " + " " + "-- Raw hdl mux in clock enable\n"
            rv += (
                " "
                + " "
                + " "
                + "read_pipe."
                + WIRE_TO_VHDL_NAME(LOGIC.CLOCK_ENABLE_NAME, Logic)
                + "(0) := clk_en_internal;\n"
            )

        if len(Logic.inputs) > 0:
            rv += " " + " " + " " + "-- raw hdl mux in inputs\n"
            for input_wire in Logic.inputs:
                if timing_params._has_input_regs:
                    rv += (
                        " "
                        + " "
                        + " "
                        + "read_pipe."
                        + WIRE_TO_VHDL_NAME(input_wire, Logic)
                        + " := io_registers_r.input_regs."
                        + WIRE_TO_VHDL_NAME(input_wire, Logic)
                        + ";\n"
                    )
                else:
                    rv += (
                        " "
                        + " "
                        + " "
                        + "read_pipe."
                        + WIRE_TO_VHDL_NAME(input_wire, Logic)
                        + " := "
                        + WIRE_TO_VHDL_NAME(input_wire, Logic)
                        + ";\n"
                    )

        # Also mux volatile global regs into wire - act like regular wire
        # Does this make sense for raw vhdl? ever used?
        for state_reg in Logic.state_regs:
            if Logic.state_regs[state_reg].is_volatile:
                rv += (
                    " "
                    + " "
                    + " "
                    + "read_pipe."
                    + WIRE_TO_VHDL_NAME(state_reg, Logic)
                    + " := REG_VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, Logic)
                    + ";\n"
                )

        rv += " " + " " + "else\n"
        rv += " " + " " + " " + "-- Default read from previous stage\n"
        rv += (
            " " + " " + " " + "read_pipe := " + "read_raw_hdl_pipeline_regs(STAGE-1);\n"
        )
        rv += " " + " " + "end if;\n"
        rv += " " + " " + "-- Default write contents of previous stage\n"
        rv += " " + " " + "write_pipe := read_pipe;\n"
        rv += "\n"

    # C built in Logic is static in the stages code here but coded as generic
    rv += GET_ENTITY_PROCESS_STAGES_TEXT(
        inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
    )

    # Raw hdl still write pipe
    if is_raw_hdl:
        rv += " " + " " + "-- Write to stage reg\n"
        rv += " " + " " + "write_raw_hdl_pipeline_regs(STAGE) := write_pipe;\n"

    rv += " " + "end loop;\n"
    rv += "\n"

    # Raw hdl still write pipe
    if is_raw_hdl:
        # Self regs
        if needs_regs:
            rv += (
                " "
                + "manual_registers.raw_hdl_pipeline <= write_raw_hdl_pipeline_regs;\n"
            )
        # Outputs
        if len(Logic.outputs) > 0:
            rv += (
                " "
                + "-- raw hdl last stage of pipeline return wire to return port/reg\n"
            )
            for output_wire in Logic.outputs:
                if timing_params._has_output_regs:
                    rv += (
                        " "
                        + "io_registers.output_regs."
                        + WIRE_TO_VHDL_NAME(output_wire, Logic)
                        + " <= "
                        + "write_raw_hdl_pipeline_regs(ADDED_PIPELINE_LATENCY)."
                        + WIRE_TO_VHDL_NAME(output_wire, Logic)
                        + ";\n"
                    )
                else:
                    rv += (
                        " "
                        + WIRE_TO_VHDL_NAME(output_wire, Logic)
                        + " <= "
                        + "write_raw_hdl_pipeline_regs(ADDED_PIPELINE_LATENCY)."
                        + WIRE_TO_VHDL_NAME(output_wire, Logic)
                        + ";\n"
                    )

    # State regs
    if len(Logic.state_regs) > 0:
        rv += """-- Write regs vars to comb logic\n"""
        for state_reg in Logic.state_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += "REG_COMB_" + vhdl_name + " <= " + "REG_VAR_" + vhdl_name + ";\n"

    # Shared write only globals: volatile/legacy drive from 'when fully driven last'
    # anywhere in pipeline, aligned ones from the last stage (PiplineHDLParams
    # registers them there) and through the output regs with the return.
    if len(Logic.write_only_global_wires) > 0:
        rv += "-- Global wires driven various places in pipeline\n"
        for var_name in Logic.write_only_global_wires:
            # # Do final read of global wire
            # driver_of_global_wire = logic.wire_driven_by[var_name]
            # text += "     " + "VAR_" + WIRE_TO_VHDL_NAME(var_name, logic) + " := " + GET_RHS(driver_of_global_wire, inst_name, logic, parser_state, TimingParamsLookupTable) + ";\n"
            # Do final write into wire var
            if LOGIC.GLOBAL_VAR_IS_SHARED(var_name, parser_state):
                if has_out_regs and var_name in aligned_global_writes:
                    dest = "io_registers.output_regs." + GLOBAL_IO_REG_NAME(
                        var_name, Logic
                    )
                else:
                    dest = "module_to_global." + WIRE_TO_VHDL_NAME(var_name, Logic)
                if needs_clk_en:
                    rv += (
                        "if clk_en_internal='1' then\n"
                        + "  "
                        + dest
                        + " <= VAR_"
                        + WIRE_TO_VHDL_NAME(var_name, Logic)
                        + ";\n"
                        + "else\n"
                        + "  "
                        + dest
                        + " <= "
                        + STATE_REG_TO_VHDL_INIT_STR(var_name, Logic, parser_state)
                        + ";\n"
                        + "end if;\n"
                    )
                else:
                    rv += (
                        dest
                        + " <= VAR_"
                        + WIRE_TO_VHDL_NAME(var_name, Logic)
                        + ";\n"
                    )

    # Add wait statement if nothing in sensitivity list for simulation?
    # GHDL->Yosys doesnt like?
    """if (
        process_sens_list == ""
        and (SIM.SIM_TOOL != VERILATOR)
        and (SIM.SIM_TOOL != CXXRTL)
    ):
        rv += " " + "-- For simulation? \n"
        rv += " " + "wait;\n"
    """
    rv += "end process;\n"

    reset_policy = (
        GET_INST_RESET_POLICY(inst_name, parser_state)
        if LOGIC_NEEDS_RESET(inst_name, Logic, parser_state, TimingParamsLookupTable)
        else None
    )
    reset_all = reset_policy == "all"

    # Register IO regs, only delaying signals clock enable - not responding to them
    if has_io_regs and reset_all:
        rv += """-- Register IO reg signal
process(clk) is
begin
 if rising_edge(clk) then
  io_registers_r <= io_registers;
  if """ + RESET_PORT_NAME + """ = '1' then
   io_registers_r <= io_registers_NULL;
  end if;
 end if;
end process;
"""
    elif has_io_regs:
        rv += """-- Register IO reg signal
io_registers_r <= io_registers when rising_edge(clk);
"""

    # Register comb pipelining signals
    if needs_regs:
        rv += """
-- Register comb signals
process(clk) is
begin
 if rising_edge(clk) then\n"""
        if needs_clk_en:
            rv += " if clk_en_internal='1' then\n"

        if len(Logic.state_regs) > 0:
            for state_reg in Logic.state_regs:
                vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
                vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
                rv += "     " + vhdl_name + " <= REG_COMB_" + vhdl_name + ";\n"

        if needs_manual_regs:
            rv += """
     manual_registers_r <= manual_registers;
"""
        # Autogen pipeline regs
        if not is_raw_hdl:
            for stage in range(0, pipeline_latency):
                rv += f"     -- Stage {stage}\n"
                for wire_name in pipeline_hdl_params.wires_to_decl:
                    (
                        start_stage,
                        end_stage,
                    ) = pipeline_hdl_params.wire_to_reg_stage_start_end[wire_name]
                    if start_stage is None or end_stage is None:
                        continue
                    if stage in range(start_stage, end_stage + 1):
                        vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(
                            wire_name, Logic, parser_state
                        )
                        write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, Logic)
                        rv += (
                            "     "
                            + "REG_STAGE"
                            + str(stage)
                            + "_"
                            + write_pipe_wire_var_vhdl
                            + " <= COMB_STAGE"
                            + str(stage)
                            + "_"
                            + write_pipe_wire_var_vhdl
                            + ";\n"
                        )

        if needs_clk_en:
            rv += " end if;\n"
        if reset_policy is not None:
            rv += GET_RESET_BLOCK_TEXT(
                Logic,
                parser_state,
                reset_policy,
                needs_manual_regs,
                []
                if is_raw_hdl
                else _REG_STAGE_SIGNALS(Logic, pipeline_latency, pipeline_hdl_params),
            )
        rv += """ end if;
end process;
"""

    # Connect io_registers_r.output_regs. to output port
    if timing_params._has_output_regs:
        rv += " -- Output regs\n"
        for output_wire in Logic.outputs:
            rv += (
                " "
                + WIRE_TO_VHDL_NAME(output_wire, Logic)
                + " <= "
                + "io_registers_r.output_regs."
                + WIRE_TO_VHDL_NAME(output_wire, Logic)
                + ";\n"
            )
        # Aligned global writes leave through the output regs with the return
        for global_wire in AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(Logic, parser_state):
            rv += (
                " module_to_global."
                + WIRE_TO_VHDL_NAME(global_wire, Logic)
                + " <= "
                + "io_registers_r.output_regs."
                + GLOBAL_IO_REG_NAME(global_wire, Logic)
                + ";\n"
            )

    # Connect shared globals to global bus
    shared_global_regs = set()
    for state_reg, var_info in Logic.state_regs.items():
        if var_info in parser_state.global_vars.values() and LOGIC.GLOBAL_VAR_IS_SHARED(
            state_reg, parser_state
        ):
            shared_global_regs.add(state_reg)
    if len(shared_global_regs) > 0:
        rv += "-- Shared global regs\n"
        for state_reg in shared_global_regs:
            vhdl_type_str = WIRE_TO_VHDL_TYPE_STR(state_reg, Logic, parser_state)
            vhdl_name = WIRE_TO_VHDL_NAME(state_reg, Logic)
            rv += "module_to_global." + vhdl_name + " <= " + "REG_COMB_" + vhdl_name
            if needs_clk_en:
                rv += " when clk_en_internal='1' else " + vhdl_name
            rv += ";\n"

    return rv


# One field of a raw operator's raw_hdl_variables_t record: "  name : type;"
_RAW_HDL_FIELD_RE = re.compile(r"^\s*(\w+)\s*:\s*([^;]+?)\s*;")


def GET_MANUAL_REGISTERS_RESET_FUNC_TEXT(raw_hdl_wires_decl_text, Logic, parser_state):
    """manual_registers_RESET: a raw operator's pipeline registers
    (manual_registers_t) with every field of every stage zero, the value
    GET_RESET_BLOCK_TEXT resets them to. `raw_hdl_wires_decl_text` is the
    field list of raw_hdl_variables_t (RAW_VHDL.GET_RAW_HDL_WIRES_DECL_TEXT);
    a field of a named type is one of the operator's wires, nulled by its C type."""
    assigns = ""
    for line in raw_hdl_wires_decl_text.splitlines():
        if line.strip().startswith("--"):
            continue
        m = _RAW_HDL_FIELD_RE.match(line)
        if m is None:
            continue
        field, vhdl_type = m.group(1), m.group(2).strip()
        base = vhdl_type.split("(")[0].strip().lower()
        if base in ("unsigned", "signed", "std_logic_vector"):
            null = "(others => '0')"
        elif base == "std_logic":
            null = "'0'"
        elif base == "boolean":
            null = "false"
        elif base in ("integer", "natural"):
            null = "0"
        elif field in Logic.wire_to_c_type:
            null = C_TYPE_STR_TO_VHDL_NULL_STR(Logic.wire_to_c_type[field], parser_state)
        else:
            raise Exception(
                f"No reset value for raw operator field {field} : {vhdl_type} "
                f"in {Logic.func_name}"
            )
        assigns += f"  rv.raw_hdl_pipeline(i).{field} := {null};\n"
    return (
        "\n-- The raw operator pipeline registers' reset value\n"
        "function manual_registers_RESET return manual_registers_t is\n"
        " variable rv : manual_registers_t;\n"
        "begin\n"
        " for i in 0 to ADDED_PIPELINE_LATENCY loop\n"
        + assigns
        + " end loop;\n"
        " return rv;\n"
        "end function;\n\n"
    )


def _REG_STAGE_SIGNALS(Logic, pipeline_latency, pipeline_hdl_params):
    """[(REG_STAGE<n>_<wire> signal, wire)] of the pipeline stage registers,
    in the order the register process writes them."""
    signals = []
    for stage in range(0, pipeline_latency):
        for wire_name in pipeline_hdl_params.wires_to_decl:
            start_stage, end_stage = pipeline_hdl_params.wire_to_reg_stage_start_end[
                wire_name
            ]
            if start_stage is None or end_stage is None:
                continue
            if stage in range(start_stage, end_stage + 1):
                signals.append(
                    (f"REG_STAGE{stage}_{WIRE_TO_VHDL_NAME(wire_name, Logic)}", wire_name)
                )
    return signals


def GET_RESET_BLOCK_TEXT(Logic, parser_state, policy, needs_manual_regs, stage_signals):
    """The synchronous reset of an entity's register process, after its clock
    enable block so the reset has priority: each register that resets under
    `policy` takes its initial value. Under "requested", the Reg[T, RESET]
    registers; under "all", every state register but Reg[T, NO_RESET] ones,
    the pipeline stage registers `stage_signals` and the raw operator
    pipeline (manual_registers_RESET). Empty when none reset here."""
    lines = []
    for state_reg in Logic.state_regs:
        if STATE_REG_RESETS(state_reg, Logic, policy):
            lines.append(
                WIRE_TO_VHDL_NAME(state_reg, Logic)
                + " <= "
                + STATE_REG_TO_VHDL_INIT_STR(state_reg, Logic, parser_state)
                + ";"
            )
    if policy == "all":
        if needs_manual_regs:
            lines.append("manual_registers_r <= manual_registers_RESET;")
        for signal, wire_name in stage_signals:
            lines.append(
                signal + " <= " + WIRE_TO_VHDL_NULL_STR(wire_name, Logic, parser_state) + ";"
            )
    if not lines:
        return ""
    text = " if " + RESET_PORT_NAME + " = '1' then\n"
    for line in lines:
        text += "     " + line + "\n"
    text += " end if;\n"
    return text


def GET_C_ENTITY_PROCESS_STAGES_TEXT(
    inst_name, logic, parser_state, TimingParamsLookupTable, pipeline_hdl_params
):
    timing_params = TimingParamsLookupTable[inst_name]
    pipeline_latency = timing_params.GET_PIPELINE_LOGIC_ADDED_LATENCY(
        parser_state, TimingParamsLookupTable
    )
    text = "  " + " "
    for stage in range(0, pipeline_latency + 1):  # 0 latency is 1 comb stage
        is_first_stage = stage == 0
        is_last_stage = stage == pipeline_latency
        text += f"if STAGE = {stage} then\n"
        if len(pipeline_hdl_params.pipeline_map.stage_infos) <= stage:
            raise Exception(
                f"There is no stage {stage} in {logic.func_name} pipeline_latency={pipeline_latency}"
            )
        stage_info = pipeline_hdl_params.pipeline_map.stage_infos[stage]
        text += GET_STAGE_TEXT(
            inst_name,
            logic,
            parser_state,
            TimingParamsLookupTable,
            stage_info,
            pipeline_hdl_params,
            is_first_stage,
            is_last_stage,
        )
        if is_last_stage:
            text += "  " + " " + "end if;\n"
        else:
            text += "  " + " " + "els"

    return text


def GET_STAGE_TEXT(
    inst_name,
    logic,
    parser_state,
    TimingParamsLookupTable,
    stage_info,
    pipeline_hdl_params,
    is_first_stage,
    is_last_stage,
):
    timing_params = TimingParamsLookupTable[inst_name]
    needs_clk_en = LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(logic, parser_state)
    text = ""
    vol_state_regs = []
    for state_reg in logic.state_regs:
        if logic.state_regs[state_reg].is_volatile:
            vol_state_regs.append(state_reg)
    if is_first_stage:
        # First stage reads from inputs
        if needs_clk_en:
            text += "     " + "-- Mux in clock enable\n"
            text += (
                "     "
                + "VAR_"
                + WIRE_TO_VHDL_NAME(LOGIC.CLOCK_ENABLE_NAME, logic)
                + "(0) := clk_en_internal;\n"
            )

        if len(logic.inputs) > 0:
            text += "     " + "-- Mux in inputs\n"
            for input_wire in logic.inputs:
                if timing_params._has_input_regs:
                    text += (
                        "     "
                        + "VAR_"
                        + WIRE_TO_VHDL_NAME(input_wire, logic)
                        + " := io_registers_r.input_regs."
                        + WIRE_TO_VHDL_NAME(input_wire, logic)
                        + ";\n"
                    )
                else:
                    text += (
                        "     "
                        + "VAR_"
                        + WIRE_TO_VHDL_NAME(input_wire, logic)
                        + " := "
                        + WIRE_TO_VHDL_NAME(input_wire, logic)
                        + ";\n"
                    )

        # Also mux volatile global regs into wire - act like regular wire
        if len(vol_state_regs) > 0:
            text += (
                "     "
                + "-- Volatiles read from regs, written to pipe in first stage\n"
            )
            for state_reg in vol_state_regs:
                text += (
                    "     "
                    + "VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, logic)
                    + " := REG_VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, logic)
                    + ";\n"
                )
    else:
        # Not first stage typical reg from prev stage
        text += "     -- Read from prev stage\n"
        for wire_name in pipeline_hdl_params.wires_to_decl:
            start_stage, end_stage = pipeline_hdl_params.wire_to_reg_stage_start_end[
                wire_name
            ]
            if start_stage is None or end_stage is None:
                continue
            if stage_info.stage_num - 1 in range(start_stage, end_stage + 1):
                write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, logic)
                text += (
                    "     "
                    + "VAR_"
                    + write_pipe_wire_var_vhdl
                    + f" := REG_STAGE{stage_info.stage_num-1}_"
                    + write_pipe_wire_var_vhdl
                    + ";\n"
                )

    # Output port connections of completing previous submodule instantiations
    if len(stage_info.submodule_output_ports) > 0:
        text += "     " + "-- Submodule outputs\n"
    for submodule_output_port_wire in stage_info.submodule_output_ports:
        text += (
            "     "
            + GET_WRITE_PIPE_WIRE_VHDL(submodule_output_port_wire, logic, parser_state)
            + " := "
            + WIRE_TO_VHDL_NAME(submodule_output_port_wire, logic)
            + ";\n"
        )

    # Write the text for each submodule level ~logic level in this stage
    text += "\n"
    for submodule_level_info in stage_info.submodule_level_infos:
        text += GET_SUBMODULE_LEVEL_TEXT(
            inst_name,
            logic,
            parser_state,
            TimingParamsLookupTable,
            submodule_level_info,
            pipeline_hdl_params,
        )

    if is_last_stage:
        # -- Last stage of pipeline volatile global wires write to function volatile global regs
        if len(vol_state_regs) > 0:
            text += (
                "     " + "-- Volatiles read from pipe written to regs in last stage\n"
            )
            for state_reg in vol_state_regs:
                # Do final read of vol wire
                driver_of_vol_wire = logic.wire_driven_by[state_reg]
                text += (
                    "     "
                    + "VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, logic)
                    + " := "
                    + GET_RHS(
                        driver_of_vol_wire,
                        inst_name,
                        logic,
                        parser_state,
                        TimingParamsLookupTable,
                    )
                    + ";\n"
                )
                # Do final write into reg
                text += (
                    "     "
                    + "REG_VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, logic)
                    + " := VAR_"
                    + WIRE_TO_VHDL_NAME(state_reg, logic)
                    + ";\n"
                )

        # Outputs
        if len(logic.outputs) > 0:
            text += (
                "     " + "-- Last stage of pipeline return wire to return port/reg\n"
            )
            for output_wire in logic.outputs:
                if timing_params._has_output_regs:
                    text += (
                        "     "
                        + "io_registers.output_regs."
                        + WIRE_TO_VHDL_NAME(output_wire, logic)
                        + " <= "
                        + "VAR_"
                        + WIRE_TO_VHDL_NAME(output_wire, logic)
                        + ";\n"
                    )
                else:
                    text += (
                        "     "
                        + WIRE_TO_VHDL_NAME(output_wire, logic)
                        + " <= "
                        + "VAR_"
                        + WIRE_TO_VHDL_NAME(output_wire, logic)
                        + ";\n"
                    )
    else:
        # Is not last stage typical write to comb signals
        text += "     -- Write to comb signals\n"
        for wire_name in pipeline_hdl_params.wires_to_decl:
            start_stage, end_stage = pipeline_hdl_params.wire_to_reg_stage_start_end[
                wire_name
            ]
            if start_stage is None or end_stage is None:
                continue
            if stage_info.stage_num in range(start_stage, end_stage + 1):
                write_pipe_wire_var_vhdl = WIRE_TO_VHDL_NAME(wire_name, logic)
                text += (
                    "     "
                    + f"COMB_STAGE{stage_info.stage_num}_"
                    + write_pipe_wire_var_vhdl
                    + " <= VAR_"
                    + write_pipe_wire_var_vhdl
                    + ";\n"
                )

    return text


def RENDER_TEXT_FROM_DRIVER_DRIVEN_PAIR(
    driving_wire, driven_wire, inst_name, logic, parser_state, TimingParamsLookupTable
):
    # Dont write text connecting VHDL input ports
    # (connected directly in func call params)
    if LOGIC.WIRE_IS_VHDL_EXPR_SUBMODULE_INPUT_PORT(
        driven_wire, logic, parser_state
    ):
        return None
    if LOGIC.WIRE_IS_VHDL_FUNC_SUBMODULE_INPUT_PORT(
        driven_wire, logic, parser_state
    ):
        return None

    ### WRITE VHDL TEXT
    # If the driving wire is a submodule output AND LATENCY>0 then RHS uses register style
    # as way to ensure correct multi clock behavior
    RHS = GET_RHS(driving_wire, inst_name, logic, parser_state, TimingParamsLookupTable)
    # Submodule or not LHS is write pipe wire
    LHS = GET_LHS(driven_wire, logic, parser_state)
    # print "logic.func_name",logic.func_name
    # print "driving_wire, driven_wire",driving_wire, driven_wire
    # Need VHDL conversions for this type assignment?
    TYPE_RESOLVED_RHS = TYPE_RESOLVE_ASSIGNMENT_RHS(
        RHS, logic, driving_wire, driven_wire, parser_state
    )

    # Typical wires using := assignment, but feedback wires need <=
    ass_op = ":="
    if driven_wire in logic.feedback_vars:
        ass_op = "<="
    text = LHS + " " + ass_op + " " + TYPE_RESOLVED_RHS + ";" + "\n"
    return text


def GET_SUBMODULE_LEVEL_TEXT(
    inst_name,
    logic,
    parser_state,
    TimingParamsLookupTable,
    submodule_level_info,
    pipeline_hdl_params,
):
    timing_params = TimingParamsLookupTable[inst_name]
    # Starts with wires driving other wires
    text = f"     -- Submodule level {submodule_level_info.level_num}\n"
    for driver_driven_wire_pair in submodule_level_info.driver_driven_wire_pairs:
        driving_wire, driven_wire = driver_driven_wire_pair
        pair_text = RENDER_TEXT_FROM_DRIVER_DRIVEN_PAIR(
            driving_wire,
            driven_wire,
            inst_name,
            logic,
            parser_state,
            TimingParamsLookupTable,
        )
        if pair_text is not None:
            text += "     " + pair_text

    # Ends with submodule logic connections
    for submodule_inst in submodule_level_info.submodule_insts:
        submodule_inst_name = inst_name + LOGIC.SUBMODULE_MARKER + submodule_inst
        submodule_logic = parser_state.LogicInstLookupTable[submodule_inst_name]
        submodule_latency_from_container_logic = timing_params.GET_SUBMODULE_LATENCY(
            submodule_inst_name, parser_state, TimingParamsLookupTable
        )
        text += (
            " "
            + " "
            + "   -- "
            + LOGIC.LEAF_NAME(submodule_inst, True)
            + " LATENCY="
            + str(submodule_latency_from_container_logic)
            + "\n"
        )
        entity_connection_text = GET_ENTITY_CONNECTION_TEXT(
            submodule_logic,
            submodule_inst,
            inst_name,
            logic,
            TimingParamsLookupTable,
            parser_state,
            submodule_latency_from_container_logic,
        )
        text += entity_connection_text + "\n"

    return text
