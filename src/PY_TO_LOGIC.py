import ast
import atexit
import builtins
import copy
import functools
import hashlib
import importlib.machinery
import importlib.util
import inspect
import io
import json
import linecache
import os
import re
import sys
import sysconfig
import tokenize
import types as _types
import weakref
from typing import NamedTuple

import LOGIC
import VHDL
from utilities import DISPLAY_SOURCE, INDEX_BIT_WIDTH
from pypeline import (
    _RegType,
    _FeedbackType,
    _WireType,
    _InputType,
    _OutputType,
    _GlobalInstType,
    _InstType,
    _FifoType,
    _GlobalFifoInit,
    _Clock,
    _Reset,
    BIT_MANIP_FUNC_NAMES as _BIT_MANIP_FUNC_NAMES,
    _INT_CTYPE_RE,
    _ctype_is_int,
    _ctype_info,
    _int_ctype,
    _arith_promote,
    _arith_output_ctype,
    _array_elem_ctype,
    AUG_OP_MAP,
    MAX_LOOP_UNROLL,
    bind_const_target,
    build_time_statements,
    const_target_names,
    match_value_nodes,
    names_bound_inside,
    state_declaration_error,
    encode_param_value,
    capture_factory_args,
    collapse_overflow_name,
    _local_name_bindings,
    _wire_name_bind_message,
    _str_to_scalar_message,
    SimOnlyCallInElab,
    _sim_only_kind,
    _sim_only_target_desc,
    _sim_only_call_message,
)
import pypeline as _pypeline_mod
# Imported here, not where it is used: PARSE_FILE evicts every module first
# imported after the first parse whenever it re-parses
import pypeline_host

def _is_generated_source(src_file):
    """True if src_file is the synthetic path of compiler-generated source
    (pypeline._exec_generated_func, AUTO._exec_generated): an initializer
    there is the compiler's, not the user's (CHECK_ASIC_REGISTER_INITS)."""
    parts = os.path.normpath(str(src_file or "")).split(os.sep)
    return len(parts) == 3 and parts[0] == "" and (
        parts[1] in _pypeline_mod._GENERATED_SOURCE_DIR_MARKERS
    )


# Recognized by name in FuncElaborator._elab_stmt as a raw-VHDL-passthrough statement.
# Distinct from LOGIC.VHDL_FUNC_NAME ("__vhdl__") — Pypeline's user-facing surface
# avoids dunder-style names.
_VHDL_TEXT_FUNC_NAME = "vhdl"

UNARY_OP_MAP = {
    ast.Invert: LOGIC.UNARY_OP_NOT_NAME,
    ast.USub: LOGIC.UNARY_OP_NEGATE_NAME,
    ast.Not: LOGIC.UNARY_OP_NOT_NAME,
}

BIN_OP_MAP = {
    ast.Add: LOGIC.BIN_OP_PLUS_NAME,
    ast.Sub: LOGIC.BIN_OP_MINUS_NAME,
    ast.Mult: LOGIC.BIN_OP_INFERRED_MULT_NAME,
    ast.Div: LOGIC.BIN_OP_DIV_NAME,
    ast.Mod: LOGIC.BIN_OP_MOD_NAME,
    ast.LShift: LOGIC.BIN_OP_SL_NAME,
    ast.RShift: LOGIC.BIN_OP_SR_NAME,
    ast.BitAnd: LOGIC.BIN_OP_AND_NAME,
    ast.BitOr: LOGIC.BIN_OP_OR_NAME,
    ast.BitXor: LOGIC.BIN_OP_XOR_NAME,
    ast.Gt: LOGIC.BIN_OP_GT_NAME,
    ast.GtE: LOGIC.BIN_OP_GTE_NAME,
    ast.Lt: LOGIC.BIN_OP_LT_NAME,
    ast.LtE: LOGIC.BIN_OP_LTE_NAME,
    ast.Eq: LOGIC.BIN_OP_EQ_NAME,
    ast.NotEq: LOGIC.BIN_OP_NEQ_NAME,
}

# Arithmetic ops where output width differs from inputs and sign promotion applies.
# (Bitwise, shift, compare ops are handled separately.)
_ARITH_OPS = frozenset(
    {
        LOGIC.BIN_OP_PLUS_NAME,
        LOGIC.BIN_OP_MINUS_NAME,
        LOGIC.BIN_OP_MULT_NAME,
        LOGIC.BIN_OP_INFERRED_MULT_NAME,
        LOGIC.BIN_OP_DIV_NAME,
        LOGIC.BIN_OP_MOD_NAME,
    }
)

# ─────────────────────────────────────────────
# Type system helpers
# ─────────────────────────────────────────────


def _is_array(c_type):
    return "[" in c_type


def _is_struct(c_type, parser_state):
    return c_type in parser_state.struct_to_field_type_dict


def _is_scalar(c_type, parser_state):
    return not _is_array(c_type) and not _is_struct(c_type, parser_state)


def _array_elem_type(c_type):
    """'point_t[100]' -> 'point_t',  'uint32_t[4][8]' -> 'uint32_t[8]'"""
    first_bracket = c_type.index("[")
    first_close = c_type.index("]")
    return c_type[:first_bracket] + c_type[first_close + 1 :]


def _array_first_dim(c_type):
    """'point_t[100]' -> 100"""
    return int(c_type[c_type.index("[") + 1 : c_type.index("]")])


def _is_var_tok(tok):
    """True if a ref tok is a variable index (Python AST expression node)."""
    return isinstance(tok, ast.AST)


def _has_variable_index(ref_toks):
    return any(_is_var_tok(tok) for tok in ref_toks)


def _ref_tok_str(tok):
    """Canonical string for one ref tok. A variable-index tok is a Python AST
    node -- str(ast_node) on this Python includes its repr memory address
    ('<_ast.Name object at 0x...>'), which is per-process and unstable. Every
    variable position already collapses to a single generated Logic() (see
    _var_ref_toks_covers / _var_alias_internal_path: they key off WHICH
    positions are variable, never the index expression's identity -- that
    arrives separately as a var_dim_i port), so collapsing all AST nodes to
    the fixed token 'VAR' cannot merge two definitions that were meant to
    stay distinct. Matches the convention _ref_toks_to_alias_prefix already
    uses for alias names."""
    return "VAR" if _is_var_tok(tok) else str(tok)


def _covering_ref_toks_str(covering_ref_toks_list):
    """Canonical, process-independent string for a covering_ref_toks_list,
    for use as *_REF_*'s func_name hash input. See _ref_tok_str: without
    this, a variable-index covering wire (two sequential runtime var-index
    writes to the same array, the second's covering wire being the first's
    alias) hashes a memory address into the generated entity name, so the
    same design gets a different name -- and a different synthesis log file
    -- every process. Found via wireguard-fpga's --continue builds
    re-synthesizing instead of reusing existing logs despite an unchanged
    design.
    """
    return "_".join(
        "_".join(_ref_tok_str(t) for t in toks) for toks in covering_ref_toks_list
    )


def _select_type_for_dim(dim_size):
    """Minimum unsigned type to hold 0..dim_size-1. e.g. 10 -> 'uint4_t'"""
    return f"uint{INDEX_BIT_WIDTH(dim_size)}_t"


def _check_struct_subscript(c_type, tok, parser_state):
    """Reject an integer or hardware subscript into a struct: its field must be
    named by an elaboration-time string."""
    if _is_struct(c_type, parser_state):
        name = ast.unparse(tok) if _is_var_tok(tok) else repr(tok)
        raise ElaborationError(
            f"Struct '{c_type}' requires a field name known at elaboration "
            f"as a string, got `{name}`"
        )


def _ref_toks_to_ctype(ref_toks, base_type, parser_state):
    """Traverse type according to ref_toks. Handles int, str, and AST (variable) tokens."""
    c_type = base_type
    for tok in ref_toks[1:]:
        if isinstance(tok, int) or _is_var_tok(tok):
            _check_struct_subscript(c_type, tok, parser_state)
            c_type = _array_elem_type(c_type)
        elif isinstance(tok, str):
            fields = parser_state.struct_to_field_type_dict.get(c_type, {})
            try:
                c_type = fields[tok]
            except KeyError:
                raise ElaborationError(f"'{c_type}' has no field '{tok}'") from None
        else:
            raise NotImplementedError(f"Unknown ref tok type: {type(tok)} {tok!r}")
    return c_type


def _get_leaf_ref_toks(base_ref_toks, c_type, parser_state):
    """Recursively enumerate all scalar leaf ref_toks under base_ref_toks (concrete tokens only)."""
    if _is_scalar(c_type, parser_state):
        return [base_ref_toks]
    elif _is_array(c_type):
        elem_type = _array_elem_type(c_type)
        dim = _array_first_dim(c_type)
        leaves = []
        for i in range(dim):
            leaves += _get_leaf_ref_toks(base_ref_toks + (i,), elem_type, parser_state)
        return leaves
    elif _is_struct(c_type, parser_state):
        fields = parser_state.struct_to_field_type_dict[c_type]
        leaves = []
        for field_name, field_type in fields.items():
            leaves += _get_leaf_ref_toks(
                base_ref_toks + (field_name,), field_type, parser_state
            )
        return leaves
    else:
        raise NotImplementedError(f"Unknown type for leaf enumeration: {c_type}")


def _get_var_ref_leaves(ref_toks, base_type, parser_state):
    """Enumerate all concrete scalar leaf ref_toks for a VAR_REF_RD.
    Variable tokens expand to ALL elements; constant tokens fix to their value.
    Ordering: outermost variable dim varies slowest, output type leaves vary fastest.
    This matches interm[D0][D1]...[output_leaf] indexing.
    """
    result = [ref_toks[:1]]
    current_type = base_type
    for tok in ref_toks[1:]:
        if isinstance(tok, int):
            result = [path + (tok,) for path in result]
            current_type = _array_elem_type(current_type)
        elif isinstance(tok, str):
            result = [path + (tok,) for path in result]
            current_type = parser_state.struct_to_field_type_dict[current_type][tok]
        else:  # variable: expand all elements
            dim = _array_first_dim(current_type)
            new_result = []
            for path in result:
                for k in range(dim):
                    new_result.append(path + (k,))
            result = new_result
            current_type = _array_elem_type(current_type)
    # expand remaining compound output type to scalar leaves
    all_leaves = []
    for path in result:
        all_leaves += _get_leaf_ref_toks(path, current_type, parser_state)
    return all_leaves


def _get_output_leaf_info(c_type, parser_state):
    """Get scalar leaf info for the output type of a VAR_REF_RD.
    Returns (leaf_count, leaf_paths, leaf_types) using dummy base '_out'.
    The 'output_leaf' dimension in the intermediate is of size leaf_count.
    """
    dummy_base = "_out"
    leaf_paths = _get_leaf_ref_toks((dummy_base,), c_type, parser_state)
    leaf_types = [_ref_toks_to_ctype(lp, c_type, parser_state) for lp in leaf_paths]
    return len(leaf_paths), leaf_paths, leaf_types


def _ref_toks_to_env_key(ref_toks):
    """("my_points", 3, "x") -> "my_points[3].x"  (concrete tokens only)"""
    result = str(ref_toks[0])
    for tok in ref_toks[1:]:
        if isinstance(tok, int):
            result += f"[{tok}]"
        else:
            result += f".{tok}"
    return result


def _largest_pow2_leq(n):
    """Largest power of 2 strictly less than n (split point for trimmed binary tree).
    n=100->64, n=64->32, n=4->2, n=2->1
    """
    assert n >= 2
    return 1 << ((n - 1).bit_length() - 1)


# ─────────────────────────────────────────────
# VAR_REF_ASSIGN helpers
# ─────────────────────────────────────────────


def _var_ref_toks_covers(var_ref_toks, concrete_ref_toks):
    """True if var_ref_toks is a prefix that covers concrete_ref_toks.
    AST node tokens in var_ref_toks act as wildcards matching any concrete value.
    e.g. ("points", i_ast, "dim", 1) covers ("points", 0, "dim", 1) ✓
         ("points", i_ast, "dim", 1) covers ("points", 0, "dim", 0) ✗  (1 != 0)
    """
    if len(var_ref_toks) > len(concrete_ref_toks):
        return False
    for vt, ct in zip(var_ref_toks, concrete_ref_toks):
        if _is_var_tok(vt):
            continue  # wildcard: AST node matches any concrete value
        if vt != ct:
            return False
    return True


def _var_alias_internal_path(cov_ref_toks, concrete_ref_toks):
    """Compute the internal path from a covering wire into a concrete leaf.
    For concrete covering wires this is just the suffix beyond the prefix.
    For variable alias covering wires, concrete values at AST node positions
    become the index path into the alias output type.

    e.g. cov=("points", i_ast, "dim", 1), concrete=("points", 0, "dim", 1)
         → (0,)   [i_ast matched 0; no remaining suffix]
         cov=("points", i_ast), concrete=("points", 0, "dim", 1)
         → (0, "dim", 1)  [i_ast matched 0; suffix "dim",1 appended]
         cov=("points",), concrete=("points", 0, "dim", 1)
         → (0, "dim", 1)  [no AST nodes; just the suffix]
    """
    path = []
    for vt, ct in zip(cov_ref_toks, concrete_ref_toks):
        if _is_var_tok(vt):
            path.append(ct)  # concrete value matched by wildcard becomes index
    path.extend(concrete_ref_toks[len(cov_ref_toks) :])  # remaining suffix
    return tuple(path)


def _var_ref_assign_output_type(ref_toks, base_type, parser_state):
    """Compute output type for VAR_REF_ASSIGN: leaf_scalar_type[var_dim_0][var_dim_1]...
    The leaf scalar type is the type at the constant-index suffix of ref_toks.
    Variable dimensions are prepended as outer array dimensions.

    e.g. points[i].dim[1] → leaf=uint32_t, var_dims=[3] → uint32_t[3]
         points[0].dim[j] → leaf=uint32_t, var_dims=[2] → uint32_t[2]
         points[i].dim[j] → leaf=uint32_t, var_dims=[3,2] → uint32_t[3][2]
    """
    current_type = base_type
    var_dims = []
    for tok in ref_toks[1:]:
        if _is_var_tok(tok):
            _check_struct_subscript(current_type, tok, parser_state)
            var_dims.append(_array_first_dim(current_type))
            current_type = _array_elem_type(current_type)
        elif isinstance(tok, int):
            current_type = _array_elem_type(current_type)
        elif isinstance(tok, str):
            current_type = parser_state.struct_to_field_type_dict[current_type][tok]
    # current_type is now the leaf type (scalar or inner array)
    # Unpack inner array dims, then rebuild with var dims prepended
    inner_dims = []
    t = current_type
    while _is_array(t):
        inner_dims.append(_array_first_dim(t))
        t = _array_elem_type(t)
    scalar = t  # innermost scalar type
    result = scalar
    for d in var_dims:
        result += f"[{d}]"
    for d in inner_dims:
        result += f"[{d}]"
    return result


def _ref_toks_to_alias_prefix(ref_toks):
    """Build an alias name prefix for ref_toks that may contain AST node tokens.
    AST nodes are encoded as 'VAR'.
    e.g. ("points", i_ast, "dim", 1) → "points_VAR_dim_1"
    """
    parts = [str(ref_toks[0])]
    for tok in ref_toks[1:]:
        parts.append("VAR" if _is_var_tok(tok) else str(tok))
    return "_".join(parts)


def _get_var_ref_elem_positions(ref_toks, base_type, parser_state):
    """Enumerate concrete element positions for VAR_REF_ASSIGN.
    Like _get_var_ref_leaves but stops at the elem type — does NOT decompose it.
    Variable index tokens expand to all concrete values; constant tokens are fixed.
    The elem type at the end of ref_toks may itself be compound (struct/array).
    Returns (positions_list, elem_c_type).
    """
    result = [ref_toks[:1]]
    current_type = base_type
    for tok in ref_toks[1:]:
        if isinstance(tok, int):
            result = [path + (tok,) for path in result]
            current_type = _array_elem_type(current_type)
        elif isinstance(tok, str):
            result = [path + (tok,) for path in result]
            current_type = parser_state.struct_to_field_type_dict[current_type][tok]
        else:  # variable index: expand all elements of this dimension
            dim = _array_first_dim(current_type)
            new_result = []
            for path in result:
                for k in range(dim):
                    new_result.append(path + (k,))
            result = new_result
            current_type = _array_elem_type(current_type)
    # current_type is now the elem_c_type — may be compound, do NOT expand further
    return result, current_type


def _get_elem_positions(base_path, c_type, elem_c_type):
    """Enumerate all positions of elem_c_type within c_type.
    output_type = elem_c_type[D0][D1]... so we walk only the outer array wrapping.
    Returns list of ref_toks path tuples.
    e.g. ("_out",), "point2d_t[3]", "point2d_t"
         → [("_out",0), ("_out",1), ("_out",2)]
    """
    if c_type == elem_c_type:
        return [base_path]
    if _is_array(c_type):
        dim = _array_first_dim(c_type)
        inner = _array_elem_type(c_type)
        result = []
        for k in range(dim):
            result.extend(_get_elem_positions(base_path + (k,), inner, elem_c_type))
        return result
    return []  # should not occur for well-formed output_type


def _var_ref_assign_func_name(output_type, base_type, ref_toks, covering_ref_toks_list):
    """Build VAR_REF_ASSIGN func name."""
    func_name = LOGIC.VAR_REF_ASSIGN_FUNC_NAME_PREFIX
    func_name += "_" + output_type.replace("[", "_").replace("]", "")
    func_name += "_" + base_type.replace("[", "_").replace("]", "")
    for tok in ref_toks[1:]:
        func_name += "_VAR" if _is_var_tok(tok) else "_" + str(tok)
    input_str = _covering_ref_toks_str(covering_ref_toks_list)
    h = hashlib.md5(input_str.encode()).hexdigest()[: LOGIC.C_AST_NODE_HASH_LEN]
    func_name += "_" + h
    return func_name


# ─────────────────────────────────────────────
# Annotation evaluation
# ─────────────────────────────────────────────


def _inner_ctype_to_str(inner_ctype, parser_state=None):
    """Convert a Reg/Wire/Input/Output/Feedback inner type to its C-type name
    string. _CTypeMeta types (make_uint_t, etc.) have __str__ returning the C
    name. @struct NamedTuple types are plain Python classes — use
    _pypeline_ctype_name.

    If `parser_state` is given, also registers a struct/enum inner type --
    unlike a plain annotation (`x: some_t`), a `Reg[T]`/`Wire[T]`/`Feedback[T]`
    declaration is never routed through `_annotation_to_ctype`'s eval_ns path,
    so a struct reached only via attribute access (e.g. `some_if_t.fwd_t`,
    never bound to its own module-level name) would otherwise never get
    registered in struct_to_field_type_dict at all.
    """
    if isinstance(inner_ctype, type):
        if parser_state is not None:
            _register_struct_recursive(inner_ctype, parser_state)
            if getattr(inner_ctype, "_pypeline_is_enum", False):
                _register_enum(inner_ctype, parser_state)
        return (
            getattr(inner_ctype, "_pypeline_ctype_name", None)
            or getattr(inner_ctype, "_pypeline_ctype_canonical", None)
            or str(inner_ctype)
        )
    return str(inner_ctype)


def _resolved_annotation_to_ctype(result, parser_state=None):
    """C type string for an already-evaluated annotation value: the result of
    `_annotation_to_ctype`'s eval(), or a port's entry in a live function's own
    `__annotations__` (see FuncElaborator's port_annotations).
    _CType objects give their C type string via str(); class objects give __name__.
    If parser_state provided, registers the struct/enum type it names.
    """
    if isinstance(result, type):
        if parser_state is not None:
            _register_struct_recursive(result, parser_state)
            if getattr(result, "_pypeline_is_enum", False):
                _register_enum(result, parser_state)
        return getattr(result, "_pypeline_ctype_name", None) or getattr(
            result, "_pypeline_ctype_canonical", result.__name__
        )
    return str(result)


def _annotation_to_ctype(ann, eval_ns=None, parser_state=None, what="an annotation"):
    """Convert Python AST annotation to C type string. Returns None if no annotation.
    If eval_ns provided, evaluates the annotation expression against that namespace.
    This handles: uint1_t[N], uint1_t[sum_widths(N,M)], point_t, etc.
    If parser_state provided, registers any live struct type the annotation evaluates
    to (e.g. an inline factory call like `make_foo_t(uint8_t, 2)` that's never bound to
    a module-level name, so _discover_structs_from_module would never see it).
    An annotation that evaluates to a string is an ElaborationError saying that
    `what` is no type.
    """
    if ann is None:
        return None
    # With eval_ns: evaluate the annotation expression as Python.
    if eval_ns is not None:
        try:
            expr = ast.Expression(body=ann)
            ast.fix_missing_locations(expr)
            result = eval(compile(expr, "<annotation>", "eval"), eval_ns)
            if not isinstance(result, str):
                return _resolved_annotation_to_ctype(result, parser_state)
        except _pypeline_mod.QuotedTypeError as e:
            raise ElaborationError(str(e), ann) from None
        except Exception:
            pass  # fall through to static handling
        else:
            raise ElaborationError(
                str(_pypeline_mod.QuotedTypeError(what, result)), ann
            )
    # Static fallback (no eval_ns or eval failed)
    if isinstance(ann, ast.Name):
        return ann.id
    if isinstance(ann, ast.Attribute):
        return ann.attr
    if isinstance(ann, ast.Subscript):
        base = _annotation_to_ctype(ann.value, eval_ns)
        slc = ann.slice
        if isinstance(slc, ast.Constant):
            return f"{base}[{slc.value}]"
        raise NotImplementedError(
            f"Non-constant subscript in annotation: {ast.dump(ann)}"
        )
    raise NotImplementedError(f"Unsupported type annotation: {ast.dump(ann)}")


# ─────────────────────────────────────────────
# Naming helpers
# ─────────────────────────────────────────────

# If a fully-expanded canonical name exceeds this length, it is collapsed to a
# truncated-but-readable prefix + "_{sha256[:8]}" to keep VHDL identifiers
# manageable (see _collapse_overflow_name).
_MAX_MANGLE_NAME_LEN = 128

# Recursion bound for _callable_canonical_name <-> _canonical_func_name mutual
# recursion (each nesting level consumes ~2 of these, one per direction).
_MAX_CALLABLE_RECURSION_DEPTH = 16

# Prefix of the synthetic local an inline struct constructor is built in (a
# call argument, a single-field cast): an elaboration temporary, not a name the
# user wrote, which the design diagram does not name wires by
INLINE_CTOR_PREFIX = "INLINE_CTOR_"

# Prefix for temporary match subject and pattern bindings. Bracketed source
# locations keep them disjoint from user names. They never become hardware wires.
MATCH_SUBJECT_PREFIX = "MATCH_SUBJECT_"

# Call-site aliases too generic to name a submodule instance with (see
# _elab_submodule_instance) -- typically a factory's own pass-through
# parameter name (make_stream_auto_pipeline's `func`, etc.), never the thing
# actually being instantiated.
_GENERIC_INSTANCE_ALIASES = {"func", "f", "fn", "callee", "impl", "inner", "body"}


_REPR_ADDR_RE = re.compile(r" at 0x[0-9a-fA-F]+")


def _callable_hash(val):
    """Return an address-free digest of code, defaults and closure values.

    Used by callable naming fallbacks (lambdas, opaque objects and recursion
    limits). Typed snapshots distinguish equal-looking parameter values.
    """
    return _pypeline_mod._name_digest(_pypeline_mod._name_identity(val))[:8]


_ILLEGAL_IDENT_CHARS_RE = re.compile(r"[^A-Za-z0-9_]+")


def _strip_qualname_markers(s: str) -> str:
    """Collapse runs of non-identifier characters -- angle brackets from
    synthetic qualname/repr segments like '<lambda>'/'<listcomp>', dots,
    repr() punctuation (spaces, parens, '0x...' addresses, etc.) -- into
    single underscores so the result stays a legal VHDL identifier."""
    return _ILLEGAL_IDENT_CHARS_RE.sub("_", s)


def _callable_hash_fallback(val):
    """Readable-prefix-plus-hash token for callables with no stable readable
    identity of their own (lambdas, unintrospectable objects, recursion
    cycles/depth-cap). Kept short: this is the last-resort branch, not the
    common case -- see _callable_canonical_name."""
    qual = getattr(val, "__qualname__", None) or repr(val)
    mod = getattr(val, "__module__", "") or ""
    raw = f"{mod}_{qual}" if mod else qual
    prefix = _sanitize_vhdl_name(_strip_qualname_markers(raw))
    return f"{prefix}_{_callable_hash(val)}"


def _closure_cells_ns(func_for_source):
    """Extract closure-cell variables (co_freevars/__closure__) for a function,
    through pypeline._closure_values: that includes the names used only in local
    annotations where Python makes them no closure cells (from 3.14, or under
    `from __future__ import annotations`).
    Does not recover names used only in parameter or return annotations --
    see _recover_annotation_closure_vars."""
    return {
        var: value
        for var, value in _pypeline_mod._closure_values(func_for_source).items()
        if value is not _pypeline_mod._EMPTY_CELL
    }


def _recover_annotation_closure_vars(func_def, func_for_source, closure_ns):
    """Mutate closure_ns in place, adding factory-parameter type vars that are
    used only in parameter or return annotations (e.g. VALUE_TYPE in
    'def f(v: VALUE_TYPE)') and therefore were never captured as closure cells
    by Python -- but are evaluated into __annotations__ (at def time before
    Python 3.14, when first read since). Shared by _elaborate_live_func
    (top-level closures) and _callable_canonical_name (nested/recursive
    closures) so the same function gets the same closure_ns -- and therefore
    the same canonical name -- regardless of which caller reaches it first.

    Under `from __future__ import annotations`, __annotations__ of a function no
    decorator has seen holds the names themselves, as strings: nothing to recover.

    Deliberately limited to bare-name annotations: closure_ns feeds
    _canonical_func_name, so anything added here renames entities. Port types
    never depend on this: _elaborate_live_func hands FuncElaborator the resolved
    __annotations__ values themselves (port_annotations), which covers every
    annotation form (`elem_t[n]`, `some_obj.attr_t`, `hw_return_type(f)`, ...).
    """
    ann_dict = getattr(func_for_source, "__annotations__", {})
    if _pypeline_mod.annotations_postponed(func_for_source.__code__):
        ann_dict = {k: v for k, v in ann_dict.items() if not isinstance(v, str)}
    for ast_arg in func_def.args.args:
        if isinstance(ast_arg.annotation, ast.Name):
            var_name = ast_arg.annotation.id
            if var_name not in closure_ns and ast_arg.arg in ann_dict:
                closure_ns[var_name] = ann_dict[ast_arg.arg]
    if func_def.returns is not None and isinstance(func_def.returns, ast.Name):
        var_name = func_def.returns.id
        if var_name not in closure_ns and "return" in ann_dict:
            closure_ns[var_name] = ann_dict["return"]


def _check_annotation_names_kept(func_def, func_for_source, closure_ns):
    """Raise for a name in a nested function's annotations that resolves
    nowhere: from Python 3.14 in local annotations, and under `from __future__
    import annotations` in all of them, Python keeps no value for a factory
    variable a nested function uses only there, and only decoration inside the
    factory records one (pypeline._capture_annotation_closure,
    resolve_signature_annotations). Left alone, the name would fall through
    _annotation_to_ctype's static fallback as a bare type name and fail later
    with an unrelated message. Names the fallback does handle (a predefined
    type not imported) pass."""
    if (
        not _pypeline_mod.local_annotations_dropped(func_for_source)
        or ".<locals>." not in func_for_source.__qualname__
    ):
        return
    code = func_for_source.__code__
    # (what is annotated, its annotation, "local " for a local's)
    annotated = [
        (ast.unparse(stmt.target), stmt.annotation, "local ")
        for stmt in ast.walk(func_def)
        if isinstance(stmt, ast.AnnAssign)
    ]
    if _pypeline_mod.annotations_postponed(code):
        # Still strings: no decorator evaluated them
        ports = [(arg.arg, arg.annotation) for arg in func_def.args.args]
        annotated += [
            (name, ann, "")
            for name, ann in [*ports, ("return", func_def.returns)]
            if isinstance(func_for_source.__annotations__.get(name), str)
        ]
    known = (
        set(code.co_varnames)
        | set(code.co_cellvars)
        | set(closure_ns)
        | set(func_for_source.__globals__)
        | set(vars(builtins))
    )
    for target, annotation, local in annotated:
        for node in ast.walk(annotation):
            if (
                isinstance(node, ast.Name)
                and node.id not in known
                and not hasattr(_pypeline_mod, node.id)
                and not _ctype_is_int(node.id)
            ):
                factory = func_for_source.__qualname__.split(".<locals>.")[-2]
                raise ElaborationError(
                    f"'{node.id}' in the annotation of '{target}' "
                    f"in '{func_for_source.__qualname__}' "
                    f"({code.co_filename}:{annotation.lineno}) is not defined in its "
                    f"module or closure. On Python 3.14 and later, or with `from "
                    f"__future__ import annotations`, Python keeps no "
                    f"value for a variable of '{factory}' that the nested function "
                    f"uses only in {local}annotations; pypelinec records one when "
                    f"the function is decorated inside '{factory}'. Decorate "
                    f"'{func_for_source.__name__}' with @hw_func."
                )


def _parsed_func_def(func_for_source):
    """Parse func_for_source's own source into its ast.FunctionDef node, or
    None if source isn't available (builtins, C extensions, etc.)."""
    try:
        tree = _pypeline_mod.parse_func_source(inspect.getsource(func_for_source))
    except (OSError, TypeError, SyntaxError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            return node
    return None


def _callable_canonical_name(val, module_globals, _seen=None, _depth=0):
    """Return a readable, hierarchical name for a callable closure-param value.

    Rather than hashing the callable's identity into an opaque token, this
    reflects which Python module/function the callable is defined in:
      - functools.partial: unwrap .func, recurse, fold in bound args/keywords.
      - factory-produced closure (has '.<locals>.' in __qualname__): recurse
        into _canonical_func_name so it gets its OWN unique, readable name
        (e.g. "quarter_round_a_0_b_4_c_8_d_12") -- this is what makes two
        differently-parameterized instances of the same inner factory
        function distinguishable without a hash.
      - plain top-level function / builtin: use its own module + qualname
        directly (e.g. "chacha20_round_a", "math_sqrt") -- already unique,
        no hash needed.
      - lambda / unintrospectable object: readable info runs out, so fall
        back to a readable-prefix-plus-hash token (_callable_hash_fallback).

    _seen/_depth bound the mutual recursion with _canonical_func_name against
    cycles (mutual closures) and pathological nesting depth.
    """
    if _seen is None:
        _seen = set()
    # Strip any @hw_func / _sim_type_wrap wrapper first, mirroring
    # _elaborate_live_func's func_for_source = inspect.unwrap(func) -- the
    # wrapper's OWN closure (e.g. _sim_type_wrap's 'ann' annotations dict) is
    # not a factory-closure param and must never be treated as one.
    val = inspect.unwrap(val)
    val_id = id(val)
    if val_id in _seen or _depth > _MAX_CALLABLE_RECURSION_DEPTH:
        return _callable_hash_fallback(val)
    _seen = _seen | {val_id}

    if getattr(val, "_is_auto_comb_delay_opt_pragma", False):
        inner = _callable_canonical_name(val.func, module_globals, _seen, _depth + 1)
        return _sanitize_vhdl_name(f"AUTO_COMB_DELAY_OPT_{inner}")
    if getattr(val, "_is_auto_comb_area_opt_pragma", False):
        inner = _callable_canonical_name(val.func, module_globals, _seen, _depth + 1)
        return _sanitize_vhdl_name(f"AUTO_COMB_AREA_OPT_{inner}")

    # AUTO_PIPELINE tag objects: their identity is the wrapped function's
    # identity plus any constructor latency constraint (latency= /
    # start_latency= / max_latency=; empty for an unconstrained tag, so those
    # names never moved) -- the instance itself has no distinguishing
    # qualname/closure of its own (every instance would otherwise collapse to
    # "pypeline_AUTO_PIPELINE" via the class attrs).
    if getattr(val, "_is_auto_pipeline_pragma", False):
        latency_suffix = (
            val.latency_suffix() if hasattr(val, "latency_suffix") else ""
        )
        if getattr(val, "name", None) is not None:
            # A named group is its name (its suffix leaves out start_latency)
            return _sanitize_vhdl_name(f"AUTO_PIPELINE_{val.name}{latency_suffix}")
        inner = _callable_canonical_name(val.func, module_globals, _seen, _depth + 1)
        return _sanitize_vhdl_name(f"AUTO_PIPELINE_{inner}{latency_suffix}")

    # AUTO_FSM tag objects: same reasoning as AUTO_PIPELINE above -- identity is
    # the wrapped pure function's identity, since the tag itself has no
    # distinguishing qualname/closure of its own.
    if getattr(val, "_is_auto_fsm_pragma", False):
        inner = _callable_canonical_name(val.func, module_globals, _seen, _depth + 1)
        max_latency = getattr(val, "max_latency", None)
        cap_suffix = f"_max_latency_{max_latency}" if max_latency is not None else ""
        output_suffix = (
            "" if getattr(val, "register_output", True) else "_unregistered_output"
        )
        return _sanitize_vhdl_name(f"AUTO_FSM_{inner}{cap_suffix}{output_suffix}")

    if isinstance(val, functools.partial):
        inner = _callable_canonical_name(val.func, module_globals, _seen, _depth + 1)
        bound = []
        for a in val.args:
            if isinstance(a, (int, bool)) or a is None:
                bound.append(str(a))
            else:
                bound.append(_pypeline_mod._name_digest(_pypeline_mod._name_identity(a))[:8])
        for k in sorted(val.keywords):
            v = val.keywords[k]
            if isinstance(v, (int, bool)) or v is None:
                bound.append(f"{k}_{v}")
            else:
                bound.append(
                    f"{k}_{_pypeline_mod._name_digest(_pypeline_mod._name_identity(v))[:8]}"
                )
        return _sanitize_vhdl_name("_".join([inner] + bound)) if bound else inner

    # Lambdas carry no distinguishing name of their own (many share "<lambda>"),
    # so they stay in the hash-suffixed fallback regardless of nesting.
    if getattr(val, "__name__", None) == "<lambda>":
        return _callable_hash_fallback(val)

    qualname = getattr(val, "__qualname__", None)
    if qualname and ".<locals>." in qualname and hasattr(val, "__code__"):
        closure_ns = _closure_cells_ns(val)
        val_func_def = _parsed_func_def(val)
        if val_func_def is not None:
            _recover_annotation_closure_vars(val_func_def, val, closure_ns)
        # Resolve the factory in val's OWN defining module, not the caller's
        # module_globals -- val may be defined in an entirely different file
        # than whatever function is currently closing over it (e.g. a shared
        # helper like make_abs/make_clz imported and reused across designs),
        # so using val.__globals__ is what makes this recursive name match
        # the name val would get if elaborated directly as its own top-level
        # FuncLogicLookupTable entry.
        val_module_globals = getattr(val, "__globals__", None) or module_globals
        nested = _canonical_func_name(
            val, closure_ns, val_module_globals, _seen, _depth + 1
        )
        if nested is not None:
            return nested  # already unique + readable; no hash needed

    if qualname:
        # Plain top-level function (or a factory closure whose defining
        # factory wasn't found in module_globals): module + qualname is
        # already a stable, readable identity -- e.g. "chacha20_round_a".
        mod = getattr(val, "__module__", "") or ""
        mod_last = mod.rsplit(".", 1)[-1] if mod else ""
        dotted = f"{mod_last}.{qualname}" if mod_last else qualname
        dotted = dotted.replace(".<locals>.", "_").replace(".", "_")
        return _sanitize_vhdl_name(_strip_qualname_markers(dotted))

    return _callable_hash_fallback(val)


def _multi_cycle_tag_str(tag) -> str:
    """How a MULTI_CYCLE[...] / AUTO_MULTI_CYCLE(...) tag is named in error messages
    (without counting as a design read of an AUTO_MULTI_CYCLE's .latency)."""
    if getattr(tag, "_is_auto_multi_cycle_tag", False) is True:
        return f"AUTO_MULTI_CYCLE({tag.describe()})"
    return f"MULTI_CYCLE[{tag.ncycles}]"


def CANONICAL_CALLABLE_KEY(func) -> str:
    """Deterministic, per-source identity string for a live callable, stable
    across repeated PARSE_FILE invocations of the same design (derived from
    qualname/module/closure-cell values via _callable_canonical_name — never
    id() or call order). Used by pypeline.AUTO_PIPELINE to key the cross-pass
    latency cache; only self-consistency between passes matters, not equality
    with FuncLogicLookupTable's own keys."""
    unwrapped = inspect.unwrap(func)
    module_globals = getattr(unwrapped, "__globals__", None) or {}
    return _callable_canonical_name(func, module_globals)


def _collapse_overflow_name(full: str, inner_func_name: str) -> str:
    """Collapse an over-length canonical name to fit _MAX_MANGLE_NAME_LEN via
    the shared pypeline.collapse_overflow_name helper (readable prefix
    trimmed back to a '_' boundary + sha256[:8] of the full name) -- the same
    convention @struct/@enum use. Thin wrapper kept so the many call sites
    below don't need to pass _MAX_MANGLE_NAME_LEN explicitly.
    """
    return collapse_overflow_name(full, inner_func_name, _MAX_MANGLE_NAME_LEN)


def _specialization_identity(func, closure_ns):
    # Captured arguments never replace closure state: a returned inner factory
    # can retain only derived flags from an outer factory that is no longer live.
    return _pypeline_mod._name_identity(
        (
            func.__module__,
            func.__qualname__,
            getattr(func, "_pypeline_factory_args", None),
            closure_ns,
            getattr(func, "__annotations__", {}),
        )
    )


def _canonical_func_name(
    func,
    closure_ns,
    module_globals=None,
    _seen=None,
    _depth=0,
    collapse=True,
    user_names=True,
):
    """Return a canonical name for a factory-produced closure, or None for top-level functions.

    Factory closures have '.<locals>.' in __qualname__. The canonical name is:

        <inner_func_name>_<param1>_<val1>_<param2>_<val2>_..._s<identity12>

    The suffix hashes typed arguments, closure values and resolved annotations.
    This is an internal backend key; EmissionNames renders VHDL separately.

    <inner_func_name> is the innermost returned function name (mirrors how
    @struct uses the inner class name, not the factory name), and params are
    emitted in the factory's own DECLARATION order (not alphabetical) so the
    most identifying parameter -- typically the first one, e.g. `func`/
    `data_t` -- leads, with flags trailing.

    Two ways a parameter's value is found, tried in order:

    1. **Real captured factory arguments** (preferred): `func._pypeline_factory_args`,
       populated at @hw_func/@wires/@MAIN decoration time by
       pypeline.capture_factory_args walking the live call stack. Covers
       EVERY parameter the factory declares, including ones fully consumed
       before the closure is returned (e.g. make_fifo(data_t, depth, mode)
       reducing depth/mode to a `capacity` local that alone survives into
       the closure) -- closure-cell introspection can never see those.
    2. **Closure-cell introspection** (fallback, used when `func` was never
       @hw_func-wrapped -- e.g. a plain nested def reached only via
       _callable_canonical_name's generic recursion): only closure variables
       whose names match a declared factory parameter are used; a parameter
       consumed by the factory (absent from the closure) is represented by
       hashing the *derived* closure vars instead and labeling the term with
       the param name -- a strictly weaker signal than case 1, since the
       hash isn't guaranteed to change when the missing param's value does.

    Each parameter value is encoded via pypeline.encode_param_value (C type/
    struct/enum -> canonical type name; int/bool -> value string; str/float/
    dict/IntEnum member -> a readable encoding; list/tuple -> recursively
    encoded and joined; anything else -> a labeled digest of its typed
    snapshot, so encoding never raises), except a callable value, which
    uses _callable_canonical_name for a readable, hierarchical name that
    recurses into the callable's own factory-closure naming if applicable.

    If the full name exceeds _MAX_MANGLE_NAME_LEN it is collapsed via
    _collapse_overflow_name (truncated-but-readable prefix + hash of the full
    name), not discarded entirely.

    _seen/_depth thread cycle/depth guards through to _callable_canonical_name
    for callable-valued closure params (mutual recursion); callers outside this
    module never need to pass them.

    collapse=False returns the FULL, uncollapsed name even past
    _MAX_MANGLE_NAME_LEN -- used by _elaborate_live_func to populate
    parser_state.pypeline_name_full for SYN's name_index.log, so a collapsed
    name's hash is always decodable from the build's own output. Only applies
    to THIS call's own collapse decision, not to nested calls the callable-
    valued-param branch makes into its own recursion -- those still collapse
    normally (a nested callable's own name, if collapsed, is independently
    decodable via its own FuncLogicLookupTable entry).

    A function given @hw_func(name=...) gets "<name>_s<digest of the key
    above>" instead; user_names=False returns the key above (for the name
    index's "replaces" column).
    """

    def _finish(full, fallback_prefix):
        # Readable parameter encodings alone are not identity: sanitization,
        # different defining factories, or equal-looking values can alias.
        # Use a typed snapshot, independent of presentation and call order.
        specialization = _specialization_identity(func, closure_ns)
        full += "_s" + _pypeline_mod._name_digest(specialization)
        user_name = getattr(func, "_pypeline_user_name", None) if user_names else None
        if user_name is not None:
            # A user name replaces the readable part; the digest of the key
            # the function would have had keeps specializations apart and
            # changes exactly when that key would (see pypeline._named_key)
            return _pypeline_mod._named_key(
                user_name, _collapse_overflow_name(full, fallback_prefix)
            )
        return full if not collapse else _collapse_overflow_name(full, fallback_prefix)

    def _stable_val_repr(v):
        # Deterministic per-value encoding for the LEGACY closure-hash
        # branches below only (case 2's "factory param absent from closure"
        # and "factory not found" hash fallbacks) -- NOT raw repr(v): closure
        # cells routinely hold callables/factory closures whose default repr
        # embeds a memory address, which would change the hash -- and
        # therefore this entity's canonical name -- on every design
        # re-execution. The AUTO_PIPELINE .latency pin-and-confirm loop
        # re-executes the design in-process and matches funcs across passes
        # by these names, so they must be a pure function of the design
        # source.
        if isinstance(v, type):
            return getattr(v, "_pypeline_ctype_name", str(v))
        if isinstance(v, (bool, int, str)) or v is None:
            return repr(v)
        if isinstance(v, (list, tuple)):
            return "[" + ",".join(_stable_val_repr(e) for e in v) + "]"
        if isinstance(v, dict):
            return (
                "{"
                + ",".join(
                    f"{_stable_val_repr(k)}:{_stable_val_repr(v[k])}"
                    for k in sorted(v, key=repr)
                )
                + "}"
            )
        if callable(v):
            return _callable_canonical_name(v, module_globals, _seen, _depth + 1)
        return _pypeline_mod._name_identity(v)

    def _encode_one(var_name, val):
        if callable(val) and not isinstance(val, type):
            # Readable, hierarchical name reflecting the callable's own
            # module/function nesting (recursing into its own factory-closure
            # naming if applicable) -- see _callable_canonical_name.
            return (
                f"{var_name}_"
                f"{_callable_canonical_name(val, module_globals, _seen, _depth + 1)}"
            )
        return f"{var_name}_{encode_param_value(val)}"

    if ".<locals>." not in func.__qualname__:
        return None
    parts = func.__qualname__.split(".<locals>.")
    inner_func_name = _sanitize_vhdl_name(
        parts[-1]
    )  # e.g. "stream_auto_pipeline" — used as the name base

    # ── Preferred path: real captured factory-argument values ──────────────
    factory_args = getattr(func, "_pypeline_factory_args", None)
    if factory_args:
        name_parts = [_encode_one(k, v) for k, v in factory_args.items()]
        full = inner_func_name + ("_" + "_".join(name_parts) if name_parts else "")
        return _finish(full, inner_func_name)

    # ── Fallback: legacy closure-cell introspection (func was never
    # @hw_func/@wires/@MAIN-wrapped, so no live-frame capture happened) ────

    # Collect parameter names, in DECLARATION order, from each factory in the
    # qualname chain. None means "factory not found"; empty list means
    # "0-param factory".
    factory_param_names = None
    if module_globals is not None:
        outermost_func = module_globals.get(parts[0])
        if callable(outermost_func) and hasattr(outermost_func, "__code__"):
            n = outermost_func.__code__.co_argcount
            factory_param_names = list(outermost_func.__code__.co_varnames[:n])
            # Middle factories in the chain may be in the closure as callables.
            for middle_name in parts[1:-1]:
                middle_func = closure_ns.get(middle_name)
                if callable(middle_func) and hasattr(middle_func, "__code__"):
                    m = middle_func.__code__.co_argcount
                    for pname in middle_func.__code__.co_varnames[:m]:
                        if pname not in factory_param_names:
                            factory_param_names.append(pname)

    if factory_param_names is None:
        # Factory not found — fall back to all closure vars (legacy), sorted
        # for determinism (no declaration-order info is available here).
        name_parts = [_encode_one(k, closure_ns[k]) for k in sorted(closure_ns.keys())]
        full = inner_func_name + ("_" + "_".join(name_parts) if name_parts else "")
        return _finish(full, inner_func_name)

    if not factory_param_names:
        # 0-param factory — name is just the inner function name, no suffix.
        return _finish(inner_func_name, inner_func_name)

    found_params = {k: v for k, v in closure_ns.items() if k in factory_param_names}
    missing_params = [p for p in factory_param_names if p not in found_params]

    if not found_params:
        # ALL factory params were consumed/derived — hash all closure vars.
        # e.g. make_vga_timing(spec=VGA_640_480) → inner_name_spec_a1b2c3d4
        closure_repr = repr(
            sorted((k, _stable_val_repr(v)) for k, v in closure_ns.items())
        ).encode()
        h = hashlib.sha256(closure_repr).hexdigest()[:8]
        param_suffix = "_".join(factory_param_names)  # declaration order
        full = inner_func_name + "_" + param_suffix + "_" + h
        return _finish(full, inner_func_name)

    # SOME params found, in declaration order; params consumed by the
    # factory (not in closure) are represented by hashing the derived
    # closure vars — e.g. make_stream_auto_pipeline(func, MAX_IN_FLIGHT) where
    # 'func' is absent from stream_auto_pipeline's closure but its effects appear
    # in in_stream_t, out_stream_t, auto_pipelined_func, etc.
    name_parts = [
        _encode_one(name, found_params[name])
        for name in factory_param_names
        if name in found_params
    ]
    if missing_params:
        derived_ns = {
            k: v for k, v in closure_ns.items() if k not in factory_param_names
        }
        derived_repr = repr(
            sorted((k, _stable_val_repr(v)) for k, v in derived_ns.items())
        ).encode()
        missing_hash = hashlib.sha256(derived_repr).hexdigest()[:8]
        for mp in missing_params:  # declaration order
            name_parts.append(f"{mp}_{missing_hash}")

    full = inner_func_name + ("_" + "_".join(name_parts) if name_parts else "")
    return _finish(full, inner_func_name)


def _loc_str(src_file, node):
    file_base = LOGIC.SRC_FILE_NAME_PART(src_file)
    end_lineno = getattr(node, "end_lineno", None)
    # Single-line nodes (the common case) omit "_elN" -- it's always equal to
    # "_lN" and was pure repetition (e.g. "_py_l108_c13_el108_ec44" repeats
    # "108"), bloating every level of every hierarchy path. end_col_offset is
    # kept unconditionally, so uniqueness is unaffected: two distinct
    # single-line nodes can't share (line, col, end_col) without being the
    # same source span, and a genuine multiline node still gets its "_elN"
    # (see the _loc_str multiline-instance-collision regression this guards).
    end_line = (
        f"_el{end_lineno}" if end_lineno is not None and end_lineno != node.lineno else ""
    )
    end_col = (
        f"_ec{node.end_col_offset}"
        if hasattr(node, "end_col_offset") and node.end_col_offset is not None
        else ""
    )
    return f"{file_base}_l{node.lineno}_c{node.col_offset}{end_line}{end_col}"


def _inst_name(op_full_name, src_file, node):
    return f"{_sanitize_vhdl_name(op_full_name)}[{_loc_str(src_file, node)}]"


def _port_wire(inst, port):
    return f"{inst}{LOGIC.SUBMODULE_MARKER}{port}"


def _py_str_to_c_quoted(s):
    """Convert an already-Python-unescaped string (e.g. one built internally by
    _elab_sim_print_stmt) into the raw-quoted-with-C-escapes form
    LOGIC.PRTINTF_STRING_TO_FORMATS / VHDL.C_CONST_STR_TO_VHDL_CONST_STR expect --
    i.e. what a pycparser string-constant .value would contain for the equivalent C source
    literal (surrounding quotes kept, real control chars re-escaped to literal two-char
    backslash sequences)."""
    out = (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return '"' + out + '"'


def _alias(var_name, src_file, node):
    return f"{var_name}_{_loc_str(src_file, node)}"


def _strip_array_brackets(type_str):
    """Replace array brackets with '_' so a C type string is safe to
    interpolate into a VHDL entity/component name (e.g. 'uint1_t[16]' ->
    'uint1_t_16'). Mirrors LOGIC.BUILD_FUNC_NAME's identical
    .replace("[", "_").replace("]", "") for the classic C-dialect frontend."""
    return type_str.replace("[", "_").replace("]", "")


def _unary_func_name(op_name, typ):
    return (
        f"{LOGIC.UNARY_OP_LOGIC_NAME_PREFIX}_{op_name}_"
        f"{_strip_array_brackets(typ)}"
    )


def _bin_func_name(op_name, l_type, r_type, parser_state=None):
    name = (
        f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{op_name}_"
        f"{_strip_array_brackets(l_type)}_{_strip_array_brackets(r_type)}"
    )
    if parser_state is not None:
        # See the pypeline_builtin_op_info note in PARSE_FILE: AUTO_FSM needs the
        # (op, operand types) of a built-in operator to ask the soft-operator
        # library for a decomposable equivalent, and reading that back out of
        # the name would be re-deriving a formatting decision.
        # NOTE: store the ORIGINAL (unsanitized) l_type/r_type here, not the
        # bracket-stripped name components -- AUTO._soft_equivalent_callable
        # (AUTO_FSM.py:1061) reads this back out to ask the soft-operator
        # library for a decomposable equivalent, and needs the true C type.
        getattr(parser_state, "pypeline_builtin_op_info", {}).setdefault(
            name, (op_name, [l_type, r_type])
        )
    return name


# ─────────────────────────────────────────────
# VHDL identifier safety
# ─────────────────────────────────────────────

# The set and the two name functions below live in pypeline.py, which
# validates user names= and names @MAINs without the compiler.
_VHDL_RESERVED_WORDS = _pypeline_mod._VHDL_RESERVED_WORDS
_sanitize_vhdl_name = _pypeline_mod.sanitize_vhdl_name
HW_FUNC_NAME = _pypeline_mod._hw_func_name


def _sanitize_ref_tok(tok):
    """Sanitize a ref_toks token if it's a struct field name (str); array indices
    (int) and variable-index AST nodes pass through unchanged. Struct field names
    must be VHDL-legal since they become VHDL record field names in generated code
    (struct_to_field_type_dict keys) -- applied consistently everywhere a field name
    is turned into a ref_toks token so lookups stay in sync with registration."""
    return _sanitize_vhdl_name(tok) if isinstance(tok, str) else tok


_HW_OP_TO_ARITH_OP = {
    LOGIC.BIN_OP_PLUS_NAME: "add",
    LOGIC.BIN_OP_MINUS_NAME: "sub",
    LOGIC.BIN_OP_MULT_NAME: "mul",
    LOGIC.BIN_OP_INFERRED_MULT_NAME: "mul",
}


def _arith_output_type(op_name, eff_l_type, eff_r_type, result_signed):
    """C type string for full-precision arithmetic output. Delegates to pypeline."""
    return str(
        _arith_output_ctype(
            _HW_OP_TO_ARITH_OP.get(op_name, "div"),
            eff_l_type,
            eff_r_type,
            result_signed,
        )
    )


def _infer_const_ctype(val):
    """Minimum bit-accurate C type for an integer literal."""
    if isinstance(val, bool) or val in (0, 1):
        return LOGIC.BOOL_C_TYPE
    if val > 1:
        return f"uint{val.bit_length()}_t"
    bits = max(1, (-val - 1).bit_length() + 1)
    return f"int{bits}_t"


def _const_ref_rd_func_name(
    output_c_type, base_c_type, ref_toks, covering_ref_toks_list
):
    """Build CONST_REF_RD func name. Only the prefix matters for backend recognition."""
    func_name = LOGIC.CONST_REF_RD_FUNC_NAME_PREFIX
    func_name += "_" + output_c_type.replace("[", "_").replace("]", "")
    func_name += "_" + base_c_type.replace("[", "_").replace("]", "")
    for tok in ref_toks[1:]:
        func_name += "_" + _ref_tok_str(tok)
    input_str = _covering_ref_toks_str(covering_ref_toks_list)
    h = hashlib.md5(input_str.encode()).hexdigest()[: LOGIC.C_AST_NODE_HASH_LEN]
    func_name += "_" + h
    return func_name


def _var_ref_rd_func_name(output_c_type, base_c_type, ref_toks, covering_ref_toks_list):
    """Build VAR_REF_RD func name. Variable index positions encoded as '_VAR'."""
    func_name = LOGIC.VAR_REF_RD_FUNC_NAME_PREFIX
    func_name += "_" + output_c_type.replace("[", "_").replace("]", "")
    func_name += "_" + base_c_type.replace("[", "_").replace("]", "")
    for tok in ref_toks[1:]:
        func_name += "_VAR" if _is_var_tok(tok) else "_" + str(tok)
    input_str = _covering_ref_toks_str(covering_ref_toks_list)
    h = hashlib.md5(input_str.encode()).hexdigest()[: LOGIC.C_AST_NODE_HASH_LEN]
    func_name += "_" + h
    return func_name


# ─────────────────────────────────────────────
# Generated VHDL names (emission)
# ─────────────────────────────────────────────
# pypeline._NameInfo descriptions become VHDL identifiers here, once per
# elaborated build (see docs/PY_TO_LOGIC_DESIGN.md#generated-vhdl-names).


class EmissionNames:
    """One immutable base mapping and an emission memo per elaborated build."""

    def __init__(self, descriptions, protected=(), reserved=()):
        self.descriptions = descriptions
        self.protected = set(protected)
        protected_lower = {name.lower() for name in self.protected | set(reserved)}
        candidates = {}
        self.bases = {}
        for raw, infos in sorted(descriptions.items()):
            info = min(infos, key=lambda n: (n.module, n.qualname, n.source, n.line))
            name = info.render(_pypeline_mod._NAME_BASE_LIMIT)
            candidates.setdefault(name.lower(), []).append((raw, name, info))
        for group in candidates.values():
            for raw, name, info in group:
                if len(group) > 1 or name.lower() in protected_lower:
                    name = _pypeline_mod._shorten_name(
                        name + "_h" + _pypeline_mod._name_digest(raw),
                        _pypeline_mod._NAME_BASE_LIMIT,
                        raw,
                    )
                self.bases[raw] = name
        self.memo = {}
        self.full = {}
        self.outputs = set(self.bases.values()) | self.protected
        # A composed helper name can embed a type and/or a function name.
        # Include emitted bases as protected matches to make rendering
        # idempotent when GET_ENTITY_NAME already formatted a reference.
        keys = set(self.bases) | self.outputs
        self.pattern = (
            re.compile(
                r"(?<![A-Za-z0-9])(?:"
                + "|".join(
                    re.escape(k) for k in sorted(keys, key=lambda k: (-len(k), k))
                )
                + r")(?![A-Za-z0-9])"
            )
            if keys
            else None
        )

    def identifier(self, raw):
        if raw in self.protected or raw in self.outputs:
            return raw
        if raw in self.memo:
            return self.memo[raw]
        full = (
            self.pattern.sub(
                lambda m: m[0] if m[0] in self.outputs else self.bases[m[0]], raw
            )
            if self.pattern
            else raw
        )
        result = _pypeline_mod._shorten_name(full)
        self.memo[raw] = result
        self.outputs.add(result)
        if result != raw or re.search(r"_[0-9]+CLK_[0-9a-f]+", raw):
            self.full[result] = (raw, full)
        return result

    def text(self, text):
        return VHDL.VHDL_TOKEN_RE.sub(
            lambda m: self.identifier(m[0]) if m[0][0].isalpha() else m[0], text
        )

    def source_comment(self, raw):
        infos = self.descriptions.get(raw, ())
        lines = []
        for info in sorted(infos, key=lambda n: (n.source, n.line, n.qualname)):
            source = DISPLAY_SOURCE(info.source)
            lines.append(
                f"-- Python: {info.module}.{info.qualname} ({source}:{info.line})"
            )
            lines.append(f"-- Specialization: {info.render(user=False)}")
        return "\n".join(lines) + ("\n" if lines else "")


# ─────────────────────────────────────────────
# Bit manipulation Logic() registration
# ─────────────────────────────────────────────


def _register_bit_manip_logic(
    func_name, port_names, input_types, output_type, parser_state
):
    """Register a bit manipulation built-in in FuncLogicLookupTable.
    Idempotent — no-op if func_name is already registered.
    Marks the logic as is_vhdl_func=True and is_new_style_bit_manip=True.
    Returns the registered Logic().
    """
    if func_name not in parser_state.FuncLogicLookupTable:
        logic = LOGIC.Logic()
        logic.func_name = func_name
        for port_name, c_type in zip(port_names, input_types):
            logic.inputs.append(port_name)
            logic.wire_to_c_type[port_name] = c_type
        logic.outputs.append(LOGIC.RETURN_WIRE_NAME)
        logic.wire_to_c_type[LOGIC.RETURN_WIRE_NAME] = output_type
        logic.is_vhdl_func = True
        logic.is_new_style_bit_manip = True
        parser_state.FuncLogicLookupTable[func_name] = logic
    return parser_state.FuncLogicLookupTable[func_name]


def _record_bit_manip_render(parser_state, func_name, builtin, consts=()):
    """Remember which Python construct produced a bit-manip entity.

    The entity name encodes widths and constant positions but not WHICH
    primitive made it -- `uint8_uint1_3` could be a bit-slice assign or a
    bit_assign() call, and `int16_0_0` is a bit read. AUTO_FSM has to re-emit
    these as Python source when it decomposes a function (soft adders are
    mostly bit reads and bit_assigns), and guessing from the name is not
    something a code generator should be doing. See the pypeline_bit_manip_info
    note in PARSE_FILE. First writer wins, matching the idempotent registration
    above.
    """
    getattr(parser_state, "pypeline_bit_manip_info", {}).setdefault(
        func_name, (builtin, tuple(consts))
    )


# ─────────────────────────────────────────────
# Logic() wire helpers
# ─────────────────────────────────────────────


def _add_wire(logic, wire_name, c_type):
    logic.wires.add(wire_name)
    logic.wire_to_c_type[wire_name] = c_type


def _connect(logic, driver, driven):
    logic.wire_driven_by[driven] = driver
    logic.wire_drives.setdefault(driver, set()).add(driven)


def _add_submodule_instance(
    logic,
    inst_name,
    func_name,
    input_ports,
    output_wire=None,
    output_type=None,
    ast_node=None,
    src_file=None,
):
    """Shared wiring bookkeeping for all submodule instance types.
    input_ports: list of (port_name, driver_wire, port_type)
    ast_node may be None for programmatically-built Logic() internals.
    output_wire/output_type may be None for a void builtin instance (e.g. sim_print's
    printf submodule) -- no return_output wire is declared in that case.
    """
    if inst_name in logic.submodule_instances:
        raise ElaborationError(
            f"Duplicate submodule instance name '{inst_name}' in '{logic.func_name}'. "
            f"Existing: {logic.submodule_instances[inst_name]}, new: {func_name}"
        )
    logic.submodule_instances[inst_name] = func_name
    if ast_node is not None:
        logic.submodule_instance_to_source_origins[inst_name] = {
            (
                src_file,
                ast_node.lineno,
                ast_node.col_offset,
                getattr(ast_node, "end_lineno", ast_node.lineno),
                getattr(ast_node, "end_col_offset", None),
            )
        }
        logic.submodule_instance_to_ast_meta[inst_name] = LOGIC.ASTMeta(
            src_file=src_file,
            line=ast_node.lineno,
            col=ast_node.col_offset,
            end_col=getattr(ast_node, "end_col_offset", None),
            raw=ast_node,
        )
    logic.submodule_instance_to_input_port_names[inst_name] = [
        p[0] for p in input_ports
    ]
    for port_name, driver_wire, port_type in input_ports:
        port_wire = _port_wire(inst_name, port_name)
        _add_wire(logic, port_wire, port_type)
        _connect(logic, driver_wire, port_wire)
    if output_wire is not None:
        _add_wire(logic, output_wire, output_type)


# ─────────────────────────────────────────────
# VAR_REF_RD Logic() builder helpers
# ─────────────────────────────────────────────


def _build_binary_mux_tree(
    logic, leaves, select_wire, select_type, leaf_type, counter, elaborator=None
):
    """Recursively build a trimmed binary mux tree.

    Splits at largest pow2 < n so left is a complete binary tree.
    Absolute bit extraction works correctly for all subtree index ranges.

    leaf_type:   C type of each leaf wire (scalar type at this mux level).
    counter:     mutable [int] for unique internal instance naming.
    elaborator:  the FuncElaborator (self) building the enclosing VAR_REF_RD
                 def, if any -- needed to resolve a user-registered MUX impl
                 (pypeline.register_mux_impl) into a real Logic() entity.
                 None means "fall back to the built-in inferred MUX", same as
                 before this parameter existed.
    Returns output wire name.
    """
    n = len(leaves)
    assert n >= 1
    if n == 1:
        return leaves[0]

    split = _largest_pow2_leq(n)
    bit_pos = split.bit_length() - 1

    # ── bit extraction: uint<N>_<bit>_<bit>(x) -> uint1_t ──
    sel_prefix = select_type.replace("_t", "")
    bit_func = f"{sel_prefix}_{bit_pos}_{bit_pos}"
    if elaborator is not None:
        _record_bit_manip_render(
            elaborator.parser_state, bit_func, "__slice__", (bit_pos, bit_pos)
        )
    bit_inst = f"{bit_func}[var_ref_internal_{counter[0]}]"
    counter[0] += 1
    bit_wire = _port_wire(bit_inst, LOGIC.RETURN_WIRE_NAME)
    _add_submodule_instance(
        logic,
        bit_inst,
        bit_func,
        [("x", select_wire, select_type)],
        bit_wire,
        LOGIC.BOOL_C_TYPE,
        None,
        None,
    )

    left_wire = _build_binary_mux_tree(
        logic, leaves[:split], select_wire, select_type, leaf_type, counter, elaborator
    )
    right_wire = _build_binary_mux_tree(
        logic, leaves[split:], select_wire, select_type, leaf_type, counter, elaborator
    )

    # MUX(bit, right, left): bit=1 -> index >= split -> select right
    mux_impl = None
    if elaborator is not None:
        import pypeline as _pypeline

        mux_impl = _pypeline._mux_registry.get(leaf_type)
        if mux_impl is None:
            mux_impl = _pypeline._resolve_generic_mux(leaf_type)
        if mux_impl is _pypeline.INFERRED:
            mux_impl = None

    if mux_impl is not None:
        callee_def = elaborator._resolve_registered_impl(mux_impl, None)
        mux_inst = f"{callee_def.func_name}[var_ref_internal_{counter[0]}]"
        counter[0] += 1
        mux_output = _port_wire(mux_inst, LOGIC.RETURN_WIRE_NAME)
        input_ports = list(
            zip(
                callee_def.inputs,
                [bit_wire, right_wire, left_wire],
                [LOGIC.BOOL_C_TYPE, leaf_type, leaf_type],
            )
        )
        _add_submodule_instance(
            logic,
            mux_inst,
            callee_def.func_name,
            input_ports,
            mux_output,
            leaf_type,
            None,
            None,
        )
        return mux_output

    mux_suffix = leaf_type.replace("[", "_").replace("]", "")
    mux_func = f"{LOGIC.MUX_LOGIC_NAME}_{mux_suffix}"
    mux_inst = f"{mux_func}[var_ref_internal_{counter[0]}]"
    counter[0] += 1
    mux_output = _port_wire(mux_inst, LOGIC.RETURN_WIRE_NAME)
    _add_submodule_instance(
        logic,
        mux_inst,
        mux_func,
        [
            ("cond", bit_wire, LOGIC.BOOL_C_TYPE),
            ("iftrue", right_wire, leaf_type),
            ("iffalse", left_wire, leaf_type),
        ],
        mux_output,
        leaf_type,
        None,
        None,
    )
    return mux_output


def _emit_internal_const_ref_rd(
    logic, internal_ref_toks, port_name, port_type, parser_state, counter
):
    """Emit a CONST_REF_RD inside a programmatically-built Logic() object.
    internal_ref_toks: path with covering port name as base, e.g. ("ref_toks_0", 0, "dim", 1)
    Returns the output wire name.
    """
    leaf_type = _ref_toks_to_ctype(internal_ref_toks, port_type, parser_state)
    crd_func = _const_ref_rd_func_name(
        leaf_type, port_type, internal_ref_toks, [internal_ref_toks[:1]]
    )
    crd_inst = f"{crd_func}[internal_{counter[0]}]"
    counter[0] += 1
    leaf_wire = _port_wire(crd_inst, LOGIC.RETURN_WIRE_NAME)
    _add_submodule_instance(
        logic,
        crd_inst,
        crd_func,
        [("ref_toks_0", port_name, port_type)],
        leaf_wire,
        leaf_type,
        None,
        None,
    )
    logic.ref_submodule_instance_to_ref_toks[crd_inst] = internal_ref_toks
    logic.ref_submodule_instance_to_input_port_driven_ref_toks[crd_inst] = [
        internal_ref_toks[:1]
    ]
    return leaf_wire


def _build_var_ref_rd_logic(
    func_name,
    c_type,
    base_type,
    ref_toks,
    covering_wires,
    var_dim_info,
    parser_state,
    elaborator=None,
):
    """Build the Logic() object for a VAR_REF_RD function definition.

    Conceptual structure (matching spec pseudo-code):
      Step 1 - Extract scalar leaf wires from covering inputs via CONST_REF_RDs.
               These correspond to the cells of:
               interm: leaf_scalar_type [D0][D1]...[output_leaf_count]
               where Di are variable dimension sizes and output_leaf_count comes
               from the scalar leaf count of the output type c_type.

      Step 2 - Mux trees: one per variable dimension.
               stride = product(later_var_dim_sizes) * output_leaf_count
               For each group: binary tree reduces Di inputs to 1 output.
               After all dims: output_leaf_count wires remain.

      Step 3 - If scalar output: direct connect.
               If compound output: assemble scalar wires into c_type via CONST_REF_RD.

    var_dim_info: list of (dim_size, select_type, _index_wire) in ref_toks order
    covering_wires: ordered dict  covering_ref_toks -> (call_site_wire, port_type)
    """
    logic = LOGIC.Logic()
    logic.func_name = func_name

    # ── covering input ports (ref_toks_i) ──
    covering_port_info = {}  # cov_ref_toks -> (port_name, port_type)
    for i, (cov_ref_toks, (_, cov_typ)) in enumerate(covering_wires.items()):
        port_name = f"ref_toks_{i}"
        logic.inputs.append(port_name)
        _add_wire(logic, port_name, cov_typ)
        covering_port_info[cov_ref_toks] = (port_name, cov_typ)

    # ── variable index input ports (var_dim_i) ──
    var_dim_ports = []  # (dim_size, port_name, select_type)
    for i, (dim_size, select_type, _) in enumerate(var_dim_info):
        port_name = f"var_dim_{i}"
        logic.inputs.append(port_name)
        _add_wire(logic, port_name, select_type)
        var_dim_ports.append((dim_size, port_name, select_type))

    # ── output port ──
    logic.outputs.append(LOGIC.RETURN_WIRE_NAME)
    _add_wire(logic, LOGIC.RETURN_WIRE_NAME, c_type)

    # ── output leaf info ──
    output_leaf_count, output_leaf_paths, output_leaf_types = _get_output_leaf_info(
        c_type, parser_state
    )

    # ── Step 1: extract concrete leaf wires via CONST_REF_RD ──
    all_concrete_leaves = _get_var_ref_leaves(ref_toks, base_type, parser_state)
    counter = [0]
    leaf_wires = []

    for concrete_leaf in all_concrete_leaves:
        covering_port = None
        # covering_port_info is ordered oldest-first (matching port declaration
        # order / _temporal_sort_covering_wires' contract). Select the NEWEST
        # (last) match so a more specific, more recent write is not shadowed
        # by a broader, older one that happens to also cover this leaf --
        # mirrors _find_covering_wire's own newest-first alias walk.
        for cov_ref_toks, (port_name, port_type) in reversed(
            list(covering_port_info.items())
        ):
            if _var_ref_toks_covers(cov_ref_toks, concrete_leaf):
                covering_port = (cov_ref_toks, port_name, port_type)
                break
        if covering_port is None:
            raise ElaborationError(f"No covering port for leaf {concrete_leaf}")

        cov_ref_toks, port_name, port_type = covering_port
        # _var_alias_internal_path handles both concrete covering wires (just a suffix)
        # and variable alias covering wires (concrete values at AST node positions)
        internal_path = _var_alias_internal_path(cov_ref_toks, concrete_leaf)
        internal_ref_toks = (port_name,) + internal_path

        if len(internal_ref_toks) == 1:
            leaf_wire = port_name
        else:
            leaf_wire = _emit_internal_const_ref_rd(
                logic, internal_ref_toks, port_name, port_type, parser_state, counter
            )
        leaf_wires.append(leaf_wire)

    # ── Step 2: mux tree per variable dimension ──
    var_dim_sizes = [d[0] for d in var_dim_ports]
    current_wires = leaf_wires

    for dim_i, (dim_size, port_name, select_type) in enumerate(var_dim_ports):
        remaining_var = var_dim_sizes[dim_i + 1 :]
        stride = output_leaf_count
        for s in remaining_var:
            stride *= s

        n_groups = stride
        next_wires = []
        for group_idx in range(n_groups):
            leaf_type_for_group = output_leaf_types[group_idx % output_leaf_count]
            group = [current_wires[k * stride + group_idx] for k in range(dim_size)]
            result = _build_binary_mux_tree(
                logic, group, port_name, select_type, leaf_type_for_group, counter, elaborator
            )
            next_wires.append(result)
        current_wires = next_wires

    assert (
        len(current_wires) == output_leaf_count
    ), f"Expected {output_leaf_count} wires after mux trees, got {len(current_wires)}"

    # ── Step 3: connect / assemble output ──
    if _is_scalar(c_type, parser_state):
        _connect(logic, current_wires[0], LOGIC.RETURN_WIRE_NAME)
    else:
        DUMMY_OUT = "var_ref_out"
        logic.wire_to_c_type[DUMMY_OUT] = c_type
        input_ports = []
        covering_rts = []
        for k, (leaf_path, leaf_type, leaf_wire) in enumerate(
            zip(output_leaf_paths, output_leaf_types, current_wires)
        ):
            input_ports.append((f"ref_toks_{k}", leaf_wire, leaf_type))
            covering_rts.append(leaf_path)

        asm_func = _const_ref_rd_func_name(c_type, c_type, (DUMMY_OUT,), covering_rts)
        asm_inst = f"{asm_func}[assembly_{counter[0]}]"
        counter[0] += 1
        asm_output = _port_wire(asm_inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            logic, asm_inst, asm_func, input_ports, asm_output, c_type, None, None
        )
        logic.ref_submodule_instance_to_ref_toks[asm_inst] = (DUMMY_OUT,)
        logic.ref_submodule_instance_to_input_port_driven_ref_toks[asm_inst] = (
            covering_rts
        )
        _connect(logic, asm_output, LOGIC.RETURN_WIRE_NAME)

    return logic


def _build_var_ref_assign_logic(
    func_name,
    output_type,
    base_type,
    ref_toks,
    elem_c_type,
    covering_wires,
    var_dim_info,
    parser_state,
):
    """Build the Logic() object for a VAR_REF_ASSIGN function definition.

    Operates at the ELEM level — the type at the end of ref_toks — which may
    be compound (struct, array). MUXes are compound when elem_c_type is compound.
    No special-casing for scalar vs compound.

      Step 1 - CONST_REF_RD extracts old elem (elem_c_type) from each covering input.
      Step 2 - For each concrete elem position:
                 EQ(var_dim_k, concrete_val_k) per variable dim, ANDed → cond
                 MUX_elem_c_type(cond, elem_val, old_elem) → updated elem
      Step 3 - Assemble updated elems into output_type via CONST_REF_RD assembly.

    Port order: elem_val, ref_toks_i ..., var_dim_i ...
    output_type = elem_c_type[var_dim_0][var_dim_1]...
    """
    logic = LOGIC.Logic()
    logic.func_name = func_name

    # ── elem_val input (value being written, type = elem_c_type) ──
    logic.inputs.append("elem_val")
    _add_wire(logic, "elem_val", elem_c_type)

    # ── covering input ports (ref_toks_i) ──
    covering_port_info = {}  # cov_ref_toks -> (port_name, port_type)
    for i, (cov_ref_toks, (_, cov_typ)) in enumerate(covering_wires.items()):
        port_name = f"ref_toks_{i}"
        logic.inputs.append(port_name)
        _add_wire(logic, port_name, cov_typ)
        covering_port_info[cov_ref_toks] = (port_name, cov_typ)

    # ── variable index input ports (var_dim_i) ──
    var_dim_ports = []  # (dim_size, port_name, select_type)
    for i, (dim_size, select_type, _) in enumerate(var_dim_info):
        port_name = f"var_dim_{i}"
        logic.inputs.append(port_name)
        _add_wire(logic, port_name, select_type)
        var_dim_ports.append((dim_size, port_name, select_type))

    # ── output port ──
    logic.outputs.append(LOGIC.RETURN_WIRE_NAME)
    _add_wire(logic, LOGIC.RETURN_WIRE_NAME, output_type)

    # Enumerate concrete positions at elem_c_type level (not decomposed to scalar)
    all_elem_positions, _ = _get_var_ref_elem_positions(
        ref_toks, base_type, parser_state
    )
    counter = [0]

    # ── Step 1: extract old elem wires from covering inputs via CONST_REF_RD ──
    old_elem_wires = {}  # concrete_pos -> wire name of type elem_c_type
    for concrete_pos in all_elem_positions:
        covering_port = None
        # Same newest-first selection contract as _build_var_ref_rd_logic above.
        for cov_ref_toks, (port_name, port_type) in reversed(
            list(covering_port_info.items())
        ):
            if _var_ref_toks_covers(cov_ref_toks, concrete_pos):
                covering_port = (cov_ref_toks, port_name, port_type)
                break
        if covering_port is None:
            raise ElaborationError(f"No covering port for position {concrete_pos}")

        cov_ref_toks, port_name, port_type = covering_port
        internal_path = _var_alias_internal_path(cov_ref_toks, concrete_pos)
        internal_ref_toks = (port_name,) + internal_path

        if len(internal_ref_toks) == 1:
            old_elem_wires[concrete_pos] = port_name
        else:
            old_elem_wires[concrete_pos] = _emit_internal_const_ref_rd(
                logic, internal_ref_toks, port_name, port_type, parser_state, counter
            )

    # ── Step 2: EQ comparators + MUX per concrete elem position ──
    updated_elem_wires = {}  # concrete_pos -> updated wire of type elem_c_type

    for concrete_pos in all_elem_positions:
        pos_key = "_".join(str(t) for t in concrete_pos[1:])

        # Build condition: AND of EQ(var_dim_k, concrete_val_k) per variable dim
        cond_wire = None
        var_dim_i = 0
        for rt_tok, cl_tok in zip(ref_toks[1:], concrete_pos[1:]):
            if not _is_var_tok(rt_tok):
                continue
            dim_port = var_dim_ports[var_dim_i][1]
            dim_type = var_dim_ports[var_dim_i][2]
            var_dim_i += 1

            # Constant wire for the concrete slot value, typed to match the index
            const_name = (
                f"{LOGIC.CONST_PREFIX}{cl_tok}_va_{pos_key}_d{var_dim_i - 1}"
            )
            _add_wire(logic, const_name, dim_type)

            # EQ: var_dim == concrete_val  (same-type comparison, no promotion)
            eq_func = _bin_func_name(LOGIC.BIN_OP_EQ_NAME, dim_type, dim_type)
            eq_inst = f"{eq_func}[va_eq_{pos_key}_d{var_dim_i - 1}]"
            counter[0] += 1
            eq_wire = _port_wire(eq_inst, LOGIC.RETURN_WIRE_NAME)
            _add_submodule_instance(
                logic,
                eq_inst,
                eq_func,
                [("left", dim_port, dim_type), ("right", const_name, dim_type)],
                eq_wire,
                LOGIC.BOOL_C_TYPE,
                None,
                None,
            )

            if cond_wire is None:
                cond_wire = eq_wire
            else:
                and_func = _bin_func_name(
                    LOGIC.BIN_OP_AND_NAME,
                    LOGIC.BOOL_C_TYPE,
                    LOGIC.BOOL_C_TYPE,
                )
                and_inst = f"{and_func}[va_and_{pos_key}_d{var_dim_i - 1}]"
                counter[0] += 1
                and_wire = _port_wire(and_inst, LOGIC.RETURN_WIRE_NAME)
                _add_submodule_instance(
                    logic,
                    and_inst,
                    and_func,
                    [
                        ("left", cond_wire, LOGIC.BOOL_C_TYPE),
                        ("right", eq_wire, LOGIC.BOOL_C_TYPE),
                    ],
                    and_wire,
                    LOGIC.BOOL_C_TYPE,
                    None,
                    None,
                )
                cond_wire = and_wire

        # MUX at elem_c_type level — compound types are fine
        mux_suffix = elem_c_type.replace("[", "_").replace("]", "")
        mux_func = f"{LOGIC.MUX_LOGIC_NAME}_{mux_suffix}"
        mux_inst = f"{mux_func}[va_mux_{pos_key}]"
        counter[0] += 1
        mux_wire = _port_wire(mux_inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            logic,
            mux_inst,
            mux_func,
            [
                ("cond", cond_wire, LOGIC.BOOL_C_TYPE),
                ("iftrue", "elem_val", elem_c_type),
                ("iffalse", old_elem_wires[concrete_pos], elem_c_type),
            ],
            mux_wire,
            elem_c_type,
            None,
            None,
        )
        updated_elem_wires[concrete_pos] = mux_wire

    # ── Step 3: assemble updated elems into output_type ──
    # output_type = elem_c_type[D0][D1]... so enumerate elem positions within it
    DUMMY_OUT = "var_assign_out"
    logic.wire_to_c_type[DUMMY_OUT] = output_type
    output_elem_paths = _get_elem_positions((DUMMY_OUT,), output_type, elem_c_type)

    assert len(all_elem_positions) == len(output_elem_paths), (
        f"VAR_REF_ASSIGN position count mismatch: "
        f"{len(all_elem_positions)} concrete vs {len(output_elem_paths)} output"
    )
    ordered_updated = [updated_elem_wires[pos] for pos in all_elem_positions]

    if len(output_elem_paths) == 1:
        _connect(logic, ordered_updated[0], LOGIC.RETURN_WIRE_NAME)
    else:
        input_ports = []
        for k, (elem_path, elem_wire) in enumerate(
            zip(output_elem_paths, ordered_updated)
        ):
            input_ports.append((f"ref_toks_{k}", elem_wire, elem_c_type))
        asm_func = _const_ref_rd_func_name(
            output_type, output_type, (DUMMY_OUT,), output_elem_paths
        )
        asm_inst = f"{asm_func}[va_assembly_{counter[0]}]"
        counter[0] += 1
        asm_output = _port_wire(asm_inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            logic, asm_inst, asm_func, input_ports, asm_output, output_type, None, None
        )
        logic.ref_submodule_instance_to_ref_toks[asm_inst] = (DUMMY_OUT,)
        logic.ref_submodule_instance_to_input_port_driven_ref_toks[asm_inst] = (
            output_elem_paths
        )
        _connect(logic, asm_output, LOGIC.RETURN_WIRE_NAME)

    return logic


def _reduce_driven_ref_toks(driven, env, parser_state):
    """Reduce a dict of key->(ref_toks, mux_type) to the minimal covering set.

    Two passes, repeated until stable:
      Pass 1 — Completeness: if ALL children of a concrete parent path are present,
               replace them with the parent.
               e.g. ("points",0), ("points",1), ("points",2) → ("points",) for size-3 array.
               e.g. ("rv","x"), ("rv","y") → ("rv",) when rv is a 2-field struct.
               Only applied when the parent path has no variable indices.
               Iterated bottom-up until no further reductions are possible.

      Pass 2 — Prefix coverage: remove any ref_toks A that is covered by a more
               general ref_toks B (B is a shorter prefix of A, or same length with
               B having wildcards where A has concrete values).
               e.g. ("points", i_ast) covers ("points", 0, "dim", 1) → remove latter.

    env: FuncElaborator.env (needed to resolve base variable types)
    parser_state: needed for struct field and array dim lookups.
    """
    current = dict(driven)

    # ── Pass 1: completeness reduction (bottom-up, iterate until stable) ──
    changed = True
    while changed:
        changed = False
        # Group entries by their immediate parent ref_toks (prefix without last token)
        # Key: alias_prefix of parent ref_toks; Value: list of (key, ref_toks, mux_type)
        by_parent: dict = {}
        for key, (ref_toks, mux_type) in current.items():
            if len(ref_toks) <= 1:
                continue  # base variable itself — no parent to merge into
            parent_ref_toks = ref_toks[:-1]
            # Only handle concrete parent paths for now
            # (variable-parent completeness reduction can be added later)
            if _has_variable_index(parent_ref_toks):
                continue
            parent_key = _ref_toks_to_alias_prefix(parent_ref_toks)
            by_parent.setdefault(parent_key, []).append((key, ref_toks, mux_type))

        for parent_key, children in by_parent.items():
            if not children:
                continue
            parent_ref_toks = children[0][1][:-1]
            base_var = parent_ref_toks[0]
            base_entry = env.get(base_var)
            if base_entry is None:
                continue
            _, base_type = base_entry
            parent_type = _ref_toks_to_ctype(parent_ref_toks, base_type, parser_state)

            # Determine the expected set of last-token children
            if _is_array(parent_type):
                dim = _array_first_dim(parent_type)
                expected_last = set(range(dim))
            elif _is_struct(parent_type, parser_state):
                fields = parser_state.struct_to_field_type_dict[parent_type]
                expected_last = set(fields.keys())
            else:
                continue  # scalar parent — no children possible

            # Collect last tokens actually present (concrete only)
            present_last = set()
            for _, ref_toks, _ in children:
                last = ref_toks[-1]
                if not _is_var_tok(last):
                    present_last.add(last)

            if present_last >= expected_last:
                # All children accounted for — replace with parent
                for child_key, _, _ in children:
                    del current[child_key]
                parent_mux_type = parent_type
                current[parent_key] = (parent_ref_toks, parent_mux_type)
                changed = True
                break  # restart outer while loop with updated current

    # ── Pass 2: prefix coverage reduction ──
    # Remove ref_toks A if another ref_toks B is a strictly more general prefix of A.
    keys = list(current.keys())
    to_remove = set()
    for i, ki in enumerate(keys):
        rti, _ = current[ki]
        for j, kj in enumerate(keys):
            if i == j:
                continue
            rtj, _ = current[kj]
            if _var_ref_toks_covers(rtj, rti):
                rtj_more_general = len(rtj) < len(rti) or any(
                    _is_var_tok(bv) and not _is_var_tok(av) for bv, av in zip(rtj, rti)
                )
                if rtj_more_general:
                    to_remove.add(ki)
                    break
    return {k: v for k, v in current.items() if k not in to_remove}


class ElaborationError(Exception):
    pass


def _match_values(pattern, func_name, src_file):
    """Return the value expressions for a case, or an empty list for '_'."""
    try:
        return match_value_nodes(pattern)
    except ValueError as exc:
        arm = exc.args[0]
        hint = ""
        if isinstance(arm, ast.MatchAs) and arm.pattern is None and arm.name:
            hint = f" A bare name captures the value; write the member dotted, 'case state_t.{arm.name}:'."
        raise ElaborationError(
            f"Unsupported match pattern {type(arm).__name__} in func "
            f"'{func_name}' ({src_file}:{arm.lineno}). "
            "Use a value, values joined by |, or _, optionally with a guard." + hint
        ) from None


def _match_covers_enum(enum, cases):
    """An unguarded final member can be the fallback only within its own enum."""
    if not enum or cases[-1][0].guard is not None:
        return False
    covered = set()
    for case, values in cases:
        if not values:  # wildcard
            return False
        for _, val in values:
            if getattr(type(val), "_pypeline_ctype_name", None) != enum.name:
                return False
            if case.guard is None:
                covered.add(val)
    return covered == set(enum.id_to_int_val.values())


def _match_if_chain(subject, cases):
    """Build the equivalent priority chain, preserving locations for instance names.

    An unguarded case with no values to compare (a wildcard, a case a constant
    subject matches, or the last case of an exhaustive enum match) is the
    fallback: it ends the chain, and later cases are unreachable.
    """
    tail = []
    for case, values in reversed(cases):
        if not values and case.guard is None:
            tail = case.body
            continue
        tests = [
            ast.copy_location(
                ast.Compare(left=subject, ops=[ast.Eq()], comparators=[value]), value
            )
            for value in values
        ]
        test = case.guard
        if tests:
            test = (
                tests[0]
                if len(tests) == 1
                else ast.copy_location(
                    ast.BoolOp(op=ast.Or(), values=tests), case.pattern
                )
            )
            if case.guard is not None:
                test = ast.BoolOp(op=ast.And(), values=[test, case.guard])
        branch = ast.If(test=test, body=case.body, orelse=tail)
        tail = [ast.copy_location(branch, case.pattern)]
    return [ast.fix_missing_locations(stmt) for stmt in tail]


def _method_result_struct(owner, method_name, visible_type, parser_state):
    """Return the private compound type carrying a method result and receiver."""
    cache = parser_state.pypeline_method_result_types
    visible_name = _inner_ctype_to_str(visible_type, parser_state)
    key = (owner._pypeline_ctype_name, method_name, visible_name)
    result_t = cache.get(key)
    if result_t is None:
        result_name = f"{owner.__name__}_{method_name}_method_result_t"
        result_t = NamedTuple(
            result_name,
            [("value", visible_type), ("self", owner)],
        )
        result_t.__module__ = owner.__module__
        result_t = _pypeline_mod.struct(result_t)
        cache[key] = result_t
    _register_struct_recursive(result_t, parser_state)
    return result_t


class FuncElaborator:
    def __init__(
        self,
        func_def,
        parser_state,
        src_file,
        module_globals=None,
        module_prefix=None,
        scope_globals=None,
        port_annotations=None,
        context_values=None,
    ):
        self.func_def = func_def
        # Hardware function name: mangled with module prefix for sub-file functions
        # so file_a.main and file_b.main both elaborate without collision.
        self.func_name = HW_FUNC_NAME(module_prefix, func_def.name)
        self.parser_state = parser_state
        self.src_file = src_file
        # module_globals: live Python namespace from executing the design file.
        # Provides N, M, sum_widths etc. for elaboration-time evaluation.
        self.module_globals = module_globals or {}
        # port_annotations: the live function's own __annotations__ (a live
        # closure reached through _elaborate_live_func). Python evaluated them at
        # def time in the enclosing scope, and a name used only in a parameter or
        # return annotation is never captured as a closure cell -- e.g. the
        # factory argument `producer` in `p: producer.pair_t` -- so re-evaluating
        # the annotation's AST here can fail, or resolve that name to some
        # unrelated same-named global. _setup_inputs/_setup_outputs use these
        # resolved values instead (the same objects @hw_func's simulation casts to).
        self.port_annotations = port_annotations or {}
        if context_values is None:
            context_values = _context_values(parser_state)
        self.context_values = dict(context_values)
        self.context_analysis = parser_state.pypeline_context_analysis
        if self.context_analysis is None:
            self.context_analysis = _pypeline_mod.ContextAnalysis(
                parser_state.pypeline_context_target,
                parser_state.pypeline_context_is_sim,
            )
        # scope_globals: only the names Python itself lets this function see (its
        # own module's globals + its closure). module_globals can be wider: a
        # function reached through _elaborate_live_func also gets the top design
        # file's globals merged in. Global wire and module-alias resolution must
        # use this narrower scope (see _resolve_global_wire).
        self.scope_globals = (
            scope_globals if scope_globals is not None else self.module_globals
        )
        self.module_name = self.scope_globals.get("__name__")
        # Whether a name in scope holds a reset or clock a wire is bound to: only
        # then can a bare name hit _refs_bound_wire (a module's wire is checked
        # against parser_state.pypeline_bound_module_wire_names, since a module
        # can also be reached through a value, `MODULES[0].rst`)
        self.scope_has_bound_wires = any(
            isinstance(v, (_Reset, _Clock)) for v in list(self.scope_globals.values())
        )
        # module_prefix: set to the import name (e.g. 'file_a') for functions defined in
        # an imported sub-file. Bare wire names and func names are mangled with this prefix.
        self.module_prefix = module_prefix
        self.logic = LOGIC.Logic()
        self.logic.func_name = self.func_name
        # env: hardware wires — ref_toks env key string -> (wire_name, c_type_str)
        self.env = {}
        # const_env: elaboration-time Python values — name -> plain Python value
        # Untyped variables used as loop counters, index vars, etc. (never hardware wires)
        self.const_env = {}
        # loop_instance_prefix: prepended to every submodule instance name so that
        # instances emitted inside unrolled loop iterations are uniquely named.
        # Nested loops accumulate: "FOR_i_0_FOR_j_2_" etc.
        self.loop_instance_prefix = ""
        # For state_declaration_error: the source line that first binds each
        # hardware name, and whether a runtime match is being elaborated (its
        # last case can need no mux, so no clock enable shows it).
        self._declaration_lines = {}
        self._runtime_match = False
        # VHDL name-safety tracking (populated by _hw_name)
        self._vhdl_names_lower: dict = {}  # safe_name.lower() -> safe_name
        self._mangled_names: set = set()  # python names that have triggered a warning
        # MULTI_CYCLE[...] tag tracking: _MultiCycleTag -> [start_name, end_name]
        self._multi_cycle_pending: dict = {}
        # written_globals: global wire keys this function's body ever appears as a
        # write target for, computed by a side-effect-free pre-scan before any real
        # elaboration happens (see _prescan_written_globals). Lets the very first
        # touch of a global -- whether it's textually a read or a write -- take the
        # write-declaration path (implicit zero-init alias chain, local-variable
        # read-before-write-returns-zero semantics) whenever this function ever
        # writes that wire anywhere in its body, regardless of program order.
        self._written_globals: set = set()

    def _inst(self, op_full_name, node):
        """Build a unique submodule instance name, prepending any active loop prefix."""
        return self.loop_instance_prefix + _inst_name(op_full_name, self.src_file, node)

    def _inline_ctor_name(self, node):
        return (
            INLINE_CTOR_PREFIX
            + self.loop_instance_prefix
            + _loc_str(self.src_file, node)
        )

    def _make_eval_ns(self):
        """Merged namespace for eval(): module globals + current const_env."""
        return {**self.module_globals, **self.const_env}

    def _hw_name(self, python_name: str) -> str:
        """Translate a Python variable name to its VHDL-safe wire name.

        Called at declaration points (function params, annotated assigns, implicit
        assigns, _parse_ref_toks base names that are not global wires).
        - Mangles leading/trailing underscores, double-underscores, reserved words.
        - Emits a stderr warning (once per name per function) when mangling occurs.
        - Raises ElaborationError if sanitized names differ only in case
          (VHDL identifiers are case-insensitive). _setup_inputs also checks
          for exact collisions between parameters.
        """
        safe = _sanitize_vhdl_name(python_name)
        if safe != python_name and python_name not in self._mangled_names:
            self._mangled_names.add(python_name)
            print(
                f"PY_TO_LOGIC warning: in '{self.func_name}': "
                f"variable '{python_name}' is not a legal VHDL identifier; "
                f"auto-mangled to '{safe}'",
                file=sys.stderr,
            )
        safe_lower = safe.lower()
        existing = self._vhdl_names_lower.get(safe_lower)
        if existing is not None and existing != safe:
            raise ElaborationError(
                f"In '{self.func_name}': variable '{python_name}' maps to '{safe}' "
                f"which conflicts with existing wire '{existing}' "
                f"(VHDL identifiers are case-insensitive)"
            )
        self._vhdl_names_lower[safe_lower] = safe
        return safe

    def _reject_hook_call(self, callee, call_node):
        """@initial/@final hooks are run by the tools at the start/end of a
        simulation, never called from hardware."""
        if getattr(callee, "_is_pypeline_hook", False):
            raise ElaborationError(
                f"In '{self.func_name}': '{callee.__name__}()' is an "
                f"@initial/@final hook -- hooks are plain Python the tools run "
                f"once at the start/end of a simulation, and cannot be "
                f"called from hardware code.",
                call_node,
            )

    def _sim_only_callee(self, call_node):
        """The @sim_input/@sim_output function call_node calls, else None.
        Evaluates only the callee expression, never the call."""
        callee = self._try_eval_const(call_node.func)
        return callee if _sim_only_kind(callee) is not None else None

    def _assign_target_is_wire(self, target):
        """True if an assignment target is a module-level wire or a field/element
        of one: `w`, `w.f`, `w[i]`, `mod.w`, `mod.w.f` (mod any expression holding
        a module declaring w) -- the targets a sim-only call may be assigned to."""
        node = target
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            if (
                isinstance(node, ast.Attribute)
                and self._module_wire_key(node.value, node.attr) is not None
            ):
                return True
            node = node.value
        return isinstance(node, ast.Name) and self._resolve_global_wire(node.id) is not None

    def _raise_sim_only_local(self, callee, target, call_node):
        raise ElaborationError(
            _sim_only_call_message(
                self.func_name,
                callee.__name__,
                _sim_only_kind(callee),
                _sim_only_target_desc(target),
            ),
            call_node,
        )

    def _resolve_global_wire(self, bare_name):
        """Return the global_vars key of the Wire/Input/Output that bare_name names
        in this function, else None.

        A bare name is a global wire only inside the module that declares it --
        the same rule native sim follows (it rewrites the names in the function's
        own module __annotations__). global_vars itself is process-wide: checking
        membership there would let a local `valid` in some unrelated helper module
        silently drive the top design file's `valid: Wire[T]`. Covers both the top
        file (bare key) and sub-files (module-prefixed key, e.g. 'arr' ->
        'file_a_arr'), since the registry records whichever key was registered.
        """
        return self.parser_state.pypeline_module_wire_keys.get(
            (self.module_name, bare_name)
        )

    def _wire_module_of(self, holder):
        """The module the expression holder holds, if that module declares global
        wires; else None. A Name is looked up in const_env (a loop variable, a
        local bound to a constant), then in this function's own scope_globals,
        unless it is a hardware local. A chain of attributes and subscripts
        (`MODULES[0]`, `holder.mod`) is evaluated as an elaboration-time constant
        when its root name is one of those."""
        root = holder
        while isinstance(root, (ast.Attribute, ast.Subscript)):
            root = root.value
        if not isinstance(root, ast.Name) or _sanitize_vhdl_name(root.id) in self.env:
            return None
        if root is holder:
            mod = self.const_env.get(root.id, self.scope_globals.get(root.id))
        elif root.id in self.const_env or root.id in self.scope_globals:
            mod = self._try_eval_const(holder)
        else:
            return None
        if (
            isinstance(mod, _types.ModuleType)
            and mod.__name__ in self.parser_state.pypeline_wire_module_names
        ):
            return mod
        return None

    def _module_wire_key(self, holder, attr_name):
        """The global_vars key of wire attr_name of the module the expression
        holder holds (_wire_module_of): `file_a.main_a_out`, `MODULES[0].port`, a
        loop variable's `module.port`. Else None."""
        if attr_name not in self.parser_state.pypeline_module_wire_names:
            return None
        mod = self._wire_module_of(holder)
        if mod is None:
            return None
        # Keyed by the module that declares the wire, so I/O wires (registered
        # without a module prefix) resolve too -- but only through their own module.
        keys = self.parser_state.pypeline_module_wire_keys
        return keys.get((mod.__name__, attr_name))

    def _refs_hw_local(self, node):
        """True if the expression reads a name that is a declared hardware local.

        Such a name must never be resolved out of module_globals/const_env: the
        hardware local shadows them, exactly as in _elab_name's env-first lookup
        and in native sim (which just runs the body as Python).
        """
        bound = names_bound_inside(node)
        return any(
            isinstance(sub, ast.Name)
            and isinstance(sub.ctx, ast.Load)
            and sub.id not in bound
            and _sanitize_vhdl_name(sub.id) in self.env
            for sub in ast.walk(node)
        )

    def _refs_bound_wire(self, node):
        """True if the expression reads a global wire whose module global holds
        what it is bound to (`rst: Input[uint1_t] = make_reset()`, a clock pin):
        eval() would see that Python object -- `if rst:` would fold to always
        true -- where the name means the wire. The module of `holder.rst` may be
        held in any value (`MODULES[0].rst`, a loop variable)."""
        bound_attrs = self.parser_state.pypeline_bound_module_wire_names
        if not self.scope_has_bound_wires and not bound_attrs:
            return False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                value = self.scope_globals.get(sub.id)
                if isinstance(value, (_Reset, _Clock)) and (
                    self._resolve_global_wire(sub.id) is not None
                ):
                    return True
            elif (
                isinstance(sub, ast.Attribute)
                and sub.attr in bound_attrs
                and self._module_wire_key(sub.value, sub.attr) is not None
            ):
                mod = self._wire_module_of(sub.value)
                if isinstance(getattr(mod, sub.attr, None), (_Reset, _Clock)):
                    return True
        return False

    def _try_eval_const(self, node, allow_hw_shadow=False):
        """Try to evaluate an AST expression as a plain Python elaboration-time value.
        Returns the Python value if successful, None if it involves hardware wires
        or fails for any reason.

        A hardware local shadows any same-named module global or closure variable:
        eval() runs against {**module_globals, **const_env} (_make_eval_ns), which
        never holds hardware locals, so without the _refs_hw_local guard the GLOBAL
        would win and the expression would fold to a value the local never had --
        crashing (`return o.p0.a` where the global's `.p0.a` is a NamedTuple) or,
        worse, silently building the wrong hardware (a constant-folded array index).
        Note const_env entries are never removed when a name later becomes hardware
        (`b = 0; b = x`), so this guard is what keeps the stale value out too.

        allow_hw_shadow=True is for contexts Python itself never evaluates as
        ordinary code -- a variable ANNOTATION -- where the surrounding Python
        constant is the only possible meaning.
        """
        if not allow_hw_shadow and (
            self._refs_hw_local(node) or self._refs_bound_wire(node)
        ):
            return None
        # A @sim_input/@sim_output reached by this eval (directly, or inside a
        # plain-Python helper) raises instead of running: folding its value
        # would silently build simulation stimulus into hardware.
        prev_flag = _pypeline_mod._const_folding
        _pypeline_mod._const_folding = True
        try:
            expr = ast.Expression(body=node)
            ast.fix_missing_locations(expr)
            val = eval(compile(expr, "<const_eval>", "eval"), self._make_eval_ns())
        except SimOnlyCallInElab as e:
            raise ElaborationError(
                _sim_only_call_message(
                    self.func_name, e.fn.__name__, _sim_only_kind(e.fn)
                ),
                node,
            ) from None
        except (
            _pypeline_mod.ContextAccessError,
            _pypeline_mod.QuotedTypeError,
        ) as e:
            raise ElaborationError(str(e), node) from None
        except Exception:
            return None
        finally:
            _pypeline_mod._const_folding = prev_flag
        if isinstance(node, ast.Call):
            self._check_no_indirect_interface_pairing_return(node, val)
        return val

    def _check_no_indirect_interface_pairing_return(self, call_node, val):
        """A plain (non-hw_func) Python function may never return an
        @interface's .fwd_t/.fb_t port-pairing value -- that would let a
        function body hide the pairing construction behind a call boundary,
        defeating the "construct .fwd_t/.fb_t only inline, at a real port
        crossing" discipline enforced elsewhere (_elab_ann_assign,
        _discover_global_wires). Two exemptions:

        - The sanctioned inline constructor call itself, `some_if_t.fwd_t(...)`/
          `some_if_t.fb_t(...)`, recognized here by VALUE (the callee itself
          resolves to a derived interface-half class -- `_pypeline_interface_
          role` is stamped on `fwd_t`/`fb_t` themselves), not by literal AST
          attribute name. A name-based check (`call_node.func.attr in
          ("fwd_t", "fb_t")`) misses every factory-stamped alias of the exact
          same class -- `fir.out_fb_t(...)`, `stream_fifo.fb_t(...)` via a
          closure alias with a different name, `divider_mcp.out_fb_t(...)`
          -- wrongly raising whenever such a call happens to const-fold.
        - A @cast function (or a class dispatching through one, e.g.
          `some_if_t.fb_t(some_uint1)` as a cast) -- a cast converts between a
          lone interface half and its payload by design, not a port
          crossing, so there's no pairing to defeat.
        """
        callee = self._try_eval_const(call_node.func)
        if getattr(callee, "_pypeline_interface_role", None) is not None:
            return
        if getattr(callee, "_pypeline_is_cast", False):
            return
        elem = _array_elem_ctype(val) or val
        owning_if_t = (
            getattr(elem, "_pypeline_interface", None)
            if getattr(elem, "_pypeline_interface_role", None) is not None
            else None
        )
        if owning_if_t is not None:
            func_desc = self._describe_callee_expr(call_node.func)
            raise ElaborationError(
                f"'{func_desc}(...)': a plain function cannot return an "
                f"@interface's '.fwd_t'/'.fb_t' port-pairing type -- that hides "
                f"the pairing construction behind a function boundary instead of "
                f"at a real port crossing. Make '{func_desc}' return "
                f"'{owning_if_t.__name__}.stream_t' instead, and construct the "
                f"'.fwd_t'/'.fb_t' value inline at the call site instead, e.g. "
                f"'{owning_if_t.__name__}.fwd_t(stream={func_desc}())'.",
                call_node,
            )

    @staticmethod
    def _describe_callee_expr(func_node):
        """Best-effort human-readable name for an ast.Call's func expression:
        its dotted name, else "this function". Used only in error message
        text."""
        if isinstance(func_node, ast.Name):
            return func_node.id
        if isinstance(func_node, ast.Attribute):
            return f"{FuncElaborator._describe_callee_expr(func_node.value)}.{func_node.attr}"
        return "this function"

    def _check_no_local_binds_wire_name(self):
        """Reject any local binding (parameter, annotated declaration, loop or
        comprehension variable, ...) of a name that is a global wire -- or a
        wire-declaring module alias -- in this function's own module.

        Such a name always means the wire here (there is no `global` statement),
        and the pre-scan below classifies it purely by name: left alone, an
        annotated `acc: T = e` re-declared the wire itself as a local (new type,
        extra zeros driver), and a parameter or loop variable of that name read
        differently in native sim (the wire) than here (the local). Native sim
        raises pypeline.GlobalWireNameError for the same set at decoration time;
        this is the elaboration-side twin for bodies sim could not see.
        """
        for name, node, kind in _local_name_bindings(self.func_def):
            mod = self.scope_globals.get(name)
            if self._resolve_global_wire(name) is not None:
                what = f"global wire '{name}'"
            elif (
                isinstance(mod, _types.ModuleType)
                and mod.__name__ in self.parser_state.pypeline_wire_module_names
            ):
                what = f"imported module '{name}' (which declares global wires)"
            else:
                continue
            raise ElaborationError(
                _wire_name_bind_message(self.func_name, name, kind, what)
                + f" (at {self.src_file}:{getattr(node, 'lineno', '?')})",
                node,
            )

    def _prescan_written_globals(self):
        """Side-effect-free pre-pass over the function body: which global wires
        (by their parser_state.global_vars key) does this function ever appear
        as a write target for, anywhere in its body -- and which does it ever
        READ (any Load that is not just the base chain of a write target)?

        Returns (written, read) as two sets of global-var keys. The read set is
        what decides whether a written wire also needs a readback input wire
        (see _declare_global_write_wire): a write target like `w.x = e` puts its
        base Name `w` in Load ctx, so naive Load-scanning would classify every
        field writer as a reader -- the store-chain node set below excludes
        exactly those base-chain nodes (while still counting reads inside a
        target's subscript index expressions, e.g. the `w.sel` in
        `w.arr[w.sel] = e`).

        The first pass walks every node of the body, so a write in a branch
        that elaboration later folds away still counts. A wire reached through a
        module that only elaboration-time values pick (`for module in MODULES:
        module.port = x`, `MODULES[i].port` with a loop index, `m = MODULES[0]`)
        is found by a second walk, build_time_statements, which binds those
        values in const_env as elaboration will.

        Runs before any real elaboration, so it must not call anything that
        mutates self.logic/self.env or registers wires -- only the pure
        name-resolution helpers (_resolve_global_wire / _module_wire_key),
        which are safe to call speculatively here because both are called again,
        for real, once elaboration actually reaches each write. The second
        walk's const_env bindings are undone before it returns.
        """
        deferred_src = False  # a wire operand needs compile-time field bindings
        written = set()
        read = set()
        store_chain_nodes = set()  # id(node) of target-chain nodes (not slices)

        def resolve(node):
            """Global-wire key for a bare Name or module.attr Attribute, else None."""
            if isinstance(node, ast.Name):
                return self._resolve_global_wire(node.id)
            if isinstance(node, ast.Attribute):
                return self._module_wire_key(node.value, node.attr)
            return None

        def visit_target(node, into):
            store_chain_nodes.add(id(node))
            if isinstance(node, ast.Name):
                key = self._resolve_global_wire(node.id)
                if key is not None:
                    into.add(key)
            elif isinstance(node, ast.Attribute):
                mangled = self._module_wire_key(node.value, node.attr)
                if mangled is not None:
                    into.add(mangled)
                    store_chain_nodes.add(id(node.value))
                    return
                visit_target(node.value, into)
            elif isinstance(node, ast.Subscript):
                # The slice/index expression is a genuine READ context -- do not
                # add it to the store chain (ast.walk visits it normally below).
                visit_target(node.value, into)
            elif isinstance(node, (ast.Tuple, ast.List)):
                # a, b = ... / a, (b, c) = ... -- unpacking assignment target;
                # recurse into every element (each is its own store chain).
                for elt in node.elts:
                    visit_target(
                        elt.value if isinstance(elt, ast.Starred) else elt, into
                    )

        def scan(nodes, *, bound=False):
            """Add the writes, then the reads, of every node in nodes."""
            nonlocal deferred_src
            nodes = list(nodes)
            for node in nodes:
                if isinstance(node, ast.Assign):
                    # Mirror _elab_assign's sim-only-call skip: `wire = some_sim_input_fn()`
                    # (the @sim_input return-value form) is a pure elaboration no-op --
                    # it never actually declares/drives the hardware wire -- so it must
                    # not count as a write here, else a later real read of that Input
                    # would be wrongly routed into the write-declaration path and
                    # rejected as "Input is read-only". _try_eval_const is pure/safe to
                    # call speculatively (no hardware side effects).
                    if isinstance(node.value, ast.Call):
                        ctor_callee = self._try_eval_const(node.value.func)
                        if getattr(ctor_callee, "_is_sim_input", False) or getattr(
                            ctor_callee, "_is_sim_output", False
                        ):
                            continue
                    for t in node.targets:
                        visit_target(t, written)
                elif isinstance(node, ast.AugAssign):
                    # An augmented target both writes and reads the wire.
                    visit_target(node.target, written)
                    visit_target(node.target, read)
                elif (
                    isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and self.module_globals.get(node.value.func.id)
                    is _pypeline_mod.INTRF_ASSIGN
                    and len(node.value.args) == 2
                ):
                    dst_arg, src_arg = node.value.args
                    visit_target(dst_arg, written)
                    visit_target(dst_arg, read)
                    src_t = self._peek_target_ctype(src_arg, register=False)
                    src_t = _pypeline_mod._struct_by_ctype_name.get(src_t, src_t)
                    src_iface = getattr(src_t, "_pypeline_interface", None)
                    if src_iface is None or src_iface.fb_t is not None:
                        targets = set()
                        visit_target(src_arg, targets)
                        if (
                            not bound
                            and src_t is None
                            and targets
                            and any(
                                isinstance(part, ast.Subscript)
                                for part in ast.walk(src_arg)
                            )
                        ):
                            # A loop or an earlier binding may supply a struct
                            # field name. Decide after that name is available.
                            deferred_src = True
                        else:
                            written.update(targets)
                    visit_target(src_arg, read)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    visit_target(node.target, written)
                elif isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Attribute
                ):
                    receiver_type = self._peek_target_ctype(node.func.value)
                    method = (
                        _pypeline_mod.get_struct_method(receiver_type, node.func.attr)
                        if receiver_type is not None
                        else None
                    )
                    if method is not None and getattr(
                        method, "_pypeline_method_modifies", False
                    ):
                        visit_target(node.func.value, written)
                        visit_target(node.func.value, read)

            # Then every wire-resolving Load not on a store chain is a read.
            for node in nodes:
                if id(node) in store_chain_nodes:
                    continue
                if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(
                    getattr(node, "ctx", None), ast.Load
                ):
                    key = resolve(node)
                    if key is not None:
                        read.add(key)

        scan(ast.walk(self.func_def))
        # A wire name below a holder the first pass could not resolve, other
        # than a plain global (a struct constant's field): a loop variable, an
        # alias, a loop-indexed element
        wire_names = self.parser_state.pypeline_module_wire_names
        if deferred_src or any(
            isinstance(node, ast.Attribute)
            and node.attr in wire_names
            and not (
                isinstance(node.value, ast.Name)
                and node.value.id in self.scope_globals
            )
            and self._module_wire_key(node.value, node.attr) is None
            for node in ast.walk(self.func_def)
        ):

            def const(node):
                # A value elaboration would reject (a @sim_input call) is simply
                # not constant here.
                try:
                    return self._try_eval_const(node)
                except ElaborationError:
                    return None

            saved = dict(self.const_env)
            try:
                for node, _, _ in build_time_statements(
                    self.func_def.body,
                    self.const_env,
                    const,
                    lambda name: self._resolve_global_wire(name) is not None,
                ):
                    if not isinstance(node, ast.For):
                        scan(ast.walk(node), bound=True)
            finally:
                self.const_env = saved
        return written, read

    def elaborate(self):
        with _pypeline_mod.BIND_CONTEXT(**self.context_values):
            return self._elaborate_bound()

    def _elaborate_bound(self):
        self.logic.ast_meta = LOGIC.ASTMeta(
            src_file=self.src_file,
            line=self.func_def.lineno,
            col=self.func_def.col_offset,
            end_col=getattr(self.func_def, "end_col_offset", None),
            raw=self.func_def,
        )
        self._check_no_local_binds_wire_name()
        self._written_globals, self._read_globals = self._prescan_written_globals()
        self._setup_inputs()
        self._setup_outputs()
        # Hoist write-declaration of every global wire this function writes
        # anywhere in its body to before the body is elaborated -- like a C
        # global, the wire (and its implicit zero-init first alias) must exist
        # from function start. Without this, a wire whose first textual touch
        # sits inside an if-branch would be lazily declared mid-branch and the
        # branch-merge machinery never sees a pre-branch base value to mux
        # against ("No covering wire found" at _connect_final_state_wires).
        # Sorted for canonical (source-deterministic) wire/alias naming.
        for wire_key in sorted(self._written_globals):
            self._declare_global_write_wire(wire_key)
        for stmt in self.func_def.body:
            self._elab_stmt(stmt)
        for tag, (start_name, end_name) in self._multi_cycle_pending.items():
            if start_name is None or end_name is None:
                missing = "start" if start_name is None else "end"
                raise ElaborationError(
                    f"{_multi_cycle_tag_str(tag)} tag is missing its .{missing} — "
                    f"must be applied to exactly two Reg[T] declarations",
                    self.func_def,
                )
        self._connect_final_state_wires()
        if (
            self._return_type is not None
            and self.logic.vhdl_module_text is None
            and LOGIC.RETURN_WIRE_NAME not in self.logic.wire_driven_by
        ):
            raise ElaborationError(
                f"Function '{self.func_name}' has return type "
                f"'{self._return_type}' but its return value was never wired "
                f"to a driver (return_output undriven) — this usually means a "
                f"'return' statement's expression failed to elaborate all of "
                f"its parts",
                self.func_def,
            )
        return self.logic

    def _connect_final_state_wires(self):
        """Connect final alias wires for state registers and feedback wires.

        For state registers: final alias → base wire (VHDL backend treats as REG_COMB).
        For feedback wires:  final alias → base wire (combinatorial same-cycle driver).
        Both share the same alias-chain resolution via _read_ref.

        If a register was never written, env[reg_name] still points to the base wire
        itself, so final_wire == reg_name; we skip the connect (no wire_driven_by entry),
        meaning the VHDL backend emits REG_COMB_x <= x (register holds its value).
        """
        for reg_name, var_info in self.logic.state_regs.items():
            c_type = var_info.type_name
            final_wire, _ = self._read_ref((reg_name,), c_type, self.func_def)
            if final_wire != reg_name:
                _connect(self.logic, final_wire, reg_name)

        for fb_name in self.logic.feedback_vars:
            c_type = self.logic.wire_to_c_type[fb_name]
            final_wire, _ = self._read_ref((fb_name,), c_type, self.func_def)
            if final_wire != fb_name:
                _connect(self.logic, final_wire, fb_name)

        for wire_name, var_info in self.logic.write_only_global_wires.items():
            c_type = var_info.type_name
            final_wire, _ = self._read_ref((wire_name,), c_type, self.func_def)
            if final_wire != wire_name:
                _connect(self.logic, final_wire, wire_name)

    def _port_ctype(self, ann_key, ann, eval_ns):
        """C type of a parameter (ann_key = its name) or the return ("return").
        Prefers the resolved value in port_annotations. Falls back to evaluating
        the AST annotation when there is none (a top-level def elaborated by
        PARSE_FILE), or when it is a string: every annotation of an undecorated
        function under `from __future__ import annotations`, or a type the user
        quoted, which is an ElaborationError."""
        resolved = self.port_annotations.get(ann_key)
        if resolved is not None and not isinstance(resolved, str):
            return _resolved_annotation_to_ctype(resolved, self.parser_state)
        what = (
            f"the return type of '{self.func_name}'"
            if ann_key == "return"
            else f"the type of parameter '{ann_key}' of '{self.func_name}'"
        )
        return _annotation_to_ctype(ann, eval_ns, self.parser_state, what)

    def _setup_inputs(self):
        eval_ns = self._make_eval_ns()
        input_ports = {}
        for arg in self.func_def.args.args:
            name = self._hw_name(arg.arg)
            if name in self.env:
                prior = next(p for p, port in input_ports.items() if port == name)
                raise ElaborationError(
                    f"In '{self.func_name}': input parameters '{prior}' and "
                    f"'{arg.arg}' map to the same VHDL port '{name}'",
                    arg,
                )
            typ = self._port_ctype(arg.arg, arg.annotation, eval_ns)
            input_ports[arg.arg] = name
            self._declaration_lines[name] = arg.lineno
            self.logic.inputs.append(name)
            _add_wire(self.logic, name, typ)
            self.logic.variable_names.add(name)
            self.env[name] = (name, typ)
        self.logic.pypeline_input_ports = input_ports

    def _setup_outputs(self):
        eval_ns = self._make_eval_ns()
        ret_typ = self._port_ctype("return", self.func_def.returns, eval_ns)
        self._return_type = ret_typ
        if ret_typ is not None:
            self.logic.outputs.append(LOGIC.RETURN_WIRE_NAME)
            _add_wire(self.logic, LOGIC.RETURN_WIRE_NAME, ret_typ)
            self.env[LOGIC.RETURN_WIRE_NAME] = (
                LOGIC.RETURN_WIRE_NAME,
                ret_typ,
            )

    # ── statements ───────────────────────────

    def _elab_stmt(self, stmt):
        if isinstance(stmt, ast.Assign):
            self._elab_assign(stmt)
        elif isinstance(stmt, ast.AnnAssign):
            self._elab_ann_assign(stmt)
        elif isinstance(stmt, ast.Return):
            self._elab_return(stmt)
        elif isinstance(stmt, ast.AugAssign):
            self._elab_aug_assign(stmt)
        elif isinstance(stmt, ast.For):
            self._elab_for(stmt)
        elif isinstance(stmt, ast.While):
            self._elab_while(stmt)
        elif isinstance(stmt, ast.If):
            self._elab_if(stmt)
        elif isinstance(stmt, ast.Match):
            self._elab_match(stmt)
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            pass  # docstring or bare string expression — skip
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            callee = self._try_eval_const(stmt.value.func)
            if callee is _pypeline_mod.INTRF_ASSIGN:
                self._elab_INTRF_ASSIGN(stmt.value)
                return
            self._reject_hook_call(callee, stmt.value)
            if getattr(callee, "_is_sim_output", False):
                pass  # @sim_output call — sim-only side effect, skip in hardware
            elif getattr(callee, "_is_sim_input", False):
                pass  # @sim_input call (direct-write or discarded-return form) — sim-only, skip in hardware
            elif getattr(callee, "_is_sim_print", False):
                self._elab_sim_print_stmt(stmt)
            elif getattr(callee, "_is_sim_assert", False):
                self._elab_sim_assert_stmt(stmt)
            elif getattr(callee, "_is_sim_finish", False):
                self._elab_sim_finish_stmt(stmt)
            elif (
                isinstance(stmt.value.func, ast.Name)
                and stmt.value.func.id == _VHDL_TEXT_FUNC_NAME
            ):
                self._elab_vhdl_text_stmt(stmt)
            else:
                # Bare call statement to an ordinary Pypeline hardware function -- elaborate
                # it as a real submodule instance and discard any return value, matching
                # plain Python call semantics (also covers void functions, which have no
                # return value to discard). If the callee can't be resolved, _elab_call
                # itself raises NotImplementedError.
                self._elab_call(stmt.value)
        else:
            raise NotImplementedError(f"Unsupported statement: {ast.dump(stmt)}")

    def _elab_vhdl_text_stmt(self, stmt):
        """vhdl(text) — raw VHDL passthrough. Replaces the entire function body: the
        resolved text is spliced directly into the generated entity's architecture body
        (see VHDL.py architecture-body dispatch on Logic.vhdl_module_text). Mirrors C's
        __vhdl__("...") (C_TO_LOGIC.C_AST_VHDL_TEXT_FUNC_CALL_TO_LOGIC), except the text
        argument can be any compile-time Python string expression, not just a literal.
        """
        call = stmt.value
        # Must be the only statement (an optional leading docstring is fine).
        body_stmts = [
            s
            for s in self.func_def.body
            if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
        ]
        if body_stmts != [stmt]:
            raise ElaborationError(
                f"{_VHDL_TEXT_FUNC_NAME}(...) must be the only statement in "
                f"'{self.func_name}' (an optional leading docstring is fine) "
                f"(at {_loc_str(self.src_file, stmt)})"
            )
        if len(call.args) != 1 or any(kw.arg != "reset" for kw in call.keywords):
            raise ElaborationError(
                f"{_VHDL_TEXT_FUNC_NAME}(text) takes exactly one positional argument "
                f"and the optional reset=\"sync\" "
                f"(at {_loc_str(self.src_file, stmt)})"
            )
        for kw in call.keywords:
            reset = self._try_eval_const(kw.value)
            if reset not in (None, "sync"):
                raise ElaborationError(
                    f"{_VHDL_TEXT_FUNC_NAME}(text, reset={reset!r}): give "
                    f"reset=\"sync\" for text that resets its registers with "
                    f"RESET, or leave it out "
                    f"(at {_loc_str(self.src_file, stmt)})"
                )
            self.logic.vhdl_reset = reset
        for arg in self.func_def.args.args + self.func_def.args.kwonlyargs:
            if arg.arg.lower() in _pypeline_mod._IMPLICIT_PORT_NAMES:
                raise ElaborationError(
                    f"'{self.func_name}': a {_VHDL_TEXT_FUNC_NAME}(...) function "
                    f"cannot have an argument named '{arg.arg}' -- VHDL reads it as "
                    f"the RESET port the compiler adds for resets. Rename it "
                    f"(rst, say). (at {_loc_str(self.src_file, stmt)})"
                )
        text = self._try_eval_const(call.args[0])
        if not isinstance(text, str):
            raise ElaborationError(
                f"{_VHDL_TEXT_FUNC_NAME}(...) argument must be a compile-time-constant "
                f"string — it cannot reference hardware wire values; reference ports by "
                f"their literal VHDL signal names inside the string instead "
                f"(at {_loc_str(self.src_file, stmt)})"
            )
        self.logic.vhdl_module_text = text
        # Mark as using globals, cant be sliced — mirrors the C frontend.
        self.logic.uses_nonvolatile_state_regs = True

    def _elab_sim_print_stmt(self, stmt):
        """sim_print(s, debug=False) — printf-style console output. Takes exactly one
        positional argument (an f-string or plain string literal), matching ordinary
        Python print()-like usage — there is no C-style printf(fmt, *args) form exposed
        to the user. This method walks the argument's AST and reconstructs an internal
        %-style format string + typed argument list, then drives the *existing*,
        unmodified LOGIC/VHDL printf backend (Logic.printf_format_string /
        submodule_instance_to_printf_format_string, see LOGIC.py) exactly as C's
        own printf(...) does.

        Bare {expr} interpolation is inferred for plain scalar ints (%d/%u) and for
        char_t[N] arrays specifically (%s) — Python's own str(int)/str(CharArray)
        already match VHDL's %d/%s rendering exactly (CharArray, pypeline.py, gives
        char arrays a NUL-stopped __str__ for exactly this reason). hex(expr) / chr(expr)
        are recognized structurally (like vhdl(...) above) as explicit %X/%c markers —
        these resolve genuine formatting ambiguity (is a scalar meant as a number or a
        character?), not a type conversion. A bare {ch} for a single char_t scalar, or a
        bare {arr} for a uint8_t[N] array, is still rejected: a lone char_t's intended
        %c-vs-%d rendering is ambiguous, and a plain list has no custom __str__, so
        Python's default formatting would print the wrong thing in simulation even
        though it would be correct in hardware.

        debug=True (a compile-time-constant literal True/False keyword) prefixes the
        rendered message with a "[SIM DEBUG PRINT: <abs file path>:<N>]" tag identifying
        this call site, matching the tag native sim's sim_print(debug=True) (pypeline.py)
        builds from the caller's frame. An absolute path + ":<line>" (not just a basename)
        is used so terminals/editors that recognize "path:line" text can turn it into a
        clickable jump to the call site. The tag text must match byte-for-byte between
        native and VHDL sim (both are derived from the same source file/line, resolved to
        an absolute path against the same process cwd), which is what lets
        pypeline_sim_debug.py diff the two sims' output as plain strings.
        """
        call = stmt.value
        debug = False
        remaining_keywords = []
        for kw in call.keywords:
            if kw.arg == "debug":
                debug_val = self._try_eval_const(kw.value)
                if not isinstance(debug_val, bool):
                    raise ElaborationError(
                        f"sim_print(..., debug=...) must be a compile-time-constant "
                        f"True/False literal (at {_loc_str(self.src_file, stmt)})"
                    )
                debug = debug_val
            else:
                remaining_keywords.append(kw)
        if len(call.args) != 1 or remaining_keywords:
            raise ElaborationError(
                f"sim_print(...) takes exactly one positional argument -- an f-string "
                f'or plain string literal, e.g. sim_print(f"n={{n}} hex={{hex(n)}}") '
                f"(plus an optional debug=True/False keyword) "
                f"(at {_loc_str(self.src_file, stmt)})"
            )

        arg = call.args[0]
        if debug:
            tag = f"[SIM DEBUG PRINT: {os.path.abspath(self.src_file)}:{stmt.lineno}]: "
            tag_node = ast.Constant(value=tag)
            ast.copy_location(tag_node, arg)
            if isinstance(arg, ast.JoinedStr):
                arg = ast.JoinedStr(values=[tag_node] + arg.values)
            else:
                arg = ast.JoinedStr(values=[tag_node, arg])
            ast.copy_location(arg, call.args[0])

        fmt_c_quoted, input_ports = self._build_sim_fmt_string(arg, stmt, "sim_print")
        # Type-signature suffix (mirrors LOGIC.BUILD_FUNC_NAME's pattern) --
        # required because a sim_print(...) inside a Python for-loop is unrolled
        # into multiple elaboration passes over the SAME source line, each with
        # its own inst name (via loop_instance_prefix) but, without this suffix,
        # the SAME entity name -- so if the loop var (or another literal) is
        # interpolated directly, different iterations infer different minimal
        # literal widths for what would otherwise be one shared entity's port.
        type_sig = "".join(
            f"_{ctype.replace('[', '_').replace(']', '')}"
            for (_, _, ctype) in input_ports
        )
        func_base_name = (
            f"{LOGIC.PRINTF_FUNC_NAME}_{_loc_str(self.src_file, stmt)}{type_sig}"
        )
        inst = self._inst(func_base_name, call)
        _add_submodule_instance(
            self.logic,
            inst,
            func_base_name,
            input_ports,
            ast_node=call,
            src_file=self.src_file,
        )
        self.logic.submodule_instance_to_printf_format_string[inst] = fmt_c_quoted
        # Manual CE wiring, mirroring C_TO_LOGIC.C_AST_PRINTF_FUNC_CALL_TO_LOGIC's own
        # explicit CE connection -- LOGIC_NEEDS_CLOCK_ENABLE (the generic path used by
        # _elab_call) only fires for a callee already resolved in FuncLogicLookupTable,
        # never true for this built-in at its own call-site elaboration time. Kept as a
        # separate wire connect (not part of input_ports/submodule_instance_to_input_port_names)
        # to match C's own input_port_names, which also excludes CE.
        ce_port_wire = _port_wire(inst, LOGIC.CLOCK_ENABLE_NAME)
        _add_wire(self.logic, ce_port_wire, LOGIC.BOOL_C_TYPE)
        _connect(self.logic, self.logic.clock_enable_wires[-1], ce_port_wire)

    def _build_sim_fmt_string(self, arg, stmt, builtin_name):
        """Shared f-string/interpolation walker used by sim_print and sim_assert's
        optional message argument. Returns (fmt_c_quoted, input_ports) -- fmt_c_quoted
        has a trailing "\\n" auto-appended (matching print()), and input_ports is a list
        of (port_name, wire, ctype) tuples ready for _add_submodule_instance.
        """
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            parts = [arg]
        elif isinstance(arg, ast.JoinedStr):
            parts = arg.values
        else:
            raise ElaborationError(
                f"{builtin_name}(...) argument must be an f-string or plain string "
                f"literal (at {_loc_str(self.src_file, stmt)})"
            )

        fmt_pieces = []
        input_ports = []
        for part in parts:
            if isinstance(part, ast.Constant):
                fmt_pieces.append(part.value.replace("%", "%%"))
                continue
            if not isinstance(part, ast.FormattedValue):
                raise ElaborationError(
                    f"{builtin_name}: unsupported f-string element "
                    f"(at {_loc_str(self.src_file, stmt)})"
                )
            if part.conversion not in (-1, None):
                raise ElaborationError(
                    f"{builtin_name}: !r/!s/!a conversions are not supported "
                    f"(at {_loc_str(self.src_file, stmt)})"
                )
            if part.format_spec is not None:
                # Native simulation formats {expr:x} with Python's own rules
                # (no padding, a minus sign), which differ from hardware's %X.
                raise ElaborationError(
                    f"{builtin_name}: format specs such as {{expr:x}} are not "
                    f"supported -- they would print differently in simulation than "
                    f"in hardware; write hex(expr) (from pypeline import hex) for "
                    f"hex (at {_loc_str(self.src_file, stmt)})"
                )
            is_hex = False
            value_expr = part.value
            wrapper_name = None
            if (
                isinstance(value_expr, ast.Call)
                and isinstance(value_expr.func, ast.Name)
                and len(value_expr.args) == 1
                and not value_expr.keywords
            ):
                wrapper_name = value_expr.func.id
            if wrapper_name == "char_array_to_str":
                raise ElaborationError(
                    f"{builtin_name}: char_array_to_str(...) no longer exists -- a char "
                    f"array now formats as %s automatically, just use the bare "
                    f'value directly, e.g. {builtin_name}(f"{{name}}") '
                    f"(at {_loc_str(self.src_file, stmt)})"
                )
            if wrapper_name == "hex":
                is_hex = True
                value_expr = value_expr.args[0]
            elif wrapper_name == "chr":
                value_expr = value_expr.args[0]
            else:
                wrapper_name = None  # not a recognized wrapper -- ignore any other call

            if isinstance(value_expr, ast.Constant) and isinstance(
                value_expr.value, str
            ):
                arg_wire, arg_typ = self._elab_str_literal(
                    value_expr.value, None, value_expr
                )
            else:
                arg_wire, arg_typ = self._elab_expr(value_expr)

            if is_hex:
                spec = "%X"
            elif wrapper_name == "chr":
                spec = "%c"
            else:
                spec = self._sim_print_infer_spec(arg_typ, stmt, builtin_name)

            input_ports.append((f"arg{len(input_ports)}", arg_wire, arg_typ))
            fmt_pieces.append(spec)

        fmt_c_quoted = _py_str_to_c_quoted(
            "".join(fmt_pieces) + "\n"
        )  # auto-appended, like print()
        return fmt_c_quoted, input_ports

    def _sim_print_infer_spec(self, ctype, stmt, builtin_name="sim_print"):
        m = _INT_CTYPE_RE.match(ctype) if isinstance(ctype, str) else None
        if m:
            return "%u" if m.group(1) == "u" else "%d"
        if _is_array(ctype) and ctype[: ctype.index("[")] == "char":
            # char_t[N] arrays get CharArray on the sim side (pypeline.py), whose
            # __str__ NUL-stops exactly like hardware's %s -- safe to auto-infer.
            return "%s"
        is_char_scalar = ctype == "char"
        is_uint8_array = _is_array(ctype) and ctype[: ctype.index("[")] == "uint8_t"
        if is_char_scalar:
            raise ElaborationError(
                f"{builtin_name}: bare {{expr}} for a single char value would print "
                f"differently in simulation than in hardware -- wrap it explicitly: "
                f"chr(expr) (at {_loc_str(self.src_file, stmt)})"
            )
        if is_uint8_array:
            raise ElaborationError(
                f"{builtin_name}: bare {{expr}} for a uint8_t array has no string "
                f"formatting support (at {_loc_str(self.src_file, stmt)})"
            )
        raise ElaborationError(
            f"{builtin_name}: unsupported type {ctype!r} for interpolation "
            f"(at {_loc_str(self.src_file, stmt)})"
        )

    def _elab_sim_assert_stmt(self, stmt):
        """sim_assert(cond, msg=None) — simulation-only condition check. `cond` is a
        required hardware expression (elaborated and, if not already uint1_t, compared
        != 0 the same way `if cond:` does — see _elab_if). `msg` is optional, an
        f-string or plain string literal like sim_print's argument, reusing the same
        f-string walker (_build_sim_fmt_string). Elaborates to a printf-family submodule
        instance (see LOGIC.IS_SIM_CTRL_FUNC_NAME) whose VHDL body checks the condition
        on the clock edge and fires `assert ... report ... severity failure;` from a
        postponed process (VHDL.GET_SIM_ASSERT_MODULE_TEXT).
        """
        call = stmt.value
        if len(call.args) not in (1, 2) or call.keywords:
            raise ElaborationError(
                f"sim_assert(cond, msg=None) takes one or two positional arguments "
                f"(at {_loc_str(self.src_file, stmt)})"
            )
        cond_wire, cond_type = self._elab_expr(call.args[0])
        if cond_type != LOGIC.BOOL_C_TYPE:
            zero_wire, zero_type = self._elab_python_value(0, stmt)
            if _ctype_is_int(cond_type) and _ctype_is_int(zero_type):
                eff_l, eff_r, _ = _arith_promote(cond_type, zero_type)
            else:
                eff_l, eff_r = cond_type, zero_type
            neq_func = _bin_func_name(LOGIC.BIN_OP_NEQ_NAME, eff_l, eff_r)
            neq_inst = self._inst(
                f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{LOGIC.BIN_OP_NEQ_NAME}_sim_assert_cond",
                stmt,
            )
            _add_submodule_instance(
                self.logic,
                neq_inst,
                neq_func,
                [("a", cond_wire, eff_l), ("b", zero_wire, eff_r)],
                ast_node=stmt,
                src_file=self.src_file,
            )
            cond_wire = _port_wire(neq_inst, LOGIC.RETURN_WIRE_NAME)
            cond_type = LOGIC.BOOL_C_TYPE

        input_ports = [("cond", cond_wire, cond_type)]
        msg_c_quoted = None
        if len(call.args) == 2:
            msg_c_quoted, msg_input_ports = self._build_sim_fmt_string(
                call.args[1], stmt, "sim_assert"
            )
            input_ports += msg_input_ports

        # Type-signature suffix -- see the matching comment in _elab_sim_print_stmt
        # for why this is required (unrolled-loop call sites at the same source
        # line, differing literal widths for cond/msg args).
        type_sig = "".join(
            f"_{ctype.replace('[', '_').replace(']', '')}"
            for (_, _, ctype) in input_ports
        )
        func_base_name = f"{LOGIC.SIM_ASSERT_FUNC_NAME}_{_loc_str(self.src_file, stmt)}{type_sig}"
        inst = self._inst(func_base_name, call)
        _add_submodule_instance(
            self.logic,
            inst,
            func_base_name,
            input_ports,
            ast_node=call,
            src_file=self.src_file,
        )
        self.logic.submodule_instance_to_sim_assert_msg[inst] = msg_c_quoted
        # Manual CE wiring -- see _elab_sim_print_stmt for why this is needed.
        ce_port_wire = _port_wire(inst, LOGIC.CLOCK_ENABLE_NAME)
        _add_wire(self.logic, ce_port_wire, LOGIC.BOOL_C_TYPE)
        _connect(self.logic, self.logic.clock_enable_wires[-1], ce_port_wire)

    def _elab_sim_finish_stmt(self, stmt):
        """sim_finish() — simulation-only stop signal, no arguments. Elaborates to a
        printf-family submodule instance whose VHDL body requests the finish on the
        clock edge and calls `std.env.finish;` just after it
        (VHDL.GET_SIM_FINISH_MODULE_TEXT).
        """
        call = stmt.value
        if len(call.args) != 0 or call.keywords:
            raise ElaborationError(
                f"sim_finish() takes no arguments (at {_loc_str(self.src_file, stmt)})"
            )
        func_base_name = (
            f"{LOGIC.SIM_FINISH_FUNC_NAME}_{_loc_str(self.src_file, stmt)}"
        )
        inst = self._inst(func_base_name, call)
        _add_submodule_instance(
            self.logic,
            inst,
            func_base_name,
            [],
            ast_node=call,
            src_file=self.src_file,
        )
        # Manual CE wiring -- see _elab_sim_print_stmt for why this is needed.
        ce_port_wire = _port_wire(inst, LOGIC.CLOCK_ENABLE_NAME)
        _add_wire(self.logic, ce_port_wire, LOGIC.BOOL_C_TYPE)
        _connect(self.logic, self.logic.clock_enable_wires[-1], ce_port_wire)

    def _elab_assign(self, stmt):
        target = stmt.targets[0]
        # IfExp (ternary) on RHS — transform to synthetic if/else statement.
        # x = body if test else orelse  →  if test: x = body; else: x = orelse
        # This reuses all existing if/else MUX machinery and handles type widening.
        if isinstance(stmt.value, ast.IfExp):
            cond_val = self._try_eval_const(stmt.value.test)
            if cond_val is not None:
                # Compile-time constant condition: reduce to one branch
                chosen = stmt.value.body if cond_val else stmt.value.orelse
                chosen_stmt = ast.Assign(targets=stmt.targets, value=chosen)
                ast.copy_location(chosen_stmt, stmt)
                ast.fix_missing_locations(chosen_stmt)
                self._elab_assign(chosen_stmt)
            else:
                true_stmt = ast.Assign(targets=stmt.targets, value=stmt.value.body)
                false_stmt = ast.Assign(targets=stmt.targets, value=stmt.value.orelse)
                ast.copy_location(true_stmt, stmt)
                ast.copy_location(false_stmt, stmt)
                synthetic_if = ast.If(
                    test=stmt.value.test,
                    body=[true_stmt],
                    orelse=[false_stmt],
                )
                ast.copy_location(synthetic_if, stmt)
                ast.fix_missing_locations(synthetic_if)
                self._elab_if(synthetic_if)
            return
        # x = some_sim_input_fn() / x = some_sim_output_fn() -- the whole RHS is
        # a bare call to a sim-only function. Checked before every path below
        # that const-evaluates the RHS (unpacking, the local-Name fold): those
        # would RUN it and build its value into hardware. Into a module-level
        # wire (or a field/element of one) it is a hardware no-op -- the
        # @sim_input return-value form, mirroring _elab_stmt's bare-statement
        # skip; into anything else it is an error.
        if isinstance(stmt.value, ast.Call):
            sim_callee = self._sim_only_callee(stmt.value)
            if sim_callee is not None:
                if self._assign_target_is_wire(target):
                    return
                self._raise_sim_only_local(sim_callee, target, stmt.value)
        # a, b = <rhs>  (including nested a, (b, c) = <rhs>) -- unpacking
        # assignment. Handled entirely separately from the single-target
        # paths below (_parse_ref_toks has no Tuple/List case).
        if isinstance(target, (ast.Tuple, ast.List)):
            self._elab_unpack_assign(stmt, target)
            return
        # For simple Name targets not already declared as hardware:
        # try to evaluate RHS as a pure Python elaboration constant first.
        # Global wire names are never cached as elaboration constants — always hardware.
        if isinstance(target, ast.Name):
            python_name = target.id
            hw_name = _sanitize_vhdl_name(python_name)  # for env check only
            if (
                hw_name not in self.env
                and self._resolve_global_wire(python_name) is None
            ):
                const_val = self._try_eval_const(stmt.value)
                if const_val is not None:
                    # A bare 'x = <anything evaluating to a .fwd_t/.fb_t value>'
                    # (no type annotation) is the same "local variable of an
                    # @interface's paired port-pairing type" pattern
                    # _elab_ann_assign bans for the annotated form -- including
                    # the direct 'x = some_if_t.fwd_t(...)' constructor-call shape,
                    # which _try_eval_const's own indirect-return check
                    # deliberately exempts (since that's the sanctioned idiom at
                    # a real port crossing, e.g. as a call argument) but which is
                    # not sanctioned when the whole point is to stash it in a
                    # plain local instead.
                    owning_if_t = _interface_half_owner(const_val)
                    if owning_if_t is not None:
                        raise _interface_half_local_error(
                            python_name, owning_if_t, stmt.value
                        )
                    # An arm of a runtime `if` (or ternary) binding a module
                    # would leave the name holding the module of whichever arm
                    # elaborated last: hardware can't pick a module at run time
                    if len(
                        self.logic.clock_enable_wires
                    ) > 1 and _pypeline_mod._wire_modules_in(
                        const_val,
                        lambda m: (
                            m.__name__ in self.parser_state.pypeline_wire_module_names
                        ),
                    ):
                        raise ElaborationError(
                            f"In '{self.func_name}': '{ast.unparse(stmt)}' "
                            f"({self.src_file}:{stmt.lineno}) binds a module "
                            f"that declares global wires inside a runtime `if` "
                            f"(or ternary). Hardware can't pick a module by a "
                            f"run-time condition: write each module's wires in "
                            f"the branch that picks it, or pick the module with "
                            f"an elaboration-time condition."
                        )
                    self._declaration_lines.setdefault(hw_name, target.lineno)
                    self.const_env[python_name] = (
                        const_val  # const_env uses Python names
                    )
                    return
        # Classify an ast.Call RHS once, shared by the struct-ctor-call special
        # cases below and the general compound-init block further down:
        # - is_struct_ctor_call: callee itself is a NamedTuple struct type
        #   (x = MyStruct(field=val, ...)).
        # - compound_pyval: callee is a plain-Python compound-init helper function
        #   (not a struct type itself) whose call, evaluated as real Python via
        #   _try_eval_const, yields a dict/list/tuple/NamedTuple value
        #   (x = axis128_null()). Only ever succeeds for calls with no hardware-wire
        #   arguments -- see _make_eval_ns, which never binds live wires.
        is_struct_ctor_call = False
        compound_pyval = None
        if isinstance(stmt.value, ast.Call):
            ctor_callee = self._try_eval_const(stmt.value.func)
            # Before the _try_eval_const(stmt.value) below, which would run it
            self._reject_hook_call(ctor_callee, stmt.value)
            is_struct_ctor_call = (
                ctor_callee is not None
                and hasattr(ctor_callee, "_fields")
                and not self._is_cast_call(stmt.value)
            )
            if not is_struct_ctor_call:
                const_val = self._try_eval_const(stmt.value)
                if isinstance(const_val, (dict, list, tuple)):
                    compound_pyval = const_val
        # Struct compound init on plain assignment: x = MyStruct(field=val, ...)
        # Mirrors the same check in _elab_ann_assign for annotated assignments.
        if isinstance(stmt.value, ast.Call) and isinstance(target, ast.Name):
            callee = self._try_eval_const(stmt.value.func)
            if callee is not None and hasattr(callee, "_fields"):
                python_name = target.id
                hw_name = _sanitize_vhdl_name(python_name)
                global_key = self._resolve_global_wire(python_name)
                # The interface-half-local ban applies regardless of whether
                # this call is cast-shaped: a NEW local can ALSO end up
                # holding a .fwd_t/.fb_t value via cast dispatch (dst_t(x)
                # where dst_t is an interface half), not just the inline-
                # constructor-argument idiom the ban was originally written
                # for -- so it needs the exact same check, checked BEFORE
                # branching on _is_cast_call below. Only reachable for a
                # brand-new local (global_key is None, hw_name not already
                # in self.env): a REASSIGNMENT to an existing local was
                # already checked at its own (annotated) declaration, which
                # bans this type outright, so it can never legitimately
                # reach here already declared.
                if (
                    global_key is None
                    and hw_name not in self.env
                    and getattr(callee, "_pypeline_interface_role", None) is not None
                ):
                    raise _interface_half_local_error(
                        python_name,
                        getattr(callee, "_pypeline_interface", None),
                        stmt.value,
                    )
                if not self._is_cast_call(stmt.value):
                    if global_key is not None:
                        self._check_prescanned_write(global_key, target)
                    if global_key is not None or hw_name in self.env:
                        dest = global_key if global_key is not None else hw_name
                        self._overwrite_compound((dest,), target, stmt.value)
                    else:
                        struct_ctype = (
                            getattr(callee, "_pypeline_ctype_name", None)
                            or callee.__name__
                        )
                        # No annotation names the type here: register it (a
                        # factory's struct may appear in no annotation yet)
                        _register_struct_recursive(callee, self.parser_state)
                        hw_name = self._hw_name(python_name)
                        self._declare_var(hw_name, struct_ctype, target)
                        self._elab_compound_init(
                            hw_name, stmt.value, stmt.value, fresh_zero=True
                        )
                    return
        # Struct/compound-helper compound init on module-qualified global wire:
        # board_vga.vga_pmod = MyStruct(...) or board_vga.vga_pmod = zero_pmod()
        if isinstance(stmt.value, ast.Call) and isinstance(target, ast.Attribute):
            if is_struct_ctor_call or compound_pyval is not None:
                mangled = self._module_wire_key(target.value, target.attr)
                if mangled is not None:
                    self._check_prescanned_write(mangled, target)
                    if compound_pyval is not None:
                        self._elab_compound_init_from_pyval(
                            mangled, compound_pyval, stmt.value
                        )
                    else:
                        self._overwrite_compound((mangled,), target, stmt.value)
                    return
        # Compound field/array write via list/dict literal, struct-constructor-call,
        # or plain-Python compound-init-helper-call RHS, on any target shape
        # (x = [...], x.field = [...], x.nested.field = [...], x.field = MyStruct(...),
        # x.field = zero_helper()): _elab_expr has no case for a bare List/Dict node and
        # _elab_call has no struct-constructor/compound-helper awareness, so route
        # through the same per-leaf _write_ref walk that _elab_ann_assign already uses
        # for compound inits.
        if (
            isinstance(stmt.value, (ast.List, ast.Dict))
            or is_struct_ctor_call
            or compound_pyval is not None
        ):
            ref_toks, wire_key = self._parse_ref_toks(target)
            if not _has_variable_index(ref_toks):
                base_var = ref_toks[0]
                if wire_key is not None:
                    self._check_prescanned_write(base_var, target)
                if base_var in self.env:
                    if compound_pyval is not None:
                        self._elab_compound_init_from_pyval(
                            base_var,
                            compound_pyval,
                            stmt.value,
                            path_toks=ref_toks[1:],
                        )
                    else:
                        self._overwrite_compound(ref_toks, target, stmt.value)
                    return
        # Hardware path
        if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            # String literal reassignment of an already-declared var, e.g.
            # x: char_t[16]; ...; x = "hello". Look up x's declared type (if any) so
            # the literal is sized/zero-padded against it, mirroring _elab_ann_assign.
            target_ctype = None
            probe_toks, _ = self._parse_ref_toks(target)
            probe_base = probe_toks[0]
            if probe_base in self.env:
                _, probe_base_type = self.env[probe_base]
                target_ctype = _ref_toks_to_ctype(
                    probe_toks, probe_base_type, self.parser_state
                )
            rhs_wire, rhs_type = self._elab_str_literal(
                stmt.value.value, target_ctype, stmt.value
            )
        else:
            rhs_wire, rhs_type = self._elab_expr(stmt.value)
        # x[15:0] = y — bit-slice assign on a scalar integer wire
        if isinstance(target, ast.Subscript):
            if self._try_elab_bit_slice_assign(target, rhs_wire, rhs_type, stmt):
                return
        # Module-qualified global wire write: file_a.main_a_in = expr
        if isinstance(target, ast.Attribute):
            mangled = self._module_wire_key(target.value, target.attr)
            if mangled is not None:
                self._check_prescanned_write(mangled, target)
                self._write_ref((mangled,), rhs_wire, rhs_type, stmt.value)
                return
        ref_toks, wire_key = self._parse_ref_toks(target)
        base_var = ref_toks[0]
        # Variable indices on LHS → VAR_REF_ASSIGN
        if _has_variable_index(ref_toks):
            if wire_key is not None:
                self._check_prescanned_write(base_var, target)
            self._emit_var_ref_assign(ref_toks, rhs_wire, rhs_type, stmt.value)
            return
        if wire_key is not None:
            self._check_prescanned_write(base_var, target)
        elif len(ref_toks) == 1 and base_var not in self.env:
            # `x = stream_in_if` or `x = inst.out_if`: a copy of a port half is
            # a local of its type, as banned as the annotated form. An unpacking
            # temporary passes the value on to the target the user wrote.
            if not getattr(stmt, "pypeline_unpack_temp", False) and (
                _is_interface_half_ctype(rhs_type, self.parser_state)
            ):
                raise _interface_half_local_error(target.id, None, stmt.value)
            base_var = self._hw_name(
                base_var
            )  # register in _vhdl_names_lower; base_var already sanitized by _parse_ref_toks
            ref_toks = (base_var,)
            self._declare_var(base_var, rhs_type, target)
        elif base_var not in self.env:
            # e.g. `mod.w = x` where mod is unbound (its import's branch didn't run)
            raise ElaborationError(
                f"Unknown reference base '{base_var}' in func '{self.func_name}'"
            )
        self._write_ref(ref_toks, rhs_wire, rhs_type, stmt.value)

    def _elab_unpack_assign(self, stmt, target):
        """a, b = <rhs>  (or nested a, (b, c) = <rhs>) -- tuple/list-unpacking
        assignment.

        Case A: <rhs> evaluates fully at elaboration time (no hardware wires
        involved) -- e.g. `op, pa, pb = plan[m]` where plan is a closure
        constant and m a constant loop index, or `i, j = 0, 1`. Pure Python
        bookkeeping via _bind_const_target (which recurses through nested
        tuple/list targets for free); no hardware is built. Mirrors
        _elab_assign's single-Name fast path: only taken when no target leaf
        is already a declared hardware wire or global wire name -- once a
        name is hardware, it stays hardware on every later reassignment.

        Case B: <rhs> is a literal Tuple/List of hardware expressions with a
        flat (non-nested) target, e.g. `a, b = b, a`. Lowered to synthetic
        single-target assignments through per-element temporaries, reusing
        the ordinary _elab_assign machinery for each element (struct ctors,
        compound init, global wires, bit-slice assign, existing-hardware
        widening, ...) instead of duplicating it here.
        """
        loc = _loc_str(self.src_file, stmt)
        const_val = None
        if all(isinstance(elt, (ast.Name, ast.Tuple, ast.List)) for elt in target.elts):
            target_names = const_target_names(target)
            if all(
                _sanitize_vhdl_name(n) not in self.env
                and self._resolve_global_wire(n) is None
                for n in target_names
            ):
                const_val = self._try_eval_const(stmt.value)
        if const_val is not None:
            self._bind_const_target(target, const_val, stmt)
            return
        if not isinstance(stmt.value, (ast.Tuple, ast.List)):
            raise ElaborationError(
                f"unpacking assignment requires either a compile-time-constant "
                f"RHS or a literal tuple/list RHS of hardware expressions "
                f"(at {loc}): {ast.dump(stmt.value)}"
            )
        if not all(
            isinstance(elt, (ast.Name, ast.Attribute, ast.Subscript))
            for elt in target.elts
        ):
            raise NotImplementedError(
                f"a hardware-valued unpacking RHS only supports a flat "
                f"(non-nested) target -- e.g. 'a, b = b, a' (at {loc})"
            )
        if len(stmt.value.elts) != len(target.elts):
            raise ElaborationError(
                f"cannot unpack {len(stmt.value.elts)} value(s) into "
                f"{len(target.elts)} target(s) (at {loc})"
            )
        temps = []
        for i, elt in enumerate(stmt.value.elts):
            tmp_target = ast.Name(id=f"UNPACK_{i}_{loc}", ctx=ast.Store())
            ast.copy_location(tmp_target, elt)
            tmp_assign = ast.Assign(targets=[tmp_target], value=elt)
            ast.copy_location(tmp_assign, elt)
            ast.fix_missing_locations(tmp_assign)
            # The value reaches its real target next, which _elab_assign checks
            # as it would `target = value` (a port half into a new local)
            tmp_assign.pypeline_unpack_temp = True
            self._elab_assign(tmp_assign)
            temps.append(tmp_target.id)
        for leaf_target, tmp_name in zip(target.elts, temps):
            tmp_read = ast.Name(id=tmp_name, ctx=ast.Load())
            ast.copy_location(tmp_read, stmt)
            real_assign = ast.Assign(targets=[leaf_target], value=tmp_read)
            ast.copy_location(real_assign, stmt)
            ast.fix_missing_locations(real_assign)
            self._elab_assign(real_assign)

    def _elab_ann_assign(self, stmt):
        # `x: T = sim_fn()` -- an annotated target is always a local (Wire/Input/
        # Output annotations are rejected inside functions), never a wire.
        if isinstance(stmt.value, ast.Call):
            sim_callee = self._sim_only_callee(stmt.value)
            if sim_callee is not None:
                self._raise_sim_only_local(sim_callee, stmt.target, stmt.value)
        var_name = self._hw_name(stmt.target.id)
        # Detect Reg[T] annotation — hardware state register.
        # allow_hw_shadow: an annotation is never evaluated as ordinary Python
        # (a local variable's annotation isn't evaluated at all), so a same-named
        # hardware local cannot be what `Reg[T]`/`uint8_t[N]` refers to.
        ann_val = self._try_eval_const(stmt.annotation, allow_hw_shadow=True)
        kind = None
        if isinstance(ann_val, (_RegType, _FeedbackType)):
            kind = "Reg" if isinstance(ann_val, _RegType) else "Feedback"
        declared_kind = None
        if var_name in self.logic.state_regs:
            declared_kind = "Reg"
        elif var_name in self.logic.feedback_vars:
            declared_kind = "Feedback"
        if kind or declared_kind:
            at_run_time = len(self.logic.clock_enable_wires) > 1 or self._runtime_match
            error = state_declaration_error(
                self.func_def.name,
                self.src_file,
                stmt,
                kind or declared_kind,
                kind is not None and bool(self.loop_instance_prefix),
                kind is not None and at_run_time,
                self._declaration_lines.get(var_name),
            )
            if error:
                raise error
        self._declaration_lines.setdefault(var_name, stmt.lineno)
        if isinstance(ann_val, _RegType):
            owning_if_t = _interface_half_owner(ann_val.inner_ctype)
            if owning_if_t is not None:
                raise ElaborationError(
                    f"'{var_name}': Reg[T] cannot use an @interface's .fwd_t/.fb_t "
                    f"port-pairing type as T -- a register is internal state, never "
                    f"a port, so it never needs (or should imply) pairing. Use "
                    f"'{owning_if_t.__name__}.stream_t' instead (or the plain "
                    f"make_stream_t(...) type your data actually is), and unwrap/wrap "
                    f"via '.stream' only at the point this register's value actually "
                    f"meets a real port field.",
                    stmt.annotation,
                )
            inner_ctype = _inner_ctype_to_str(ann_val.inner_ctype, self.parser_state)
            init_py_val = None
            if stmt.value is not None:
                # KNOWN LIMITATION: Reg[T] initializers where T's leaf scalar type is
                # "char" (bare char_t, or any char_t[...] array) hit a pre-existing bug
                # in VHDL.CONST_VAL_STR_TO_VHDL's char branch, which assumes its input is
                # a quoted C-AST character-literal token (e.g. "'A'") and mishandles a
                # plain Python-int-derived value (e.g. from Reg[char_t] = 65) -- this
                # reproduces even for a bare scalar char_t register with an int literal,
                # with no arrays or strings involved, so it predates and is independent
                # of this feature's own code. Fixing it would require editing VHDL.py,
                # which is out of scope here. Zero-init (Reg[T] with no '=') is
                # unaffected and works normally.
                leaf_ctype = inner_ctype
                while _is_array(leaf_ctype):
                    leaf_ctype = _array_elem_type(leaf_ctype)
                if leaf_ctype == "char":
                    raise ElaborationError(
                        f"'{var_name}': Reg[{inner_ctype}] cannot have an initializer "
                        f"-- Reg[T] where T's element type is 'char' hits a known "
                        f"VHDL-generation limitation for any explicit init value. "
                        f"Use 'Reg[{inner_ctype}]' with no '=' (zero-init) instead.",
                        stmt.value,
                    )
                init_py_val = self._try_eval_const(stmt.value)
                if init_py_val is None:
                    raise ElaborationError(
                        f"'{var_name}': Reg[T] initializer must be a compile-time constant",
                        stmt.value,
                    )
            self._declare_state_reg(
                var_name,
                inner_ctype,
                stmt.target,
                init_py_val,
                reset_mode=ann_val.reset_mode,
                init_explicit=stmt.value is not None
                and not _is_generated_source(self.src_file),
            )
            if ann_val.multi_cycle_role is not None:
                self._tag_multi_cycle_reg(var_name, ann_val.multi_cycle_role)
            return
        if isinstance(ann_val, _InstType):
            raise ElaborationError(
                f"{ann_val} can only be used for a global declaration at module "
                f"level, not inside function '{self.func_name}'"
            )
        if isinstance(ann_val, (_WireType, _InputType, _OutputType)):
            # _FifoType is a _WireType too (Inst[f] has its own message above)
            raise ElaborationError(
                f"Wire/Input/Output/Fifo[T] can only be used for global "
                f"declarations, not inside function '{self.func_name}'"
            )
        if isinstance(ann_val, _FeedbackType):
            if stmt.value is not None:
                raise ElaborationError(
                    f"Feedback wire '{var_name}' cannot have an initializer", stmt
                )
            # Same restriction as Reg[T]/local variables/global Wire: Feedback[T]
            # is not itself a port either (it's a same-cycle forward-reference to
            # a value that meets a real port elsewhere), so T may not be an
            # @interface's .fwd_t/.fb_t port-pairing type. Feed back the plain
            # scalar/stream value instead (e.g. Feedback[uint1_t] for a ready
            # signal, or Feedback[some_if_t.stream_t] for a stream), and construct
            # '.fwd_t'/'.fb_t' inline only at the point it meets a real port.
            owning_if_t = _interface_half_owner(ann_val.inner_ctype)
            if owning_if_t is not None:
                raise ElaborationError(
                    f"'{var_name}': Feedback[T] cannot use an @interface's "
                    f"'.fwd_t'/'.fb_t' port-pairing type as T -- a Feedback wire "
                    f"is not itself a port either, so it never needs (or should "
                    f"imply) pairing. Feed back the plain scalar/stream value "
                    f"instead (e.g. 'Feedback[uint1_t]' for a ready signal, or "
                    f"'Feedback[{owning_if_t.__name__}.stream_t]' for a stream), "
                    f"and construct the '.fwd_t'/'.fb_t' value inline only at the "
                    f"point it meets a real port.",
                    stmt.annotation,
                )
            inner_ctype = _inner_ctype_to_str(ann_val.inner_ctype, self.parser_state)
            self._declare_feedback_var(var_name, inner_ctype, stmt.target)
            return
        # A plain local variable (not Reg[T]/Feedback[T]/Wire/Input/Output[T] above)
        # may never be declared with an @interface's .fwd_t/.fb_t port-pairing type
        # either -- same reasoning as the Reg[T] restriction above, generalized: a
        # plain local is not a port, so it never needs (or should imply) pairing.
        # Only hw_func signature args/return-struct fields (parsed elsewhere, not via
        # this AnnAssign path) and an inline
        # `some_if_t.fwd_t(...)`/`some_if_t.fb_t(...)` constructor-call expression at a real
        # port crossing (handled by _elab_call's synthetic-var path, never reaching
        # this AnnAssign code at all) may use .fwd_t/.fb_t.
        owning_if_t = _interface_half_owner(ann_val)
        if owning_if_t is not None:
            raise _interface_half_local_error(var_name, owning_if_t, stmt.annotation)
        # Normal local variable
        typ = _annotation_to_ctype(
            stmt.annotation,
            self._make_eval_ns(),
            self.parser_state,
            f"the type of local '{stmt.target.id}'",
        )
        self._declare_var(var_name, typ, stmt.target)
        if stmt.value is not None:
            if isinstance(stmt.value, (ast.Dict, ast.List)):
                self._elab_declared_compound(var_name, stmt)
            elif isinstance(stmt.value, ast.Call):
                callee = self._try_eval_const(stmt.value.func)
                if (
                    callee is not None
                    and hasattr(callee, "_fields")
                    and not self._is_cast_call(stmt.value)
                ):
                    # NamedTuple struct constructor: MyStruct(field=val, ...)
                    self._elab_declared_compound(var_name, stmt)
                else:
                    const_val = self._try_eval_const(stmt.value)
                    if isinstance(const_val, (dict, list, tuple)):
                        self._elab_compound_init_from_pyval(
                            var_name, const_val, stmt.value
                        )
                    else:
                        rhs_wire, _ = self._elab_expr(stmt.value)
                        self._write_ref((var_name,), rhs_wire, typ, stmt.value)
            else:
                const_val = self._try_eval_const(stmt.value)
                if isinstance(const_val, str):
                    rhs_wire, _ = self._elab_str_literal(const_val, typ, stmt.value)
                    self._write_ref((var_name,), rhs_wire, typ, stmt.value)
                elif isinstance(const_val, (dict, list, tuple)):
                    self._elab_compound_init_from_pyval(var_name, const_val, stmt.value)
                else:
                    rhs_wire, _ = self._elab_expr(stmt.value)
                    self._write_ref((var_name,), rhs_wire, typ, stmt.value)

    def _check_port_argument(self, port, port_typ, arg_typ, node):
        """Refuse a struct argument, or a struct inside an argument built in the
        call, whose type isn't its port's: the instance's port map would join two
        record types, which is invalid VHDL (#478). `port` is (callee name, port
        path). An interface port has the message native simulation gives."""
        arg_leaf = arg_typ
        while _is_array(arg_leaf):
            arg_leaf = _array_elem_type(arg_leaf)
        if arg_typ == port_typ or not _is_struct(arg_leaf, self.parser_state):
            return
        port_t, arg_t = (self._live_type(t) for t in (port_typ, arg_typ))
        func_name, port_path = port
        if _pypeline_mod._nested_interface_half(port_t) is not None:
            raise ElaborationError(
                _pypeline_mod.port_argument_message(
                    func_name, port_path, port_t, arg_t
                ),
                node,
            )
        raise ElaborationError(
            f"{func_name}(): argument '{port_path}' takes {port_typ}, but gets "
            f"{arg_typ}",
            node,
        )

    @staticmethod
    def _live_type(c_type):
        """The Python type of the struct C type `c_type`, or of an array of one;
        the C type's name itself when no struct has it."""
        dims = []
        while _is_array(c_type):
            dims.append(_array_first_dim(c_type))
            c_type = _array_elem_type(c_type)
        live = _pypeline_mod._struct_by_ctype_name.get(c_type)
        if live is None:
            return c_type
        for dim in reversed(dims):
            live = live[dim]
        return live

    def _elab_declared_compound(self, var_name, stmt):
        """Write the initializer of the annotated local that stmt just declared."""
        if var_name in self.logic.wire_aliases_over_time:
            # Declared again: the name still has its earlier writes (#425)
            self._overwrite_compound((var_name,), stmt.target, stmt.value)
        else:
            self._elab_compound_init(var_name, stmt.value, stmt.value, fresh_zero=True)

    def _overwrite_compound(self, ref_toks, target, init_node):
        """Assign the initializer init_node to `target`, an existing variable or a
        concrete path in one (ref_toks). A value that reads the variable is complete
        before it replaces its source, e.g. self = point_t(x=self.y, y=self.x)."""
        root = target
        while not isinstance(root, ast.Name):
            root = root.value
        if any(
            isinstance(part, ast.Name) and part.id == root.id
            for part in ast.walk(init_node)
        ):
            tmp = self._inline_ctor_name(init_node)
            typ = _ref_toks_to_ctype(
                ref_toks, self.env[ref_toks[0]][1], self.parser_state
            )
            self._declare_var(tmp, typ, init_node)
            self._elab_compound_init(tmp, init_node, init_node, fresh_zero=True)
            wire, _ = self._read_ref((tmp,), typ, init_node)
            self._write_ref(ref_toks, wire, typ, init_node)
        else:
            self._elab_compound_init(
                ref_toks[0], init_node, init_node, path_toks=ref_toks[1:]
            )

    def _elab_compound_init(
        self,
        base_name,
        init_node,
        context_node,
        path_toks=(),
        port=None,
        fresh_zero=False,
    ):
        """Write each value of the initializer init_node to its path in base_name.
        `port`, (callee name, port name), is set when base_name is a call's argument:
        each struct in it is then checked against the port's type. `fresh_zero`: the
        path holds the zeros of its declaration, so a field that a struct constructor
        leaves out is already 0."""

        if port is not None:
            func_name, port_name = port
            port_path = port_name + "".join(
                f"[{tok}]" if isinstance(tok, int) else f".{tok}" for tok in path_toks
            )
            target_type = _ref_toks_to_ctype(
                (base_name,) + path_toks, self.env[base_name][1], self.parser_state
            )

        if isinstance(init_node, ast.List):
            for i, elt in enumerate(init_node.elts):
                self._elab_compound_init(
                    base_name, elt, context_node, path_toks + (i,), port, fresh_zero
                )
        elif isinstance(init_node, ast.Dict):
            for key_node, val_node in zip(init_node.keys, init_node.values):
                key = self._try_eval_const(key_node)
                if key is None:
                    raise ElaborationError(
                        f"Compound init dict key must be a constant, got: {ast.dump(key_node)}"
                    )
                if not isinstance(key, (str, int)):
                    raise ElaborationError(
                        f"Compound init dict key must be str or int, got: {type(key)}"
                    )
                self._elab_compound_init(
                    base_name,
                    val_node,
                    context_node,
                    path_toks + (_sanitize_ref_tok(key),),
                    port,
                    fresh_zero,
                )
        elif (
            isinstance(init_node, ast.Call)
            and hasattr(
                (_ctor_callee := self._try_eval_const(init_node.func)), "_fields"
            )
            and not self._is_cast_call(init_node)
        ):
            # NamedTuple struct constructor: MyStruct(val, ..., field=val, ...)
            # (a cast-shaped call -- dst_t(x), one positional arg, no keywords
            # -- is excluded above so it falls to the generic _elab_expr leaf
            # case below instead, reaching _elab_call's cast dispatch, not
            # this positional zip(_fields, args) struct-init.)
            callee = _ctor_callee
            if port is not None:
                # An interface half built as another type, such as the whole
                # interface, whose fields can match the half's by name
                target_t = self._live_type(target_type)
                if (
                    _pypeline_mod._nested_interface_half(target_t) is not None
                    and _pypeline_mod._ctype_str(callee) != target_type
                ):
                    raise ElaborationError(
                        _pypeline_mod.port_argument_message(
                            func_name, port_path, target_t, callee
                        ),
                        init_node,
                    )
            keywords = [kw.arg for kw in init_node.keywords]
            message = _pypeline_mod.struct_arguments_message(
                callee, len(init_node.args), keywords
            )
            if message is not None:
                raise ElaborationError(message, init_node)
            given = {*callee._fields[: len(init_node.args)], *keywords}
            if not fresh_zero and not given.issuperset(callee._fields):
                # The path holds an older value, or nothing (the return wire): the
                # fields left out are 0
                ref_toks = (base_name,) + path_toks
                zero_type = _ref_toks_to_ctype(
                    ref_toks, self.env[base_name][1], self.parser_state
                )
                zeros_wire = self._zeros_wire(zero_type, init_node)
                self._write_ref(ref_toks, zeros_wire, zero_type, context_node)
                fresh_zero = True
            for fname, arg_node in zip(callee._fields, init_node.args):
                self._elab_compound_init(
                    base_name,
                    arg_node,
                    context_node,
                    path_toks + (_sanitize_ref_tok(fname),),
                    port,
                    fresh_zero,
                )
            for kw in init_node.keywords:
                self._elab_compound_init(
                    base_name,
                    kw.value,
                    context_node,
                    path_toks + (_sanitize_ref_tok(kw.arg),),
                    port,
                    fresh_zero,
                )
        elif isinstance(init_node, ast.Call) and isinstance(
            (const_val := self._try_eval_const(init_node)), (dict, list, tuple)
        ):
            # Plain (non-struct-ctor) call that fully const-folds to a compound
            # Python value, e.g. a helper `def make_x(): return x_t(...)` used
            # as a field initializer -- decompose the resulting pyval directly
            # rather than trying to elaborate the call as hardware.
            self._elab_compound_init_from_pyval(
                base_name, const_val, context_node, path_toks
            )
        else:
            rhs_wire, rhs_type = self._elab_expr(init_node)
            if port is not None:
                self._check_port_argument(
                    (func_name, port_path), target_type, rhs_type, init_node
                )
            self._write_ref((base_name,) + path_toks, rhs_wire, rhs_type, context_node)

    def _elab_compound_init_from_pyval(
        self, base_name, val, context_node, path_toks=()
    ):
        """Elaborate a compound init from a plain Python dict/list/tuple value.
        Used when a function call returning a dict/list is used as a variable initializer,
        e.g. x: point_t = make_point_const(3, 4) where make_point_const returns a dict.
        """
        if isinstance(val, dict):
            for key, sub_val in val.items():
                if not isinstance(key, (str, int)):
                    raise ElaborationError(
                        f"Compound init dict key must be str or int, got {type(key)}: {key!r}"
                    )
                self._elab_compound_init_from_pyval(
                    base_name,
                    sub_val,
                    context_node,
                    path_toks + (_sanitize_ref_tok(key),),
                )
        elif isinstance(val, (list, tuple)):
            if hasattr(val, "_fields"):
                # NamedTuple: use field names as path tokens, not integer indices
                for fname, sub_val in zip(val._fields, val):
                    self._elab_compound_init_from_pyval(
                        base_name,
                        sub_val,
                        context_node,
                        path_toks + (_sanitize_ref_tok(fname),),
                    )
            else:
                for i, sub_val in enumerate(val):
                    self._elab_compound_init_from_pyval(
                        base_name, sub_val, context_node, path_toks + (i,)
                    )
        else:
            rhs_wire, rhs_type = self._elab_python_value(val, context_node)
            self._write_ref((base_name,) + path_toks, rhs_wire, rhs_type, context_node)

    def _elab_return(self, stmt):
        if self._return_type is None:
            raise ElaborationError(
                f"Function '{self.func_name}' has no return type annotation "
                f"but contains a 'return' statement"
            )
        if stmt.value is None:
            raise ElaborationError(
                f"Function '{self.func_name}' has return type '{self._return_type}' "
                f"but 'return' has no value"
            )
        if LOGIC.RETURN_WIRE_NAME in self.logic.wire_driven_by:
            raise ElaborationError(
                f"Function '{self.func_name}' has multiple return statements; "
                f"hardware functions must have exactly one"
            )
        RET = LOGIC.RETURN_WIRE_NAME
        if isinstance(stmt.value, (ast.Dict, ast.List)):
            self._elab_compound_init(RET, stmt.value, stmt.value)
            self._connect_compound_return(RET, stmt.value)
            return
        elif isinstance(stmt.value, ast.Call):
            callee = self._try_eval_const(stmt.value.func)
            if (
                callee is not None
                and hasattr(callee, "_fields")
                and not self._is_cast_call(stmt.value)
            ):
                self._elab_compound_init(RET, stmt.value, stmt.value)
                self._connect_compound_return(RET, stmt.value)
                return
        const_val = self._try_eval_const(stmt.value)
        if isinstance(const_val, str):
            result_wire, _ = self._elab_str_literal(
                const_val, self._return_type, stmt.value
            )
            _connect(self.logic, result_wire, RET)
            return
        if isinstance(const_val, (dict, list, tuple)):
            self._elab_compound_init_from_pyval(RET, const_val, stmt.value)
            self._connect_compound_return(RET, stmt.value)
            return
        result_wire, _ = self._elab_expr(stmt.value)
        _connect(self.logic, result_wire, RET)

    def _connect_compound_return(self, ret_wire_name, ast_node):
        """After _elab_compound_init writes sub-field aliases for the return wire,
        call _read_ref to emit the CONST_REF_RD assembly submodule and connect
        its output to the return_output port so the VHDL backend sees a driver."""
        assembled_wire, _ = self._read_ref(
            (ret_wire_name,), self._return_type, ast_node
        )
        if assembled_wire != ret_wire_name:
            _connect(self.logic, assembled_wire, ret_wire_name)

    def _elab_aug_assign(self, stmt):
        """b += 1  etc. (also b.field += 1, b[i] += 1, global_wire.field += 1, ...)
        If target is a plain Name in const_env: update the Python value directly.
        Otherwise convert to hardware assign: t = t op rhs, reusing the same target
        AST node as both the write target and the embedded read expression -- the
        elaborator dispatches purely on node type, never node.ctx, so this is safe
        for Name/Attribute/Subscript targets alike (including global wires and
        their fields: main_a_out.x += ~main_a_in.x elaborates as
        main_a_out.x = main_a_out.x + ~main_a_in.x, with main_a_out.x's own prior
        write -- or its implicit zero-init if none yet -- as the read side).
        """
        name = stmt.target.id if isinstance(stmt.target, ast.Name) else None
        # A name that has since become hardware (b = 0; b = x; b += 1) keeps its
        # now-stale const_env entry -- nothing removes it -- so check env first.
        if (
            name is not None
            and name in self.const_env
            and _sanitize_vhdl_name(name) not in self.env
        ):
            rhs_val = self._try_eval_const(stmt.value)
            if rhs_val is None:
                raise ElaborationError(
                    f"AugAssign on const_env var '{name}' with non-constant RHS"
                )
            op_fn = AUG_OP_MAP.get(type(stmt.op))
            if op_fn is None:
                raise NotImplementedError(
                    f"AugAssign op not supported: {type(stmt.op)}"
                )
            self.const_env[name] = op_fn(self.const_env[name], rhs_val)
        else:
            # Hardware: synthesize as b = b op rhs
            synth = ast.Assign(
                targets=[stmt.target],
                value=ast.BinOp(left=stmt.target, op=stmt.op, right=stmt.value),
            )
            ast.copy_location(synth, stmt)
            ast.fix_missing_locations(synth)
            self._elab_assign(synth)

    def _elab_for(self, stmt):
        """for i in range(...): ...  or  for kind, a, b in OPS: ...
        The iter must evaluate to a constant Python iterable at elaboration
        time -- any iterable Python supports (range/tuple/list/dict/str/
        enumerate/zip/generator/...) except set/frozenset, whose iteration
        order is not a deterministic function of the design source
        (PYTHONHASHSEED-dependent -- sorted(...) it instead).

        The target may be a bare Name or a nested Tuple/List (destructuring
        unpack), bound into const_env each iteration by _bind_const_target --
        never a hardware value.

        Instances/aliases emitted inside the body are named by ITERATION
        ORDINAL (FOR_<target>_ITER_<n>_), not by the iterator value: the
        value can be any Python object (a tuple, a float, a negative int, an
        opaque object) and is not guaranteed to be a legal, unique or
        deterministic VHDL name fragment, whereas the ordinal always is.
        """
        if stmt.orelse:
            raise NotImplementedError("for/else is not supported")
        iter_val = self._try_eval_const(stmt.iter)
        if iter_val is None:
            raise ElaborationError(
                f"for loop iter must be a constant iterable at elaboration "
                f"time (it may reference a hardware wire): "
                f"{ast.dump(stmt.iter)}"
            )
        if isinstance(iter_val, (set, frozenset)):
            raise ElaborationError(
                f"for loop iter must not be a set/frozenset -- iteration "
                f"order is not a deterministic function of the design "
                f"source (PYTHONHASHSEED-dependent); use sorted(...) "
                f"instead: {ast.dump(stmt.iter)}"
            )
        try:
            it = iter(iter_val)
        except TypeError:
            raise ElaborationError(
                f"for loop iter is not iterable at elaboration time (got "
                f"{type(iter_val).__name__}): {ast.dump(stmt.iter)}"
            )
        items = []
        for val in it:
            items.append(val)
            if len(items) > MAX_LOOP_UNROLL:
                raise ElaborationError(
                    f"for loop exceeded {MAX_LOOP_UNROLL} unroll "
                    f"iterations: {ast.dump(stmt.iter)}"
                )
        target_names = const_target_names(stmt.target)
        label = "_".join(_sanitize_vhdl_name(n) for n in target_names) or "v"
        if len(label) > 32:
            label = _sanitize_vhdl_name(target_names[0]) + "_etc"
        outer_prefix = self.loop_instance_prefix
        for n, val in enumerate(items):
            self._bind_const_target(stmt.target, val, stmt)
            self.loop_instance_prefix = f"{outer_prefix}FOR_{label}_ITER_{n}_"
            for s in stmt.body:
                self._elab_stmt(s)
        self.loop_instance_prefix = outer_prefix
        # leave loop var(s) at their last value (matches PipelineC behaviour)

    def _bind_const_target(self, target, value, node):
        """Write every leaf of `target` into const_env (bind_const_target).
        Pure elaboration-time bookkeeping -- never builds a hardware value.
        Used by _elab_for (the loop target, every iteration) and
        _elab_unpack_assign (a fully compile-time-constant unpack RHS)."""
        try:
            bind_const_target(self.const_env, target, value)
            for name in const_target_names(target):
                self._declaration_lines.setdefault(
                    _sanitize_vhdl_name(name), node.lineno
                )
        except ValueError as exc:
            raise ElaborationError(
                f"{exc} (at {_loc_str(self.src_file, node)})"
            ) from None

    def _elab_while(self, stmt):
        """while condition: body
        Must be fully unrollable at elaboration time — the condition is evaluated
        with _try_eval_const each iteration and must resolve to a Python bool.
        Supports any body constructs: var ref assigns/reads, nested for/while,
        hardware if/mux, aug-assigns, etc.

        Loop-counter variables (i, b, etc.) live in const_env and are updated by
        plain Python assignments inside the body (_elab_assign routes them there
        when they don't exist in the hardware env).  Each unrolled iteration emits
        its own unique hardware wires because:
          - concrete-index writes include the index value in the alias name
          - VAR_REF_ASSIGN func_name hashes covering_ref_toks, which change each
            iteration as new aliases become covering inputs
          - CONST_REF_RD reads include the concrete path in the func_name

        A safety limit prevents infinite loops from hanging the compiler.
        """
        if stmt.orelse:
            raise NotImplementedError("while/else is not supported")
        iteration = 0
        outer_prefix = self.loop_instance_prefix
        while True:
            cond_val = self._try_eval_const(stmt.test)
            if cond_val is None:
                raise ElaborationError(
                    f"while loop condition cannot be evaluated at elaboration time "
                    f"(may reference hardware wires). "
                    f"Condition: {ast.dump(stmt.test)}"
                )
            if not cond_val:
                break
            if iteration >= MAX_LOOP_UNROLL:
                raise ElaborationError(
                    f"while loop exceeded {MAX_LOOP_UNROLL} unroll iterations — "
                    f"ensure the condition becomes False at elaboration time. "
                    f"Condition: {ast.dump(stmt.test)}"
                )
            self.loop_instance_prefix = f"{outer_prefix}WHILE_{iteration}_"
            for s in stmt.body:
                self._elab_stmt(s)
            iteration += 1
        self.loop_instance_prefix = outer_prefix

    def _elab_if(self, stmt):
        """if condition: ... else: ...

        Compile-time constant condition: branch elimination (existing).
        Runtime hardware condition: snapshot/restore env + alias chains,
        elaborate both branches, then emit one MUX per driven ref_toks pattern.

        Key design:
          - Both branches elaborate into the SAME self.logic (wires/submodules accumulate).
            Only self.env and self.logic.wire_aliases_over_time are snapshot/restored.
          - After both branches, for each unique driven (ref_toks, mux_type):
              iftrue_wire  = read that coverage from env_true  / aliases_true
              iffalse_wire = read that coverage from env_false / aliases_false
              MUX(cond, iftrue, iffalse) → new alias inheriting the same ref_toks
          - For variable ref_toks (e.g. from a VAR_REF_ASSIGN inside the if), the
            coverage read enumerates all concrete positions and assembles them into
            mux_type via CONST_REF_RD assembly (_assemble_var_ref_coverage).
        """
        # ── Compile-time constant: branch elimination ──
        cond_val = self._try_eval_const(stmt.test)
        if cond_val is not None:
            branch = stmt.body if cond_val else stmt.orelse
            for s in branch:
                self._elab_stmt(s)
            return

        # ── Runtime condition ──
        cond_wire, cond_type = self._elab_expr(stmt.test)
        if cond_type != LOGIC.BOOL_C_TYPE:
            # if num: → if num != 0:  (matches _elab_bool_op convention)
            zero_wire, zero_type = self._elab_python_value(0, stmt)
            if _ctype_is_int(cond_type) and _ctype_is_int(zero_type):
                eff_l, eff_r, _ = _arith_promote(cond_type, zero_type)
            else:
                eff_l, eff_r = cond_type, zero_type
            neq_func = _bin_func_name(LOGIC.BIN_OP_NEQ_NAME, eff_l, eff_r)
            neq_inst = self._inst(
                f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{LOGIC.BIN_OP_NEQ_NAME}_if_cond",
                stmt,
            )
            neq_out = _port_wire(neq_inst, LOGIC.RETURN_WIRE_NAME)
            _add_submodule_instance(
                self.logic,
                neq_inst,
                neq_func,
                [("left", cond_wire, eff_l), ("right", zero_wire, eff_r)],
                neq_out,
                LOGIC.BOOL_C_TYPE,
                stmt,
                self.src_file,
            )
            cond_wire = neq_out

        # ── Clock-enable MUX wires for each branch ──
        # true_ce  = MUX(cond, parent_ce, 0)  — active only when condition is true
        # false_ce = MUX(cond, 0, parent_ce)  — active only when condition is false
        # These are permanent additions to self.logic (wires/instances accumulate).
        parent_ce_wire = self.logic.clock_enable_wires[-1]
        zero_ce_wire, _ = self._elab_python_value(0, stmt)
        mux_ce_func = f"{LOGIC.MUX_LOGIC_NAME}_{LOGIC.BOOL_C_TYPE}"

        true_ce_inst = self._inst(f"TRUE_{LOGIC.CLOCK_ENABLE_NAME}_mux", stmt)
        true_ce_mux_out = _port_wire(true_ce_inst, LOGIC.RETURN_WIRE_NAME)
        true_ce_wire = _alias(
            f"{self.loop_instance_prefix}TRUE_{LOGIC.CLOCK_ENABLE_NAME}",
            self.src_file,
            stmt,
        )
        _add_submodule_instance(
            self.logic,
            true_ce_inst,
            mux_ce_func,
            [
                ("cond", cond_wire, LOGIC.BOOL_C_TYPE),
                ("iftrue", parent_ce_wire, LOGIC.BOOL_C_TYPE),
                ("iffalse", zero_ce_wire, LOGIC.BOOL_C_TYPE),
            ],
            true_ce_mux_out,
            LOGIC.BOOL_C_TYPE,
            stmt,
            self.src_file,
        )
        _add_wire(self.logic, true_ce_wire, LOGIC.BOOL_C_TYPE)
        _connect(self.logic, true_ce_mux_out, true_ce_wire)

        false_ce_inst = self._inst(f"FALSE_{LOGIC.CLOCK_ENABLE_NAME}_mux", stmt)
        false_ce_mux_out = _port_wire(false_ce_inst, LOGIC.RETURN_WIRE_NAME)
        false_ce_wire = _alias(
            f"{self.loop_instance_prefix}FALSE_{LOGIC.CLOCK_ENABLE_NAME}",
            self.src_file,
            stmt,
        )
        _add_submodule_instance(
            self.logic,
            false_ce_inst,
            mux_ce_func,
            [
                ("cond", cond_wire, LOGIC.BOOL_C_TYPE),
                ("iftrue", zero_ce_wire, LOGIC.BOOL_C_TYPE),
                ("iffalse", parent_ce_wire, LOGIC.BOOL_C_TYPE),
            ],
            false_ce_mux_out,
            LOGIC.BOOL_C_TYPE,
            stmt,
            self.src_file,
        )
        _add_wire(self.logic, false_ce_wire, LOGIC.BOOL_C_TYPE)
        _connect(self.logic, false_ce_mux_out, false_ce_wire)

        # Snapshot pre-if state (env and alias chains only; wires/instances accumulate)
        env_snap = dict(self.env)
        aliases_snap = {
            k: list(v) for k, v in self.logic.wire_aliases_over_time.items()
        }

        # ── True branch ──
        self.logic.clock_enable_wires.append(true_ce_wire)
        if isinstance(stmt, ast.IfExp):
            true_value = self._elab_expr(stmt.body)
        else:
            for s in stmt.body:
                self._elab_stmt(s)
        self.logic.clock_enable_wires.pop()
        env_true = dict(self.env)
        aliases_true = {
            k: list(v) for k, v in self.logic.wire_aliases_over_time.items()
        }

        # ── Restore snapshot, then elaborate false branch ──
        self.env = dict(env_snap)
        self.logic.wire_aliases_over_time = {
            k: list(v) for k, v in aliases_snap.items()
        }
        self.logic.clock_enable_wires.append(false_ce_wire)
        if isinstance(stmt, ast.IfExp):
            false_value = self._elab_expr(stmt.orelse)
        else:
            for s in stmt.orelse:
                self._elab_stmt(s)
        self.logic.clock_enable_wires.pop()
        env_false = dict(self.env)
        aliases_false = {
            k: list(v) for k, v in self.logic.wire_aliases_over_time.items()
        }

        # ── Restore snapshot again (MUX outputs will extend from here) ──
        self.env = dict(env_snap)
        self.logic.wire_aliases_over_time = {
            k: list(v) for k, v in aliases_snap.items()
        }

        # ── Collect driven ref_toks patterns from both branches ──
        # Key: alias_prefix string (encodes ref_toks shape, VAR positions as "VAR")
        # Value: (ref_toks, mux_type)
        driven: dict = {}

        def _collect_new(aliases_after, aliases_before):
            for base_var, after_list in aliases_after.items():
                # Skip variables first declared inside this if (not in pre-if env)
                if base_var not in env_snap:
                    continue
                before_list = aliases_before.get(base_var, [])
                for alias in after_list[len(before_list) :]:
                    ref_toks = self.logic.alias_to_driven_ref_toks.get(alias)
                    mux_type = self.logic.wire_to_c_type.get(alias)
                    if ref_toks is None or mux_type is None:
                        continue
                    key = _ref_toks_to_alias_prefix(ref_toks)
                    if key not in driven:
                        driven[key] = (ref_toks, mux_type)

        _collect_new(aliases_true, aliases_snap)
        _collect_new(aliases_false, aliases_snap)

        # ── Reduce to minimal covering set ──
        # Pass 1: if all children of a parent are driven, replace with parent.
        # Pass 2: remove ref_toks covered by a more general prefix in the set.
        driven = _reduce_driven_ref_toks(driven, env_snap, self.parser_state)

        # ── Emit one MUX per driven pattern ──
        for key, (ref_toks, mux_type) in driven.items():
            base_var = ref_toks[0]

            # Produce iftrue wire from the true-branch state
            true_wire = self._read_branch_coverage(
                ref_toks, mux_type, env_true, aliases_true, stmt, "true"
            )
            # Produce iffalse wire from the false-branch state (= pre-if if no else)
            false_wire = self._read_branch_coverage(
                ref_toks, mux_type, env_false, aliases_false, stmt, "false"
            )

            # Emit MUX(cond, iftrue, iffalse)
            mux_suffix = mux_type.replace("[", "_").replace("]", "")
            mux_func = f"{LOGIC.MUX_LOGIC_NAME}_{mux_suffix}"
            # Include ref_toks key in tag so multiple MUXes from one if don't collide
            mux_tag = f"{mux_func}_if_{key}"
            mux_inst = self._inst(mux_tag, stmt)
            mux_output = _port_wire(mux_inst, LOGIC.RETURN_WIRE_NAME)
            _add_submodule_instance(
                self.logic,
                mux_inst,
                mux_func,
                [
                    ("cond", cond_wire, LOGIC.BOOL_C_TYPE),
                    ("iftrue", true_wire, mux_type),
                    ("iffalse", false_wire, mux_type),
                ],
                mux_output,
                mux_type,
                stmt,
                self.src_file,
            )

            # Record MUX output as a new alias, inheriting the driven ref_toks
            mux_alias = _alias(
                f"{self.loop_instance_prefix}{key}_if_mux", self.src_file, stmt
            )
            _add_wire(self.logic, mux_alias, mux_type)
            _connect(self.logic, mux_output, mux_alias)
            self.logic.wire_aliases_over_time.setdefault(base_var, []).append(mux_alias)
            self.logic.alias_to_orig_var_name[mux_alias] = base_var
            self.logic.alias_to_driven_ref_toks[mux_alias] = ref_toks

            # For concrete ref_toks, update env so future reads use the MUX output.
            # For variable ref_toks there's no single scalar env entry to point
            # at the MUX output, but stale descendants under the write's
            # concrete prefix must still be dropped (mirrors
            # _emit_var_ref_assign's own call to the same helper).
            if not _has_variable_index(ref_toks):
                env_key = _ref_toks_to_env_key(ref_toks)
                self.env[env_key] = (mux_alias, mux_type)
                self._invalidate_descendant_env(env_key)
            else:
                self._invalidate_env_for_var_write(ref_toks)

        if isinstance(stmt, ast.IfExp):
            return cond_wire, true_value, false_value

    def _elab_match(self, stmt):
        """Evaluate the subject once, then elaborate the first matching case."""
        bindings = {}

        def reference(node):
            name = _sanitize_vhdl_name(
                f"{MATCH_SUBJECT_PREFIX}[{_loc_str(self.src_file, node)}]"
            )
            return ast.copy_location(ast.Name(id=name, ctx=ast.Load()), node)

        subject = reference(stmt.subject)
        const = self._try_eval_const(stmt.subject)
        ctype = None
        enum = None
        if const is not None:
            self.const_env[subject.id] = const
        else:
            wire, ctype = self._elab_expr(stmt.subject)
            bindings[subject.id] = (wire, ctype)
            enum = self.parser_state.enum_info_dict.get(ctype)

        # IntEnum members compare by value in Python, including against plain
        # integers. Express known values in the subject's hardware type.
        cases = []
        for case in stmt.cases:
            values = _match_values(case.pattern, self.func_name, self.src_file)
            cases.append((case, [(v, self._try_eval_const(v)) for v in values]))
        members = {v: k for k, v in enum.id_to_int_val.items()} if enum else {}
        exhaustive = _match_covers_enum(enum, cases)
        branches = []
        for case, values in cases:
            if exhaustive and case is stmt.cases[-1]:
                # The earlier cases leave only this case's members, so it
                # needs no comparison: it is the chain's else.
                branches.append((case, []))
                continue
            alternatives = []
            for value, val in values:
                if const is not None and val is not None:
                    if const == val:
                        alternatives = []  # Only the guard is left to test.
                        break
                    continue
                if enum and isinstance(val, int):
                    if val not in members:
                        continue
                    ref = reference(value)
                    bindings[ref.id] = self._enum_const_wire(ctype, members[val], value)
                    value = ref
                elif (
                    ctype
                    and _ctype_is_int(ctype)
                    and getattr(type(val), "_pypeline_is_enum", False)
                ):
                    value = ast.copy_location(ast.Constant(value=int(val)), value)
                alternatives.append(value)
            else:
                if values and not alternatives:
                    continue  # No alternative can match the subject.
            branches.append((case, alternatives))

        self.env.update(bindings)
        saved_runtime_match = self._runtime_match
        self._runtime_match |= const is None
        try:
            for branch in _match_if_chain(subject, branches):
                self._elab_stmt(branch)
        finally:
            self._runtime_match = saved_runtime_match
        for key in bindings:
            del self.env[key]
        if const is not None:
            del self.const_env[subject.id]

    def _read_branch_coverage(
        self, ref_toks, mux_type, env_branch, aliases_branch, ast_node, branch_tag
    ):
        """Read a wire of mux_type representing ref_toks coverage from a branch state.
        Temporarily swaps env/aliases to the branch snapshot, reads, then restores.
        branch_tag ("true"/"false") disambiguates assembly instance names.
        """
        saved_env = self.env
        saved_aliases = self.logic.wire_aliases_over_time
        self.env = env_branch
        self.logic.wire_aliases_over_time = aliases_branch
        try:
            if not _has_variable_index(ref_toks):
                wire, _ = self._read_ref(
                    ref_toks, mux_type, ast_node, branch_tag=branch_tag
                )
            else:
                wire = self._assemble_var_ref_coverage(
                    ref_toks, mux_type, ast_node, branch_tag
                )
        finally:
            self.env = saved_env
            self.logic.wire_aliases_over_time = saved_aliases
        return wire

    def _assemble_var_ref_coverage(self, ref_toks, mux_type, ast_node, branch_tag=""):
        """Enumerate all concrete elem positions of variable ref_toks and assemble
        into mux_type via CONST_REF_RD assembly.
        Used to produce iftrue/iffalse MUX inputs for variable-indexed if-assignments.
        The branch_tag disambiguates the assembly instance name between true/false reads.
        """
        base_var = ref_toks[0]
        _, base_type = self.env[base_var]
        all_positions, elem_c_type = _get_var_ref_elem_positions(
            ref_toks, base_type, self.parser_state
        )

        # Read each concrete position from current (branch) env/aliases.
        # branch_tag must be forwarded (matches the concrete-ref_toks path in
        # _read_branch_coverage) -- otherwise a later loop iteration's false
        # branch, reading a prior iteration's own variable-indexed if-mux
        # alias, can request the exact same CONST_REF_RD func_name as this
        # iteration's true branch (variable tokens collapse to "VAR" in the
        # naming hash regardless of which AST node produced them), and the
        # two instances collide.
        pos_wires = []
        for pos in all_positions:
            wire, _ = self._read_ref(pos, elem_c_type, ast_node, branch_tag=branch_tag)
            pos_wires.append(wire)

        if len(pos_wires) == 1:
            return pos_wires[0]

        # Assemble N elem wires into mux_type via CONST_REF_RD assembly.
        # DUMMY_OUT is a pseudo-variable used only for the ref_toks structure
        # passed to the backend. It must be in self.logic.wire_to_c_type so
        # BUILD_C_BUILT_IN_SUBMODULE_FUNC_LOGIC can look up the base type.
        # We add it to wire_to_c_type only (not wires) to avoid a spurious
        # VHDL signal declaration. Name is unique per mux_type; no underscores
        # at boundaries (VHDL identifiers cannot start/end with underscores).
        mux_type_tag = mux_type.replace("[", "x").replace("]", "")
        DUMMY_OUT = f"cov_assemble_{mux_type_tag}"
        self.logic.wire_to_c_type[DUMMY_OUT] = mux_type

        output_elem_paths = _get_elem_positions((DUMMY_OUT,), mux_type, elem_c_type)
        input_ports = []
        for k, (elem_path, elem_wire) in enumerate(zip(output_elem_paths, pos_wires)):
            input_ports.append((f"ref_toks_{k}", elem_wire, elem_c_type))
        ref_prefix = _ref_toks_to_alias_prefix(ref_toks)
        asm_func = _const_ref_rd_func_name(
            mux_type, mux_type, (DUMMY_OUT,), output_elem_paths
        )
        asm_tag = f"{asm_func}_if_cov_{ref_prefix}_{branch_tag}"
        asm_inst = self._inst(asm_tag, ast_node)
        asm_output = _port_wire(asm_inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            asm_inst,
            asm_func,
            input_ports,
            asm_output,
            mux_type,
            ast_node,
            self.src_file,
        )
        self.logic.ref_submodule_instance_to_ref_toks[asm_inst] = (DUMMY_OUT,)
        self.logic.ref_submodule_instance_to_input_port_driven_ref_toks[asm_inst] = (
            output_elem_paths
        )
        return asm_output

    # ── expressions ──────────────────────────

    def _elab_expr(self, expr):
        if isinstance(expr, ast.Name):
            return self._elab_name(expr)
        elif isinstance(expr, ast.Constant):
            if not isinstance(expr.value, int):
                raise NotImplementedError(f"Unsupported constant value: {expr.value!r}")
            return self._elab_python_value(expr.value, expr)
        elif isinstance(expr, ast.UnaryOp):
            return self._elab_unary(expr)
        elif isinstance(expr, ast.BinOp):
            return self._elab_binop(expr)
        elif isinstance(expr, ast.Compare):
            return self._elab_compare(expr)
        elif isinstance(expr, ast.Call):
            return self._elab_call(expr)
        elif isinstance(expr, ast.Tuple):
            return self._elab_tuple_concat(expr)
        elif isinstance(expr, ast.BoolOp):
            return self._elab_bool_op(expr)
        elif isinstance(expr, (ast.Subscript, ast.Attribute)):
            if isinstance(expr, ast.Subscript):
                result = self._try_elab_bit_slice(expr)
                if result is not None:
                    return result
            # Module-qualified global wire read: file_a.main_a_out
            if isinstance(expr, ast.Attribute):
                mangled = self._module_wire_key(expr.value, expr.attr)
                if mangled is not None:
                    if mangled not in self.env:
                        self._declare_global_read_wire(mangled)
                    self._note_global_read((mangled,), expr)
                    wire, typ = self.env[mangled]
                    if _is_scalar(typ, self.parser_state):
                        return wire, typ
                    return self._read_ref((mangled,), typ, expr)
            # Enum member constant: state_t.IDLE
            if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
                type_name = expr.value.id
                member_name = expr.attr
                type_obj = self.module_globals.get(type_name) or self.const_env.get(
                    type_name
                )
                if type_obj is not None and getattr(
                    type_obj, "_pypeline_is_enum", False
                ):
                    _register_enum(type_obj, self.parser_state)
                    enum_ctype = type_obj._pypeline_ctype_name
                    enum_info = self.parser_state.enum_info_dict.get(enum_ctype)
                    if enum_info and member_name in enum_info.id_to_int_val:
                        return self._enum_const_wire(enum_ctype, member_name, expr)
            return self._elab_ref_read(expr)
        elif isinstance(expr, ast.IfExp):
            return self._elab_if_expr(expr)
        else:
            raise NotImplementedError(f"Unsupported expr: {ast.dump(expr)}")

    def _elab_name(self, expr):
        python_name = expr.id
        hw_name = _sanitize_vhdl_name(python_name)  # VHDL-safe name for env lookup
        # 1. Hardware env (keyed by sanitized name)
        if hw_name in self.env:
            self._note_global_read((hw_name,), expr)
            wire, typ = self.env[hw_name]
            if _is_scalar(typ, self.parser_state):
                return wire, typ
            return self._read_ref((hw_name,), typ, expr)
        # 2. Elaboration const_env — Python name (const_env uses original Python names)
        if python_name in self.const_env:
            return self._elab_python_value(self.const_env[python_name], expr)
        # 3. Global wire (Wire[T] declared at module level) — lazy read init
        # _resolve_global_wire handles both direct names and module-prefixed names
        # for sub-file functions (e.g. bare 'main_a_in' -> 'file_a_main_a_in').
        # Before module globals: a wire with an initializer (make_clock, a
        # Fifo[T]'s hardware) is also bound to that value at module level.
        global_key = self._resolve_global_wire(python_name)
        if global_key is not None:
            self._declare_global_read_wire(global_key)
            self._note_global_read((global_key,), expr)
            wire, typ = self.env[global_key]
            if _is_scalar(typ, self.parser_state):
                return wire, typ
            return self._read_ref((global_key,), typ, expr)
        # 4. Module globals (N, M, etc.) — emit as CONST wire if used as hardware value
        if python_name in self.module_globals:
            val = self.module_globals[python_name]
            if isinstance(val, (int, bool)):
                return self._elab_python_value(val, expr)
            raise ElaborationError(
                f"Module global '{python_name}' ({type(val).__name__}) "
                f"is not a hardware-usable value"
            )
        # 5. A -D design parameter read as an injected global (pypeline
        # SET_DESIGN_PARAMS puts those in builtins; like Python, any module
        # binding above shadows it)
        if python_name in _pypeline_mod._design_param_injected:
            val = getattr(builtins, python_name)
            if isinstance(val, (int, bool)):
                return self._elab_python_value(val, expr)
            raise ElaborationError(
                f"-D design parameter '{python_name}' ({type(val).__name__}) "
                f"is not a hardware-usable value"
            )
        raise ElaborationError(
            f"Unknown name '{python_name}' in func '{self.func_name}'"
        )

    def _enum_const_wire(self, ctype, member, node):
        """A CONST wire of enum type `ctype` holding `member`, named by `node`'s location."""
        wire = (
            LOGIC.CONST_PREFIX
            + member
            + LOGIC.ENUM_CONST_MARKER
            + _loc_str(self.src_file, node)
        )
        _add_wire(self.logic, wire, ctype)
        return wire, ctype

    def _elab_python_value(self, val, ast_node):
        """Emit a plain Python int/bool as a CONST wire in the hardware graph.

        A SimVal (val carries a real `._ctype`, e.g. the result of
        const-folding a cast like `uint16_t(5)` -- _CTypeMeta.__call__ is a
        real callable now, so _try_eval_const's eval() actually executes it)
        is emitted at ITS OWN ctype, not the minimum-width type
        _infer_const_ctype would otherwise compute from the bare value --
        otherwise a fully-constant cast expression would silently narrow
        (uint16_t(5) -> inferred uint3_t), corrupting anything width-
        sensitive downstream (concat, a Reg[T] init, a bit slice).
        """
        if not isinstance(val, (int, bool)):
            raise ElaborationError(
                f"Cannot emit non-int Python value as hardware: {val!r}"
            )
        ctype = getattr(val, "_ctype", None)
        if ctype is not None:
            typ = getattr(ctype, "_pypeline_ctype_name", None) or str(ctype)
        else:
            typ = _infer_const_ctype(val)
        coord_str = _loc_str(self.src_file, ast_node)
        # The VHDL writer parses this part of the name as a number, including
        # for bool literals, parameters and context.is_sim.
        literal = int(val) if isinstance(val, bool) else val
        const_wire = f"{LOGIC.CONST_PREFIX}{literal}_{coord_str}"
        _add_wire(self.logic, const_wire, typ)
        return const_wire, typ

    def _elab_str_literal(self, py_str, target_ctype, ast_node):
        """Emit a Python str literal as a single CONST wire, mirroring how PipelineC's C
        frontend elaborates string literals (C_TO_LOGIC.NON_ENUM_CONST_VALUE_STR_TO_LOGIC /
        BUILD_CONST_WIRE): the literal's text lives directly in the wire name, and gets
        recovered later by the shared VHDL backend's GET_VAL_STR_FROM_CONST_WIRE (splits on
        "_", takes the first token) -- so, like the C frontend, a literal containing "_"
        will be truncated on readback. This is an accepted, pre-existing limitation shared
        with the C frontend, not something new here.

        If target_ctype is a known char/uint8_t array type, the wire's c_type is set to
        target_ctype directly (not the literal's own length) -- this is what lets a
        shorter literal be zero-padded into a longer declared array for free, via the
        existing VHDL to_byte_array() helper (already zero-inits its full output before
        copying in the literal's characters). Raises if the literal is longer than the
        declared target array.
        """
        coord_str = _loc_str(self.src_file, ast_node)
        if target_ctype is not None and not _is_array(target_ctype):
            raise ElaborationError(
                f"{_str_to_scalar_message(py_str, target_ctype)} "
                f"(at {self.src_file}:{getattr(ast_node, 'lineno', '?')})"
            )
        # Wire value carries literal surrounding quotes, matching the C frontend's own
        # string-constant wire encoding (c_ast string constants keep their quote chars
        # in .value) -- VHDL.C_CONST_STR_TO_VHDL_CONST_STR expects them already present,
        # it only does escape substitution, not quoting.
        const_wire = f'{LOGIC.CONST_PREFIX}"{py_str}"_{coord_str}'
        if (
            target_ctype is not None
            and _is_array(target_ctype)
            and target_ctype[: target_ctype.index("[")] in ("char", "uint8_t")
        ):
            n = _array_first_dim(target_ctype)
            if len(py_str) > n:
                raise ElaborationError(
                    f"String literal {py_str!r} (len {len(py_str)}) exceeds "
                    f"declared array size {n} ({target_ctype!r})"
                )
            typ = target_ctype
        else:
            typ = f"char[{len(py_str)}]"
        _add_wire(self.logic, const_wire, typ)
        return const_wire, typ

    def _elab_ref_read(self, expr):
        """Elaborate a subscript or attribute RHS. Routes to VAR or CONST path."""
        ref_toks, wire_key = self._parse_ref_toks(expr)
        base_var = ref_toks[0]
        if wire_key is not None and base_var not in self.env:
            self._declare_global_read_wire(base_var)
        if base_var not in self.env:
            # Not a declared hardware variable/wire -- e.g. a plain module-level or
            # closure Python list read in value context (CQ[j]). Mirror _elab_name's
            # const_env/module_globals fallback instead of indexing self.env blindly.
            const_val = self._try_eval_const(expr)
            if const_val is not None:
                return self._elab_python_value(const_val, expr)
            raise ElaborationError(
                f"Unknown reference base '{base_var}' in func '{self.func_name}'"
            )
        _, base_type = self.env[base_var]
        c_type = _ref_toks_to_ctype(ref_toks, base_type, self.parser_state)
        self._note_global_read(ref_toks, expr)
        if _has_variable_index(ref_toks):
            return self._emit_var_ref_rd(ref_toks, c_type, expr)
        return self._read_ref(ref_toks, c_type, expr)

    def _bit_base_key(self, python_name):
        """The env key of the hardware value that the bare name python_name
        names as the base of a bit select or bit store, else None. In
        _elab_name's order: the sanitized name when env holds it (a local, a
        parameter, a register, a global wire declared under its bare name);
        None for an elaboration constant; then the global wire's registry key
        from _resolve_global_wire. That key is module-prefixed in an imported
        module, and a wire this function only reads is not in env before its
        first read. Declares nothing. Shared by _try_elab_bit_slice (reads)
        and _try_elab_bit_slice_assign (stores)."""
        hw_name = _sanitize_vhdl_name(python_name)
        if hw_name in self.env:
            return hw_name
        if python_name in self.const_env:
            return None
        return self._resolve_global_wire(python_name)

    def _bit_bounds(self, slc, base_desc, base_type, what):
        """(first, last) of the bit select or bit slice subscript slc on an integer
        of type base_type: x[i], x[first:last], or x[S] where S is a constant
        slice(first, last). Compile-time bounds keep their written order.
        Returns None for a non-slice index that does not fold to a
        constant (an index read from a hardware value); the caller decides what
        that means. Raises ElaborationError for a slice with a missing or
        non-constant bound, and for a bit outside base_type. what names the
        operation in those messages. Shared by _try_elab_bit_slice (reads) and
        _try_elab_bit_slice_assign (stores)."""
        if isinstance(slc, ast.Slice):
            # x[15:0]: both bounds must be constants
            if slc.lower is None or slc.upper is None:
                raise ElaborationError(
                    f"{what} on '{base_desc}' requires both bounds: e.g. x[15:0]"
                )
            first = self._try_resolve_int_constant(slc.lower)
            last = self._try_resolve_int_constant(slc.upper)
            if first is None or last is None:
                raise ElaborationError(
                    f"{what} bounds on '{base_desc}' must be compile-time constants"
                )
        else:
            # x[i]: one bit, i a literal or a const_env/globals name or expression
            bit_val = self._try_resolve_int_constant(slc)
            if bit_val is not None:
                first = last = bit_val
            else:
                # A slice object in const_env, e.g. S = slice(hi, lo); x[S]
                slice_val = self._try_eval_const(slc)
                if not isinstance(slice_val, slice):
                    return None
                if slice_val.start is None or slice_val.stop is None:
                    raise ElaborationError(
                        f"{what} on '{base_desc}' requires both bounds: e.g. slice(hi, lo)"
                    )
                first, last = int(slice_val.start), int(slice_val.stop)
        _, width = _ctype_info(base_type)
        if min(first, last) < 0 or max(first, last) >= width:
            raise ElaborationError(
                f"{what} [{first}:{last}] out of range for {base_type} (width={width})"
            )
        return first, last

    def _try_elab_bit_slice(self, expr):
        """Attempt to elaborate x[bit] or x[high:low] as a bit-select/slice submodule.
        Returns (wire, type) on success, None if the expression is not a bit slice
        (falls through to _elab_ref_read for normal array/struct access).
        Both the bit index and slice bounds must be compile-time constants
        (_bit_bounds); a hardware index falls through too.
        Supports bare names (locals, parameters, registers and global wires,
        through _bit_base_key) and struct fields accessed by attribute or name.
        """
        base_node = expr.value
        if isinstance(base_node, ast.Name):
            base_key = self._bit_base_key(base_node.id)
            if base_key is None:
                return None
            # Test the type before _elab_name declares a global wire's read:
            # an array or struct base is an index, read on the ref path.
            if base_key in self.env:
                base_type = self.env[base_key][1]
            else:
                base_type = self.parser_state.global_vars[base_key].type_name
            if not _ctype_is_int(base_type):
                return None
            base_wire, base_type = self._elab_name(base_node)
            base_desc = base_node.id
        elif isinstance(base_node, ast.Attribute) or (
            isinstance(base_node, ast.Subscript)
            and isinstance(self._try_eval_const(base_node.slice), str)
        ):
            # struct.field[bit] or struct[name][bit] — elaborate the field access to get wire + type
            try:
                base_wire, base_type = self._elab_expr(base_node)
            except Exception:
                return None
            base_desc = ast.unparse(base_node) if hasattr(ast, "unparse") else "expr"
        else:
            return None
        if not _ctype_is_int(base_type):
            return None

        bounds = self._bit_bounds(expr.slice, base_desc, base_type, "Bit slice")
        if bounds is None:
            return None  # x[i] with a hardware i: not a bit select (#362)
        return self._emit_bit_slice(base_wire, base_type, *bounds, expr)

    def _emit_bit_slice(self, base_wire, base_type, first, last, expr):
        prefix = base_type.replace("_t", "")
        func_name = f"{prefix}_{first}_{last}"
        out_type = f"uint{abs(first - last) + 1}_t"
        _register_bit_manip_logic(
            func_name, ["x"], [base_type], out_type, self.parser_state
        )
        _record_bit_manip_render(
            self.parser_state, func_name, "__slice__", (first, last)
        )

        inst = self._inst(func_name, expr)
        port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            func_name,
            [("x", base_wire, base_type)],
            port_return,
            out_type,
            expr,
            self.src_file,
        )
        return port_return, out_type

    def _elab_tuple_concat(self, expr):
        """Elaborate (a, b, ...) as a chain of bit-concat submodule instances.
        All elements must be unsigned integer hardware wires. Chains left-associatively:
        (a, b, c) → uint{wa+wb+wc}_t = uint{wa+wb}_uint{wc}(uint{wa}_uint{wb}(a, b), c)
        """
        if len(expr.elts) < 2:
            raise ElaborationError("Tuple concat requires at least 2 elements")

        acc_wire, acc_type = self._elab_expr(expr.elts[0])
        if not _ctype_is_int(acc_type) or _ctype_info(acc_type)[0]:
            raise ElaborationError(
                f"Tuple concat element must be an unsigned integer type, got {acc_type!r}"
            )

        for elt in expr.elts[1:]:
            elt_wire, elt_type = self._elab_expr(elt)
            if not _ctype_is_int(elt_type) or _ctype_info(elt_type)[0]:
                raise ElaborationError(
                    f"Tuple concat element must be an unsigned integer type, got {elt_type!r}"
                )
            _, acc_w = _ctype_info(acc_type)
            _, elt_w = _ctype_info(elt_type)
            acc_prefix = acc_type.replace("_t", "")
            elt_prefix = elt_type.replace("_t", "")
            func_name = f"{acc_prefix}_{elt_prefix}"
            out_type = f"uint{acc_w + elt_w}_t"
            _register_bit_manip_logic(
                func_name, ["x", "y"], [acc_type, elt_type], out_type, self.parser_state
            )
            _record_bit_manip_render(self.parser_state, func_name, "concat", ())
            inst = self._inst(func_name, elt)
            port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
            _add_submodule_instance(
                self.logic,
                inst,
                func_name,
                [("x", acc_wire, acc_type), ("y", elt_wire, elt_type)],
                port_return,
                out_type,
                elt,
                self.src_file,
            )
            acc_wire, acc_type = port_return, out_type

        return acc_wire, acc_type

    def _try_elab_bit_slice_assign(self, target, rhs_wire, rhs_type, stmt):
        """Handle x[15:0] = y and x[3] = y: a bit store into a scalar integer.
        Reads current wire for x, instantiates a bit_assign submodule, aliases x to result.
        Returns True if handled, False if the target is not a bit store.
        The bit index and both slice bounds must be compile-time constants
        (_bit_bounds); a hardware bit index is an ElaborationError.
        """
        base_node = target.value
        if not isinstance(base_node, ast.Name):
            return False
        # A global wire this function writes is in env from the start
        # (_declare_global_write_wire), under its registry key.
        x_name = self._bit_base_key(base_node.id)
        if x_name is None or x_name not in self.env:
            return False
        old_wire, base_type = self.env[x_name]
        if not _ctype_is_int(base_type):
            return False

        bounds = self._bit_bounds(
            target.slice, base_node.id, base_type, "Bit-slice assign"
        )
        if bounds is None:
            # x[i] = y with a hardware i. Returning False would send the integer
            # on to _emit_var_ref_assign, which would index it as an array.
            _, base_w = _ctype_info(base_type)
            slc = target.slice
            idx = slc.id if isinstance(slc, ast.Name) else "i"
            raise ElaborationError(
                f"Bit store '{base_node.id}[{idx}] = ...' in func '{self.func_name}' "
                f"({self.src_file}:{target.lineno}): the bit index of an integer must "
                f"be a compile-time constant, and '{idx}' is a hardware value. To "
                f"write a bit chosen at run time, split the value into bits: "
                f"'bits: uint1_t[{base_w}] = uint_to_array_le({base_node.id}, 1)', "
                f"'bits[{idx}] = ...', then '{base_node.id} = array_to_uint_le(bits)'"
            )
        first, last = bounds
        expected_rhs_w = abs(first - last) + 1
        if not _ctype_is_int(rhs_type):
            raise ElaborationError(
                f"Bit-slice assign RHS must be an integer type, got {rhs_type!r}"
            )
        _, rhs_w = _ctype_info(rhs_type)
        if rhs_w != expected_rhs_w:
            raise ElaborationError(
                f"Bit-slice assign [{first}:{last}] expects {expected_rhs_w}-bit RHS, "
                f"got {rhs_type!r} ({rhs_w} bits)"
            )
        if first < last:
            rhs_wire, rhs_type = self._emit_bit_slice(
                rhs_wire, rhs_type, 0, rhs_w - 1, target
            )
        low = min(first, last)

        base_prefix = base_type.replace("_t", "")
        rhs_prefix = rhs_type.replace("_t", "")
        func_name = f"{base_prefix}_{rhs_prefix}_{low}"
        _register_bit_manip_logic(
            func_name, ["inp", "x"], [base_type, rhs_type], base_type, self.parser_state
        )
        _record_bit_manip_render(self.parser_state, func_name, "bit_assign", (low,))

        inst = self._inst(func_name, target)
        result_wire = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            func_name,
            [("inp", old_wire, base_type), ("x", rhs_wire, rhs_type)],
            result_wire,
            base_type,
            target,
            self.src_file,
        )
        self._write_ref((x_name,), result_wire, base_type, stmt)
        return True

    def _has_method_call(self, expr):
        """An unselected method must neither write back nor advance its registers."""
        for node in ast.walk(expr):
            if isinstance(node, ast.Call):
                method = None
                if isinstance(node.func, ast.Attribute):
                    owner = self._peek_target_ctype(node.func.value)
                    method = _pypeline_mod.get_struct_method(owner, node.func.attr)
                method = method or self._class_qualified_method(node.func)
                if method is not None and not getattr(
                    method, "_pypeline_handshake_method", False
                ):
                    return True
        return False

    def _class_qualified_method(self, func):
        """The struct method `func` names without a receiver, as point_t.total."""
        target = self._try_eval_const(func)
        if inspect.isfunction(target) and hasattr(
            target, "_pypeline_struct_method_owner"
        ):
            return target
        return None

    def _split_class_receiver(self, expr, method):
        """Take the receiver out of point_t.total(p, ...). Returns the call
        without it, its AST node and, when passed as self=, its keyword index."""
        name = method._pypeline_struct_method_name
        if getattr(method, "_pypeline_method_modifies", False):
            raise ElaborationError(
                f"Modifying method '{name}()' must be called as receiver.{name}(...)",
                expr,
            )
        args = list(expr.args)
        keywords = list(expr.keywords)
        index = next((i for i, kw in enumerate(keywords) if kw.arg == "self"), None)
        if index is not None and args:
            raise ElaborationError(
                f"'{ast.unparse(expr.func)}()' got multiple values for argument 'self'",
                expr,
            )
        if index is not None:
            receiver = keywords.pop(index).value
        elif args:
            receiver = args.pop(0)
        else:
            raise ElaborationError(
                self._class_receiver_message(
                    expr, method._pypeline_struct_method_owner
                ),
                expr,
            )
        call = ast.copy_location(
            ast.Call(func=expr.func, args=args, keywords=keywords), expr
        )
        return call, receiver, index

    def _class_receiver_message(self, expr, owner):
        return (
            f"'{ast.unparse(expr.func)}()' needs a '{owner.__name__}' receiver "
            "as its first argument"
        )

    def _elab_class_receiver(self, node, owner, expr):
        """Elaborate the receiver of a class-qualified call and check its type.
        A constant is bound by value, but never by running a hardware function."""
        owner_type = _inner_ctype_to_str(owner, self.parser_state)
        value = None
        if not any(
            isinstance(sub, ast.Call)
            and "return"
            in getattr(self._try_eval_const(sub.func), "__annotations__", {})
            for sub in ast.walk(node)
        ):
            value = self._try_eval_const(node)
        ctor = None
        if isinstance(node, ast.Call) and not self._is_cast_call(node):
            ctor = self._try_eval_const(node.func)
        wire = None
        if hasattr(type(value), "_fields"):
            given = type(value)
        elif hasattr(ctor, "_fields"):
            given = ctor
        elif isinstance(node, ast.Constant) and not isinstance(node.value, int):
            given = None if node.value is None else type(node.value).__name__
        elif isinstance(node, ast.List):
            given = "list"
        else:
            wire, given = self._elab_expr(node)
        given_type = (
            None if given is None else _inner_ctype_to_str(given, self.parser_state)
        )
        if given_type != owner_type:
            cls = _pypeline_mod._struct_by_ctype_name.get(given_type, given_type)
            problem = (
                "which has no value"
                if cls is None
                else f"which has type '{getattr(cls, '__name__', cls)}'"
            )
            raise ElaborationError(
                f"{self._class_receiver_message(expr, owner)}, "
                f"not '{ast.unparse(node)}', {problem}",
                expr,
            )
        if wire is not None:
            return wire, owner_type
        name = self._inline_ctor_name(node) + "_receiver"
        self._declare_var(name, owner_type, node)
        if hasattr(type(value), "_fields"):
            self._elab_compound_init_from_pyval(name, value, node)
        else:
            self._elab_compound_init(name, node, node, fresh_zero=True)
        return self._read_ref((name,), owner_type, node)

    def _reject_wrapped_method(self, expr):
        """A partial, or a bound method under another name, hides the receiver."""
        target = self._try_eval_const(expr.func)
        wrapped = target
        while (
            isinstance(wrapped, functools.partial)
            or getattr(wrapped, "_is_auto_pipeline_pragma", False)
            or getattr(wrapped, "_is_auto_fsm_pragma", False)
            or getattr(wrapped, "_is_auto_comb_area_opt_pragma", False)
            or getattr(wrapped, "_is_auto_comb_delay_opt_pragma", False)
        ):
            wrapped = wrapped.func
        if not hasattr(wrapped, "_pypeline_struct_method_owner"):
            return
        name = getattr(wrapped, "_pypeline_struct_method_name", wrapped.__name__)
        if wrapped is target and (
            not inspect.ismethod(target)
            or (isinstance(expr.func, ast.Attribute) and expr.func.attr == name)
        ):
            return
        raise ElaborationError(
            f"'{ast.unparse(expr.func)}()' wraps struct method '{name}()'; "
            f"call it as receiver.{name}(...)",
            expr,
        )

    def _reject_missing_method(self, expr):
        """Name the type that lacks the called method, as in point_t.totl(p).
        Returns when the call is on a module or on something unresolved."""
        owner = self._peek_target_ctype(expr.func.value)
        if owner is None:
            value = self._try_eval_const(expr.func.value)
            if value is None or isinstance(value, _types.ModuleType):
                return
            owner = value if isinstance(value, type) else type(value)
        owner = _pypeline_mod._struct_by_ctype_name.get(owner, owner)
        raise ElaborationError(
            f"'{getattr(owner, '__name__', owner)}' has no hardware method "
            f"'{expr.func.attr}' in call '{ast.unparse(expr.func)}()'",
            expr,
        )

    def _elab_if_expr(self, expr: ast.IfExp):
        """Elaborate a Python ternary expression:

            true_expr if cond else false_expr

        Compile-time constant conditions are folded away. Runtime conditions
        become a single MUX selecting between the elaborated branch values.
        """

        # ------------------------------------------------------------
        # Compile-time constant condition
        # ------------------------------------------------------------
        cond_val = self._try_eval_const(expr.test)
        if cond_val is not None:
            if cond_val:
                return self._elab_expr(expr.body)
            else:
                return self._elab_expr(expr.orelse)

        # ------------------------------------------------------------
        # Runtime condition
        # ------------------------------------------------------------
        if self._has_method_call(expr.body) or self._has_method_call(expr.orelse):
            cond_wire, (true_wire, true_type), (false_wire, false_type) = self._elab_if(
                expr
            )
        else:
            cond_wire, cond_type = self._elab_expr(expr.test)

            # Match _elab_if() semantics:
            # if x:   ==>   if x != 0:
            if cond_type != LOGIC.BOOL_C_TYPE:
                zero_wire, zero_type = self._elab_python_value(0, expr)

                if _ctype_is_int(cond_type) and _ctype_is_int(zero_type):
                    eff_l, eff_r, _ = _arith_promote(cond_type, zero_type)
                else:
                    eff_l, eff_r = cond_type, zero_type

                neq_func = _bin_func_name(
                    LOGIC.BIN_OP_NEQ_NAME,
                    eff_l,
                    eff_r,
                )

                neq_inst = self._inst(
                    f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{LOGIC.BIN_OP_NEQ_NAME}_ifexpr_cond",
                    expr,
                )

                neq_out = _port_wire(neq_inst, LOGIC.RETURN_WIRE_NAME)

                _add_submodule_instance(
                    self.logic,
                    neq_inst,
                    neq_func,
                    [
                        ("left", cond_wire, eff_l),
                        ("right", zero_wire, eff_r),
                    ],
                    neq_out,
                    LOGIC.BOOL_C_TYPE,
                    expr,
                    self.src_file,
                )

                cond_wire = neq_out

            # ------------------------------------------------------------
            # Elaborate both branch expressions
            # ------------------------------------------------------------
            true_wire, true_type = self._elab_expr(expr.body)
            false_wire, false_type = self._elab_expr(expr.orelse)

        if true_type != false_type:
            raise ElaborationError(
                "Ternary expression branches must have identical types: "
                f"{true_type} vs {false_type}"
            )

        # ------------------------------------------------------------
        # Emit MUX
        # ------------------------------------------------------------
        mux_suffix = true_type.replace("[", "_").replace("]", "")
        mux_func = f"{LOGIC.MUX_LOGIC_NAME}_{mux_suffix}"

        mux_inst = self._inst(f"{mux_func}_ifexpr", expr)
        mux_output = _port_wire(mux_inst, LOGIC.RETURN_WIRE_NAME)

        _add_submodule_instance(
            self.logic,
            mux_inst,
            mux_func,
            [
                ("cond", cond_wire, LOGIC.BOOL_C_TYPE),
                ("iftrue", true_wire, true_type),
                ("iffalse", false_wire, false_type),
            ],
            mux_output,
            true_type,
            expr,
            self.src_file,
        )

        return mux_output, true_type

    def _elab_unary(self, expr):
        op_name = UNARY_OP_MAP[type(expr.op)]
        operand_wire, typ = self._elab_expr(expr.operand)

        # Check for user-registered unary operator overload.
        import pypeline as _pypeline

        impl_name = _pypeline._unary_operator_registry.get((op_name, typ))
        if impl_name is None:
            impl_name = _pypeline._resolve_generic_unary_operator(op_name, typ)
        if impl_name is _pypeline.INFERRED:
            impl_name = None
        if impl_name is not None:
            callee_def = self._resolve_registered_impl(impl_name, expr)
            self._record_operator_impl(callee_def, op_name)
            inst = self._inst(
                impl_name if isinstance(impl_name, str) else impl_name.__name__, expr
            )
            ret_type = callee_def.wire_to_c_type[LOGIC.RETURN_WIRE_NAME]
            port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
            _add_submodule_instance(
                self.logic,
                inst,
                callee_def.func_name,  # canonical name, not registered alias
                [(callee_def.inputs[0], operand_wire, typ)],
                port_return,
                ret_type,
                expr,
                self.src_file,
            )
            return port_return, ret_type

        # Built-in path.
        # NEGATE on integers widens by 1 bit and makes signed (matches C_TO_LOGIC.C_AST_UNARY_OP_TO_LOGIC).
        ret_type = typ
        if op_name == LOGIC.UNARY_OP_NEGATE_NAME and _ctype_is_int(typ):
            _, width = _ctype_info(typ)
            ret_type = _int_ctype(True, width + 1)
        func_name = _unary_func_name(op_name, typ)
        inst = self._inst(f"{LOGIC.UNARY_OP_LOGIC_NAME_PREFIX}_{op_name}", expr)
        port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            func_name,
            [("expr", operand_wire, typ)],
            port_return,
            ret_type,
            expr,
            self.src_file,
        )
        return port_return, ret_type

    def _try_resolve_int_constant(self, expr):
        """Return the int value if expr is a compile-time integer constant, else None.
        Covers ast.Constant literals, ast.Name references into const_env/module_globals,
        and arbitrary arithmetic expressions (e.g. 1 << i where i is in const_env)."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, int):
            return int(expr.value)
        if isinstance(expr, ast.Name):
            name = expr.id
            # A declared hardware local shadows both, same rule as _elab_name --
            # otherwise arr[IDX] with a hardware IDX would fold to the module
            # global's value and silently read a fixed element.
            if _sanitize_vhdl_name(name) in self.env:
                return None
            if name in self.const_env and isinstance(self.const_env[name], (int, bool)):
                return int(self.const_env[name])
            if name in self.module_globals and isinstance(
                self.module_globals[name], (int, bool)
            ):
                return int(self.module_globals[name])
        val = self._try_eval_const(expr)
        if isinstance(val, (int, bool)) and not isinstance(val, type):
            return int(val)
        return None

    def _elab_bool_op(self, expr):
        """x and y  →  (x != 0) & (y != 0);  x or y  →  (x != 0) | (y != 0)."""
        const_val = self._try_eval_const(expr)
        if isinstance(const_val, (int, bool)) and not isinstance(const_val, type):
            return self._elab_python_value(int(const_val), expr)

        bin_op = ast.BitAnd() if isinstance(expr.op, ast.And) else ast.BitOr()

        def wrap_neq0(node):
            n = ast.Compare(
                left=node, ops=[ast.NotEq()], comparators=[ast.Constant(value=0)]
            )
            ast.copy_location(n, node)
            if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.NotEq):
                # The comparison already uses this span. Put the implicit
                # truth test at the end of its operand.
                n.lineno = node.end_lineno
                n.col_offset = node.end_col_offset
            ast.fix_missing_locations(n)
            return n

        if any(self._has_method_call(v) for v in expr.values[1:]):
            # Preserve Python short-circuiting when evaluating an operand
            # instantiates a method. Use the ordinary branch clock enables.
            is_and = isinstance(expr.op, ast.And)
            synth = wrap_neq0(expr.values[-1])
            for value in reversed(expr.values[:-1]):
                skip = ast.Constant(value=int(not is_and))
                synth = ast.copy_location(
                    ast.IfExp(
                        test=value,
                        body=synth if is_and else skip,
                        orelse=skip if is_and else synth,
                    ),
                    value,
                )
            return self._elab_expr(ast.fix_missing_locations(synth))

        synth = wrap_neq0(expr.values[0])
        for v in expr.values[1:]:
            rhs = wrap_neq0(v)
            synth = ast.BinOp(left=synth, op=bin_op, right=rhs)
            ast.copy_location(synth, v)
            if isinstance(v, ast.BinOp) and type(v.op) is type(bin_op):
                # The RHS already owns this operator at its source span.
                # Name the combining operator after the whole prefix instead.
                synth.lineno = expr.values[0].lineno
                synth.col_offset = expr.values[0].col_offset
            ast.fix_missing_locations(synth)
        return self._elab_expr(synth)

    def _elab_binop(self, expr):
        # If all operands are elaboration-time constants (e.g. n_bits - 1 - i where
        # n_bits is a closure var and i is a loop counter), emit a CONST wire directly.
        const_val = self._try_eval_const(expr)
        if isinstance(const_val, (int, bool)) and not isinstance(const_val, type):
            return self._elab_python_value(int(const_val), expr)

        op_name = BIN_OP_MAP[type(expr.op)]

        # Constant shifts use CONST_SL/SR_<n>_<type>; variable shifts use a
        # registered implementation.
        if op_name in (LOGIC.BIN_OP_SL_NAME, LOGIC.BIN_OP_SR_NAME):
            amount = self._try_resolve_int_constant(expr.right)
            if amount is not None:
                if amount < 0:
                    raise ElaborationError("negative shift count", expr)
                left_wire, l_type = self._elab_expr(expr.left)
                amount_str = str(amount)
                func_base_name = f"{LOGIC.CONST_PREFIX}{op_name}_{amount_str}"
                func_name = f"{func_base_name}_{l_type}"
                inst = self._inst(func_base_name, expr)
                port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
                _add_submodule_instance(
                    self.logic,
                    inst,
                    func_name,
                    [("x", left_wire, l_type)],
                    port_return,
                    l_type,
                    expr,
                    self.src_file,
                )
                return port_return, l_type
            else:
                # Variable shift — look up user-registered operator implementation.
                import pypeline as _pypeline

                # A plain negative constant has its minimum signed width,
                # rather than the widened type of a hardware negation.
                left = expr.left
                literal = (
                    self._try_eval_const(left)
                    if isinstance(left, ast.UnaryOp) and isinstance(left.op, ast.USub)
                    else None
                )
                if type(literal) is int:
                    left_wire, l_type = self._elab_python_value(literal, left)
                else:
                    left_wire, l_type = self._elab_expr(left)
                right_wire, r_type = self._elab_expr(expr.right)
                key = (op_name, l_type, r_type)
                impl_name = _pypeline._operator_registry.get(key)
                if impl_name is None:
                    impl_name = _pypeline._resolve_generic_operator(op_name, l_type, r_type)
                if impl_name is None or impl_name is _pypeline.INFERRED:
                    # Fall back to left-only match (right type derived from left)
                    impl_name = _pypeline._left_operator_registry.get((op_name, l_type))
                    if impl_name is None:
                        impl_name = _pypeline._resolve_generic_left_operator(op_name, l_type)
                if impl_name is _pypeline.INFERRED:
                    impl_name = None
                try:
                    impl_name = _pypeline.shift_operator_impl(
                        op_name, impl_name, l_type, r_type
                    )
                except TypeError as exc:
                    raise ElaborationError(str(exc), expr) from exc
                if impl_name is None:
                    raise NotImplementedError(
                        f"Variable shift ({l_type} {op_name} {r_type}) has no registered"
                        f" implementation. Call register_left_operator('{op_name}', {l_type},"
                        f" 'func_name') or register_operator('{op_name}', {l_type},"
                        f" {r_type}, 'func_name') in your design file."
                        f" (at {_loc_str(self.src_file, expr)})"
                    )
                return self._elab_registered_binary_operator(
                    op_name, impl_name, left_wire, right_wire, expr
                )

        left_wire, l_type = self._elab_expr(expr.left)
        right_wire, r_type = self._elab_expr(expr.right)

        # General registered operator check — covers any op (e.g. + on struct types).
        import pypeline as _pypeline

        _gen_impl = _pypeline._operator_registry.get((op_name, l_type, r_type))
        if _gen_impl is None:
            _gen_impl = _pypeline._resolve_generic_operator(op_name, l_type, r_type)
        if _gen_impl is None or _gen_impl is _pypeline.INFERRED:
            _gen_impl = _pypeline._left_operator_registry.get((op_name, l_type))
            if _gen_impl is None:
                _gen_impl = _pypeline._resolve_generic_left_operator(op_name, l_type)
        if _gen_impl is _pypeline.INFERRED:
            _gen_impl = None
        if _gen_impl is not None:
            return self._elab_registered_binary_operator(
                op_name, _gen_impl, left_wire, right_wire, expr
            )

        if op_name in _ARITH_OPS and _ctype_is_int(l_type) and _ctype_is_int(r_type):
            # Arithmetic ops: sign-promote inputs, compute full-precision output type.
            # e.g. uint32_t + uint8_t  -> eff: u32, u8;  out: uint33_t
            #      int32_t  + uint32_t -> eff: i32, i33; out: int34_t
            # Truncation to the LHS variable type happens at the assignment alias.
            eff_l_type, eff_r_type, result_signed = _arith_promote(l_type, r_type)
            out_type = _arith_output_type(
                op_name, eff_l_type, eff_r_type, result_signed
            )
        else:
            # Bitwise (and/or/xor) or non-integer types:
            # no sign promotion; output type matches left input.
            eff_l_type, eff_r_type = l_type, r_type
            out_type = l_type

        func_name = _bin_func_name(
            op_name, eff_l_type, eff_r_type, self.parser_state
        )
        inst = self._inst(f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{op_name}", expr)
        port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            func_name,
            [("left", left_wire, eff_l_type), ("right", right_wire, eff_r_type)],
            port_return,
            out_type,
            expr,
            self.src_file,
        )
        return port_return, out_type

    def _elab_compare(self, expr):
        op_name = BIN_OP_MAP[type(expr.ops[0])]
        left_wire, l_type = self._elab_expr(expr.left)
        right_wire, r_type = self._elab_expr(expr.comparators[0])

        # Registered operator check — comparisons are overloadable like any
        # other binary op (e.g. a soft int comparator, or float32_t < float32_t,
        # neither of which any built-in inferred path can produce).
        import pypeline as _pypeline

        _gen_impl = _pypeline._operator_registry.get((op_name, l_type, r_type))
        if _gen_impl is None:
            _gen_impl = _pypeline._resolve_generic_operator(op_name, l_type, r_type)
        if _gen_impl is None or _gen_impl is _pypeline.INFERRED:
            _gen_impl = _pypeline._left_operator_registry.get((op_name, l_type))
            if _gen_impl is None:
                _gen_impl = _pypeline._resolve_generic_left_operator(op_name, l_type)
        if _gen_impl is _pypeline.INFERRED:
            _gen_impl = None
        if _gen_impl is not None:
            return self._elab_registered_binary_operator(
                op_name, _gen_impl, left_wire, right_wire, expr
            )

        # Sign-promote so the VHDL backend compares matching-sign types.
        if _ctype_is_int(l_type) and _ctype_is_int(r_type):
            eff_l_type, eff_r_type, _ = _arith_promote(l_type, r_type)
        else:
            eff_l_type, eff_r_type = l_type, r_type
        func_name = _bin_func_name(
            op_name, eff_l_type, eff_r_type, self.parser_state
        )
        inst = self._inst(f"{LOGIC.BIN_OP_LOGIC_NAME_PREFIX}_{op_name}", expr)
        port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            func_name,
            [("left", left_wire, eff_l_type), ("right", right_wire, eff_r_type)],
            port_return,
            LOGIC.BOOL_C_TYPE,
            expr,
            self.src_file,
        )
        return port_return, LOGIC.BOOL_C_TYPE

    def _elab_call(self, expr):
        # AUTO_PIPELINE(func) instance call: MY_AP(x) — elaborate func as the
        # real submodule instance and tag it for auto-pipelining with the
        # instance's latency constraint and canonical latency-cache key. MY_AP
        # resolves as an ordinary Python value (closure cell or global);
        # constraint/func/key
        # are real attributes on the live object, so the callee needn't be
        # written as a literal direct-call expression and the tag can't leak
        # onto a nested call inside the arguments.
        auto_pipeline_call = None
        auto_fsm_call = None
        tag_probe = self._try_eval_const(expr.func)
        method_receiver_expr = None
        method_owner = None
        method_callable = None
        method_name = None
        class_receiver = None
        class_receiver_keyword = None
        class_method = self._class_qualified_method(expr.func)
        if class_method is None:
            self._reject_wrapped_method(expr)
        if class_method is not None:
            method_callable = class_method
            method_name = class_method._pypeline_struct_method_name
            method_owner = class_method._pypeline_struct_method_owner
            expr, class_receiver, class_receiver_keyword = self._split_class_receiver(
                expr, class_method
            )
            method_receiver_expr = class_receiver
        elif isinstance(expr.func, ast.Attribute):
            bound_value = getattr(tag_probe, "__self__", None)
            receiver_ctype = self._peek_target_ctype(expr.func.value)
            if receiver_ctype is None and hasattr(type(bound_value), "_fields"):
                receiver_ctype = type(bound_value)
            if receiver_ctype is not None:
                method_callable = _pypeline_mod.get_struct_method(
                    receiver_ctype, expr.func.attr
                )
                struct_cls = (
                    receiver_ctype
                    if hasattr(receiver_ctype, "_fields")
                    else _pypeline_mod._struct_by_ctype_name.get(receiver_ctype)
                )
                if (
                    method_callable is None
                    and struct_cls is not None
                    and not hasattr(struct_cls, expr.func.attr)
                ):
                    # Native simulation raises AttributeError for the same call.
                    raise ElaborationError(
                        f"'{ast.unparse(expr.func.value)}' is a "
                        f"'{struct_cls.__name__}' struct, which has no method "
                        f"'{expr.func.attr}'",
                        expr,
                    )
                if method_callable is not None:
                    method_name = expr.func.attr
                    method_receiver_expr = expr.func.value
                    method_owner = method_callable._pypeline_struct_method_owner
                    if getattr(method_callable, "_pypeline_method_modifies", False):
                        method_receiver_expr = self._writable_method_receiver(expr)
                    elif hasattr(type(bound_value), "_fields"):
                        # A module constant or .as_const(...) is a readable
                        # receiver. Bind its fields once as a hardware value.
                        typ = _inner_ctype_to_str(method_owner, self.parser_state)
                        name = self._inline_ctor_name(expr) + "_receiver"
                        self._declare_var(name, typ, expr)
                        self._elab_compound_init_from_pyval(name, bound_value, expr)
                        method_receiver_expr = ast.copy_location(
                            ast.Name(id=name, ctx=ast.Load()), expr.func.value
                        )
        method_builtin = getattr(method_callable, "_pypeline_handshake_method", None)
        if method_builtin is not None:
            if class_receiver is not None:
                wire, typ = self._elab_class_receiver(
                    class_receiver, method_owner, expr
                )
                name = self._inline_ctor_name(expr) + "_hs_receiver"
                self._declare_var(name, typ, expr)
                self._write_ref((name,), wire, typ, expr)
                method_receiver_expr = ast.copy_location(
                    ast.Name(id=name, ctx=ast.Load()), class_receiver
                )
            handshake_call = ast.copy_location(
                ast.Call(
                    func=ast.Name(id=method_builtin.__name__, ctx=ast.Load()),
                    args=[method_receiver_expr] + list(expr.args),
                    keywords=list(expr.keywords),
                ),
                expr,
            )
            return self._elab_hs_call(
                handshake_call, method_builtin, allow_struct=True
            )
        # A sim-only call reaching here is used as a hardware value (bare-statement
        # and wire-target forms are skipped before any _elab_call) -- without this,
        # its body would be elaborated as a submodule.
        if _sim_only_kind(tag_probe) is not None:
            raise ElaborationError(
                _sim_only_call_message(
                    self.func_name, tag_probe.__name__, _sim_only_kind(tag_probe)
                ),
                expr,
            )
        if tag_probe is _pypeline_mod.INTRF_ASSIGN:
            raise ElaborationError(
                "INTRF_ASSIGN() must be called as a standalone statement (it has no return value)",
                expr,
            )
        if (
            method_callable is not None
            and hasattr(method_owner, "_pypeline_uint_converter")
            and method_name == "to_uint"
        ):
            callee_name, callee_def = self._elab_numeric_struct_method(
                expr, method_callable, method_owner
            )
            # The destination type selects the hardware instance. Only its
            # receiver is an input port.
            expr = copy.copy(expr)
            expr.args = []
            expr.keywords = []
        elif method_callable is not None:
            method_name = method_callable._pypeline_struct_method_name
            callee_name = HW_FUNC_NAME(
                None,
                f"{method_owner._pypeline_ctype_name}_method_{method_name}",
            )
            _register_struct_recursive(method_owner, self.parser_state)
            callee_def = self._elaborate_live_func(
                callee_name,
                method_callable,
                key=callee_name,
                method_owner=method_owner,
            )
        elif getattr(tag_probe, "_is_auto_pipeline_pragma", False):
            auto_pipeline_call = tag_probe
            callee_name = getattr(auto_pipeline_call.func, "__name__", "auto_pipelined")
            callee_def = self._elaborate_live_func(callee_name, auto_pipeline_call.func)
        elif getattr(tag_probe, "_is_auto_fsm_pragma", False):
            # AUTO_FSM(func) instance call: MY_FSM(s) -- the submodule instantiated
            # here is NOT func itself but a generated wrapper around it, whose
            # shape depends on whether a schedule has been computed yet:
            #   no schedule (bootstrap pass, --comb, --no_synth): a combinational
            #     passthrough, so func's own sub-entities all exist in the design
            #     and SYN can measure/estimate their delays for the scheduler;
            #   schedule installed: the real resource-shared FSM, generated from
            #     the schedule joined with a fresh elaboration of func.
            # Either way the instance is tagged so the driver can find it.
            import AUTO_FSM as _AUTO_FSM_MOD

            auto_fsm_call = tag_probe
            generated = _AUTO_FSM_MOD.BUILD_AUTO_FSM_FUNC(
                auto_fsm_call, self.parser_state, self
            )
            callee_name = generated.__name__
            callee_def = self._elaborate_live_func(callee_name, generated)
        elif self._is_cast_call(expr) and self._is_pypeline_type(tag_probe):
            # dst_t(x): a cast (exactly one positional arg, no keywords, on
            # a pypeline type) -- checked here, before the ast.Attribute
            # branch below, so both a bare uint8_t(x) and an attribute-form
            # some_if_t.fb_t(x) are caught. See _elab_cast_call/docs: Casting.
            return self._elab_cast_call(expr, tag_probe)
        # ── Resolve callee ──────────────────────────────────────────────────────
        elif (
            isinstance(expr.func, ast.Attribute)
            and callable(tag_probe)
            and not (
                isinstance(expr.func.value, ast.Name)
                and isinstance(
                    self.module_globals.get(expr.func.value.id), _types.ModuleType
                )
            )
        ):
            # Factory bundles and callable metadata can hold peer hardware
            # functions. Resolve them like an indexed closure, using the live
            # callable's identity; _try_eval_const rejects hardware-local shadows.
            callee_name = getattr(tag_probe, "__name__", "call")
            callee_def = self._elaborate_live_func(callee_name, tag_probe)
        elif isinstance(expr.func, ast.Attribute):
            # Module-qualified call: pypeline_tests.abs_int32(a)
            if not isinstance(expr.func.value, ast.Name):
                self._reject_missing_method(expr)
                raise NotImplementedError(
                    f"Unsupported call form: {ast.dump(expr.func)}"
                )
            base_name = expr.func.value.id
            attr_name = expr.func.attr
            base_obj = self.module_globals.get(base_name)
            if not isinstance(base_obj, _types.ModuleType):
                self._reject_missing_method(expr)
                raise NotImplementedError(
                    f"'{base_name}' is not a module in call '{base_name}.{attr_name}'"
                )
            live_func = getattr(base_obj, attr_name, None)
            if not callable(live_func):
                raise NotImplementedError(
                    f"Call to unknown function '{base_name}.{attr_name}'"
                )
            aliases = getattr(self.parser_state, "module_alias_to_actual", {})
            actual = aliases.get(base_name, base_name)
            callee_name = HW_FUNC_NAME(actual, attr_name)
            # Check if already pre-elaborated (top-level def from sub-file),
            # or elaborate it now if Step 7 has yet to reach it. A
            # context-dependent callee is specialized for this caller's
            # context below instead, as _bound_entry does for a bare name: an
            # entry for one is a @MAIN's own hardware, on that MAIN's clock.
            if not self.context_analysis.fields(live_func):
                _check_not_recursive(self.parser_state, callee_name, expr)
                if _queued_top_level_def(self.parser_state, callee_name, live_func):
                    _elaborate_top_level_def(self.parser_state, callee_name)
            callee_def = self.parser_state.FuncLogicLookupTable.get(callee_name)
            if callee_def is None or self.context_analysis.fields(live_func):
                callee_def = self._elaborate_live_func(callee_name, live_func)
        elif isinstance(expr.func, ast.Name) and expr.func.id not in self.const_env:
            # Simple name call: abs_int32(a)
            callee_name = expr.func.id
            if callee_name == "strlen":
                return self._elab_strlen_call(expr)
            if callee_name in _BIT_MANIP_FUNC_NAMES:
                return self._elab_bit_manip_call(expr)
            # A table entry counts only if it is the function this module's name
            # is bound to: Step 6 pre-registers every file's defs, so a sub-file's
            # own `step` would otherwise resolve to the top file's same-named
            # `step` (a stub at that point, or the wrong hardware).
            bound = self.module_globals.get(callee_name)
            if bound in (
                _pypeline_mod.hs_xfer,
                _pypeline_mod.hs_stall,
                _pypeline_mod.hs_waiting,
                _pypeline_mod.hs_idle,
            ):
                return self._elab_hs_call(expr, bound)

            def _bound_entry(key):
                entry = self.parser_state.FuncLogicLookupTable.get(key)
                entity = getattr(
                    self.parser_state, "pypeline_entity_callables", {}
                ).get(key)
                if callable(bound) and self.context_analysis.fields(bound):
                    return None
                if entry is not None and (
                    bound is None or entity is None or entity is bound
                ):
                    _check_not_recursive(self.parser_state, key, expr)
                    if key in self.parser_state.pypeline_unelaborated_defs:
                        return _elaborate_top_level_def(self.parser_state, key)
                    return entry
                return None

            callee_def = _bound_entry(HW_FUNC_NAME(None, callee_name))
            if callee_def is None and self.module_prefix:
                # For sub-file functions, helpers are pre-elaborated under a prefixed name.
                prefixed = HW_FUNC_NAME(self.module_prefix, callee_name)
                prefixed_def = _bound_entry(prefixed)
                if prefixed_def is not None:
                    callee_def = prefixed_def
                    callee_name = prefixed
            if callee_def is None:
                # Not in table — check if it's a live callable (factory closure etc.)
                live_func = self.module_globals.get(callee_name)
                if live_func is not None and callable(live_func):
                    callee_def = self._elaborate_live_func(callee_name, live_func)
                elif hasattr(builtins, callee_name):
                    # A Python builtin (ord("A"), min(3, 4), len(CONST_LIST)):
                    # module_globals never holds builtins, but eval() does, so
                    # a constant call folds exactly as native sim computes it.
                    val = self._try_eval_const(expr)
                    if isinstance(val, (int, bool)) and not isinstance(val, type):
                        return self._elab_python_value(val, expr)
                    raise ElaborationError(
                        f"Python builtin '{callee_name}(...)' is only supported "
                        f"with compile-time constant arguments, where it folds "
                        f"to a constant (at {self.src_file}:{expr.lineno})"
                    )
                else:
                    raise NotImplementedError(
                        f"Call to unknown function '{callee_name}'"
                    )
        elif callable(tag_probe):
            # Any other callee expression that resolves, at elaboration time,
            # to a live callable -- e.g. an indexed closure from an unrolled
            # loop (leaf_fns[j](x)). tag_probe was already const-evaluated
            # above; label the instance with the resolved callable's own
            # name (mirrors the AUTO_PIPELINE branch above), since a
            # subscript/expression callee has no useful name of its own --
            # _elaborate_live_func only uses this as call-site alias text,
            # never as a lookup key, so a generic fallback name is safe.
            callee_name = getattr(tag_probe, "__name__", "func")
            callee_def = self._elaborate_live_func(callee_name, tag_probe)
        elif isinstance(expr.func, ast.Name):
            raise ElaborationError(
                f"Cannot call '{expr.func.id}': its elaboration-time value is "
                f"a non-callable {type(tag_probe).__name__}",
                expr,
            )
        elif isinstance(expr.func, (ast.IfExp, ast.BoolOp)):
            raise ElaborationError(
                f"Unsupported call form: '{ast.unparse(expr.func)}' is not a function "
                "known at elaboration time; choose between calls, not between "
                "functions",
                expr,
            )
        else:
            raise NotImplementedError(f"Unsupported call form: {ast.dump(expr.func)}")
        input_ports = []
        # Bind call arguments to the callee's input ports, mirroring Python:
        # positional args fill inputs left to right, and keyword args match the
        # callee's original Python parameter names. (Previously only positional
        # args were wired, leaving keyword-bound inputs undriven and surfacing
        # later as a KeyError in wire_driven_by.)
        parameter_ports = callee_def.pypeline_input_ports
        if method_receiver_expr is not None:
            if not callee_def.inputs:
                raise ElaborationError(
                    f"struct method '{callee_name}' has no receiver input", expr
                )
            if len(expr.args) > len(callee_def.inputs) - 1:
                raise ElaborationError(
                    f"call to struct method '{method_name}' got too many "
                    f"positional arguments ({len(expr.args)})",
                    expr,
                )
            bound_args = [(callee_def.inputs[0], method_receiver_expr)]
            bound_args.extend(
                zip(callee_def.inputs[1:], expr.args)
            )  # receiver is the implicit first argument
        else:
            if len(expr.args) > len(callee_def.inputs):
                raise ElaborationError(
                    f"call to '{callee_name}' got too many positional arguments "
                    f"({len(expr.args)})",
                    expr,
                )
            bound_args = list(
                zip(callee_def.inputs, expr.args)
            )  # (port_name, arg_expr)
        bound_ports = {p for p, _ in bound_args}
        for kw in expr.keywords:
            if kw.arg is None:
                raise ElaborationError(
                    f"call to '{callee_name}' uses **kwargs unpacking, which is not "
                    "supported"
                )
            if parameter_ports is None:
                # A definition without Python parameters only has its port names.
                port_name = kw.arg if kw.arg in callee_def.inputs else None
            else:
                port_name = parameter_ports.get(kw.arg)
            if port_name is None:
                raise ElaborationError(
                    f"call to '{callee_name}' got an unexpected keyword argument "
                    f"'{kw.arg}'",
                    expr,
                )
            if port_name in bound_ports:
                raise ElaborationError(
                    f"call to '{callee_name}' got multiple values for argument "
                    f"'{kw.arg}'",
                    expr,
                )
            bound_args.append((port_name, kw.value))
            bound_ports.add(port_name)
        if class_receiver_keyword is not None:
            bound_args.insert(class_receiver_keyword, bound_args.pop(0))
        # An omitted input takes the callee's Python signature default, as native
        # sim does. Only an int or str constant default can be lowered here; the port
        # name is the sanitized parameter name, and an error names the Python one.
        missing = [p for p in callee_def.inputs if p not in bound_ports]
        if missing:
            live_callee = self.parser_state.pypeline_entity_callables.get(
                callee_def.func_name
            )
            try:
                sig_params = inspect.signature(inspect.unwrap(live_callee)).parameters
            except (TypeError, ValueError):
                sig_params = {}
            parameter_names = {
                port: name for name, port in (parameter_ports or {}).items()
            }
            for port_name in missing:
                arg_name = parameter_names.get(port_name, port_name)
                param = sig_params.get(arg_name)
                default = (
                    param.default if param is not None else inspect.Parameter.empty
                )
                if type(default) not in (int, str):
                    why = (
                        "has no default"
                        if default is inspect.Parameter.empty
                        else "has a default that is not an int or str constant"
                    )
                    raise ElaborationError(
                        f"call to '{callee_name}' is missing argument '{arg_name}', "
                        f"which {why}",
                        expr,
                    )
                default_node = ast.copy_location(ast.Constant(value=default), expr)
                bound_args.append((port_name, default_node))
        for port_name, arg_expr in bound_args:
            if arg_expr is class_receiver:
                arg_wire, arg_typ = self._elab_class_receiver(
                    class_receiver, method_owner, expr
                )
            elif isinstance(arg_expr, ast.Constant) and isinstance(arg_expr.value, str):
                port_typ = callee_def.wire_to_c_type.get(port_name)
                arg_wire, arg_typ = self._elab_str_literal(
                    arg_expr.value, port_typ, arg_expr
                )
            elif isinstance(arg_expr, ast.List) or (
                isinstance(arg_expr, ast.Call)
                and hasattr(self._try_eval_const(arg_expr.func), "_fields")
                and not self._is_cast_call(arg_expr)
            ):
                # Inline NamedTuple/struct constructor (or a list literal building
                # an array, e.g. an array of already-declared Feedback[some_if_t.fb_t]
                # values: f(port=[fb_a, fb_b])) as a call argument -- reuses the
                # same declare-then-_elab_compound_init mechanism used for a
                # variable initializer (_elab_ann_assign), just against a
                # synthetic, call-site-unique base name instead of a user-written
                # local, so callers never need to pre-declare a .fwd_t/.fb_t-typed
                # (or array-of-.fwd_t/.fb_t-typed) local just to pass one as a
                # port argument.
                port_typ = callee_def.wire_to_c_type.get(port_name)
                # Deliberately NOT CONST_PREFIX-based: any wire name starting with
                # LOGIC.CONST_PREFIX is special-cased elsewhere as a literal
                # constant value wire (its suffix is parsed as the literal's text),
                # which this synthetic variable name is not.
                synth_name = self._inline_ctor_name(arg_expr)
                self._declare_var(synth_name, port_typ, arg_expr)
                self._elab_compound_init(
                    synth_name,
                    arg_expr,
                    arg_expr,
                    port=(callee_name, port_name),
                    fresh_zero=True,
                )
                # Compound (non-scalar) values are stored as a base wire plus
                # per-field aliases (wire_aliases_over_time), not a single flat
                # wire -- reading the base name directly (as opposed to through
                # _elab_name's _read_ref path) would bind the port to the
                # pre-write zero-init value, not the constructed one. Mirror
                # _elab_name's own scalar/compound split here.
                if _is_scalar(port_typ, self.parser_state):
                    arg_wire, arg_typ = synth_name, port_typ
                else:
                    arg_wire, arg_typ = self._read_ref((synth_name,), port_typ, arg_expr)
            else:
                arg_wire, arg_typ = self._elab_expr(arg_expr)
                # A scalar int/char argument whose type differs from the
                # parameter's (ex. the uint9 of `c + 100` into a uint16_t
                # parameter) converts at the call boundary, exactly like
                # native sim's _sim_type_wrap argument cast: declare the port
                # wire at the PARAMETER type and let the connection convert
                # (VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS), the same mechanism a
                # scalar dst_t(x) cast (_elab_cast_call) and an assignment
                # to a declared local use. Declared at the argument's type,
                # the instance port map joined e.g. unsigned(8 downto 0) to
                # an unsigned(15 downto 0) port, which GHDL rejects.
                port_typ = callee_def.wire_to_c_type.get(port_name)
                if (
                    port_typ is not None
                    and port_typ != arg_typ
                    and (_ctype_is_int(arg_typ) or arg_typ == "char")
                    and (_ctype_is_int(port_typ) or port_typ == "char")
                ):
                    arg_typ = port_typ
                self._check_port_argument(
                    (callee_name, port_name), port_typ, arg_typ, arg_expr
                )
            input_ports.append((port_name, arg_wire, arg_typ))
        result_wire, result_type = self._elab_submodule_instance(
            callee_name,
            callee_def,
            input_ports,
            expr,
            auto_pipeline_call,
            auto_fsm_call,
        )
        method_info = callee_def.pypeline_method_info
        if method_receiver_expr is None or method_info is None:
            return result_wire, result_type

        receiver_ref_toks, _ = self._parse_ref_toks(method_receiver_expr)
        receiver_base = receiver_ref_toks[0]
        if receiver_base not in self.env:
            raise ElaborationError(
                f"Modifying method '{expr.func.attr}()' requires a writable "
                "struct variable or field as its receiver",
                expr.func.value,
            )
        receiver_type = _inner_ctype_to_str(
            method_info["receiver_type"], self.parser_state
        )
        if method_info["visible_return_type"] is None:
            if _has_variable_index(receiver_ref_toks):
                self._emit_var_ref_assign(
                    receiver_ref_toks, result_wire, receiver_type, expr
                )
            else:
                self._write_ref(receiver_ref_toks, result_wire, receiver_type, expr)
            return None, None

        internal_type = _inner_ctype_to_str(
            method_info["internal_return_type"], self.parser_state
        )
        result_name = self._inline_ctor_name(expr) + "_method_result"
        self._declare_var(result_name, internal_type, expr)
        self._write_ref((result_name,), result_wire, internal_type, expr)
        updated_receiver, _ = self._read_ref((result_name, "self"), receiver_type, expr)
        if _has_variable_index(receiver_ref_toks):
            self._emit_var_ref_assign(
                receiver_ref_toks, updated_receiver, receiver_type, expr
            )
        else:
            self._write_ref(receiver_ref_toks, updated_receiver, receiver_type, expr)
        visible_type = _inner_ctype_to_str(
            method_info["visible_return_type"], self.parser_state
        )
        visible_wire, visible_type = self._read_ref(
            (result_name, "value"), visible_type, expr
        )
        return visible_wire, visible_type

    def _writable_method_receiver(self, expr):
        """Bind each runtime index once, shared by the read and the write."""
        receiver = expr.func.value
        base = receiver
        while isinstance(base, (ast.Attribute, ast.Subscript)):
            base = base.value
        if not isinstance(base, ast.Name):
            raise ElaborationError(
                f"Modifying method '{expr.func.attr}()' requires a writable "
                "struct variable or field as its receiver",
                receiver,
            )
        tokens, wire_key = self._parse_ref_toks(receiver)
        if wire_key is not None:
            self._check_prescanned_write(wire_key, receiver)
        elif tokens[0] not in self.env and base.id in self.const_env:
            # A plain assignment of a constant constructor can have folded.
            # Materialize the local on its first hardware write.
            value = self.const_env[base.id]
            ctype = _pypeline_mod._value_ctype(value)
            if hasattr(ctype, "_fields"):
                typ = _inner_ctype_to_str(ctype, self.parser_state)
                self._declare_var(tokens[0], typ, receiver)
                self._elab_compound_init_from_pyval(tokens[0], value, receiver)
        if wire_key is None and tokens[0] not in self.env:
            # A module constant, as native simulation rejects it.
            raise ElaborationError(
                f"Modifying method '{expr.func.attr}()' requires a writable "
                "struct variable or field as its receiver",
                receiver,
            )
        if not _has_variable_index(tokens):
            return receiver
        indices = {}
        for i, token in enumerate(tokens):
            if _is_var_tok(token):
                wire, typ = self._elab_expr(token)
                name = self._inline_ctor_name(expr) + f"_method_index_{i}"
                self.env[name] = (wire, typ)
                self.logic.wire_to_c_type[name] = typ
                indices[token] = ast.copy_location(
                    ast.Name(id=name, ctx=ast.Load()), token
                )

        def bind(node):
            if not isinstance(node, (ast.Attribute, ast.Subscript)):
                return node
            result = copy.copy(node)
            result.value = bind(node.value)
            if isinstance(node, ast.Subscript):
                result.slice = indices.get(node.slice, node.slice)
            return result

        return bind(receiver)

    def _elab_numeric_struct_method(self, expr, method_callable, method_owner):
        """Lower the numeric factory methods whose result type is a call argument."""
        if len(expr.args) + len(expr.keywords) > 1 or any(
            kw.arg != "dst_t" for kw in expr.keywords
        ):
            raise ElaborationError("to_uint() takes zero or one type argument", expr)
        signature = inspect.signature(method_callable)
        if expr.args or expr.keywords:
            arg = expr.args[0] if expr.args else expr.keywords[0].value
            try:
                dst_type = _pypeline_mod.uint_conversion_type(self._try_eval_const(arg))
            except TypeError as exc:
                raise ElaborationError(str(exc), arg) from None
        else:
            dst_type = signature.parameters["dst_t"].default
        converter = method_owner._pypeline_uint_converter(dst_type)
        dst_name = dst_type._ctype_name
        callee_name = HW_FUNC_NAME(
            None,
            f"{method_owner._pypeline_ctype_name}_to_uint_{dst_name}",
        )
        callee_def = self._elaborate_live_func(callee_name, converter, key=callee_name)
        return callee_name, callee_def

    def _elab_submodule_instance(
        self,
        callee_name,
        callee_def,
        input_ports,
        expr,
        auto_pipeline_call=None,
        auto_fsm_call=None,
    ):
        """Instantiate `callee_def` as a submodule given already-bound
        (port_name, wire, ctype) input_ports. The shared tail of an ordinary
        function call (_elab_call, above) and a cast dispatch
        (_elab_cast_call, below) -- they differ only in how input_ports gets
        built (elaborating expr.args/.keywords vs. reusing an
        already-elaborated cast argument wire so it is never elaborated
        twice)."""
        # A generic call-site alias (e.g. a factory's own `func` parameter,
        # called as `func(x)` inside stream_auto_pipeline.py/stream_multi_cycle.py)
        # says nothing about what's actually instantiated -- it was the 6th
        # most common instance label in a real build's module_instances.log
        # (4247 occurrences). Label the instance with the callee's own
        # canonical name instead; the call-site location suffix (added by
        # self._inst below) still pins the exact call regardless.
        inst_label = (
            callee_def.func_name
            if callee_name in _GENERIC_INSTANCE_ALIASES
            else callee_name
        )
        inst = self._inst(inst_label, expr)
        # A void callee (no -> annotation) has no RETURN_WIRE_NAME entry in wire_to_c_type --
        # tolerate that instead of KeyError, so a bare `foo()` statement call to a void
        # function can elaborate (see _elab_stmt's bare-call fallback below).
        ret_typ = callee_def.wire_to_c_type.get(LOGIC.RETURN_WIRE_NAME)
        port_return = (
            _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
            if ret_typ is not None
            else None
        )
        if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(callee_def, self.parser_state):
            input_ports = input_ports + [
                (
                    LOGIC.CLOCK_ENABLE_NAME,
                    self.logic.clock_enable_wires[-1],
                    LOGIC.BOOL_C_TYPE,
                )
            ]
        _add_submodule_instance(
            self.logic,
            inst,
            callee_def.func_name,  # canonical name, not Python alias
            input_ports,
            port_return,
            ret_typ,
            expr,
            self.src_file,
        )
        if auto_pipeline_call is not None:
            self.logic.sub_inst_to_auto_pipeline_latency[inst] = (
                LOGIC.AutoPipelineLatency.from_tag(auto_pipeline_call)
            )
            self.logic.sub_inst_to_auto_pipeline_key[inst] = (
                auto_pipeline_call.canonical_key
            )
            self.logic.sub_inst_to_auto_site[inst] = (auto_pipeline_call.site,)
        if auto_fsm_call is not None:
            # Its schedule's key: the binding at its MAINs' clock goal
            self.logic.sub_inst_to_auto_fsm_key[inst] = auto_fsm_call.binding_key
            self.logic.sub_inst_to_auto_site[inst] = (auto_fsm_call.site,)
        return port_return, ret_typ

    @staticmethod
    def _is_cast_call(call_node):
        """Purely syntactic: exactly one positional argument, no keywords --
        the AST shape of a cast (dst_t(x)), as opposed to a struct
        constructor (dst_t(field=x, ...)). Never consults the cast registry,
        so the argument is elaborated exactly once and this decision never
        depends on what else happens to be registered (see docs: Casting)."""
        return len(call_node.args) == 1 and not call_node.keywords

    @staticmethod
    def _is_pypeline_type(t):
        """True if `t` (an already-const-evaluated callee) is a pypeline
        type a cast call could target: a C type (_CTypeMeta -- scalar or
        array) or a @struct/derived-interface-half NamedTuple class."""
        return t is not None and (hasattr(t, "_ctype_name") or hasattr(t, "_fields"))

    def _elab_cast_call(self, expr, dst_t):
        """Elaborate `dst_t(x)` -- a cast (routed here from _elab_call, whose
        top checks _is_cast_call/_is_pypeline_type on the callee).

        Scalar int (and char) dst: lower to a typed wire connection --
        exactly what assignment truncation already does (_write_ref adds an
        alias wire of the declared type and connects the RHS to it; VHDL.
        TYPE_RESOLVE_ASSIGNMENT_RHS inserts the resize). A cast can never
        drift from assignment's truncation/sign-extension semantics because
        it is the identical mechanism, not a separately-maintained lowering.
        Deliberately NOT the existing CAST_TO_<t> C-frontend backend path --
        see docs/PY_TO_LOGIC_DESIGN.md's Casting section for why (its
        passthrough elimination is unreachable from here, its base name
        collides across widths, and its VHDL body disagrees with assignment
        for a signed narrowing source).

        Compound dst: dispatch to the registered cast hw_func as an ordinary
        submodule call. On a miss, a one-field struct falls back to
        positional field-fill (matching copy.deepcopy / native sim's
        _typed_new), reusing the arg wire already elaborated below rather
        than re-elaborating it; any other miss is a hard error.
        """
        import pypeline as _pypeline

        (arg_node,) = expr.args
        # Register dst_t (and, recursively, any struct-typed fields it has --
        # e.g. fwd_t.stream: stream_t) BEFORE touching the argument. A cast
        # target reached purely through cast syntax (never as some hw_func's
        # own signature type) has no other path into
        # parser_state.struct_to_field_type_dict -- _discover_structs_from_
        # module skips @interface-derived halves' OWNER (the @interface
        # itself is explicitly excluded, so its .fwd_t/.fb_t are only found
        # by whatever function signature happens to use them), and without
        # this, an inline-ctor argument of the same (nested) struct type,
        # e.g. `fwd_t(stream_t(data=d, valid=v))`, fails in _write_ref with
        # a KeyError before the cast registry is ever consulted. A no-op for
        # a scalar/array dst (_register_struct_recursive requires a tuple
        # subclass with _fields).
        _register_struct_recursive(dst_t, self.parser_state)
        dst_str = getattr(dst_t, "_pypeline_ctype_name", None) or str(dst_t)
        if getattr(dst_t, "_elem_ctype", None) is not None:
            raise ElaborationError(
                f"'{dst_str}(...)': casting to an array type is not supported",
                expr,
            )
        arg_callee = (
            self._try_eval_const(arg_node.func)
            if isinstance(arg_node, ast.Call)
            else None
        )
        if isinstance(arg_node, ast.Constant) and isinstance(arg_node.value, str):
            arg_wire, src_str = self._elab_str_literal(arg_node.value, None, arg_node)
        elif hasattr(arg_callee, "_fields") and not self._is_cast_call(arg_node):
            # Inline struct-ctor argument (e.g. a cast whose source is
            # itself written inline: `fwd_t(stream_t(data=d, valid=v))`) --
            # mirrors _elab_call's own inline-ctor-as-argument handling
            # (bound_args loop, above), since _elab_expr alone has no case
            # for a bare struct-ctor Call node.
            synth_name = self._inline_ctor_name(arg_node)
            src_str = (
                getattr(arg_callee, "_pypeline_ctype_name", None) or arg_callee.__name__
            )
            self._declare_var(synth_name, src_str, arg_node)
            self._elab_compound_init(synth_name, arg_node, arg_node, fresh_zero=True)
            arg_wire, src_str = self._read_ref((synth_name,), src_str, arg_node)
        else:
            arg_wire, src_str = self._elab_expr(arg_node)
        if src_str == dst_str:
            return arg_wire, dst_str  # identity cast: free, no new wire
        # Built-in scalar-int/char lowering applies only when BOTH sides are
        # scalar int/char -- NOT whenever the destination merely happens to
        # be one. dst_t's own registered casts include ones with a scalar
        # dst and a COMPOUND src, e.g. unwrap_fb: fb_t -> feedback_t, where
        # feedback_t defaults to uint1_t -- checking dst alone would connect
        # a struct-typed wire straight to a uint1_t wire and skip the
        # registry entirely.
        src_is_builtin_scalar = _ctype_is_int(src_str) or src_str == "char"
        dst_is_builtin_scalar = _ctype_is_int(dst_str) or dst_str == "char"
        if src_is_builtin_scalar and dst_is_builtin_scalar:
            alias = _alias(
                f"{self.loop_instance_prefix}CAST_{dst_str}", self.src_file, expr
            )
            _add_wire(self.logic, alias, dst_str)
            _connect(self.logic, arg_wire, alias)
            return alias, dst_str
        fn = _pypeline._resolve_cast_entry((src_str, dst_str))
        if fn is not None:
            callee_name = getattr(fn, "__name__", "cast")
            callee_def = self._elaborate_live_func(callee_name, fn)
            input_ports = [(callee_def.inputs[0], arg_wire, src_str)]
            return self._elab_submodule_instance(
                callee_name, callee_def, input_ports, expr
            )
        if hasattr(dst_t, "_fields") and len(dst_t._fields) == 1:
            fname = dst_t._fields[0]
            synth_name = self._inline_ctor_name(expr)
            self._declare_var(synth_name, dst_str, expr)
            self._write_ref((synth_name, fname), arg_wire, src_str, expr)
            return self._read_ref((synth_name,), dst_str, expr)
        raise ElaborationError(
            f"No cast registered from {src_str!r} to {dst_str!r} -- use "
            "register_cast(...)/@cast to define one",
            expr,
        )

    def _elab_strlen_call(self, expr):
        """strlen(arr) -- pure elaboration-time constant, mirroring PipelineC's
        C_AST_STRLEN_FUNC_CALL_TO_LOGIC exactly: returns the array's *declared capacity*
        (its first dimension), NOT a runtime scan for a NUL terminator / content length.
        Works for any array type, not just char arrays, matching the C frontend's own
        genericity. No submodule instance is built -- this never touches the argument's
        runtime value, only its type.
        """
        if len(expr.args) != 1:
            raise ElaborationError("strlen() takes exactly one argument")
        _, arg_type = self._elab_expr(expr.args[0])
        if not _is_array(arg_type):
            raise ElaborationError(
                f"strlen() argument must be an array type, got {arg_type!r}"
            )
        n = _array_first_dim(arg_type)
        out_type = _infer_const_ctype(n)
        coord_str = _loc_str(self.src_file, expr)
        const_wire = f"{LOGIC.CONST_PREFIX}{n}_{coord_str}"
        _add_wire(self.logic, const_wire, out_type)
        return const_wire, out_type

    def _hs_valid_ready_asts(self, args, call_expr, bit_pairs_only=False):
        """Extract (valid_ast, ready_ast) from 1 or 2 handshake operands.

        Each operand is elaborated once and bound to a scratch name (hs_tmp_*)
        that the returned reads go through, so an operand with hardware of its
        own (a call) isn't built twice. The name's type also goes in
        wire_to_c_type, where _read_ref looks up a compound name's type; a
        later binding of the name (an unrolled loop) replaces both."""
        loc = _loc_str(self.src_file, call_expr)

        def _attr(obj, name):
            return ast.Attribute(value=obj, attr=name, ctx=ast.Load())

        def _cls(t):
            return _pypeline_mod._struct_by_ctype_name.get(t, t)

        def _bind(suffix, wire, typ):
            name = f"hs_tmp_{loc}_{suffix}"
            hw = self._hw_name(name)
            self.env[hw] = (wire, typ)
            self.logic.wire_to_c_type[hw] = typ
            return ast.Name(id=name, ctx=ast.Load())

        if bit_pairs_only and len(args) != 2:
            raise ElaborationError(
                f"{call_expr.func.id}() accepts only valid and ready bit pairs; "
                "use the struct receiver's handshake method",
                call_expr,
            )
        if len(args) == 1:
            w0, t0 = self._elab_expr(args[0])
            if _pypeline_mod._hs_classify_type(t0) != "wire":
                raise ElaborationError(
                    f"single-argument handshake helper expects a Wire[stream_if_t], got {t0!r}",
                    call_expr,
                )
            c0 = _cls(t0)
            if not (
                hasattr(c0, "_fields")
                and "stream" in c0._fields
                and "ready" in c0._fields
            ):
                raise ElaborationError(
                    f"handshake helper requires a stream interface with .stream and .ready, got {t0!r}",
                    call_expr,
                )
            if not _pypeline_mod._hs_is_1bit_type(c0.__annotations__["ready"]):
                raise ElaborationError(
                    f"handshake ready field must be 1-bit (uint1_t), got {c0.__annotations__['ready']!r}",
                    call_expr,
                )
            n0 = _bind("0", w0, t0)
            return _attr(_attr(n0, "stream"), "valid"), _attr(n0, "ready")
        if len(args) != 2:
            raise ElaborationError(
                f"handshake helper expects 1 or 2 arguments, got {len(args)}",
                call_expr,
            )
        a, b = args
        wa, ta = self._elab_expr(a)
        wb, tb = self._elab_expr(b)
        ca = _pypeline_mod._hs_classify_type(ta)
        cb = _pypeline_mod._hs_classify_type(tb)
        if bit_pairs_only and (ca != "bit" or cb != "bit"):
            raise ElaborationError(
                f"{call_expr.func.id}() accepts only valid and ready bit pairs; "
                "use the struct receiver's handshake method",
                call_expr,
            )
        if ca == "wire" or cb == "wire":
            raise ElaborationError(
                "Wire[stream_if_t] takes 1 argument, not 2", call_expr
            )
        if ca == "bit" and cb == "bit":
            if not _pypeline_mod._hs_is_1bit_type(
                ta
            ) or not _pypeline_mod._hs_is_1bit_type(tb):
                raise ElaborationError(
                    f"handshake bit operands must be 1-bit (uint1_t), got {ta!r} and {tb!r}",
                    call_expr,
                )
            return _bind("a", wa, ta), _bind("b", wb, tb)

        if ca in ("fwd", "stream") and cb in ("fb", "bit"):
            cf, cr = ca, cb
            wf, tf, wr, tr = wa, ta, wb, tb
        elif cb in ("fwd", "stream") and ca in ("fb", "bit"):
            cf, cr = cb, ca
            wf, tf, wr, tr = wb, tb, wa, ta
        else:
            raise ElaborationError(
                f"incompatible handshake operands: {ta!r} ({ca}) and {tb!r} ({cb})",
                call_expr,
            )

        cf_cls, cr_cls = _cls(tf), _cls(tr)
        if cf == "fwd":
            if not (hasattr(cf_cls, "_fields") and "stream" in cf_cls._fields):
                raise ElaborationError(
                    f"expected stream forward half, got {tf!r}", call_expr
                )
            st_cls = cf_cls.typeof("stream")
            if not (hasattr(st_cls, "_fields") and "valid" in st_cls._fields):
                raise ElaborationError(
                    f"expected stream forward half, got {tf!r}", call_expr
                )
        else:
            if not _pypeline_mod._hs_is_1bit_type(cf_cls.__annotations__["valid"]):
                raise ElaborationError(
                    f"handshake valid field must be 1-bit, got {tf!r}", call_expr
                )
        if cr == "fb":
            if not (hasattr(cr_cls, "_fields") and "ready" in cr_cls._fields):
                raise ElaborationError(
                    f"expected stream feedback half with .ready, got {tr!r}", call_expr
                )
            if not _pypeline_mod._hs_is_1bit_type(cr_cls.__annotations__["ready"]):
                raise ElaborationError(
                    f"handshake ready field must be 1-bit (uint1_t), got {cr_cls.__annotations__['ready']!r}",
                    call_expr,
                )
        elif not _pypeline_mod._hs_is_1bit_type(tr):
            raise ElaborationError(
                f"handshake ready bit must be 1-bit (uint1_t), got {tr!r}", call_expr
            )

        nf, nr = _bind("f", wf, tf), _bind("r", wr, tr)
        v = _attr(_attr(nf, "stream"), "valid") if cf == "fwd" else _attr(nf, "valid")
        r = _attr(nr, "ready") if cr == "fb" else nr
        return v, r

    def _elab_hs_call(self, expr, fn, allow_struct=False):
        """Lower a handshake method or bit-pair hs_* helper to bit expressions."""
        if expr.keywords:
            raise ElaborationError(
                "handshake predicates require positional arguments", expr
            )
        v_ast, r_ast = self._hs_valid_ready_asts(
            expr.args, expr, bit_pairs_only=not allow_struct
        )

        def _inv(node, col_off=0):
            u = ast.UnaryOp(op=ast.Invert(), operand=node)
            ast.copy_location(u, expr)
            u.col_offset = (expr.col_offset or 0) + col_off
            return u

        if fn is _pypeline_mod.hs_xfer:
            new_expr = ast.BinOp(left=v_ast, op=ast.BitAnd(), right=r_ast)
        elif fn is _pypeline_mod.hs_stall:
            new_expr = ast.BinOp(left=v_ast, op=ast.BitAnd(), right=_inv(r_ast))
        elif fn is _pypeline_mod.hs_waiting:
            new_expr = ast.BinOp(left=_inv(v_ast), op=ast.BitAnd(), right=r_ast)
        else:  # hs_idle
            new_expr = ast.BinOp(
                left=_inv(v_ast, 0), op=ast.BitAnd(), right=_inv(r_ast, 1)
            )
        ast.copy_location(new_expr, expr)
        ast.fix_missing_locations(new_expr)
        return self._elab_expr(new_expr)

    def _peek_target_ctype(self, node, *, register=True):
        """Resolve an operand type without instantiating a hardware receiver."""
        if isinstance(node, ast.Call):
            callee = self._try_eval_const(node.func)
            if hasattr(callee, "_fields"):
                return callee
            if isinstance(node.func, ast.Attribute) and callee is None:
                owner = self._peek_target_ctype(node.func.value, register=register)
                callee = _pypeline_mod.get_struct_method(owner, node.func.attr)
            return getattr(callee, "return_t", None)
        if isinstance(node, ast.Name):
            hw = self._hw_name(node.id)
            if hw in self.env:
                return self.env[hw][1]
            gkey = self._resolve_global_wire(node.id)
            if gkey is not None and gkey in self.parser_state.global_vars:
                return self.parser_state.global_vars[gkey].type_name
            return _pypeline_mod._value_ctype(self._try_eval_const(node))
        if isinstance(node, ast.Attribute):
            mkey = self._module_wire_key(node.value, node.attr)
            if mkey is not None and mkey in self.parser_state.global_vars:
                return self.parser_state.global_vars[mkey].type_name
            pt = self._peek_target_ctype(node.value, register=register)
            if pt is None:
                return None
            pcls = _pypeline_mod._struct_by_ctype_name.get(pt, pt)
            if hasattr(pcls, "_fields") and node.attr in pcls._fields:
                ft = pcls.__annotations__[node.attr]
                return (
                    _inner_ctype_to_str(ft, self.parser_state if register else None)
                    if isinstance(ft, type)
                    else ft
                )
            return None
        if isinstance(node, ast.Subscript):
            pt = self._peek_target_ctype(node.value, register=register)
            if pt is None:
                return None
            if isinstance(pt, str) and _is_array(pt):
                return _array_elem_type(pt)
            parent = _pypeline_mod._struct_by_ctype_name.get(pt, pt)
            if hasattr(parent, "_fields"):
                field = self._try_eval_const(node.slice)
                return (
                    parent.__annotations__.get(field)
                    if isinstance(field, str)
                    else None
                )
            return _array_elem_ctype(pt)
        return None

    def _elab_INTRF_ASSIGN(self, call):
        """Lower INTRF_ASSIGN(dst, src) into forward (src->dst) and feedback (dst->src) assignments."""

        def bind_expr(expr, name):
            wire, ctype = self._elab_expr(expr)
            hw_name = self._hw_name(name)
            self.env[hw_name] = (wire, ctype)
            self.logic.wire_to_c_type[hw_name] = ctype
            return ast.copy_location(ast.Name(id=name, ctx=ast.Load()), expr), ctype

        try:
            dst, src = _pypeline_mod.intrf_assign_operands(call)
            dst, src = (
                _pypeline_mod.with_named_fields(
                    expr,
                    self._peek_target_ctype,
                    lambda key, _owner: self._try_eval_const(key),
                )
                for expr in (dst, src)
            )
            td = self._peek_target_ctype(dst)
            ts = self._peek_target_ctype(src)
            if td is None:
                _, td = self._elab_expr(dst)
            if ts is None:
                # Bind the operand like _hs_valid_ready_asts' scratch names.
                src, ts = bind_expr(src, f"intrf_src_{_loc_str(self.src_file, call)}")

            def type_of(expr):
                if expr is dst:
                    return td
                if expr is src:
                    return ts
                return self._peek_target_ctype(expr)

            pairs = _pypeline_mod.intrf_assign_pairs(
                dst, src, type_of, self.logic.pypeline_input_ports
            )
        except _pypeline_mod.IntrfAssignError as exc:
            raise ElaborationError(str(exc), call) from None

        # A computed hardware index can appear in both directions or in
        # several leaf stores. Instantiate its logic once at its source span.
        index_uses = {}
        for pair in pairs:
            for expr in pair:
                while isinstance(expr, (ast.Attribute, ast.Subscript)):
                    if isinstance(expr, ast.Subscript) and not isinstance(
                        expr.slice, (ast.Name, ast.Constant)
                    ):
                        index_uses.setdefault(expr.slice, []).append(expr)
                    expr = expr.value
        for index, uses in index_uses.items():
            if len(uses) > 1 and self._try_eval_const(index) is None:
                name = f"intrf_index_{_loc_str(self.src_file, index)}"
                ref, _ = bind_expr(index, name)
                for use in uses:
                    use.slice = ref

        for step_col, (target, value) in enumerate(pairs):
            target = copy.deepcopy(target)
            target.ctx = ast.Store()
            stmt = ast.Assign(targets=[target], value=copy.deepcopy(value))
            ast.copy_location(stmt, call)
            stmt.col_offset = (call.col_offset or 0) + step_col
            self._elab_assign(ast.fix_missing_locations(stmt))

    def _elab_bit_manip_call(self, expr):
        """Elaborate a call to a bit manipulation primitive function.
        Builds the canonical C function name from argument types and constant parameters,
        registers a Logic() for it, and adds a submodule instance.
        """
        callee_name = expr.func.id
        args = expr.args

        def _require_const(arg, label):
            val = self._try_resolve_int_constant(arg)
            if val is None:
                raise ElaborationError(
                    f"{callee_name}: '{label}' must be a compile-time constant"
                )
            return val

        def _require_uint(wire, typ, label):
            if not _ctype_is_int(typ):
                raise ElaborationError(
                    f"{callee_name}: '{label}' must be an integer type, got {typ!r}"
                )
            if _ctype_info(typ)[0]:
                raise ElaborationError(
                    f"{callee_name}: '{label}' must be unsigned, got {typ!r}"
                )

        def _require_int(wire, typ, label):
            if not _ctype_is_int(typ):
                raise ElaborationError(
                    f"{callee_name}: '{label}' must be an integer type, got {typ!r}"
                )

        def _emit(func_name, port_names, in_types, out_type, port_wires, consts=()):
            _register_bit_manip_logic(
                func_name, port_names, in_types, out_type, self.parser_state
            )
            # See the pypeline_builtin_op_info / pypeline_bit_manip_info note in
            # PARSE_FILE. The entity name encodes widths and constant arguments
            # but not WHICH primitive produced it (bit_dup's uint1_8 and
            # bit_assign's uint8_uint1_3 are both just names), so record it.
            _record_bit_manip_render(
                self.parser_state, func_name, callee_name, consts
            )
            inst = self._inst(func_name, expr)
            port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
            input_ports = list(zip(port_names, port_wires, in_types))
            _add_submodule_instance(
                self.logic,
                inst,
                func_name,
                input_ports,
                port_return,
                out_type,
                expr,
                self.src_file,
            )
            return port_return, out_type

        if callee_name == "concat":
            # Variadic bit concat: treat positional args as a tuple concat.
            # out_t keyword arg (used by sim for width inference) is ignored here.
            if len(args) < 2:
                raise ElaborationError("concat(): requires at least 2 arguments")
            synth = ast.Tuple(elts=list(args), ctx=ast.Load())
            ast.fix_missing_locations(synth)
            return self._elab_tuple_concat(synth)

        elif callee_name == "bit_dup":
            if len(args) != 2:
                raise ElaborationError("bit_dup(x, n): requires exactly 2 arguments")
            x_wire, x_type = self._elab_expr(args[0])
            _require_uint(x_wire, x_type, "x")
            n = _require_const(args[1], "n")
            if n < 1:
                raise ElaborationError(f"bit_dup: n must be ≥ 1, got {n}")
            _, xw = _ctype_info(x_type)
            prefix = x_type.replace("_t", "")
            return _emit(
                f"{prefix}_{n}", ["x"], [x_type], f"uint{xw * n}_t", [x_wire], (n,)
            )

        elif callee_name == "rotl":
            if len(args) != 2:
                raise ElaborationError("rotl(x, n): requires exactly 2 arguments")
            x_wire, x_type = self._elab_expr(args[0])
            _require_uint(x_wire, x_type, "x")
            n = _require_const(args[1], "n")
            _, xw = _ctype_info(x_type)
            return _emit(
                f"rotl{xw}_{n}", ["x"], [x_type], f"uint{xw}_t", [x_wire], (n,)
            )

        elif callee_name == "rotr":
            if len(args) != 2:
                raise ElaborationError("rotr(x, n): requires exactly 2 arguments")
            x_wire, x_type = self._elab_expr(args[0])
            _require_uint(x_wire, x_type, "x")
            n = _require_const(args[1], "n")
            _, xw = _ctype_info(x_type)
            return _emit(
                f"rotr{xw}_{n}", ["x"], [x_type], f"uint{xw}_t", [x_wire], (n,)
            )

        elif callee_name == "bswap":
            if len(args) != 1:
                raise ElaborationError("bswap(x): requires exactly 1 argument")
            x_wire, x_type = self._elab_expr(args[0])
            _require_uint(x_wire, x_type, "x")
            _, xw = _ctype_info(x_type)
            return _emit(f"bswap_{xw}", ["x"], [x_type], f"uint{xw}_t", [x_wire])

        elif callee_name == "bit_assign":
            if len(args) != 3:
                raise ElaborationError(
                    "bit_assign(base, x, pos): requires exactly 3 arguments"
                )
            base_wire, base_type = self._elab_expr(args[0])
            x_wire, x_type = self._elab_expr(args[1])
            pos = _require_const(args[2], "pos")
            _require_int(base_wire, base_type, "base")
            _require_int(x_wire, x_type, "x")
            base_prefix = base_type.replace("_t", "")
            x_prefix = x_type.replace("_t", "")
            func_name = f"{base_prefix}_{x_prefix}_{pos}"
            return _emit(
                func_name,
                ["inp", "x"],
                [base_type, x_type],
                base_type,
                [base_wire, x_wire],
                (pos,),
            )

        elif callee_name in ("array_to_uint_be", "array_to_uint_le"):
            if len(args) != 1:
                raise ElaborationError(
                    f"{callee_name}(arr): requires exactly 1 argument"
                )
            arr_wire, arr_type = self._elab_expr(args[0])
            if not _is_array(arr_type):
                raise ElaborationError(
                    f"{callee_name}: argument must be an array type, got {arr_type!r}"
                )
            elem_type = _array_elem_type(arr_type)
            n = _array_first_dim(arr_type)
            if not _ctype_is_int(elem_type):
                raise ElaborationError(
                    f"{callee_name}: array element must be an integer type, got {elem_type!r}"
                )
            _, ew = _ctype_info(elem_type)
            ep = elem_type.replace("_t", "")
            endian = "be" if callee_name == "array_to_uint_be" else "le"
            func_name = f"{ep}_array{n}_{endian}"
            return _emit(func_name, ["x"], [arr_type], f"uint{ew * n}_t", [arr_wire])

        elif callee_name in ("uint_to_array_be", "uint_to_array_le"):
            if len(args) != 2:
                raise ElaborationError(
                    f"{callee_name}(x, elem_w): requires exactly 2 arguments"
                )
            x_wire, x_type = self._elab_expr(args[0])
            _require_uint(x_wire, x_type, "x")
            elem_w = _require_const(args[1], "elem_w")
            if elem_w < 1:
                raise ElaborationError(
                    f"{callee_name}: elem_w must be ≥ 1, got {elem_w}"
                )
            _, total_w = _ctype_info(x_type)
            if total_w % elem_w != 0:
                raise ElaborationError(
                    f"{callee_name}: elem_w={elem_w} does not divide total width {total_w} evenly"
                )
            n = total_w // elem_w
            endian = "be" if callee_name == "uint_to_array_be" else "le"
            func_name = f"uint{total_w}_{elem_w}_{endian}"
            out_type = f"uint{elem_w}_t[{n}]"
            return _emit(func_name, ["x"], [x_type], out_type, [x_wire])

        raise NotImplementedError(f"Unknown bit manip function: {callee_name!r}")

    def _record_operator_impl(self, callee, op_name):
        """Note that an operator was dispatched to the registered implementation
        callee (see the pypeline_operator_impl_ops note in PARSE_FILE)."""
        self.parser_state.pypeline_operator_impl_ops.setdefault(
            callee.func_name, set()
        ).add(op_name)

    def _elab_registered_binary_operator(self, op, impl, left, right, expr):
        callee = self._resolve_registered_impl(impl, expr)
        self._record_operator_impl(callee, op)
        ports = [
            (name, wire, callee.wire_to_c_type[name])
            for name, wire in zip(callee.inputs, (left, right))
        ]
        inst = self._inst(impl.__name__, expr)
        ret_type = callee.wire_to_c_type[LOGIC.RETURN_WIRE_NAME]
        port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst,
            callee.func_name,
            ports,
            port_return,
            ret_type,
            expr,
            self.src_file,
        )
        return port_return, ret_type

    def _resolve_registered_impl(self, func, expr):
        """Resolve a registered operator impl callable to a Logic().
        The impl must be a callable hardware function object — pass the function
        directly to register_*_operator rather than using a string name.
        """
        if not callable(func):
            raise NotImplementedError(
                f"Registered operator impl {func!r} is not callable"
                f" (at {_loc_str(self.src_file, expr)})"
            )
        return self._elaborate_live_func(func.__name__, func)

    def _top_level_func_key(self, func_for_source):
        """FuncLogicLookupTable key for a plain top-level function -- called only
        when _canonical_func_name (which decides factory-closure vs. plain
        top-level) has already returned None. _canonical_func_name answers "does
        this need a synthesized name at all"; this answers "given that it does,
        what module-qualified name matches what PARSE_FILE Step 6/7 already used
        for it" -- they run in sequence, not as alternatives.

        Mirrors PARSE_FILE's hw_name convention (mod_prefix + name) via
        file_to_module_prefix, so a function already pre-registered by PARSE_FILE
        Step 6/7 is found and reused instead of elaborated a second time under a
        different key. Falls back to the bare name if the defining file isn't one
        PARSE_FILE tracked (not expected in practice, since inspect.getsource
        already succeeded on this same function a few lines up in
        _elaborate_live_func).
        """
        import inspect

        try:
            src_file = os.path.abspath(inspect.getsourcefile(func_for_source))
        except TypeError:
            src_file = None
        mod_prefix = self.parser_state.file_to_module_prefix.get(src_file)
        return HW_FUNC_NAME(mod_prefix, func_for_source.__name__)

    def _elaborate_live_func(
        self, module_level_name, func, key=None, method_owner=None
    ):
        """Elaborate a live Python callable from module_globals.
        Handles closures returned by factory functions — extracts closure variables
        and merges them into the elaboration namespace so annotations like
        uint1_t[LO_SIZE] resolve correctly.

        Stores the result in FuncLogicLookupTable under a canonical name (factory
        closures) or the function's own module-qualified identity (plain
        top-level functions, via _top_level_func_key) -- never under
        module_level_name, which is just the call-site alias text (e.g. "func"
        for every make_stream_multi_cycle / make_stream_auto_pipeline / make_auto_pipeline_with_io_regs
        wrapper) and must not be used as a table key: two different top-level
        functions reached through two differently-wrapped factories would
        otherwise collide on that shared alias.

        key: a forced table key instead -- a @MAIN's name (_elaborate_main).
        Only the key choice changes: the function's description is still
        recorded under it (its VHDL source comment and name-index row); the
        user-name and full-name records, which describe a canonical name, are
        not.
        """
        if (getattr(func, "_is_auto_comb_area_opt_pragma", False)
                or getattr(func, "_is_auto_comb_delay_opt_pragma", False)):
            import AUTO_COMB_OPT

            generated = AUTO_COMB_OPT.BUILD_FUNC(func, self.parser_state, self)
            logic = self._elaborate_live_func(generated.__name__, generated)
            self.parser_state.pypeline_comb_opt_tag_entities[func.canonical_key] = logic.func_name
            return logic

        # Strip any @hw_func / _sim_type_wrap wrapper so we analyse the original source.
        func_for_source = inspect.unwrap(func)

        # True defining file/line of the closure itself (not the enclosing
        # elaboration context's self.src_file, and not relative to the
        # re-parsed snippet below) -- consumed via Logic.ast_meta by
        # e.g. SYN.GET_OUTPUT_DIRECTORY to place generated VHDL output
        # mirroring the real source layout. Mirrors _top_level_func_key's
        # os.path.abspath(inspect.getsourcefile(...)) pattern.
        try:
            true_src_file = os.path.abspath(inspect.getsourcefile(func_for_source))
        except TypeError:
            true_src_file = self.src_file
        try:
            _, true_start_line = inspect.getsourcelines(func_for_source)
        except OSError as e:
            # A pypeline C type (uint8_t, a @struct class, ...) is callable but
            # has no retrievable Python source -- reached here for a call this
            # elaborator didn't recognize as anything more specific (a cast is
            # exactly one positional argument, no keywords; see _is_cast_call).
            raise ElaborationError(
                f"Cannot elaborate '{module_level_name}(...)' as a function "
                f"call -- {func_for_source!r} has no retrievable Python source "
                f"({e}). If this is meant to be a cast (e.g. uint8_t(x)), a "
                "cast takes exactly one positional argument and no keywords."
            )

        tree = _pypeline_mod.parse_func_source(inspect.getsource(func_for_source))
        ast.increment_lineno(tree, true_start_line - 1)

        func_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
        if not func_nodes:
            raise ElaborationError(
                f"Could not find FunctionDef in source of '{module_level_name}'"
            )
        func_def = func_nodes[0]
        port_annotations = dict(getattr(func_for_source, "__annotations__", {}))
        method_info = None
        method_modifies = False
        visible_return = None
        if method_owner is not None:
            if not func_def.args.args or func_def.args.args[0].arg != "self":
                raise ElaborationError(
                    f"struct method '{func_def.name}' must take 'self' first",
                    func_def,
                )
            port_annotations["self"] = method_owner
            method_modifies = getattr(func, "_pypeline_method_modifies", False)
            visible_return = port_annotations.get("return")

        # Extract closure variables (e.g. LO_SIZE=3, HI_SIZE=4, OUT_SIZE=7), plus
        # annotation-only type vars (e.g. VALUE_TYPE in 'v: VALUE_TYPE') that
        # Python doesn't capture as closure cells -- shared with
        # _callable_canonical_name's recursive closure reconstruction so the
        # same function always gets the same closure_ns/canonical name
        # regardless of which caller reaches it first.
        closure_ns = _closure_cells_ns(func_for_source)
        _recover_annotation_closure_vars(func_def, func_for_source, closure_ns)
        _check_annotation_names_kept(func_def, func_for_source, closure_ns)

        # Canonical name: factory closures get a name derived from the factory chain
        # + closure vars, so the same factory+args always maps to the same Logic().
        # Top-level non-factory functions (no .<locals>. in qualname) get their
        # own module-qualified key from _top_level_func_key instead (see below).
        canonical = _canonical_func_name(
            func_for_source, closure_ns, self.module_globals
        )
        forced_key = key is not None
        if not forced_key:
            key = (
                canonical
                if canonical is not None
                else self._top_level_func_key(func_for_source)
            )
        context_fields = self.context_analysis.fields(func_for_source)
        if context_fields:
            self.parser_state.pypeline_context_fields_used.update(context_fields)
            context_identity = (
                self.context_values["clock"],
                self.context_values["part"],
                self.context_values["syn_tool"],
                self.context_values["is_sim"],
            )
            context_digest = hashlib.sha256(
                json.dumps(context_identity, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:10]
            if not forced_key:
                key = f"{key}_ctx_{context_digest}"
            self.parser_state.pypeline_context_specializations[key] = context_identity
        if canonical is None and getattr(
            func_for_source, "_pypeline_generated_origin", False
        ):
            self.parser_state.pypeline_name_descriptions.setdefault(key, set()).add(
                func_for_source._pypeline_name_info
            )
        if canonical is not None:
            info = getattr(func_for_source, "_pypeline_name_info", None)
            if info is None:
                info = _pypeline_mod._describe(func_for_source, "function", closure_ns)
            self.parser_state.pypeline_name_descriptions.setdefault(key, set()).add(
                info
            )
            if info.user_name and not forced_key:
                _record_user_name(
                    self.parser_state,
                    key,
                    info,
                    replaces=_canonical_func_name(
                        func_for_source,
                        closure_ns,
                        self.module_globals,
                        user_names=False,
                    ),
                )
            # Full, uncollapsed name for SYN's name_index.log -- computed only
            # when there's a factory-closure canonical name at all (a
            # top-level function's `key` comes from _top_level_func_key
            # instead and was never subject to collapsing). Stored only when
            # collapsing actually happened, so every collapsed name's hash is
            # decodable from the build's own output.
            full_canonical = _canonical_func_name(
                func_for_source, closure_ns, self.module_globals, collapse=False
            )
            if full_canonical != canonical and not forced_key:
                self.parser_state.pypeline_name_full[canonical] = full_canonical

        # Collision guard: two genuinely different closures landing on the same
        # canonical name would otherwise silently dedup below onto the WRONG
        # Logic() (see PARSE_FILE's pypeline_canonical_name_owner comment).
        # Identity is this closure's own true defining location -- the same
        # closure reached again (from a second call site, or a re-parse pass)
        # has the same (module, qualname, src_file, line) and is the
        # legitimate dedup case; a different closure never does.
        owner_identity = (
            getattr(func_for_source, "__module__", "") or "",
            getattr(func_for_source, "__qualname__", "") or "",
            true_src_file,
            true_start_line,
        )
        owners = self.parser_state.pypeline_canonical_name_owner
        prior_owner = owners.setdefault(key, owner_identity)
        if prior_owner != owner_identity:
            prior_mod, prior_qual, prior_file, prior_line = prior_owner
            new_mod, new_qual, new_file, new_line = owner_identity
            if key in self.parser_state.main_mhz:
                raise ElaborationError(
                    f"'{new_qual}' ({new_mod}, {new_file}:{new_line}) gets the "
                    f"hardware name {key!r}, which already is the name of a "
                    f"@MAIN ('{prior_qual}', {prior_file}:{prior_line}). Rename "
                    f"one of them."
                )
            raise ElaborationError(
                f"Naming collision: '{prior_qual}' ({prior_mod}, "
                f"{prior_file}:{prior_line}) and '{new_qual}' ({new_mod}, "
                f"{new_file}:{new_line}) both produced the canonical entity "
                f"name {key!r}. This is a compiler identity collision."
            )
        specialization = _specialization_identity(func_for_source, closure_ns)
        if context_fields:
            specialization = (specialization, context_identity)
        identities = self.parser_state.pypeline_specialization_identities
        prior_identity = identities.setdefault(key, specialization)
        if prior_identity != specialization:
            raise ElaborationError(
                f"Specialization collision for {key!r} at {true_src_file}:{true_start_line}: "
                "different factory arguments or signatures must not reuse one function"
            )

        # Remember which live Python callable produced this entity, so AUTO_FSM's
        # code generator can emit a direct call to it when binding that entity as
        # a shared functional unit -- instead of trying to reconstruct the Python
        # syntax that originally created the instance. Direct calls also sidestep
        # scoped operator registrations (e.g. the float library registers "SR"
        # only within float_add's scope), which re-emitted operator syntax would
        # mis-dispatch. setdefault: first writer wins, matching the dedup below.
        # Records `func`, not `func_for_source` -- the @hw_func wrapper is what
        # ordinary design code calls, and what generated source must call.
        getattr(self.parser_state, "pypeline_entity_callables", {}).setdefault(
            key, func
        )

        existing = self.parser_state.FuncLogicLookupTable.get(key)
        _register_pipeline_latency(self.parser_state, key, func)
        # Only reuse a genuinely completed elaboration, not a stub left by
        # PARSE_FILE Step 6 (or by this same method, a few lines below) for a
        # forward reference that hasn't been elaborated yet. Logic.ast_meta is
        # set as virtually the first statement of FuncElaborator.elaborate(),
        # so it stays None on any not-yet-elaborated stub.
        if existing is not None and existing.ast_meta is not None:
            return existing  # dedup: already elaborated, reuse it
        # A top-level def Step 7 has yet to reach (called through an alias, a
        # list, a wrapper, ...): elaborate it as Step 7 does, with its own
        # module's globals and prefix, so Step 7 does not elaborate it again.
        if not forced_key and not context_fields and method_owner is None:
            _check_not_recursive(self.parser_state, key, func_def)
            if _queued_top_level_def(self.parser_state, key, func, func_for_source):
                return _elaborate_top_level_def(self.parser_state, key)

        # Include the defining module's globals so that names imported at the top of
        # the closure's source file (e.g. vga_pos_t imported in vga/timing.py) are
        # accessible when evaluating AST names during elaboration.
        # Priority: closure_ns > top_level_module_globals > func's own module globals.
        import types as _types_mod

        # Use func_for_source (the unwrapped original) not func (which may be a
        # @hw_func wrapper whose __globals__ are pypeline.py, not the design module).
        func_own_globals = (
            func_for_source.__globals__
            if isinstance(func_for_source, _types_mod.FunctionType)
            else {}
        )
        # NOTE: deliberately the *true*, unpolluted top-level design-file globals
        # (parser_state.top_level_module_globals), not self.module_globals. When
        # this elaboration is reached via a nested _elaborate_live_func call (e.g.
        # elaborating make_stream_auto_pipeline's returned closure from inside
        # make_fir's), self here is the *caller's* FuncElaborator, whose own
        # module_globals is that caller's already-merged_globals -- including the
        # caller's closure variables. Two factories naming a local identically
        # (e.g. both call their own, differently-shaped stream interface
        # `in_if_t`) would otherwise let the caller's value resolve a name in
        # the callee (see docs/PY_TO_LOGIC_DESIGN.md).
        merged_globals = {
            **func_own_globals,
            **getattr(self.parser_state, "top_level_module_globals", {}),
            **closure_ns,
        }

        if method_owner is not None and method_modifies:
            if visible_return is None:
                internal_return = method_owner

                class ImplicitReceiverReturn(ast.NodeTransformer):
                    def visit_Return(self, node):
                        if node.value is None or (
                            isinstance(node.value, ast.Constant)
                            and node.value.value is None
                        ):
                            node.value = ast.copy_location(
                                ast.Name(id="self", ctx=ast.Load()), node
                            )
                        return node

                ImplicitReceiverReturn().visit(func_def)
                if not func_def.body or not isinstance(func_def.body[-1], ast.Return):
                    func_def.body.append(
                        ast.copy_location(
                            ast.Return(value=ast.Name(id="self", ctx=ast.Load())),
                            func_def.body[-1],
                        )
                    )
            else:
                internal_return = _method_result_struct(
                    method_owner,
                    getattr(func, "_pypeline_struct_method_name", func_def.name),
                    visible_return,
                    self.parser_state,
                )
                result_name = internal_return.__name__
                closure_ns[result_name] = internal_return
                merged_globals[result_name] = internal_return

                class PairReceiverReturn(ast.NodeTransformer):
                    def visit_Return(self, node):
                        if node.value is not None:
                            node.value = ast.copy_location(
                                ast.Call(
                                    func=ast.Name(id=result_name, ctx=ast.Load()),
                                    args=[],
                                    keywords=[
                                        ast.keyword(arg="value", value=node.value),
                                        ast.keyword(
                                            arg="self",
                                            value=ast.Name(id="self", ctx=ast.Load()),
                                        ),
                                    ],
                                ),
                                node,
                            )
                        return node

                PairReceiverReturn().visit(func_def)
            port_annotations["return"] = internal_return
            method_info = {
                "receiver_type": method_owner,
                "visible_return_type": visible_return,
                "internal_return_type": internal_return,
            }
            ast.fix_missing_locations(func_def)

        # Register any struct/enum types found in closure vars that were created
        # inside a factory (not visible to _discover_structs/enums_from_module).
        # Reuses _register_struct_recursive so struct-typed fields get their
        # canonical VHDL name (not a raw str(class) repr) and so nested
        # struct-typed fields (themselves only visible via this closure's own
        # globals/closure vars) get registered too, matching what
        # _discover_structs_from_module already does for module-level structs.
        for val in list(closure_ns.values()) + list(func_own_globals.values()):
            if getattr(val, "_pypeline_is_enum", False):
                _register_enum(val, self.parser_state)
            elif (
                inspect.isclass(val)
                and issubclass(val, tuple)
                and hasattr(val, "_fields")
                and hasattr(val, "_pypeline_ctype_name")
            ):
                c_name = val._pypeline_ctype_name
                if c_name not in self.parser_state.struct_to_field_type_dict:
                    _register_struct_recursive(val, self.parser_state)

        # Register a stub under the canonical key so recursive calls resolve
        stub = LOGIC.Logic()
        stub.func_name = key
        self.parser_state.FuncLogicLookupTable[key] = stub

        # Elaborate with merged namespace; push/pop any operator registrations
        # scoped to this function so nested callees inherit them.
        import pypeline as _pypeline

        scope = [func, _pypeline._push_scoped_registrations(func)]
        _active_scopes.append(scope)
        try:
            elab = FuncElaborator(
                func_def,
                self.parser_state,
                true_src_file,
                merged_globals,
                module_prefix=(
                    self.parser_state.file_to_module_prefix.get(true_src_file)
                    if getattr(self.parser_state, "pypeline_live_sim", False)
                    else None
                ),
                scope_globals={**func_own_globals, **closure_ns},
                port_annotations=port_annotations,
                context_values=self.context_values,
            )
            # The table key from the start, not the def name: global wires
            # record their users (used_in_funcs) under it while elaborating
            elab.logic.func_name = key
            logic = elab.elaborate()
        finally:
            _active_scopes.pop()
            _pypeline._pop_scoped_registrations(scope[1])
        logic.func_name = key
        logic.pipeline_io_registers = getattr(func, "pipeline_io_registers", None)
        if getattr(func, "_is_func_wires_pragma", False):
            self.parser_state.func_marked_wires.add(key)
        if method_info is not None:
            logic.pypeline_method_info = method_info
        self.parser_state.FuncLogicLookupTable[key] = logic
        return logic

    # ── compound type read / write ────────────

    def _parse_ref_toks(self, node):
        """Parse AST node into (ref_toks, wire_key).

        ref_toks is the base, then one token per field or index. Constant integer
        subscripts become array indices. Constant strings become struct field
        tokens, just like attribute names. A variable array index keeps its AST
        node for the VAR_REF path.

        The base is resolved by its Python name, before anything renames it (a
        module imported as `bus` is `bus`, not the VHDL-safe `bus_v`):
          1. `module.wire...`, at any depth (module.wire.field, module.wire[i]):
             the expression below an attribute holds a module declaring wires
             and the attribute is one of them (_module_wire_key): a module name,
             a loop variable, `MODULES[0]`. The base is that wire's key, and the
             holder and the attribute are consumed.
          2. a bare Name that is a global wire of this function's module
             (_resolve_global_wire; e.g. 'arr' -> 'file_a_arr' in a sub-file).
             The base is its key.
          3. anything else: the VHDL-safe local name (_hw_name).

        wire_key is the base's global_vars key in cases 1 and 2, else None (an
        ordinary local, or an unresolvable name that raises its normal error
        further down). Callers must test wire_key, never `ref_toks[0] in
        global_vars`: a local that merely shares a wire key's spelling (in a
        module that doesn't declare that wire) is not the wire.
        """
        if isinstance(node, ast.Name):
            key = self._resolve_global_wire(node.id)
            if key is not None:
                return (key,), key
            return (self._hw_name(node.id),), None
        elif isinstance(node, ast.Attribute):
            key = self._module_wire_key(node.value, node.attr)
            if key is not None:
                return (key,), key
            parent, key = self._parse_ref_toks(node.value)
            return parent + (_sanitize_ref_tok(node.attr),), key
        elif isinstance(node, ast.Subscript):
            parent, key = self._parse_ref_toks(node.value)
            slc = node.slice
            if isinstance(slc, ast.Constant):
                return parent + (_sanitize_ref_tok(slc.value),), key
            # Try to evaluate as elaboration-time constant (e.g. bits[b] where b in const_env,
            # or rv[f] where f is a string field name from _fields iteration)
            const_val = self._try_eval_const(slc)
            if const_val is not None and isinstance(const_val, (int, str)):
                return parent + (_sanitize_ref_tok(const_val),), key
            return parent + (slc,), key  # variable index: store raw AST expression
        else:
            raise NotImplementedError(f"Cannot parse ref toks from: {ast.dump(node)}")

    def _temporal_sort_covering_wires(self, covering_wires, base_var):
        """Sort covering_wires into temporal order: oldest assignment first.

        Algorithm (mirrors the user-facing description):
          1. Walk wire_aliases_over_time[base_var] BACKWARDS (newest first),
             collecting covering_wires entries as each alias's ref_toks is matched.
          2. Any entries not matched by any alias (= input wire or early const) are
             appended last (they will be FIRST after reversal = oldest).
          3. Reverse the collected list → oldest first.

        Both identity (is) and equality (==) are tried when matching, so the method
        handles both variable aliases (same Python object) and concrete aliases
        (new tuple created during env prefix search but same content).
        """
        aliases = self.logic.wire_aliases_over_time.get(base_var, [])

        # Walk aliases newest-to-oldest, pull matching entries out of `remaining`
        remaining = dict(covering_wires)
        collected_newest_first = []

        for alias in reversed(aliases):
            alias_rt = self.logic.alias_to_driven_ref_toks.get(alias)
            if alias_rt is None:
                continue
            # Find the covering_wires key that corresponds to this alias's ref_toks
            found_key = None
            for cov_rt in remaining:
                if cov_rt is alias_rt or cov_rt == alias_rt:
                    found_key = cov_rt
                    break
            if found_key is not None:
                collected_newest_first.append((found_key, remaining.pop(found_key)))

        # Anything left in remaining was never assigned (input wire / base fallback)
        # — append now so it ends up FIRST after reversal
        for cov_rt, val in remaining.items():
            collected_newest_first.append((cov_rt, val))

        # Reverse: input/oldest first, most-recent alias last
        return dict(reversed(collected_newest_first))

    def _find_covering_wire(self, leaf_ref_toks):
        """Find most recent wire covering this leaf path.
        Walks wire_aliases_over_time backwards to guarantee perfect temporal order.
        Returns (wire, covering_ref_toks, c_type).
        """
        base_var = leaf_ref_toks[0]

        # Walk ALL aliases newest-to-oldest, regardless of concrete vs variable
        for alias in reversed(self.logic.wire_aliases_over_time.get(base_var, [])):
            alias_ref_toks = self.logic.alias_to_driven_ref_toks.get(alias)
            if alias_ref_toks is None:
                raise ElaborationError(
                    f"No ref toks found for alias {alias} in func '{self.func_name}'"
                )
            if _var_ref_toks_covers(alias_ref_toks, leaf_ref_toks):
                alias_type = self.logic.wire_to_c_type[alias]
                return alias, alias_ref_toks, alias_type

        # Fallback: base variable before any aliases were created (input wire / initial decl)
        if base_var in self.env:
            wire, typ = self.env[base_var]
            return wire, (base_var,), typ

        raise ElaborationError(
            f"No covering wire found for {leaf_ref_toks} in func '{self.func_name}'"
        )

    def _read_ref(self, ref_toks, c_type, ast_node, branch_tag=""):
        """Read from a concrete (non-variable) path. Returns (wire, c_type)."""
        if _is_scalar(c_type, self.parser_state):
            env_key = _ref_toks_to_env_key(ref_toks)
            if env_key in self.env:
                return self.env[env_key]
            wire, covering_ref_toks, covering_typ = self._find_covering_wire(ref_toks)
            if covering_ref_toks == ref_toks:
                return wire, covering_typ
            return self._emit_const_ref_rd(
                ref_toks,
                c_type,
                {covering_ref_toks: (wire, covering_typ)},
                ast_node,
                branch_tag,
            )

        # compound: enumerate leaves to catch partial writes
        all_leaves = _get_leaf_ref_toks(ref_toks, c_type, self.parser_state)
        covering_wires = {}
        for leaf in all_leaves:
            wire, cov_ref_toks, cov_typ = self._find_covering_wire(leaf)
            if cov_ref_toks not in covering_wires:
                covering_wires[cov_ref_toks] = (wire, cov_typ)
        covering_wires = self._temporal_sort_covering_wires(covering_wires, ref_toks[0])

        if len(covering_wires) == 1:
            sole_ref_toks, (sole_wire, sole_typ) = next(iter(covering_wires.items()))
            if sole_ref_toks == ref_toks:
                return sole_wire, sole_typ

        return self._emit_const_ref_rd(
            ref_toks, c_type, covering_wires, ast_node, branch_tag
        )

    def _emit_const_ref_rd(
        self, ref_toks, c_type, covering_wires, ast_node, branch_tag=""
    ):
        """Emit a CONST_REF_RD submodule instance in the calling function's Logic()."""
        base_var = ref_toks[0]
        _, base_type = self.env[base_var]
        covering_ref_toks_list = list(covering_wires.keys())
        func_name = _const_ref_rd_func_name(
            c_type, base_type, ref_toks, covering_ref_toks_list
        )
        inst_tag = f"{func_name}_{branch_tag}" if branch_tag else func_name
        inst_name = self._inst(inst_tag, ast_node)
        input_ports = []
        input_port_driven_ref_toks = []
        for i, (cov_ref_toks, (cov_wire, cov_typ)) in enumerate(covering_wires.items()):
            input_ports.append((f"ref_toks_{i}", cov_wire, cov_typ))
            input_port_driven_ref_toks.append(cov_ref_toks)
        output_wire = _port_wire(inst_name, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst_name,
            func_name,
            input_ports,
            output_wire,
            c_type,
            ast_node,
            self.src_file,
        )
        self.logic.ref_submodule_instance_to_ref_toks[inst_name] = ref_toks
        self.logic.ref_submodule_instance_to_input_port_driven_ref_toks[inst_name] = (
            input_port_driven_ref_toks
        )
        return output_wire, c_type

    def _emit_var_ref_assign(self, ref_toks, rhs_wire, rhs_type, ast_node):
        """Variable-index LHS assignment call site.
        e.g. points[i].dim[1] = test_u32   →   ref_toks = ("points", i_ast, "dim", 1)

        Computes output type (leaf_scalar[var_dim_0]...), finds covering wires,
        elaborates variable index expressions, builds/caches the VAR_REF_ASSIGN
        Logic() definition, emits the submodule instance, and records the alias
        with its variable ref_toks in wire_aliases_over_time so subsequent
        _find_covering_wire calls can discover it via wildcard matching.
        """
        base_var = ref_toks[0]
        _, base_type = self.env[base_var]
        if base_var in self.logic.write_only_global_wires:
            # Variable-index writes aren't tracked in global_wire_driven_paths (only
            # static leaf paths are), so a wire written this way can't be safely
            # combined with a second writer function -- flag it so the multi-writer
            # split-field validation can reject that combination with a clear error
            # instead of silently under-counting this writer's claimed leaves.
            self.logic.global_wire_dynamic_index_writes.add(base_var)
            self._note_global_access(
                self.logic.global_wire_write_locs, ref_toks, ast_node
            )

        # ── Output type: leaf_scalar_type[var_dim_0][var_dim_1]... ──
        output_type = _var_ref_assign_output_type(
            ref_toks, base_type, self.parser_state
        )
        # Use the LHS array's declared element type (not the RHS's own
        # elaborated type) so output_type (built from base_type) and
        # elem_c_type agree structurally -- matches the plain-assignment
        # convention where the target's declared type wins and VHDL's
        # implicit resize() reconciles any width/signedness difference.
        positions, elem_c_type = _get_var_ref_elem_positions(
            ref_toks, base_type, self.parser_state
        )

        # ── Covering wires (same machinery as CONST/VAR_REF_RD) ──
        all_concrete_leaves = _get_var_ref_leaves(
            ref_toks, base_type, self.parser_state
        )
        covering_wires = {}
        for leaf in all_concrete_leaves:
            wire, cov_ref_toks, cov_typ = self._find_covering_wire(leaf)
            if cov_ref_toks not in covering_wires:
                covering_wires[cov_ref_toks] = (wire, cov_typ)
        if any(len(path) > len(ref_toks) for path in covering_wires):
            # An element assembled from several field writes has no single
            # covering input. Read each old element using the ordinary
            # newest-per-leaf rule before building the element-wide muxes.
            covering_wires = {
                pos: self._read_ref(pos, elem_c_type, ast_node, f"prior_{i}")
                for i, pos in enumerate(positions)
            }
        else:
            covering_wires = self._temporal_sort_covering_wires(
                covering_wires, base_var
            )

        # ── Variable dim info ──
        var_dim_info = []  # (dim_size, select_type, index_wire)
        current_type = base_type
        for tok in ref_toks[1:]:
            if _is_var_tok(tok):
                dim_size = _array_first_dim(current_type)
                select_type = _select_type_for_dim(dim_size)
                index_wire, _ = self._elab_expr(tok)
                var_dim_info.append((dim_size, select_type, index_wire))
                current_type = _array_elem_type(current_type)
            elif isinstance(tok, int):
                current_type = _array_elem_type(current_type)
            elif isinstance(tok, str):
                current_type = self.parser_state.struct_to_field_type_dict[
                    current_type
                ][tok]

        # ── Build / reuse Logic() definition ──
        covering_ref_toks_list = list(covering_wires.keys())
        func_name = _var_ref_assign_func_name(
            output_type, base_type, ref_toks, covering_ref_toks_list
        )
        if func_name not in self.parser_state.FuncLogicLookupTable:
            logic_def = _build_var_ref_assign_logic(
                func_name,
                output_type,
                base_type,
                ref_toks,
                elem_c_type,
                covering_wires,
                var_dim_info,
                self.parser_state,
            )
            self.parser_state.FuncLogicLookupTable[func_name] = logic_def

        # ── Call-site input ports: elem_val, ref_toks_i, var_dim_i ──
        input_ports = [("elem_val", rhs_wire, elem_c_type)]
        input_port_driven_ref_toks = []
        for i, (cov_ref_toks, (cov_wire, cov_typ)) in enumerate(covering_wires.items()):
            input_ports.append((f"ref_toks_{i}", cov_wire, cov_typ))
            input_port_driven_ref_toks.append(cov_ref_toks)
        for i, (dim_size, select_type, index_wire) in enumerate(var_dim_info):
            input_ports.append((f"var_dim_{i}", index_wire, select_type))

        # ── Emit submodule instance ──
        inst_name = self._inst(func_name, ast_node)
        output_wire = _port_wire(inst_name, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst_name,
            func_name,
            input_ports,
            output_wire,
            output_type,
            ast_node,
            self.src_file,
        )
        self.logic.ref_submodule_instance_to_ref_toks[inst_name] = ref_toks
        self.logic.ref_submodule_instance_to_input_port_driven_ref_toks[inst_name] = (
            input_port_driven_ref_toks
        )

        # ── Create alias wire with variable ref_toks preserved ──
        # The alias type is output_type (covers the variable path).
        # We record alias_to_driven_ref_toks with the original ref_toks (AST nodes
        # intact) so _find_covering_wire can wildcard-match later reads against it.
        alias_prefix = _ref_toks_to_alias_prefix(ref_toks)
        alias = _alias(
            f"{self.loop_instance_prefix}{alias_prefix}", self.src_file, ast_node
        )
        _add_wire(self.logic, alias, output_type)
        _connect(self.logic, output_wire, alias)
        self.logic.wire_aliases_over_time.setdefault(base_var, []).append(alias)
        self.logic.alias_to_orig_var_name[alias] = base_var
        self.logic.alias_to_driven_ref_toks[alias] = ref_toks  # AST nodes preserved
        self._invalidate_env_for_var_write(ref_toks)

    def _emit_var_ref_rd(self, ref_toks, c_type, ast_node):
        """Elaborate a VAR_REF_RD call site and build/cache its Logic() definition."""
        base_var = ref_toks[0]
        _, base_type = self.env[base_var]

        # ── covering wires from env (same machinery as CONST_REF_RD) ──
        all_concrete_leaves = _get_var_ref_leaves(
            ref_toks, base_type, self.parser_state
        )
        covering_wires = {}
        for leaf in all_concrete_leaves:
            wire, cov_ref_toks, cov_typ = self._find_covering_wire(leaf)
            if cov_ref_toks not in covering_wires:
                covering_wires[cov_ref_toks] = (wire, cov_typ)
        covering_wires = self._temporal_sort_covering_wires(covering_wires, base_var)

        # ── elaborate each variable index expression -> select wire ──
        var_dim_info = []  # (dim_size, select_type, index_wire)
        current_type = base_type
        for tok in ref_toks[1:]:
            if _is_var_tok(tok):
                dim_size = _array_first_dim(current_type)
                select_type = _select_type_for_dim(dim_size)
                index_wire, _ = self._elab_expr(tok)
                var_dim_info.append((dim_size, select_type, index_wire))
                current_type = _array_elem_type(current_type)
            elif isinstance(tok, int):
                current_type = _array_elem_type(current_type)
            elif isinstance(tok, str):
                current_type = self.parser_state.struct_to_field_type_dict[
                    current_type
                ][tok]

        # ── build / reuse Logic() definition ──
        covering_ref_toks_list = list(covering_wires.keys())
        func_name = _var_ref_rd_func_name(
            c_type, base_type, ref_toks, covering_ref_toks_list
        )
        if func_name not in self.parser_state.FuncLogicLookupTable:
            logic_def = _build_var_ref_rd_logic(
                func_name,
                c_type,
                base_type,
                ref_toks,
                covering_wires,
                var_dim_info,
                self.parser_state,
                self,
            )
            self.parser_state.FuncLogicLookupTable[func_name] = logic_def

        # ── call-site input ports ──
        input_ports = []
        input_port_driven_ref_toks = []
        for i, (cov_ref_toks, (cov_wire, cov_typ)) in enumerate(covering_wires.items()):
            input_ports.append((f"ref_toks_{i}", cov_wire, cov_typ))
            input_port_driven_ref_toks.append(cov_ref_toks)
        for i, (dim_size, select_type, index_wire) in enumerate(var_dim_info):
            input_ports.append((f"var_dim_{i}", index_wire, select_type))

        inst_name = self._inst(func_name, ast_node)
        output_wire = _port_wire(inst_name, LOGIC.RETURN_WIRE_NAME)
        _add_submodule_instance(
            self.logic,
            inst_name,
            func_name,
            input_ports,
            output_wire,
            c_type,
            ast_node,
            self.src_file,
        )
        self.logic.ref_submodule_instance_to_ref_toks[inst_name] = ref_toks
        self.logic.ref_submodule_instance_to_input_port_driven_ref_toks[inst_name] = (
            input_port_driven_ref_toks
        )
        return output_wire, c_type

    def _write_ref(self, ref_toks, rhs_wire, rhs_type, node, record_driven_path=True):
        """Write to a path: create mangled alias, record in env and metadata.

        record_driven_path=False is used only by _declare_global_write_wire's
        synthetic implicit-zeros first write -- that's a fallback default, not a
        real driven leaf, and must not count toward this function's claimed field
        paths (see global_wire_driven_paths / multi-writer split-field validation).
        """
        env_key = _ref_toks_to_env_key(ref_toks)
        base_var = ref_toks[0]
        _, base_type = self.env[base_var]
        lhs_type = _ref_toks_to_ctype(ref_toks, base_type, self.parser_state)
        alias_prefix = env_key.replace("[", "_").replace("]", "").replace(".", "_")
        alias = _alias(
            f"{self.loop_instance_prefix}{alias_prefix}", self.src_file, node
        )
        _add_wire(self.logic, alias, lhs_type)
        _connect(self.logic, rhs_wire, alias)
        self.logic.wire_aliases_over_time.setdefault(base_var, []).append(alias)
        self.logic.alias_to_orig_var_name[alias] = base_var
        self.logic.alias_to_driven_ref_toks[alias] = ref_toks
        self.env[env_key] = (alias, lhs_type)
        self._invalidate_descendant_env(env_key)
        if record_driven_path and base_var in self.logic.write_only_global_wires:
            if not _has_variable_index(ref_toks):
                self.logic.global_wire_driven_paths.setdefault(base_var, set()).add(
                    ref_toks[1:]
                )
            self._note_global_access(self.logic.global_wire_write_locs, ref_toks, node)

    def _invalidate_descendant_env(self, env_key):
        """Drop self.env entries for paths strictly nested under env_key.

        A write at env_key supersedes any finer-grained path under it (e.g. writing
        "o.axis" supersedes "o.axis.valid", "o.axis.data.frag.data[5]", ...). Leaving
        those stale entries in self.env would let _read_ref's scalar fast path
        (`if env_key in self.env: return self.env[env_key]`) return a wire that predates
        this write instead of resolving through the alias chain (_find_covering_wire),
        which is the only path that correctly accounts for write recency.
        """
        for k in [
            k
            for k in self.env
            if k != env_key
            and (k.startswith(env_key + ".") or k.startswith(env_key + "["))
        ]:
            del self.env[k]

    def _invalidate_env_for_var_write(self, ref_toks):
        """Drop stale self.env entries after a variable-index write.

        Mirrors _write_ref's env upkeep (env assignment + descendant
        invalidation), which _emit_var_ref_assign otherwise skips entirely.
        A variable-index write's exact touched leaf can't be known until
        elaboration is done (it's a runtime value), so no single scalar
        self.env entry can be set the way _write_ref sets one for a concrete
        path. But any existing self.env leaf entry strictly under the write's
        longest CONCRETE prefix (the path up to, not including, the first
        variable index token) might now be stale -- without invalidating it,
        _read_ref's scalar fast path (`if env_key in self.env: return
        self.env[env_key]`) can return a wire that predates this write
        instead of resolving through the alias chain (_find_covering_wire),
        which is the only path that correctly accounts for write recency.
        """
        concrete_prefix = []
        for tok in ref_toks:
            if _is_var_tok(tok):
                break
            concrete_prefix.append(tok)
        env_key = _ref_toks_to_env_key(tuple(concrete_prefix))
        self._invalidate_descendant_env(env_key)

    def _zeros_wire(self, typ, node):
        """A constant wire of type typ, a struct or array, holding its zeros."""
        zeros_wire = LOGIC.BUILD_CONST_WIRE(
            LOGIC.COMPOUND_NULL,
            LOGIC.ASTMeta(
                src_file=self.src_file,
                line=node.lineno,
                col=node.col_offset,
                end_col=getattr(node, "end_col_offset", None),
                raw=node,
            ),
        )
        if self.loop_instance_prefix:
            # One declaration site can initialize different constructor types.
            zeros_wire += "_" + self.loop_instance_prefix.rstrip("_")
        _add_wire(self.logic, zeros_wire, typ)
        return zeros_wire

    def _declare_var(self, var_name, typ, node):
        """First sight of a local variable: base wire driven by zeros, no alias."""
        self._declaration_lines.setdefault(var_name, node.lineno)
        _add_wire(self.logic, var_name, typ)
        self.logic.variable_names.add(var_name)
        _connect(self.logic, self._zeros_wire(typ, node), var_name)
        self.env[var_name] = (var_name, typ)

    def _declare_state_reg(
        self, var_name, c_type, node, init_py_val=None, reset_mode=None,
        init_explicit=False,
    ):
        """Declare a hardware state register (Reg[T] annotation).

        The base wire represents the register's current (start-of-cycle) value.
        Unlike a local variable it has NO combinatorial driver — the VHDL backend
        sources it from the persistent flip-flop signal. All writes via _write_ref
        create aliases in wire_aliases_over_time; the final alias is the next-cycle
        value (drives REG_COMB_<var_name> in the generated VHDL).

        init_py_val: Python value (int/list/dict/NamedTuple) for its initial value
        (power-up and reset value), or None for zero init. Stored in
        VariableInfo.init for VHDL.STATE_REG_TO_VHDL_INIT_STR.
        reset_mode: Reg[T, RESET] "reset", Reg[T, NO_RESET] "no_reset", else None.
        init_explicit: declared with `= value` in user or library source
        (CHECK_ASIC_REGISTER_INITS).
        """
        var_info = LOGIC.VariableInfo()
        var_info.name = var_name
        var_info.type_name = c_type
        var_info.init = init_py_val  # None → WIRE_TO_VHDL_NULL_STR; else Python value
        var_info.is_volatile = False
        var_info.is_static_local = True
        var_info.reset_mode = reset_mode
        var_info.init_explicit = init_explicit
        var_info.ast_meta = LOGIC.ASTMeta(
            src_file=self.src_file, line=node.lineno, col=node.col_offset, end_col=None
        )

        self.logic.state_regs[var_name] = var_info
        self.logic.uses_nonvolatile_state_regs = True

        _add_wire(self.logic, var_name, c_type)
        self.logic.variable_names.add(var_name)
        self.env[var_name] = (var_name, c_type)

    def _tag_multi_cycle_reg(self, var_name, role):
        """Record one endpoint of a MULTI_CYCLE[...] tag (see Reg[T, role] in
        _elab_ann_assign). Once both .start and .end of the same tag have been
        seen, emits the (ncycles, start_reg, end_reg) tuple onto logic.mcp_tuples
        — the same shape AUTO_MULTI_CYCLE.py::GET_MCP_PATH_CONSTRAINTS already consumes from
        the C frontend's #pragma MULTI_CYCLE.
        """
        pending = self._multi_cycle_pending.setdefault(role.tag, [None, None])
        idx = 0 if role.is_start else 1
        if pending[idx] is not None:
            side = "start" if role.is_start else "end"
            raise ElaborationError(
                f"{_multi_cycle_tag_str(role.tag)} tag's .{side} is already used by "
                f"'{pending[idx]}'; cannot also tag '{var_name}'"
            )
        pending[idx] = var_name
        if pending[0] is not None and pending[1] is not None:
            if getattr(role.tag, "_is_auto_multi_cycle_tag", False) is True:
                # AUTO_MULTI_CYCLE: the compiler's read of the count is not a design
                # read (see pypeline.AUTO_MULTI_CYCLE_UNREAD_KEYS); the sweep may raise
                # it later, keyed by the tag's constraint record.
                ncycles = role.tag._ncycles_for_compiler()
                self.logic.auto_multi_cycle_tuples[(pending[0], pending[1])] = (
                    LOGIC.AutoMultiCycleConstraint.from_tag(role.tag)
                )
            else:
                ncycles = role.tag.ncycles
            self.logic.mcp_tuples.add((str(ncycles), pending[0], pending[1]))

    def _declare_feedback_var(self, var_name, c_type, node):
        """Declare a combinatorial feedback wire (Feedback[T] annotation).

        Like a state register's read side: base wire has NO driver (no COMPOUND_NULL),
        so reads before assignment reference the wire directly. The final alias is
        connected back to the base wire by _connect_final_state_wires, making the
        VHDL signal driven combinatorially by the last assignment.
        """
        _add_wire(self.logic, var_name, c_type)
        self.logic.variable_names.add(var_name)
        self.env[var_name] = (var_name, c_type)
        self.logic.feedback_vars[var_name] = None

    def _note_global_access(self, records, ref_toks, node):
        """Record this function's first access of a global wire path in
        `records` (Logic.global_wire_read_paths / global_wire_write_locs):
        wire -> {path: (src_file, line)}. A variable index records the
        constant prefix before it."""
        path = []
        for tok in ref_toks[1:]:
            if _is_var_tok(tok):
                break
            path.append(tok)
        records.setdefault(ref_toks[0], {}).setdefault(
            tuple(path), (self.src_file, getattr(node, "lineno", None))
        )

    def _note_global_read(self, ref_toks, node):
        """_note_global_access for a source read of ref_toks, when its base is
        a global wire of this function (read, or written and read)."""
        base = ref_toks[0]
        if (
            base in self.logic.read_only_global_wires
            or base in self.logic.write_only_global_wires
        ):
            self._note_global_access(self.logic.global_wire_read_paths, ref_toks, node)

    def _declare_global_read_wire(self, name):
        """Lazily initialize a global Wire[T] as read-only for this function.

        Behaves like a module input: base wire added with no driver, reads return
        the base wire name directly.

        If the pre-scan (_prescan_written_globals, run before elaboration starts)
        found that this function writes this wire *somewhere* in its body -- even
        if the first textual touch we're elaborating right now is a read --
        delegate to the write-declaration path instead. This makes read-before-write
        of a wire this function writes behave exactly like a local variable: the
        base wire gets an implicit zero-init alias, so the read sees zero (not an
        error), and the later write is not silently dropped (previously: once a
        wire was in read_only_global_wires, a write reaching the same env-populated
        name would skip _declare_global_write_wire entirely and the write's final
        alias would never get connected to the base wire).
        Points logic.read_only_global_wires[name] to the same VariableInfo object
        as parser_state.global_vars[name].
        """
        if name in self._written_globals:
            self._declare_global_write_wire(name)
            return
        var_info = self.parser_state.global_vars[name]
        c_type = var_info.type_name
        self.logic.read_only_global_wires[name] = var_info
        var_info.used_in_funcs.add(self.logic.func_name)
        _add_wire(self.logic, name, c_type)
        self.env[name] = (name, c_type)

    def _check_prescanned_write(self, name, target):
        """A write to global wire name, at the assignment target target. Every
        wire the pre-scan (_prescan_written_globals) found written was declared
        at function start by elaborate(). One it missed would be declared in
        the middle of the body: a branch could not merge it, and a read before
        it would already have declared the wire read-only and lost the write.
        So it is an error, naming the statement."""
        if name in self._written_globals:
            return
        raise ElaborationError(
            f"In '{self.func_name}': '{ast.unparse(target)} = ...' "
            f"({self.src_file}:{target.lineno}) writes global wire '{name}', "
            f"which was not found before elaborating the function, so its write "
            f"would be lost. Reach the wire through a module's name, a constant "
            f"(`MODULES[0]`), a for-loop variable over a constant, or a local "
            f"assigned a constant."
        )

    def _declare_global_write_wire(self, name):
        """Initialize a global Wire[T] as written by this function (called from
        elaborate()'s hoisted-declare loop for every pre-scanned written wire,
        and by _declare_global_read_wire for one the function also reads).

        Base wire gets an implicit first alias, exactly like a local variable's
        first declaration (_declare_var) -- so any read of a leaf this function
        hasn't written yet (whether that's a leaf this function never writes, or
        one it writes later in program order) resolves through the normal
        alias-chain fallback instead of referencing an undriven wire. The *final*
        alias (last write in program order) is what _connect_final_state_wires
        connects back to the base wire at the end of elaboration -- exactly like
        Feedback[T] -- so later real writes correctly override the implicit init.

        What drives that implicit first alias depends on whether this function
        also READS the wire (pre-scanned into self._read_globals):

        - write-only function: zeros (COMPOUND_NULL / typed 0 / an enum's
          first member), so undriven leaves are zero. No input port needed;
          unchanged legacy behavior.
        - function that also reads the wire: a fresh internal readback input
          wire, <name>_PYPELINE_READBACK, registered in read_only_global_wires so the
          existing global_to_module record/read-stage machinery feeds it. The
          top level (VHDL.py) drives it with zeros in the regions THIS function
          itself claims (so read-before-own-write still returns zero) and with
          the other writers' live values in foreign regions -- flattened-leaf
          semantics: a writer reading a leaf another function drives sees that
          function's real value, not local zeros.

        Points logic.write_only_global_wires[name] to the same VariableInfo object
        as parser_state.global_vars[name].
        """
        if name in self.logic.write_only_global_wires:
            return  # already declared (hoisted at elaborate() start)
        if name in self.parser_state.input_wires:
            raise ElaborationError(
                f"Global Input '{name}' is read-only and cannot be written "
                f"in '{self.func_name}'"
            )
        var_info = self.parser_state.global_vars[name]
        c_type = var_info.type_name
        self.logic.write_only_global_wires[name] = var_info
        var_info.used_in_funcs.add(self.logic.func_name)
        _add_wire(self.logic, name, c_type)
        self.env[name] = (name, c_type)
        ast_node = self.func_def
        if name in self._read_globals:
            # Suffix must stay a legal VHDL identifier: single underscores only
            # (consecutive underscores are illegal VHDL).
            readback_wire = name + "_PYPELINE_READBACK"
            _add_wire(self.logic, readback_wire, c_type)
            self.logic.read_only_global_wires[readback_wire] = var_info
            self.logic.readback_global_wires[name] = readback_wire
            init_wire = readback_wire
        elif c_type in self.parser_state.enum_info_dict:
            members = self.parser_state.enum_info_dict[c_type].id_to_int_val
            init_wire, _ = self._enum_const_wire(c_type, next(iter(members)), ast_node)
        elif _is_scalar(c_type, self.parser_state):
            # Scalar globals: a COMPOUND_NULL const wire isn't a legal RHS for a
            # plain integer signal in the VHDL backend (that marker string is only
            # recognized for struct/array types) -- use a normal typed 0 constant,
            # exactly like any other scalar zero literal elaborated elsewhere.
            init_wire, _ = self._elab_python_value(0, ast_node)
        else:
            # Named for the wire too: the hoisted declarations all sit at the
            # def line, and two compound wires of different types written by
            # one function must not share (and retype) one constant
            init_wire = (
                LOGIC.BUILD_CONST_WIRE(
                    LOGIC.COMPOUND_NULL,
                    LOGIC.ASTMeta(
                        src_file=self.src_file,
                        line=ast_node.lineno,
                        col=ast_node.col_offset,
                        end_col=getattr(ast_node, "end_col_offset", None),
                        raw=ast_node,
                    ),
                )
                + "_"
                + name
            )
            _add_wire(self.logic, init_wire, c_type)
        self._write_ref((name,), init_wire, c_type, ast_node, record_driven_path=False)


# ─────────────────────────────────────────────
# Struct discovery
# ─────────────────────────────────────────────


        # print(f"  struct: {node.name} -> {fields}")


def _interface_half_owner(t):
    """The @interface whose .fwd_t/.fb_t port half `t` is, or holds as an
    array at any depth (any alias of the type is the same class); None for
    any other type, .stream_t included: it has the back-reference to its
    interface but no role."""
    shape = _pypeline_mod._nested_interface_half(t)
    return None if shape is None else getattr(shape[1], "_pypeline_interface", None)


def _is_interface_half_ctype(c_type, parser_state):
    """True when the C type `c_type` is an @interface's .fwd_t/.fb_t port
    half, or an array of one at any depth, by the kind of the description
    _register_struct_recursive recorded for it: for a local whose value's
    Python type isn't known, only its C type."""
    while _is_array(c_type):
        c_type = _array_elem_type(c_type)
    return any(
        info.kind in ("interface_fwd", "interface_fb")
        for info in parser_state.pypeline_name_descriptions.get(c_type, ())
    )


def _interface_half_local_error(name, owner, node):
    """The ElaborationError for local `name` declared with, or given the
    value of, a port half of @interface `owner` (None when only the value's
    C type is known): a half belongs to a real port only
    (pypeline_guide.md#where-fwd_tfb_t-may-appear--and-where-it-may-not)."""
    use = (
        f"'{owner.__name__}.stream_t'"
        if owner is not None
        else "the half's fields: its '.stream' (a .stream_t) or '.ready'"
    )
    return ElaborationError(
        f"'{name}': a local variable cannot be declared with, or hold, an "
        f"@interface's .fwd_t/.fb_t port-pairing type, at any array depth -- that "
        f"type is reserved for hw_func signature args/return fields and inline "
        f"constructor-call expressions at a real port crossing (e.g. "
        f"'f(port=some_if_t.fwd_t(stream=x))'). Use {use} instead (or the plain "
        f"make_stream_t(...) type your data actually is), and construct the "
        f"'.fwd_t'/'.fb_t' value inline only at the point it meets a real port.",
        node,
    )


def _register_struct_recursive(obj, parser_state, visited=None):
    """Register a NamedTuple struct class and any struct-typed fields, recursively.
    Uses canonical _pypeline_ctype_name as the dict key.
    """
    if visited is None:
        visited = set()
    elem = getattr(obj, "_elem_ctype", None)
    if elem is not None:
        _register_struct_recursive(elem, parser_state, visited)
        return
    if not (
        inspect.isclass(obj)
        and issubclass(obj, tuple)
        and hasattr(obj, "_fields")
        # Python 3.10+ gives even untyped collections.namedtuple classes an
        # empty __annotations__. Host-only tuples must not emit empty records.
        and getattr(obj, "__annotations__", None)
    ):
        return
    # An @interface is a bidirectional declaration, not a hardware struct: its
    # Feedback[T] fields have no C type. Only the one-directional structs it
    # derives (make_interface_type / make_interface_feedback_type) are real.
    if getattr(obj, "_pypeline_is_interface", False):
        return
    c_name = getattr(obj, "_pypeline_ctype_name", obj.__name__)
    info = getattr(obj, "_pypeline_name_info", None)
    if info is not None:
        parser_state.pypeline_name_descriptions.setdefault(c_name, set()).add(info)
        _record_user_name(parser_state, c_name, info, obj)
        prior = parser_state.pypeline_type_identities.setdefault(c_name, info.identity)
        if prior != info.identity:
            raise ElaborationError(
                f"Conflicting definitions for canonical type {c_name!r}"
            )
    if c_name in visited:
        return
    visited.add(c_name)
    parser_state.pypeline_live_types.setdefault(c_name, obj)
    full_c_name = getattr(obj, "_pypeline_ctype_canonical", None)
    if full_c_name is not None and full_c_name != c_name:
        parser_state.pypeline_type_canonical[c_name] = full_c_name
    fields = {}
    for field, annotation in obj.__annotations__.items():
        fields[_sanitize_vhdl_name(field)] = (
            _inner_ctype_to_str(annotation)
            if isinstance(annotation, type)
            else str(annotation)
        )
        # Recursively register struct-typed fields (e.g. vga_pos_t inside vga_timing_signals_t)
        if isinstance(annotation, type):
            _register_struct_recursive(annotation, parser_state, visited)
    prior_fields = parser_state.struct_to_field_type_dict.get(c_name)
    if prior_fields is not None and prior_fields != fields:
        raise ElaborationError(
            f"Conflicting fields for canonical type {c_name!r}: {prior_fields} / {fields}"
        )
    parser_state.struct_to_field_type_dict[c_name] = fields


def _discover_structs_from_module(module, parser_state):
    """Inspect live module namespace for NamedTuple subclasses.
    Handles structs produced by factory functions at module level —
    not just static class definitions in the AST.
    The canonical C type name is stamped by @struct at decoration time;
    we use that name as the dict key rather than the Python variable name.
    Recursively registers nested struct field types.
    """
    visited = set()
    for name, obj in vars(module).items():
        if name.startswith("_"):
            continue
        _register_struct_recursive(obj, parser_state, visited)
        # print(f"  struct: {c_name} -> {fields}")


def _record_user_name(parser_state, key, info, obj=None, replaces=None):
    """Note a named function or type for the name index (see
    parser_state.pypeline_user_names)."""
    if not getattr(info, "user_name", ""):
        return
    if replaces is None:
        replaces = getattr(obj, "_pypeline_unnamed_ctype_name", "")
    parser_state.pypeline_user_names.setdefault(
        key, (info.kind, info.user_name, replaces, f"{info.source}:{info.line}")
    )


def _register_enum(ctype_obj, parser_state):
    """Register a @enum-decorated IntEnum class in parser_state.enum_info_dict."""
    ctype_name = getattr(ctype_obj, "_pypeline_ctype_name", None)
    info = getattr(ctype_obj, "_pypeline_name_info", None)
    if info is not None:
        parser_state.pypeline_name_descriptions.setdefault(ctype_name, set()).add(info)
        _record_user_name(parser_state, ctype_name, info, ctype_obj)
    if not ctype_name or ctype_name in parser_state.enum_info_dict:
        return
    parser_state.pypeline_live_types[ctype_name] = ctype_obj
    full_ctype_name = getattr(ctype_obj, "_pypeline_ctype_canonical", None)
    if full_ctype_name is not None and full_ctype_name != ctype_name:
        parser_state.pypeline_type_canonical[ctype_name] = full_ctype_name
    info = LOGIC.EnumInfo()
    info.name = ctype_name
    for m in ctype_obj:
        info.id_to_int_val[m.name] = m.value
    info.int_c_type = ctype_obj._pypeline_enum_int_ctype
    parser_state.enum_info_dict[ctype_name] = info


def _discover_enums_from_module(module, parser_state):
    """Scan module namespace for @enum-decorated IntEnum types and register them."""
    for name, obj in vars(module).items():
        if not name.startswith("_") and getattr(obj, "_pypeline_is_enum", False):
            _register_enum(obj, parser_state)


def _decl_loc_str(module_globals, node):
    """'file.py:line' of a module-level declaration, for messages."""
    src = module_globals.get("__file__") or module_globals.get("__name__", "?")
    return f"{os.path.basename(src)}:{node.lineno}"


class WireDecl(NamedTuple):
    """One Pypeline global wire declaration, in ParserState.pypeline_wire_decls."""

    ann: object  # its Wire/Input/Output/Inst/Fifo annotation, with its markers
    bare_name: str  # the declared Python name
    loc: str  # where it is declared: "top.py:12"
    binding: object = None  # the _Clock it carries (pin: Input[uint1_t] = clk)


class ResetDecl(NamedTuple):
    """One reset binding, `rst: Input[uint1_t] = make_reset()` or a Wire, in
    ParserState.pypeline_resets[wire key] (_discover_global_wires)."""

    reset: object  # its pypeline._Reset, which clocks and MAIN(reset=) name
    kind: str  # "Input" (a top-level pin) or "Wire" (driven by one MAIN)
    bare_name: str  # the declared Python name
    loc: str  # where it is declared: "top.py:12"


class MainReset(NamedTuple):
    """A MAIN's reset, in ParserState.main_resets[MAIN] (_assign_resets)."""

    source: str  # the reset's wire key (an Input pin or a Wire)
    policy: str  # its reset_registers: "requested" or "all"


class FifoCrossing(NamedTuple):
    """One stream's FIFO between two clocks (GlobalInstDecl.crossings,
    _add_fifo_crossing)."""

    name: str  # its key in clk_cross_var_info, and its clk_cross instance's label
    label: str  # the stream as the user writes it: rx, cpu_ddr.data_if
    depth: int  # the words its memory holds
    write_main: str  # the MAIN that writes it, on its write clock
    read_main: str  # the MAIN that reads it, on its read clock


class GlobalInstDecl:
    """One global instance declaration, Inst[f] (this class) or Fifo[T]
    (GlobalFifoDecl), in ParserState.pypeline_global_insts[key]. Found by
    _discover_global_wires; an Inst's MAIN is registered by PARSE_FILE Step
    6.1 (_register_global_inst_mains), and _check_global_insts checks the
    functions using its wire."""

    joins_clocks = True  # clock inference passes through its wire
    # func_no_added_latency reason of a user that drives and reads one port
    handshake_reason = "global instance handshake"
    port_word = "port"  # what messages call one of its ports

    def __init__(self, key, bare_name, ann, init, module_globals, node):
        self.key = key  # its global_vars key
        self.bare_name = bare_name  # the declared Python name
        self.ann = ann  # its _GlobalInstType annotation
        self.init = init  # its initializer's value (None for Inst[f])
        self.module_globals = module_globals  # of the declaring module
        self.src_file = module_globals.get("__file__")
        self.node = node
        self.line = node.lineno
        self.loc = _decl_loc_str(module_globals, node)
        self.label_name = bare_name  # what messages and reports call it
        self.main_name = f"{key}{ann.main_suffix}"  # its MAIN: alu0_INST, rx_FIFO
        # The MAINs holding its hardware: [main_name], an async FIFO's two
        # side MAINs (GlobalFifoDecl.realize), or one per part of a split
        # instance (SplitInstDecl.realize)
        self.main_names = [self.main_name]
        # Those of them that no reset resets: an async FIFO's, and the parts of
        # a split instance on other clocks than its own (_assign_resets)
        self.unreset_mains = []
        # The FIFOs between clocks it is built with (FifoCrossing): an async
        # FIFO's, one per stream of an interface
        self.crossings = []
        self.no_added_latency_reason = ann.kind_name  # its MAIN's func_no_added_latency
        # The MAINs of the functions using its wire (_check_global_insts),
        # checked against its reset by _assign_resets
        self.user_mains = []

    def describe(self):
        """How messages and timing reports name it: global instance alu0 [top.py:5]."""
        return f"{self.ann.kind_name} {self.label_name} [{self.loc}]"

    def label(self, path, names=None):
        """A wire path, as recorded in the access records, the way the user
        writes it: alu0.x_if.ready, alu0.lanes[2]. `names` maps VHDL-safe
        tokens back to their Python names (_global_inst_py_names)."""
        text = self.bare_name
        for tok in path:
            if isinstance(tok, int):
                text += f"[{tok}]"
            else:
                text += "." + (names or {}).get(tok, tok)
        return text

    def hardware(self):
        """(module, ports, bindings) its MAIN is built from (ann.hardware); a
        module whose ports do not fit is an ElaborationError naming the
        declaration."""
        try:
            return self.ann.hardware(self.bare_name, self.init)
        except _pypeline_mod.GlobalInstError as e:
            raise ElaborationError(f"{e} (declared at {self.loc})") from None

    def make_main(self, parser_state, hardware, main_name=None, joined={}):
        """Its MAIN's hw_func (pypeline._make_global_inst_main), or that of
        its MAIN `main_name`, when it has several."""
        return _pypeline_mod._make_global_inst_main(
            main_name or self.main_name,
            self.bare_name,
            self.ann,
            hardware,
            self.module_globals,
            reserved=parser_state.top_level_module_globals,
            joined=joined,
        )

    def _check_driven_leaves(self, users, hardware):
        """No function using its wire drives a leaf the instance drives."""
        _module, ports, bindings = hardware
        driven = _global_inst_driven_paths(ports, bindings)
        names = _global_inst_py_names(ports, bindings)
        for user, (writes, _reads) in users.items():
            for path, loc in sorted(writes.items(), key=str):
                hit = next((d for d in driven if LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(path, d)), None)
                if hit is not None:
                    inputs = ", ".join(
                        f"'{self.label(p, names)}'"
                        for p in _global_inst_input_paths(ports, bindings)
                    )
                    raise ElaborationError(
                        f"{self.describe()}: '{user}' drives "
                        f"'{self.label(path, names)}' ({_access_loc_str(loc)}), "
                        f"but the instance drives '{self.label(hit, names)}'. "
                        f"Functions drive its inputs ({inputs or 'it has none'}) "
                        f"and read the rest."
                    )

    def check_users(self, parser_state, users, hardware):
        """Check the functions using its wire, `users` ({func: ({path: loc}
        written, {path: loc} read)}): none drives a leaf the instance drives,
        and all of them, with its MAIN, run on one clock. Returns None: the
        MAIN was registered at Step 6.1 and clock inference gave it its
        users' clock through the wire."""
        self._check_driven_leaves(users, hardware)
        seen = {}  # clock -> (what, MAIN): the first user found on it
        for user in users:
            for main in parser_state.global_wire_access[self.key][user].mains:
                what = f"'{user}' ({_first_access_loc(users[user])})"
                seen.setdefault(_main_clock(parser_state, main), (what, main))
        seen.setdefault(
            _main_clock(parser_state, self.main_name), ("its own MAIN", self.main_name)
        )
        if len(seen) > 1:
            (clk_a, (what_a, main_a)), (clk_b, (what_b, main_b)) = list(
                seen.items()
            )[:2]
            raise ElaborationError(
                f"{self.describe()}: it is used on {_clock_str(parser_state, clk_a)} "
                f"({what_a}, in MAIN '{main_a}') and on "
                f"{_clock_str(parser_state, clk_b)} ({what_b}, in MAIN '{main_b}'). "
                f"A global instance runs on one clock: run the MAINs that use it "
                f"on one clock, or cross between clocks with an async wire or a "
                f"global FIFO."
            )
        return None

    def realize(self, parser_state, hardware, ends):
        """The LateMains holding its hardware, added after clock assignment:
        none, an Inst[f]'s MAIN being registered at Step 6.1."""
        return []


class GlobalFifoDecl(GlobalInstDecl):
    """One Fifo[T] declaration: a global instance of its FIFO hardware whose
    ports are the ends wr and rd. Its MAIN waits for clock assignment:
    _check_global_insts adds it on its ends' clock (_add_late_mains)."""

    joins_clocks = False  # its ends keep their own clocks: no inference through it
    handshake_reason = "global FIFO handshake"
    port_word = "end"

    def __init__(self, key, bare_name, ann, init, module_globals, node):
        super().__init__(key, bare_name, ann, init, module_globals, node)
        self.data_t = ann.data_t
        # The whole interface of a Fifo[X_if_t] with several streams, else None
        self.interface_t = getattr(ann, "interface_t", None)
        # Its streams, as pypeline.interface_streams gives them: (path in an
        # end, data type, whether its words run from rd to wr)
        self.streams = (
            [((), self.data_t, False)]
            if self.interface_t is None
            else _pypeline_mod.interface_streams(self.interface_t)
        )
        # "global_fifo" / "global_sync_fifo", or "module" for a stream module
        self.kind = init.kind if isinstance(init, _GlobalFifoInit) else "module"
        self.n = init.n if isinstance(init, _GlobalFifoInit) else None

    def check_users(self, parser_state, users, hardware):
        """Each end has exactly one user, with one instance, that drives
        only the half the FIFO does not. Returns {end: (user, MAIN, 'file:line')}
        for "wr" and "rd"; realize() picks the FIFO's kind from the two MAINs'
        clocks."""
        _module, ports, bindings = hardware
        driven = _global_inst_driven_paths(ports, bindings)
        names = _global_inst_py_names(ports, bindings)
        name = self.bare_name

        def halves(end, path, reverse):
            """(what the user drives, what the FIFO drives) of one stream."""
            fifo_half, user_half = ("ready", "stream")
            if (end == "rd") != reverse:
                fifo_half, user_half = user_half, fifo_half
            stream = _pypeline_mod.path_text(f"{name}.{end}", path)
            return f"'{stream}.{user_half}'", f"'{stream}.{fifo_half}'"

        ends = {}
        for end in ("wr", "rd"):
            where = f"{self.describe()}: end '{name}.{end}'"
            end_users = {}  # func -> ({path: loc} written, {path: loc} read)
            for fname, records in users.items():
                accesses = [
                    {p: loc for p, loc in r.items() if LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(p, (end,))}
                    for r in records
                ]
                if any(accesses):
                    end_users[fname] = accesses
            if not end_users:
                user_half, fifo_half = halves(end, *self.streams[0][::2])
                use = (
                    f"drives {user_half} and reads {fifo_half}"
                    if self.interface_t is None
                    else f"joins this end to a port with INTRF_ASSIGN, or drives "
                    f"{user_half}, reads {fifo_half}, and so on for its other streams"
                )
                raise ElaborationError(
                    f"{where} is not used by any function. A global FIFO "
                    f"connects two functions: one {use}."
                )
            if len(end_users) > 1:
                listed = ", ".join(
                    f"'{f}' ({_first_access_loc(a)})" for f, a in end_users.items()
                )
                raise ElaborationError(
                    f"{where} is used by {len(end_users)} functions: {listed}. "
                    f"Exactly one function uses each end of a global FIFO; fan "
                    f"out through a broadcast module."
                )
            ((user, accesses),) = end_users.items()
            loc = _first_access_loc(accesses)
            instances = parser_state.global_wire_access[self.key][user].insts
            if len(instances) != 1:
                raise ElaborationError(
                    f"{where} is used by '{user}' ({loc}), which has "
                    f"{len(instances)} instance(s) in the hierarchy (must be "
                    f"exactly 1): {sorted(instances)}"
                )
            for path, write_loc in sorted(accesses[0].items(), key=str):
                for stream_path, _data_t, reverse in self.streams:
                    stream = (end, *_safe_path(stream_path))
                    if not any(
                        LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(path, d)
                        for d in driven
                        if LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(d, stream)
                    ):
                        continue
                    user_half, fifo_half = halves(end, stream_path, reverse)
                    raise ElaborationError(
                        f"{where}: '{user}' drives '{self.label(path, names)}' "
                        f"({_access_loc_str(write_loc)}), but the FIFO drives "
                        f"{fifo_half}. On this end a function "
                        f"drives {user_half} and reads "
                        f"{fifo_half}."
                    )
            main = next(iter(instances)).split(LOGIC.SUBMODULE_MARKER)[0]
            ends[end] = (user, main, loc)
        return ends

    def realize(self, parser_state, hardware, ends):
        """The LateMains of this FIFO, after clock assignment, from its ends'
        clocks (`ends` from check_users) and its initializer's kind:

        - one clock: the FIFO MAIN <key>_FIFO calling its hardware, unless
          global_async_fifo said the ends cross clocks;
        - two clocks: an async FIFO (_realize_async) for global_fifo and
          global_async_fifo; an error for global_sync_fifo and for a module
          initializer, which holds one clock."""
        (wr_user, wr_main, wr_loc), (rd_user, rd_main, rd_loc) = ends["wr"], ends["rd"]
        wr_clock = _main_clock(parser_state, wr_main)
        rd_clock = _main_clock(parser_state, rd_main)
        where = (
            f"its write end is used on {_clock_str(parser_state, wr_clock)} "
            f"('{wr_user}' at {wr_loc}, in MAIN '{wr_main}') and its read end on "
            f"{_clock_str(parser_state, rd_clock)} ('{rd_user}' at {rd_loc}, in "
            f"MAIN '{rd_main}')"
        )
        if wr_clock == rd_clock:
            if self.kind == "global_async_fifo":
                raise ElaborationError(
                    f"{self.describe()}: global_async_fifo says its ends are on two "
                    f"clocks, but both are on {_clock_str(parser_state, wr_clock)} "
                    f"('{wr_user}' at {wr_loc} and '{rd_user}' at {rd_loc}). Use "
                    f"global_fifo(n) or global_sync_fifo(n), or move one end's MAIN "
                    f"to its other clock."
                )
            return [
                LateMain(
                    self.make_main(parser_state, hardware),
                    self.main_name,
                    wr_clock,
                    self.no_added_latency_reason,
                    f"{self.describe()}: its FIFO MAIN",
                )
            ]
        bare = (
            " A bare @MAIN does not take its clock through a FIFO: give it one "
            "with @MAIN(clk)."
            if None in (wr_clock[0], rd_clock[0])
            else ""
        )
        if self.kind == "global_sync_fifo":
            raise ElaborationError(
                f"{self.describe()}: global_sync_fifo says its ends stay on one "
                f"clock, but {where}. Use global_fifo(n) or global_async_fifo(n) "
                f"for a FIFO between clocks, or run both MAINs on one clock.{bare}"
            )
        if self.kind == "module":
            raise ElaborationError(
                f"{self.describe()}: {where}, but its hardware is a single-clock "
                f"module, which cannot cross clocks. Use global_fifo(n) or "
                f"global_async_fifo(n) for a FIFO between clocks.{bare}"
            )
        return self._realize_async(parser_state, wr_clock, rd_clock)

    def _realize_async(self, parser_state, wr_clock, rd_clock):
        """Build this FIFO as clock crossings the back end implements
        (_add_fifo_crossing), one for each stream, and return the two MAINs
        that use them: <key>_FIFO_wr, the wr end, on the write clock, and
        <key>_FIFO_rd, the rd end, on the read clock. A Fifo[T]'s crossing is
        named <key>_FIFO, and an interface's <key>_FIFO_<path of the stream>.
        The words of a reversed stream go in at rd and come out at wr."""
        wr_name, rd_name = f"{self.main_name}_wr", f"{self.main_name}_rd"
        self.main_names = [wr_name, rd_name]
        self.unreset_mains = [
            name
            for name, clock in ((wr_name, wr_clock), (rd_name, rd_clock))
            if not self.holds_in_reset(clock)
        ]
        if self.interface_t is None:
            parts = _pypeline_mod._make_global_fifo_async_parts(
                self.main_name,
                self.bare_name,
                self.ann,
                self.module_globals,
                reserved=parser_state.top_level_module_globals,
            )
            crossing = FifoCrossing(
                self.main_name, self.label_name, self.async_depth(), wr_name, rd_name
            )
            _add_fifo_crossing(
                parser_state,
                self,
                crossing,
                self.data_t,
                self.init.impl,
                (parts.write_stub, parts.read_stub),
            )
            wr_main, rd_main = parts.wr_main, parts.rd_main
        else:
            wr_main, rd_main = self._make_interface_ends(parser_state)
        return [
            LateMain(
                wr_main,
                wr_name,
                wr_clock,
                self.no_added_latency_reason,
                f"{self.describe()}: its write end's MAIN",
            ),
            LateMain(
                rd_main,
                rd_name,
                rd_clock,
                self.no_added_latency_reason,
                f"{self.describe()}: its read end's MAIN",
            ),
        ]

    def _make_interface_ends(self, parser_state):
        """The two MAINs (their hw_funcs) of a Fifo[X_if_t] between two
        clocks, the wr end and the rd end, each a make_interface_fifo_end,
        after adding the crossing of each stream, which both use."""
        from stream.interface_fifo import (
            make_interface_fifo_crossing,
            make_interface_fifo_end,
        )

        crossings = {}
        for path, data_t, reverse in self.streams:
            write_main, read_main = self.main_names[:: -1 if reverse else 1]
            crossing = FifoCrossing(
                "_".join([self.main_name, *(str(t) for t in _safe_path(path))]),
                _pypeline_mod.path_text(self.label_name, path),
                self.async_depth(path),
                write_main,
                read_main,
            )
            made = make_interface_fifo_crossing(crossing.name, data_t)
            _add_fifo_crossing(
                parser_state,
                self,
                crossing,
                data_t,
                self.init.impl,
                (made.write, made.read),
            )
            crossings[path] = made

        def fail(why):
            raise ElaborationError(f"{self.describe()}: {why}")

        mains = []
        for main_name, end in zip(self.main_names, ("wr", "rd")):
            held = main_name not in self.unreset_mains
            module = make_interface_fifo_end(
                self.interface_t, end == "wr", crossings, hold_in_reset=held
            )
            ports = _pypeline_mod._global_inst_ports(
                _pypeline_mod._hardware_func(module), fail
            )
            hardware = (module, ports, {"end_if": (end,)})
            mains.append(self.make_main(parser_state, hardware, main_name))
        return mains

    def words_of(self, path):
        """The words the FIFO of the stream at `path` holds at least."""
        return self.n

    def holds_in_reset(self, clock):
        """Whether its end on `clock` moves no word while that clock is in
        reset (make_interface_fifo_end's hold_in_reset)."""
        return False

    def async_depth(self, path=()):
        """Words the async FIFO's memory holds: n rounded up to a power of
        two, at least 4, the built-in async FIFO's minimum (the back end
        raises it to 16 for xpm_fifo_async)."""
        return 1 << (max(self.words_of(path), 4) - 1).bit_length()


class SplitLinkDecl(GlobalFifoDecl):
    """A link between two parts of the split instance `inst`, on two clocks: a
    global FIFO of the whole interface `interface_t`, with the parts' MAINs at
    its ends wr and rd. Its wire is declared here, not by the design."""

    def __init__(self, parser_state, inst, name, interface_t, words):
        super().__init__(
            f"{inst.key}_{name}",
            f"{inst.bare_name}_{name}",
            _pypeline_mod._InterfaceFifoType(interface_t),
            _GlobalFifoInit("global_fifo", _pypeline_mod.SPLIT_LINK_DEPTH),
            inst.module_globals,
            inst.node,
        )
        self.label_name = f"{inst.label_name}.{name}"
        self.words = words  # stream path -> the words its FIFO must hold
        primaries = _pypeline_mod._clock_primary_resets(_design_clocks(parser_state))
        reset, _policy = _pypeline_mod._global_inst_main_reset(inst.clock, primaries)
        # The instance's clock, if its parts there have a reset
        self.held_clock = None if reset is None else inst.clock
        if self.key in parser_state.global_vars or self.bare_name in (
            self.module_globals
        ):
            raise ElaborationError(
                f"{inst.describe()}: the link '{name}' between its parts needs the "
                f"name '{self.bare_name}', which the design already uses. Rename "
                f"one of them."
            )
        _add_global_wire(
            parser_state,
            self.key,
            self.bare_name,
            self.ann,
            self.module_globals,
            self.loc,
        )
        parser_state.pypeline_global_insts[self.key] = self

    def words_of(self, path):
        return self.words.get(path, self.n)

    def holds_in_reset(self, clock):
        return clock == self.held_clock


class SplitPart:
    """One part of a split instance, as SplitInstDecl.realize builds its MAIN."""

    def __init__(self, name, hardware, clock, ports):
        self.name = name  # its MAIN
        self.hardware = hardware
        self.clock = clock  # the identity of the clock it runs on
        self.ports = ports  # its hardware's (pypeline._global_inst_ports)
        # path in its ports -> what it is joined to: a path in the instance's
        # ports, or (a link's name,). The longest path that fits holds.
        self.joins = {(p.name,): (p.name,) for p in ports}
        self.joined = {}  # the same, as text in the wires (_make_global_inst_main)

    def join_of(self, path):
        """The path in `joins` that holds for `path`, a path in its ports."""
        return next(path[:n] for n in range(len(path), 0, -1) if path[:n] in self.joins)


class SplitLinkEnd(NamedTuple):
    """One end of a link: a whole interface in the ports of a part."""

    part: object  # SplitPart
    path: tuple  # in its ports
    interface: object
    writes: bool  # the interface's forward half comes from the part


class SplitInstDecl(GlobalInstDecl):
    """An Inst[f] whose hardware has a `split`: functions on other clocks than
    its own may use its streams. Like a FIFO's, its MAINs wait for clock
    assignment. Used on one clock it is the Inst[f] it would be without
    `split`. Else `split(far)`, with the clock of each stream used on another
    clock, gives its hardware as parts, each on one clock
    (pypeline.SplitInstPart), joined by links, each a FIFO between clocks
    (SplitLinkDecl).

    Its own clock is the hardware's `clock`, else the one its `clock_port` is
    used on, else its users' one clock (_assign_split_clocks)."""

    def __init__(self, key, bare_name, ann, init, module_globals, node):
        super().__init__(key, bare_name, ann, init, module_globals, node)
        self.clock = None  # its identity, once _assign_split_clocks knows it
        module, ports, _bindings = self.hardware()
        self.fixed_clock = getattr(module, "clock", None)
        self.clock_port = getattr(module, "clock_port", None)
        names = [p.name for p in ports]
        if self.fixed_clock is not None and self.clock_port is not None:
            self._fail("has both a clock and a clock_port; give one")
        if self.fixed_clock is not None and not isinstance(self.fixed_clock, _Clock):
            self._fail(f"has the clock {self.fixed_clock!r}, not a make_clock(...)")
        if self.clock_port is not None and self.clock_port not in names:
            self._fail(
                f"has the clock_port {self.clock_port!r}, which is none of its "
                f"ports: {', '.join(names)}"
            )

    @property
    def joins_clocks(self):
        return self.clock is not None

    def _fail(self, why):
        raise ElaborationError(f"{self.describe()}: its hardware {why}")

    def _path_label(self, path):
        return f"'{_pypeline_mod.path_text(self.label_name, path)}'"

    def check_users(self, parser_state, users, hardware):
        """Check the functions using its wire (see GlobalInstDecl.check_users):
        none drives a leaf the instance drives, each part of its ports is used
        on one clock, and only streams on another than the instance's. Returns
        {path: clock identity} of the parts of its ports that are used."""
        self._check_driven_leaves(users, hardware)
        _module, ports, _bindings = hardware
        used = {}
        for path, port_part in _inst_port_parts(ports).items():
            seen = {}  # clock -> its first user
            for user, accesses in users.items():
                here = _accesses_at(accesses, _safe_path(path))
                if not any(here):
                    continue
                for main in parser_state.global_wire_access[self.key][user].mains:
                    what = f"'{user}' ({_first_access_loc(here)}, in MAIN '{main}')"
                    seen.setdefault(_main_clock(parser_state, main), what)
            if len(seen) > 1:
                (c1, u1), (c2, u2) = sorted(seen.items(), key=str)[:2]
                raise ElaborationError(
                    f"{self.describe()}: {self._path_label(path)} is used on "
                    f"{_clock_str(parser_state, c1)} by {u1} and on "
                    f"{_clock_str(parser_state, c2)} by {u2}. Use each part of its "
                    f"ports on one clock."
                )
            for clock, user in seen.items():
                used[path] = clock
                if clock != self.clock and not port_part.is_stream:
                    raise ElaborationError(
                        f"{self.describe()}: {self._path_label(path)} is used on "
                        f"{_clock_str(parser_state, clock)} by {user}, but the "
                        f"instance runs on {_clock_str(parser_state, self.clock)}, "
                        f"and only a valid/ready stream can cross between clocks."
                    )
        return used

    def realize(self, parser_state, hardware, used):
        """The LateMains of its one MAIN, or of its parts and their links."""
        module, ports, _bindings = hardware
        clocks = {c.identity: c for c in _design_clocks(parser_state)}
        far = {p: clocks[clock] for p, clock in used.items() if clock != self.clock}
        if far:
            parts, words = self._split_parts(module, far)
            links = self._join_parts(parser_state, parts, ports, used, words)
        else:
            parts, links = [SplitPart(self.main_name, module, self.clock, ports)], {}
        late_mains = []
        for name, (writer, reader, words) in links.items():
            link = SplitLinkDecl(parser_state, self, name, writer.interface, words)
            for end, where in (("wr", writer), ("rd", reader)):
                where.part.joined[where.path] = f"{link.bare_name}.{end}"
            late_mains += link._realize_async(
                parser_state, writer.part.clock, reader.part.clock
            )
        self.main_names = [part.name for part in parts]
        self.unreset_mains = [p.name for p in parts if p.clock != self.clock]
        for part in parts:
            main = self.make_main(
                parser_state,
                (part.hardware, part.ports, {}),
                part.name,
                part.joined,
            )
            late_mains.append(
                LateMain(
                    main,
                    part.name,
                    part.clock,
                    self.no_added_latency_reason,
                    f"{self.describe()}: its MAIN",
                )
            )
        return late_mains

    def _split_parts(self, module, far):
        """([SplitPart], {link name: {stream path: words}}): what the hardware's
        split(far) returns."""
        try:
            given = list(module.split(far))
        except Exception as e:
            raise ElaborationError(
                f"{self.describe()}: its split failed: {type(e).__name__}: {e}"
            ) from e
        parts = []
        words = {}
        for g in given:
            if not isinstance(g, _pypeline_mod.SplitInstPart):
                self._fail(f"is split into {g!r}, which is not a SplitInstPart")
            name = self.main_name
            if g.name is not None:
                name = (
                    _sanitize_vhdl_name(f"{self.key}_{g.name}") + self.ann.main_suffix
                )
            what = f"has the part '{name}', which"
            if name in {part.name for part in parts}:
                self._fail(f"{what} has the name of another part")
            fn = _pypeline_mod._hardware_func(g.hardware)
            if fn is None:
                self._fail(f"{what} is no hardware function but {g.hardware!r}")
            ports = _pypeline_mod._global_inst_ports(
                fn, lambda why: self._fail(f"{what} can't be a part: {why}")
            )
            if not isinstance(g.clock, (_Clock, type(None))):
                self._fail(f"{what} has the clock {g.clock!r}, not a make_clock(...)")
            clock = self.clock if g.clock is None else g.clock.identity
            part = SplitPart(name, g.hardware, clock, ports)
            part.joins.update((_path(p), _path(to)) for p, to in g.ports.items())
            parts.append(part)
            for stream, n in g.depths.items():
                link, *path = _path(stream)
                if isinstance(n, bool) or not isinstance(n, int) or n < 1:
                    self._fail(
                        f"{what} gives '{_pypeline_mod.path_text(link, path)}' the "
                        f"depth {n!r}, not a number of words"
                    )
                words.setdefault(link, {})[tuple(path)] = n
        return parts, words

    def _join_parts(self, parser_state, parts, ports, used, words):
        """Join each stream and plain value in the ports of `parts` to the one
        it is in the instance's `ports`, or to a link, filling
        SplitPart.joined. Each of the instance's must be in one part, on the
        clock it is used on (`used`). Returns the links, {name: (the
        SplitLinkEnd that writes, the one that reads, {stream path: words})}."""
        instance_parts = _inst_port_parts(ports)
        owners = {}  # path in the instance's ports -> SplitPart
        link_ends = {}  # link name -> [SplitLinkEnd]
        for part in parts:
            unused = set(part.joins)
            for path, port_part in _inst_port_parts(part.ports).items():
                join = part.join_of(path)
                unused.discard(join)
                to = part.joins[join]
                where = (
                    f"has the part '{part.name}' with "
                    f"'{_pypeline_mod.path_text(path[0], path[1:])}' joined to "
                    f"{self._path_label(to + path[len(join):])}, which"
                )
                if to[0] not in {p.name for p in ports}:
                    if len(to) > 1:
                        self._fail(f"{where} is in none of its ports")
                    ends = link_ends.setdefault(to[0], [])
                    if (part, join) not in [(end.part, end.path) for end in ends]:
                        ends.append(self._link_end(part, join, where))
                    continue
                to += path[len(join) :]
                whole = instance_parts.get(to)
                if whole is None:
                    self._fail(f"{where} is no stream or value of its ports")
                if not _same_port_part(port_part, whole):
                    self._fail(f"{where} has another type or runs the other way")
                if to in owners:
                    self._fail(f"{where} '{owners[to].name}' has too")
                owners[to] = part
                clock = used.get(to, part.clock)
                if clock != part.clock:
                    self._fail(
                        f"{where} is used on {_clock_str(parser_state, clock)}, but "
                        f"the part runs on {_clock_str(parser_state, part.clock)}"
                    )
                part.joined[path] = _pypeline_mod.path_text(self.bare_name, to)
            unused -= {(p.name,) for p in part.ports}
            if unused:
                path = min(unused, key=str)
                self._fail(
                    f"has the part '{part.name}', which has no "
                    f"'{_pypeline_mod.path_text(path[0], path[1:])}' in its ports to join"
                )
        for path in instance_parts:
            if path not in owners:
                self._fail(f"is split into parts without {self._path_label(path)}")
        for name in words:
            if name not in link_ends:
                self._fail(f"has no link '{name}' between its parts to give a depth")
        return {
            name: self._check_link(name, ends, words.get(name, {}))
            for name, ends in link_ends.items()
        }

    def _link_end(self, part, path, where):
        """The SplitLinkEnd at `path` in the ports of `part`."""
        port = next(p for p in part.ports if p.name == path[0])
        interface, reverse = port.interface, False
        if interface is not None:
            interface, reverse = _pypeline_mod.interface_at(interface, path[1:])
        if not getattr(interface, "_pypeline_is_interface", False):
            self._fail(f"{where} is none of its ports, and a link joins an interface")
        return SplitLinkEnd(part, path, interface, port.is_input == reverse)

    def _check_link(self, name, ends, words):
        """(the SplitLinkEnd that writes, the one that reads, words) of a link."""
        where = f"has the link '{name}', which is none of its ports,"
        if sorted(end.writes for end in ends) != [False, True]:
            listed = ", ".join(f"'{end.part.name}'" for end in ends)
            self._fail(
                f"{where} in {listed}; it needs two ends, one part that gives the "
                f"interface and one that takes it"
            )
        reader, writer = sorted(ends, key=lambda end: end.writes)
        if not _pypeline_mod._same_interface(writer.interface, reader.interface):
            self._fail(f"{where} with a different interface at each end")
        if writer.part.clock == reader.part.clock:
            self._fail(f"{where} between two parts on one clock; make them one part")
        try:
            streams = _pypeline_mod.interface_streams(writer.interface)
        except TypeError as e:
            self._fail(f"{where} between two clocks, but {e}")
        unknown = set(words) - {path for path, _data_t, _reverse in streams}
        if unknown:
            stream = _pypeline_mod.path_text(name, min(unknown, key=str))
            self._fail(f"{where} without a stream '{stream}' to give a depth")
        return writer, reader, words


def _path(path):
    """A path in a SplitInstPart: a path of one name may be that name."""
    return (path,) if isinstance(path, str) else tuple(path)


def _inst_port_parts(ports):
    """{field/index path in an instance's wire: pypeline.InterfacePart} of each
    stream and plain value in its ports. `reversed` is True for what leaves
    the instance."""
    parts = {}
    for p in ports:
        if p.interface is None:
            whole = _pypeline_mod.InterfacePart((), p.wire_t, False, False)
            inner = [whole]
        else:
            inner = _pypeline_mod.interface_parts(p.interface)
        for part in inner:
            path = (p.name, *part.path)
            parts[path] = part._replace(path=path, reversed=part.reversed == p.is_input)
    return parts


def _same_port_part(a, b):
    """Whether two InterfaceParts are of one type and direction."""

    def what(part):
        return _pypeline_mod._ctype_str(part.type), part.is_stream, part.reversed

    return what(a) == what(b)


def _accesses_at(accesses, path):
    """The accesses, ({path: loc} written, {path: loc} read), that touch `path`."""
    return [
        {
            p: loc
            for p, loc in records.items()
            if LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(p, path)
        }
        for records in accesses
    ]


def _add_fifo_crossing(parser_state, decl, crossing, data_t, impl, functions):
    """Register the FifoCrossing `crossing` of `decl`, a FIFO of data_t
    between two clocks that the back end implements, as PipelineC's
    GLOBAL_STREAM_FIFO: a ClkCrossVarInfo, and a global var T[depth] giving
    the back end its data type and depth. `functions` are its write and read
    functions, <name>_WRITE_1 and <name>_READ_1 (a factory's with a digest
    after it), elaborated here and tagged before any use of them is
    elaborated (each use's CLOCK_ENABLE port depends on the tag)."""
    name = crossing.name
    for marker in ("_READ", "_WRITE"):
        if marker in name:
            raise ElaborationError(
                f"{decl.describe()}: an async FIFO's name may not contain "
                f"'{marker}' (its clock crossing, '{name}', is found by "
                f"its functions' names, <name>_WRITE_1 and <name>_READ_1). "
                f"Rename it."
            )
    if name in parser_state.global_vars or name in decl.main_names:
        raise ElaborationError(
            f"{decl.describe()}: the FIFO of '{crossing.label}' is named '{name}' "
            f"in the hardware, which already is the name of something else there. "
            f"Rename one of them."
        )
    write_read_funcs = []
    for function, function_name in zip(
        functions, (f"{name}_WRITE_1", f"{name}_READ_1")
    ):
        _check_function_name_free(
            parser_state, function_name, f"{decl.describe()}: its crossing function"
        )
        logic = _elaborate_function(
            parser_state, function, function_name, _context_values(parser_state)
        )
        logic.is_clock_crossing = True
        # Never sliced or synthesized alone: the clk_cross entity is its hardware
        logic.uses_nonvolatile_state_regs = True
        write_read_funcs.append(logic.func_name)
    info = LOGIC.ClkCrossVarInfo()
    info.flow_control = True
    info.write_read_funcs = tuple(write_read_funcs)
    info.write_read_main_funcs = ({crossing.write_main}, {crossing.read_main})
    info.write_read_sizes = (1, 1)
    info.async_impl = impl
    parser_state.clk_cross_var_info[name] = info
    var_info = LOGIC.VariableInfo()
    var_info.name = name
    var_info.type_name = (
        f"{_inner_ctype_to_str(data_t, parser_state)}[{crossing.depth}]"
    )
    parser_state.global_vars[name] = var_info
    decl.crossings.append(crossing)


def _global_wire_declarations(tree, module_globals, declared):
    """Yield (node, annotation) for each module-scope global declaration.

    A declaration nested in a module-level block (see _module_level_statements)
    counts only if its name is in `declared`, the module's live annotations,
    which hold only the declarations that ran; the block's condition is never
    re-evaluated. Every declaration takes its type from the live annotation.
    The source node supplies the location and the initializer form. When a
    conditional name has several source sites, their annotations are evaluated
    to select the site."""
    eval_ns = {**module_globals}

    def evaluate(node):
        try:
            return eval(
                compile(ast.Expression(body=node.annotation), "<wire_ann>", "eval"),
                eval_ns,
            )
        except Exception:
            return None

    nodes = []
    candidates = {}
    for node, conditional in _module_level_statements(tree, ast.AnnAssign):
        if not isinstance(node.target, ast.Name):
            continue
        if conditional:
            if not node.simple or node.target.id not in declared:
                continue
            candidates.setdefault(node.target.id, [])
        nodes.append(node)

    for node in nodes:
        if node.target.id in candidates:
            candidates[node.target.id].append(node)

    for name, choices in candidates.items():
        ann = declared[name]
        if not isinstance(ann, (_WireType, _InputType, _OutputType)):
            candidates[name] = None
            continue
        if len(choices) > 1:
            # Annotation wrappers are rebuilt by subscription. Compare their
            # fields (including clock markers and instance targets), not
            # identity, then their printed form: an array type is a new object
            # on every subscription (uint8_t[4] != uint8_t[4]).
            evaluated = [(node, evaluate(node)) for node in choices]
            evaluated = [(n, v) for n, v in evaluated if type(v) is type(ann)]
            matches = [n for n, v in evaluated if vars(v) == vars(ann)] or [
                n for n, v in evaluated if str(v) == str(ann)
            ]
            choices = matches or choices
            # The live type is authoritative even when a type alias has since
            # been rebound. Tied source sites can supply the same initializer
            # check, but a binding alone cannot identify who assigned it.
            has_initializer = choices[0].value is not None
            if any((node.value is not None) != has_initializer for node in choices):
                locations = ", ".join(_decl_loc_str(module_globals, n) for n in choices)
                raise ElaborationError(
                    f"Cannot identify the initializer for conditional global '{name}' "
                    f"({locations}): matching declarations mix bare and initialized "
                    "forms. Declare it with the same form in every branch, or "
                    "use a different name in each."
                )
        candidates[name] = choices[0]

    for node in nodes:
        name = node.target.id
        if name not in candidates or node is candidates[name]:
            yield node, declared.get(name)


def _add_global_wire(parser_state, key, name, ann, module_globals, loc):
    """Add a global wire, declared with the annotation `ann` as `name` in the
    module of `module_globals`, to the design under the key `key`. Returns its
    VariableInfo."""
    var_info = LOGIC.VariableInfo()
    var_info.name = key
    var_info.type_name = _inner_ctype_to_str(ann.inner_ctype, parser_state)
    # Inside a pipelined function a global is aligned with that function's
    # args/return unless declared Wire[T, VOLATILE] (AUTO_PIPELINE.GLOBAL_WIRE_TIMING)
    var_info.pipeline_timing = (
        "volatile" if getattr(ann, "volatile", False) else "aligned"
    )
    parser_state.global_vars[key] = var_info
    parser_state.pypeline_global_wire_names[key] = (
        f"{module_globals['__name__']}.{name}"
    )
    parser_state.pypeline_wire_decls[key] = WireDecl(ann, name, loc)
    if getattr(ann, "is_async", False):
        # Readable on other clocks: no clock inference through it, and the
        # VHDL writer's shared-global clock check skips it
        parser_state.async_wires.add(key)
    # (declaring module, Python name) -> key: a bare name only means this
    # wire inside the module that declares it (see
    # FuncElaborator._resolve_global_wire). Every resolver is handed the
    # Python name, never the VHDL-safe one.
    parser_state.pypeline_module_wire_keys[(module_globals["__name__"], name)] = key
    parser_state.pypeline_module_wire_names.add(name)
    parser_state.pypeline_wire_module_names.add(module_globals["__name__"])
    return var_info


def _discover_global_wires(tree, module_globals, parser_state, name_prefix=None):
    """Scan module-scope annotations for global wires and ports.
    Populates parser_state.global_vars with a VariableInfo per wire.
    A Wire[T] initializer can bind a clock or reset.
    An Inst[f] is a compound wire of f's ports, with no initializer, and a
    Fifo[T] one that must have one, its hardware; each also goes into
    parser_state.pypeline_global_insts (a GlobalInstDecl / GlobalFifoDecl).
    Only declarations are recorded here: ELABORATE_LIVE_ROOTS runs this too,
    and must not register MAINs (PARSE_FILE Step 6.1 registers Inst MAINs).

    name_prefix: if given, registers wires as "{name_prefix}_{bare_name}" to allow
    multiple imported design files to share the same parser_state without collisions.
    """
    declared = _pypeline_mod._module_annotations(module_globals)
    for node, ann_val in _global_wire_declarations(tree, module_globals, declared):
        if isinstance(ann_val, _FifoType):
            kind = "Fifo"
        elif isinstance(ann_val, _InstType):
            kind = "Inst"
        elif isinstance(ann_val, _WireType):
            kind = "Wire"
        elif isinstance(ann_val, _InputType):
            kind = "Input"
        elif isinstance(ann_val, _OutputType):
            kind = "Output"
        else:
            continue
        clock_binding = None
        reset_binding = None
        fifo_init = None
        if kind == "Fifo":
            # A Fifo[T]'s initializer is its hardware, never optional
            fifo_init = module_globals.get(node.target.id)
            if node.value is None or not (
                isinstance(fifo_init, _GlobalFifoInit) or callable(fifo_init)
            ):
                raise ElaborationError(
                    f"Global Fifo '{node.target.id}' "
                    f"({_decl_loc_str(module_globals, node)}) needs its FIFO "
                    f"hardware as the initializer: "
                    f"'{node.target.id}: {ann_val} = global_fifo(n)', "
                    f"global_sync_fifo(n), or a single-clock stream module such "
                    f"as make_stream_fifo(T, n)"
                )
        elif kind == "Inst" and node.value is not None:
            raise ElaborationError(
                f"Global instance '{node.target.id}' "
                f"({_decl_loc_str(module_globals, node)}) takes no initializer: "
                f"write '{node.target.id}: {ann_val}'"
            )
        elif node.value is not None and isinstance(
            module_globals.get(node.target.id), _Reset
        ):
            reset_binding = module_globals[node.target.id]
            if kind not in ("Input", "Wire"):
                raise ElaborationError(
                    f"Global {kind} '{node.target.id}' "
                    f"({_decl_loc_str(module_globals, node)}) cannot carry a "
                    f"reset: bind make_reset() to an Input (a top-level pin) or a "
                    f"Wire (driven by one MAIN)"
                )
            if ann_val.is_async or ann_val.clock is not None or getattr(
                ann_val, "volatile", False
            ):
                raise ElaborationError(
                    f"Global {kind} '{node.target.id}' "
                    f"({_decl_loc_str(module_globals, node)}) carries a reset: "
                    f"it takes no ASYNC, VOLATILE or clock marker. A reset is "
                    f"synchronous to the clock of each MAIN it resets; "
                    f"synchronize an asynchronous source in a MAIN on that clock "
                    f"and bind make_reset() to the Wire it drives."
                )
        elif node.value is not None:
            maybe_clock = module_globals.get(node.target.id)
            if isinstance(maybe_clock, _Clock):
                clock_binding = maybe_clock
                if kind == "Output":
                    raise ElaborationError(
                        f"Global Output '{node.target.id}' cannot be bound to a "
                        f"clock -- a clock net must have exactly one driver, "
                        f"which an Output (a top-level design output, driven from "
                        f"inside the design) does not model. Use Wire or Input."
                    )
                if ann_val.is_async or ann_val.clock is not None:
                    raise ElaborationError(
                        f"Global {kind} '{node.target.id}' "
                        f"({_decl_loc_str(module_globals, node)}) carries the clock "
                        f"{clock_binding.port_name}: it takes no ASYNC or clock "
                        f"marker"
                    )
            else:
                raise ElaborationError(
                    f"Global {kind} '{node.target.id}' cannot have an initializer"
                )
        # Wire[SomeInterface] (the bare @interface class, not .fwd_t/.fb_t/
        # .stream_t) is sugar for Wire[SomeInterface.wire_t] -- a flat,
        # non-directional struct (Feedback[T] fields unwrapped to plain T)
        # that gets full flattened multi-writer support for free, since it's
        # an ordinary @struct once derived; an array of an interface is the
        # same-shaped array of its .wire_t. Only Wire gets this sugar: a
        # bare interface as a chip-boundary Input/Output isn't a use case
        # that's come up yet.
        inner_ctype = _pypeline_mod._wire_ann_inner_ctype(ann_val)
        if inner_ctype is not ann_val.inner_ctype:
            ann_val = copy.copy(ann_val)
            ann_val.inner_ctype = inner_ctype
        # Mirrors _elab_ann_assign's local-variable ban on .fwd_t/.fb_t: a
        # global Wire/Input/Output is not itself a paired-port-pairing
        # construct -- Wire is plain internal wiring, and Input/Output are
        # single flattened top-level chip signals -- so none of them ever
        # need (or should imply) the .fwd_t/.fb_t pairing. Use .stream_t plus
        # a separate ready/valid Wire/Input/Output, and construct
        # '.fwd_t'/'.fb_t' inline only at a real port crossing. An array's leaf
        # element, at any depth.
        owning_if_t = _interface_half_owner(ann_val.inner_ctype)
        if owning_if_t is not None:
            raise ElaborationError(
                f"Global {kind} '{node.target.id}' cannot use an @interface's "
                f"'.fwd_t'/'.fb_t' port-pairing type -- a global {kind} is not "
                f"itself a paired port-pairing construct, so it never needs (or "
                f"should imply) pairing. Use '{owning_if_t.__name__}.stream_t' "
                f"instead (plus a separate {kind}[uint1_t] for the ready/valid "
                f"half you actually need), and construct the '.fwd_t'/'.fb_t' "
                f"value inline only at the point it meets a real port."
            )
        # A global holding a whole interface is named like a port
        if kind in ("Wire", "Input", "Output"):
            _pypeline_mod.lint_global_interface_name(
                kind, node.target.id, ann_val.inner_ctype, module_globals, node.lineno
            )
        bare_name = node.target.id
        safe_name = _sanitize_vhdl_name(bare_name)
        if safe_name != bare_name:
            if kind in ("Input", "Output"):
                raise ElaborationError(
                    f"Global {kind} name '{bare_name}' is not a valid VHDL identifier. "
                    f"Rename to '{safe_name}' — VHDL identifiers may not start or end "
                    f"with underscores, contain consecutive underscores, or be reserved "
                    f"words. Input/Output names must match constraint files exactly."
                )
            else:
                print(
                    f"PY_TO_LOGIC warning: global Wire '{bare_name}' is not a legal "
                    f"VHDL identifier; auto-mangled to '{safe_name}'",
                    file=sys.stderr,
                )
                bare_name = safe_name
        # I/O ports are boundary signals — globally unique, no module prefix.
        # Wire[T] gets the namespace-isolating prefix to avoid collisions.
        if kind in ("Input", "Output"):
            reg_name = bare_name
            if reg_name in parser_state.global_vars:
                raise ElaborationError(
                    f"Duplicate I/O port name '{bare_name}' — "
                    f"Input/Output names must be globally unique across all imported files"
                )
        else:
            reg_name = f"{name_prefix}_{bare_name}" if name_prefix else bare_name
        loc = _decl_loc_str(module_globals, node)
        var_info = _add_global_wire(
            parser_state, reg_name, node.target.id, ann_val, module_globals, loc
        )
        if isinstance(module_globals.get(node.target.id), (_Reset, _Clock)):
            parser_state.pypeline_bound_module_wire_names.add(node.target.id)
        if kind == "Input":
            parser_state.input_wires.add(reg_name)
        elif kind == "Output":
            parser_state.output_wires.add(reg_name)
        elif kind == "Fifo":
            parser_state.pypeline_global_insts[reg_name] = GlobalFifoDecl(
                reg_name, node.target.id, ann_val, fifo_init, module_globals, node
            )
        elif kind == "Inst":
            splits = getattr(ann_val.module, "split", None) is not None
            parser_state.pypeline_global_insts[reg_name] = (
                SplitInstDecl if splits else GlobalInstDecl
            )(reg_name, node.target.id, ann_val, None, module_globals, node)
        if clock_binding is not None:
            if var_info.type_name != "uint1_t":
                raise ElaborationError(
                    f"Global {kind} '{bare_name}' bound to the clock "
                    f"{clock_binding.port_name} must be uint1_t, got "
                    f"{var_info.type_name}"
                )
            dupes = [
                w
                for w, m in parser_state.clk_mhz.items()
                if (m, parser_state.clk_group.get(w)) == clock_binding.identity
            ]
            if dupes:
                raise ElaborationError(
                    f"Global {kind} '{bare_name}' and {dupes} are both bound to "
                    f"the clock {clock_binding.port_name}: a clock has one pin or "
                    f"wire. Two clocks of one rate need names: "
                    f"make_clock({clock_binding.mhz}, name=...)."
                )
            parser_state.clk_mhz[reg_name] = clock_binding.mhz
            if clock_binding.name is not None:
                parser_state.clk_group[reg_name] = clock_binding.name
            parser_state.pypeline_wire_decls[reg_name] = parser_state.pypeline_wire_decls[
                reg_name
            ]._replace(binding=clock_binding)
        if reset_binding is not None:
            if var_info.type_name != "uint1_t":
                raise ElaborationError(
                    f"Global {kind} '{bare_name}' "
                    f"({_decl_loc_str(module_globals, node)}) carries a reset "
                    f"and must be uint1_t, got {var_info.type_name}"
                )
            for other_key, other in parser_state.pypeline_resets.items():
                if other.reset is reset_binding:
                    raise ElaborationError(
                        f"The reset {reset_binding!r} is bound twice: to "
                        f"'{other.bare_name}' ({other.loc}) and to '{bare_name}' "
                        f"({_decl_loc_str(module_globals, node)}). Bind each "
                        f"make_reset() once."
                    )
            parser_state.pypeline_resets[reg_name] = ResetDecl(
                reset_binding, kind, bare_name, _decl_loc_str(module_globals, node)
            )
    # The Python names of the clocks this module makes or imports, for messages
    # and the crossing report: the first name found for each clock (a pin or
    # wire bound to a clock is named after the pin, not the clock)
    for name, value in module_globals.items():
        if isinstance(value, _Clock) and not name.startswith("_") and name not in declared:
            parser_state.pypeline_clock_names.setdefault(value.identity, name)
        # Every clock object, so a make_clock(rate, reset=) that no MAIN names
        # still gives @MAIN(rate), the same clock, its primary reset
        if isinstance(value, _Clock) and all(
            value is not c for c in parser_state.pypeline_module_clocks
        ):
            parser_state.pypeline_module_clocks.append(value)


# ─────────────────────────────────────────────
# LogicInstLookupTable population (recursive)
# ─────────────────────────────────────────────


def _walk_instances(prefix, logic, parser_state):
    for inst_name, inst_func_name in logic.submodule_instances.items():
        inst_key = f"{prefix}{LOGIC.SUBMODULE_MARKER}{inst_name}"
        if inst_func_name in parser_state.FuncLogicLookupTable:
            inst_logic = parser_state.FuncLogicLookupTable[inst_func_name]
        else:
            inst_logic = LOGIC.BUILD_C_BUILT_IN_SUBMODULE_FUNC_LOGIC(
                logic, inst_name, parser_state
            )
            parser_state.FuncLogicLookupTable[inst_logic.func_name] = inst_logic
        parser_state.LogicInstLookupTable[inst_key] = inst_logic
        parser_state.FuncToInstances.setdefault(inst_logic.func_name, set()).add(
            inst_key
        )
        # print(f"  inst: {inst_key} -> {inst_logic.func_name}")
        _walk_instances(inst_key, inst_logic, parser_state)


def _eval_annotation_type(annotation, eval_ns):
    """Evaluate an AST annotation expression against eval_ns.
    Returns (True, value) on success, (False, None) if it couldn't be
    evaluated at all (unresolvable name, syntax eval() doesn't support, etc).
    """
    try:
        expr = ast.Expression(body=annotation)
        ast.fix_missing_locations(expr)
        return True, eval(compile(expr, "<annotation>", "eval"), eval_ns)
    except Exception:
        return False, None


def _is_real_hw_ctype(value):
    """True if a live Python value is an actual Pypeline hardware type: a
    scalar ctype (uintN_t/intN_t, or an array thereof -- _make_ctype's
    _CTypeMeta classes carry _ctype_name), an @struct NamedTuple (carries
    _pypeline_ctype_name), or an @enum IntEnum (carries _pypeline_is_enum).
    False for a plain Python type (str, int, an undecorated dataclass) that
    merely has *a* type annotation -- see _is_hardware_func.
    """
    return (
        hasattr(value, "_ctype_name")
        or hasattr(value, "_pypeline_ctype_name")
        or getattr(value, "_pypeline_is_enum", False)
    )


def _is_hardware_func(func_def, eval_ns=None):
    """True if this function should be hardware-elaborated.
    Pure Python elaboration-time helpers like sum_widths(n, m) have no type
    annotations and should not be treated as hardware functions.

    Without eval_ns: purely syntactic -- true if there's a return annotation
    or any typed argument (the original check; still used wherever a live
    namespace to evaluate annotations against isn't available).

    With eval_ns: additionally requires that *some* annotation actually
    evaluates (see _eval_annotation_type) to a genuine Pypeline hardware type
    (_is_real_hw_ctype) rather than merely being present -- a plain Python
    type annotation (str, int, an undecorated dataclass like a shared VGA
    timing library's plain-Python `VgaTimingSpec` config type) no longer
    counts by itself. Falls back to the purely syntactic check if every
    annotation present fails to evaluate at all (as opposed to evaluating
    successfully to a non-hardware type) -- an eval failure isn't evidence
    either way, so this doesn't regress the syntactic check's existing
    permissiveness for whatever case isn't anticipated here.

    This distinction only matters once a file can be discovered without ever
    being deliberately, directly compiled by the user as hardware (e.g. a
    shared library reached transitively via ast.ImportFrom-following -- see
    _process_imports): such a file's plain-Python, non-hardware
    elaboration-time helpers/factories must not be mistaken for hardware
    functions just because they happen to have type annotations too.
    """
    all_args = (
        func_def.args.posonlyargs + func_def.args.args + func_def.args.kwonlyargs
    )
    arg_anns = [a.annotation for a in all_args if a.annotation is not None]
    anns = ([func_def.returns] if func_def.returns is not None else []) + arg_anns
    if not anns:
        return False
    if eval_ns is None:
        return True
    live_func = eval_ns.get(func_def.name)
    type_params = getattr(live_func, "__type_params__", ())
    if type_params:
        eval_ns = dict(eval_ns)
        eval_ns.update({param.__name__: param for param in type_params})
    saw_eval_success = False
    for ann in anns:
        ok, value = _eval_annotation_type(ann, eval_ns)
        if ok:
            saw_eval_success = True
            if _is_real_hw_ctype(value):
                return True
    return not saw_eval_success


def _register_pipeline_latency(parser_state, name, func):
    ram = getattr(func, "_auto_pipeline_ram", None)
    if ram is not None:
        if not hasattr(parser_state, "auto_pipeline_rams"):
            parser_state.auto_pipeline_rams = {}
        parser_state.auto_pipeline_rams[name] = ram
    cycles = getattr(func, "_pipeline_latency", None)
    if cycles is None:
        return
    previous = parser_state.func_fixed_latency.setdefault(name, cycles)
    if previous != cycles:
        raise ElaborationError(
            f"Conflicting pipeline_latency declarations for {name}: "
            f"{previous} and {cycles}"
        )


def _build_inst_lookup(parser_state, mains=None):
    """Walk the instance tables from each MAIN (default: every MAIN)."""
    for main_name in parser_state.main_mhz if mains is None else mains:
        main_logic = parser_state.FuncLogicLookupTable[main_name]
        parser_state.LogicInstLookupTable[main_name] = main_logic
        parser_state.FuncToInstances.setdefault(main_logic.func_name, set()).add(
            main_name
        )
        _walk_instances(main_name, main_logic, parser_state)


def _context_values(parser_state, clock=None, main_name=None):
    """The Python values bound to one hardware body's elaboration context."""
    part, syn_tool = parser_state.pypeline_context_target
    if clock is None and main_name is not None:
        clock = parser_state.pypeline_context_main_clocks.get(main_name)
    if isinstance(clock, _Clock):
        clock = clock.identity
    return {
        "clock": clock,
        "part": part,
        "syn_tool": syn_tool,
        "is_sim": parser_state.pypeline_context_is_sim,
    }


def _check_function_name_free(parser_state, name, owner):
    """Raise when a function of the design already has the hardware name
    `name`, compared ignoring case as VHDL does, of `owner`, which the
    compiler is about to elaborate."""
    clash = [
        f for f in parser_state.FuncLogicLookupTable if f.lower() == name.lower()
    ]
    if clash:
        raise ElaborationError(
            f"{owner} is named '{name}', which the design's function "
            f"'{clash[0]}' already uses. Rename one of them."
        )


def _elaborate_function(parser_state, fn, name, context_values, key=None):
    """Elaborate the live hw_func `fn`, which no design function uses yet, for
    the compiler: under the table key its uses would give it, or `key`."""
    source = inspect.unwrap(fn)
    dummy = ast.parse(f"def {name}(): pass").body[0]
    elab = FuncElaborator(
        dummy,
        parser_state,
        inspect.getsourcefile(source),
        source.__globals__,
        context_values=context_values,
    )
    return elab._elaborate_live_func(name, fn, key=key)


def _elaborate_main(parser_state, fn, name, owner, context_values):
    """Elaborate the hw_func `fn` as the @MAIN entity `name`: its Logic is
    keyed `name`, whatever key its function would otherwise get (a factory
    closure's canonical name, a top-level def's own name). For every MAIN
    PARSE_FILE Step 7 does not elaborate as a top-level def: Step 7.2's
    registered MAINs, _add_late_mains and ELABORATE_LIVE_ROOTS.

    `owner` names the MAIN in the error for a name some other function
    already has (_check_function_name_free). `context_values` are the context
    its body is elaborated with: each caller knows the clock, and a late MAIN
    is a plain function, not a registered @MAIN."""
    _check_function_name_free(parser_state, name, owner)
    logic = _elaborate_function(parser_state, fn, name, context_values, key=name)
    assert logic.func_name == name, (logic.func_name, name)
    return logic


# Operator registrations scoped to a function (register_operator(...,
# scope=f)) that _elaborate_live_func has pushed, innermost last: [f, what
# pypeline._push_scoped_registrations(f) returned].
_active_scopes = []


def _queued_top_level_def(parser_state, hw_name, *funcs):
    """Whether hw_name is a top-level def Step 7 has yet to elaborate whose
    module binds its name to one of funcs (the callable a call reached)."""
    entry = parser_state.pypeline_unelaborated_defs.get(hw_name)
    return entry is not None and entry[2].get(entry[0].name) in funcs


def _check_not_recursive(parser_state, hw_name, node):
    """Raise if hw_name is a top-level def being elaborated, which a call in
    its own body (or in a callee's) reaches again."""
    stack = parser_state.pypeline_elaborating_defs
    if hw_name in stack:
        cycle = " -> ".join(stack[stack.index(hw_name) :] + [hw_name])
        raise ElaborationError(
            f"recursive call to '{hw_name}' ({cycle}): a hardware function "
            "cannot call itself, directly or through other functions",
            node,
        )


def _elaborate_top_level_def(parser_state, hw_name):
    """PARSE_FILE Step 7 for one top-level def of a discovered file: elaborate
    it from parser_state.pypeline_unelaborated_defs, which it leaves, and
    replace its Step 6 stub in FuncLogicLookupTable. Step 7 calls it in source
    order; FuncElaborator calls it first for a callee defined later than its
    caller, whose table entry is still the stub with no ports.

    The def leaves pypeline_unelaborated_defs before its body is elaborated
    and is on pypeline_elaborating_defs while it is, so a recursive call
    raises (_check_not_recursive) instead of elaborating it again. The
    caller's scoped operator registrations are suspended meanwhile, so the
    def gets the operators it gets in its own turn."""
    node, file_path, fglobals, mod_prefix, is_main = (
        parser_state.pypeline_unelaborated_defs.pop(hw_name)
    )
    live_func = fglobals.get(node.name)
    parser_state.pypeline_context_fields_used.update(
        parser_state.pypeline_context_analysis.fields(live_func)
    )
    print(f"  elaborating func: {hw_name}")
    body_context = (
        _context_values(
            parser_state,
            live_func._pypeline_main.clock,
            main_name=hw_name,
        )
        if is_main
        else None
    )
    suspended = _active_scopes[:]
    for _, saved in reversed(suspended):
        _pypeline_mod._pop_scoped_registrations(saved)
    _active_scopes.clear()
    parser_state.pypeline_elaborating_defs.append(hw_name)
    try:
        elab = FuncElaborator(
            node,
            parser_state,
            file_path,
            fglobals,
            module_prefix=mod_prefix,
            context_values=body_context,
        )
        logic = elab.elaborate()
    finally:
        parser_state.pypeline_elaborating_defs.pop()
        _active_scopes[:] = suspended
        for scope in suspended:
            scope[1] = _pypeline_mod._push_scoped_registrations(scope[0])
    parser_state.FuncLogicLookupTable[hw_name] = logic
    if getattr(live_func, "_is_func_wires_pragma", False):
        parser_state.func_marked_wires.add(hw_name)
    if is_main:
        _set_main_clock(
            parser_state,
            hw_name,
            _clock_identity(live_func._pypeline_main.clock),
        )
    return logic


def _elaborate_registered_mains(parser_state, elaborated_ids, files_to_elaborate):
    """PARSE_FILE Step 7.2: elaborate, in registration order, each registered
    @MAIN that Step 7 did not elaborate as a top-level def of a discovered
    file -- one made by a factory or in a loop, a generated one, one renamed
    with name=, or a plain def passed to MAIN() -- under its MAIN name
    (_elaborate_main), and give it its rate. The registry is read now, not
    at Step 3, so MAINs registered while global declarations are discovered
    are included.

    Two @MAINs with one name are an ElaborationError naming both. So is a
    @MAIN whose own function is in a module that holds hardware content
    (_module_has_explicit_pypeline_content) but that discovery did not follow
    -- imported only inside a function body, say: native sim would run it,
    but the hardware knows neither that module's wires nor its names. A pure
    factory module needs no discovery; its closures are elaborated on demand
    anyway."""
    registered = _pypeline_mod.HARDWARE_MAINS()
    duplicate = _pypeline_mod._duplicate_main_names(registered)
    if duplicate is not None:
        raise ElaborationError(duplicate)
    discovered = {fglobals.get("__name__") for _, _, fglobals, _ in files_to_elaborate}
    for fn in registered:
        if id(fn) in elaborated_ids:
            continue
        info = fn._pypeline_main
        module = sys.modules.get(fn.__module__)
        if fn.__module__ not in discovered and module is not None:
            src = getattr(module, "__file__", None) or ""
            tree = (
                ast.parse(READ_SOURCE_TEXT(src))
                if src.endswith(".py") and os.path.isfile(src)
                else ast.Module(body=[], type_ignores=[])
            )
            if _module_has_explicit_pypeline_content(module, tree):
                raise ElaborationError(
                    f"@MAIN '{info.name}' ({info.origin}), the function "
                    f"'{fn.__module__}.{fn.__qualname__}' "
                    f"({inspect.getsourcefile(inspect.unwrap(fn))}), was "
                    f"registered when the design ran (native sim would run it) "
                    f"but its module was never discovered as hardware. Hardware "
                    f"discovery follows module-level `import` / `from ... import` "
                    f"statements, including ones inside module-level if/try "
                    f"blocks -- not imports inside a function body. Import that "
                    f"module at module level in a design file."
                )
        print(f"  elaborating func: {info.name}")
        _elaborate_main(
            parser_state,
            fn,
            info.name,
            f"The @MAIN made at {info.origin}",
            _context_values(parser_state, info.clock, main_name=info.name),
        )
        _set_main_clock(parser_state, info.name, _clock_identity(info.clock))


class LateMain(NamedTuple):
    """One MAIN the compiler adds after clock assignment (_add_late_mains)."""

    fn: object  # its hw_func
    name: str  # its MAIN name
    clock: tuple  # the identity (mhz, name) of the clock it runs on
    reason: str  # its func_no_added_latency reason
    owner: str  # what made it, for messages: "global FIFO rx [top.py:14]: its ..."


def _add_late_mains(parser_state, late_mains):
    """Add MAINs after clock assignment, each on the clock it is given -- the
    compiler's entry point for MAINs that cannot exist earlier, such as a
    global FIFO's (whose kind depends on its ends' clocks). Each is
    elaborated under its name (_elaborate_main), gets its clock and its
    func_no_added_latency reason, and takes no part in clock inference.

    Then the functions added here get what PARSE_FILE gives the others, in
    its order: the instance walk from the new MAINs, the AUTO_PIPELINE and
    pipeline_latency checks (only of the new functions, before trimming:
    trimming leaves stale AUTO_PIPELINE tags behind), trimming of the new
    MAINs and new AUTO_FSM measurement roots, the dangling-logic check, the
    @wires check and the rebuild of ParserState.global_wire_access."""
    import AUTO_FSM

    table = parser_state.FuncLogicLookupTable
    before = set(table)
    new_mains = []
    for late in late_mains:
        _elaborate_main(
            parser_state,
            late.fn,
            late.name,
            late.owner,
            _context_values(parser_state, late.clock),
        )
        _set_main_clock(parser_state, late.name, late.clock)
        parser_state.func_no_added_latency[late.name] = late.reason
        new_mains.append(late.name)
    new_funcs = set(table) - before
    _build_inst_lookup(parser_state, new_mains)
    _validate_auto_pipeline_constraints(parser_state, new_funcs)
    _validate_pipeline_latencies(parser_state, new_funcs)
    if LOGIC.TRIM_COLLAPSE_LOGIC:
        trim_roots = new_mains + sorted(
            set(AUTO_FSM.AUTO_FSM_MEASURE_ENTITIES(parser_state)) & new_funcs
        )
        for root in trim_roots:
            parser_state = LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE(
                table[root], parser_state
            )
    for fname in set(table) - before:
        LOGIC.FIND_DANGLING_LOGIC(table[fname])
    _validate_wires_funcs(parser_state)
    # The new MAINs use global wires too
    parser_state.global_wire_access = LOGIC.BUILD_GLOBAL_WIRE_ACCESS(parser_state)


def _access_loc_str(loc):
    src_file, line = loc
    return f"{os.path.basename(src_file or '?')}:{line}"


def _first_access_loc(accesses):
    """'file.py:line' of the earliest of a function's accesses, given as
    ({path: loc} written, {path: loc} read)."""
    writes, reads = accesses
    locs = {**reads, **writes}.values()
    return _access_loc_str(min(locs, key=lambda l: (str(l[0]), l[1] or 0)))


def _main_clock(parser_state, main):
    """(main_mhz, main_clk_group) of a MAIN: the identity of the clock it
    runs on, (None, None) for the default clock."""
    return parser_state.main_mhz.get(main), parser_state.main_clk_group.get(main)


def _clock_identity(clock):
    """(mhz, name) of a _Clock; (None, None), the default clock, for None."""
    return (None, None) if clock is None else clock.identity


def _set_main_clock(parser_state, main, identity):
    """Put the MAIN `main` on the clock `identity` ((mhz, name); (None, None)
    is the default clock): main_mhz is its rate, main_clk_group its name,
    main_syn_mhz its syn_mhz (pypeline_clock_syn_mhz, filled by
    _assign_clocks), else its rate."""
    mhz, name = identity
    parser_state.main_mhz[main] = mhz
    parser_state.main_clk_group[main] = name
    syn_mhz = parser_state.pypeline_clock_syn_mhz.get(identity)
    parser_state.main_syn_mhz[main] = mhz if syn_mhz is None else syn_mhz


def _clock_str(parser_state, identity):
    """A clock as messages name it: its Python name where it has one, with
    its name in the generated design, eth_clk (clk_125p0_eth_rx); else just
    that, clk_100p0, clk_None."""
    port = "clk_" + VHDL.CLK_MHZ_GROUP_TEXT(*identity)
    name = parser_state.pypeline_clock_names.get(tuple(identity))
    return f"{name} ({port})" if name else port


def _safe_path(path):
    """A field/index path in the VHDL-safe tokens the access records use."""
    return tuple(t if isinstance(t, int) else _sanitize_ref_tok(t) for t in path)


def _global_inst_paths(ports, bindings):
    """(port, its wire path) for each of a global instance's ports, in the
    VHDL-safe tokens the access records use (_sanitize_ref_tok)."""
    return [
        (p, tuple(_sanitize_ref_tok(t) for t in bindings.get(p.name, (p.name,))))
        for p in ports
    ]


def _global_inst_leaf_paths(half_t):
    """The leaf paths of an interface port half
    (pypeline._interface_half_leaves), field names in the VHDL-safe tokens
    the access records use and constant indices as ints."""
    return [
        tuple(t if isinstance(t, int) else _sanitize_ref_tok(t) for t in leaf)
        for leaf in _pypeline_mod._interface_half_leaves(half_t)
    ]


def _global_inst_py_names(ports, bindings):
    """{VHDL-safe token: Python name} of a global instance's port names,
    binding tokens and interface fields (nested ones included): the access
    records hold the safe ones (a port 'out' is recorded 'out_v'), messages
    show the Python ones."""
    names = {}
    for p in ports:
        toks = list(bindings.get(p.name, (p.name,)))
        for t in (p.arg_t, p.ret_t):
            if p.interface is not None and t is not None:
                for leaf in _pypeline_mod._interface_half_leaves(t):
                    toks += [tok for tok in leaf if isinstance(tok, str)]
        names.update({_sanitize_ref_tok(t): t for t in toks})
    return names


def _global_inst_driven_paths(ports, bindings):
    """The wire paths a global instance's MAIN drives: each leaf of an
    interface port's returned half (each field, recursing into nested halves
    and each element of an array of them), and each plain output port whole."""
    driven = []
    for p, path in _global_inst_paths(ports, bindings):
        if p.ret_t is None:
            continue
        if p.interface is None:
            driven.append(path)
        else:
            driven += [path + leaf for leaf in _global_inst_leaf_paths(p.ret_t)]
    return driven


def _global_inst_input_paths(ports, bindings):
    """The wire paths functions drive into a global instance: each plain
    input port whole, and each leaf of an interface port's argument half."""
    inputs = []
    for p, path in _global_inst_paths(ports, bindings):
        if p.arg_t is None:
            continue
        if p.interface is None:
            inputs.append(path)
        else:
            inputs += [path + leaf for leaf in _global_inst_leaf_paths(p.arg_t)]
    return inputs


def _register_global_inst_mains(parser_state):
    """PARSE_FILE Step 6.1: register each Inst[f] declaration's MAIN as a
    made @MAIN named <key>_INST, made at the declaration's line, so Step 7.2
    elaborates it like any other: a bare MAIN that clock inference reaches
    through the wire it shares with its users. It takes no added latency
    ("global instance"). The MAINs of a Fifo[T] and of an Inst[f] with a
    `split` wait for clock assignment, since their users' clocks decide their
    hardware (_check_global_insts)."""
    decls = parser_state.pypeline_global_insts
    for key in sorted(decls):
        decl = decls[key]
        if isinstance(decl, (GlobalFifoDecl, SplitInstDecl)):
            continue
        main_fn = decl.make_main(parser_state, decl.hardware())
        _pypeline_mod._register_main(main_fn, None, decl.main_name, decl.loc)
        parser_state.func_no_added_latency[decl.main_name] = (
            decl.no_added_latency_reason
        )


def _check_global_insts(parser_state):
    """Check the functions using each global instance's wire, then add each
    global FIFO's MAIN.

    The users of a declaration are the functions, other than its own MAIN,
    whose source accesses (GlobalWireUse.read_paths / write_locs, from
    ParserState.global_wire_access) touch its wire. decl.check_users checks them:
    for an Inst[f], no user drives a leaf the instance drives and all run on
    one clock; for a Fifo[T], the end rules of GlobalFifoDecl.check_users.
    Each user that both drives and reads one interface port gets the kind's
    handshake reason in func_no_added_latency: in a pipeline the port's
    reads would be sampled at the first stage and its writes published at
    the last. An AUTO_PIPELINE call of such a user is an error.

    Then each FIFO's MAINs are added by _add_late_mains, with reason "global
    FIFO" (GlobalFifoDecl.realize): <key>_FIFO on its ends' clock, or, for
    ends on two clocks, the async FIFO's side MAINs <key>_FIFO_wr and
    <key>_FIFO_rd.

    Runs in PARSE_FILE after trimming and clock assignment
    (_assign_clocks, which does not pass through the wires of declarations
    whose joins_clocks is False) and before the global-wire rule checks, which
    then hold for each instance wire like any other: each writer has one
    instance, and the writers' regions are disjoint.
    """
    decls = parser_state.pypeline_global_insts
    if not decls:
        return
    table = parser_state.FuncLogicLookupTable
    access = parser_state.global_wire_access
    handshakes = {}  # user func -> (declaration, port label) it both drives and reads
    late_mains = []
    for key in sorted(decls):
        decl = decls[key]
        users = {}  # func -> ({path: loc} written, {path: loc} read)
        for fname, use in access.get(key, {}).items():
            if fname == decl.main_name:
                continue
            accesses = [dict(use.write_locs), dict(use.read_paths)]
            if any(accesses):
                users[fname] = accesses
        hardware = decl.hardware()
        ends = decl.check_users(parser_state, users, hardware)
        decl.user_mains = sorted(
            {m for user in users for m in access[key][user].mains} - {decl.main_name}
        )
        _module, ports, bindings = hardware
        names = _global_inst_py_names(ports, bindings)
        for p, path in _global_inst_paths(ports, bindings):
            if p.interface is None or p.arg_t is None or p.ret_t is None:
                continue
            for user, (writes, reads) in users.items():
                if any(LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(w, path) for w in writes) and any(
                    LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(r, path) for r in reads
                ):
                    handshakes.setdefault(user, (decl, decl.label(path, names)))
        late_mains += decl.realize(parser_state, hardware, ends)
    for user, (decl, _label) in handshakes.items():
        parser_state.func_no_added_latency.setdefault(user, decl.handshake_reason)
    for logic in table.values():
        for inst in logic.sub_inst_to_auto_pipeline_latency:
            target = logic.submodule_instances.get(inst)
            if target in handshakes:
                decl, label = handshakes[target]
                word = decl.port_word
                raise ElaborationError(
                    f"AUTO_PIPELINE({target}) called in '{logic.func_name}': "
                    f"'{target}' drives and reads {word} '{label}' of "
                    f"{decl.describe()}. A pipeline would sample the {word} at its "
                    f"first stage and drive it at its last, breaking the "
                    f"handshake. Pipeline the data path inside "
                    f"make_stream_auto_pipeline and connect its stream ports to "
                    f"the {word} outside the pipeline."
                )
    _add_late_mains(parser_state, late_mains)


# Clock notes and warnings already printed this session: PARSE_FILE runs
# several times per build, and each prints them once
_clock_messages_printed = set()


def _print_clock_message_once(text):
    if text not in _clock_messages_printed:
        _clock_messages_printed.add(text)
        print(text, flush=True)


def _wire_access_loc(parser_state, func, wire):
    """'file.py:line' of `func`'s first access of the global wire `wire`."""
    use = parser_state.global_wire_access.get(wire, {}).get(func)
    if use is None or not (use.write_locs or use.read_paths):
        return "?"
    return _first_access_loc((use.write_locs, use.read_paths))


def _wire_label(parser_state, wire, path=()):
    """A global wire path the way the user writes it: status.eth_up, lanes[2]."""
    decl = parser_state.pypeline_wire_decls.get(wire)
    text = decl.bare_name if decl is not None else wire
    for tok in path:
        text += f"[{tok}]" if isinstance(tok, int) else f".{tok}"
    return text


def _type_str(t):
    """A hardware type the way the user writes it: status_t, uint8_t."""
    return getattr(t, "__name__", None) or str(t)


def _stated_clock(parser_state, wire):
    """The clock identity a plain wire is on whatever its users' are: the one
    of Wire[T, clk] or Input[T, clk], or the one a split instance runs on.
    None for any other wire."""
    decl = parser_state.pypeline_global_insts.get(wire)
    if isinstance(decl, SplitInstDecl):
        return decl.clock
    stated = parser_state.pypeline_wire_decls[wire].ann.clock
    return None if stated is None else stated.identity


def _wire_joins_clocks(parser_state, wire):
    """Whether clock inference passes through `wire`: a plain wire, or the wire
    of a global instance, once it is known which clock a split one runs on."""
    decl = parser_state.pypeline_global_insts.get(wire)
    return (
        wire in parser_state.pypeline_wire_decls
        and wire not in parser_state.async_wires
        and (decl is None or decl.joins_clocks)
    )


def _clocks_reached(parser_state, explicit):
    """{bare MAIN: {clock identity: (path text, its wires, its source node)}}:
    the clocks that reach each MAIN without one through the wires it shares
    with others, by the search that _assign_clocks describes. `explicit` are
    the MAINs that name their clock, {MAIN: clock identity}."""
    access = parser_state.global_wire_access

    wire_users = {}  # plain wire -> [(MAIN, function using it under that MAIN)]
    main_wires = {}  # MAIN -> [(plain wire, function using it)]
    for wire in sorted(parser_state.global_vars):
        if not _wire_joins_clocks(parser_state, wire):
            continue
        users = [
            (main, use.func)
            for use in access.get(wire, {}).values()
            for main in use.mains
        ]
        wire_users[wire] = users
        for main, func in users:
            main_wires.setdefault(main, []).append((wire, func))

    sources = {}  # clock identity -> [node]; a node is ("main", name) or ("wire", key)
    for main, ident in explicit.items():
        sources.setdefault(ident, []).append(("main", main))
    for wire in wire_users:
        stated = _stated_clock(parser_state, wire)
        if stated is not None:
            sources.setdefault(stated, []).append(("wire", wire))

    def path_text(parent, node):
        """(the chain from a clock's source to `node`, as messages show it,
        the wires on it, the source node)."""
        steps = []
        while parent[node] is not None:
            prev, func = parent[node]
            steps.append((prev, node, func))
            node = prev
        steps.reverse()
        source = node
        if node[0] == "main":
            text = f"@MAIN '{node[1]}'"
        else:
            decl = parser_state.pypeline_global_insts.get(node[1])
            text = (
                f"wire '{_wire_label(parser_state, node[1])}' (declared on that clock)"
                if decl is None
                else f"{decl.describe()}, which runs on it"
            )
        for prev, nxt, func in steps:
            if nxt[0] == "wire":
                text += (
                    f" -> wire '{_wire_label(parser_state, nxt[1])}' (used by "
                    f"{func}() at {_wire_access_loc(parser_state, func, nxt[1])})"
                )
            else:
                text += (
                    f" -> @MAIN '{nxt[1]}' ({func}() uses it at "
                    f"{_wire_access_loc(parser_state, func, prev[1])})"
                )
        wires = [n[1] for _p, n, _f in steps if n[0] == "wire"]
        return text, wires, source

    reached = {}  # bare MAIN -> {clock identity: path text}
    for ident in sorted(sources, key=str):
        parent = {node: None for node in sources[ident]}
        queue = list(sources[ident])
        while queue:
            node = queue.pop(0)
            kind, name = node
            if kind == "main":
                nexts = [(("wire", w), f) for w, f in main_wires.get(name, ())]
            else:
                if _stated_clock(parser_state, name) not in (None, ident):
                    continue
                nexts = [(("main", m), f) for m, f in wire_users.get(name, ())]
            for nxt, func in nexts:
                if nxt in parent or (nxt[0] == "main" and nxt[1] in explicit):
                    continue
                parent[nxt] = (node, func)
                queue.append(nxt)
        for node in parent:
            if node[0] == "main" and node[1] not in explicit:
                reached.setdefault(node[1], {})[ident] = path_text(parent, node)
    return reached


def _assign_split_clocks(parser_state, explicit, reached):
    """Find the clock that one more split instance runs on (SplitInstDecl.clock),
    from the clocks its users have so far, `explicit` and `reached` (see
    _clocks_reached). False when there is none to find: an instance without
    a clock is then used on the default clock alone.

    An instance takes its hardware's `clock`, or the one clock its clock_port
    is used on. Once that is known for every instance it can be known for, one
    whose clock_port's user has no clock, or that has no clock_port, takes the
    one clock of all its users, as an Inst[f] without `split` does. Its clock
    then reaches its bare users, so the caller searches again."""

    def users_clocks(decl, path=()):
        clocks = set()
        for use in parser_state.global_wire_access.get(decl.key, {}).values():
            if any(_accesses_at((use.write_locs, use.read_paths), path)):
                for main in use.mains:
                    clocks |= (
                        {explicit[main]}
                        if main in explicit
                        else set(reached.get(main, ()))
                    )
        return clocks

    waiting = [
        decl
        for _key, decl in sorted(parser_state.pypeline_global_insts.items())
        if isinstance(decl, SplitInstDecl) and decl.clock is None
    ]
    for decl in waiting:
        clocks = set()
        if decl.fixed_clock is not None:
            clocks = {decl.fixed_clock.identity}
        elif decl.clock_port is not None:
            clocks = users_clocks(decl, _safe_path((decl.clock_port,)))
        if clocks:
            # Several: check_users names them, whichever the instance gets
            decl.clock = min(clocks, key=str)
            return True
    for decl in waiting:
        clocks = sorted(users_clocks(decl), key=str)
        if len(clocks) > 1:
            listed = ", ".join(_clock_str(parser_state, c) for c in clocks)
            raise ElaborationError(
                f"{decl.describe()}: it is used on {listed}, and nothing says "
                + (
                    "which one it runs on. Give its hardware a clock."
                    if decl.clock_port is None
                    else f"which one it runs on: its port '{decl.clock_port}', whose "
                    f"clock it takes, is used by no @MAIN with a clock. Give the "
                    f"@MAIN that uses it one, @MAIN(clk)."
                )
            )
        if clocks:
            decl.clock = clocks[0]
            return True
    for decl in waiting:
        decl.clock = (None, None)
    return False


def _assign_clocks(parser_state):
    """Give every MAIN its clock (main_mhz, main_clk_group, main_syn_mhz).

    A MAIN that names its clock (@MAIN(clk), @MAIN(mhz)) keeps it. A bare
    MAIN -- a global instance's MAIN among them -- takes the clock of the
    functions it shares plain global wires with: a breadth-first search from
    every MAIN with a clock and every wire or pin with a stated clock
    (Wire[T, clk], Input[T, clk]), through the users of each plain wire,
    writers and readers of any leaf alike, into bare MAINs only
    (_clocks_reached). ASYNC wires and global FIFOs (joins_clocks False) join
    nothing, and the wire of a split instance only MAINs on the clock the
    instance runs on, which is found first (_assign_split_clocks). A bare user MAIN
    reached by two clocks is an ElaborationError naming both paths; a global
    instance's MAIN reached by two takes one, and GlobalInstDecl.check_users
    then reports its users' clocks. A bare MAIN nothing reaches runs on the
    default clock, with a warning when it shares ASYNC wires or global FIFOs
    with functions on other clocks. One note per bare user MAIN says which
    clock it got and why.

    Before that, the design's clocks are checked for agreement
    (pypeline._clock_conflict) and each clock's syn_mhz is recorded in
    pypeline_clock_syn_mhz. Replaces LOGIC.INFER_CLOCK_DOMAINS for Pypeline:
    a wire's users and their MAINs come from ParserState.global_wire_access
    (GlobalWireUse.mains, from FuncToInstances), so a wire used one call
    deep reaches the MAIN above it. Runs after trimming and before
    _check_global_insts."""
    wire_decls = parser_state.pypeline_wire_decls
    clocks = [
        fn._pypeline_main.clock
        for fn in _pypeline_mod.HARDWARE_MAINS()
        if fn._pypeline_main.clock is not None
    ]
    for decl in wire_decls.values():
        clocks += [c for c in (decl.ann.clock, decl.binding) if c is not None]
    conflict = _pypeline_mod._clock_conflict(clocks)
    if conflict is not None:
        raise ElaborationError(conflict)
    for clk in clocks:
        if clk.syn_mhz is not None:
            parser_state.pypeline_clock_syn_mhz.setdefault(clk.identity, clk.syn_mhz)

    explicit = {
        main: _main_clock(parser_state, main)
        for main in parser_state.main_mhz
        if parser_state.main_mhz[main] is not None
    }
    inst_mains = {
        decl.main_name
        for decl in parser_state.pypeline_global_insts.values()
        if decl.joins_clocks
    }
    reached = _clocks_reached(parser_state, explicit)
    while _assign_split_clocks(parser_state, explicit, reached):
        reached = _clocks_reached(parser_state, explicit)

    unreached = []
    for main in sorted(parser_state.main_mhz):
        if main in explicit:
            _set_main_clock(parser_state, main, explicit[main])
            continue
        found = sorted(reached.get(main, {}).items(), key=str)
        if len(found) > 1 and main not in inst_mains:
            (c1, (p1, w1, s1)), (c2, (p2, w2, s2)) = found[:2]
            # Through a global instance's wire: the instance is what spans
            # two clocks, as GlobalInstDecl.check_users words it
            for wire in w1 + w2:
                decl = parser_state.pypeline_global_insts.get(wire)
                if decl is not None and not isinstance(decl, SplitInstDecl):
                    raise ElaborationError(
                        f"{decl.describe()}: it is used on "
                        f"{_clock_str(parser_state, c1)} (from {p1}) and on "
                        f"{_clock_str(parser_state, c2)} (from {p2}). A global "
                        f"instance runs on one clock: run the MAINs that use it "
                        f"on one clock, or cross between clocks with an async "
                        f"wire or a global FIFO."
                    )
            raise ElaborationError(
                f"@MAIN '{main}' names no clock, and plain global wires connect "
                f"it to two clocks:\n"
                f"  {_clock_str(parser_state, c1)}: {p1}\n"
                f"  {_clock_str(parser_state, c2)}: {p2}\n"
                f"Give it its clock with @MAIN(clk), or make one of those wires "
                f"a crossing between clocks: an async wire, Wire[T, ASYNC], or a "
                f"global FIFO, Fifo[T]."
            )
        if found:
            ident, (path, _wires, _source) = found[0]
            _set_main_clock(parser_state, main, ident)
            if main not in inst_mains and main not in parser_state.func_marked_wires:
                _print_clock_message_once(
                    f"Clock of bare @MAIN '{main}': {_clock_str(parser_state, ident)}, "
                    f"from {path}"
                )
        else:
            _set_main_clock(parser_state, main, (None, None))
            if main not in inst_mains:
                unreached.append(main)

    # A bare MAIN left on the default clock that shares crossings with clocks
    for main in unreached:
        others = set()
        for wire in sorted(parser_state.global_vars):
            if wire not in wire_decls or _wire_joins_clocks(parser_state, wire):
                continue
            users = {
                m
                for use in parser_state.global_wire_access.get(wire, {}).values()
                for m in use.mains
            }
            if main in users:
                others |= {
                    _main_clock(parser_state, m) for m in users - {main}
                } - {(None, None)}
        if others:
            _print_clock_message_once(
                f"WARNING: bare @MAIN '{main}' runs on the default clock clk_None, "
                f"and it shares async wires or global FIFOs with functions on "
                f"{', '.join(_clock_str(parser_state, c) for c in sorted(others, key=str))}. "
                f"Give it a clock with @MAIN(clk) if it was meant to run on one of them."
            )


class CrossingRow(NamedTuple):
    """One row of the crossing report (ParserState.pypeline_clock_crossings)."""

    name: str  # what crosses, as the user writes it: link_up, status.eth_up, rx
    kind: str  # "ASYNC wire", "ASYNC pin", or a FIFO's initializer kind
    write_clock: object  # the writer's clock identity; None for a pin
    read_clock: object  # the clock identity it is read on
    source: str  # where it is declared: "top.py:12"
    fifo: object = None  # a FIFO row's GlobalFifoDecl
    crossing: object = None  # its FifoCrossing, when its ends are on two clocks


def _check_clock_crossings(parser_state):
    """Check, leaf by leaf, that no global wire crosses clocks except through
    a crossing, and list the crossings (ParserState.pypeline_clock_crossings).

    For each leaf a function writes, every instance of every function reading
    an overlapping path (ParserState.global_wire_access) must run on the writer's clock,
    unless the wire is an async wire, whose cross-clock reads become rows.
    A pin's readers must share one clock, or be on its stated clock
    (Input[T, clk]); an ASYNC pin may be read on any clock. A wire with a
    stated clock (Wire[T, clk]) must be written on it. An ASYNC Wire or
    Output that no function reads on another clock gets a warning. Each
    global FIFO gets a row. Every wire checked goes into
    wire_clocks_checked, so VHDL.WRITE_MULTIMAIN_TOP skips its whole-wire
    clock check for it (a split wire's leaves may be on different clocks).

    Runs after _check_global_insts, so every MAIN has its clock."""
    access = parser_state.global_wire_access
    rows = {}  # (name, write clock, read clock) -> CrossingRow

    def clock_of(main):
        return _main_clock(parser_state, main)

    def readers(wire):
        """[(func, path, loc, MAIN)] of every read instance of `wire`."""
        out = []
        for use in access.get(wire, {}).values():
            for path, loc in sorted(use.read_paths.items(), key=str):
                for main in use.mains:
                    out.append((use.func, path, loc, main))
        return out

    for wire in sorted(parser_state.pypeline_wire_decls):
        decl = parser_state.pypeline_wire_decls[wire]
        ann = decl.ann
        kind_name = (
            "Input"
            if wire in parser_state.input_wires
            else "Output"
            if wire in parser_state.output_wires
            else "Wire"
        )
        if wire in parser_state.input_wires:
            seen = {}  # clock -> first (func, loc)
            for func, _path, loc, main in readers(wire):
                clk = clock_of(main)
                if ann.is_async:
                    key = (decl.bare_name, None, clk)
                    rows.setdefault(
                        key, CrossingRow(decl.bare_name, "ASYNC pin", None, clk, decl.loc)
                    )
                elif ann.clock is not None and clk != ann.clock.identity:
                    raise ElaborationError(
                        f"Pin '{decl.bare_name}' ({decl.loc}) is declared on "
                        f"{_clock_str(parser_state, ann.clock.identity)}, but "
                        f"{func}() reads it on {_clock_str(parser_state, clk)} at "
                        f"{_access_loc_str(loc)}. Read it on its clock, or declare "
                        f"it Input[T, ASYNC] and synchronize it in the reader."
                    )
                seen.setdefault(clk, (func, loc))
            if not ann.is_async and ann.clock is None and len(seen) > 1:
                (c1, (f1, l1)), (c2, (f2, l2)) = sorted(seen.items(), key=str)[:2]
                raise ElaborationError(
                    f"Pin '{decl.bare_name}' ({decl.loc}) is read on two clocks: "
                    f"{_clock_str(parser_state, c1)} by {f1}() at "
                    f"{_access_loc_str(l1)}, and {_clock_str(parser_state, c2)} by "
                    f"{f2}() at {_access_loc_str(l2)}. A pin is synchronous to "
                    f"one clock: name it with Input[T, clk], or declare it "
                    f"Input[T, ASYNC] and synchronize it in each reader."
                )
            parser_state.wire_clocks_checked.add(wire)
            continue
        crossed = False
        reads = readers(wire)
        for use in LOGIC.GLOBAL_WIRE_WRITERS(parser_state, wire):
            writer = use.func
            if len(use.mains) != 1 or len(use.insts) != 1:
                continue  # the global-wire rules report a writer with several instances
            wclk = clock_of(use.mains[0])
            locs = use.write_locs
            paths = use.write_paths()
            wloc = _first_access_loc((locs, {})) if locs else "?"
            if ann.clock is not None and wclk != ann.clock.identity:
                raise ElaborationError(
                    f"{kind_name} '{decl.bare_name}' ({decl.loc}) is declared on "
                    f"{_clock_str(parser_state, ann.clock.identity)}, but "
                    f"{writer}() writes it on {_clock_str(parser_state, wclk)} at "
                    f"{wloc}."
                )
            for dpath in sorted(paths, key=str):
                for func, rpath, rloc, main in reads:
                    if not LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(dpath, rpath):
                        continue
                    rclk = clock_of(main)
                    if rclk == wclk:
                        continue
                    leaf = dpath if len(dpath) >= len(rpath) else rpath
                    label = _wire_label(parser_state, wire, leaf)
                    if ann.is_async:
                        crossed = True
                        rows.setdefault(
                            (label, wclk, rclk),
                            CrossingRow(label, "ASYNC wire", wclk, rclk, decl.loc),
                        )
                        continue
                    wl = locs.get(dpath)
                    raise ElaborationError(
                        f"wire '{label}' crosses clocks without a crossing.\n"
                        f"  driven on clock {_clock_str(parser_state, wclk)} by "
                        f"{writer}() at {_access_loc_str(wl) if wl else wloc}\n"
                        f"  read on clock {_clock_str(parser_state, rclk)} by "
                        f"{func}() at {_access_loc_str(rloc)}\n"
                        f"Declare it an async wire, and synchronize it in the reader:\n"
                        f"  {decl.bare_name}: {kind_name}[{_type_str(ann.inner_ctype)}, ASYNC]\n"
                        f"or move the values through a global FIFO:\n"
                        f"  {decl.bare_name}_q: Fifo[{_type_str(ann.inner_ctype)}] = "
                        f"global_fifo(4)"
                    )
        if ann.is_async and not crossed:
            _print_clock_message_once(
                f"WARNING: async wire '{decl.bare_name}' ({decl.loc}) is never read "
                f"on a clock other than its writer's: ASYNC changes nothing there, "
                f"and its paths stay timed."
            )
        parser_state.wire_clocks_checked.add(wire)

    for key in sorted(parser_state.pypeline_global_insts):
        decl = parser_state.pypeline_global_insts[key]
        if not isinstance(decl, GlobalFifoDecl):
            continue
        if not decl.crossings:  # on one clock
            clk = clock_of(decl.main_name)
            for path, _data_t, _reverse in decl.streams:
                label = _pypeline_mod.path_text(decl.label_name, path)
                rows[(label, clk, clk)] = CrossingRow(
                    label, decl.kind, clk, clk, decl.loc, decl
                )
        for crossing in decl.crossings:
            wclk = clock_of(crossing.write_main)
            rclk = clock_of(crossing.read_main)
            rows[(crossing.label, wclk, rclk)] = CrossingRow(
                crossing.label, decl.kind, wclk, rclk, decl.loc, decl, crossing
            )

    def order(row):
        src, _, line = row.source.rpartition(":")
        return (src, int(line) if line.isdigit() else 0, row.name, str(row.read_clock))

    parser_state.pypeline_clock_crossings = sorted(rows.values(), key=order)


def _design_clocks(parser_state):
    """Every _Clock the design names: its @MAINs' clocks, its wires' clock
    markers and bindings (what _assign_clocks checks for agreement), and the
    clock objects in its modules' globals, which a MAIN may run on by rate
    (make_clock(100.0, reset=rst) is the clock @MAIN(100.0) runs on)."""
    clocks = [
        fn._pypeline_main.clock
        for fn in _pypeline_mod.HARDWARE_MAINS()
        if fn._pypeline_main.clock is not None
    ]
    for decl in parser_state.pypeline_wire_decls.values():
        clocks += [c for c in (decl.ann.clock, decl.binding) if c is not None]
    return clocks + list(getattr(parser_state, "pypeline_module_clocks", []))


def _reset_regs_below(parser_state, main, mode):
    """[(func, register)] of the state registers marked `mode` ("reset":
    Reg[T, RESET]) in the functions instanced below the MAIN `main`."""
    found = []
    for func, mains in sorted(LOGIC.FUNC_MAINS(parser_state).items()):
        if main not in mains:
            continue
        logic = parser_state.FuncLogicLookupTable.get(func)
        for reg, info in sorted((logic.state_regs if logic else {}).items()):
            if getattr(info, "reset_mode", None) == mode:
                found.append((func, reg))
    return found


def _assign_resets(parser_state):
    """Give every MAIN with a reset its entry in main_resets: MainReset(the
    reset's wire key, its reset_registers policy).

    A registered @MAIN takes its MAIN(reset=), else the primary reset of the
    clock it runs on (pypeline._resolve_main_reset). A global instance's MAIN
    and a same-clock global FIFO's take their clock's primary reset under
    "all" (pypeline._global_inst_main_reset); an async FIFO's side MAINs take
    none. Then these are ElaborationErrors:

    - a reset given to make_clock or MAIN(reset=) but bound to no wire
    - a MAIN with reset_registers="all", or a Reg[T, RESET] below it, but no
      reset
    - a MAIN reset by a reset that a function below it drives
    - a reset_registers="all" user MAIN at either end of an async global
      FIFO, or using a global instance or same-clock FIFO that resets with
      another reset
    - a reset pin used on two clocks, or a reset Wire driven on another
      clock than a MAIN it resets ("Clocks" in pypeline_guide.md#resets)

    A MAIN "uses" its reset under "all", or under "requested" with a
    Reg[T, RESET] below it. A reset no MAIN uses and no function reads gets
    a NOTE; a reset pin is then dropped, so it makes no port. A raw vhdl()
    function without reset= under an "all" MAIN gets a NOTE: it keeps its
    state. Runs after _check_global_insts, so every MAIN has its clock."""
    resets = parser_state.pypeline_resets
    clocks = _design_clocks(parser_state)
    key_of = {id(d.reset): k for k, d in resets.items()}

    def key_for(reset, what):
        key = key_of.get(id(reset))
        if key is None:
            raise ElaborationError(
                f"{what} names {reset!r}, which is bound to no wire. Bind it on "
                f"the line that makes it: `rst: Input[uint1_t] = make_reset()` "
                f"(a pin) or `rst: Wire[uint1_t] = make_reset()` (driven by a "
                f"MAIN)."
            )
        return key

    for clk in clocks:
        if clk.reset is not None:
            key_for(clk.reset, f"make_clock(...) at {clk.origin}")
    primaries = _pypeline_mod._clock_primary_resets(clocks)
    infos = {fn._pypeline_main.name: fn._pypeline_main for fn in _pypeline_mod.HARDWARE_MAINS()}
    decl_mains = {}  # MAIN -> the global instance declaration whose hardware it holds
    for decl in parser_state.pypeline_global_insts.values():
        for main in decl.main_names:
            decl_mains[main] = decl
    access = parser_state.global_wire_access
    table = parser_state.FuncLogicLookupTable

    parser_state.main_resets = {}
    for main in sorted(parser_state.main_mhz):
        clock = _main_clock(parser_state, main)
        decl = decl_mains.get(main)
        if decl is not None:
            reset, policy = _pypeline_mod._global_inst_main_reset(clock, primaries)
            what = f"{decl.describe()}"
            if main in decl.unreset_mains:
                reset = None
        elif main in infos:
            info = infos[main]
            reset, policy = _pypeline_mod._resolve_main_reset(info, clock, primaries)
            what = f"@MAIN '{main}' ({info.origin})"
        else:
            continue
        if reset is None:
            if decl is None and policy == "all":
                raise ElaborationError(
                    f"{what} has reset_registers=\"all\" but no reset: its "
                    f"clock {_clock_str(parser_state, clock)} has no primary "
                    f"reset and it names none. Give one with "
                    f"make_clock(..., reset=rst) or MAIN(..., reset=rst)."
                )
            requested = _reset_regs_below(parser_state, main, "reset")
            if requested:
                func, reg = requested[0]
                why = (
                    f"has no reset: its clock {_clock_str(parser_state, clock)} "
                    f"has no primary reset and it names none. Give one with "
                    f"make_clock(..., reset=rst) or MAIN(..., reset=rst)."
                )
                if decl is not None and main in decl.unreset_mains:
                    why = (
                        f"never resets its part '{main}': only its parts on its own "
                        f"clock reset, since the FIFOs to the others keep their "
                        f"words. Use Reg[T] in that part."
                    )
                raise ElaborationError(
                    f"Register '{reg}' in '{func}' is Reg[T, RESET], but {what} {why}"
                )
            continue
        key = key_for(reset, what)
        parser_state.main_resets[main] = MainReset(key, policy)

    def uses(main):
        entry = parser_state.main_resets[main]
        return entry.policy == "all" or bool(_reset_regs_below(parser_state, main, "reset"))

    users = {}  # reset key -> [MAIN] using it
    for main in sorted(parser_state.main_resets):
        if uses(main):
            users.setdefault(parser_state.main_resets[main].source, []).append(main)

    def reset_desc(key):
        d = resets[key]
        return f"reset '{d.bare_name}' ({d.loc})"

    # A MAIN is not reset by logic below it
    for key, mains in users.items():
        for use in LOGIC.GLOBAL_WIRE_WRITERS(parser_state, key):
            func = use.func
            for main in use.mains:
                if main in mains:
                    raise ElaborationError(
                        f"MAIN '{main}' is reset by {reset_desc(key)}, which "
                        f"'{func}' drives below it: a reset would reset the logic "
                        f"that ends it. Drive the reset from another MAIN that "
                        f"this reset does not reset."
                    )

    # Global instances and FIFOs reset with their clock's reset
    for dkey in sorted(parser_state.pypeline_global_insts):
        decl = parser_state.pypeline_global_insts[dkey]
        own = next(
            (
                parser_state.main_resets[m]
                for m in decl.main_names
                if m in parser_state.main_resets
            ),
            None,
        )
        unreset_clocks = {_main_clock(parser_state, m) for m in decl.unreset_mains}
        for user_main in decl.user_mains:
            entry = parser_state.main_resets.get(user_main)
            if entry is None or entry.policy != "all":
                continue
            if _main_clock(parser_state, user_main) in unreset_clocks:
                fifo = "an async FIFO"
                if not isinstance(decl, GlobalFifoDecl):
                    fifo = "behind async FIFOs on this clock"
                raise ElaborationError(
                    f"MAIN '{user_main}' uses {decl.describe()}, {fifo}, "
                    f'with reset_registers="all": an async FIFO is not reset, '
                    f"so a reset would leave words of before the reset in it. "
                    f'Use reset_registers="requested" in the MAINs at its ends, '
                    f"with Reg[T, RESET] for the registers that must reset."
                )
            if own is None or own.source != entry.source:
                theirs = "no reset" if own is None else reset_desc(own.source)
                raise ElaborationError(
                    f"MAIN '{user_main}' resets with {reset_desc(entry.source)} "
                    f"under reset_registers=\"all\", but it uses "
                    f"{decl.describe()}, which resets with its clock's primary "
                    f"reset ({theirs}). Make {reset_desc(entry.source)} the "
                    f"clock's reset: make_clock(..., reset=...)."
                )

    # Clocks: a reset is synchronous to the clock of each MAIN it resets
    for key in sorted(users):
        rdecl = resets[key]
        if rdecl.kind == "Input":
            seen = {}  # clock -> what is on it
            for main in users[key]:
                seen.setdefault(_main_clock(parser_state, main), f"MAIN '{main}' (reset)")
            for func, use in access.get(key, {}).items():
                if use.read_paths:
                    for main in use.mains:
                        seen.setdefault(
                            _main_clock(parser_state, main),
                            f"{func}() at {_wire_access_loc(parser_state, func, key)}",
                        )
            if len(seen) > 1:
                (c1, w1), (c2, w2) = sorted(seen.items(), key=str)[:2]
                raise ElaborationError(
                    f"Reset pin '{rdecl.bare_name}' ({rdecl.loc}) is used on two "
                    f"clocks: {_clock_str(parser_state, c1)} by {w1} and "
                    f"{_clock_str(parser_state, c2)} by {w2}. A reset is "
                    f"synchronous to one clock. Synchronize it into each other "
                    f"clock in a MAIN there and reset that clock's MAINs with the "
                    f"result:\n"
                    f"  {rdecl.bare_name}_in: Input[uint1_t, ASYNC]\n"
                    f"  other_rst: Wire[uint1_t] = make_reset()\n"
                    f"  @MAIN(other_clk)\n"
                    f"  def other_rst_sync():\n"
                    f"      s0: Reg[uint1_t]\n"
                    f"      s1: Reg[uint1_t]\n"
                    f"      other_rst = s1\n"
                    f"      s1 = s0\n"
                    f"      s0 = {rdecl.bare_name}_in"
                )
            continue
        for use in LOGIC.GLOBAL_WIRE_WRITERS(parser_state, key):
            func = use.func
            for wmain in use.mains:
                wclk = _main_clock(parser_state, wmain)
                for main in users[key]:
                    rclk = _main_clock(parser_state, main)
                    if rclk != wclk:
                        raise ElaborationError(
                            f"Reset Wire '{rdecl.bare_name}' ({rdecl.loc}) is "
                            f"driven on {_clock_str(parser_state, wclk)} by "
                            f"{func}() and resets MAIN '{main}' on "
                            f"{_clock_str(parser_state, rclk)}. A reset is "
                            f"synchronous to the clock it resets: drive a reset "
                            f"Wire on that clock, from two registers on it that "
                            f"synchronize an ASYNC source."
                        )

    # Unused resets
    for key in sorted(resets):
        if key in users:
            continue
        if any(use.read_paths for use in access.get(key, {}).values()):
            continue
        rdecl = resets[key]
        if rdecl.kind == "Input":
            parser_state.global_vars.pop(key, None)
            parser_state.global_wire_access.pop(key, None)
            parser_state.input_wires.discard(key)
            parser_state.pypeline_wire_decls.pop(key, None)
            del resets[key]
            _print_clock_message_once(
                f"NOTE: reset '{rdecl.bare_name}' ({rdecl.loc}) resets no "
                f"register and nothing reads it: it makes no port."
            )
        else:
            _print_clock_message_once(
                f"NOTE: reset '{rdecl.bare_name}' ({rdecl.loc}) resets no register."
            )

    # Raw VHDL that keeps its state under "all"
    func_mains = LOGIC.FUNC_MAINS(parser_state)
    for func in sorted(table):
        logic = table[func]
        if logic.vhdl_module_text is None or logic.vhdl_reset is not None:
            continue
        for main in func_mains.get(func, ()):
            entry = parser_state.main_resets.get(main)
            if entry is not None and entry.policy == "all":
                _print_clock_message_once(
                    f"NOTE: '{func}' is raw vhdl() without reset=\"sync\": it "
                    f"keeps its state when MAIN '{main}' resets "
                    f"(reset_registers=\"all\")."
                )
                break


def CHECK_ASIC_REGISTER_INITS(parser_state, target):
    """On an ASIC target (`target`, a part or tool name; see
    SYN.TARGET_HAS_REGISTER_POWER_UP_VALUES) registers have no power-up
    values, so a register's explicit `= value` holds only if a reset sets it:
    every Reg[T] declared with one (VariableInfo.init_explicit) must, in every
    instance, reset under its MAIN's reset_registers policy -- the rule of
    VHDL.STATE_REG_RESETS. Otherwise an ElaborationError lists each such
    register with its MAIN and the fixes. A manual `if rst:` does not count.
    A compiler-generated initial value that does not reset (AUTO_FSM's
    one-hot idle bit, st1h_r = 1) gets a warning, once per function: whether
    one exists depends on the encoding the FSM search picks."""
    failures = []
    for func in sorted(parser_state.FuncToInstances):
        logic = parser_state.FuncLogicLookupTable.get(func)
        if logic is None:
            continue
        for reg in sorted(logic.state_regs):
            info = logic.state_regs[reg]
            explicit = getattr(info, "init_explicit", False)
            generated = (
                not explicit
                and info.init is not None
                and _is_generated_source(getattr(logic.ast_meta, "src_file", None))
            )
            if not (explicit or generated):
                continue
            for inst in sorted(parser_state.FuncToInstances[func]):
                policy = VHDL.GET_INST_RESET_POLICY(inst, parser_state)
                if VHDL.STATE_REG_RESETS(reg, logic, policy):
                    continue
                main = inst.split(LOGIC.SUBMODULE_MARKER)[0]
                if generated:
                    _print_clock_message_once(
                        f"WARNING: compiler-generated '{func}' (an AUTO_FSM's "
                        f"one-hot state, say) starts in its initial state "
                        f"('{reg}') only through a reset on the ASIC target "
                        f"{target}, and MAIN '{main}' does not reset it: give "
                        f"that MAIN a reset and reset_registers=\"all\"."
                    )
                    break
                failures.append((func, reg, main, policy))
    if not failures:
        return
    lines = "\n".join(
        f"  '{reg}' in '{func}', under MAIN '{main}' "
        f"({'no reset' if policy is None else 'reset_registers=' + repr(policy)})"
        for func, reg, main, policy in failures
    )
    raise ElaborationError(
        f"The ASIC target {target} gives registers no power-up value, so an "
        f"initial value holds only if a reset sets it. These registers have an "
        f"initial value but do not reset:\n{lines}\n"
        f"Reset them (a reset with MAIN(..., reset_registers=\"all\"), or "
        f"Reg[T, RESET] = value), or drop the initial value."
    )


def _check_clock_bindings(parser_state):
    """A clock bound to a pin or wire (pin: Input[uint1_t] = clk) must be the
    clock of some MAIN: that is what tells the back end which clock the net
    carries."""
    main_clocks = {_main_clock(parser_state, m) for m in parser_state.main_mhz}
    for wire in sorted(parser_state.clk_mhz):
        ident = (parser_state.clk_mhz[wire], parser_state.clk_group.get(wire))
        if ident not in main_clocks:
            decl = parser_state.pypeline_wire_decls.get(wire)
            where = f" ({decl.loc})" if decl is not None else ""
            present = ", ".join(
                sorted(_clock_str(parser_state, c) for c in main_clocks)
            )
            raise ElaborationError(
                f"Global wire '{_wire_label(parser_state, wire)}'{where} carries the "
                f"clock {_clock_str(parser_state, ident)}, which is not the clock of "
                f"any @MAIN (their clocks: {present}). Run a @MAIN on it with "
                f"@MAIN(clk), or bind the clock a @MAIN uses."
            )


def _crossing_hardware(parser_state, row):
    """(hardware, depth used) of a crossing report row."""
    decl = row.fifo
    if decl is None:
        return "none", None
    if row.crossing is not None:
        if VHDL.CLK_CROSS_USES_XPM(row.crossing.name, parser_state):
            return "xpm_fifo_async", max(row.crossing.depth, 16)
        return "built-in async", row.crossing.depth
    if decl.kind == "module":
        fn = _pypeline_mod._hardware_func(decl.init)
        qual = getattr(fn, "__qualname__", None) or repr(decl.init)
        return qual.split(".<locals>.")[0], None
    return "make_stream_fifo", decl.init.sync_depth


def WRITE_CLOCK_CROSSING_REPORT(parser_state, out_dir):
    """Write clock_crossings.log (a table) and clock_crossings.json to
    out_dir: every ASYNC wire leaf read on another clock, and every global
    FIFO, with its clocks, kind, hardware, depth used and source line. Clocks
    go by their Python names where they have one. Called for Pypeline builds
    by AUTO_PIPELINE.WRITE_0_ADDED_CLKS_INIT_FILES, once part and tool are
    known (the async FIFO's hardware depends on the tool)."""

    def clock_name(ident):
        if ident is None:
            return "pin"
        return parser_state.pypeline_clock_names.get(tuple(ident)) or (
            "clk_" + VHDL.CLK_MHZ_GROUP_TEXT(*ident)
        )

    def port_name(ident):
        return None if ident is None else "clk_" + VHDL.CLK_MHZ_GROUP_TEXT(*ident)

    records = []
    for row in parser_state.pypeline_clock_crossings:
        hardware, depth = _crossing_hardware(parser_state, row)
        clocks = (
            clock_name(row.read_clock)
            if row.write_clock == row.read_clock
            else f"{clock_name(row.write_clock)} -> {clock_name(row.read_clock)}"
        )
        records.append(
            {
                "crossing": row.name,
                "clocks": clocks,
                "write_clock": port_name(row.write_clock),
                "read_clock": port_name(row.read_clock),
                "kind": row.kind,
                "hardware": hardware,
                "depth": depth,
                "source": row.source,
            }
        )
    header = ("crossing", "clocks", "kind", "hardware", "depth", "source")
    lines = [header] + [
        tuple("" if r[h] is None else str(r[h]) for h in header) for r in records
    ]
    widths = [max(len(line[i]) for line in lines) for i in range(len(header))]
    text = "".join(
        "  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip() + "\n"
        for line in lines
    )
    if not records:
        text += "(no clock crossings and no global FIFOs)\n"
    with open(os.path.join(out_dir, "clock_crossings.log"), "w") as f:
        f.write(text)
    with open(os.path.join(out_dir, "clock_crossings.json"), "w") as f:
        json.dump(records, f, indent=1)
        f.write("\n")


def _validate_auto_pipeline_constraints(parser_state, funcs=None):
    """Reject AUTO_PIPELINE latency constraints (latency= / start_latency= /
    max_latency=, or C `#pragma AUTOPIPELINE N`) that can't mean anything
    well-defined, before any synthesis runs:
      - a constrained call site whose function contains another AUTO_PIPELINE
        call site: a nested region reports zero latency to its container, so
        the outer constraint would silently not count it;
      - a fixed latency N > 0 on a function that can't take added registers
        (state, raw HDL, ...) -- unless it is itself pipeline_latency(N), which
        _validate_pipeline_latencies checks for agreement.
    Deeper infeasibility (latency=N below the clocks that the @pipeline_latency
    calls inside take, or too few legal register positions for the other two) is
    reported by the sweep's region enforcement, which places the registers.
    funcs: check only the call sites in these functions (default: all)."""
    fixed_latency = getattr(parser_state, "func_fixed_latency", {})
    for name, logic in parser_state.FuncLogicLookupTable.items():
        if funcs is not None and name not in funcs:
            continue
        for inst, constraint in logic.sub_inst_to_auto_pipeline_latency.items():
            if constraint is None or constraint.is_unconstrained():
                continue
            target = logic.submodule_instances.get(inst)
            target_logic = parser_state.FuncLogicLookupTable.get(target)
            if target_logic is None:
                continue
            where = (
                f"AUTO_PIPELINE({target}, {constraint.describe()}) "
                f"called in '{logic.func_name}'"
            )
            visited = set()
            stack = [target]
            while stack:
                entity = stack.pop()
                if entity in visited:
                    continue
                visited.add(entity)
                entity_logic = parser_state.FuncLogicLookupTable.get(entity)
                if entity_logic is None:
                    continue
                if entity_logic.sub_inst_to_auto_pipeline_latency:
                    raise ElaborationError(
                        f"{where}: '{entity}' contains another AUTO_PIPELINE call "
                        "site. A nested AUTO_PIPELINE region reports zero latency "
                        "to its container, so the outer latency constraint "
                        "could not count it -- constrain the inner call site "
                        "instead, or remove the outer constraint."
                    )
                stack.extend(entity_logic.submodule_instances.values())
            if (
                constraint.latency
                and target not in fixed_latency
                and not target_logic.CAN_HAVE_ADDED_LATENCY(parser_state)
            ):
                raise ElaborationError(
                    f"{where}: '{target}' cannot have pipeline registers added "
                    "(it holds state, feedback, or raw HDL), so a fixed latency "
                    f"of {constraint.latency} cannot be built."
                )


def _validate_pipeline_latencies(parser_state, funcs=None):
    """Check pipeline_latency(N) functions against AUTO_PIPELINE call sites
    and nested AUTO_PIPELINE, then mark which submodules of stateful callers
    are self-timed. funcs: only these functions (default: all), for
    functions added after the others were trimmed (_add_late_mains)."""
    if not parser_state.func_fixed_latency:
        return

    def checked(name):
        return funcs is None or name in funcs

    for name, logic in parser_state.FuncLogicLookupTable.items():
        if not checked(name):
            continue
        for inst, constraint in logic.sub_inst_to_auto_pipeline_latency.items():
            target = logic.submodule_instances[inst]
            fixed = parser_state.func_fixed_latency.get(target)
            problem = (
                constraint.conflict_with_fixed(fixed)
                if fixed is not None and constraint is not None
                else None
            )
            if problem is not None:
                raise ElaborationError(
                    f"AUTO_PIPELINE {problem} conflicts with "
                    f"{target}'s pipeline_latency({fixed})"
                )
    for name in parser_state.func_fixed_latency:
        if not checked(name):
            continue
        visited = set()

        def visit(entity):
            if entity in visited:
                return
            visited.add(entity)
            logic = parser_state.FuncLogicLookupTable.get(entity)
            if logic is None:
                # Builtins under unused functions are materialized only when
                # an instance hierarchy actually reaches them.
                return
            if logic.sub_inst_to_auto_pipeline_latency:
                raise ElaborationError(
                    f"pipeline_latency on '{name}' fixes its entire implementation; "
                    f"AUTO_PIPELINE inside '{entity}' would change that implementation"
                )
            for child in logic.submodule_instances.values():
                visit(child)

        visit(name)

    # Stateful/fixed Python bodies describe the current clock, just like a
    # stateful caller of AUTO_PIPELINE. Consuming a child's physical output must
    # stay in stage zero of that body; putting consumers in later stages would
    # omit them from VHDL's zero-added-stage implementation entirely. Pure
    # callers still account for the child's full latency and align their paths.
    contains_fixed = {}

    def has_fixed(entity):
        if entity not in contains_fixed:
            contains_fixed[entity] = parser_state.func_fixed_latency.get(entity, 0) > 0
            if entity not in parser_state.func_fixed_latency:
                logic = parser_state.FuncLogicLookupTable.get(entity)
                contains_fixed[entity] = (
                    any(
                        has_fixed(child) for child in logic.submodule_instances.values()
                    )
                    if logic is not None
                    else False
                )
        return contains_fixed[entity]

    if any(parser_state.func_fixed_latency.values()):
        for name, logic in parser_state.FuncLogicLookupTable.items():
            if not checked(name):
                continue
            if not logic.CAN_HAVE_ADDED_LATENCY(parser_state):
                logic.submodule_latencies_are_self_timed = {
                    sub
                    for sub, entity in logic.submodule_instances.items()
                    if has_fixed(entity)
                }


def _validate_wires_funcs(parser_state):
    """@wires (#pragma FUNC_WIRES) promises a function synthesizes to nothing
    but wires: zero delay, no registers, no logic. SYN.LOGIC_IS_ZERO_DELAY
    trusts that promise, so the delay walk and the sweep never time the
    function -- a broken one silently hides real timing (a stateful
    synthesizable-testbench MAIN tagged @wires got no timing verdict at all).
    Check every instantiated @wires function's hierarchy instead.

    Allowed: whatever LOGIC_IS_ZERO_DELAY classifies as zero-delay on its own
    (constant refs and shifts, bit manipulation, casts, clock crossings, black
    boxes, sim_print/sim_assert/sim_finish), Feedback wires, plain user
    functions made only of those, other @wires functions (each checked under
    its own name), and logic whose every output only reaches sim-control
    builtins (the clock-enable mux of `if flag: sim_finish()`: simulation
    only, never synthesized). A @wires function whose own body is raw
    vhdl(...) text is trusted: nothing in it can be inspected, statefulness
    included. C #pragma FUNC_WIRES is not checked."""
    import SYN

    marker = LOGIC.SUBMODULE_MARKER
    lookup = parser_state.FuncLogicLookupTable
    wires_funcs = parser_state.func_marked_wires
    fixed_latency = getattr(parser_state, "func_fixed_latency", {})
    sim_only_memo = {}

    def loc(logic, inst):
        meta = logic.submodule_instance_to_ast_meta.get(inst)
        if meta is None:
            return ""
        return f" [{os.path.basename(meta.src_file)}:{meta.line}]"

    def drives_only_sim(logic, inst):
        # Every path from inst's outputs ends at a sim-control builtin input,
        # possibly through other such simulation-only logic
        key = (logic.func_name, inst)
        if key in sim_only_memo:
            return sim_only_memo[key]
        sim_only_memo[key] = False  # a loop is not simulation-only
        sub_logic = lookup.get(logic.submodule_instances[inst])
        todo = [inst + marker + out for out in sub_logic.outputs]
        seen = set(todo)
        reaches_sim = False
        while todo:
            driven = logic.wire_drives.get(todo.pop(), ())
            if not driven:
                return False  # a function output, global write or register
            for wire in driven:
                d_inst = wire.rsplit(marker, 1)[0] if marker in wire else None
                if d_inst in logic.submodule_instances:
                    d_func = logic.submodule_instances[d_inst]
                    if not (
                        LOGIC.IS_SIM_CTRL_FUNC_NAME(d_func)
                        or drives_only_sim(logic, d_inst)
                    ):
                        return False
                    reaches_sim = True
                elif wire not in seen:
                    seen.add(wire)
                    todo.append(wire)
        sim_only_memo[key] = reaches_sim
        return reaches_sim

    def problem(func_name, seen):
        """The first non-wires thing in func_name's hierarchy, or None."""
        logic = lookup[func_name]
        seen.add(func_name)
        if logic.state_regs:
            return f"holds register '{next(iter(logic.state_regs))}'"
        auto_pipelined = getattr(logic, "sub_inst_to_auto_pipeline_latency", {})
        for inst, sub in logic.submodule_instances.items():
            sub_logic = lookup.get(sub)
            if sub in wires_funcs or sub_logic is None:
                continue
            where = loc(logic, inst)
            if inst in auto_pipelined:
                return f"calls AUTO_PIPELINE'd '{sub}'{where}, which adds pipeline registers"
            if fixed_latency.get(sub, 0) > 0:
                return f"calls '{sub}'{where}, a fixed {fixed_latency[sub]}-clock pipeline"
            if (
                not sub_logic.is_c_built_in
                and sub_logic.vhdl_module_text is None
                and sub not in parser_state.func_marked_blackbox
                and not sub_logic.is_clock_crossing
            ):
                # A plain user function: wires only if everything in it is
                if sub not in seen:
                    sub_problem = problem(sub, seen)
                    if sub_problem is not None:
                        return f"calls '{sub}'{where}, which {sub_problem}"
            elif SYN.LOGIC_IS_ZERO_DELAY(
                sub_logic, parser_state, allow_none_delay=True
            ) or drives_only_sim(logic, inst):
                continue
            elif sub_logic.vhdl_module_text is not None:
                return (
                    f"calls raw-VHDL '{sub}'{where}, whose contents can't be "
                    "checked (tag it @wires too if it is just wires)"
                )
            else:
                return f"instantiates {sub}{where}"
        return None

    for func_name in sorted(wires_funcs):
        logic = lookup.get(func_name)
        if (
            logic is None
            or logic.vhdl_module_text is not None
            or func_name not in parser_state.FuncToInstances
        ):
            continue
        reason = problem(func_name, set())
        if reason is not None:
            raise ElaborationError(
                f"@wires function '{func_name}'"
                f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, func_name)} is not just "
                f"wires: it {reason}. @wires (#pragma FUNC_WIRES) promises the "
                "function synthesizes to nothing but wires -- zero delay, no "
                "registers, no logic -- so the compiler never times it. Remove "
                "@wires and the function is timed like any other (a @cast with "
                "real logic puts @hw_func under @cast)."
            )


# ─────────────────────────────────────────────
# MAIN ENTRY POINT
# ─────────────────────────────────────────────


def _module_has_explicit_pypeline_content(sub_mod, sub_tree):
    """True if this module defines *any* explicitly Pypeline-relevant content:
    an @struct class, an @enum class, a Wire[T]/Input[T]/Output[T] module-level
    declaration, an already @hw_func/@MAIN-wrapped function (checked live via
    pypeline.is_hw_func), or a plain undecorated top-level function whose
    signature resolves (see _is_hardware_func) to a real Pypeline hardware
    type.

    Modules with none of these -- Python's own standard library, pypeline.py
    itself, or a shared library that's pure factory functions with no
    top-level struct/hw_func (e.g. stream_multi_cycle.py) -- are not worth
    _process_imports discovering any further: recursing into their own
    imports and tracking their aliases only risks false-positive alias
    collisions between unrelated modules that happen to reuse the same local
    name (this is how PY_TO_LOGIC.py's own stdlib recursion once raised
    ElaborationError over CPython's io/_io modules) and wasted work, and any
    *actual* hardware content such a file produces (a factory-returned
    closure) is still elaborated on demand via _elaborate_live_func the
    moment a design actually calls it -- entirely independent of whether the
    factory's own defining file was ever "discovered" here. This is
    deliberately not a guess about file location (a design's own source
    files, or shared libraries it depends on, can live anywhere) -- only
    about whether the module explicitly opts in to being hardware, the same
    contract every other part of the design already has to satisfy.
    """
    import pypeline as _pypeline_module

    for name, obj in vars(sub_mod).items():
        if name.startswith("_"):
            continue
        if getattr(obj, "_pypeline_is_enum", False):
            return True
        if (
            inspect.isclass(obj)
            and issubclass(obj, tuple)
            and hasattr(obj, "_fields")
            and hasattr(obj, "_pypeline_ctype_name")
        ):
            return True
        if inspect.isfunction(obj) and _pypeline_module.is_hw_func(obj):
            return True
    sub_globals = vars(sub_mod)
    if _pypeline_module._module_annotations(sub_globals):
        # Module-level Wire[T]/Input[T]/Output[T] declarations (even bare,
        # unassigned ones) show up here -- see _discover_global_wires.
        return True
    for node in sub_tree.body:
        if isinstance(node, ast.FunctionDef) and _is_hardware_func(
            node, eval_ns=sub_globals
        ):
            return True
    return False


def _discover_and_queue_module(
    sub_mod,
    actual_name,
    parser_state,
    files_to_elaborate,
    top_file,
    processed_files,
    importer_file,
):
    """Resolve an already-imported module object to its on-disk .py source,
    discover its structs/enums/global wires, recurse into its own imports (so
    transitive chains are followed), then queue it onto files_to_elaborate for
    elaboration. Shared by both the ast.Import and ast.ImportFrom branches of
    _process_imports below -- a module's structs/functions must be discovered
    the same way regardless of which import form reached it.

    Recursion into the module's own imports always happens, regardless of
    whether the module itself has any explicit Pypeline content: a "pure
    factory wrapper" file with no top-level struct/enum/wire/hw_func of its
    own (e.g. stream_multi_cycle.py, or a design's own thin factory-indirection
    file that just forwards to a deeper file with the real content) must
    still have its own imports followed, or whatever real content lies beyond
    it would never be reached either. Only struct/enum/wire discovery and the
    files_to_elaborate queue entry are skipped for a content-less module,
    since it has nothing for either to find, and it's never going to be a
    real, valid target of module-qualified wire access either way.

    Returns True if this module has any explicit Pypeline content of its own
    (see _module_has_explicit_pypeline_content), False otherwise (e.g. it's a
    module from Python's own standard library, or a content-less
    factory-wrapper file, or not a real, resolvable local .py module at all).
    Callers use this -- not whether the module's own imports were followed --
    to decide whether recording a module_alias_to_actual entry (and its
    collision check) is even meaningful for this particular import: an alias
    reused across two content-less modules that happen to share a bare name
    (e.g. two of Python's own standard-library internals) is never looked up
    for real wire resolution, so it isn't a real collision.

    Every import of a resolvable .py file, with or without content, is also
    recorded as the edge (importer_file, sub_file) in
    parser_state.pypeline_file_imports, for the design diagram's file tree.
    """
    if not isinstance(sub_mod, _types.ModuleType):
        return False
    sub_file = getattr(sub_mod, "__file__", None)
    if not sub_file:
        return False
    # Resolve .pyc -> .py
    if not sub_file.endswith(".py"):
        try:
            sub_file = importlib.util.source_from_cache(sub_file)
        except Exception:
            return False
    if not os.path.isfile(sub_file):
        return False
    if importer_file:
        parser_state.pypeline_file_imports.add(
            (os.path.abspath(importer_file), os.path.abspath(sub_file))
        )

    if sub_file in processed_files:
        return processed_files[sub_file]  # repeat encounter (e.g. two
        # aliases, or both an ast.Import and an ast.ImportFrom of the same
        # module) -- return the same verdict as the first encounter.

    sub_globals = vars(sub_mod)
    sub_src = READ_SOURCE_TEXT(sub_file)
    sub_tree = ast.parse(sub_src)

    has_content = _module_has_explicit_pypeline_content(sub_mod, sub_tree)
    processed_files[sub_file] = has_content

    if has_content:
        _discover_structs_from_module(sub_mod, parser_state)
        _discover_enums_from_module(sub_mod, parser_state)
        _discover_global_wires(
            sub_tree, sub_globals, parser_state, name_prefix=actual_name
        )

    # Recurse before appending: a sub-file's own imports (its callees)
    # must land earlier in files_to_elaborate than the sub-file itself.
    # Unconditional -- see docstring above.
    _process_imports(
        sub_tree,
        sub_globals,
        parser_state,
        files_to_elaborate,
        top_file=top_file,
        processed_files=processed_files,
    )
    if has_content:
        files_to_elaborate.append((sub_file, sub_tree, sub_globals, actual_name))
    return has_content


def _module_level_statements(tree, statement_types):
    """(node, conditional) for each matching statement at module scope,
    in the existing traversal order: tree.body's own statements (conditional=False,
    they always ran) and those nested in module-level if/elif/else, try/except/
    else/finally, with, for/while (+else) and match blocks (conditional=True:
    the block may have run partly or not at all). def/class bodies are never
    entered. Callers use live module state to tell which nested statements ran."""

    def walk(stmts, conditional):
        for stmt in stmts:
            if isinstance(stmt, statement_types):
                yield stmt, conditional
            if not isinstance(
                stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                for field in ("body", "orelse", "finalbody"):
                    yield from walk(getattr(stmt, field, None) or (), True)
                # except handlers; `case` arms of a match (3.10+)
                for block in getattr(stmt, "handlers", []) + getattr(stmt, "cases", []):
                    yield from walk(block.body, True)

    yield from walk(tree.body, False)


def _nested_import_ran(node, module_globals):
    """Whether a conditional import statement (see _module_level_statements) is what
    actually bound its names, judged from the module's live globals -- never by
    re-evaluating the branch condition (side effects; try/loop control flow has
    no condition) and never by sys.modules presence alone (an untaken branch's
    module may be loaded for another reason). For `import X [as Y]`, Y must hold
    a module named X: `if c: import A as m / else: import B as m` proves only the
    branch whose module m holds. For `from X import a [as b], ...`, EVERY bound
    name must be the very object X has under that name -- one shared re-export
    (e.g. uint8_t) is not proof. Returns the alias subset that ran for ast.Import
    (each alias of `import A, B` binds independently), else a bool."""
    if isinstance(node, ast.Import):
        ran = []
        for alias in node.names:
            mod = module_globals.get(alias.asname or alias.name)
            if isinstance(mod, _types.ModuleType) and mod.__name__ == alias.name:
                ran.append(alias)
        return ran
    src = sys.modules.get(node.module) if node.module else None
    if src is None:
        return False
    names = [(alias.name, alias.asname or alias.name) for alias in node.names]
    if names == [("*", "*")]:
        public = getattr(src, "__all__", None) or [
            n for n in vars(src) if not n.startswith("_")
        ]
        names = [(n, n) for n in public]
    missing = object()
    return bool(names) and all(
        local in module_globals and module_globals[local] is getattr(src, name, missing)
        for name, local in names
    )


def _process_imports(
    tree,
    module_globals,
    parser_state,
    files_to_elaborate,
    top_file=None,
    processed_files=None,
):
    """Scan the module-level ast.Import and ast.ImportFrom nodes of tree (see
    _module_level_statements), recursing into each newly discovered sub-module's
    own tree so transitive (multi-hop) import chains are followed automatically
    -- not just the top file's direct imports, regardless of whether a given hop
    in the chain uses 'import X' or 'from X import Y'.

    Imports inside a module-level if/try/with/loop block are followed only when
    _nested_import_ran proves from module_globals that the statement executed,
    so a design can select its modules at elaboration time (`if share: import
    shared_res / else: import private_res`) and the untaken branch's modules --
    their wires, functions and MAINs -- stay out of the hardware.

    For each imported module that resolves to a local .py file:
    - Registers Wire[T]/Input[T]/Output[T] declarations in parser_state.global_vars
      under a module-prefixed name ({actual_module_name}_{bare_wire_name}).
    - For 'import X'/'import X as Y' only: records local_alias -> actual_module_name
      in parser_state.module_alias_to_actual so the elaborator can resolve
      'fa.main_a_out' -> 'file_a_main_a_out'. 'from X import Y' binds no
      module-qualified local name in the importing file, so there's nothing to
      register for that case.
    - Appends (file_path, sub_tree, sub_globals, module_prefix) to files_to_elaborate
      so those files' hardware functions are also elaborated.
    - Recurses into the sub-module's own tree to discover its imports in turn.

    Only processes each file once, tracked by processed_files -- a path -> was-it-
    queued dict, shared across the whole recursion (passed by reference) so
    diamond-shaped import graphs (two modules both importing a third) dedupe
    correctly, with a consistent verdict, regardless of which path reaches it
    first. Skips built-in modules, .so extensions, any file already in
    files_to_elaborate, and any module with no explicit Pypeline content (see
    _module_has_explicit_pypeline_content) -- most of Python's own standard
    library, reachable once ast.ImportFrom targets are followed, falls into
    that last case and is never queued nor recursed into further.

    A sub-file is recursed into and appended to files_to_elaborate AFTER its own
    imports are fully processed, so its callees always land earlier in the list
    than it does -- required by the "sub-files elaborated before dependents"
    invariant that cross-file function calls rely on (see PY_TO_LOGIC_DESIGN.md,
    Multi-File Import Support § Elaboration ordering), now upheld at any depth.
    """
    if processed_files is None:
        processed_files = {entry[0]: True for entry in files_to_elaborate}
        if top_file:
            processed_files[os.path.abspath(top_file)] = True
    importer_file = module_globals.get("__file__")
    for node, conditional in _module_level_statements(tree, (ast.Import, ast.ImportFrom)):
        if isinstance(node, ast.Import):
            aliases = (
                _nested_import_ran(node, module_globals) if conditional else node.names
            )
            for alias in aliases:
                local_name = alias.asname or alias.name
                if local_name not in module_globals:
                    continue
                sub_mod = module_globals[local_name]
                actual_name = alias.name.replace(".", "_")

                has_content = _discover_and_queue_module(
                    sub_mod,
                    actual_name,
                    parser_state,
                    files_to_elaborate,
                    top_file,
                    processed_files,
                    importer_file,
                )
                if not has_content:
                    continue

                # Recursion flattens every file's own aliases into this one shared
                # dict, so two different files reusing the same local alias name for
                # two different modules must fail loudly rather than silently
                # corrupting wire resolution for whichever file was processed first.
                # Only meaningful for modules that actually queued (have explicit
                # Pypeline content) -- an alias reused across two content-less
                # modules (e.g. two unrelated standard-library internals) is never
                # looked up for real wire resolution, so it isn't a real collision.
                existing_actual = parser_state.module_alias_to_actual.get(local_name)
                if existing_actual is not None and existing_actual != actual_name:
                    raise ElaborationError(
                        f"Import alias '{local_name}' refers to module '{actual_name}' "
                        f"here but to '{existing_actual}' elsewhere -- the same local "
                        f"import alias must resolve to the same module everywhere "
                        f"across an imported design tree"
                    )
                parser_state.module_alias_to_actual[local_name] = actual_name
        elif isinstance(node, ast.ImportFrom):
            # Relative imports ('from . import X') have node.module possibly
            # None with node.level > 0 -- nothing reliable to resolve there,
            # so skip. An absolute 'from X import Y' always populates
            # sys.modules[X] as a side effect of executing the import,
            # regardless of what Y itself turns out to be (a function, a
            # class, a submodule, ...), so that's the reliable resolution
            # path -- module_globals only has the imported names (Y) bound
            # in it, not the source module X itself.
            if not node.module:
                continue
            sub_mod = sys.modules.get(node.module)
            if sub_mod is None:
                continue
            if conditional and not _nested_import_ran(node, module_globals):
                continue
            actual_name = node.module.replace(".", "_")
            # 'from X import Y' binds no module-qualified local name in the
            # importing file, so there's no module_alias_to_actual entry to
            # register here (unlike the ast.Import branch above).
            _discover_and_queue_module(
                sub_mod,
                actual_name,
                parser_state,
                files_to_elaborate,
                top_file,
                processed_files,
                importer_file,
            )


# sys.modules keys present before the first PARSE_FILE ever executed a design
# file. On repeat PARSE_FILE calls (the pipelinec driver's pin-and-confirm
# loop), every module imported *as a consequence of* executing a design is
# evicted so the whole design import graph re-executes: exec_module below only
# re-runs the top file itself, and a sys.modules-cached sub-file would neither
# re-register its @MAIN functions (registry is cleared each call) nor
# reconstruct its AUTO_PIPELINE objects against the current latency cache.
# Compiler modules (pypeline, PY_TO_LOGIC, SYN, ...) predate the snapshot and
# survive -- required, since the latency cache lives in pypeline module state.
_modules_before_first_parse = None

# Design source frozen for the whole build. Each re-parse above re-executes
# the evicted design import graph, re-reads the files for hardware ASTs and
# calls inspect.getsource on live closures -- hours after the first parse in a
# pin-and-confirm build. Editing a design file in the meantime would make a
# later pass elaborate different code than the one the sweep measured (or make
# getsource return shifted lines). FREEZE_DESIGN_SOURCES (pypelinec only) makes
# every such read return the bytes first read. Only re-read sources are
# frozen: the design's files and include/pypeline. The compiler's own modules,
# Python's stdlib/site-packages and generated output-directory source load
# normally. Other files the import reads are hashed when it declares them
# (pypeline.depends_on), never frozen: a subprocess such as gcc reads them too.
_frozen_sources = {}  # absolute path -> bytes first read
_freeze_output_dir = None
_freeze_skipped_roots = ()
_ORIGINAL_SOURCE_GET_CODE = importlib.machinery.SourceFileLoader.get_code


def _is_frozen_source(path):
    if _freeze_output_dir is None:
        return False
    if os.path.dirname(path) == os.path.dirname(os.path.abspath(__file__)):
        return False  # the compiler's own modules
    parts = path.split(os.sep)
    if "site-packages" in parts or "dist-packages" in parts:
        return False
    return not path.startswith(_freeze_skipped_roots)


def _frozen_source_bytes(filename):
    path = os.path.abspath(filename)
    if path not in _frozen_sources:
        data = open(path, "rb").read()
        _frozen_sources[path] = data
        encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
        lines = data.decode(encoding).splitlines(keepends=True)
        # mtime=None: linecache.checkcache never reloads these from disk.
        # (Loaders and code objects use absolute paths.)
        linecache.cache[path] = (len(data), None, lines, path)
    return _frozen_sources[path]


def READ_SOURCE_TEXT(filename):
    """Text of a Python source file; the first-read text once frozen."""
    if not _is_frozen_source(os.path.abspath(filename)):
        with open(filename, "r") as f:
            return f.read()
    data = _frozen_source_bytes(filename)
    return data.decode(tokenize.detect_encoding(io.BytesIO(data).readline)[0])


def _frozen_get_code(loader, fullname):
    filename = loader.get_filename(fullname)
    if not _is_frozen_source(os.path.abspath(filename)):
        return _ORIGINAL_SOURCE_GET_CODE(loader, fullname)
    return loader.source_to_code(_frozen_source_bytes(filename), filename)


def FREEZE_DESIGN_SOURCES(output_dir):
    """Freeze design sources from here on; record their hashes and any later
    on-disk edits (disk_drift) in <output_dir>/source_provenance.json."""
    global _freeze_output_dir, _freeze_skipped_roots
    # Before patching the loader: get_paths() can import _sysconfigdata_*.
    stdlib = {
        os.path.abspath(sysconfig.get_paths()[name]) + os.sep
        for name in ("stdlib", "platstdlib")
    }
    output_root = os.path.abspath(output_dir)
    _freeze_skipped_roots = tuple(sorted(stdlib)) + (output_root + os.sep,)
    if _freeze_output_dir is None:
        importlib.machinery.SourceFileLoader.get_code = _frozen_get_code
        atexit.register(WRITE_SOURCE_PROVENANCE)
    _freeze_output_dir = output_root
    WRITE_SOURCE_PROVENANCE()


def DESIGN_SOURCE_HASHES():
    """{path: sha256} of every design source this build read: the frozen Python
    sources, and the other files the design's import declared with
    pypeline.depends_on (hashed as first declared, but not frozen)."""
    hashes = {
        path: hashlib.sha256(data).hexdigest() for path, data in _frozen_sources.items()
    }
    for path, (sha, _size) in _pypeline_mod.DECLARED_FILES().items():
        hashes.setdefault(path, sha)
    return dict(sorted(hashes.items()))


def WRITE_SOURCE_PROVENANCE():
    if _freeze_output_dir is None:
        return
    sources = {}
    hashes = DESIGN_SOURCE_HASHES()
    for path, data in _frozen_sources.items():
        try:
            drift = open(path, "rb").read() != data
        except OSError:
            drift = True
        sources[path] = dict(sha256=hashes[path], bytes=len(data), disk_drift=drift)
    for path, (sha, size) in _pypeline_mod.DECLARED_FILES().items():
        if path in sources:
            continue
        try:
            drift = hashlib.sha256(open(path, "rb").read()).hexdigest() != sha
        except OSError:
            drift = True
        sources[path] = dict(sha256=sha, bytes=size, disk_drift=drift, declared=True)
    sources = dict(sorted(sources.items()))
    os.makedirs(_freeze_output_dir, exist_ok=True)
    with open(os.path.join(_freeze_output_dir, "source_provenance.json"), "w") as f:
        json.dump(
            dict(
                source_policy="design-frozen-at-first-read",
                sources=sources,
                # -D / environment / default value of every design parameter
                design_params=_pypeline_mod.DESIGN_PARAM_REPORT(),
            ),
            f,
            indent=2,
        )
        f.write("\n")


def _new_parser_state(module_globals):
    parser_state = LOGIC.ParserState()
    parser_state.module_alias_to_actual = {}  # local alias -> actual module name
    # The true, unpolluted top-level design-file globals -- distinct from any
    # FuncElaborator's own (possibly closure/annotation-recovery-augmented)
    # module_globals. See _elaborate_live_func for why the distinction matters.
    parser_state.top_level_module_globals = module_globals
    # AUTO_FSM side tables, populated as a side effect of ordinary elaboration and
    # consumed by src/AUTO_FSM.py's scheduler/code generator (see
    # docs/AUTO_FSM_DESIGN.md); the entity callables also have readers outside it,
    # listed below. Pypeline-only, set dynamically here the same way
    # module_alias_to_actual is.
    #   pypeline_entity_callables: entity func_name -> live Python callable that
    #     produced it, so a shared functional unit can be emitted as a direct call.
    #     Also read by _elab_call (whether a table entry is the function a name is
    #     bound to, and an omitted argument's signature default),
    #     AUTO._entity_key_for_callable and native sim's pipeline alignment
    #     (_SimPipelineGraph, PREPARE_PIPELINE_LATENCY_SIM).
    #   pypeline_const_wire_values: func_name -> {const wire name -> Python value},
    #     so a constant operand can be re-emitted as a literal.
    #   pypeline_builtin_op_info: built-in operator entity -> (op name, [operand
    #     C types]). A built-in operator has no Python source, so AUTO_FSM cannot
    #     take it apart -- but the soft-operator library CAN supply an equivalent
    #     that it can, which is what lets the area search descend past the
    #     operator level. Recorded rather than parsed back out of the entity
    #     name: the name is a formatting decision, this is the actual semantics.
    #   pypeline_operator_impl_ops: registered operator implementation entity
    #     (a soft comparator, say) -> the op names dispatched to it. The call
    #     keeps the operator's meaning: AUTO's range proof can fold a comparison
    #     the operand widths decide (uint1 > 1) instead of measuring a wrapper
    #     that synthesizes to no timing path, and the design diagram draws the
    #     call site as the operator the source wrote.
    #   pypeline_bit_manip_info: bit-manip entity -> (builtin name, trailing
    #     constant args), so AUTO_FSM can re-emit e.g. bit_assign(base, x, 5).
    #     Without it a soft adder's body -- which is mostly bit_assign -- could
    #     not be regenerated, and descending into one would silently fail.
    #   pypeline_canonical_name_owner: canonical entity name -> (module,
    #     qualname, src_file, line) of the closure that first produced it.
    #     Removing hashes from canonical names removes entropy, so
    #     _elaborate_live_func checks every new name against this table --
    #     two genuinely different closures landing on the same name is a
    #     silent-miscompile-shaped bug (a false dedup), not just a cosmetic
    #     collision, and must raise rather than silently reuse the wrong
    #     Logic().
    parser_state.pypeline_entity_callables = {}
    parser_state.pypeline_const_wire_values = {}
    parser_state.pypeline_builtin_op_info = {}
    parser_state.pypeline_operator_impl_ops = {}
    parser_state.pypeline_bit_manip_info = {}
    parser_state.pypeline_canonical_name_owner = {}
    parser_state.pypeline_specialization_identities = {}
    # canonical (possibly collapsed) func name -> its full, uncollapsed form;
    # only populated when collapsing actually happened. Same idea as
    # pypeline_name_full but for @struct/@enum type names, populated by
    # _register_struct_recursive/_register_enum from _pypeline_ctype_canonical.
    parser_state.pypeline_name_full = {}
    parser_state.pypeline_type_canonical = {}
    # C type name -> the live @struct or @enum class registered under it, so
    # AUTO (_TypeResolver) can annotate with a type no signature names.
    parser_state.pypeline_live_types = {}
    parser_state.pypeline_name_descriptions = {}
    # logical key -> (kind, user name, the key it replaced, "file:line") for
    # every function and type given a name= (SYN's name_index.log USER NAMES)
    parser_state.pypeline_user_names = {}
    parser_state.pypeline_type_identities = {}
    parser_state.pypeline_global_wire_names = {}
    # (declaring module, Python name of a global wire) -> its global_vars key
    parser_state.pypeline_module_wire_keys = {}
    # The Python names of every module's global wires, and the modules declaring
    # them: cheap first tests before resolving `holder.name` as a module's wire
    parser_state.pypeline_module_wire_names = set()
    parser_state.pypeline_wire_module_names = set()
    # The Python names of module wires whose module global holds what the wire is
    # bound to (a reset, a clock pin), for FuncElaborator._refs_bound_wire
    parser_state.pypeline_bound_module_wire_names = set()

    return parser_state


def _add_include_pypeline_to_path():
    """Put the reusable include/pypeline library on sys.path, so designs can
    `from stream import ...`, `from dsp.fir import ...`, etc. (and the compiler
    can import operators.soft) without PYTHONPATH being set up manually."""
    _repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _include_pypeline = os.path.join(_repo_root, "include", "pypeline")
    if _include_pypeline not in sys.path:
        sys.path.insert(0, _include_pypeline)


# The scope= object ELABORATE_LIVE_ROOTS registers the default soft operators
# under, once per process; see _push_default_operator_lowerings.
_default_operator_lowerings_scope = None


def _push_default_operator_lowerings():
    """Give one ELABORATE_LIVE_ROOTS call what PARSE_FILE gives a build: the
    default soft-operator lowerings (operators.soft.register_sw_lib_replacements)
    and an armed LOGIC.PYPELINE_NO_SW_LIB_GUARD. Without them, an integer
    compare/NEGATE/DIV/MOD/variable shift in a live root falls through to
    BUILD_LOGIC_AS_C_CODE, which a standalone sim_call has no output directory
    for. Undo with _pop_default_operator_lowerings.

    PARSE_FILE registers the lowerings globally, which also makes native sim
    dispatch them (pypeline.SIM_SOFT_OPS). Doing that here would change every
    later sim_call in the process, only because one reached a
    @pipeline_latency callee. So they are pushed as lowest-priority fallbacks
    for this call only: the design's own registrations still win, as they do
    under PARSE_FILE, and native-sim dispatch is left unchanged.
    """
    global _default_operator_lowerings_scope
    import pypeline as _pypeline

    if _default_operator_lowerings_scope is None:
        _add_include_pypeline_to_path()
        import operators.soft as _pypeline_default_soft_ops

        scope = object()
        _pypeline_default_soft_ops.register_sw_lib_replacements(scope=scope)
        _default_operator_lowerings_scope = scope
    saved_guard = LOGIC.PYPELINE_NO_SW_LIB_GUARD
    fallbacks = _pypeline._push_fallback_registrations(_default_operator_lowerings_scope)
    LOGIC.PYPELINE_NO_SW_LIB_GUARD = True
    return fallbacks, saved_guard


def _pop_default_operator_lowerings(saved):
    import pypeline as _pypeline

    fallbacks, saved_guard = saved
    LOGIC.PYPELINE_NO_SW_LIB_GUARD = saved_guard
    _pypeline._pop_fallback_registrations(fallbacks)


def ELABORATE_LIVE_ROOTS(roots):
    """Elaborate existing callables for native pipeline alignment, without import
    side effects, MAIN registration, synthesis, or emitted files.

    Roots may be closures and need not be MAINs. Only reachable functions are
    elaborated; module discovery supplies types/global declarations and naming.
    Each root is elaborated with the context native simulation runs it with
    (pypeline.NATIVE_SIM_CONTEXT_VALUES), so the aligned graph takes the same
    context branches as the simulated bodies.
    """
    saved = _push_default_operator_lowerings()
    try:
        return _elaborate_live_roots(roots)
    finally:
        _pop_default_operator_lowerings(saved)


def _elaborate_live_roots(roots):
    import AUTO_PIPELINE

    import types

    roots = list(roots)
    first = inspect.unwrap(roots[0])
    parser_state = _new_parser_state(first.__globals__)
    parser_state.pypeline_live_sim = True
    # Native simulation's target: each root's context values come from
    # NATIVE_SIM_CONTEXT_VALUES, as sim_call and run_sim bind them
    parser_state.pypeline_context_target = _pypeline_mod.RESOLVED_CONTEXT_TARGET()
    parser_state.pypeline_context_is_sim = True
    parser_state.pypeline_context_analysis = _pypeline_mod.ContextAnalysis(
        parser_state.pypeline_context_target, True
    )
    files = []
    seen_files = set()
    for root in roots:
        source = inspect.unwrap(root)
        filename = os.path.abspath(inspect.getsourcefile(source))
        namespace = source.__globals__
        declaring = namespace.get("__file__") or ""
        generated = getattr(source, "_pypeline_generated_origin", False)
        if generated and declaring.endswith(".py") and os.path.isfile(declaring):
            # Generated source exec'd in a copy of a design module's globals
            # (a global instance's or FIFO's MAIN) names that module's wires:
            # discover them in the module's own file
            filename = os.path.abspath(declaring)
            generated = False
        if filename in seen_files:
            continue
        seen_files.add(filename)
        module = types.SimpleNamespace(**namespace)
        if generated:
            # Generated factories keep source in linecache, not on disk.
            # Their globals already contain the reachable type/callable graph.
            tree = _pypeline_mod.parse_func_source(inspect.getsource(source), filename)
        else:
            tree = ast.parse(READ_SOURCE_TEXT(filename), filename)
        _discover_structs_from_module(module, parser_state)
        _discover_enums_from_module(module, parser_state)
        _discover_global_wires(tree, namespace, parser_state)
        _process_imports(tree, namespace, parser_state, files, top_file=filename)
        files.append((filename, tree, namespace, None))
    parser_state.file_to_module_prefix = {
        os.path.abspath(fp): prefix for fp, _, _, prefix in files
    }
    # Constants, instance lookups and zero-clock timing caches belong to this
    # graph, not an earlier compilation in the same Python process.
    import SYN

    LOGIC.DEL_ALL_CACHES()
    SYN.DEL_ALL_CACHES()
    AUTO_PIPELINE.DEL_ZERO_ADDED_CLKS_TIMING_PARAMS_CACHE()
    dummy = ast.parse("def sim_root(): pass").body[0]
    registered = {id(f) for f in _pypeline_mod.HARDWARE_MAINS()}
    for root in roots:
        if id(root) in registered:
            # A @MAIN: its build entity and timing are keyed by its MAIN name
            name = root._pypeline_main.name
            logic = _elaborate_main(
                parser_state,
                root,
                name,
                f"@MAIN '{name}'",
                _pypeline_mod.NATIVE_SIM_CONTEXT_VALUES(root),
            )
            # A global instance's or FIFO's MAIN takes no added latency, as
            # in a build, so no pipeline_latency model aligns around it
            kind = getattr(root, "_pypeline_global_inst", None)
            if kind is not None:
                parser_state.func_no_added_latency[name] = kind
        else:
            source = inspect.unwrap(root)
            filename = os.path.abspath(inspect.getsourcefile(source))
            elab = FuncElaborator(
                dummy,
                parser_state,
                filename,
                source.__globals__,
                context_values=_pypeline_mod.NATIVE_SIM_CONTEXT_VALUES(root),
            )
            logic = elab._elaborate_live_func(root.__name__, root)
        parser_state.main_mhz[logic.func_name] = None
        parser_state.main_syn_mhz[logic.func_name] = None
        parser_state.main_clk_group[logic.func_name] = None
    _build_inst_lookup(parser_state)
    parser_state.global_wire_access = LOGIC.BUILD_GLOBAL_WIRE_ACCESS(parser_state)
    _validate_auto_pipeline_constraints(parser_state)
    _validate_pipeline_latencies(parser_state)
    return parser_state


def PARSE_FILE(py_file, resolved_part=None):
    """Import and elaborate a Pypeline design file (_PARSE_FILE_ONCE), again
    until its AUTO objects resolve with the goal tables this parse's instances
    give (AUTO.AUTO_GOAL_TABLES): an object used at a clock goal gets that
    goal's results, and identical factory products holding objects used at
    different goals stop merging into one function. A design whose AUTO keys
    are each used at one goal parses once. Then an AUTO_PIPELINE used at
    several goals whose .latency was read is an error.

    resolved_part carries the selected target into re-parses.
    """
    import AUTO

    seen = []
    while True:
        parser_state = _PARSE_FILE_ONCE(py_file, resolved_part)
        installed = _pypeline_mod.AUTO_GOAL_TABLES()
        tables = AUTO.AUTO_GOAL_TABLES(
            parser_state, _pypeline_mod.AUTO_CONSTRUCTED(), installed[1]
        )
        if tables == installed:
            break
        if tables in seen:
            raise ElaborationError(
                "AUTO objects used at several clock goals did not settle: which "
                "goals each object is used at depends on the values it resolves "
                "to. Keys: "
                + ", ".join(sorted({f"{kind} {key}" for kind, key in tables[1]}))
            )
        seen.append(tables)
        _pypeline_mod.SET_AUTO_GOAL_TABLES(*tables)
        print(
            "AUTO objects are used at several clock goals; elaborating again so "
            "each gets its own goal's hardware",
            flush=True,
        )
    problems = AUTO.AUTO_GOAL_READ_PROBLEMS(
        parser_state, _pypeline_mod.AUTO_CONSTRUCTED(), _pypeline_mod.AUTO_READS()
    )
    if problems:
        raise ElaborationError("\n".join(problems))
    return parser_state


def _PARSE_FILE_ONCE(py_file, resolved_part=None):
    """Import and elaborate a Pypeline design file once (see PARSE_FILE).

    resolved_part carries the driver's reconciled target into internal re-parses
    before elaboration validates compiler-owned schedules and placements.
    """
    import AUTO_PIPELINE

    print("PY_TO_LOGIC parsing:", py_file)

    # ── Step 1: execute the design file as a Python module ──
    # This runs all elaboration-time Python: type factory functions, constants,
    # @MAIN registrations, struct definitions etc.
    # Imported sub-files (import file_a) are executed automatically by Python
    # and their @MAIN functions are registered in pypeline._main_registry too.
    import pypeline

    pypeline._main_registry.clear()  # reset in case of multiple PARSE_FILE calls
    pypeline._hook_registry.clear()
    pypeline._host_reset()
    pypeline._part_registry = None
    pypeline._syn_tool_registry = None
    pypeline._auto_pipeline_ram_native_target = None
    pypeline._auto_pipeline_ram_served.clear()
    pypeline.CLEAR_AUTO_PIPELINE_LATENCY_READ_FLAG()
    # param() values persist (one resolution per process); declarations
    # re-register as the design re-executes
    pypeline.RESET_DESIGN_PARAM_DECLARATIONS()

    # Make imports relative to the design file's directory work (e.g. 'import file_a')
    import sys

    global _modules_before_first_parse
    if _modules_before_first_parse is None:
        _modules_before_first_parse = set(sys.modules)
    else:
        for mod_name in set(sys.modules) - _modules_before_first_parse:
            del sys.modules[mod_name]
        # Per-parse compiler caches must not leak into a re-parse; the C
        # frontend runs this same cleanup at the end of its PARSE_FILE. Two
        # concrete staleness bugs this prevents: (1) the trim/collapse memo
        # (func-name keyed) would skip trimming freshly rebuilt Logic, leaking
        # normally-pruned dead logic (e.g. built-in ops' unused clock-enable
        # branch muxes, whose generated names GHDL rejects) into VHDL;
        # (2) _other_partial_logic_cache would merge Logic objects mutated by
        # the previous parse's trimming, changing same-named funcs' contents
        # between parses.
        import SYN

        LOGIC.DEL_ALL_CACHES()
        SYN.DEL_ALL_CACHES()
        # Not part of SYN.DEL_ALL_CACHES: cached zero-clk TimingParams hold
        # references to the previous parse's Logic objects
        AUTO_PIPELINE.DEL_ZERO_ADDED_CLKS_TIMING_PARAMS_CACHE()

    design_dir = os.path.dirname(os.path.abspath(py_file))
    if design_dir not in sys.path:
        sys.path.insert(0, design_dir)

    _add_include_pypeline_to_path()

    # Register the default soft-operator replacements for the operator
    # families that have no inferred lowering (int NEGATE/compare/DIV/MOD,
    # variable-amount shift) -- this is what keeps BUILD_LOGIC_AS_C_CODE
    # (C code generation/cpp/pycparser) unreachable from Pypeline below. Global and
    # registered once per process (operators.soft de-dupes internally), so
    # repeated PARSE_FILE calls (AUTO_PIPELINE's pin-and-confirm loop,
    # double_parse_file_test) don't grow the registry unboundedly. Any
    # later, more specific registration in the design file itself (an exact
    # type pin, a different flavor, or INFERRED) still wins -- the registry
    # always resolves most-recently-registered-first. ELABORATE_LIVE_ROOTS
    # gets the same lowerings and guard per call instead, via
    # _push_default_operator_lowerings; a new elaboration entry point needs
    # one or the other.
    import operators.soft as _pypeline_default_soft_ops

    _pypeline_default_soft_ops.register_sw_lib_replacements()
    # Pypeline builds must never reach the C front end's C-code-generation
    # path (C_TO_LOGIC.BUILD_LOGIC_AS_C_CODE) now that the replacements above are in
    # place. Arm the guard for the duration of this parse.
    LOGIC.PYPELINE_NO_SW_LIB_GUARD = True

    spec = importlib.util.spec_from_file_location("pypeline_design", py_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # -D names must reach the design (param() or a global some module reads)
    pypeline.CHECK_DESIGN_PARAM_USE(
        pypeline.DESIGN_PARAM_SOURCE_FILES(
            set(sys.modules) - _modules_before_first_parse, py_file
        )
    )
    pypeline.PRINT_DESIGN_PARAM_BANNER_ONCE()

    module_globals = vars(module)
    parser_state = _new_parser_state(module_globals)

    # ── Apply pypeline pragmas (PART, MAIN_MHZ) from the live module ──
    if pypeline._part_registry is not None:
        parser_state.part = pypeline._part_registry
    elif resolved_part is not None:
        parser_state.part = resolved_part
    if pypeline._syn_tool_registry is not None:
        parser_state.syn_tool_name = pypeline._syn_tool_registry

    # Resolve the context visible to hardware bodies after the design has had a
    # chance to register its own PART/SYN_TOOL declarations. Target selection
    # deliberately avoids checking tool installations or starting synthesis.
    import SYN

    context_options = pypeline.CONTEXT_BUILD_OPTIONS()
    parser_state.pypeline_context_target = SYN.RESOLVE_CONTEXT_TARGET(
        cli_part=context_options["part"],
        cli_tool=context_options["syn_tool"],
        src_part=parser_state.part,
        src_tool=pypeline._syn_tool_registry,
    )
    parser_state.pypeline_context_is_sim = context_options["is_sim"]
    analysis = pypeline.ContextAnalysis(
        parser_state.pypeline_context_target, parser_state.pypeline_context_is_sim
    )
    parser_state.pypeline_context_analysis = analysis

    # ── Step 2: discover structs and enums from live module namespace ──
    _discover_structs_from_module(module, parser_state)
    _discover_enums_from_module(module, parser_state)

    # ── Step 3: collect MAINs from the pypeline registry ──
    # The hardware ones: a simulation-only @MAIN (@MAIN over @sim_output or
    # @sim_input) is plain Python and never reaches elaboration.
    # Identity-based (not name-based): a top-level function elsewhere that
    # merely happens to share its bare Python name with an actual @MAIN
    # function -- e.g. some unrelated, transitively-discovered module's own
    # "main" -- must never be mistaken for it. This wasn't reachable before
    # ast.ImportFrom-following (see _process_imports) could pull in files far
    # outside the design's own source tree, where a generic name collision
    # like this becomes possible.
    main_func_ids = {id(f) for f in pypeline.HARDWARE_MAINS()}
    # A plain def passed to MAIN() (`MAIN(foo, name="lane0")`) stays bound to
    # its module name unwrapped. Step 5 leaves it to Step 7.2, which
    # elaborates the registered wrapper, so it is not elaborated twice.
    main_raw_ids = {id(inspect.unwrap(f)) for f in pypeline.HARDWARE_MAINS()}

    # ── Step 4: AST parse for hardware elaboration ──
    source = READ_SOURCE_TEXT(py_file)
    tree = ast.parse(source)

    # ── Step 4.5: discover global Wire[T] declarations (top file, no prefix) ──
    _discover_global_wires(tree, module_globals, parser_state)

    # ── Step 4.6: process imports — discover wires and functions from sub-files ──
    # files_to_elaborate: list of (file_path, ast_tree, file_module_globals, module_prefix)
    # module_prefix is None for the top file, 'file_a' etc. for imported sub-files.
    # Sub-files are listed BEFORE the top file so their functions are fully elaborated
    # before the top file's functions run and try to call them.
    files_to_elaborate = []
    _process_imports(
        tree, module_globals, parser_state, files_to_elaborate, top_file=py_file
    )
    files_to_elaborate.append((py_file, tree, module_globals, None))  # top file last

    # Absolute source file -> module_prefix, so _elaborate_live_func can compute
    # the same FuncLogicLookupTable key for a top-level function reached via a
    # closure alias (e.g. the `func` parameter inside make_stream_multi_cycle /
    # make_stream_auto_pipeline / make_auto_pipeline_with_io_regs) as Step 6/7 below use for that
    # same function reached directly, and the design diagram's file list
    # (declared in LOGIC.ParserState.__init__).
    parser_state.file_to_module_prefix = {
        os.path.abspath(fp): mod_prefix
        for fp, _tree, _fg, mod_prefix in files_to_elaborate
    }

    # ── Step 5: collect top-level hardware function defs from all files ──
    # Only top-level defs (direct children of module body); nested factory closures
    # are elaborated on-demand by _elaborate_live_func.
    all_func_defs = []  # (ast.FunctionDef, file_path, file_module_globals, module_prefix)
    for file_path, ftree, fglobals, mod_prefix in files_to_elaborate:
        for node in ftree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            _live = fglobals.get(node.name)
            if id(_live) in main_func_ids:
                # A @MAIN renamed with name= is elaborated under its name by
                # Step 7.2 instead
                if _live._pypeline_main.name != HW_FUNC_NAME(mod_prefix, node.name):
                    continue
            elif id(_live) in main_raw_ids:
                continue
            if (
                _is_hardware_func(node, eval_ns=fglobals)
                or id(_live) in main_func_ids
            ):
                # @sim_output/@sim_input functions must never be independently
                # elaborated here, even when a return/arg type annotation makes
                # them look hardware-shaped (e.g. `@sim_input def f() -> uint32_t:`,
                # exactly the return-value form's natural signature) -- their call
                # sites are already skipped (_elab_stmt/_elab_assign), but without
                # this exclusion this unconditional top-level sweep would still try
                # to elaborate the function's own (possibly Python-only) body,
                # which could raise even though the function is otherwise fully
                # invisible to hardware. "Can simply be ignored during elaboration"
                # must hold regardless of whether the function carries annotations.
                # A simulation-only @MAIN's def is skipped here the same way: its
                # wrapper is a @sim_output/@sim_input one, outside main_func_ids.
                _top_level_callee = fglobals.get(node.name)
                if (
                    getattr(_top_level_callee, "_is_sim_output", False)
                    or getattr(_top_level_callee, "_is_sim_input", False)
                    # @initial/@final hook bodies are host Python run by the
                    # tools, never hardware.
                    or getattr(_top_level_callee, "_is_pypeline_hook", False)
                    # An interface function's raw body is written in the
                    # feedforward direction only (submodule calls with their
                    # reverse args omitted) and is NOT directly elaboratable -- it
                    # is compiled to an ordinary hw_func via
                    # make_hw_func_from_interface_func (see
                    # include/pypeline/interface_func.py), and only that
                    # generated function is ever elaborated (reached on demand via
                    # _elaborate_live_func). Such a function is recognized by
                    # annotating with a whole @interface, which is not a hardware
                    # type. Skip it the same way @sim_output/@sim_input are.
                    or any(
                        getattr(_t, "_pypeline_is_interface", False)
                        for _t in (
                            pypeline.resolve_signature_annotations(_top_level_callee)
                        ).values()
                    )
                ):
                    continue
                all_func_defs.append((node, file_path, fglobals, mod_prefix))

    # ── Step 6: register stubs first so cross-file forward references resolve ──
    # hw_name is module-prefixed for sub-file functions (file_a_main, file_b_main)
    # so two imported files can both define a function named 'main' without collision,
    # and VHDL-name-sanitized via HW_FUNC_NAME (e.g. a leading-underscore Python def
    # name is illegal in VHDL). Two distinct (mod_prefix, name) pairs that sanitize to
    # the same hw_name would otherwise silently collide on one FuncLogicLookupTable
    # entry -- same failure class as the closure-callable collision bug
    # (two_factory_wrappers_test.py) -- so guard against it explicitly here.
    _hw_name_lower_to_orig = {}
    for node, _fp, _fg, mod_prefix in all_func_defs:
        hw_name = HW_FUNC_NAME(mod_prefix, node.name)
        orig = (mod_prefix, node.name)
        existing_orig = _hw_name_lower_to_orig.setdefault(hw_name.lower(), orig)
        if existing_orig != orig:
            raise ElaborationError(
                f"Function '{node.name}' (module {mod_prefix!r}) mangles to VHDL "
                f"name '{hw_name}', which conflicts with function "
                f"'{existing_orig[1]}' (module {existing_orig[0]!r})"
            )
        live = _fg.get(node.name)
        context_dependent = callable(live) and analysis.fields(live)
        if not context_dependent and hw_name not in parser_state.FuncLogicLookupTable:
            stub = LOGIC.Logic()
            stub.func_name = hw_name
            parser_state.FuncLogicLookupTable[hw_name] = stub
        # Record the live callable behind this entity (see the matching
        # setdefault in _elaborate_live_func, which covers functions reached
        # only through a closure alias). Done here in the stub pass rather than
        # during Step 7 so the table is complete BEFORE any elaboration runs --
        # AUTO_FSM code generation happens mid-elaboration and needs to look up
        # units that may not have been elaborated yet.
        if callable(live) and not context_dependent:
            parser_state.pypeline_entity_callables.setdefault(hw_name, live)
            _register_pipeline_latency(parser_state, hw_name, live)

    # ── Step 6.1: register each global instance's MAIN (Inst[f]) ──
    # Here, not in _discover_global_wires, which ELABORATE_LIVE_ROOTS also runs,
    # and before clock inference, which reads the registry: an Inst of a
    # function reading context.clock gets its users' clock like a bare MAIN.
    _register_global_inst_mains(parser_state)

    try:
        parser_state.pypeline_context_main_clocks = analysis.infer_main_clocks(
            pypeline.HARDWARE_MAINS()
        )
    except pypeline.ContextAccessError as exc:
        raise ElaborationError(str(exc)) from None

    # ── Step 7: elaborate all functions ──
    # In source order, except that a call elaborates a callee defined later
    # first (_elaborate_top_level_def), which this loop then skips.
    for node, file_path, fglobals, mod_prefix in all_func_defs:
        hw_name = HW_FUNC_NAME(mod_prefix, node.name)
        live_func = fglobals.get(node.name)
        if analysis.fields(live_func) and id(live_func) not in main_func_ids:
            print(f"  deferring context-dependent func: {hw_name}")
            continue
        parser_state.pypeline_unelaborated_defs[hw_name] = (
            node,
            file_path,
            fglobals,
            mod_prefix,
            id(live_func) in main_func_ids,
        )
    for hw_name in list(parser_state.pypeline_unelaborated_defs):
        if hw_name in parser_state.pypeline_unelaborated_defs:
            _elaborate_top_level_def(parser_state, hw_name)

    # ── Step 7.2: every other registered @MAIN, under its MAIN name ──
    # Running the design registered it, so native sim runs it: one made by a
    # factory or in a loop, a generated one, a renamed one, a plain def passed
    # to MAIN(). Elaborating each from the registry means none can drop out of
    # the hardware without a word.
    elaborated_ids = {
        id(fglobals.get(node.name)) for node, _, fglobals, _ in all_func_defs
    }
    _elaborate_registered_mains(parser_state, elaborated_ids, files_to_elaborate)

    _build_inst_lookup(parser_state)

    # Sanity check have at least 1 MAIN func
    _validate_auto_pipeline_constraints(parser_state)
    _validate_pipeline_latencies(parser_state)
    if len(parser_state.main_mhz) == 0:
        raise ElaborationError(f"No functions were decorated as @MAIN?")

    # Trim logic (currently PipelineC backend has bug that needs this)
    if LOGIC.TRIM_COLLAPSE_LOGIC:
        print("Doing simple logic trimming/collapsing...", flush=True)
        import AUTO_FSM

        # AUTO_FSM's standalone measurement roots are trimmed like what a MAIN
        # instantiates: a scheduled FSM later instantiates them, and the entity
        # text measured now must be the text synthesized then.
        trim_roots = list(parser_state.main_mhz.keys()) + sorted(
            AUTO_FSM.AUTO_FSM_MEASURE_ENTITIES(parser_state)
        )
        for main_func in trim_roots:
            main_func_logic = parser_state.FuncLogicLookupTable[main_func]
            parser_state = LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE(
                main_func_logic, parser_state
            )

    # Check for dangling logic after trim
    for l in parser_state.FuncLogicLookupTable.values():
        LOGIC.FIND_DANGLING_LOGIC(l)

    # @wires promises zero delay; check it against the trimmed logic
    _validate_wires_funcs(parser_state)

    # ── Who writes and reads each global wire, once: the table every check
    # below, the top level and the diagram read ──
    parser_state.global_wire_access = LOGIC.BUILD_GLOBAL_WIRE_ACCESS(parser_state)

    # ── Give every MAIN its clock: named, inferred through plain wires, or the
    # default clock (_assign_clocks) ──
    _assign_clocks(parser_state)
    for name, inferred in parser_state.pypeline_context_main_clocks.items():
        actual = _main_clock(parser_state, name)
        if actual != inferred:
            raise ElaborationError(
                f"Bare @MAIN '{name}' used context.clock {inferred}, but its "
                f"elaborated wires select {actual}. Give it a clock explicitly "
                "with @MAIN(clk)."
            )

    # ── Global instances: check their users, add each FIFO's MAINs ──
    _check_global_insts(parser_state)

    # ── Each MAIN's reset and reset_registers policy; reset rules ──
    _assign_resets(parser_state)

    # ── No global wire crosses clocks but through a crossing; list crossings ──
    _check_clock_crossings(parser_state)

    # ── Every clock bound to a pin or wire is some @MAIN's clock ──
    _check_clock_bindings(parser_state)

    # ── Validate global Wire[T] / Input[T] / Output[T] rules ──
    for wire_name in parser_state.global_vars:
        if wire_name in parser_state.clk_cross_var_info:
            continue  # an async FIFO's crossing: the back end's, not a wire
        writer_uses = LOGIC.GLOBAL_WIRE_WRITERS(parser_state, wire_name)
        writers = [use.func for use in writer_uses]
        if wire_name in parser_state.input_wires:
            # Input[T]: globally read-only — no function may write it.
            # (_declare_global_write_wire already errors at elaboration time, but
            # verify post-hoc for completeness.)
            if len(writers) != 0:
                raise ElaborationError(
                    f"Global Input '{wire_name}' must not be written by any function, "
                    f"got: {writers}"
                )
        else:
            # Wire[T] and Output[T]: at least one writer; each writer exactly one
            # instance. Multiple writers are allowed iff each one's driven struct-
            # field leaf paths (global_wire_driven_paths) are pairwise non-overlapping
            # (see _check_no_overlapping_driven_paths) -- e.g. main_a driving only
            # `.x` and main_b driving only `.y` of the same compound Wire[T].
            kind = "Output" if wire_name in parser_state.output_wires else "Wire"
            if len(writers) == 0:
                raise ElaborationError(
                    f"Global {kind} '{wire_name}' must be written by at least 1 "
                    f"function, got 0"
                )
            for use in writer_uses:
                if len(use.insts) != 1:
                    raise ElaborationError(
                        f"Global {kind} '{wire_name}' is written by '{use.func}', which "
                        f"has {len(use.insts)} instance(s) in the hierarchy (must be "
                        f"exactly 1): {list(use.insts)}"
                    )
            if len(writers) > 1:
                for use in writer_uses:
                    if use.dynamic:
                        raise ElaborationError(
                            f"Global {kind} '{wire_name}' is written by more than one "
                            f"function ({writers}) and '{use.func}' writes it through a "
                            f"variable array index -- variable-index writes are not "
                            f"supported when a wire has multiple writer functions"
                        )
                writer_paths = {use.func: set(use.driven) for use in writer_uses}
                conflict = _check_no_overlapping_driven_paths(writer_paths)
                if conflict is not None:
                    (writer_a, path_a), (writer_b, path_b) = conflict
                    raise ElaborationError(
                        f"Global {kind} '{wire_name}' has multiple writer functions "
                        f"with overlapping driven fields: '{writer_a}' drives "
                        f"{path_a or '(whole wire)'} and '{writer_b}' drives "
                        f"{path_b or '(whole wire)'} -- each writer's fields must be "
                        f"disjoint"
                    )

    # Freeze presentation after discovery/optimization. Internal type and
    # operator names remain unchanged; shared C backend code receives this
    # optional registry only for Python-originated builds.
    protected = (
        set(parser_state.main_mhz)
        | set(parser_state.input_wires)
        | set(parser_state.output_wires)
    )
    for main_name in parser_state.main_mhz:
        main_logic = parser_state.FuncLogicLookupTable[main_name]
        protected.update(main_logic.inputs)
        protected.update(main_logic.outputs)
    # An async FIFO's crossing functions: the back end builds record fields
    # and its clk_cross entity's connections from these names
    for info in parser_state.clk_cross_var_info.values():
        protected.update(info.write_read_funcs)
    reserved = set(parser_state.FuncLogicLookupTable) - set(
        parser_state.pypeline_name_descriptions
    )
    names = EmissionNames(
        parser_state.pypeline_name_descriptions, protected, reserved
    )
    parser_state.pypeline_emission_names = names
    for logic in parser_state.FuncLogicLookupTable.values():
        logic.pypeline_emission_names = names
    for logic in parser_state.LogicInstLookupTable.values():
        logic.pypeline_emission_names = names
    # Which MAINs, and so which clock goals, each AUTO call site is built for
    import AUTO

    parser_state.pypeline_auto_owner_mains = AUTO.COLLECT_AUTO_OWNERS(parser_state)
    return parser_state



def PARSE_FILE_FOR_BUILD(py_file, out_dir):
    """A pypelinec build's first parse of a .py design.

    Later AUTO_PIPELINE passes re-parse the design, so its sources are frozen
    first (FREEZE_DESIGN_SOURCES). A -D error ends the build with one line.
    Then write the software registered during import. The Python host module
    describes types selected by host_export or the type-to-bytes factories.
    The directory also holds files registered by software_file, such as
    firmware projects and their ELFs. Software export errors warn
    (pypeline_host.export_software), so a design with a host type the
    generator cannot express still gets its HDL.
    """
    FREEZE_DESIGN_SOURCES(out_dir)
    try:
        parser_state = PARSE_FILE(py_file)
    except _pypeline_mod.DesignParamError as e:
        sys.exit(f"ERROR: {e}")
    pypeline_host.export_software(out_dir, py_file)
    return parser_state


def _check_no_overlapping_driven_paths(writer_paths):
    """writer_paths: {writer_func_name: set(path_tuple)}, one entry per writer of a
    single global wire, each set the writer's driven struct-field leaf paths
    (empty tuple () means the whole wire).

    Two paths conflict iff one is a prefix of the other (including equal, and
    including the empty-tuple whole-wire case, which is a prefix of everything) --
    this exactly captures "these two writers touch overlapping struct-field
    territory", regardless of struct nesting depth.

    Returns None if every pair of paths from DIFFERENT writers is conflict-free,
    else ((writer_a, path_a), (writer_b, path_b)) for one offending pair.
    """

    items = [(writer, path) for writer, paths in writer_paths.items() for path in paths]
    for i in range(len(items)):
        writer_a, path_a = items[i]
        for j in range(i + 1, len(items)):
            writer_b, path_b = items[j]
            if writer_a == writer_b:
                continue
            if LOGIC.GLOBAL_WIRE_PATHS_OVERLAP(path_a, path_b):
                return (writer_a, path_a), (writer_b, path_b)
    return None


# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
# Selective native execution of graphs containing user fixed-latency pipelines.
# Reached only through the lazy `import PY_TO_LOGIC` in pypeline's and pypeline_sim's
# live-dependency gates, after a nonzero pipeline_latency declaration is found. The stage
# map and register lifetimes are the same objects used by VHDL emission; user pipeline
# bodies remain ordinary register-aware Python calls.
# ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

# live root func -> build timing it was last prepared with
_sim_pipeline_prepared = weakref.WeakKeyDictionary()
# Funcs whose _sim_model_cell currently holds an installed pipeline dispatch
_sim_pipeline_installed = weakref.WeakSet()
# Depth of atomic native bodies running; dispatch passes straight through while nonzero
_sim_pipeline_native_body = 0
# Sim register-state key for a graph's stage registers
_SIM_PIPELINE_REG_KEY = _pypeline_mod.SIM_STAGE_KEY_PREFIX + "wires__"
# Sim register-state key for a delayed native leaf result
_SIM_PIPELINE_DELAY_KEY = _pypeline_mod.SIM_STAGE_KEY_PREFIX + "leaf__"
# Sim register-state key for a graph's output registers
_SIM_PIPELINE_OUTPUT_KEY = _pypeline_mod.SIM_STAGE_KEY_PREFIX + "output__"


def _sim_pipeline_native(func, args, kwargs=None, atomic=False):
    global _sim_pipeline_native_body
    cell = getattr(func, "_sim_model_cell", None)
    saved = cell[0] if cell is not None else None
    if saved is not None and getattr(saved[0], "_pipeline_dispatch", False):
        cell[0] = saved[0]._original
    _sim_pipeline_native_body += int(atomic)
    try:
        return func(*args, **(kwargs or {}))
    finally:
        _sim_pipeline_native_body -= int(atomic)
        if cell is not None:
            cell[0] = saved


def _sim_pipeline_delay(value, cycles, typ, key):
    if not cycles:
        return value
    path = _pypeline_mod._sim_current_inst_path()
    old = _pypeline_mod._sim_reg_read(path, key, None)
    if not old:
        # Stage registers power on as zero bits. Reset, or in an output
        # register, it is the type's null.
        make_zero = _pypeline_mod.sim_zero
        if old is None and key == _SIM_PIPELINE_DELAY_KEY:
            make_zero = _pypeline_mod.sim_zero_bits
        old = [make_zero(typ) for _ in range(cycles)]
    _pypeline_mod._sim_reg_write(path, key, old[1:] + [copy.deepcopy(value)])
    return copy.deepcopy(old[0])


class _SimPipelineGraph:
    def __init__(self, inst, state, timing, types, contains):
        import AUTO
        import AUTO_PIPELINE

        self.inst, self.state, self.timing, self.types = inst, state, timing, types
        self.logic = state.LogicInstLookupTable[inst]
        self.tp = timing[inst]
        self.timing_signature = [
            (name[len(inst) :], AUTO_PIPELINE.REGISTER_PLACEMENT(tp))
            for name, tp in sorted(timing.items())
            if name == inst or name.startswith(inst + LOGIC.SUBMODULE_MARKER)
        ]
        self.map = AUTO_PIPELINE.GET_PIPELINE_MAP(inst, self.logic, state, timing)
        params = AUTO_PIPELINE.PiplineHDLParams(
            inst, self.logic, state, timing, self.map
        )
        self.ranges = params.wire_to_reg_stage_start_end
        # Global wires are aligned with this function's arguments/return
        # (input/output regs included) unless VOLATILE, exactly like the VHDL
        # (AUTO_PIPELINE.GLOBAL_WIRE_TIMING). Readback and multi-writer splits
        # need per-region masking this evaluator does not do: refuse loudly.
        self.aligned_reads = set(AUTO_PIPELINE.ALIGNED_GLOBAL_READS(self.logic, params))
        self.aligned_writes = set(AUTO_PIPELINE.ALIGNED_GLOBAL_WRITES(self.logic, state))
        for wire in self.logic.readback_global_wires:
            raise RuntimeError(
                f"pipeline_latency: native sim of '{self.logic.func_name}' cannot "
                f"model it reading back global wire {wire!r}, which it also "
                f"writes. Simulate the generated hardware instead (--cocotb --ghdl)."
            )
        for wire in self.logic.write_only_global_wires:
            writers = [use.func for use in LOGIC.GLOBAL_WIRE_WRITERS(state, wire)]
            if len(writers) > 1:
                raise RuntimeError(
                    f"pipeline_latency: native sim of '{self.logic.func_name}' "
                    f"cannot model global wire {wire!r}, whose regions are "
                    f"written by several functions ({', '.join(sorted(writers))}). "
                    f"Simulate the generated hardware instead (--cocotb --ghdl)."
                )
        self.children = {}
        self.ops = {}
        self.callables = state.pypeline_entity_callables
        for sub, entity in self.logic.submodule_instances.items():
            child_inst = inst + LOGIC.SUBMODULE_MARKER + sub
            child = state.LogicInstLookupTable[child_inst]
            if (
                contains(entity)
                and entity not in state.func_fixed_latency
                and child.CAN_HAVE_ADDED_LATENCY(state)
            ) or entity.startswith(
                (LOGIC.VAR_REF_RD_FUNC_NAME_PREFIX, LOGIC.VAR_REF_ASSIGN_FUNC_NAME_PREFIX)
            ):
                self.children[sub] = _SimPipelineGraph(child_inst, state, timing, types, contains)
            elif entity not in self.callables:
                self.ops[sub] = AUTO.DECODE_OP(self.logic, sub, entity, state)
            elif (
                entity not in state.func_fixed_latency
                and not child.uses_nonvolatile_state_regs
                and timing[child_inst].GET_TOTAL_LATENCY(state, timing) > 0
            ):
                # A sliced native leaf runs at its start stage and has its
                # result delayed (_call). Its global wires would be sampled and
                # written at the wrong stages: refuse instead of mis-simulating.
                for _path, ent, kind, detail in AUTO.FIND_EFFECTS(state, entity):
                    if kind == "global":
                        raise RuntimeError(
                            f"pipeline_latency: native sim of '{self.logic.func_name}' "
                            f"cannot model pipelined '{entity}' using global wire(s) "
                            f"{', '.join(detail)} (in '{ent}'). Simulate the "
                            f"generated hardware instead (--cocotb --ghdl)."
                        )
        self.constants = {}
        for wire in self.logic.wires:
            if LOGIC.WIRE_IS_CONSTANT(wire):
                text = LOGIC.GET_VAL_STR_FROM_CONST_WIRE(wire, self.logic, state)
                typ = self.type(wire)
                value = (
                    _pypeline_mod.sim_zero(typ)
                    if text == LOGIC.COMPOUND_NULL
                    else ast.literal_eval(text)
                )
                self.constants[wire] = self.cast(wire, value)

    def type(self, wire):
        return self.types.resolve(self.logic.wire_to_c_type[wire])

    def cast(self, wire, value):
        return _pypeline_mod._sim_cast_deep(value, self.type(wire))

    def _op(self, sub, values):
        op = self.ops[sub]
        kind = op["kind"]
        if kind == "copy":
            return values[0]
        if kind == "ref":
            result = values[0]
            for tok in op["toks"]:
                result = (
                    result[int(tok)] if str(tok).isdigit() else getattr(result, tok)
                )
            return result
        if kind == "assemble":
            result = _pypeline_mod.sim_zero(
                self.type(sub + LOGIC.SUBMODULE_MARKER + LOGIC.RETURN_WIRE_NAME)
            )
            for path, value in zip(op["paths"], values):
                result = _pypeline_mod._sim_lens_set(result, path, value)
            return result
        if kind == "mux":
            return values[1] if values[0] else values[2]
        if kind == "bitmanip":
            if op["builtin"] == "__slice__":
                high, low = op["consts"]
                return values[0][high] if high == low else values[0][high:low]
            return getattr(_pypeline_mod, op["builtin"])(*values, *op["consts"])
        if kind == "shift":
            return eval("a " + op["op"] + " b", {}, {"a": values[0], "b": op["amount"]})
        if kind == "unaryop":
            return eval(op["op"] + "a", {}, {"a": values[0]})
        if kind == "binop":
            return eval("a " + op["op"] + " b", {}, {"a": values[0], "b": values[1]})
        raise RuntimeError(f"pipeline_latency: unsupported operation {op}")

    def _call(self, sub, args, enable):
        entity = self.logic.submodule_instances[sub]
        inst = self.inst + LOGIC.SUBMODULE_MARKER + sub
        child = self.state.LogicInstLookupTable[inst]
        meta = self.logic.submodule_instance_to_ast_meta.get(sub)
        loc = (
            getattr(meta, "src_file", ""),
            getattr(meta, "line", 0),
            getattr(meta, "col", None),
            getattr(meta, "end_col", None),
        )
        _pypeline_mod._sim_inst_stack.append(("PIPELINE:" + inst, loc))
        # Disabled hardware still has combinational outputs, but its registers
        # must not advance. Discard only this evaluation's pending state writes.
        buffer = _pypeline_mod._sim_reg_write_buffer
        if not enable:
            _pypeline_mod._sim_reg_write_buffer = {}
        try:
            if sub in self.children:
                return self.children[sub](*args)
            if entity in self.callables:
                result = _sim_pipeline_native(
                    self.callables[entity],
                    args,
                    atomic=entity in self.state.func_fixed_latency,
                )
            else:
                result = self._op(sub, args)
            if not child.outputs:
                return result
            typ = self.types.resolve(child.wire_to_c_type[LOGIC.RETURN_WIRE_NAME])
            result = _pypeline_mod._sim_cast_deep(result, typ)
            # Stateful/fixed bodies supply their own clocks; ordinary pure
            # leaves can be emulated with the existing output-delay technique.
            latency = self.timing[inst].GET_TOTAL_LATENCY(self.state, self.timing)
            if (
                entity in self.state.func_fixed_latency
                or child.uses_nonvolatile_state_regs
            ):
                latency = 0
            return _sim_pipeline_delay(result, latency, typ, _SIM_PIPELINE_DELAY_KEY)
        finally:
            if not enable:
                _pypeline_mod._sim_reg_write_buffer = buffer
            _pypeline_mod._sim_inst_stack.pop()

    def __call__(self, *args, **kwargs):
        logic = self.logic
        path = _pypeline_mod._sim_current_inst_path()
        old = _pypeline_mod._sim_reg_read(path, _SIM_PIPELINE_REG_KEY, None)
        make_stage_zero = _pypeline_mod.sim_zero
        if old is None:
            old = {}
            make_stage_zero = _pypeline_mod.sim_zero_bits
        values = dict(self.constants)
        for port, arg in zip(logic.inputs, args):
            values[port] = self.cast(port, arg)
        for port, arg in kwargs.items():
            values[port] = self.cast(port, arg)
        values[LOGIC.CLOCK_ENABLE_NAME] = _pypeline_mod.uint1_t(1)
        if self.tp._has_input_regs:
            current = {port: values[port] for port in logic.inputs}
            for port in logic.inputs:
                values[port] = copy.deepcopy(
                    old.get(("input", port), _pypeline_mod.sim_zero(self.type(port)))
                )
        else:
            current = {}
        for wire in logic.read_only_global_wires:
            values[wire] = _pypeline_mod._sim_wire_read(self.state.pypeline_global_wire_names[wire])
            # Aligned reads are sampled with the arguments, input regs included
            if self.tp._has_input_regs and wire in self.aligned_reads:
                current[wire] = values[wire]
                values[wire] = copy.deepcopy(
                    old.get(("input", wire), _pypeline_mod.sim_zero(self.type(wire)))
                )
        pending = {}
        outputs = {}

        def read(wire, stage):
            # VHDL expressions/functions have no physical input-port wire.
            # Their driver is read at the operation's stage, even when the
            # graph recorded the alias connection in an earlier stage.
            if wire not in self.ranges and wire in logic.wire_driven_by:
                return self.cast(wire, read(logic.wire_driven_by[wire], stage))
            start, end = self.ranges.get(wire, (None, None))
            if start is not None and start < stage and wire not in self.constants:
                return copy.deepcopy(
                    old.get((wire, stage - 1), make_stage_zero(self.type(wire)))
                )
            if wire in values:
                return values[wire]
            driver = logic.wire_driven_by.get(wire)
            if driver is not None:
                return self.cast(wire, read(driver, stage))
            raise RuntimeError(
                f"pipeline_latency: undriven {logic.func_name}.{wire} at stage {stage}"
            )

        def level(info, stage):
            for driver, driven in info.driver_driven_wire_pairs:
                values[driven] = self.cast(driven, read(driver, stage))
            for sub in info.submodule_insts:
                entity = logic.submodule_instances[sub]
                child = self.state.FuncLogicLookupTable[entity]
                prefix = sub + LOGIC.SUBMODULE_MARKER
                arguments = [read(prefix + port, stage) for port in child.inputs]
                enable = (
                    read(prefix + LOGIC.CLOCK_ENABLE_NAME, stage)
                    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(child, self.state)
                    else True
                )
                result = self._call(sub, arguments, enable)
                for port in child.outputs:
                    outputs[prefix + port] = result
                    values[prefix + port] = result

        for network in (
            self.map.const_network_stage_info,
            self.map.read_only_global_network_stage_info,
        ):
            if network:
                for info in network.submodule_level_infos:
                    level(info, 0)
        for stage, info in enumerate(self.map.stage_infos[: self.map.num_stages]):
            for wire in info.submodule_output_ports:
                values[wire] = outputs[wire]
            for sublevel in info.submodule_level_infos:
                level(sublevel, stage)
            for wire, (start, end) in self.ranges.items():
                if start is not None and end is not None and start <= stage <= end:
                    pending[(wire, stage)] = copy.deepcopy(read(wire, stage))
        for port, value in current.items():
            pending[("input", port)] = copy.deepcopy(value)
        _pypeline_mod._sim_reg_write(path, _SIM_PIPELINE_REG_KEY, pending)
        for wire in logic.write_only_global_wires:
            if wire in self.aligned_writes:
                # Published with the return: last stage, output regs included
                value = read(wire, self.map.num_stages - 1)
                if self.tp._has_output_regs:
                    value = _sim_pipeline_delay(
                        value, 1, self.type(wire), _SIM_PIPELINE_OUTPUT_KEY + wire
                    )
            else:
                # VOLATILE: driven as soon as its final value is ready
                start, _ = self.ranges.get(wire, (0, 0))
                value = read(wire, start or 0)
            _pypeline_mod._sim_wire_write(
                self.state.pypeline_global_wire_names[wire], copy.deepcopy(value)
            )
        if LOGIC.RETURN_WIRE_NAME not in logic.outputs:
            return None
        result = read(LOGIC.RETURN_WIRE_NAME, self.map.num_stages - 1)
        if self.tp._has_output_regs:
            result = _sim_pipeline_delay(
                result, 1, self.type(LOGIC.RETURN_WIRE_NAME), _SIM_PIPELINE_OUTPUT_KEY
            )
        return copy.deepcopy(result)


def PREPARE_PIPELINE_LATENCY_SIM(roots, build_timing=None):
    """Prepare affected live roots, retaining native bodies wherever sufficient."""
    import AUTO
    import AUTO_PIPELINE

    roots = [
        fn
        for fn in roots
        if getattr(fn, "_pipeline_latency", None) is None
        and _pypeline_mod._pipeline_latency_reachable(fn)
    ]
    if not roots:
        return set()
    if set(roots) == set(_sim_pipeline_prepared) and all(
        _sim_pipeline_prepared[fn] == build_timing for fn in roots
    ):
        return set(_sim_pipeline_installed)
    # A dispatch closure belongs to one prepared hierarchy. Switching live
    # roots must also switch shared helper models; retaining an old per-root
    # cache entry after another hierarchy replaced its cells loses state paths.
    # The ordinary register store retains each root's state across switches.
    for fn in _sim_pipeline_installed:
        cell = fn._sim_model_cell
        if cell[0] is not None and getattr(cell[0][0], "_pipeline_dispatch", False):
            cell[0] = cell[0][0]._original
    _sim_pipeline_installed.clear()
    _sim_pipeline_prepared.clear()
    _pypeline_mod._pipeline_latency_preparing = True
    try:
        state = ELABORATE_LIVE_ROOTS(roots)
        timing = {
            name: AUTO_PIPELINE.TimingParams(name, logic)
            for name, logic in state.LogicInstLookupTable.items()
        }
        if build_timing:
            for name, tp in timing.items():
                if name in build_timing:
                    placement, tp.logic.delay = build_timing[name]
                    AUTO_PIPELINE.SET_REGISTER_PLACEMENT(tp, placement)
        types = AUTO._TypeResolver(state)
        for fn in state.pypeline_entity_callables.values():
            types.seed_callable(fn)
            for value in inspect.unwrap(fn).__globals__.values():
                if _is_real_hw_ctype(value):
                    types.seed(value)
        memo = {}

        def contains(entity):
            if entity not in memo:
                memo[entity] = state.func_fixed_latency.get(entity, 0) > 0
                if entity not in state.func_fixed_latency:
                    memo[entity] = any(
                        contains(sub)
                        for sub in state.FuncLogicLookupTable[
                            entity
                        ].submodule_instances.values()
                    )
            return memo[entity]

        models = {}
        # Only outermost sliceable regions need dispatch. Their graph evaluator
        # recursively handles inner instances with their exact timing variants.
        def visit(inst):
            logic = state.LogicInstLookupTable[inst]
            entity = logic.func_name
            if entity in state.func_fixed_latency:
                return
            if contains(entity) and logic.CAN_HAVE_ADDED_LATENCY(state):
                fn = state.pypeline_entity_callables.get(entity)
                if fn is not None:
                    graph = _SimPipelineGraph(inst, state, timing, types, contains)
                    needs = any(
                        a is not None and b is not None and a <= b
                        for a, b in graph.ranges.values()
                    )
                    needs |= graph.tp._has_input_regs or graph.tp._has_output_regs
                    needs |= bool(build_timing)
                    # The ordinary simulator can identify two stateful calls
                    # on the same source line as one instance (it reads no
                    # instruction columns unless SIM_TRACE_LOCATIONS is set on
                    # Python 3.11+). The graph carries both exact hardware
                    # paths, even if no balancing registers are needed.
                    entities = list(logic.submodule_instances.values())
                    needs |= any(
                        contains(entity) and entities.count(entity) > 1
                        for entity in set(entities)
                    )
                    if needs:
                        models.setdefault(fn, []).append(graph)
                        return
            for sub in logic.submodule_instances:
                visit(inst + LOGIC.SUBMODULE_MARKER + sub)

        for root in state.main_mhz:
            visit(root)
        for fn, graphs in models.items():
            cell = fn._sim_model_cell
            signature = inspect.signature(fn)
            original = cell[0]
            if original is not None and getattr(
                original[0], "_pipeline_dispatch", False
            ):
                original = original[0]._original

            def dispatch(
                *args,
                _fn=fn,
                _graphs=graphs,
                _original=original,
                _signature=signature,
                **kwargs,
            ):
                if _sim_pipeline_native_body:
                    cell = _fn._sim_model_cell
                    saved, cell[0] = cell[0], _original
                    try:
                        return _fn(*args, **kwargs)
                    finally:
                        cell[0] = saved
                graph = _graphs[0]
                if len(_graphs) > 1:
                    stack = _pypeline_mod._sim_inst_stack
                    loc = stack[-1][1]
                    # Under pypeline_sim the root frame names the running
                    # MAIN: only graphs under it can be this call (lanes made
                    # by one factory share every source location)
                    candidates = _graphs
                    root = stack[0][0] if stack else None
                    prefix = _pypeline_mod._SIM_MAIN_FRAME_PREFIX
                    if isinstance(root, str) and root.startswith(prefix):
                        main = root[len(prefix) :]
                        candidates = [
                            g
                            for g in _graphs
                            if g.inst.split(LOGIC.SUBMODULE_MARKER)[0] == main
                        ] or _graphs
                    graph = candidates[0]
                    # Root frames carry no location
                    locations = [frame[1] for frame in stack if frame[1] is not None]
                    matches = []
                    for candidate in candidates:
                        parent, _, sub = candidate.inst.rpartition(LOGIC.SUBMODULE_MARKER)
                        if parent:
                            meta = state.LogicInstLookupTable[
                                parent
                            ].submodule_instance_to_ast_meta.get(sub)
                            if meta and any(
                                os.path.abspath(meta.src_file)
                                == os.path.abspath(site[0])
                                and meta.line == site[1]
                                and (site[2] is None or meta.col == site[2])
                                for site in locations
                            ):
                                matches.append(candidate)
                    if len(matches) == 1:
                        graph = matches[0]
                    elif any(
                        g.timing_signature != graph.timing_signature
                        for g in candidates[1:]
                    ):
                        raise RuntimeError(
                            f"pipeline_latency: ambiguous timing variant for {_fn.__qualname__} at {loc}"
                        )
                bound = _signature.bind(*args, **kwargs)
                bound.apply_defaults()
                return graph(**bound.arguments)

            dispatch._pipeline_dispatch = True
            dispatch._original = original
            cell[0] = (dispatch, "hw_func", True)
            _sim_pipeline_installed.add(fn)
        for fn in roots:
            _sim_pipeline_prepared[fn] = build_timing
        return set(models)
    finally:
        _pypeline_mod._pipeline_latency_preparing = False
