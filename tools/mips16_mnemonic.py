#!/usr/bin/env python3
"""Translate a GNU objdump MIPS16e listing into an assemblable source that
assembles to a bit-for-bit identical image, using real mnemonics wherever GNU as
re-encodes them identically and `.hword` data wherever it doesn't.

Convergence loop: start with every instruction as a mnemonic, assemble + extract
+ byte-compare.  Anything that either fails to assemble or whose bytes differ is
demoted to `.hword`, and we repeat until the image is byte-identical.

Usage:
    mips16_mnemonic.py  <objdump.txt>  <original.bin>  -o firmware_mnemonic.S
    <mips>as      -mips32r2 -o fw.o firmware_mnemonic.S   # verify round-trip
    <mips>objcopy -O binary -j .text fw.o fw.bin
    cmp fw.bin original.bin                                # -> IDENTICAL

The toolchain prefix comes from the CROSS_COMPILE environment variable (as in
kernel builds): a bare prefix like `mips64el-linux-gnuabi64-` or a full path
prefix like `/opt/.../bin/mipsel-linux-gnu-`.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile


def tool_prefix():
    cc = os.environ.get("CROSS_COMPILE")
    if not cc:
        sys.exit("CROSS_COMPILE is not set; "
                 "e.g. CROSS_COMPILE=mips64el-linux-gnuabi64- or a full path "
                 "prefix like /opt/.../bin/mipsel-linux-gnu-")
    return cc


CC = tool_prefix()
AS = [CC + "as", "-mips32r2", "-mabi=32"]
OBJCOPY = [CC + "objcopy"]

LINE = re.compile(r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{4}\s)+?)\s+(\S.*?)\s*$")
INT = re.compile(r"-?0x[0-9a-fA-F]+|-?\d+")


class Insn:
    __slots__ = ("off", "hexes", "mnem")

    def __init__(self, off, hexes, mnem):
        self.off = off
        self.hexes = hexes
        self.mnem = mnem


def parse_listing(path):
    out = []
    for raw in open(path, encoding="utf-8", errors="replace"):
        m = LINE.match(raw)
        if m:
            out.append(Insn(int(m.group(1), 16), m.group(2).split(),
                            m.group(3).strip()))
    return out


def reg(x):
    return "$" + x


MEM = {"sw", "sh", "sb", "lw", "lbu", "lhu", "lb", "lwu", "lh", "ld", "sd"}


def try_mnemonic(i):
    """Best-effort mnemonic translation -> gas source line, or None."""
    d = i.mnem.split()
    op = d[0]
    args = d[1].split(",") if len(d) > 1 else []

    if op == "addiu" and len(args) == 2 and args[1].lstrip("-").isdigit():
        # MIPS16e addiu rt,imm (2-op tight form) -- covers the existing
        # special case addiu sp,imm too, and non-sp forms like addiu v0,1
        return "    addiu %s,%s" % (reg(args[0]), args[1])

    # MIPS16e 32-bit addiu form, e.g. "addiu a0,sp,39"
    if op == "addiu" and len(args) == 3 and args[2].lstrip("-").isdigit():
        return "    addiu %s,%s,%s" % (reg(args[0]), reg(args[1]), args[2])

    if op == "li" and len(args) == 2 and INT.fullmatch(args[1]):
        return "    li %s,%s" % (reg(args[0]), args[1])

    if op == "neg" and len(args) == 1:
        return "    neg %s" % reg(args[0])

    if op in ("or", "and", "xor") and len(args) == 2:
        return "    %s %s,%s" % (op, reg(args[0]), reg(args[1]))

    if op == "move" and len(args) == 2:
        return "    move %s,%s" % (reg(args[0]), reg(args[1]))

    if op == "jr" and len(args) == 1:
        return "    jr %s" % reg(args[0])

    # literal-pool load: objdump prints the target as "lw rd,0xNN"; gas wants
    # a ($pc)-relative offset:  imm = ((target - pc + 2) & ~3).  Round-trips
    # for all but a few whose encoded short form gas can't reproduce (those
    # get demoted by the convergence loop).
    if op == "lw" and len(args) == 2 and INT.fullmatch(args[1]) \
            and (args[1].startswith("0x") or args[1].startswith("0X")):
        imm = (int(args[1], 16) - i.off + 2) & ~3
        return "    lw %s,0x%x($pc)" % (reg(args[0]), imm)

    # memory ops with a base register: op rt,imm(rs)
    if op in MEM and len(args) == 2 \
            and args[1].endswith(")") and "(" in args[1]:
        imm, rs = args[1].rstrip(")").split("(")
        return "    %s %s,%s(%s)" % (op, reg(args[0]), imm, reg(rs))

    # --- branches.  objdump prints the absolute target with the MIPS16e ISA
    # bit set (target|1); the real target is even, and gas wants a ($pc)
    #-relative expression (it rejects bare absolute numbers in mips16 mode).
    # delta = (target & ~1) - pc ; even, so gas can encode (delta-2)>>1.
    # NB: must use an EXPLICIT 0x prefix -- gas reads bare numbers as decimal.
    def rel(tgt):
        d = (tgt & ~1) - i.off
        return ".+0x%x" % d if d >= 0 else ".-0x%x" % (-d)

    if op in ("b", "bteqz", "btnez") and len(args) == 1 \
            and INT.fullmatch(args[0]):
        return "    %s %s" % (op, rel(int(args[0], 16)))
    if op in ("beqz", "bnez") and len(args) == 2 \
            and INT.fullmatch(args[1]):
        return "    %s %s,%s" % (op, reg(args[0]), rel(int(args[1], 16)))

    # --- calls.  Same ISA-bit handling: mask off bit 0 so gas sees an even
    # MIPS32-looking target (it refuses odd / ISA-bit addresses).
    if op in ("jal", "jalx") and len(args) == 1 and INT.fullmatch(args[0]):
        return "    %s 0x%x" % (op, int(args[0], 16) & ~1)

    # --- 2- and 3-operand RR ALU (MIPS16e tight/compact forms) ---
    if op in ("addu", "subu", "daddu", "slt", "sltu", "cmp",
              "srav", "sllv") and len(args) == 2:
        return "    %s %s,%s" % (op, reg(args[0]), reg(args[1]))
    if op in ("addu", "subu", "daddu") and len(args) == 3:
        return "    %s %s,%s,%s" % (op, reg(args[0]), reg(args[1]),
                                    reg(args[2]))

    # shifts: 2-op "sll rt,imm" tight form, and 3-op "sll rd,rs,imm"
    if op in ("sll", "srl", "sra") and len(args) == 2 \
            and INT.fullmatch(args[1]):
        return "    %s %s,%s" % (op, reg(args[0]), args[1])
    if op in ("sll", "srl", "sra") and len(args) == 3 \
            and INT.fullmatch(args[2]):
        return "    %s %s,%s,%s" % (op, reg(args[0]), reg(args[1]),
                                    args[2])

    # compare-immediate: cmpi / slti / sltiu rt,imm
    if op in ("cmpi", "slti", "sltiu") and len(args) == 2:
        return "    %s %s,%s" % (op, reg(args[0]), args[1])

    # 64-bit immediate add (MIPS III), e.g. "daddiu a3,sp,124"
    if op == "daddiu" and len(args) == 3 and args[2].lstrip("-").isdigit():
        return "    daddiu %s,%s,%s" % (reg(args[0]), reg(args[1]), args[2])

    if op == "mult" and len(args) == 2:
        return "    mult %s,%s" % (reg(args[0]), reg(args[1]))
    if op == "mflo" and len(args) == 1:
        return "    mflo %s" % reg(args[0])

    if op == "nop":
        return "    nop"

    return None


def hword_line(i):
    def le(h):                # 'cff7' (memory byte order) -> numeric value (LE)
        return int(h[0:2], 16) | (int(h[2:4], 16) << 8)
    hs = ", ".join("0x%04x" % le(h) for h in i.hexes)
    return "    .hword %s   # %s" % (hs, i.mnem)


# binutils only assembles 64-bit MIPS16e ops (and MIPS16e `lwu`) when the ISA
# bit is MIPS III; MIPS32/32r2 are gated out, so wrap each in a localized
# .set mips3 block.
MIPS3_OPS = {"lwu", "ld", "sd", "daddu", "daddiu"}


def emit_line(i, fallback):
    if i.off in fallback:
        return hword_line(i)
    g = try_mnemonic(i)
    if g is None:
        return hword_line(i)
    if i.mnem.split()[0] in MIPS3_OPS:
        return ("    .set mips3\n%s\n    .set mips32r2" % g)
    return g


def license_lines():
    """Exact GPL-2.0 header text from hal/HalHWImg8723B_FW.c (tools/ copy),
    normalized to LF (the original uses CRLF)."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "realtek_license.hdr"),
                  encoding="utf-8", errors="replace") as f:
            return [ln.rstrip("\r\n") for ln in f]
    except OSError:
        return []


