# rtl8723bu_bt.bin reconstruction tooling

`rtl8723bu_bt.bin` is Realtek's **MIPS16e** firmware blob for the Bluetooth
controller inside the RTL8723B combo chip (little-endian MIPS, compressed
16-bit instructions with 32-bit extended forms and interleaved literal/address
words, running on a core that also uses the MIPS64 ops `daddiu`/`daddu`/`ld`/`sd`).
These
scripts let you turn it into an assemblable GNU-as source that reproduces the
binary **bit-for-bit**, then patch it and re-verify.

The end result is a `.S` file you can assemble with a MIPS-enabled GNU binutils
(`make verify-mnemonic` already does exactly this and `cmp`s the result):

```
<mips-prefix>as      -mips32r2 -o fw.o firmware_mnemonic.S  # e.g. mipsel-linux-gnu-as
<mips-prefix>objcopy -O binary -j .text fw.o fw.bin
cmp fw.bin ../rtl8723bu_bt.bin                            # must print nothing
```

## Files

| file | purpose |
|---|---|
| `Makefile` | `make` (verify), `make firmware_mnemonic.S`, `make clean` … |
| `mips16_mnemonic.py` | generates the mnemonic source, auto-demoting anything that won't re-encode |
| `realtek_license.hdr` | the GPL-2.0 header from `hal/HalHWImg8723B_FW.c`, prepended (LF-normalized) to every generated file |
| `firmware_mnemonic.S` | the readable artifact: generated ~3990 real MIPS16e mnemonics + 15 fallback `.hword` (3 unroutable literal loads + 10 `la` / 2 `dla` or macro words) |
| `rtl8723bu_bt.mips16.txt` | generated: full `objdump -D -b binary -m mips16` listing |

All tools expect `CROSS_COMPILE` (kernel-style) to hold your MIPS binutils
prefix — a bare prefix on PATH (`mips64el-linux-gnuabi64-`) or a full path
prefix (`/opt/toolchain/bin/mipsel-linux-gnu-`).

## Patching workflow

```sh
cd tools
export CROSS_COMPILE=mips64el-linux-gnuabi64-   # your MIPS binutils prefix
make                                # builds + verifies the mnemonic source
make firmware_mnemonic.S            # regenerate it, if you want a fresh copy
cp firmware_mnemonic.S mypatch.S
# edit mypatch.S (the /*XXXX*/ comment is the byte offset)
make verify-mnemonic                 # must print RESULT: IDENTICAL for firmware_mnemonic.S
# to see the exact bytes your patch changed, assemble + cmp mypatch.S by hand:
<mips-prefix>as -mips32r2 -o my.o mypatch.S
<mips-prefix>objcopy -O binary -j .text my.o my.bin
cmp my.bin ../rtl8723bu_bt.bin       # prints the first differing byte
```

The `/*XXXX*/` prefix on every line is the byte offset of that instruction in
the blob.  A change to one mnemonic only alters the bytes at that offset — I
verified that editing `li $v1,32722` → `32723` changed exactly one byte (offset
0x06).

## License

Every generated artifact (`firmware_mnemonic.S`,
`rtl8723bu_bt.mips16.txt`, and anything you patch) starts with the GPL-2.0
license header copied verbatim from `hal/HalHWImg8723B_FW.c` (stored in
`realtek_license.hdr`, LF-normalized for the `.S`/`.txt` files — the source
uses CRLF).  The header is emitted by the generator and by the `$(LIST)`
Makefile rule, so it is always present on regeneration.

## Gotchas this tooling handles for you

- `.set noreorder` is mandatory: MIPS16e branches/jumps have delay slots, and
  GNU as's default `reorder` mode would reorder instructions and change layout.
- objdump pseudo-mnemonics are not feedable to as as-is: MIPS16e ALU ops are
  two-operand (`or $v1,$a0`), `li` immediates are decimal, and literal-pool
  loads print the absolute target (`lw v0,0xd8`) while gas wants a `($pc)`
  offset: `lw $v0,0xd0($pc)` (offset = `(target - pc + 2) & ~3`).
- `.hword` values must be byte-swapped relative to the listing's memory-order
  hex (`cff7` → `.hword 0xf7cf`).
- GNU as (binutils) only assembles 64-bit MIPS16e ops — `lwu`, `ld`, `sd`,
  `daddu`, `daddiu` — when the ISA bit is **MIPS III**: `-mips3` / `-mips64` /
  `.set mips3`.  MIPS32/MIPS32r2 are gated out (verified: `-mips32r2` fails even
  in plain 32-bit mode).  The generator wraps each such op in a localized
  `.set mips3` block so it round-trips as a real mnemonic.
- Branch and call targets: objdump prints the target with the MIPS16e **ISA
  mode bit** set (`b 0x219`, `jal 0x10b4d1` — actually even real targets, `+1`).
  gas assembles them via a `($pc)`-relative expression —
  `b .+0x20` where `delta = (target & ~1) - pc`, and `jal 0x10b4d0` (masked
  even).  **gas reads bare numbers as decimal**, so the generator always emits a
  literal `0x` prefix on these deltas (`.+0x152`, not `.+152`).
- gas rejects absolute numeric branch targets in MIPS16e mode entirely
  ("branch to a symbol in another ISA mode"); only `.`-relative expressions work.
- The remaining 15 fallbacks are structural, not fixable: the three
  literal-pool `lw` at 0x00e8/0x012c/0x0854 encode a 2-byte form gas won't
  reproduce (it emits `0x80b6` instead of `0x81b6`), and the ten `la` / two
  `dla` are load-address macro words gas expands into different code.
- The `0xd8`–`0x130` region is a literal/address table (data), not code — it is
  kept as `.hword` at identical offsets.

## Installing a MIPS toolchain

```
sudo apt install binutils-mips64el-linux-gnuabi64   # Debian/Ubuntu
export CROSS_COMPILE=mips64el-linux-gnuabi64-       # or a full path prefix
```

Then run `make` (or the scripts directly) from `tools/`; they load `as`,
`objcopy`, and `objdump` via the `CROSS_COMPILE` prefix.
