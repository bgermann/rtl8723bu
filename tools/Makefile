# Reassembling rtl8723bu_bt.bin (Realtek BT, MIPS16e) to bit-for-bit equality.
#
# The firmware is a flat blob of little-endian MIPS16e code (the compressed
# 16-bit ISA) with 32-bit extended instructions (addiu, jal/jalx, loads) and
# literal/address words interleaved.  It runs on a 64-bit-capable core: it also
# uses the MIPS64 ops daddiu/daddu/ld/sd, which binutils gates behind MIPS III.
# These targets regenerate an assemblable source for it and verify the result
# byte-for-byte.
#
# Requires CROSS_COMPILE to point at your MIPS binutils prefix, e.g.
#   make CROSS_COMPILE=mips64el-linux-gnuabi64-
#   make CROSS_COMPILE=/opt/toolchain/bin/mipsel-linux-gnu-
#   export CROSS_COMPILE=mips64el-linux-gnuabi64-   # then plain 'make'
# On Debian/Ubuntu: sudo apt install binutils-mips64el-linux-gnuabi64
#
# Targets:
#   make              verify the mnemonic source (regenerates as needed)
#   make firmware_mnemonic.S  the human-readable, patchable mnemonic source
#   make disasm       refresh rtl8723bu_bt.mips16.txt from the current blob
#   make clean        remove generated files

BIN  := ../rtl8723bu_bt.bin
LIST := rtl8723bu_bt.mips16.txt

# CROSS_COMPILE is only needed for targets that run the toolchain; the error
# is raised lazily so `make clean` still works without it.
CROSS_COMPILE ?= $(error CROSS_COMPILE is not set; \
use e.g. make CROSS_COMPILE=mips64el-linux-gnuabi64-)

# Plain `=` (not `?=`): GNU make predefines a built-in AS=as, which would win
# over `?=` and leave $(AS) pointing at the wrong assembler.  `=` makes the
# prefix here authoritative; override on the command line (make AS=...) if ever
# needed.  CROSS_COMPILE still expands lazily so `make clean` needs no toolchain.
AS      = $(CROSS_COMPILE)as
OBJCOPY = $(CROSS_COMPILE)objcopy
OBJDUMP ?= $(CROSS_COMPILE)objdump

.PHONY: all disasm verify verify-mnemonic clean
all: verify

$(LIST): $(BIN)
	$(OBJDUMP) -D -b binary -m mips16 $(BIN) > $@.tmp
	{ sed 's/\r$$//' realtek_license.hdr; echo; cat $@.tmp; } > $@
	rm -f $@.tmp

firmware_mnemonic.S: $(BIN) $(LIST) mips16_mnemonic.py
	python3 mips16_mnemonic.py $(LIST) $(BIN) -o $@

# Assemble + extract + cmp against the blob, all inline (no external script).
VERIFY_TMP := .fwverify
verify-mnemonic: firmware_mnemonic.S
	rm -rf $(VERIFY_TMP)
	mkdir -p $(VERIFY_TMP)
	$(AS) -mips32r2 -mabi=32 -o $(VERIFY_TMP)/fw.o $<
	$(OBJCOPY) -O binary -j .text $(VERIFY_TMP)/fw.o $(VERIFY_TMP)/fw.bin
	cmp $(VERIFY_TMP)/fw.bin $(BIN)
	rm -rf $(VERIFY_TMP)
	@echo "RESULT: IDENTICAL (bit-for-bit)"

verify: verify-mnemonic

disasm: $(LIST)

clean:
	rm -rf $(VERIFY_TMP)
	rm -f $(LIST) firmware_mnemonic.S