def source(insns, fallback):
    L = license_lines()
    if L:
        L += [""]
    L += ["# MIPS16e firmware reassembled bit-for-bit (mips16_mnemonic.py)",
          "    .set noreorder", "    .set mips16", "    .section .text", ""]
    L += ["/*%04x*/   %s" % (i.off, emit_line(i, fallback)) for i in insns]
    L.append("")
    return "\n".join(L)


def assemble_bytes(asm_src):
    """Return (bytes|None, err). err is ('_DEMOTE_', set(off)) if instructions
    failed to assemble, otherwise a message string."""
    with tempfile.TemporaryDirectory() as td:
        s = td + "/t.S"
        open(s, "w").write(asm_src)
        line2off = {}
        for j, ln in enumerate(asm_src.split("\n"), 1):
            m = re.search(r"/\*([0-9a-f]{4})\*/", ln)
            if m:
                line2off[j] = int(m.group(1), 16)
        r = subprocess.run(AS + ["-o", td + "/t.o", s], capture_output=True)
        if r.returncode != 0:
            err = r.stderr.decode()
            bad = set()
            for lm in re.finditer(r":(\d+):", err):
                off = line2off.get(int(lm.group(1)))
                if off is not None:
                    bad.add(off)
            if bad:
                return None, ("_DEMOTE_", bad)
            return None, err
        r2 = subprocess.run(OBJCOPY + ["-O", "binary", "-j", ".text",
                                       td + "/t.o", td + "/t.bin"],
                            capture_output=True)
        if r2.returncode != 0:
            return None, r2.stderr.decode()
        return open(td + "/t.bin", "rb").read(), ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("listing")
    ap.add_argument("blob")
    ap.add_argument("-o", "--output", default="firmware_mnemonic.S")
    args = ap.parse_args()
    insns = parse_listing(args.listing)
    data = open(args.blob, "rb").read()

    fallback = set()
    stop = False
    for it in range(12):
        out, err = assemble_bytes(source(insns, fallback))
        if out is None:
            if isinstance(err, tuple) and err[0] == "_DEMOTE_":
                fallback |= err[1]
                print("iter %d: demoted %d (assembly error)"
                      % (it + 1, len(err[1])))
                continue
            sys.exit("assembly failed:\n" + err)
        if out == data:
            stop = True
            break

        diff = set()
        for o in range(min(len(out), len(data))):
            if out[o] != data[o]:
                for i in insns:
                    if i.off <= o < i.off + 2 * len(i.hexes):
                        diff.add(i.off)
                        break
        if not diff:
            sys.exit("sizes differ; giving up (len=%d vs %d)"
                     % (len(out), len(data)))
        fallback |= diff
        print("iter %d: demoted %d (byte mismatch)" % (it + 1, len(diff)))

    if not stop:
        sys.exit("did not converge")

    final = source(insns, fallback)
    open(args.output, "w").write(final)
    n = len(insns)
    n_hw = sum(1 for l in final.split("\n") if ".hword" in l)
    print("wrote %s: %d instructions -> %d as mnemonics, %d as .hword"
          % (args.output, n, n - n_hw, n_hw))


if __name__ == "__main__":
    main()
