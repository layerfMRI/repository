#!/usr/bin/env python3
"""Extract only the text protocol buffers of the last measurement in a Siemens twix (VD+) file.
Reads a few MB from the start of each measurement - no need to download/copy the whole file.
Usage: python3 -I analysis_00_peek_header.py <meas.dat> <out.txt>
"""
import struct
import sys

path, out = sys.argv[1:3]
with open(path, "rb") as f:
    _, count = struct.unpack("<II", f.read(8))
    ents = []
    for _ in range(count):
        e = f.read(152)
        mid, fid, off, length = struct.unpack("<IIQQ", e[:24])
        ents.append((mid, off, length, e[24 + 64:152].split(b"\0")[0].decode("latin1")))
    with open(out, "w", encoding="latin1") as o:
        for mid, off, length, prot in ents:
            o.write(f"# meas {mid}: {prot}  offset={off} length={length}\n")
        f.seek(ents[-1][1])
        hdr_len, nbuf = struct.unpack("<II", f.read(8))
        for _ in range(nbuf):
            name = b""
            while (c := f.read(1)) != b"\0":
                name += c
            (blen,) = struct.unpack("<I", f.read(4))
            o.write(f"\n########## BUFFER {name.decode()} ({blen} bytes) ##########\n")
            o.write(f.read(blen).decode("latin1").replace("\0", ""))
print("wrote", out)
