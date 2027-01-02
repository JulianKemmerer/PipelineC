# Example command lines:
#  # Always need the path to ghdl yosys nextpnr etc, ex.
#  export OSS_CAD_SUITE=/path/to/oss-cad-suite
#  # Only needed if this directory is copied outside the PipelineC repo
#  export PIPELINEC_REPO=/path/to/PipelineC
#
#  PICO ICE:
#    # The blinky design on the 12 MHz pin clock, see top.py (same as
#    # PYPELINE_TOP_FILE=top.py default): one pypelinec --pins command
#    make clean all
#    # VGA test pattern on PMOD0+PMOD1, see vga_top.py
#    make clean all PYPELINE_TOP_FILE=vga_top.py
#    # I2S PMOD on PMOD1 to Ethernet (RMII PHY on PMOD0), the PLL makes the I2S
#    # master clock, see i2s_rx_eth_tx/i2s_rx_eth_tx_top.py
#    make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py"
#    # The RISC-V core running blinky, see riscv/README.md for each program's
#    # command. PYPELINEC_ARGS adds design parameters (-D ...).
#    make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D PROGRAM=gpio/software/blinky.c -D WITH_TRAPS=0 -D IMEM_SIZE=128 -D DMEM_SIZE=4"
#    # Program the FPGA, applies to all designs
#    make prog_pico
#
#  PICO2 ICE:
#    # Same build commands as pico-ice, then program the FPGA
#    make prog_pico2
#    # If nextpnr reports 'FAIL at' a clock rate, another placement seed may meet it
#    make all PYPELINE_TOP_FILE=... NEXTPNR_SEED=3
#    # A design with different pins on the pico2-ice (BOARD=PICO is the default)
#    make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py" BOARD=PICO2
YOSYS = $(OSS_CAD_SUITE)/bin/yosys
NEXTPNR = $(OSS_CAD_SUITE)/bin/nextpnr-ice40
ICEPACK = $(OSS_CAD_SUITE)/bin/icepack
ICEPLL = $(OSS_CAD_SUITE)/bin/icepll
DFU_UTIL = $(OSS_CAD_SUITE)/bin/dfu-util
BIN2UF2 = bin2uf2
PIPELINEC_REPO ?= $(realpath ../../../)
PYPELINEC = $(PIPELINEC_REPO)/src/pypelinec
TOP_NAME ?= top
PYPELINE_TOP_FILE ?= $(TOP_NAME).py
SV_TOP_FILE ?= $(TOP_NAME).sv
# Only for designs with a BOARD design parameter: PICO or PICO2
BOARD ?=
# More pypelinec arguments, such as design parameters: -D NAME=VALUE ...
PYPELINEC_ARGS ?=
# Designs on the board's 12 MHz pin clock, whose bitstream pypelinec builds itself
# (--pins). Every other design goes through the PLL and top.sv below.
PIN_CLOCK_TOP_FILES = top.py riscv/measure_top.py
ON_PIN_CLOCK = $(filter $(PYPELINE_TOP_FILE),$(PIN_CLOCK_TOP_FILES))

# Only one PLL producing one clock in design for now...
PLL_CLK_MHZ ?= 25.0
# Default nextpnr targetting the PLL clock freq
NEXTPNR_FREQ ?= $(PLL_CLK_MHZ)
# nextpnr placement seed. A design with tight timing can meet it with another
# seed (nextpnr takes only one --seed, so it is not set through NEXTPNR_ARGS)
NEXTPNR_SEED ?= 0
NEXTPNR_ARGS ?= --freq $(NEXTPNR_FREQ)

ifneq ($(ON_PIN_CLOCK),)
# A plain `make` always asks pypelinec, which does nothing for an unchanged design.
# prog_pico uploads the gateware.bin that is there.
all gateware.bin:
	PATH="$$PATH:$(OSS_CAD_SUITE)/bin" $(PYPELINEC) $(PYPELINE_TOP_FILE) --comb --syn_tool open_tools --pins ice40.pcf --out_dir pypeline_output $(PYPELINEC_ARGS) > pypelinec.log || { tail -n 20 pypelinec.log; false; }
	cp pypeline_output/top/top.bin gateware.bin
else
all: pypeline gateware.bin
endif

clean:
	$(RM) -r pypeline_output
	$(RM) pypelinec.log
	$(RM) pll.v
	$(RM) *.json *.asc *.bin *.uf2 yosys_build.ys
	$(RM) yosys_stderr.log
	$(RM) dfu_util.log
	$(RM) mpremote.log

prog_pico: gateware.bin
	sudo $(DFU_UTIL) -d 1209:b1c0 -a 1 -D gateware.bin -R > dfu_util.log

# pip3 install mpremote if needed
prog_pico2: gateware.bin
	mpremote cp gateware.bin : > mpremote.log
	mpremote run pico2_program_ice.py >> mpremote.log

ifeq ($(ON_PIN_CLOCK),)
gateware.bin: $(SV_TOP_FILE)
	$(ICEPLL) -q -i 12 -o $(PLL_CLK_MHZ) -p -m -f pll.v
	{ printf 'ghdl --std=08 -frelaxed '; cat pypeline_output/vhdl_files.txt; printf ' -e pypeline_top\n'; } > yosys_build.ys
	echo 'read_verilog -sv $(SV_TOP_FILE) pll.v' >> yosys_build.ys
	echo 'synth_ice40 -top $(TOP_NAME) -json $*.json' >> yosys_build.ys
	$(YOSYS) -q -m ghdl -s yosys_build.ys 2> yosys_stderr.log
	$(NEXTPNR) -q --seed $(NEXTPNR_SEED) --up5k --package sg48 --pcf ice40.pcf --json $*.json --asc $*.asc $(NEXTPNR_ARGS)
	$(ICEPACK) $*.asc $@
endif

.bin.uf2:
	$(BIN2UF2) -o $@ $<

# Pypeline design -> VHDL files listed in pypeline_output/vhdl_files.txt
pypeline:
	$(PYPELINEC) $(PYPELINE_TOP_FILE) --top pypeline_top --out_dir pypeline_output --comb --no_synth -D PLL_CLK_MHZ=$(PLL_CLK_MHZ) $(if $(BOARD),-D BOARD=$(BOARD)) $(PYPELINEC_ARGS) > pypelinec.log

.SUFFIXES: .v .sv .asc .bin .uf2
