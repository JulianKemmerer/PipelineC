# Open issues: what's broken and where to start

This lists every open [PipelineC issue][issues], most serious first, for contributors looking for something to fix. Each entry says which front end it affects (C, Python, or both), what goes wrong, where the relevant code is, how to reproduce it, and a workaround where one exists.

Cite entries by GitHub issue number, as in [#82](#issue-82). Add an entry once a
maintainer confirms the GitHub issue and provides its number. Use `### Issue #<number>`
as the heading to give it a stable `#issue-<number>` anchor.

Feature ideas and design questions live in [Discussions][discussions]. Requests for new C front end features (language constructs, platforms) are not listed: the C front end only gets bug fixes, and Pypeline is where new features go. Before starting on code, read [`CONTRIBUTING.md`](../CONTRIBUTING.md): changes usually start with a discussion.

- **Baseline:** commit `5d2a9ca62616932aa401c8a3b07973afbb357ce5`. Every `file:line` reference points into that commit, except references into `src/C_TO_LOGIC.py`, `src/LOGIC.py` and `src/RAW_VHDL.py`, which point into commit `5f81adf4` (`LOGIC.py` was split out of `C_TO_LOGIC.py` before it). An entry that cites code newer than the baseline names functions instead of lines.
- **Verified** means reproduced on the commit named by the entry, or on the baseline if it names none; some reproductions use GHDL. Unverified entries come from reading the code or from the issue thread.

## Table of Contents

- [Before you start](#before-you-start)
- [Ranking](#ranking)
- [Wrong hardware, or simulation disagrees with hardware](#wrong-hardware-or-simulation-disagrees-with-hardware)
- [Invalid HDL, crashes and misleading errors](#invalid-hdl-crashes-and-misleading-errors)
- [Missing features that block designs](#missing-features-that-block-designs)
- [Slower builds, extra hardware, and reports not yet reproduced](#slower-builds-extra-hardware-and-reports-not-yet-reproduced)

## Before you start

### How the two front ends fit together

The C front end (`src/C_TO_LOGIC.py`) and the Python front end, Pypeline (`src/PY_TO_LOGIC.py`), build the same `Logic` objects (`src/LOGIC.py`). Everything after that is shared: pipelining (`AUTO_PIPELINE`, `SWEEP`), VHDL emission (`VHDL`, `RAW_VHDL`), timing (`SYN` plus the synthesis-tool backends), HDL simulation (`SIM`) and the command line (`src/pipelinec`, also run as `src/pypelinec`).

Python never reaches the C parser, `C_TO_FSM` derived FSMs, the C front end's C code generation, or `cpp`. Its operators, floats, fixed point and RAMs are Python libraries under `include/pypeline/`. So a bug in shared code affects both front ends, and a bug in the C-only layers affects only C. Python also has its own native simulator (`src/pypeline.py`, `src/pypeline_sim.py`), whose bugs affect only simulation results, not the generated hardware.

### Reproducing

Most issues reproduce without a synthesis tool:

```
./src/pipelinec design.c --comb --no_synth --out_dir out_c
./src/pypelinec design.py --comb --no_synth --out_dir out_py
```

For a top-level function named `top`, the function body is in `<out_dir>/top/top_0CLK_*.vhd`. Use a new `--out_dir` for every C build: reusing one silently builds stale code ([#82][i82]).

To check or simulate the generated VHDL with GHDL, run the commands below in the output directory. `vhdl_files.txt` is not in dependency order, so let GHDL sort it. To only check that the VHDL compiles, leave out `tb.vhd` and build the generated top level, `top`, instead of `tb`:

```
cd out_c
mkdir ghdl_work
ghdl -i --std=08 --workdir=ghdl_work $(cat vhdl_files.txt) tb.vhd
ghdl -m --std=08 --workdir=ghdl_work tb
ghdl -r --std=08 --workdir=ghdl_work tb
```

The testbenches below instantiate the function's entity directly. Replace `ENTITY` with the name of the `top/top_0CLK_*.vhd` file, without `.vhd`.

Python designs also run in the native simulator. Save a script like this in the same directory as `design.py` and run it from the repository root:

```python
import sys

sys.path.insert(0, "src")
from pypeline import sim_call
import design

print(int(sim_call(design.top, 5)))
```

For a clocked Python testbench (one using `sim_print`/`sim_finish`), compare the native and GHDL runs:

```
./src/pypelinec tb.py --sim --comb --run all
./src/pypelinec tb.py --sim --comb --cocotb --ghdl --run all
```

Issues #353 and later include their reproducers in the issue itself.

### Tests

- `python3 src/tests/pypeline_tests/run_all.py` runs the Python suites. It accepts `-j N` and `--category …`.
- `src/tests/c_tests/test_builds.sh "--comb --no_synth"` builds the C examples.
- `python3 src/tests/pypeline_tests/known_issues_tests.py` runs expect-fail reproducers of known bugs. An entry's **Reproduce** line names its reproducer when it has one. A fixed bug shows up as XPASS.

## Ranking

Place an issue by its most serious documented effect:

1. wrong hardware, or simulation disagrees with hardware
2. invalid HDL, a failed build or simulation, or a misleading error
3. a missing feature that blocks designs
4. slower builds, extra hardware, and reports not yet reproduced

Within each group, put issues that affect both front ends first. Then put hardware
and build problems ahead of simulation-only problems, with Python before C when the
other criteria tie. When the scope is unknown, use the front end of the documented
example to place the entry.

| Issue | Front ends | Problem | Verified |
|---|---|---|---|
| [#202](#issue-202) | Both | Signed `%` gives the wrong sign when the divisor is negative | Yes, GHDL |
| [#60](#issue-60) | Both | `a = b = x`: C crashes; Python drives only `a` | Yes |
| [#122](#issue-122) | Both | Clock enables and FEEDBACK ready signals are pipelined like data | No |
| [#146](#issue-146) | C | A `static` declared inside an `if` never updates | Yes, GHDL |
| [#192](#issue-192) | Both | A feedback variable with no default assignment becomes an undriven net | Yes, GHDL for Python |
| [#410](#issue-410) | Both | A `sim_print` or `sim_assert` inside a called function is dropped from the VHDL when the call's result is unused, and printed once for two calls with the same inputs | Python yes, GHDL; C from the code |
| [#487](#issue-487) | Both | GHDL reads an `AUTO_PIPELINE`'s stage registers as undefined until first written, so a `sim_assert` on its output fails on the first clock edge | Python yes, GHDL; C from the code |
| [#370](#issue-370) | Python | Factory calls that differ only inside a numpy array of over 1000 elements elaborate as one function | Yes |
| [#369](#issue-369) | Python | A top-level function that folds a `.latency` constant can keep its pass-1 VHDL in pass 2 | Yes, in-process |
| [#385](#issue-385) | Python | `scope=` operator registrations are ignored on top-level functions and leak through shared callees | Yes, in process |
| [#436](#issue-436) | Python | A `scope=` operator registration outlives its scope function and attaches to an unrelated function that reuses its address | Yes, in process |
| [#482](#issue-482) | Python | `not n` of an integer wider than one bit inverts its bits, so `if not n:` runs for most nonzero values; `1 < n < 6` keeps only `1 < n` | Yes, native and GHDL |
| [#460](#issue-460) | Python | A stateful function in a ternary arm or `and`/`or` operand that Python skips advances every cycle in hardware | Yes, GHDL |
| [#425](#issue-425) | Python | A local declared again does not start fresh, and a binding of another type is not rejected | Yes, native and GHDL |
| [#411](#issue-411) | Python | A local first assigned inside a runtime `if` (or by a ternary) is unknown after the `if`; one bound to a constant, before the `if` or in its arms, holds one constant in hardware whatever the condition | Yes, GHDL for constants |
| [#441](#issue-441) | Python | A design's top-level name replaces an imported module's own in that module's factory-made functions and `@MAIN`s, struct methods and functions that read `context`: wrong hardware, or a failed build | Yes, native and GHDL |
| [#416](#issue-416) | Python | A wire that only a simulation-only `@MAIN` reads gets no port, so synthesis drops the hardware that computes it; one that only such a `@MAIN` drives stops elaboration | Yes |
| [#456](#issue-456) | Python | Two names of one scope that become one VHDL name are accepted: locals, struct fields or global wires equal once made legal VHDL (`x`, `x_`) merge into one, and struct fields or global wires that differ only in case give invalid VHDL | Yes, GHDL |
| [#475](#issue-475) | Python | A struct method that reads `context.clock`, used on two clocks, stops the build, or gives both clocks the first one's hardware when another method or a factory's function calls it | Yes, in the generated VHDL |
| [#488](#issue-488) | Python | An interface function strips the spaces out of a call's arguments and return values: a string silently loses its own, `not x` becomes `notx` | Yes, native and GHDL |
| [#492](#issue-492) | Python | A `char_t` field of a struct in a register's initial value: one left out or empty starts at 48 (`'0'`) in hardware, text is invalid VHDL | Yes, native and GHDL |
| [#318](#issue-318) | Unknown | Vivado removes logic it treats as a timing loop | No, needs Vivado |
| [#367](#issue-367) | C | An explicit cast that narrows a signed value gives the wrong result | Yes, GHDL |
| [#376](#issue-376) | C | A conversion between float formats wraps out-of-range values, and no timing sees its logic | Yes, GHDL |
| [#82](#issue-82) | C | Reusing `--out_dir` silently builds the old code | Yes |
| [#353](#issue-353) | Python | Two calls to one stateful function on one line share state in native simulation | Yes, GHDL |
| [#355](#issue-355) | Python | `@sim_input` ignores its arguments and call site within a cycle | Yes |
| [#379](#issue-379) | Python | Native simulation after a build drops pipeline placements inside a `@MAIN` of an imported module | Yes, in process |
| [#419](#issue-419) | Python | Native simulation misses what a module imported only with `from module import name` declares: its global instances never run, and its resets and global wires stop the simulation | Yes, native and GHDL |
| [#444](#issue-444) | Python | `~` on a comparison of an `@enum` member, two structs or two arrays is Python's integer NOT in native simulation (-1 or -2, true in an `if`) | Yes, native and GHDL |
| [#477](#issue-477) | Python | Native simulation runs a function with a register, typed local or loop with its module's names as they were at its definition: a name bound below it is a `NameError`, and one bound again below it keeps its old value | Yes, native and GHDL |
| [#485](#issue-485) | Python | `~` of a plain integer (`x & ~4`) is Python's in native simulation (-5); hardware inverts only the integer's own bits (3) | Yes, native and GHDL |
| [#486](#issue-486) | Python | Native simulation leaves a typed parameter's default a plain integer when the argument is left out, so it keeps bits the hardware drops | Yes, native |
| [#476](#issue-476) | Python | `--mode raw` native simulation passes a string to or from a hardware function unconverted, so comparing one of its characters is silently false | Yes, native and GHDL |
| [#356](#issue-356) | Both | String literals containing `_` produce invalid VHDL | Yes, GHDL |
| [#357](#issue-357) | Both | A `char` register with an integer initial value: invalid VHDL in C, rejected in Python | Yes, GHDL |
| [#371](#issue-371) | Both | `@pipeline_latency`/`FUNC_LATENCY` on a wire-only body produces invalid VHDL | Yes, GHDL |
| [#288](#issue-288) | Both | A function with no timing path stops vendor-tool builds (constant-only functions fixed) | No |
| [#137](#issue-137) | Both | Internal user clocks are left unconstrained in Quartus | No |
| [#446](#issue-446) | Both | Timing a function fails when its ports outnumber the part's I/O (nextpnr-ice40, GateMate, Efinity Trion) | Python yes, nextpnr-ice40, GateMate and Efinity; C from the code |
| [#71](#issue-71) | Both | `f().x` crashes the elaborator | Yes |
| [#304](#issue-304) | Both | A missing input file gives an unhelpful error | Yes |
| [#451](#issue-451) | Both | A space in the output directory path breaks the build | Yes |
| [#381](#issue-381) | Both | After the sweep meets timing, a failed trim trial is kept and the build ends TIMING NOT MET | Yes |
| [#472](#issue-472) | Both | A build passes when a clock with a frequency goal was never timed | Python yes, nextpnr-ecp5 and Quartus; C from the code |
| [#495](#issue-495) | Both | Efinity rejects `create_clock -add`, so timing reports judge a build against a 1 ns clock | Python yes, Efinity; C from the code |
| [#494](#issue-494) | Both | With Quartus or Efinity, a timing report names a MAIN's port registers by the field only, so `x.a` and `y.a` read the same | Python yes, in process; C from the code |
| [#406](#issue-406) | Both | `--verilator --run all` crashes, and the Verilator model ignores `sim_finish()` | Yes, Python design |
| [#442](#issue-442) | Python | Look-alike plain factory arguments (`"1"` and `1`, a list and a tuple, strings equal after sanitizing) give a factory's struct one canonical name with two identities | Yes |
| [#358](#issue-358) | Python | `@enum` members named like a VHDL reserved word, or like a port of a function that uses them, produce invalid VHDL | Yes, GHDL |
| [#491](#issue-491) | Python | The `@enum` field of a struct that Python computes (a module-level constant, a list element, a plain function's result) produces invalid VHDL | Yes, GHDL |
| [#359](#issue-359) | Python | An array of a different length, or a plain integer, written to an array or struct target is accepted and produces invalid VHDL | Yes, GHDL |
| [#391](#issue-391) | Python | `AUTO_PIPELINE(f, latency=2)` of a function with a variable multiply cannot realize 2 clocks | Yes |
| [#493](#issue-493) | Python | `AUTO_FSM`, `AUTO_COMB_AREA_OPT` and `AUTO_COMB_DELAY_OPT` stop on an enum member, and on a struct or array local not written in full | Yes |
| [#402](#issue-402) | Python | A module-level struct or array constant used directly in a hardware function does not elaborate | Yes |
| [#458](#issue-458) | Python | A plain Python helper called inside an expression, or as an annotated local's value, elaborates as a hardware function and stops the build | Yes |
| [#464](#issue-464) | Python | A struct constructor as the value of a runtime-index element write stops the build | Yes |
| [#481](#issue-481) | Python | `INTRF_ASSIGN` called as `pypeline.INTRF_ASSIGN` or through a renamed import stops native simulation with a misleading error, and between global wires the first also stops the build | Yes, native and elaboration |
| [#362](#issue-362) | Python | Unsupported constructs crash with internal errors | Yes |
| [#414](#issue-414) | Python | An operator implementation with `Reg` state crashes elaboration, and native simulation gives all its uses one state | Yes |
| [#445](#issue-445) | Python | `register_inferred_ops(cmp=True)` stops every build that compares integers | Yes |
| [#455](#issue-455) | Python | An interface function rejects a module whose port halves come from two `make_stream_interface(T)` calls with one `T`, which `@hw_func` and `Inst[f]` accept | Yes |
| [#439](#issue-439) | Python | Printing a whole multidimensional character array produces invalid VHDL | Yes, GHDL |
| [#366](#issue-366) | Python | AUTO_FSM deeply opened schedules may fail to elaborate | No, needs a long AUTO_FSM search |
| [#175](#issue-175) | C | IO registers on functions that touch global wires break the build (Python fixed) | No |
| [#388](#issue-388) | C | Any C float `+` or `*` stops the build at `GET_RAW_HDL_WIRES_DECL_TEXT` | Yes |
| [#426](#issue-426) | Python | Resets are synchronous and active high only (feature request) | Yes |
| [#398](#issue-398) | Python | No formal equivalence check of generated HDL against the source or another build (feature request) | No, from the issue |
| [#418](#issue-418) | Python | Native simulation can't start registers at random values to find a missing reset (feature request) | No, from the issue |
| [#168](#issue-168) | Both | Enum literals shared by two enum types can produce invalid VHDL | No |
| [#365](#issue-365) | Both | `--coarse --sweep` may crash on narrow leaves | Not reproduced |
| [#397](#issue-397) | Both | The sweep resynthesizes every MAIN together on each pass, so whole-design synthesis dominates a multi-MAIN build (feature request) | No, from the issue |
| [#390](#issue-390) | Both | A hierarchy with inferred multiplies is sliced as if its DSP leaves shrank with it: a Karatsuba body needs 10–34 stages where ~5 would do | Yes, Vivado |
| [#447](#issue-447) | Both | Synthesis retiming moves timing tops' registers, so measured delays leave out logic (Efinity's timing runs retime today) | Python yes, Efinity and Yosys; C from the code |
| [#396](#issue-396) | Both | AUTO_PIPELINE does not know DSP48 boundaries, so its registers land in the fabric (feature request) | No, from the issue |
| [#393](#issue-393) | Both | sky130 area estimates leave out primitives whose delay is modeled from measured widths | Yes |
| [#427](#issue-427) | Both | Arrays declared `(0 to N-1)` become byte reversals in the generated Verilog, which slow its simulation | Yes, Python design |
| [#457](#issue-457) | Python | Vivado can retain state used only by simulation-control operations as hardware registers | Yes, Vivado 2019.2 |
| [#372](#issue-372) | Python | `AUTO_PIPELINE(latency=N)` adds N cuts when `@pipeline_latency` calls already supply N cycles | Yes |
| [#389](#issue-389) | Python | A path inside an imported helper is blamed on the function around it | Yes, in process |
| [#459](#issue-459) | Python | `run_all.py`'s `pdw_tb` leaves a `pipelinec_output_*` folder in the directory it was started from | Yes |
| [#479](#issue-479) | Python | A factory can't give its function a computed set of separate input ports, only one struct or array of them (feature request) | Yes, native and elaboration |
| [#403](#issue-403) | C | The top level's `#pragma INST_ARRAY` connections come out in a hash-dependent order, so `top.vhd` changes between builds | Yes |

## Wrong hardware, or simulation disagrees with hardware

### Issue #202

**[signed integer `%` gives the wrong sign when the divisor is negative][i202]**

- **Front ends:** both.
- **What happens:** signed `%` negates the remainder whenever exactly one operand is negative, which is the rule for division. C's `%` takes the sign of the dividend and Python's takes the sign of the divisor; the hardware matches neither:

  | Case | Hardware | C `%` | Python `%` |
  |---|---|---|---|
  | `7 % -2` | -1 | 1 | -1 |
  | `-7 % 2` | -1 | -1 | 1 |
  | `-7 % -2` | 1 | -1 | -1 |

  In Python, a bare `sim_call` computes the C result, so it disagrees with the hardware. `pypelinec --sim` registers the same soft operator first (`src/pypeline_sim.py:439`) and matches the hardware (verified).
- **Where to look:** C: `C_TO_LOGIC.GET_BIN_OP_MOD_INT_N_C_CODE` (`src/C_TO_LOGIC.py:17647-17651`). Python: the signed wrappers in `include/pypeline/operators/soft_div.py`, whose docstring explains why they copied the C rule. Native simulation: `SimVal.__mod__` (`src/pypeline.py:851`).
- **Reproduce:** the same function in both front ends, `smod.py` and `smod_c.c`:

  ```python
  from pypeline import *


  @MAIN(25.0)
  def top(a: int8_t, b: int8_t) -> int8_t:
      r: int8_t = a % b
      return r
  ```

  ```c
  #include "intN_t.h"
  #pragma MAIN_MHZ top 25.0
  int8_t top(int8_t a, int8_t b)
  {
    int8_t r = a % b;
    return r;
  }
  ```

  Build each with `--comb --no_synth` and simulate with this testbench. Both print the "Hardware" column above:

  ```vhdl
  library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;
  entity tb is end tb;
  architecture sim of tb is
    signal a, b, r : signed(7 downto 0);
    type pair_t is array (0 to 1) of integer;
    type pairs_t is array (natural range <>) of pair_t;
    constant cases : pairs_t := ((7, -2), (-7, 2), (-7, -2), (7, 2));
  begin
    dut : entity work.ENTITY port map (a => a, b => b, return_output => r);
    process
    begin
      for i in cases'range loop
        a <= to_signed(cases(i)(0), 8);
        b <= to_signed(cases(i)(1), 8);
        wait for 1 ns;
        report "hardware: " & integer'image(cases(i)(0)) & " % " & integer'image(cases(i)(1)) & " = " & integer'image(to_integer(r));
      end loop;
      wait;
    end process;
  end sim;
  ```

- **Workaround:** compute the remainder from the quotient, `q = a / b; r = a - q * b;`. Verified in C with the same testbench.

### Issue #60

**[chained assignment `a = b = x`][i60]**

- **Front ends:** both, and Python is worse.
- **What happens:** C fails with an internal `KeyError`. Python builds without error but drives only the first target, while native simulation assigns every target, so simulation and hardware disagree.
- **Where to look:** C: `C_AST_CONSTANT_LHS_ASSIGNMENT_TO_LOGIC` (`src/C_TO_LOGIC.py:1464`). Python: `_elab_assign` (`src/PY_TO_LOGIC.py:3009`) reads only `stmt.targets[0]`.
- **Reproduce:** `chained.py`:

  ```python
  from pypeline import *


  @MAIN(25.0)
  def top(x: uint8_t) -> uint8_t:
      a: uint8_t = 0
      b: uint8_t = 0
      a = b = x
      return b
  ```

  The build exits 0 with no warning. The generated function returns `b`'s initial value and never reads `x`:

  ```vhdl
       VAR_b_chained_py_l7_c17_ec18 := resize(to_unsigned(0, 1), 8);
       VAR_return_output := VAR_b_chained_py_l7_c17_ec18;
  ```

  Native simulation of `top(5)` returns 5. The C version (`uint8_t a = 0; uint8_t b = 0; a = b = x; return b;`) fails with `KeyError: 'a_chained_c_c_l7_c3_9a46'`.
- **Workaround:** write two assignments.

### Issue #122

**[clock enables and FEEDBACK ready signals in autopipelined logic][i122]**

- **Front ends:** both.
- **What happens:** in an autopipelined function, the clock enable and FEEDBACK variables are sampled in the first stage and delayed along with the data. So a downstream ready signal cannot stall the pipeline. Python's pipelined native simulation shows the delay; C's `--sim_comb` simulates the unpipelined logic and hides it.
- **Where to look:** `src/AUTO_PIPELINE.py:980-982`, where the clock enable and feedback variables are recorded as stage-0 inputs, and `:4695`, where the clock enable is taken from the input registers.
- **Reproduce:** the example in the issue. Not re-run here.
- **Workaround:** put a FIFO with an in-flight counter after the pipeline. Both front ends provide this as a library: `GLOBAL_VALID_READY_PIPELINE_INST` in `include/global_func_inst.h` (C) and `make_stream_auto_pipeline` in `include/pypeline/stream/stream_auto_pipeline.py` (Python).

### Issue #192

**[FEEDBACK variable with no default assignment][i192]**

- **Front ends:** Both, with different trigger shapes.
- **What happens in C:** assigning a FEEDBACK variable only inside an `if`/`else` generates `feedback_vars.reg_wr_data <= feedback_vars.reg_wr_data;`, an undriven self-assignment, and the function returns it. The values from both branches are dropped. Synthesis only warns about a net with no driver.
- **What happens in Python:** assigning `Feedback[T]` only on one arm of a runtime conditional leaves the other arm undriven in generated VHDL. Native simulation keeps the value it settled at in the previous call, a typed zero in the first, so the reproducer's unassigned cycle, its first, passes there. GHDL's zero comparison fails on that cycle.
- **Where to look:** the `FEEDBACK` pragma is parsed at `src/C_TO_LOGIC.py:532-538` and applied at `:648`. In Python, inspect the final-value connection in `FuncElaborator` and the branch input that feeds it.
- **Reproduce:**

  ```c
  #include "uintN_t.h"
  #pragma MAIN_MHZ top 25.0
  uint8_t top(uint1_t thing)
  {
    uint8_t reg_wr_data;
    #pragma FEEDBACK reg_wr_data
    if(thing)
      reg_wr_data = 1;
    else
      reg_wr_data = 0;
    return reg_wr_data;
  }
  ```

  The Python reproducer is `inst/feedback_missing_default_design.py`. Run it with
  `run_all.py --category known_issues -t feedback_missing_default_known_issue -j 1`.
  GHDL fails the assertion when the branch assigning the feedback is disabled.

- **Workaround:** assign a default before the `if`. The feedback wire is then driven from the mux.

### Issue #410

**[a `sim_print` or `sim_assert` inside a called function is dropped when the call's result is unused, and merged when two calls have the same inputs][i410]**

- **Front ends:** both; verified in Python with GHDL. The C front end runs the same pass (from the code). The generated hardware is correct: only VHDL simulation output and checks are affected.
- **What happens:** native simulation runs every call of a function and every `sim_print` and `sim_assert` in it. The generated VHDL leaves the function's instance out when nothing reads its result, and keeps one instance for two calls with the same inputs. For `@hw_func check(c) -> uint1_t` holding `sim_print(f"check c={c}")` and a `sim_assert` that fails at `c == 2`, `ok: uint1_t = check(c)` with `ok` unused prints `check c=1`, `check c=2` and fails in native simulation; cocotb + GHDL prints neither line and exits 0, so the testbench passes. Printing `ok` keeps the instance, and both simulations fail. `a = check(c)` and `b = check(c)` print `check c=1` twice per cycle in native simulation and once in GHDL. A `sim_finish()` in such a function is left out the same way (from the code).
- **Where to look:** `LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE`, called from `PY_TO_LOGIC` and `C_TO_LOGIC`. Its unused-wire loop calls `Logic.REMOVE_WIRES_AND_SUBMODULES_RECURSIVE`, which rips up a submodule whose outputs all drive nothing, and its duplicate pass merges submodules with the same function and drivers. Both skip a submodule that is itself a printf, `sim_assert` or `sim_finish` (`LOGIC.IS_SIM_CTRL_FUNC_NAME`), but not a function that contains one. A fix treats a function whose hierarchy reaches one of them as having side effects in both places. That keeps instances the pass removes today, so the VHDL of designs with such calls changes, and each synthesis run that contains one misses the synthesis cache once.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t sim_statement_call_trim_known_issue -j 1` (XFAIL while the bug is present; needs GHDL). `pypeline_sim_debug.py` runs `inst/sim_statement_call_trim_design.py`, which has both forms, and reports MISMATCH.
- **Workaround:** use the call's result, for example in a `sim_print`, and give each call different inputs.

### Issue #487

**[GHDL reads a pipeline's stage registers as undefined until they are first written][i487]**

- **Front ends:** both, simulation of the generated VHDL only (C from the code: the VHDL
  writer is shared). Native simulation and an FPGA are right.
- **Intended behavior:** a pipeline stage register starts at 0, as a `Reg` does and as native
  simulation has it.
- **What happens** (on `920ddfc0`): a `sim_assert` that reads an `AUTO_PIPELINE`'s output on
  the first clock edge passes natively and fails in GHDL, whether it reads the valid flag or
  the data. A pipeline in a `@MAIN` whose reset clears nothing fails the same way, so this is
  not only the timing of the reset. The RISC-V FSM core with `CORE_CONFIG=EXE_LATENCY_1`, a
  pipeline register inside execute and no execute output register, stops on its "unexpected
  execute response" check.
- **Where to look:** `src/VHDL.py` declares the `REG_STAGE<n>_` signals with no initial
  value, while `io_registers_r`, `manual_registers_r` and a `Reg` have one. The issue
  suggests an initial value for the stage registers the reset clears; the `no_reset` form
  needs it on all of them.
- **Reproduce:** `run_all.py --category known_issues -k pipeline_stage_initial_value -j 1`
  (XFAIL while the bug is present; needs GHDL), forms `valid`, `data` and `no_reset` of
  `inst/pipeline_stage_initial_value_design.py`.
- **Workaround:** check a pipeline's output only after `latency` cycles: count them in a
  `Reg` and put the check inside that `if`.

### Issue #370

**[factory calls that differ only inside a large numpy array elaborate as one function][i370]**

- **Front ends:** Python.
- **What happens:** a factory specialization's identity falls back to `repr()` for a numpy array argument, and numpy's repr leaves out the middle of any array of over 1000 elements (`np.get_printoptions()["threshold"]`). Two calls whose arrays differ only there get one identity, and the second becomes a `_DUPLICATE_` instance of the first, with no warning. In the issue's example the VHDL uses the first array for both calls, while native simulation uses each call's own array.
- **Where to look:** `pypeline._stable_key` (`src/pypeline.py`), which has no numpy case. The RAM generators in `include/pypeline/ram.py` hash their contents themselves and are not affected. A content case (dtype, shape and a SHA-256 of the bytes) renames the entities of every factory specialized on a numpy array, once.
- **Reproduce:** in the issue, or `python3 src/tests/pypeline_tests/known_issues_tests.py -k numpy_factory_arg_identity` (XFAIL while the bug is present).
- **Workaround:** pass a tuple (`tuple(int(v) for v in table)`) or a precomputed digest instead of the array.

### Issue #369

**[a top-level function that folds a `.latency` constant can keep its pass-1 VHDL][i369]**

- **Front ends:** Python. `.latency` is Pypeline's; the file writing is shared.
- **What happens:** a top-level `@hw_func` that is itself pipelined and reads a module-level value derived from `AUTO_PIPELINE(...).latency` can keep pass 1's entity file when pin-and-confirm needs pass 2. The re-elaborated design has the new constant, while the written file, and so its synthesis, has the old one, with no error. This needs the entity name to stay the same in both passes: the constant keeps its bit width (2 → 3, for example), and pass 2 replays pass 1's slices.
- **Where to look:** `AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES` writes each entity file once per process (`_NON_ZERO_CLK_FILES_WRITTEN`). A top-level function's `TimingParams.BUILD_HASH_EXT` covers its children's names and its slices, not its own body. Clearing the set on every re-elaboration renames nothing, and `VHDL.WRITE_TEXT_IF_CHANGED` already leaves identical files alone.
- **Reproduce:** in the issue, or `python3 src/tests/pypeline_tests/known_issues_tests.py -k latency_constant_entity_reuse` (XFAIL while the bug is present). The reproducer elaborates twice in one process, the way pass 2 does, instead of running a sweep.
- **Workaround:** produce the function from a factory that takes the value as an argument (`make_folds_latency(lat)`), so a changed value renames it. Factory closures that capture the value are renamed this way already, which is why `make_stream_auto_pipeline`'s FIFO sizing and AUTO_MULTI_CYCLE handshakes are not affected.

### Issue #385

**[`scope=` operator registrations are ignored on top-level functions and leak through shared callees][i385]**

- **Front ends:** Python.
- **What happens:** `register_operator(..., scope=f)`, and the `scope=` of the library's `register_*` helpers (`register_soft_ops(scope=my_func)` in the guide), are meant to apply a registration only while `f` is elaborated. Native simulation applies it to `f` and everything `f` calls. Hardware elaboration differs in three ways:
  - **Top-level functions:** on a plain module-level `@hw_func`, the registration is ignored. With `register_soft_add(scope=f)`, `f` is built with the built-in `BIN_OP_PLUS`, with no warning. A scoped operator on a `@struct` type is then missing altogether, and the build stops with the internal error `('Is built in C function named', 'BIN_OP_PLUS_pair_t_…', …, 'raw VHDL or not?')`, while native simulation runs the registered operator.
  - **Shared callees:** on a factory closure, the registration applies, to its callees too. But a callee is one entity, and its name does not include the registrations it looked up. A callee reached from a scoped and an unscoped caller is built once, under whichever caller is elaborated first, and both callers use it. Swapping the two calls in the `@MAIN` switches both callers between the soft and the built-in adder.
  - **An earlier unscoped lookup:** `pypeline._resolve_generic_operator` memoizes a lookup that a global matcher registration answers into the exact-type registry, and an exact-type entry wins before any matcher is scanned. Pushing a scope clears only the matcher cache. So once any unscoped function has looked up an operator on the same types, a scoped matcher registration for them is ignored, even on a factory closure. The default comparisons, negate, shifts, `/` and `%` are matcher registrations, so a scoped comparator flavor loses to the default whenever another function compares the same types first. A library therefore can't choose an operator flavor for one of its functions: whether the scope applies depends on what the design elaborates first. On the iCE40 UP5K, the default parallel-prefix comparator costs about 57 logic cells per 32-bit less-than, against about 33 for `register_soft_cmp_sub_swapped` (Yosys 0.48+51, `synth_ice40 -abc9`, one unsigned and one signed compare).

  Native simulation sends integer `+`, `-` and `*` to the built-in arithmetic whatever is registered, so those results agree with the hardware. Comparisons, division, modulo, shifts, unary operators and `@struct` operators do dispatch to registered implementations in simulation.
- **Where to look:** `PARSE_FILE` Step 7 (`src/PY_TO_LOGIC.py`) elaborates top-level functions without `_push_scoped_registrations`; `_elaborate_live_func` pushes them for factory closures and operator targets. The `@hw_func` wrapper in `src/pypeline.py` pushes them in native simulation. `_resolve_generic_operator` (`src/pypeline.py`) writes a resolved global matcher entry into `_operator_registry`, which `_push_scoped_registrations` doesn't clear or shadow. The docs disagree: the guide's Custom Operators section says `scope=` covers "only my_func's own body", and `register_operator`'s docstring says "and its callees". The chosen direction is the native simulation's: a scope reaches callees, and a callee's entity name includes the registrations it looked up, so unrelated scopes add no entities.
- **Reproduce:** `python3 src/tests/pypeline_tests/known_issues_tests.py -t scoped_operator_registration_known_issue` (XFAIL while the bug is present; a few seconds, in process). The designs are `src/tests/pypeline_tests/inst/scoped_operator_top_level_design.py`, `scoped_operator_shared_callee_design.py` and `scoped_operator_memo_design.py`.
- **Workaround:** in a design, register globally, without `scope=`, and pin the exceptions back to the built-in operator with exact-type `INFERRED` registrations, as `operator_scope_test.py` does. That works for `+`, `-` and `*` only: comparisons have no inferred lowering, so pinning them stops the build ([#445][i445]). A library can't register globally without changing every design that imports it, so it has no workaround: write the function so it doesn't need another operator flavor.

### Issue #436

**[a `scope=` operator registration outlives its scope function and attaches to an unrelated function that reuses its address][i436]**

- **Front ends:** Python.
- **Intended behavior:** a scoped registration applies only while the function it was registered on (and its callees) is elaborated or simulated, and ends when that function is collected. A function never registered in any scope gets no scoped implementations and is not treated as scoped.
- **What happens:** `register_operator`, `register_left_operator`, `register_unary_operator` and `register_mux_impl` with `scope=fn` key their tables (`_scoped_funcs`, `_scoped_*_registry`, `_scoped_generic_*_registry` in `src/pypeline.py`) by `id(fn)`, keep neither `fn` nor a weak reference, and are never cleared. Scope functions die routinely: `AUTO.py` and `AUTO_FSM.py` register `INFERRED` on generated wrappers, the libraries `operators/soft_mult.py`, `soft_add.py`, `comb_opt.py` and `floating_point.py` on factory-made functions, and re-parsing frees them. A later function at the same address then:
  - elaborates and simulates with the dead scope's operator implementations (`_push_scoped_registrations`), so its hardware can change, and its results too when a registration is not equivalent to the operator;
  - is reported by `AUTO_COMB_OPT.prepare`'s purity gate as "scoped operator implementations retained", so its optimization is skipped depending on memory layout: `auto_comb_delay_opt_test.py` passes or fails from run to run, with the checkout's location, the output root and how the test is started. It is registered as `known_issues:auto_comb_delay_opt_known_issue`, which reports XFAIL or XPASS at random until this is fixed.

  From the code (not observed): `_push_fallback_registrations` raises "fallback registrations must use type matchers, not exact types" if its scope's id matches a dead scope with exact-type entries.
- **Where to look:** the `register_*` functions and `_push_scoped_registrations` in `src/pypeline.py`; `AUTO_COMB_OPT.prepare`; the [complexity review finding](code_reviews/complexity_review/pypeline_COMPLEXITY_REVIEW.md) and its [experiment](code_reviews/complexity_review/REVIEW_EXPERIMENTS.md#scoped-operator-identity-reuse). Fix: key by the function object (weak references, or store the scope and compare identity), then register `auto_comb_delay_opt_test.py` in `elab_introspect` again.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t scoped_registration_id_reuse_known_issue -j 1` (XFAIL while the bug is present; under a second). It asserts a collected scope leaves no entry (fails on every run) and, when the allocator reuses the address, that the new function inherits nothing. The design is `src/tests/pypeline_tests/inst/scoped_registration_id_reuse_test.py`.
- **Workaround:** none reliable. Keeping your own scope functions alive stops their addresses being reused; the compiler's generated scopes are out of reach.

### Issue #482

**[`not n` and `1 < n < 6` build wrong hardware without an error][i482]**

- **Front end:** Python.
- **Intended behavior:** Python's, which native simulation gives: `not n` is one bit, true
  only when `n` is 0, and `1 < n < 6` is `1 < n and n < 6`.
- **What happens** (on `60242720`), with no error or warning:
  - `not n` inverts every bit of `n`. An `if`, or a ternary's condition, then takes it as
    true for every value but the one with all bits set, and `x: uint8_t = not n` gets the
    inverted bits. `not` of a one-bit value, a comparison or an `and`/`or` is right.
  - a chained comparison keeps only its first comparison: `1 < n < 6` is `1 < n`.
- **Where to look:** `src/PY_TO_LOGIC.py`. `FuncElaborator._elab_unary` builds `not` as the
  same bitwise NOT as `~`; `_elab_bool_op` already compares each operand with 0
  (`wrap_neq0`). `_elab_compare` reads only the first operator and the first comparator.
- **Reproduce:** `run_all.py --category known_issues -k logical_not_multibit -k chained_comparison -j 1`
  (XFAIL while the bug is present), which compares native simulation with GHDL on
  `inst/logical_not_multibit_design.py` and `inst/chained_comparison_design.py`.
- **Workaround:** write `n == 0`, and `1 < n and n < 6`.

### Issue #460

**[A stateful function in an unselected ternary arm advances in hardware][i460]**

- **Front end:** Python.
- **What happens:** native simulation runs a ternary arm only when it is selected, and an `and`/`or`
  operand only when it is reached, as Python does. The hardware calls every one of them
  every cycle, with no clock enable, so a stateful callee's registers advance in cycles
  where simulation left them alone.
- **Where to look:** `FuncElaborator._elab_if_expr` and `_elab_bool_op` (`src/PY_TO_LOGIC.py`). Calls to
  struct methods already go through `_elab_if` there (the `_has_method_call` check);
  doing that for any stateful callee is the likely fix, and it changes the hardware of
  designs that use one in a ternary.
- **Reproduce:** `run_all.py --category known_issues -t stateful_unselected_operand_known_issue -j 1` (XFAIL while the bug is present). `inst/stateful_in_unselected_operand_design.py`
  compares native simulation with GHDL.
- **Workaround:** write an `if` statement.

### Issue #425

**[a local declared again does not start fresh, and a binding of another type is not rejected][i425]**

- **Front end:** Python.
- **Intended behavior:** a local has one type, set by its annotation or, without one, by
  the value first bound to it. A declaration executed again, in a later iteration of an
  unrolled loop or as a second annotation of the same name, must repeat that type, and it
  starts the local fresh: zero, or its initializer, as the first declaration did. Nothing
  from the earlier binding stays visible. A later binding without an annotation keeps the
  type, so an integer value is truncated to it, as for any typed local. A declaration with
  another type, or a binding of a struct or array value of another type, is an
  elaboration error naming the local and both types.
- **What happens:** each form below differs from that. A declaration with an initializer
  and the same type starts fresh in both simulators, as does a scalar declaration without
  one.
  - `record: pair_t` with no initializer in each iteration of an unrolled loop: the
    hardware still sees the field the previous iteration wrote (GHDL reads 128, native
    simulation reads zero).
  - `value = data` then `value = value + 128`, with no annotation and no loop: the
    hardware truncates the sum to `uint8_t` (0), and native simulation keeps the 9-bit
    sum (256). Any unannotated local bound to a wider value differs this way.
  - `result = pair_t(...)` then `result = other_t(...)`: elaboration stops at the next
    field read with `'pair_t_lo_uint8_t_hi_uint8_t' has no field 'another'`, which names
    neither `result` nor `other_t`. Native simulation runs it.
  - The same with `result = make_other(x)`, a call returning `other_t`, and no field read
    after it: elaboration passes, and VHDL generation exits with `Cant support this
    assignment in vhdl?`, printing the call's output wire, `DRIVING` and `result`'s
    wire. Native simulation runs it.
  - `count: uint4_t = ...` then `count: uint8_t = ...`: accepted in both simulators, and
    the hardware uses the new type.
  - `record: pair_t = ...` then `record: other_t = ...`: elaboration passes. In an
    unrolled loop, VHDL generation then exits with `Cant support this assignment in
    vhdl?`, because the first declaration's `pair_t` zero constant still drives the
    `other_t` wire. Native simulation runs it.
- **Where to look:** `FuncElaborator._declare_var` in `src/PY_TO_LOGIC.py` adds the base
  wire and a new zero driver, but keeps the earlier write aliases and descendant `env`
  entries, so `record.hi` resolves to the previous iteration's write. It never compares
  the new type with an existing declaration's. `_write_ref` types each alias from the base
  wire's type and doesn't check a struct value's type. In native simulation, Rule 2's cast
  (`_TypedAnnAssignRewriter` in `src/pypeline.py`) applies only to names that have an
  annotation, so an unannotated local is never cast to the type of its first value.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -k local_one_type -j 4`
  (all XFAIL while the bug is present).
  - `local_one_type_fresh_struct_known_issue` and `local_one_type_wider_value_known_issue`
    compare native simulation with GHDL on
    [`inst/local_one_type_design.py`](../src/tests/pypeline_tests/inst/local_one_type_design.py),
    one `-D FORM=` each, and assert the intended value.
  - `local_one_type_errors_known_issue` runs
    [`inst/local_one_type_test.py`](../src/tests/pypeline_tests/inst/local_one_type_test.py),
    which parses the three type-change forms in process and checks that each error names
    the local and both types.
- **Workaround:**
  - Give a struct declaration that runs again an initializer
    (`record: pair_t = pair_t(lo=0, hi=0)`).
  - Annotate a local whose value can grow (`value: uint8_t = data`), so that both
    simulators truncate.
  - For a value of another type, use another name or a field of a declared results
    struct. The memory map keeps each device's result this way.

### Issue #411

**[a local first assigned inside a runtime `if` is unknown after the `if`][i411]**

- **Front ends:** Python.
- **What happens:**
  - A name that does not exist before a runtime `if`, and is assigned in both of
    its arms, is unknown after the `if`. Elaboration stops with
    `ElaborationError: Unknown name 'value'`, which does not say why. Annotating the
    assignment in each arm (`value: uint8_t = a`) does not help. A ternary that
    introduces a name, `value = a if sel else b`, fails the same way, because it
    lowers to the same `if`. The code is valid Python, and native simulation runs it
    as a mux. A compile-time constant condition is not affected.
  - When the arms assign constants (`k = 3` and `k = 4`, or `k = 3 if count > 1
    else 4`), elaboration does not stop: after the `if` the name holds the else
    arm's constant every cycle in hardware, while native simulation takes the arm the
    condition picks (GHDL prints `k=4` where native simulation prints `k=3`). From the
    code, the same holds for every later use of the name, such as an index
    (`MODULES[k].port`).
  - A name bound to a constant before the `if` (`k = 0` or `k = uint8_t(0)`) also holds
    one constant every cycle, and nothing is printed (on `75ab7c7c`). When an arm assigns
    another constant, it is that one. When the arms assign runtime values, even both of
    them, it is the constant from before the `if`: after `k = 0`, `if c: k = x` leaves
    the hardware at 0. `elif`, `match`, a ternary (`k = x if c else k`) and an `if` in an
    unrolled loop do the same. An augmented assignment of a runtime value in an arm
    (`k += x`) stops elaboration instead.
- **Where to look:** `FuncElaborator._elab_if`. Its `_collect_new` skips every
  variable that is not in the pre-`if` environment (`env_snap`), so no mux is
  emitted for it, and the restored environment does not contain it.
  `FuncElaborator._elab_assign` lowers a runtime ternary into that `if`. For
  constants, `_elab_assign` binds the right-hand side into `const_env` whenever the
  name is not a hardware local, and `_elab_if` neither snapshots nor merges
  `const_env`, so each arm's bindings land in turn. A name that was a constant is not in
  `env_snap` either, so a runtime value an arm assigns gets no mux, and later reads find
  the `const_env` binding. A fix
  can mux a name that both arms assign and give it the arms' common type, and
  reject a name assigned in only one arm with a message that names it, unless it was
  bound to a constant before the `if`: that constant is then the other arm's value. It must
  keep the width checks on the two arms. Constants the arms disagree on must become
  hardware (or an error), while a constant both arms agree on, and any binding under a
  constant condition, stays an elaboration-time value. A module can't be muxed:
  binding one inside a runtime `if` is already an `ElaborationError`.
- **Reproduce:** the [design](../src/tests/pypeline_tests/inst/if_branch_local_design.py)
  has an `if`/`else` and a ternary MAIN. It is registered as
  `known_issues:if_branch_local_known_issue` (XFAIL while the bug is present). The
  constant form's [design](../src/tests/pypeline_tests/inst/if_branch_const_design.py)
  is registered as `known_issues:if_branch_const_if_known_issue` and
  `if_branch_const_ternary_known_issue`, and with a constant bound before the `if` as
  `if_branch_const_rebound_{const,one_arm,both_arms}_known_issue`, native simulation
  against GHDL (XFAIL while they differ). After a fix, check both selector values in
  native simulation and GHDL, then promote the reproducers to normal coverage.
- **Workaround:** declare the local before the `if` (`value: uint8_t`). For a
  ternary, annotate the assignment (`value: uint8_t = a if sel else b`). For constant
  arms, declare the local first (`k: uint8_t`), for a ternary too: annotating a
  constant ternary (`k: uint8_t = 3 if c else 4`) fails because its arms have
  different widths. For a constant bound before the `if`, declare its type there
  (`k: uint8_t = 0`).

### Issue #441

**[A top-level name in the design replaces a name a library-generated function uses][i441]**

- **Front end:** Python.
- **Intended behavior:** a function uses its own module's names, whatever the top design
  binds, as in Python. The design's names apply to the design's own functions.
- **What happens** (on `75ab7c7c`): some functions of an imported module take a name from
  the design when the design's top file binds it too. With `OFFSET = 3` in the module and
  `OFFSET = 100` in the design, the hardware adds 100 where native simulation adds 3.
  With a `step()` in both, the module's function calls the design's. Nothing is printed.
  It happens in:
  - a function or `@MAIN` that a factory made;
  - a struct method;
  - a function that reads `context`;
  - a function a library generates with `_exec_generated_func`. A top-level `CORE = 0`
    (or `CORE = param("CORE", 0)`) replaces the generated stream RAM module's `CORE`
    callable, and the build stops with `Call to unknown function 'CORE'`. The other
    generated namespaces (`make_ram`'s `RAM_OUT_T` and `VHDL_TEXT`, the stream interface
    casts' `plain_t` and `half_t`) are exposed the same way, from the code.

  A design value that hardware can't use, such as a string, stops the build with
  `Module global 'OFFSET' (str) is not a hardware-usable value`. A module's
  `second = AUTO_PIPELINE(second)`, called from a function above it, stops the same way.
  Other module-level functions use their own module's names, also when called through a
  list, an `Inst[f]` or a design's `AUTO_PIPELINE(f)`.
- **Where to look:** `FuncElaborator._elaborate_live_func` in `src/PY_TO_LOGIC.py` merges
  the callee's module globals, then the top design's globals, then closure values, so
  every function it elaborates itself is affected. It hands a plain module-level function
  to `_elaborate_top_level_def`, which uses that function's own globals. Check
  the other consumers of that merged namespace before changing the precedence.
- **Reproduce:** `run_all.py --category known_issues -k top_global_shadows -j 2` (XFAIL
  while the bug is present; the `module` forms need GHDL).
  [`top_global_shadows_module_design.py`](../src/tests/pypeline_tests/inst/top_global_shadows_module_design.py)
  compares native simulation with GHDL, one registration per form, and agrees with
  `-D FORM=plain`. The
  [`top_global_shadows_library_design.py`](../src/tests/pypeline_tests/inst/top_global_shadows_library_design.py)
  control with `-D SHADOW_CORE=0` elaborates.
- **Workaround:** give the design's name another spelling. The CPU fixtures bind
  `CORE_STYLE = param("CORE", ...)`, retaining the
  public `-D CORE=...` spelling without shadowing the generated callable.

### Issue #416

**[a wire that only a simulation-only `@MAIN` reads or drives gets no top-level port][i416]**

- **Front end:** Python; simulation-only `@MAIN`s are Python-only. Verified on the working
  tree based on `fc2fd4d5`.
- **What happens:** a build leaves out the simulation-only `@MAIN`s (`@MAIN` over
  `@sim_input` or `@sim_output`) of a testbench, and with them the uses of the wires that
  connect the testbench to its hardware.
  - A `Wire[T]` that hardware writes and only a `@sim_output` `@MAIN` reads gets no reader
    and no port. Nothing then observes the logic that computes it, so synthesis removes that
    logic without a warning, and the build's timing and area describe less than the design.
  - A `Wire[T]` that only a `@sim_input` `@MAIN` drives stops elaboration with
    `Global Wire 'stim' must be written by at least 1 function, got 0`. An `Input[T]`
    driven the same way already becomes a top-level input port.
- **Proposal:** give each such wire a top-level port: an output for a wire that a
  simulation-only `@MAIN` reads, an input for one it drives. A build then cuts out the
  testbench functions and keeps the hardware they connect to.
- **Where to look:** simulation-only `@MAIN` bodies are never elaborated, so
  `LOGIC.BUILD_GLOBAL_WIRE_ACCESS` records none of their reads and writes. The global wire
  checks after it in `PY_TO_LOGIC._PARSE_FILE_ONCE` raise the writer error, and
  `VHDL.WRITE_MULTIMAIN_TOP` ports only `parser_state.input_wires` and `output_wires`.
  Native simulation already finds the wires a `@sim_input` or `@sim_output` body names
  (`_GlobalWireRewriter` in `pypeline.py`, applied by `_sim_type_wrap`); the elaborator
  would need the same list.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t sim_only_wire_ports_known_issue -j 1`
  (XFAIL while the feature is missing). [`inst/sim_only_wire_ports_test.py`](../src/tests/pypeline_tests/inst/sim_only_wire_ports_test.py)
  builds a design for each case with `--no_synth` and looks for the wire's port in
  `top.vhd`. It runs both cases before it reports.
- **Workaround:** declare the wire `Output[T]` when hardware writes it and a checker reads
  it, or `Input[T]` when the stimulus drives it. A `@sim_output` body reads an `Output[T]`
  by name, and a `@sim_input` drives an `Input[T]`.

### Issue #456

**[Names that become one VHDL name: struct fields or global wires differing only in case, and names equal once made legal VHDL][i456]**

- **Front end:** Python.
- **Intended behavior:** one rule for every scope whose names VHDL holds together (the
  locals and parameters of a function, the fields of one struct, the global wires of one
  design): two names that become one VHDL name are an elaboration error naming both,
  before any VHDL is written, as two locals that differ only in case already are
  (`FuncElaborator._hw_name`, "VHDL identifiers are case-insensitive").
- **What happens:** VHDL identifiers ignore case, and Pypeline makes a name legal VHDL by
  normalizing its underscores (`_sanitize_vhdl_name`: `x_` becomes `x`). Two forms pass
  elaboration:
  - Names equal once made legal VHDL merge into one VHDL variable, record element or
    wire, with at most an "auto-mangled" warning: two locals (`x`, `x_`), two fields of
    one struct (`rx_count`, `rx_count_`) or two global wires. The hardware reads the last
    value written to either name, where native simulation keeps two:
    `r = x + x_` with `x = n` and `x_ = n + 1` gives 1, 3, 5 natively and 2, 4, 6
    through GHDL.
  - Two fields of one struct (`value`, `VALUE`), or two global wires (`w`, `W`), that
    differ only in case are written as one record with two elements of one name: the
    struct's record in `c_structs_pkg.pkg.vhd`, or a function's `*_global_to_module_t`
    record in `global_wires_pkg.pkg.vhd`. GHDL rejects the package: `identifier "value"
    already used for a declaration`.

  Every name that becomes a struct field reaches the field forms: `@struct` and
  `@interface` fields, and a `MemoryMap`'s device names, which `MemoryMap.add` compares
  exactly, so `add("Uart", ...)` beside `add("uart", ...)` gives the map's records both
  fields.
- **Where to look:** `FuncElaborator._hw_name` keeps `_vhdl_names_lower` (lowercased VHDL
  name to VHDL name), and raises only when the two VHDL names differ, so a second Python
  name with the same VHDL name passes; keeping the Python name instead would catch both
  forms. `PY_TO_LOGIC._register_struct_recursive` keys a struct's fields by
  `_sanitize_vhdl_name(field)`, so the second field replaces the first, and
  `_discover_global_wires` registers mangled wire names without comparing them. Enum
  members ([#358][i358]) are another name emitted without the check.
- **Reproduce:** `run_all.py --category known_issues -k vhdl_name_collision -j 2`, one
  registration per form (`vhdl_name_collision_case_fields_known_issue`, `_case_wires_`,
  `_sanitized_locals_`, `_sanitized_fields_`, `_sanitized_wires_`; XFAIL while the bug is
  present). `inst/vhdl_name_collision_test.py --form <form>` parses one design in process
  and asserts the error.
- **Workaround:** choose names that differ by more than case and stay distinct once made
  legal VHDL ([Source Naming Rules](pypeline_guide.md#source-naming-rules)), `MemoryMap`
  device names included. Heed an "auto-mangled" warning: rename the name it reports.

### Issue #475

**[A struct method that reads `context.clock` can't be used from two clock domains](https://github.com/JulianKemmerer/PipelineC/issues/475)**

- **Front end:** Python.
- **Intended behavior:** a hardware function that reads `context`, a struct method
  included, is built once for each context that uses it
  ([the guide](pypeline_guide.md#elaboration-context-clock-and-target-information)).
- **What happens** (on `c1ad23fd`): take a method `read` that returns
  `self.x + int(context.clock.mhz)`, used by a 25 MHz and a 100 MHz `@MAIN`. It depends
  on what calls `p.read()`:
  - Another method (`method`), or a function a factory made (`factory`): the build
    succeeds, and both MAINs instantiate the same entity, which adds 25.
  - The MAINs themselves: the build stops with `Specialization collision for
    'point_t_..._method_read'`, though the design has no factory. So does
    `point_t.read(p)`, a method that also writes its receiver, and one that reads the
    clock through a hardware function it calls.
  - A top-level hardware function (`func`): the build stops with `context.clock is unavailable
    because no clock domain is bound`, on one clock too.

  Native simulation can't show the difference: it refuses a design with two clocks.
- **Where to look:** two causes. `FuncElaborator._elaborate_live_func`
  (`src/PY_TO_LOGIC.py`) adds the `_ctx_<digest>` suffix only when the caller passes no
  `key`, and `_elab_call` always passes one for a struct method.
  `ContextAnalysis._scan` (`src/pypeline.py`) follows a call only when its callee is a
  function it can look up by name, so it misses `p.read()`, where the type of `p` decides
  the callee, and the caller counts as reading no context. Fixing only the first leaves
  the last three forms (`func`, `method` and `factory` in the reproducer).
- **Reproduce:** `run_all.py --category known_issues -k method_context_clock -j 2` (XFAIL
  while the bug is present), one registration per form.
- **Workaround:** use a free function that takes the struct as an argument.

### Issue #488

**[Interface functions drop the spaces in a call's arguments][i488]**

- **Front end:** Python.
- **Intended behavior:** an argument or a return value means what it means in Python,
  however it is spaced, split over lines or commented.
- **What happens** (on `19d162d0`): `make_hw_func_from_interface_func` strips the
  whitespace out of the source text of each call argument, positional or keyword, and of
  each return value. Native simulation and hardware run the same generated source, so
  they agree on the wrong result:
  - A string silently loses its spaces: `"a b"` reaches a `char_t[3]` parameter or
    returned field as `"ab"`, so its middle character is `b`.
  - An operator that needs a space stops with a `NameError` (`not v` becomes `notv`).
  - A comment inside an argument written over several lines swallows the rest of it, and
    generation stops with `'(' was never closed`.
- **Where to look:** `_bind_call_args` and `_return_leaf_map` in
  `include/pypeline/interface_func.py` call `_norm`, which joins the text without its
  whitespace so that it can match port names. `ast.unparse(node)` normalizes the text
  without changing its meaning; tried, it gives the intended values in native simulation
  and GHDL for every form of the reproducer. It also changes the generated source
  (`a+b` becomes `a + b`), and so the source positions in instance names.
- **Reproduce:** `run_all.py --category known_issues -k interface_func_argument_spaces -j 2`
  (XFAIL while the bug is present), one registration per form of
  `inst/interface_func_argument_spaces_design.py`.
- **Workaround:** give the value to a typed local first (`s: char_t[3] = "a b"`) and pass
  or return the local: plain statements keep their text.

### Issue #492

**[A `char_t` field in a register's initial value starts at the wrong character][i492]**

- **Front end:** Python. The `char` branch at fault is the one of [#357](#issue-357).
- **Intended behavior:** the register starts at the characters given, and at 0 past the end
  of the string or where the field is left out, as in native simulation.
- **What happens** (on `7975831f`): in `config: Reg[config_t] = config_t(...)`, where a
  `char_t` or `char_t[N]` field holds the character codes native simulation computed:
  - A code of one digit is taken for that digit's character, with no error or warning. So a
    field left out, or given `""`, starts at 48 (`'0'`) in hardware. Leaving a field out
    was a native simulation error before #484 was fixed.
  - Any other code is invalid VHDL: `name="abc"` gives `character'pos('97')`, and GHDL stops
    with `unexpected token ''' in a primary`.

  Fields of nested structs and arrays of structs do the same. A register with no initial
  value is right.
- **Where to look:** `INIT_PYTHON_VAL_TO_VHDL_INIT_STR` in `src/VHDL.py` passes the integer to
  `CONST_VAL_STR_TO_VHDL`, whose `char` branch expects a C character literal. Returning
  `to_unsigned(<code>, 8)` for an integer of type `char` there makes both forms of the
  reproducer match GHDL (tried). The `ElaborationError` for a `Reg` whose element type is
  `char_t`, in `PY_TO_LOGIC._elab_ann_assign`, doesn't look inside structs.
- **Reproduce:** `run_all.py --category known_issues -k char_field_reg_init -j 2` (XFAIL while
  the bug is present; needs GHDL), forms `text` and `left_out` of
  `inst/char_field_reg_init_design.py`.
- **Workaround:** declare the field `uint8_t[N]`, which takes a string or numbers, or give the
  register no initial value, so that all of it starts at 0.

### Issue #318

**[Vivado removes logic it treats as a timing loop][i318]**

- **Front ends:** unknown. The reproducer is C float math. Python shares the VHDL emitter but uses a different float library.
- **What happens:** Vivado alone reports `CRITICAL WARNING: [Synth 8-326] inferred exception to break timing loop`, and the bitstream misbehaves (confirmed on hardware in the thread). Quartus and yosys with nextpnr find no loop.
- **Where to look:** the root cause is unknown. PipelineC already notices the warning: `src/VIVADO.py:79` prints it and `:186` prints `TIMING LOOPS!`, but the build carries on.
- **Reproduce:** needs Vivado.

  ```c
  #pragma PART "xc7a100tcsg324-1"
  #include "uintN_t.h"
  #pragma MAIN main
  float main(float a, float b, uint16_t x)
  {
    float fconst = 1.23;
    float fx = (float)x;
    float mults = (fx * fconst) * a;
    float rv = mults + b;
    return rv;
  }
  ```

- **Workaround:** reorder the expression. `fx * (fconst * a)` does not trigger it.

### Issue #367

**[an explicit cast that narrows a signed value gives the wrong result][i367]**

- **Front ends:** C only. Python casts use a different lowering and are correct.
- **What happens:** the explicit-cast entity resizes the signed value to the target width before converting it, and `numeric_std`'s signed `resize` keeps the sign bit when it truncates. So `(uint8_t)x` is wrong whenever `x` does not fit the target type, while the implicit conversion `uint8_t y = x;` is right:

  | `x` (`int16_t`) | `(uint8_t)x` in hardware | `uint8_t y = x;` in hardware | C |
  |---|---|---|---|
  | 200 | 72 | 200 | 200 |
  | -129 | 255 | 127 | 127 |

- **Where to look:** `RAW_VHDL.GET_CAST_C_BUILT_IN_C_ENTITY_WIRES_DECL_AND_PROCESS_STAGES_TEXT` (`src/RAW_VHDL.py:4160`) emits `unsigned(std_logic_vector(resize(rhs,8)))`. `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS` (`src/VHDL.py:5604`) converts first and is correct. A fix changes the VHDL of every existing C design that narrows a signed value through a cast (see `docs/pypeline_DESIGN.md`, scalar casting).
- **Reproduce:** in the issue: two C functions and a GHDL testbench.
- **Workaround:** narrow with an assignment instead of a cast.

### Issue #376

**[a conversion between float formats wraps out-of-range values, and no timing sees its logic][i376]**

- **Front ends:** C only. Python floats are library code under `include/pypeline/`.
- **What happens:** converting between two float formats, such as `float` to `float_5_10_t` by assignment or return, is not an operator. The C front end leaves the connection as is, and VHDL emission wraps it in the VHDL function `resize_float_e_m_t`, inline in the converting function's body. That has two effects:
  - **Wrong values:** the exponent is rebiased and truncated without a range check, so values outside the target format wrap to unrelated in-range values. The mantissa is truncated, not rounded. Simulated in GHDL, `float` to `float_5_10_t`:

    | Input | `float_5_10_t` in hardware | Expected |
    |---|---|---|
    | 1.0 | `0x3C00` (1.0) | `0x3C00` |
    | 65504.0 | `0x7BFF` (65504) | `0x7BFF` |
    | 1e10 | `0x40A8` (about 2.33) | `0x7C00` (infinity) or `0x7BFF` |
    | 1.5e5 | `0x4093` (about 2.29) | `0x7C00` (infinity) or `0x7BFF` |
    | 1e-10 | `0x36DF` (about 0.43) | `0x0000` |

  - **Untimed logic:** the rebias adder and zero-detect mux sit in the user function's own body, not in a submodule. In the default hierarchy mode, delays are measured on operators and estimated for their callers from those operators, so the planner never counts this logic. The final whole-design timing report does include it. A function whose body is only such a conversion has no submodules, so `SYN.LOGIC_IS_ZERO_DELAY` classifies it as wiring and it is not timed on its own either ([PR #374][p374]).
- **Where to look:** `C_TO_LOGIC.py`'s assignment handling skips float-to-float connections (comment `Float casting is wires in VHDl for now`) just before the code that builds a `CAST_` submodule for int-to-float and float-to-int. `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS` emits the `resize_float_e_m_t(...)` call, and `resize_float_e_m_t` itself is in the package text `VHDL.py` writes. A mixed-format binary operator converts its operands the same way (`LOGIC.C_FLOAT_TYPES_TO_COMMON_TYPE` picks the narrower format). A likely fix is a `CAST_` operator for float-format changes, so the conversion is a measured leaf with range handling.
- **Reproduce:** `python3 src/tests/pypeline_tests/known_issues_tests.py -k float_format_cast` (two XFAILs while the bug is present: `float_format_cast_wraps_known_issue` simulates `to_half` in GHDL, `float_format_cast_inline_logic_known_issue` finds the inline call). The design is `src/tests/pypeline_tests/inst/float_format_cast_design.c`. A mixed-format `+` would show the operand conversion too, but currently stops the build at the float-add bit-manipulation helper ([#388][i388]).
- **Workaround:** none verified. Values already within the target format's range convert correctly, apart from mantissa truncation (1.0 and 65504 above).

### Issue #82

**[reusing `--out_dir` silently builds the old C code][i82]**

- **Front ends:** C only. Python re-parses on every run.
- **What happens:** `PARSE_FILE` first looks for `<out_dir>/<file>.parsed` and, if it exists, uses it without checking whether the source changed. The build prints `Already parsed C code for … using cache …`, exits 0, and generates hardware for the old source. The default output directory is new for every run, so this only bites when `--out_dir` is reused.
- **Where to look:** `C_TO_LOGIC.PARSE_FILE` (`src/C_TO_LOGIC.py:7697-7706`) and `GET_PARSER_STATE_CACHE_FILEPATH` (`:7529`), which keys the cache on the file's base name only.
- **Reproduce:**

  ```c
  #include "uintN_t.h"
  #pragma MAIN_MHZ top 25.0
  uint8_t top(uint8_t x)
  {
    return x + 1;
  }
  ```

  Build it with `--comb --no_synth --out_dir out`. Change `x + 1` to `x + 2` and build again with the same `--out_dir`. `out/top/top_0CLK_*.vhd` still contains `to_unsigned(1, 1)`.
- **Workaround:** a new `--out_dir` for every build, or delete `<out_dir>/<file>.parsed` first.

### Issue #146

**[a `static` declared inside an `if` never updates][i146]**

- **Front ends:** C. A Pypeline `Reg` declared inside a runtime `if` is an error that says
  where to declare it.
- **What happens:** the design used to be rejected; now it builds, but the register never takes the updated value. In the generated VHDL the incremented value only feeds the output, and `REG_VAR_count` keeps the old one.
- **Where to look:** `C_AST_STATIC_NON_CONST_DECL_TO_LOGIC` (`src/C_TO_LOGIC.py:3384`), reached from the static-declaration check in `C_AST_DECL_TO_LOGIC` (`:3583`).
- **Reproduce:**

  ```c
  #include "uintN_t.h"
  #pragma MAIN_MHZ top 25.0
  uint8_t top(uint1_t en)
  {
    uint8_t rv = 0;
    if(en){
      static uint8_t count;
      count += 1;
      rv = count;
    }
    return rv;
  }
  ```

  With this testbench, the output is 1 on every cycle; C gives 1, 2, 3, 4. Moving only the `static` line above the `if` gives 1, 2, 3, 4.

  ```vhdl
  library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;
  entity tb is end tb;
  architecture sim of tb is
    signal clk : std_logic := '0';
    signal en : unsigned(0 downto 0) := "1";
    signal r : unsigned(7 downto 0);
  begin
    dut : entity work.ENTITY port map (clk => clk, CLOCK_ENABLE => "1", en => en, return_output => r);
    process
    begin
      for i in 1 to 4 loop
        wait for 1 ns;
        report "cycle " & integer'image(i) & ": en=1 rv=" & integer'image(to_integer(r));
        clk <= '1'; wait for 1 ns; clk <= '0';
      end loop;
      wait;
    end process;
  end sim;
  ```

- **Workaround:** declare the `static` at the top of the function.

### Issue #353

**[two calls to one stateful function on one line share state in native simulation][i353]**

- **Front ends:** Python, native simulation only. The generated hardware is correct.
- **What happens:** native simulation keys a stateful function's state by its instance path, which has one frame per hardware-function call, named after the function and the call's source file and line. `acc(1) + acc(10)` on one line shares one register in simulation but builds two in hardware: the issue's testbench prints `s` = 11, 31, 51 natively and 11, 22, 33 in GHDL, with no warning. Two calls of a stateless function on one line share whatever state is below them the same way (`wrapper(1) + wrapper(10)`, each reaching a register, verified in GHDL), and two calls of one `AUTO_PIPELINE` object on one line share one delay line.
- **Where to look:** every `@hw_func` wrapper (`_sim_type_wrap` in `src/pypeline.py`) pushes its frame on `_sim_inst_stack`, with the call site from `_sim_capture_call_loc`: the caller's file and line. `SIM_TRACE_LOCATIONS = True` adds the column, but only on Python 3.11 and later, and it is off by default. Elaboration names instances by line and column (`PY_TO_LOGIC._loc_str`), and `_SimLoopInstanceRewriter` already gives loop iterations their own identity in simulation.
- **Reproduce:** in the issue.
- **Workaround:** put each call on its own line.

### Issue #355

**[`@sim_input` ignores its arguments and call site within a cycle][i355]**

- **Front ends:** Python, native simulation only (`@sim_input` does not exist in hardware).
- **What happens:** a `@sim_input` function runs at most once per cycle through a cache keyed by the function alone, so every call in a cycle returns the first call's result:
  - `sample(0)` and `sample(1)` in one cycle both return `sample(0)`'s value;
  - a body with `Reg` state, called from two sites, advances only the registers of the site that ran first that cycle (each call site has its own registers, as a hardware call does). When the first site differs between cycles, each site's count skips: a `count()` called every cycle, after a call made only in odd cycles, returns 1, 1, 2, 2, 3.
- **Where to look:** `sim_input` in `src/pypeline.py` (`key = id(wrapper)`). Keying the cache by the call's instance path (`_sim_current_inst_path()` plus the call's own frame), with its arguments, would make each call site its own once-per-cycle process. That changes the documented rule that every call of one `@sim_input` in a cycle shares one result.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t sim_input_cache_key_known_issue -j 1` (XFAIL while the bug is present; the log reports each form's mismatches).
- **Workaround:** use a separate `@sim_input` function for each value, and call a stateful one from one place (normally a simulation-only `@MAIN`).

### Issue #379

**[native simulation after a build drops pipeline placements inside a `@MAIN` of an imported module][i379]**

- **Front ends:** Python, native simulation only. The generated hardware is correct.
- **What happens:** `pypelinec --sim` without `--comb` hands native simulation the build's pipeline placements, one per instance name. When a `@MAIN` reaches a `@pipeline_latency` function, native simulation elaborates that MAIN again and looks each instance up by name. Inside a `@MAIN` of an imported module, a call to a function of the same module gets two different instance names: `pl_sub_h[...]` in the build, `h[...]` in native simulation. Those instances get no placement, so native simulation runs them unpipelined, with no warning, and their latency can differ from the hardware's. MAINs in the top design file are not affected, as their functions have no prefix.
- **Where to look:** the bare-name lookup in `FuncElaborator._elab_call` uses the module-prefixed name only when that name is already in `FuncLogicLookupTable`. `PARSE_FILE` Step 6 puts a stub there for every top-level hardware def of a discovered file. `ELABORATE_LIVE_ROOTS`, which `PREPARE_PIPELINE_LATENCY_SIM` calls, has no such stubs and elaborates callees on demand, so the first call keeps the bare name.
- **Reproduce:** `src/tests/pypeline_tests/inst/live_root_submodule_labels_test.py` (registered in `known_issues_tests.py`) prints the native-simulation instance names the build does not have.
- **Workaround:** define a `@MAIN` that reaches a `@pipeline_latency` function in the top design file.

### Issue #419

**[native simulation misses the resets, global wires and instances of a module imported only by name][i419]**

- **Front ends:** Python, native simulation only. The generated hardware is correct.
- **Intended behavior:** `from module import name` and `import module` give the same
  simulation, as they give the same hardware.
- **What happens** (on `08ab0a11`): when a design only uses `from module import ...`, native
  simulation doesn't find what that module declares:
  - **A global instance** (`Inst[f]`) never runs, with no message: its outputs stay 0.
  - **A reset** given to an imported clock stops the run with `resets with make_reset() ...,
    which is bound to no wire`, though it is bound on that line in the module.
  - **A global wire** starts with no value. A read before the first write stops with `Wire
    '...' was read but never discovered/initialized`.
- **Where to look:** `_scan` in `pypeline_sim._discover_wire_names` follows only the module
  objects among a module's globals, and `from module import name` binds none. Elaboration
  reads the import statements that ran (`PY_TO_LOGIC._discover_and_queue_module`).
- **Reproduce:** `run_all.py --category known_issues -k import_by_name -j 1` (XFAIL while the
  bug is present; one registration per form of `inst/import_by_name_design.py`: `reset`,
  `wire` and `inst`). With `-D BY_NAME=0` each form passes, and so does each through GHDL.
- **Workaround:** import the module itself, `import clocks` and `@MAIN(clocks.clk)`. An
  `import clocks` next to the `from` import is enough.

### Issue #444

**[Native simulation: `~` on a comparison is Python's integer NOT][i444]**

- **Front ends:** Python, native simulation only.
- **Intended behavior:** the hardware's value: a comparison is `uint1_t`, so `~` of it
  is a one-bit NOT, 1 or 0.
- **What happens:** a comparison whose left operand is not a `SimVal` runs that
  Python type's own `==`, which returns a `bool`: an `@enum` member on the left
  (`state_t.IDLE == state`), two structs (`p == q`, the `NamedTuple`'s) or two arrays
  (`x == y`, the list's). `~` of it is -2 or -1, both true in an `if` and in `|`, and
  a printed struct or array comparison shows `True` or `False` where GHDL shows 1 or 0.
  Other comparisons of hardware values, enum registers included, return a
  `uint1_t` `SimVal` and are correct.
- **Where to look:** `enum()`, `struct()` and `_sim_array_value` in
  `src/pypeline.py`: an `@enum` class keeps `IntEnum`'s comparisons, a struct keeps
  the `NamedTuple`'s `__eq__` and `__ne__`, and a native array is a Python list.
  Returning `_SIM_BITS[...]` as `SimVal.__eq__` does would fix `~`; check the cost on
  the native hot path.
- **Reproduce:** `run_all.py --category known_issues -t invert_enum_struct_array_comparison_known_issue -j 1`
  (XFAIL while the bug is present; needs GHDL). `pypeline_sim_debug.py` compares native
  simulation with GHDL on `inst/invert_enum_struct_array_comparison_design.py`.
- **Workaround:** annotate the local (`same: uint1_t = p == q`), put the enum member
  on the right (`state == state_t.IDLE`), or compare with `!=` instead of inverting.

### Issue #477

**[Native simulation: a function with a register, typed local or loop can't use a name defined below it][i477]**

- **Front ends:** Python, native simulation only. The generated hardware is right.
- **Intended behavior:** as in Python, a function uses its module's names as they are when
  it runs.
- **What happens** (on `75ab7c7c`): a function that native simulation rewrites runs with
  the names its module had when the function was decorated:
  - a function or constant bound below it stops the simulation with
    `NameError: name 'second' is not defined`;
  - a function or constant bound above it and again below it keeps its first value, and
    nothing is printed. With `SCALE = 1` above and `SCALE = 3` below,
    `y: uint8_t = x + SCALE` adds 1 where the hardware adds 3.

  It rewrites a function with a `Reg` (so most `@MAIN`s), a `Feedback`, a typed local, a
  `for` loop, an element or bit store, a global wire, or a struct method that stores into
  `self`. A function with none of these runs as written and is not affected.
- **Where to look:** `_build_reg_sim_func` (`src/pypeline.py`) copies the module's globals
  (`_eval_ns = dict(fn.__globals__)`, then `new_globals = _eval_ns.copy()`), adds closure
  values and the helpers its rewritten code calls, and `exec`s the function in that copy.
  A fix makes the rewritten function read the module's current globals without writing the
  helpers into them; time it, since every simulated call reads these names.
- **Reproduce:** `run_all.py --category known_issues -k native_later_name -k later_callee_typed_local -j 2`
  (XFAIL while the bug is present), one registration per kind of function, all of which
  GHDL runs
  ([design](../src/tests/pypeline_tests/inst/native_later_name_design.py)).
- **Workaround:** define functions and constants above the functions that use them, and
  bind each module-level name once.

### Issue #485

**[Native simulation inverts a plain integer as Python does, not at its hardware width][i485]**

- **Front ends:** Python, native simulation only. The generated hardware is right.
- **Intended behavior:** a plain integer has the smallest type that holds it, and `~` inverts
  only those bits: `~4` (`0b100`) is 3 (`0b011`), extended with zeros. The C front end does
  the same (#181).
- **What happens** (on `60242720`): native simulation takes Python's `~4`, -5, with no error or
  warning. With `x` a `uint8_t` of 0xF7, `x & ~4` is 0xF3 natively and 0x03 in hardware. A
  named constant (`x & ~MASK`) does the same.
- **Where to look:** a plain `int` never reaches `SimVal.__invert__` (`src/pypeline.py`), so
  Python inverts it. Hardware types it with `_infer_const_ctype` and builds the NOT at that
  width in `FuncElaborator._elab_unary` (`src/PY_TO_LOGIC.py`). Native simulation already
  types the plain integer of `5 << n` in its source rewriter (`_sim_const_shift`). The guide
  should also say that a mask needs a cast, since C and Python give 0xF3.
- **Reproduce:** `run_all.py --category known_issues -t inverted_literal_known_issue -j 1`
  (XFAIL while the bug is present; needs GHDL), which compares native simulation with GHDL on
  `inst/inverted_literal_design.py`.
- **Workaround:** to clear only that bit, cast the integer: `x & ~uint8_t(4)` is 0xF3 in both.

### Issue #486

**[Native simulation does not cast a typed parameter's default][i486]**

- **Front ends:** Python, native simulation only. The generated hardware is right.
- **Intended behavior:** a default has its parameter's type, like an argument that is passed.
- **What happens** (on `60242720`): when a call leaves the argument out, the function gets the
  default as a plain Python integer, with no error or warning. With `value: uint8_t = 5`,
  `value << 7` is 640 natively and 128 in hardware.
- **Where to look:** `_sim_type_wrap` (`src/pypeline.py`) casts the positional and keyword
  arguments of a call, and Python fills in the omitted ones afterwards. Casting the defaults
  once, at decoration, would add no work to each call.
- **Reproduce:** `run_all.py --category known_issues -t typed_parameter_default_known_issue -j 1`
  (XFAIL while the bug is present), which runs `inst/typed_parameter_default_design.py`
  natively.
- **Workaround:** pass the argument, or cast it in the function (`uint8_t(value)`).

### Issue #476

**[`--mode raw` native simulation passes a string argument to a `char_t` array parameter unconverted](https://github.com/JulianKemmerer/PipelineC/issues/476)**

- **Front ends:** Python, native simulation only, and only `--mode raw`.
- **Intended behavior:** the string becomes the array's elements, padded with zeros, as in
  strict and loose modes and in hardware.
- **What happens** (on `c5f5eadf`): a string passed to a `char_t[N]` or `uint8_t[N]`
  parameter, by position, by keyword or to a struct method, stays a Python string in the
  callee, and so does one a function returns (`return "ab"`) in its caller. `s[0]` is
  then `'a'`, so `s[0] == 97` is silently false. Reading an element past the string's
  end raises `IndexError`, and storing into the parameter raises `ValueError` or
  `TypeError`.
- **Where to look:** the raw branch of `_sim_type_wrap` (`src/pypeline.py`) converts no
  arguments or results; the other branch converts strings through `_sim_cast_call_arg`
  and `_sim_cast_deep`. Choosing the parameters and result that need it once, at
  decoration (`_is_char_like_array`), and converting only `str` values would keep raw
  mode's other calls as fast as they are.
- **Reproduce:** `run_all.py --category known_issues -t raw_mode_string_arg_known_issue -j 1`
  (XFAIL while the bug is present). `inst/raw_mode_string_arg_test.py` has one test per
  form.
- **Workaround:** assign the string to a declared local first (`s: char_t[4] = "ab"`, or
  `s: char_t[4] = f(x)` for a result), or use `--mode loose`.

## Invalid HDL, crashes and misleading errors

### Issue #356

**[string literals containing `_` produce invalid VHDL][i356]**

- **Front ends:** both. Python's native simulation is correct, so the problem only shows up in GHDL or synthesis.
- **What happens:** a string constant's text is stored in its constant wire's name and read back by splitting that name on `_`. A literal containing `_` is cut at the first underscore and loses its closing quote: `"ab_cd"` is emitted as `to_byte_array("ab, 8)`, and GHDL reports "string cannot be multi-line, use concatenation".
- **Where to look:** `LOGIC.GET_VAL_STR_FROM_CONST_WIRE` in `src/LOGIC.py`; the split is its `stripped_wire_name.split("_")` line. Python builds the wire in `PY_TO_LOGIC._elab_str_literal` (`src/PY_TO_LOGIC.py:4292`).
- **Reproduce:** in the issue, for both front ends.
- **Workaround:** avoid `_` in string literals, or initialize the `char` array numerically.

### Issue #357

**[a `char` register with an integer initial value][i357]**

- **Front ends:** both, one root cause.
- **What happens:** the `char` branch of `VHDL.CONST_VAL_STR_TO_VHDL` expects a quoted character literal such as `'A'`. Given an integer it emits `to_unsigned(character'pos('65'), 8)`, which GHDL rejects. In C, `static char c = 65;` builds and produces that VHDL; `static char c = 'A';` works. Python rejects any explicit initializer on a `Reg[T]` whose element type is `char_t` with a clear `ElaborationError`, so Python char registers can only start at zero. It doesn't reject a struct with a `char_t` field ([#492](#issue-492)).
- **Where to look:** `src/VHDL.py:5892-5901`. Python's guard is in `PY_TO_LOGIC._elab_ann_assign` (`src/PY_TO_LOGIC.py:3387`) and can go once the backend is fixed.
- **Reproduce:** in the issue.
- **Workaround:** C: use a character literal. Python: zero-initialize, or keep the register as `uint8_t`.

### Issue #371

**[`@pipeline_latency` on a wire-only body produces invalid VHDL][i371]**

- **Front ends:** both (C: `#pragma FUNC_LATENCY`).
- **What happens:** a function declared with a latency of 1 or more whose body is only wiring (no registers, no operators) gets an entity named `…_1CLK_…`. Its process sensitivity list ends in a dangling comment: `x,` then `-- Register)`. GHDL rejects it ("name expected here, found 'is'"), so simulation and synthesis fail. The declaration is trusted, so a body that does not implement the latency is allowed, but its VHDL should still be legal. A body with any operator compiles.
- **Where to look:** the sensitivity-list text in `VHDL.GET_PIPELINE_LOGIC_COMB_PROCESS_TEXT`. The ` -- Registers` header is emitted whenever `VHDL.LOGIC_NEEDS_REGS` holds, and the final two-character cut assumes the list ends with a comma.
- **Reproduce:** in the issue, or `python3 src/tests/pypeline_tests/known_issues_tests.py -k pipeline_latency_wire_body` (XFAIL while the bug is present; needs GHDL).
- **Workaround:** implement the latency with a `Reg` in the body, or declare `@pipeline_latency(0)` for pure wiring.

### Issue #288

**[a function with no timing path stops vendor-tool builds][i288]**

- **Front ends:** both.
- **What happens:** when a function synthesizes to a netlist with no timing path, vendor-tool builds stop with `No timing paths reported!`. The PyRTL and sky130 backends already fail with a clear message that suggests marking the function as wires.
- **Fixed for constant-only functions:** `SYN.LOGIC_IS_ZERO_DELAY` does not time a stateless user function with no submodules, so a function that only returns a constant (the case in the issue) or only casts or slices its inputs is never synthesized on its own. Verified with Gowin in both front ends. A function that has operators but still synthesizes away was not re-run.
- **AUTO_FSM-generated wrappers:** AUTO_FSM measures a generated wrapper for each operation with a constant operand. A comparison that the operand widths decide (WireGuard's `next_lane > 1` on a `uint1_t` lane, through the default soft comparator) synthesized to flip-flops only. Vivado reported `Worst Slack NA` and `VIVADO.ParsedTimingReport` stopped the build with `Bad synthesis log?`. AUTO's range proof folds such comparisons, built-in or dispatched to a registered implementation, so no wrapper is built (`auto_fsm_transforms_test.py::test_width_decided_comparison_has_no_measured_wrapper`). Any other generated wrapper that synthesizes away would still stop the build, and the user-level `@wires` workaround cannot reach a generated function.
- **Where to look:** `src/SYN.py` `SET_MEASURED_DELAY_FROM_REPORT` stops the build with `No timing paths reported!`; Vivado stops earlier, in `VIVADO.ParsedTimingReport` (`Bad synthesis log?`). The clearer message is `PYRTL.NO_TIMING_PATHS_ERROR_TEXT` (`src/PYRTL.py`). `SYN.LOGIC_IS_ZERO_DELAY` decides which functions are never timed; merged [PR #310][p310] and [PR #374][p374] widened it.
- **Workaround:** `#pragma FUNC_WIRES <function>` in C, `@wires` in Python.

### Issue #137

**[internal user clocks are left unconstrained in Quartus][i137]**

- **Front ends:** both.
- **What happens:** clocks generated inside the design (C `CLK_MHZ`, Python `make_clock` on a `Wire`) are constrained with `create_clock … [get_nets {clk_…}]`. Quartus cannot match those names, so the clock stays unconstrained. Vivado accepts them.
- **Where to look:** `SYN.WRITE_CLK_CONSTRAINTS_FILE` (`src/SYN.py:533`, `get_nets` at `:573`).
- **Workaround:** per the issue thread, Quartus accepts the full hierarchical net name of the register driving the clock; edit the constraint by hand.

### Issue #446

**[Timing a function fails when its ports outnumber the part's I/O (nextpnr-ice40, GateMate, Efinity Trion)][i446]**

- **Front ends:** both (the timing tops are shared). Reproduced with Python.
- **Intended behavior:** timing a function doesn't depend on the part's I/O: the
  timing top's ports stay off it, as with Vivado (`-mode out_of_context`), Quartus
  (`VIRTUAL_PIN`), nextpnr-ecp5 (`--out-of-context`), OpenXC7 (`-noiopad`, then
  `delete -port`) and Efinity Titanium.
- **What happens:** to time a function, the build places it in a top of its own with
  registers on its inputs and output (`SYN.ADD_PATH_DELAY_TO_LOOKUP`).
  - nextpnr-ice40, which has no out-of-context mode, and GateMate's `p_r` give each
    port bit a package pin. Efinity puts each on a core input or output, of which
    Trion has few (`T8F81`: 96 and 113).
  - A top with more port bits than that fails to place, and the build exits nonzero.
    A two-input 32-bit operator has 97 port bits, so on the iCE40 UP5K's SG48 package
    (39 pins) none can be timed. On GateMate's CCGM1A1 (144 pins) and Trion `T8F81`,
    none wider than 47 bits can.
  - The logs: nextpnr-ice40 `Unable to find a placement location for cell
    'return_output[25]$sb_io'`; `p_r` `FATAL ERROR: Pin count to high: Pins needed:
    385, Pins available: 144`, which the build reports only as `Command failed`;
    Efinity `io : 385/209 resources used`.
  - Anything that times functions reaches it: a fixed-latency `AUTO_PIPELINE`, with
    `--comb` too, `AUTO_FSM` scheduling, and every build without `--comb`.
- **Where to look:** the iCE40 branch of `OPEN_TOOLS.SYN_AND_REPORT_TIMING_NEW` writes
  the JSON straight from `synth_ice40`. As `OPEN_TOOLS.XC7_YOSYS_COMMANDS` does, a
  `delete -port TOP` before `write_json`, for single-function timing tops only (the
  multi-MAIN design keeps its pins), lets nextpnr-ice40 place the logic alone. In a
  local copy, the reproducer then passed (`PASS Clock clk_12p0 FMAX: 65.270 MHz`).
  GateMate's Yosys step (`CC_TOOLS`) may take the same change; not tried. Efinity
  synthesizes the VHDL itself. A timing top with few ports, its input registers
  loaded through a shift chain and its output register reduced to one pin, would work
  for every tool; not tried.
- **Reproduce:** `run_all.py --category known_issues -t ice40_wide_operator_ports_known_issue -j 1`
  (XFAIL while the bug is present). `inst/ice40_wide_operator_ports_design.py` builds
  `AUTO_PIPELINE(mask_and_add, latency=1)` around 32-bit logic for `ICE40UP5K-SG48`
  with `--comb`. It needs Yosys and nextpnr-ice40 and fails without them too, so read
  the operator's log for the `$sb_io` line.
- **Workaround:** on those tools, time no function with more port bits than the part
  has I/O: build with `--comb` and write the registers around a wide function as
  `Reg`s, not as an `AUTO_PIPELINE` latency or inside an `AUTO_FSM`. For timing
  estimates, build for a part whose tool keeps the ports off its I/O. The RISC-V
  example's pico-ice measurement top (`examples/pypeline/pico_ice/riscv/measure_top.py`)
  keeps execute combinational this way, and rejects a configuration with register
  stages inside execute; a fix lifts that check.

### Issue #71

**[field access on a call result, `f().x`][i71]**

- **Front ends:** both.
- **What happens:** C crashes on a deliberate `print(0 / 0)` placeholder with `ZeroDivisionError`. Python raises `NotImplementedError: Cannot parse ref toks from: Call(…)`.
- **Where to look:** C: `C_AST_REF_TO_TOKENS_TO_LOGIC` (`src/C_TO_LOGIC.py:2386`). Python: `_parse_ref_toks` (`src/PY_TO_LOGIC.py:5877`).
- **Reproduce:**

  ```python
  from typing import NamedTuple
  from pypeline import *


  @struct
  class point_t(NamedTuple):
      x: uint8_t
      y: uint8_t


  @hw_func
  def get_point(v: uint8_t) -> point_t:
      p: point_t = point_t(x=v, y=v)
      return p


  @MAIN(25.0)
  def top(v: uint8_t) -> uint8_t:
      r: uint8_t = get_point(v).x
      return r
  ```

  The C version with `uint8_t r = get_point(v).x;` fails the same way. A registered Python
  reproducer: `run_all.py --category known_issues -t later_callee_field_known_issue -j 1`
  (XFAIL while the bug is present).
- **Workaround:** assign the result to a local first (`p: point_t = get_point(v)`, then `p.x`). Verified in Python.

### Issue #304

**[a missing input file gives an unhelpful error][i304]**

- **Front ends:** both.
- **What happens:** the command line only checks the file extension. A missing `.c` file shows a traceback ending in a failed `cpp -MM -MG …` command; a missing `.py` file shows a `FileNotFoundError` traceback from Python's import system.
- **Where to look:** `src/pipelinec`, the source-file type check right after `parse_args()`.
- **Reproduce:** `./src/pipelinec does_not_exist.c` or `./src/pypelinec does_not_exist.py`.

### Issue #451

**[A space in the output directory path breaks the build][i451]**

- **Front ends:** both. Python stops at the file-list check, C earlier, in the
  preprocessor.
- **Intended behavior:** a build, and an HDL simulation of it, work whatever
  characters the output directory's path and the design file's path hold.
- **What happens:** on `1ba0457b`, a Python build that writes VHDL stops with
  `vhdl_files.txt references a missing file: <the path up to the space>`, with
  `--comb --no_synth` and with `--sim --cocotb --ghdl` alike. Native simulation
  (`--sim` without `--cocotb`) writes no file list and runs. The space gets into the
  output path three ways:
  - `--out_dir "out dir"`;
  - a design file whose name has a space, built without `--out_dir`: the default
    output directory is `pipelinec_output_<file name>_<pid>`;
  - a design file inside the repository with a space in its path, with any
    `--out_dir`: `SYN.GET_OUTPUT_DIRECTORY` puts each of its entities under its path
    relative to the repository.

  The same design file outside the repository builds with a `--out_dir` that has no
  space. A C design with `--out_dir "out dir"` stops with `cpp: fatal error: too many
  input files`: the include scan in `C_TO_LOGIC` (`cpp -MM -MG`) passes the
  `-I<out_dir>/...` paths unquoted.
- **Where to look:** `SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP` returns the file list as
  one string of paths separated by spaces. Its readers split it on whitespace or paste
  it into commands unquoted: `SYN.CHECK_VHDL_FILES_CONSISTENCY`, the `--module_prefix`
  copy and the build record in `SYN.py`, the cocotb Makefile, which hands
  `vhdl_files.txt` to GHDL as an `@file` response file (`COCOTB.GET_MAKEFILE_TEXT`),
  and the backends' scripts (`.split(" ")` in `EFINITY`, `GOWIN`, `QUARTUS` and
  `DIAMOND`, the `ghdl` command line in `CC_TOOLS`, `ghdl -i @../vhdl_files.txt` in
  `CXXRTL`). A fix carries the list as a Python list and quotes it for each reader,
  and its test includes a synthesis run. `vhdl_files.txt` is also an output that
  users' scripts read, so changing its format changes that contract. Naming the
  default output directory and the per-file directories with
  `LOGIC.SRC_FILE_NAME_PART` would fix the two forms that come from the design file's
  path, but not `--out_dir`.
- **Reproduce:** `run_all.py --category known_issues -k space_in_path -j 2`:
  `space_in_path_out_dir_known_issue` (needs GHDL) and
  `space_in_path_default_out_dir_known_issue`, both XFAIL with that error. The form
  inside the repository is not registered, since it needs a committed path with a
  space.
- **Workaround:** use an output directory path without spaces, and give a design
  file whose name has a space a `--out_dir`.

### Issue #381

**[after the sweep meets timing, a failed trim trial is kept][i381]**

- **Front ends:** both (the sweep is shared). Seen with Python.
- **What happens:** once timing is met, the sweep retries with fewer cuts to show the stage count is minimal (a trim). In `sweep_failed_trim_design.py` on `device_models` at 80 MHz, the first measured implementation meets timing at 88.7 MHz, with `lane0` at 2 cuts and `lane1` at 1. The trim then builds both lanes at 0 cuts. `lane0` was announced as "retrying at ~1 cuts", but is built at 0 too. That trial fails at 47.7 MHz. Its critical path ends at the `digest` output port, which has no end register, so the report is applied to every MAIN of the clock ("Assuming all clock domains had critical paths"). The verdict names only `counter` and `check`, which nothing can pipeline (`nothing_auto_pipelinable`). The build then ends TIMING NOT MET on the failed trial instead of restoring the passing implementation, although [`SWEEP_DESIGN.md`](SWEEP_DESIGN.md) says a failed zero-cut probe restores it. The same happens when `check` registers the output: the failing path then starts and ends in `check`'s registers (Yosys appears to merge the two equal counters into one), runs through the unregistered lanes, and is attributed to `check` alone. The trigger is a failed trim whose critical path is attributed only to MAINs that cannot be pipelined.
- **Where to look:** the trim step in `SWEEP.DO_PLANNED_THROUGHPUT_SWEEP` ("Trimming stages", `PLAN_TRIMMABLE_CUTS`), and how a failing trim is restored when the failing path's MAINs report `nothing_auto_pipelinable`.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -k sweep_failed_trim` (about 75 seconds, XFAIL while the bug is present).
- **Workaround:** none verified. The sweep log's `action=met` lines show the passing cut counts.

### Issue #472

**[a build passes when a clock with a frequency goal was never timed][i472]**

- **Front ends:** both. Reproduced with Python designs; C designs reach the same verdict code.
- **What happens:** a clock with a goal for which the tool returns no same-clock path gets no `PASS` or `FAIL` line, and the build exits 0. Reached by a clock domain with no register-to-register path (nextpnr-ecp5), where there is nothing to time, and by a clock made by logic under Quartus, whose `create_clock` is ignored ([#137](#issue-137)), where real logic goes unchecked. The timing reports list the clock as `missing`.
- **Where to look:** the verdict loops over `timing_report.path_reports` in `SWEEP.DO_THROUGHPUT_SWEEP` (`--comb`), `DO_SEEDED_CONFIRM_OR_SWEEP`, `DO_PLANNED_THROUGHPUT_SWEEP` and `CHECK_INST_TIMING_REPORT_AND_ADJUST`; the goals come from `SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH`.
- **Intended:** name every clock with a goal in the verdict. Failing the build for all of them would break legitimate designs.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t untimed_clock_known_issue -j 1`
- **Workaround:** check that each clock has a `PASS` line.

### Issue #495

**[Efinity is given no clock constraint, and reports timing against 1 ns][i495]**

- **Front ends:** both (the constraint writer is shared). Reproduced with Python.
- **What happens:** Efinity 2021.1 rejects the `-add` of `create_clock -add -name ...` (`unrecognised option '-add'`, `Using default timing constraint of 1 ns`), so its timing analysis uses 1 ns whatever the design asks for. A clock's line in the timing report can then say `miss` with a negative slack for a build that meets its goal. The sweep's own met or miss is right: it reads the frequency Efinity achieved.
- **Where to look:** `SYN.WRITE_CLK_CONSTRAINTS_FILE` writes `-add` for every backend that reads SDC.
- **Likely fix (not tested):** leave `-add` out of the Efinity constraints. Check a design with several clocks, and rerun `sweep_float32_efinity`: what Efinity aims for changes, so its results may move.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t efinity_clock_goal_known_issue -j 1` (XFAIL while the bug is present; needs Efinity, about 2 minutes).
- **Workaround:** read the sweep's `met timing` line, not the report's status or slack.

### Issue #494

**[with Quartus or Efinity, a timing report names a MAIN's port registers by the field only][i494]**

- **Front ends:** both (the report is shared). Checked with Python.
- **What happens:** these tools name a port register of a struct port `<main>_<port>_input_reg.<field>[bit]` or `..._output_reg.<field>[bit]`, and the report keeps only the field: `sweep_float32_main.man` can be a field of `x`, of `y` or of the result, and paths from two of them are grouped as one. Vivado's names keep the port. The JSON keeps the tool's full names.
- **Where to look:** `SYN.TimingNames.register` takes the last dot-separated part as the register's name.
- **Likely fix (not tested):** name a port register from the port register's name that the tool's name begins with, then the field.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t port_register_name_known_issue -j 1` (XFAIL while the bug is present; in process, no synthesis tool).
- **Workaround:** read the full names in the timing JSON.

### Issue #406

**[`--verilator --run all` crashes, and the Verilator model ignores `sim_finish()`][i406]**

- **Front ends:** both: the driver and `src/VERILATOR.py` are shared. Checked with a Python design.
- **What happens:** `pypelinec design.py --sim --comb --verilator --run all` converts the design to Verilog, then stops with `TypeError: '<=' not supported between instances of 'str' and 'int'` before Verilator builds anything. With `--run 8`, the model runs all 8 cycles of a design that calls `sim_finish()` in cycle 4: the GHDL and Yosys conversion to Verilog drops `sim_finish()`, as it drops `sim_print` output ([Other HDL simulators](README.md#other-hdl-simulators)). So `--run all` has nothing to stop it, even without the crash.
- **Where to look:** `VERILATOR.DO_SIM`'s `if args.run <= 0:`. `--run all` parses to `pypeline_sim.RUN_ALL`, which `COCOTB` checks for. Either refuse `--run all` for Verilator with an error that asks for a cycle count, or bring `sim_finish()` out as a port that the generated `main.cpp` watches.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t verilator_run_all_known_issue -j 1` (XFAIL while the bug is present; needs GHDL, Yosys and Verilator, about 40 seconds). `inst/verilator_run_all_test.py` passes once the run exits 0 by the cycle after `sim_finish()`.
- **Workaround:** pass a cycle count, `--run N`.

### Issue #442

**[A factory's `@struct` gets one name for look-alike plain arguments][i442]**

- **Front end:** Python.
- **Intended behavior:** each distinct factory argument names its own type, since
  factory arguments distinguish types with equal layouts
  ([`@struct` Decorator](pypeline_DESIGN.md#struct-decorator)).
- **What happens:** a factory's `@struct` canonical name encodes its arguments readably
  (`encode_param_value`), while its type identity is a typed snapshot of them
  (`_name_identity`). The string `"1"` and the integer `1` both encode as `1`, `[1, 2]`
  and `(1, 2)` as `1_2`, and `"a-b"` and `"a_b"` as `a_b`. Two specializations of one
  factory then get one canonical name with two identities, and elaboration stops with
  `Conflicting definitions for canonical type`. `@interface` factories use the same
  encoder, so they should fail the same way (from the code, not run). Function names
  are not affected: they always end in a digest of the typed snapshot.
- **Where to look:** the `str` and `list`/`tuple` branches of `encode_param_value` in
  `src/pypeline.py`, and `_register_struct_recursive` in `src/PY_TO_LOGIC.py`, which
  raises the error. Either append a digest only where the encoding drops something (a
  string that sanitizing changes or that reads as another type's encoding, and one of
  list or tuple), as `encode_param_value` does for nested functions, lambdas and objects
  with no encoding of their own, which keeps every other key; or append the identity
  digest to every factory type key, as function keys do, which ends this class of bug
  but renames every factory struct's and interface's key and the exact keys
  `factory_closure_naming_test.py` asserts.
- **Reproduce:** `run_all.py --category known_issues -k struct_plain_value_alias -j 3`
  (three XFAILs while the bug is present, one per form). The fixture
  [`struct_plain_value_alias_design.py`](../src/tests/pypeline_tests/inst/struct_plain_value_alias_design.py)
  takes `-D FORM=str_int|list_tuple|sanitized_str`. With the same argument twice, the
  design elaborates.
- **Workaround:** pass each argument with one type throughout the design: all lists or
  all tuples, all integers or all strings, and strings that are already identifiers.

### Issue #358

**[`@enum` member names clash with other VHDL names][i358]**

- **Front ends:** Python. (Closed #129 covered reserved-word names in general, including C.)
- **What happens:** Pypeline renames locals, struct fields and functions whose names
  are VHDL reserved words, but emits `@enum` member names unchanged and unqualified.
  Two cases build and simulate natively, then GHDL rejects the generated VHDL:
  - a member named like a reserved word, such as `RELEASE`, `ON`, `OPEN`, `OUT`,
    `NEXT` or `SIGNAL`: `c_structs_pkg.pkg.vhd` does not analyze;
  - a member whose name matches, ignoring case, a port of a function or `@MAIN` that
    uses the member: a parameter (`read_data` hides `READ_DATA`) or the implicit
    `return_output`. Inside that entity the port hides the literal, and GHDL reports
    "can't associate 'read_data' with constant interface". A local of that name is
    emitted as `VAR_read_data` and does not clash, and a function that does not use
    the member is unaffected. So is a call whose enum argument is a constant, since
    the comparison folds away.

  Enum literals shared by two enum types, [#168][i168], are a third form of the same
  bare emission.
- **Where to look:** `PY_TO_LOGIC._register_enum` (`src/PY_TO_LOGIC.py:6794`) passes
  member names through, while other names go through `_sanitize_vhdl_name`
  (`src/pypeline.py:169`). `VHDL.WRITE_C_DEFINED_VHDL_STRUCTS_PACKAGE` emits the
  literals bare (`src/VHDL.py:4060`), and ports keep their source names. Qualifying the
  literals would cover all three forms. At minimum, a clear elaboration error would
  catch the first two before GHDL does.
- **Reproduce:** `src/tests/pypeline_tests/inst/enum_reserved_word_design.py` and
  `enum_port_name_design.py`, one case each:

  ```sh
  python3 src/tests/pypeline_tests/run_all.py --category known_issues -t enum_reserved_word_known_issue -j 1
  python3 src/tests/pypeline_tests/run_all.py --category known_issues -t enum_port_name_known_issue -j 1
  ```

  Both XFAIL today: GHDL rejects the VHDL. Native simulation passes both.
- **Workaround:** rename the member, or the port.

### Issue #491

**[An `@enum` field of a struct that Python computes builds invalid VHDL][i491]**

- **Front end:** Python. Native simulation is right.
- **Intended behavior:** the field is its member, as when the constructor is called in the
  hardware function.
- **What happens** (on `7975831f`): with `JOB = job_t(arg=5, mode=mode_t.SLOW)` at module
  level, `j: job_t = JOB` builds, and GHDL stops with `cannot match function
  "mode_t_..._to_slv" with actuals`, because the VHDL passes that function the member's
  integer value instead of its name. An element of a module-level list, the result of a
  plain Python function, and the field alone (`JOB.mode`, also in a comparison or as a
  constructor's argument) fail the same way. `Reg[job_t] = JOB` is right.
- **Where to look:** `FuncElaborator._elab_python_value` in `src/PY_TO_LOGIC.py` names the
  constant wire by the integer, though the wire has the enum's type. Finding the member by its
  value and calling `_enum_const_wire` there, as `VHDL.INIT_PYTHON_VAL_TO_VHDL_INIT_STR`
  does for registers, makes both forms of the reproducer match GHDL (tried).
- **Reproduce:** `run_all.py --category known_issues -k computed_struct_enum -j 2` (XFAIL while
  the bug is present; needs GHDL), forms `struct` and `field` of
  `inst/computed_struct_enum_design.py`.
- **Workaround:** call the constructor in the hardware function
  (`j: job_t = job_t(arg=5, mode=mode_t.SLOW)`). For a table, declare the field as an
  unsigned integer (`mode: uint8_t`): it takes the members, and compares with them.

### Issue #359

**[an array of a different length, or a plain integer, written to an array or struct target is accepted and produces invalid VHDL][i359]**

- **Front ends:** Python.
- **Intended behavior:** an array or struct target takes only a value of its own type. Any other value is an elaboration error naming the target and its type, and the value's type when the value is an array.
- **What happens:** elaboration does not compare the type of a value written to an array or struct target with the target's.
  - An array of another length: assigning a `uint2_t[4]` to a `uint2_t[16]` local, or returning it from a function declared `-> uint2_t[16]`, builds without error. Native simulation passes the 4-element value through, and GHDL rejects the VHDL ("type of element not compatible with the expected type"). A factory that writes `t[n]` for n values of a caller's type gets the wrong shape when `t` is an array (`make_array_t` builds the intended one, [#378][i378]), and this check would catch it.
  - A plain integer: `x = 0` or `x: uint4_t[3] = 0` for an array local, `a[1] = 0` for an array-typed element, `s = 0` for a struct local, `h.pair = 0` for a struct field, `r = 0` for a `Reg` of an array, or `return 0` from a function declared `-> uint4_t[3]`. Elaboration passes, and VHDL generation exits with `Cant support this assignment in vhdl?`. Native simulation raises a `TypeError` or `AttributeError`, at the write or at a later read, that names neither the target nor its type.
- **Where to look:** `_write_ref` (`src/PY_TO_LOGIC.py:6215`) and `_elab_return` (`:3608`) connect the value's wire to the target without comparing their types. A scalar driving an array or struct then reaches the last branch of `VHDL.py`'s assignment writer, which prints the message above.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t compound_target_type_known_issue -j 1` (XFAIL while the bug is present). [`inst/compound_target_type_test.py`](../src/tests/pypeline_tests/inst/compound_target_type_test.py) parses each form in process and asserts an error naming the target and its type.
- **Workaround:** keep array lengths equal. For a zero of an array or struct type, read a local declared without a value, which starts at zero for any type (`zero: pair_t`, then `s = zero`). A library factory can zero a value of the caller's type that way: `make_serializer` and `make_deserializer` zero their lanes with `zero_elem: elem_t`.

### Issue #391

**[`AUTO_PIPELINE(f, latency=2)` of a function with a variable multiply cannot realize 2 clocks][i391]**

- **Front ends:** Python (the fixed `latency=` argument is Pypeline's). C's `#pragma AUTOPIPELINE N` was not checked.
- **What happens:** `AUTO_PIPELINE(scale, latency=2)`, where `scale` returns `(x * x + x) + (x + 1)` on `uint16_t`, stops the build with "cannot build the requested latency -- realized 1 clock(s) after planning 2, 3, 4, 5, 6 register position(s)", with or without synthesis (`--comb --no_synth` on PyRTL timing, and `device_models`). The same function builds with `latency=1`, with `x * 3` in place of `x * x`, and as an adder-only body. A global wire read is not needed to trigger it.
- **Where to look:** `AUTO_PIPELINE.AUTO_PIPELINE_LATENCY_INFEASIBLE_MESSAGE`, raised after `BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS` and `ENFORCE_AUTO_PIPELINE_REGIONS` place the fixed region's cuts (as in [#372][i372]). A single `x * gain` fails earlier, with "only 1 legal register position(s) exist", so the multiplier is probably one leaf with few legal positions. The cause was not traced.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t fixed_latency_variable_multiply_known_issue -j 1` (XFAIL while the bug is present). It builds `inst/fixed_latency_variable_multiply_design.py` with `--comb --no_synth`.
- **Workaround:** leave out `latency=` and let the sweep choose the cuts for the clock goal (`AUTO_PIPELINE(scale)` builds), or use `start_latency=2`, which also builds.

### Issue #493

**[`AUTO_FSM` and `AUTO_COMB_AREA_OPT` stop on an enum member, and on a struct not written in full][i493]**

- **Front end:** Python. Native simulation runs these functions.
- **Intended behavior:** the function builds, as it does without the wrapper.
- **What happens** (on `7975831f`): the build stops with `AUTO_FSM: constant ... has
  non-integer value ..., which cannot be regenerated as a literal yet`, for
  `AUTO_COMB_AREA_OPT` and `AUTO_COMB_DELAY_OPT` too. The value is:
  - `COMPOUND_NULL`, the zero that a struct or array local starts from, unless every path
    writes all of it: a field or element never written, one written only inside an `if`, or a
    field left out of the constructor.
  - an enum member's name: storing one (`r.mode = mode_t.SLOW`) or comparing with one
    (`if r.op == op_t.MUL`).
- **Where to look:** `_render_const` in `src/AUTO.py`, which the three share, writes only
  integers into the source it generates. Rendering `COMPOUND_NULL` as a local declared
  without a value, and a member as its integer value, makes every form of the reproducer
  match GHDL (tried).
- **Reproduce:** `run_all.py --category known_issues -k auto_fsm_constant -j 2` (XFAIL while the
  bug is present; needs GHDL), forms `unwritten`, `branch`, `enum` and `area` of
  `inst/auto_fsm_constant_design.py`.
- **Workaround:** start the local with every field (`r: point_t = point_t(x=0, y=0)`), and
  write a member as an integer (`if r.op == int(op_t.MUL)`).

### Issue #402

**[a module-level struct or array constant used directly in a hardware function does not elaborate][i402]**

- **Front ends:** Python. Native simulation runs these designs; only the build fails.
- **What happens:** the guide says module-level constants, computed lookup tables among them, become hardware once a hardware function uses them. An integer constant does, and so does a field or constant index that folds to an integer (`K.a`, `T[1]`). A struct or array value used directly stops the build, with an error that depends on the form, and none of them says what to do instead:

  | Use, with `K = pair_t(a=3, lanes=[1, 2])` and `T: uint8_t[2] = [1, 2]` at module level | Error |
  |---|---|
  | `array_to_uint_le(K.lanes)`: a compound field passed to a function | `Cannot emit non-int Python value as hardware: [1, 2]` |
  | `ok = K` or `ow = T`: written whole to a port or wire | `Module global 'K' (pair_t) is not a hardware-usable value` |
  | `T[i]` or `K.lanes[i]`: indexed by a signal | `Unknown reference base 'T'` |
  | `sel = row` in `for key, row in ROWS:`, where `ROWS` is a module-level list of `(key, pair_t(...))` rows, as in a table-driven decoder | `Cannot emit non-int Python value as hardware: pair_t(a=4, lanes=[5, 6])` |

  Both constants have a declared type (`K` its class, `T` its annotation), and the same values work through a typed local (`t: uint8_t[2] = T`, then `t[i]`). A plain list with no declared type (`L = [1, 2]`) fails the same ways.
- **Where to look:** in `src/PY_TO_LOGIC.py`, step 4 of `FuncElaborator._elab_name` makes a module global into hardware only when it is an `int` or `bool`. For a base that is not a hardware variable, `_elab_ref_read` falls back to `_try_eval_const` and hands the value to `_elab_python_value`, which also accepts only an `int` or `bool`; a variable index never const-folds, so it reports an unknown base. A typed local goes through `_elab_compound_init_from_pyval`, which lays the value out element by element at the local's type. Possible fix: bind a compound constant that has a type (a `@struct` instance, or a name in the module's `__annotations__`) to an implicit typed local through that path, and give one that has none an error that names it and suggests a typed local.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t module_compound_const_known_issue -j 1` (XFAIL while the bug is present). The design, `src/tests/pypeline_tests/inst/module_compound_const_design.py`, has one line of each form; the build stops at the first.
- **Workaround:** bind the constant to a typed local (`t: uint8_t[2] = T`, `k: pair_t = K`, or `r: pair_t = row` inside the loop) and use the local. WireGuard's synthesizable testbenches do this for every test-vector table they index with a register or write to a port ([`encrypt_syn_tb.py`](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/pypeline_build/src/chacha20poly1305/encrypt_syn_tb.py), [`decrypt_syn_tb.py`](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/pypeline_build/src/chacha20poly1305/decrypt_syn_tb.py), [`mac_components_tb.py`](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/pypeline_build/src/poly1305/mac_components_tb.py)), and `examples/pypeline/dsp/pdw/pdw_reset_test.py` binds its tables the same way.

### Issue #458

**[A plain Python helper called inside a hardware expression elaborates as a hardware function][i458]**

- **Front end:** Python.
- **Intended behavior:** a call to a plain Python function (not `@hw_func`, not a factory
  result, not a simulation-only function) behaves alike wherever its result is used.
  Native simulation runs it, and the guide's elaboration context says hardware bodies can
  call Python helpers. The issue asks first whether such calls should fold to constants;
  if not, the build should say to assign the result to an untyped local.
- **What happens:** elaboration folds the call only as the whole value of an untyped
  local (`v = one()`) or an `if` condition. `x + one()`, `uint8_t(one())`,
  `v: uint8_t = one()`, `return one()` and a `@hw_func` argument `add(x, one())` stop the
  build with `Function 'one' has no return type annotation but contains a 'return'
  statement`.
- **Where to look:** `FuncElaborator._elab_assign` runs `_try_eval_const` on the whole
  value of an untyped `Name` target. A call nested in an expression, or an annotated
  local's value, reaches `_elab_call`, which elaborates any callable as hardware.
- **Reproduce:** `run_all.py --category known_issues -k helper_in_expression -j 1` (XFAIL
  while the bug is present; one registration per form of
  `inst/helper_in_expression_design.py`). A fix that rejects these calls with a new
  message changes the registrations to assert that message.
- **Workaround:** assign the result to an untyped local first (`v = one()`), then use `v`.

### Issue #464

**[A struct constructor as the value of a runtime-index element write][i464]**

- **Front end:** Python.
- **What happens:** `pts[i] = pt_t(x=9, y=8)` with a runtime `i` stops the build with `TypeError: <class
  '...pt_t'> is a built-in class`. A constant index works.
- **Where to look:** `_elab_assign` elaborates the right side as an expression for `_emit_var_ref_assign`,
  so the constructor reaches `_elaborate_live_func` instead of `_elab_compound_init`.
- **Reproduce:** `run_all.py --category known_issues -t ctor_var_index_write_known_issue -j 1` (XFAIL while the bug is present).
- **Workaround:** bind the value to a typed local first.

### Issue #481

**[`INTRF_ASSIGN` called by any other name than `INTRF_ASSIGN` fails](https://github.com/JulianKemmerer/PipelineC/issues/481)**

- **Front end:** Python.
- **Intended behavior:** the call connects the same two ends whatever name reaches it, as
  other library functions do.
- **What happens** (on `5710bdd2` with #470's fix), for `pypeline.INTRF_ASSIGN(...)` and
  for `join_if(...)` after `from pypeline import INTRF_ASSIGN as join_if`:
  - Native simulation stops with `RuntimeError: INTRF_ASSIGN() must be called as a
    statement inside a @hw_func or @MAIN`, though it is one.
  - Between ports of a `@hw_func`, both elaborate. Between global wires, `join_if`
    elaborates and `pypeline.INTRF_ASSIGN` stops the build with `writes global wire
    'b_if', which was not found before elaborating the function`.
- **Where to look:** `_GlobalWireRewriter.visit_Expr` and
  `_TypedAnnAssignRewriter.visit_Expr` (`src/pypeline.py`) compare the spelling of the
  name. `_prescan_written_globals` (`src/PY_TO_LOGIC.py`) resolves the callable, but only
  for a bare name. `_elab_stmt` resolves both forms. The fix resolves the callable in all
  of them.
- **Reproduce:** `run_all.py --category known_issues -k intrf_assign_ -j 1` (XFAIL while
  the bug is present), one registration per form of
  `inst/intrf_assign_module_qualified_design.py`.
- **Workaround:** `from pypeline import INTRF_ASSIGN`, and call it by that name.

### Issue #362

**[unsupported Python constructs crash with internal errors][i362]**

- **Front ends:** Python.
- **What happens:** several natural constructs that Pypeline does not support fail with an internal exception instead of an error naming the construct and its line:

  | Construct | Error today | Where it comes from |
  |---|---|---|
  | `x[i]` with a hardware index `i` | `ValueError: substring not found` | `_array_elem_type` (`src/PY_TO_LOGIC.py:111`), via `_elab_ref_read` (`:4349`) |
  | `state_t(...)` inside a hardware function, even `state_t(1)` | `TypeError: <enum 'state_t'> is a built-in class` | `_elab_call` (`src/PY_TO_LOGIC.py:5058`) treats the enum class as a function and calls `inspect.getsourcelines` on it (`:5634`) |
  | An array of enums, `state_t[4]` | `KeyError: 4` when the module is imported | `@enum` (`src/pypeline.py:1330`) installs no `__class_getitem__`, so the subscript is `IntEnum` member lookup |
  | `@struct` on a class that does not subclass `NamedTuple` | `AttributeError: type object … has no attribute '_fields'` | `struct` (`src/pypeline.py:1305`) |
  | A string literal inside a struct constructor or a list of rows, in an annotated initializer, a whole assignment or a `return`: `rec = record_t(name="AB")` for a `char_t[4]` field, `grid: char_t[2][4] = ["AB", "CD"]` or `grid = ["AB", "CD"]`. The same constructor passed as a call argument elaborates, as does a row store `grid[1] = "CD"`. Native simulation runs every form | `NotImplementedError: Unsupported constant value: 'AB'` | `_elab_compound_init`, which `_elab_ann_assign`, `_elab_assign` and `_elab_return` call, sends the leaf expression to `_elab_expr` without its target type, so it reaches the untyped constant branch of `_elab_expr` instead of the typed `_elab_str_literal` path |
  | A bit slice or a single bit of an array element, such as `a[0][7:0]`, `a[0][0:7]` or `a[0][0]` | `ValueError: substring not found` | `_try_elab_bit_slice` handles named integers and struct fields. The slice or bit of an array element reaches the array reference path, which tries to index the scalar as an array. Copy the element into a scalar local first. |
  | A bit store into a struct field or an array element, `s.f[3:0] = v` or `a[1][0] = v` | `ValueError: substring not found` | `FuncElaborator._try_elab_bit_slice_assign` handles a bare-name base only, so the store reaches `_emit_var_ref_assign`, which takes the bit index for an array index (newer than the baseline). Native simulation fails too: `_sim_lens_set` raises a `TypeError` naming the form for a single bit; for a slice, `_TypedAnnAssignRewriter` Rule 4 puts the slice node in its lens path, the rewritten body does not compile, and the function runs unrewritten |
  | Positional-only parameters, `def add(a: uint8_t, b: uint8_t, /)`, which native simulation runs | `ElaborationError: Unknown name 'a' in func 'add'`; for a struct method, `struct method 'move' must take 'self' first` | `FuncElaborator._setup_inputs` and the method check read `func_def.args.args` only, which leaves out `args.posonlyargs` |
  | A function annotated `-> None` with no `return`, which native simulation runs | `ElaborationError: Function '…' has return type 'None' but its return value was never wired to a driver … a 'return' statement's expression failed to elaborate`, though there is no `return` | the undriven-return check at the end of `FuncElaborator`'s body elaboration (`self._return_type is not None`) takes the `None` annotation for a return type (newer than the baseline) |
  | In an interface function, a call's port with no reverse half (an `@interface` with no `Feedback` field) passed to a later call. The guide [writes such a value as a plain stream](pypeline_guide.md#ports-two-halves-under-one-name) ([#489][i489]) | `AttributeError: 'NoneType' object has no attribute '_fields'` | `make_hw_func_from_interface_func` (`include/pypeline/interface_func.py`) allocates a reverse `Feedback` for each port a later call takes, and reads the fields of a half that doesn't exist (newer than the baseline). Passed to an earlier call, the port is wired |

  Supporting a hardware bit index is a feature request of its own, [Discussion #323][d323].
- **Reproduce:** in the issue and its comments. The string literal case has a
  [design](../src/tests/pypeline_tests/inst/char_array_compound_literal_design.py)
  registered as `known_issues:char_array_compound_literal_struct_known_issue` (a
  constructor) and `known_issues:char_array_compound_literal_grid_known_issue` (a
  list of rows), each as a whole assignment. The bit slices and the single bit of an
  array element are the forms of `inst/array_element_bit_slice_design.py`
  (`-k array_element_bit_slice`). The port with no reverse half is in #489.
- **Workarounds:** `x[i]`: `bits: uint1_t[8] = uint_to_array_le(x, 1)`, then `bits[i]`. A bit store into a field or an element: copy it to a local, store into the local and write it back. Enums: use the members (`state_t.RUN`), and wrap an enum in a `@struct` to make an array of it. Structs: subclass `NamedTuple`. A string literal in a compound value: declare the value, then assign the literal to each field or row. `-> None`: leave the return annotation off. A port with no reverse half: make the value a plain argument and a plain field of the return struct, of type `make_stream_t(T)`; an interface function feeds it to an earlier or a later call.

### Issue #414

**[An operator implementation with `Reg` state crashes elaboration, and native simulation gives all its uses one state][i414]**

- **Front end:** Python.
- **What happens:** a function with a `Reg` is registered as an operator (`register_operator("DIV", uint7_t, uint3_t, counting_div)`) and used twice in one `@MAIN` (`x = a7 / b1` and `y = a7 / b5`):
  - elaboration fails with `KeyError: 'counting_div[..]____CLOCK_ENABLE'` in `LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE`, which does not say what is wrong;
  - native simulation gives both uses one register, so `x` and `y` both read 0, 5, 10, 15. In hardware each use is its own instance (`x` 0, 1, 2; `y` 0, 5, 10).

  Native simulation names a call's instance frame after its immediate Python caller, and every registered implementation is called from the same line of `SimVal._dispatch_binary`. In native simulation `+`, `-` and `*` never run a registered implementation, so the sharing shows only for the operators that dispatch, such as comparisons, `/`, `%` and variable shifts.
- **Where to look:** the crash: nothing drives the instance's clock-enable input. `FuncElaborator._elab_submodule_instance` adds that input for a callee that needs it (`LOGIC.LOGIC_NEEDS_CLOCK_ENABLE`). The registered-operator paths in `FuncElaborator._elab_binop`, `_elab_compare` and `_elab_unaryop` call `_add_submodule_instance` directly and skip that step (from the code; verified for `/`). Native simulation: `SimVal._dispatch_binary` in `src/pypeline.py` could push a frame for the operator's own call site (the user's line) around the implementation.
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t stateful_operator_known_issue -j 1` (XFAIL while either bug is present; needs GHDL). `pypeline_sim_debug.py` runs `inst/stateful_operator_design.py`, which fails at elaboration; once elaboration works it reports MISMATCH until native simulation is fixed.
- **Workaround:** call the implementation directly (`counting_div(a7, b1)`). That builds, and native simulation matches GHDL.

### Issue #445

**[`register_inferred_ops(cmp=True)` stops every build that compares integers][i445]**

- **Front ends:** Python.
- **Intended behavior:** what the docstring promises: with `cmp=True`, a comparison is
  built as the HDL operator (`<` on `unsigned` or `signed` operands resized to a
  common width), as `+`, `-` and `*` are when pinned to `INFERRED`. If an inferred
  comparison isn't wanted, the alternative is to drop `cmp` and give `INFERRED` on a
  family without a lowering its own error, naming the operator and the registration.
- **What happens:** `register_inferred_ops` pins operators back to the built-in
  inferred path, and its `cmp=True` registers `INFERRED` for `GT`, `GTE`, `LT` and
  `LTE`. Integer comparisons have no inferred lowering, so the first comparison
  reaches the guard and stops the build: `Pypeline build reached the
  C-code-generation/cpp/pycparser path for 'BIN_OP_LT_uint32_t_uint32_t' -- this
  should be unreachable from Pypeline.` `register_operator(op, ..., INFERRED)` does the
  same for every family without an inferred lowering: unary `NEGATE`, the comparisons,
  `DIV`, `MOD` and a shift by a variable amount. On the iCE40 UP5K (Yosys 0.48+51,
  `synth_ice40 -abc9 -dsp`), one unsigned and one signed 32-bit less-than take 114
  `SB_LUT4` with the default `make_soft_cmp_prefix`, 66 `SB_LUT4` and 64 `SB_CARRY`
  with `register_soft_cmp_sub_swapped`, and 65 and 63 as hand-written VHDL `a < b`.
- **Where to look:** `register_inferred_ops` in `include/pypeline/operators/soft.py`.
  `LOGIC.BUILD_C_BUILT_IN_SUBMODULE_FUNC_LOGIC` raises the guard's error, and
  `PY_TO_LOGIC` decides which built-in binary operators have a raw-VHDL lowering;
  [`pypeline_DESIGN.md`](pypeline_DESIGN.md#default-replacements-for-c-generated-operators)
  lists the families without one. `live_root_default_ops_test.test_guard_armed_during_elaboration`
  asserts the guard's error for `GT` pinned to `INFERRED`, and changes with either fix.
- **Reproduce:** `run_all.py --category known_issues -t inferred_cmp_pin_known_issue -j 1`
  (XFAIL while the bug is present). `inst/inferred_cmp_pin_design.py` compares two
  `uint32_t` after `register_inferred_ops(cmp=True)`.
- **Workaround:** register a cheaper soft flavor globally:
  `register_soft_cmp_sub_swapped()` subtracts and takes the sign, close to the
  inferred comparator's size on the iCE40. A scoped registration of it is not reliable
  ([#385][i385]).

### Issue #455

**[An interface function rejects a module whose port halves come from two same-payload stream interfaces][i455]**

- **Front end:** Python.
- **Intended behavior:** one rule decides whether an argument and a return field of one
  name pair. Pypeline types compare by name, so the halves of two
  `make_stream_interface(T)` calls with one `T` pair, as `@hw_func` decoration and
  `Inst[f]` decide; or, if interface functions keep matching interfaces by identity on
  purpose, decoration rejects the same port with the same message.
- **What happens:** `make_stream_interface` builds a new interface on each call. A module
  whose port `in_if` takes `chan_if_t.fwd_t` as its argument and returns `twin_if_t.fb_t`
  (both `make_stream_interface(uint8_t)`) is accepted when decorated
  (`pypeline._check_partial_interface_ports`, through `_is_other_half`), as an `Inst[f]`
  (`_global_inst_ports`) and in a plain call. An interface function that instantiates it
  stops with `InterfaceFuncError: port 'in_if' of 'pass_on' mixes two different
  interfaces`.
- **Where to look:** `include/pypeline/interface_func.py` `callee_ports`: the
  `arg_iface is not ret_iface` check, and its own copies of the lone-half and `_if`
  checks that decoration already ran. The rest of `interface_func` matches a callee's
  port to the caller's interface by identity too. `src/pypeline.py` `_is_other_half` is
  the name-based rule.
- **Reproduce:** `run_all.py --category known_issues -t interface_func_twin_interface_known_issue -j 1`
  (XFAIL while the bug is present). `inst/interface_func_twin_interface_test.py`
  declares the module, then builds and simulates an interface function around it.
- **Workaround:** build each stream interface once and use its two halves
  (`make_skid_buffer` takes an already-built interface for the same reason).

### Issue #439

**[`sim_print` of a whole multidimensional `char_t` array produces invalid VHDL][i439]**

- **Front end:** Python. Native simulation prints the list of rows for
  `sim_print(f"grid=<{grid}>")` on a `char_t[2][4]`. GHDL rejects the generated
  module with `no overloaded function found matching 'to_string'`.
- **Where to look:** `FuncElaborator._sim_print_infer_spec` in `src/PY_TO_LOGIC.py`
  chooses `%s` for any array rooted in `char`. The shared formatter
  `PRINTF_TO_STRING_FUNC_TEXT` in `src/VHDL.py` accepts only a one-dimensional
  `byte_array_t`.
- **Reproduce:** [design](../src/tests/pypeline_tests/inst/sim_print_char_array_grid_design.py),
  registered as `known_issues:sim_print_char_array_grid_known_issue`. Its cycle
  comparison reports XFAIL while GHDL rejects the module.
- **Workaround:** interpolate one row, for example `sim_print(f"row=<{grid[0]}>")`.

### Issue #366

**[AUTO_FSM deeply opened schedules may fail to elaborate][i366]**

- **Front ends:** Python (AUTO_FSM is Python-only and experimental).
- **What happens (from the docs):** rescheduling the donut design (`examples/pypeline/vga_donut.py`) under a tightened budget produced a 412-operation, 131-state plan whose generated source failed to elaborate with "Bit index [14:14] out of range for uint9_t". The default control path avoids it only by meeting timing before the search opens the schedule that far.
- **Where to look:** AUTO_FSM's source generation for opened operations in `src/AUTO_FSM.py`; `docs/AUTO_FSM_DESIGN.md` §6.
- **Reproduce:** not re-run here; it needs a long AUTO_FSM search.

### Issue #175

**[IO registers on functions that touch global wires][i175]**

- **Front ends:** C is the remaining case to check. The issue originally affected both front ends.
- **What happens:** the autopipeliner can add IO registers to a function that reads or writes global wires. Input registers only cover ports and the clock enable, so the result is broken VHDL (per the issue; not re-run here).
- **Python, fixed:** Pypeline globals are aligned with the function's arguments/return value, so they ride in the IO banks. `AUTO_PIPELINE.ALIGNED_GLOBAL_READS`/`ALIGNED_GLOBAL_WRITES` join `input_registers_t`/`output_registers_t`. `VHDL.IO_REG_BANKS` declares a bank only when it holds something, so a function whose only IO is global wires no longer declares `io_registers_t` signals without the type. See [AUTO_PIPELINE_DESIGN.md](AUTO_PIPELINE_DESIGN.md#global-wires-in-pipelines).
- **C:** the empty-bank declaration fix applies too, but C ("legacy") globals still bypass the banks. That case was not re-run.
- **Where to look:** `IO_REG_BANKS` and the bank records in `GET_PIPELINE_ARCH_DECL_TEXT` (`src/VHDL.py`); `src/SWEEP.py`, where the sweep honors `FUNC_NO_ADD_IO_REGS`.
- **Workaround:** C: `#pragma FUNC_NO_ADD_IO_REGS <function>`.

### Issue #388

**[any float `+` or `*` in C stops the build at `GET_RAW_HDL_WIRES_DECL_TEXT`][i388]**

- **Front ends:** C only. Python floats are library code under `include/pypeline/`.
- **What happens:** the design parses, then the build exits with status 255 while writing the zero-added-clocks VHDL, after printing `GET_RAW_HDL_WIRES_DECL_TEXT for float_uint8_uint23 ?`. `float_uint8_uint23` is the bit-manipulation helper that the generated C for the float operators (`BIN_OP_PLUS_float_float` and the multiply) calls to pack sign, exponent and mantissa. Any C `float` `+` or `*` reaches it, with or without synthesis, and on the baseline commit too. `examples/tool_tests/open_tools.c` is one such design. It is the second command of `src/tests/c_tests/test_builds.sh "--comb --no_synth"`, which runs with `set -e` and stops there. The examples the script builds first (blink, pipeline_and_fsm, global_fifo, clock_crossing, async_clock_crossing, internal_clocks, user_func_latency) build.
- **Where to look:** the final `else` of `RAW_VHDL.GET_RAW_HDL_WIRES_DECL_TEXT` (`src/RAW_VHDL.py:259`), which none of its branches reaches for this function. `LOGIC.IS_BIT_MANIP_NAME`'s float patterns (`float_[0-9]+_[0-9]+`) do not match the name.
- **Reproduce:** the minimal `float_add.c` in the issue, built with `src/pipelinec float_add.c --comb --no_synth --out_dir out`. It has no reproducer in `known_issues_tests.py`.
- **Workaround:** none known.

## Missing features that block designs

### Issue #426

**[no asynchronous or active-low resets][i426]**

- **Front ends:** Python.
- **What happens:** this is a feature request for a documented limitation, not a wrong
  result. `make_reset(kind="async")` and `make_reset(active="low")` raise
  `NotImplementedError` in native simulation and in HDL generation. The request: registers
  take their initial value as soon as the reset rises, with no clock edge; the reset is
  released on a clock edge; and either polarity works. It would help ASIC flows, ports of
  existing RTL, and logic that must reset before its clock runs. `kind="sync"` stays the
  default. The guide would warn that Xilinx 7-series DSP48E1 and block RAM registers reset
  only synchronously, so registers with an asynchronous reset can't pack into them.
- **Where to look:** `make_reset` in `src/pypeline.py` holds the check. Native simulation
  applies resets at the clock edge in `_sim_apply_resets`, and the register processes that
  `src/VHDL.py` writes test the reset inside `rising_edge(clk)`.
- **Reproduce:** the design in the issue (checked on `08ab0a11`). Not in
  `known_issues_tests.py`: the refusal is intended until the feature exists.
- **Workaround:** [synchronize the source](pypeline_guide.md#resets) with two registers of the
  clock and drive a reset `Wire`; invert an active-low one there.

### Issue #398

**[no formal equivalence check of generated HDL against the source or another build][i398]**

- **Front ends:** Python is the requested scope; HDL-to-HDL comparison could also serve the shared backend.
- **What happens:** this is a verification feature request, not a reproduced wrong result. Builds and simulation do not formally prove that generated HDL preserves the Python design's behavior. WireGuard's existing RTL equivalence script treats the generated ChaCha20-Poly1305 cores as black boxes, leaving their implementation outside that proof. The request proposes a combinational reference generated from the same source, compared against pipelined outputs after their known latency; AUTO_FSM needs transaction alignment at its valid/ready handshake. Suggested proof tools are Yosys equivalence passes or a SymbiYosys miter. Comparing two generated builds, such as compiler versions or equal-latency builds with and without `--latency_hints`, is the proposed smaller first step.
- **Where to look:** `SYN.WRITE_FINAL_FILES` for generated HDL, `SIM.GET_MAIN_FUNC_LATENCIES` for final MAIN latencies, and `OPEN_TOOLS.GET_GHDL_PLUGIN_FLAGS` / `WRITE_YOSYS_SCRIPT` for existing GHDL/Yosys integration. See [the build driver](SYN_DESIGN.md#the-build-driver-srcpipelinec) and [simulation dispatch](SIM_DESIGN.md#3-when-simulation-runs). A reference produced by the same elaborator checks transformations relative to that reference; it cannot detect a source-translation bug shared by both outputs.
- **Starting example:** the issue links WireGuard's [RTL equivalence script](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/hw_build.openXC7/run-leq.sh) and [downstream tracking issue #42](https://github.com/chili-chips/wireguard-fpga/issues/42). The script compares gold/gate RTL trees; it is not a Python-to-HDL proof. No proof was run for this entry, and there is no known-issue regression: the formal build workflow is missing.
- **Workaround:** native-versus-GHDL simulation checks the vectors exercised by a testbench, and HDL lint checks generated output legality; neither provides the requested equivalence proof.

### Issue #418

**[native simulation can't start registers at random values][i418]**

- **Front ends:** Python, native simulation only.
- **What happens:** this is a feature request, not a wrong result. Every register starts at
  its initial value and the reset pulse comes in cycle 0, so a register that should have a
  reset and doesn't still passes. The request is an option (`--random_init SEED`) that starts
  each register at a random value of its type and prints the seed. It would not be the
  default: power-up values are real on an FPGA, and a design may rely on them.
- **Where to look:** `pypeline_sim.run_sim` calls `pypeline.sim_reset()` before the first
  cycle, and registers take their initial value when first used. The state of `@sim_model`
  classes is their own.
- **Reproduce:** the one-word buffer in the issue. Not in `known_issues_tests.py`: the option
  doesn't exist.
- **Workaround:** reset again in the testbench while the design holds data, as the issue's
  `-D AGAIN=1` does.

## Slower builds, extra hardware, and reports not yet reproduced

### Issue #168

**[enum literals shared by two enum types][i168]**

- **Front ends:** both. Python users hit it more naturally, because Python enums namespace their members.
- **What happens:** literals are emitted bare into each VHDL enum type, so a literal used by two types can be ambiguous. Common uses do work: `IDLE` appears in both state enums of the PDW example, and `src/tests/pypeline_tests/inst/enum_test.py` has two enums with the same members; both pass GHDL and Vivado. The construct that fails has not been pinned down.
- **Where to look:** `src/VHDL.py:4207`.
- **Workaround:** give members unique names across enums.

### Issue #365

**[`--coarse --sweep` may crash on narrow leaves][i365]**

- **Front ends:** both (shared pipelining code).
- **What happens (from the docs):** on a design with many 1-3 bit leaves at a high cut count, `--coarse --sweep` can raise `GET_BITS_PER_STAGE_DICT: interior zero-bit stage … for a 2-bit op`. The planned sweep caps legal cuts at the leaf's width minus one (`SWEEP.SliceLandscape.finalize()`); the coarse path uses `RAW_VHDL.LEAF_MAX_SPLIT_SLICES`, which returns no cap for bit-split leaves.
- **Where to look:** `src/RAW_VHDL.py:98-112` and the check at `:2250`.
- **Reproduce:** not reproduced yet. A chain of four `uint2_t` adds built with `--syn_tool pyrtl --coarse --start 12 --stop 12` completed normally.
- **Workaround:** use the default planned sweep.

### Issue #397

**[the sweep resynthesizes every MAIN together on each pass, so whole-design synthesis dominates a multi-MAIN build][i397]**

- **Front ends:** both (the sweep and the backends are shared). Seen with Python.
- **What happens:** this is a feature request about build time, not a wrong result. Each sweep pass synthesizes all MAINs in one run, even a MAIN that already met timing and whose netlist did not change. In the WireGuard ChaCha20-Poly1305 build from the issue (three MAINs, Vivado 2026.1, xc7a200t, `-j 8`) 7 whole-design runs of about 7.7 minutes take 54 of the 115 minutes. `chacha20_pipeline_shared` meets timing at pass 3 and is resynthesized in passes 4 to 7. Pass 6 repeats pass 5's 71.56 MHz. The issue's suggestions, biggest first: reuse a finished MAIN's last result while its netlist is unchanged; one Vivado run per MAIN, in parallel under `-j` (MAINs connect only through global wires, and twins with equal keys could share one run), with one whole-design run to confirm; incremental synthesis from the previous pass's checkpoint; a cheaper synthesis directive while exploring; a bigger step or a bisection after a pass with no gain.
- **Where to look:** `SYN.RUN_MULTIMAIN_SYN` is the one call every pass makes, and each backend's `SYN_AND_REPORT_TIMING_MULTIMAIN` (for example `VIVADO.SYN_AND_REPORT_TIMING_MULTIMAIN`) runs the whole design. Today a log is reused only when its inputs are identical (see [SYN_DESIGN.md](SYN_DESIGN.md#6-caches)), so any change to one MAIN reruns all of them. Per-MAIN runs would need a decision at that central call, not an edit in each backend, and would have to keep the cross-MAIN global-wire paths the whole-design run times. How the sweep picks the next pass is in [SWEEP_DESIGN.md](SWEEP_DESIGN.md).
- **Reproduce:** build the WireGuard Pypeline design in the issue and read the "Total elapsed time" and "Time by build phase" lines the build prints. Not in `known_issues_tests.py`: the cost shows only in a vendor-tool run of a multi-MAIN design.
- **Workaround:** `--syn_cache DIR` reuses whole-design logs between output directories when the inputs are identical, which helps repeat builds but not the passes of one sweep.

### Issue #390

**[a hierarchy with inferred multiplies is sliced as if its DSP leaves shrank with it][i390]**

- **Front ends:** both (the landscape and the coarse slicer are shared). Seen with Python.
- **What happens:** a hierarchy measured as a whole is shorter than its children chained, and
  both slicers shrink every child uniformly to fit. Chained adders do overlap in hardware; a DSP
  multiply does not. In WireGuard's Poly1305 body (130-bit Karatsuba with 34×34 inferred leaves,
  Vivado, xc7a200tffg1156-2), a leaf measured at 8.4 ns on its own is laid out at 1.85 ns. Cuts
  then land inside the subtract after a leaf, never at its output, where Vivado could absorb the
  register into the DSP. At 80 MHz the helper's mini-sweep locks at 10 cuts and region growth at
  32–34. A prototype keeping variable multiplies at their measured delay locked the mini-sweep at
  4 cuts, but missed by 0.06 ns in context, and the landscape plateaued; it was not kept. See
  [`SWEEP_DESIGN.md`](SWEEP_DESIGN.md#8-limitations-and-future-work) item 7.
- **Where to look:** `SWEEP.BUILD_SLICE_LANDSCAPE` (`rec`, the `unit_scale` of a hierarchical
  child), `AUTO_PIPELINE.SLICE_DOWN_HIERARCHY_WRITE_VHDL_PACKAGES`, and the locked-hotspot stop in
  `SWEEP.DO_PLANNED_THROUGHPUT_SWEEP`. A lock whose own path misses in context isn't relocked deeper.
- **Reproduce:** the manual Vivado probe `src/tests/pypeline_tests/qor/poly1305/body.py`
  (`-D MHZ=80`, `-D HELPER=1` for the mini-sweep, `0` for region growth); about 25–45 minutes
  each. Not in `known_issues_tests.py`: only vendor synthesis shows the stage count.
  Verified on commit `16f70fd2`.
- **Workaround:** a single inferred product (`make_inferred_mult`) for a body whose depth matters.
  WireGuard's `inferred_body` choice takes the feedback body from 10 stages to 3, at more DSPs.

### Issue #447

**[Synthesis retiming moves timing tops' registers, so measured delays leave out logic][i447]**

- **Front ends:** both (the timing tops are shared). Reproduced with Python.
- **Intended behavior:** a function's measured delay covers all of its logic, from its
  input registers to its output register: timing runs never let the tool move a
  timing top's registers.
- **What happens:** a tool that retimes moves the timing top's registers into the
  function. The logic a register moves past then sits between a port and a register,
  which isn't timed, so the measured delay is too small, and `AUTO_PIPELINE`,
  `AUTO_FSM` and the sweep place registers from it. Nothing fails.
  - The registers' `syn_keep`, `keep` and `dont_touch` don't stop it. Efinity 2021.1
    documents none of the three (it lists `syn_preserve` and `async_reg`), and Yosys
    moved the registers anyway (GHDL warns `unhandled attribute "syn_keep"`).
  - Efinity's timing runs retime today: `EFINITY.py` writes `retiming=1`. On Trion
    `T8F81`, a 32-bit `mask_and_add` ((a & b) + b) measures 3.961 ns against 8.799 ns
    for its adder alone, and its timing top has 128 flip-flops instead of 96.
  - Yosys does the same when retiming is on: `synth_ecp5 -noabc9 -retime` took a
    LUT-only 128-bit parity top on ECP5 from 257 flip-flops and 5.93 ns to 298 and
    3.73 ns. The build's Yosys flows don't retime.
  - Vivado and Diamond turn retiming off. Quartus and Gowin leave the tool's default:
    Quartus showed no retiming with `mask_and_add`; Gowin was not checked.
- **Where to look:** the `retiming` parameter in `EFINITY.py`'s project XML. With
  `retiming=0`, the reproducer measures 9.100 ns against 8.799 ns, with 96 flip-flops.
  The 72 committed delays in `cache/delay/efinity/Ti60F225/` were measured with
  retiming on, and the delay cache key (`SYN.GET_CACHED_LOGIC_FILE_KEY`, the
  operator's name per tool and part) doesn't cover the setting, so they have to be
  deleted. `syn_preserve` on the registers kept Efinity's original output register,
  but retiming still added a retimed copy of it.
- **Reproduce:** `run_all.py --category known_issues -t efinity_retiming_timing_top_known_issue -j 1`
  (XFAIL while the bug is present; needs Efinity).
  `inst/efinity_retiming_timing_top_test.py` builds
  `inst/efinity_retiming_timing_top_design.py` from an empty delay cache of its own and
  compares the two delays. Its exit 2 means no Efinity or a failed build, so read the
  log for the FAIL line.
- **Workaround:** none from a design: the backends' scripts set retiming.

### Issue #396

**[AUTO_PIPELINE does not know DSP48 boundaries, so its registers land in the fabric][i396]**

- **Front ends:** both (the planner is shared). Seen with Python.
- **What happens:** this is a feature request, not a wrong result. The planner places cuts by the delay landscape and does not know a DSP48 can absorb registers at its inputs (`AREG`/`BREG`/`CREG`/`DREG`), after its multiplier (`MREG`) and at its output (`PREG`), nor that it has a pre-adder and a post-adder with a `PCIN`/`PCOUT` cascade. The cuts it adds land in fabric flip-flops while the DSP48s run combinationally. In WireGuard's Poly1305 pair coefficient (130-bit Karatsuba, 34-bit inferred leaves, 36 DSP48E1, Vivado 2026.1, xc7a200t) the worst path at 80 MHz falls from 37.4 ns at 0 stages to 11.4 ns at 8, always through two DSP48E1 levels with no internal register used and 19 or more CARRY4 levels around them.
- **Where to look:** the slicing described under [#390][i390], which is one part of this request: the sweep shrinks a hierarchy's DSP leaves with it, so cuts miss the leaf outputs. See [`SWEEP_DESIGN.md`](SWEEP_DESIGN.md#8-limitations-and-future-work) item 7. The vendor-neutral planner would need a per-backend notion of which leaves a macro can absorb registers around.
- **Reproduce:** the manual Vivado probe `src/tests/pypeline_tests/qor/poly1305/body.py` from [#390][i390], or the table in the issue. Not in `known_issues_tests.py`: only vendor synthesis shows the stage count.
- **Workaround:** a single inferred product (`make_inferred_mult`) lets Vivado place the DSP registers itself, at more DSPs. See [#390][i390].

### Issue #393

**[sky130 area estimates leave out primitives whose delay is modeled from measured widths][i393]**

- **Front ends:** both (the `device_models` backend).
- **What happens:** a primitive operator whose delay comes from the width model (`Function: BIN_OP_AND_uint32_t_uint32_t modeled path delay: ... from measured widths`) is never synthesized on its own, so its leaf area is never measured or cached. The build's area estimate then reports `N leaf area(s) not yet cached` and leaves those operators out, and the `_area.json` sidecar lists them in `missing_leaf_area_funcs`. This holds even in the mode the area estimate exists for (`--no_hier_syn --no_sweep`), which measures every uncached leaf on the spot. The estimate is low for any design that uses such operators, and the warning never goes away.
- **Where to look:** the modeled-delay branch of `SYN.ADD_PATH_DELAY_TO_LOOKUP` (`from measured widths`) skips the leaf synthesis that also writes `SYN.WRITE_CACHED_LEAF_AREA`. The branch for a warm delay cache already forces one synthesis when `GET_CACHED_LEAF_AREA` is `None`; the modeled branch has no such rule. `SYN.WRITE_AREA_ESTIMATE_FILE` reports the omissions. See [DEVICE_MODELS_DESIGN.md](DEVICE_MODELS_DESIGN.md#5-limitations-and-future-work).
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t area_estimate_build_report_test -j 1` (XFAIL while the bug is present; needs yosys and GHDL; mode 1 builds `inst/leaf_1ll_cap_design.py`) fails with "mode-1 build left leaf areas uncached after its own forced remeasure pass", on commit `deac5d21` too. The test stops there, so its modes 2 and 3 do not run while the bug is present. It is registered in `known_issues`; once fixed, it moves back to `build_report_device_models`.
- **Workaround:** none known. The estimate reports how many leaf areas it is missing.

### Issue #427

**[arrays declared `(0 to N-1)` become byte reversals in the generated Verilog][i427]**

- **Front ends:** both (the VHDL types are shared). Seen with Python.
- **What happens:** the hardware is correct; the cost is netlist shape and simulation speed.
  `c_structs_pkg` declares arrays with ascending ranges, and GHDL puts element 0 of such an
  array at the MSB when it flattens it. The conversions put element 0 at the LSB, so with
  `--verilog` each one becomes a concatenation of reversed elements:
  `array_to_uint_le(a)` is `{ a[7:0], a[15:8], a[23:16], a[31:24] }`, and so are the
  `<T>_to_slv` conversions around FIFOs and RAMs. The reporter measured about 12% of a
  Verilator system simulation in these assignments. With a descending range they are plain
  wires.
- **Where to look:** `VHDL.py` writes the array types (`is byte_array_t(0 to` and
  `is array(0 to`), `to_byte_array` and the `_to_slv` functions. With descending ranges,
  array ports of a flattened netlist change bit order, which breaks Verilog that instantiates
  one, and positional aggregates and slices change meaning, in raw VHDL text too.
- **Reproduce:** the design in the issue, built with `--comb --no_synth --verilog` (seen on
  `08ab0a11`). Not in `known_issues_tests.py`: the output is correct, only its shape differs.
- **Workaround:** none in the tools. Keeping words as wide integers instead of byte arrays at
  FIFO, RAM and port boundaries avoids the conversions.

### Issue #457

**[Vivado can retain state used only by simulation-control operations][i457]**

- **Front end:** Python. The observed designs use Pypeline's simulation-control functions.
- **What happens:** Vivado 2019.2 can preserve state whose only observable fanout is a
  `sim_finish()` or assertion-only simulation observer after synthesis removes the
  simulation-control logic. In the RISC-V design, the mailbox's two finish-delay
  registers and one completion bit remained. A standalone report UART also retained
  seven character bits and one valid bit used only by its stalled-output assertion.
  This is extra hardware and can affect timing; it does not show a functional mismatch
  by itself.
- **Where to look:** inspect the synthesized cell path and generated VHDL around state
  that feeds simulation-control calls. The RISC-V workaround is in
  `include/pypeline/riscv/tohost.py`; the UART test checks its valid/data behavior under
  backpressure outside the synthesized UART.
- **Reproduced:** on the M6 working tree based on
  `d2003a61e50763988874e9c11ddf734426d84752`, using Vivado 2019.2 on the Arty A7-100T
  (`xc7a100tcsg324-1`) out-of-context synthesis. The issue contains the reproducer.
- **Workaround:** put simulation-only state and its sequential process inside raw VHDL
  `-- synthesis translate_off` directives and attach an equivalent `@sim_model` for
  native simulation. For assertion-only monitors, remove the in-design state and
  verify the protocol in a testbench. Check native simulation, GHDL and the synthesized
  netlist: raw VHDL needs a model, and Vivado may otherwise retain observer registers.

### Issue #372

**[`AUTO_PIPELINE(func, latency=N)` adds cuts its `@pipeline_latency` calls make unnecessary][i372]**

- **Front ends:** Python. The planner is shared; C's `#pragma AUTOPIPELINE N` was not checked.
- **What happens:** when `func`'s `@pipeline_latency` calls already supply the N cycles, the planner still places N cuts. They survive only where they add no latency: in logic running parallel to those calls. That branch gets registers it does not need, and anything leaving it before the return value (a `VOLATILE` or C global write) appears later. The hardware meets the declared latency, but it is larger than it needs to be.
- **Where to look:** `AUTO_PIPELINE.ENFORCE_AUTO_PIPELINE_REGIONS` and `BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS`. A fixed region gets N cuts, and the check after lowering looks only at the realized total latency.
- **Reproduce:** in the issue, or `python3 src/tests/pypeline_tests/known_issues_tests.py -k fixed_auto_pipeline_extra_cuts` (XFAIL while the bug is present).
- **Workaround:** leave `latency=` off when the calls already supply it, or move the parallel logic out of the tagged function.

### Issue #389

**[a path inside an imported helper is blamed on the function around it][i389]**

- **Front ends:** Python.
- **What happens:** a call's instance is labeled with the name it is called by. An imported function called by its bare name (`square`, or an alias such as WireGuard's `feedback_mul_add_mod` for `poly1305_math_residue_mul_add_mod_inferred`) has a module-prefixed function name that is in no register name, and the sweep attributes a critical path by finding function names inside register names. A path inside the helper goes to the nearest enclosing function found by name, or to the AUTO_PIPELINE region root around it, which is also found by its instance's label path. The sweep then mini-sweeps that whole function or region instead of the repeated helper, which can take more registers or more syntheses.
- **Where to look:** `SWEEP.RANK_PATH_FUNC_CANDIDATES`. Region roots are matched by `SYN.INSTANCE_LABEL_POSITION` only after name matches fail, so designs that match by name today blame the same function. Matching every candidate by its instances' label paths would replace name matching and change what those designs blame.
- **Reproduce:** the two-module design is in the issue. `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t imported_helper_attribution_known_issue -j 1` (XFAIL while the bug is present) runs it in process, with no synthesis tool (`inst/imported_helper_attribution_test.py`).
- **Workaround:** call the helper from a function in its own module: a same-module call is labeled with the module-prefixed name.

### Issue #459

**[`run_all.py`'s `pdw_tb` leaves a `pipelinec_output_*` folder in the repository root][i459]**

- **Front end:** Python (test registrations).
- **What happens:** every `run_all.py` run that includes `native_sim:pdw_tb` leaves
  `pipelinec_output_pdw_tb.py_<pid>/software/pypeline_host_types.py` in the directory it
  was started from. Each run adds a folder, and `.gitignore` does not cover them.
- **Where to look:** `native_sim_tests.py`. `pdw_tb` sets no `needs_out_dir=True`, so
  `pypelinec` uses `./pipelinec_output_<file>_<pid>`, and `pypeline_sim.run_sim` exports
  the design's host types there. Other `PYPELINEC` registrations without it leave nothing
  only because their designs export no host types. Add `needs_out_dir=True` to all.
- **Reproduce:** `run_all.py --category known_issues -t native_sim_output_dir_known_issue -j 1`
  (XFAIL while a `native_sim` registration runs `pypelinec` with no output folder; it
  lists them without running them).
- **Workaround:** delete the folders.

### Issue #479

**[A factory can't give its function a computed set of separate input ports](https://github.com/JulianKemmerer/PipelineC/issues/479)**

- **Front end:** Python.
- **Intended behavior:** the workaround below is how library code is written, and no design is
  blocked. An unpacking operation can come later that makes each field of a struct argument an
  input port of its own. Its spelling is open: `**ins: ins_t` is short, but in standard
  Python typing it says that every extra argument is an `ins_t`. A keyword that only
  Pypeline has isn't wanted.
- **What happens** (on `613accad`), with `def add_all(**ins: ins_t)`:
  - Elaboration stops at `ins[name]` with `Unknown reference base 'ins' in func 'add_all'`.
  - Native simulation runs the function as plain Python, without converting the arguments to
    the types of the fields: 260 stays 260 where the field is a `uint8_t`.
- **Where to look:** `_sim_type_wrap` (`src/pypeline.py`) converts only the arguments that the
  signature names. `FuncElaborator._setup_inputs` (`src/PY_TO_LOGIC.py`) makes an input port
  for each of those, and doesn't look at a `**` argument, which would have to be refused until
  it is supported.
- **Reproduce:** `run_all.py --category known_issues -k separate_input_ports -j 2` (XFAIL until
  it is supported), one registration for elaboration and one for native simulation.
- **Workaround:** vary the types, as for outputs. Named inputs of any types are the fields of one
  struct argument, `add_all(ins_t(cpu=n, gpu=10))`. Numbered inputs of one type are one array
  argument, with its length from a parameter. Structs and arrays nest.

### Issue #403

**[the top level's `#pragma INST_ARRAY` connections come out in a hash-dependent order][i403]**

- **Front ends:** C only (`#pragma INST_ARRAY` is C-only). Only the order of concurrent assignments and of one comment changes, so the hardware is the same.
- **What happens:** with two or more `INST_ARRAY` globals on one side, or an `INST_ARRAY` read array read by two or more MAINs, the instance-array connection blocks in `top/top.vhd` come out in a different order from one `PYTHONHASHSEED` to the next, and the comment above them prints a Python set (`{'a_global', 'b_global'}`). `inst/c_inst_array_order_design.c` (two write-side globals, each read by two MAINs) writes different `top.vhd` files with `PYTHONHASHSEED=0` and `=1`; sorted, they differ only in that comment. A generated file should depend only on the design, and any cache keyed by its text (`--syn_cache`) misses. `examples/instance_array.c` has one global per side and one reader, so it is not affected. Some C instance names (loop iterations, for example) carry `id()`-derived suffixes that change between runs on their own; the fixture's `top.vhd` has none.
- **Where to look:** the "WRITE SIDE" and "READ SIDE" instance-array sections of `VHDL.WRITE_MULTIMAIN_TOP`: the loops `for wr_var_name in write_inst_array_vars`, `for rd_var_name in read_inst_array_vars` and the write side's `for read_func_inst in read_insts`, and the two comments that print those sets. The lists that assign array indices are already sorted. Sorting the three loops and the two printed sets makes both seeds' files equal (checked on a copy of the tree).
- **Reproduce:** `python3 src/tests/pypeline_tests/run_all.py --category known_issues -t c_inst_array_order_known_issue -j 1` (XFAIL while the bug is present; two `--no_synth` builds, about 8 seconds). It runs `inst/top_level_reader_order_test.py` on `inst/c_inst_array_order_design.c`.
- **Workaround:** set `PYTHONHASHSEED` to a fixed value for builds whose output is compared.

[issues]: https://github.com/JulianKemmerer/PipelineC/issues
[discussions]: https://github.com/JulianKemmerer/PipelineC/discussions
[i60]: https://github.com/JulianKemmerer/PipelineC/issues/60
[i71]: https://github.com/JulianKemmerer/PipelineC/issues/71
[i82]: https://github.com/JulianKemmerer/PipelineC/issues/82
[i122]: https://github.com/JulianKemmerer/PipelineC/issues/122
[i137]: https://github.com/JulianKemmerer/PipelineC/issues/137
[i146]: https://github.com/JulianKemmerer/PipelineC/issues/146
[i168]: https://github.com/JulianKemmerer/PipelineC/issues/168
[i175]: https://github.com/JulianKemmerer/PipelineC/issues/175
[i192]: https://github.com/JulianKemmerer/PipelineC/issues/192
[i202]: https://github.com/JulianKemmerer/PipelineC/issues/202
[i288]: https://github.com/JulianKemmerer/PipelineC/issues/288
[i304]: https://github.com/JulianKemmerer/PipelineC/issues/304
[i318]: https://github.com/JulianKemmerer/PipelineC/issues/318
[i353]: https://github.com/JulianKemmerer/PipelineC/issues/353
[i355]: https://github.com/JulianKemmerer/PipelineC/issues/355
[i356]: https://github.com/JulianKemmerer/PipelineC/issues/356
[i357]: https://github.com/JulianKemmerer/PipelineC/issues/357
[i358]: https://github.com/JulianKemmerer/PipelineC/issues/358
[i359]: https://github.com/JulianKemmerer/PipelineC/issues/359
[i362]: https://github.com/JulianKemmerer/PipelineC/issues/362
[i365]: https://github.com/JulianKemmerer/PipelineC/issues/365
[i366]: https://github.com/JulianKemmerer/PipelineC/issues/366
[i367]: https://github.com/JulianKemmerer/PipelineC/issues/367
[i369]: https://github.com/JulianKemmerer/PipelineC/issues/369
[i370]: https://github.com/JulianKemmerer/PipelineC/issues/370
[i371]: https://github.com/JulianKemmerer/PipelineC/issues/371
[i372]: https://github.com/JulianKemmerer/PipelineC/issues/372
[i376]: https://github.com/JulianKemmerer/PipelineC/issues/376
[i378]: https://github.com/JulianKemmerer/PipelineC/issues/378
[i379]: https://github.com/JulianKemmerer/PipelineC/issues/379
[i381]: https://github.com/JulianKemmerer/PipelineC/issues/381
[i385]: https://github.com/JulianKemmerer/PipelineC/issues/385
[i388]: https://github.com/JulianKemmerer/PipelineC/issues/388
[i389]: https://github.com/JulianKemmerer/PipelineC/issues/389
[i390]: https://github.com/JulianKemmerer/PipelineC/issues/390
[i391]: https://github.com/JulianKemmerer/PipelineC/issues/391
[i393]: https://github.com/JulianKemmerer/PipelineC/issues/393
[i396]: https://github.com/JulianKemmerer/PipelineC/issues/396
[i397]: https://github.com/JulianKemmerer/PipelineC/issues/397
[i398]: https://github.com/JulianKemmerer/PipelineC/issues/398
[i402]: https://github.com/JulianKemmerer/PipelineC/issues/402
[i403]: https://github.com/JulianKemmerer/PipelineC/issues/403
[i406]: https://github.com/JulianKemmerer/PipelineC/issues/406
[i410]: https://github.com/JulianKemmerer/PipelineC/issues/410
[i411]: https://github.com/JulianKemmerer/PipelineC/issues/411
[i414]: https://github.com/JulianKemmerer/PipelineC/issues/414
[i416]: https://github.com/JulianKemmerer/PipelineC/issues/416
[i418]: https://github.com/JulianKemmerer/PipelineC/issues/418
[i419]: https://github.com/JulianKemmerer/PipelineC/issues/419
[i425]: https://github.com/JulianKemmerer/PipelineC/issues/425
[i426]: https://github.com/JulianKemmerer/PipelineC/issues/426
[i427]: https://github.com/JulianKemmerer/PipelineC/issues/427
[i436]: https://github.com/JulianKemmerer/PipelineC/issues/436
[i439]: https://github.com/JulianKemmerer/PipelineC/issues/439
[i441]: https://github.com/JulianKemmerer/PipelineC/issues/441
[i442]: https://github.com/JulianKemmerer/PipelineC/issues/442
[i444]: https://github.com/JulianKemmerer/PipelineC/issues/444
[i445]: https://github.com/JulianKemmerer/PipelineC/issues/445
[i446]: https://github.com/JulianKemmerer/PipelineC/issues/446
[i447]: https://github.com/JulianKemmerer/PipelineC/issues/447
[i451]: https://github.com/JulianKemmerer/PipelineC/issues/451
[i455]: https://github.com/JulianKemmerer/PipelineC/issues/455
[i456]: https://github.com/JulianKemmerer/PipelineC/issues/456
[i457]: https://github.com/JulianKemmerer/PipelineC/issues/457
[i458]: https://github.com/JulianKemmerer/PipelineC/issues/458
[i459]: https://github.com/JulianKemmerer/PipelineC/issues/459
[i460]: https://github.com/JulianKemmerer/PipelineC/issues/460
[i464]: https://github.com/JulianKemmerer/PipelineC/issues/464
[i472]: https://github.com/JulianKemmerer/PipelineC/issues/472
[i477]: https://github.com/JulianKemmerer/PipelineC/issues/477
[i482]: https://github.com/JulianKemmerer/PipelineC/issues/482
[i485]: https://github.com/JulianKemmerer/PipelineC/issues/485
[i486]: https://github.com/JulianKemmerer/PipelineC/issues/486
[i487]: https://github.com/JulianKemmerer/PipelineC/issues/487
[i488]: https://github.com/JulianKemmerer/PipelineC/issues/488
[i489]: https://github.com/JulianKemmerer/PipelineC/issues/489
[i491]: https://github.com/JulianKemmerer/PipelineC/issues/491
[i492]: https://github.com/JulianKemmerer/PipelineC/issues/492
[i493]: https://github.com/JulianKemmerer/PipelineC/issues/493
[i494]: https://github.com/JulianKemmerer/PipelineC/issues/494
[i495]: https://github.com/JulianKemmerer/PipelineC/issues/495
[d323]: https://github.com/JulianKemmerer/PipelineC/discussions/323
[d326]: https://github.com/JulianKemmerer/PipelineC/discussions/326
[p310]: https://github.com/JulianKemmerer/PipelineC/pull/310
[p374]: https://github.com/JulianKemmerer/PipelineC/pull/374
