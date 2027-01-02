"""AUTO_PIPELINE(latency=N) pipelines (AUTO_PIPELINE.PipelineScheduler) give the result of the
same function without registers, N clocks later.

scheduled_pipeline_design.py holds the pipelines and the comparison. This runs it:

- under cocotb and GHDL, where the generated VHDL must hold a pipeline of each latency,
  and no register beside @pipeline_latency calls that take all the clocks (#372);
- natively, all but the @pipeline_latency calls, which plain native simulation refuses
  there, and again with SKEW=1, which compares with the wrong cycle and must fail;
- through a second build of the VHDL only, in a process with another PYTHONHASHSEED,
  which must write the same files: a schedule is the same in every build.

Two options run something else instead, on sky130: --cold_cache checks what a schedule
needs from the timing tool, with an empty delay cache (cold_cache), and --split_muxes
compares the results of pipelines with registers inside their MUXes (split_muxes).

Run standalone: python3 scheduled_pipeline_test.py [--cold_cache | --split_muxes] --out_dir DIR
"""

import argparse
import glob
import os
import re
import subprocess
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(THIS_DIR, "..", "..", "..", "pypelinec")
DESIGN = os.path.join(THIS_DIR, "scheduled_pipeline_design.py")
# {function: the latencies scheduled_pipeline_design.PIPELINES gives it}
PIPELINES = {
    "execute": [2, 5, 9],
    "three_steps": [4],
    "square": [2],
    "one_and": [3],
    "wires": [2],
    "beside_fixed_latency": [2, 4],
}


def _pypelinec(options, out_dir, hash_seed, **env):
    result = subprocess.run(
        [sys.executable, PYPELINEC, DESIGN, "--comb", *options, "--out_dir", out_dir],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=dict(os.environ, PYTHONHASHSEED=hash_seed, **env),
    )
    print(result.stdout)
    return result.stdout, result.returncode


def _simulate(out_dir, functions, *options):
    """Checks these functions' pipelines in GHDL. Returns their _pipelined_vhdl"""
    options = ["--sim", "--cocotb", "--ghdl", "--run", "all", *options]
    out, code = _pypelinec(options, out_dir, "1")
    assert code == 0 and "TESTS=1 PASS=1 FAIL=0" in out, f"GHDL run exited {code}"
    checked = out.count("checked 300 cycles")
    pipelines = sum(len(PIPELINES[function]) for function in functions)
    assert checked == pipelines, f"{checked} pipelines were checked"
    return _pipelined_vhdl(out_dir)


def _pipelined_vhdl(out_dir):
    """{file name: text} of every function with registers inside"""
    texts = {}
    for path in glob.glob(os.path.join(out_dir, "**", "*CLK_*.vhd"), recursive=True):
        name = os.path.basename(path)
        if "_0CLK_" not in name:
            with open(path) as f:
                texts[name] = f.read()
    return texts


def _assert_same_vhdl(again, built):
    assert again.keys() == built.keys(), sorted(again.keys() ^ built.keys())
    different = [name for name in again if again[name] != built[name]]
    assert not different, f"another schedule in {different}"


def cold_cache(out_dir):
    """The price of a split adder's pieces needs adders of a few narrower widths, which
    the design doesn't have. They are timed once, into the delay cache, and the build
    that times them places the same registers as the next one, which only reads them."""
    cache_dir = os.path.join(out_dir, "cache")
    options = ["--no_synth", "--syn_tool", "device_models", "-D", "ONLY=three_steps"]

    def build(name):
        """Its VHDL, and how many operators it had to time"""
        build_dir = os.path.join(out_dir, name)
        out, code = _pypelinec(options, build_dir, "1", PYPELINEC_CACHE_DIR=cache_dir)
        assert code == 0, f"the {name} build exited {code}"
        (runs,) = re.findall(r"Synthesis results: .* (\d+) new run", out)
        # One run is for three_steps itself: only operators go into the cache
        return _pipelined_vhdl(build_dir), int(runs) - 1

    timed, runs = build("empty_cache")
    names = [
        f"{op}_uint{n}_t_uint{n}_t" for op in ("PLUS", "MINUS") for n in (1, 8, 16)
    ]
    for name in names:
        pattern = os.path.join(cache_dir, "delay", "**", f"BIN_OP_{name}.delay")
        assert glob.glob(pattern, recursive=True), f"{name} wasn't timed"
    # And the design's own 32-bit adder and subtract, and for that subtract, whose
    # operands have unequal widths, one with equal ones to compare it with
    assert runs == len(names) + 3, f"timed {runs} operators"
    read, runs = build("full_cache")
    assert runs == 0, f"timed {runs} operators with all of them in the cache"
    _assert_same_vhdl(read, timed)
    print("PASS: a schedule is the same whether its delays were cached or not")


def split_muxes(out_dir):
    """A MUX is only split where its delay depends on its width, as sky130's does: each
    piece's select drives fewer bits. The execute unit must keep its results."""
    options = ["--syn_tool", "device_models", "-D", "ONLY=execute"]
    built = _simulate(out_dir, ["execute"], *options)
    split = [name for name in built if name.startswith("MUX_")]
    assert split, f"no MUX with registers inside in {sorted(built)}"
    print(f"PASS: pipelines with {split} match the function without registers")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out_dir", required=True)
    parser.add_argument("--cold_cache", action="store_true")
    parser.add_argument("--split_muxes", action="store_true")
    args = parser.parse_args()
    out_dir = os.path.abspath(args.out_dir)
    if args.cold_cache or args.split_muxes:
        (cold_cache if args.cold_cache else split_muxes)(out_dir)
        return

    built = _simulate(os.path.join(out_dir, "ghdl"), PIPELINES)
    for function, latencies in PIPELINES.items():
        for latency in latencies:
            entity = f"{function}_{latency}CLK_"
            assert any(
                entity in name for name in built
            ), f"no {entity} in {sorted(built)}"
    (text,) = [built[name] for name in built if "beside_fixed_latency_2CLK_" in name]
    adder_clocks = re.findall(r"entity work\.BIN_OP_PLUS_\w+?_(\d+)CLK_", text)
    assert adder_clocks == [
        "0"
    ], f"the adder beside the calls has {adder_clocks} registers"

    options = ["--sim", "--run", "all", "-D", "NATIVE=1"]
    out, code = _pypelinec(options, os.path.join(out_dir, "native"), "1")
    natively = sum(map(len, PIPELINES.values())) - len(
        PIPELINES["beside_fixed_latency"]
    )
    checked = out.count("checked 300 cycles")
    assert code == 0 and checked == natively, f"{checked} passed natively, exit {code}"
    options += ["-D", "SKEW=1"]
    out, code = _pypelinec(options, os.path.join(out_dir, "skew"), "1")
    assert code != 0 and "AssertionError" in out, "comparing the wrong cycle passed"

    again_dir = os.path.join(out_dir, "again")
    out, code = _pypelinec(["--no_synth"], again_dir, "2")
    assert code == 0, f"the second build exited {code}"
    _assert_same_vhdl(_pipelined_vhdl(again_dir), built)
    print("PASS: scheduled pipelines match the functions without registers")


if __name__ == "__main__":
    main()
