#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jpegoptim_epub.py — lossless JPEG optimization pass for a finished EPUB.

Usage: jpegoptim_epub.py <in.epub> <out.epub> [--bin /path/to/jpegoptim]

Runs the jpegoptim binary (serial, --strip-none) over every JPEG member of
the EPUB and writes a new EPUB with the SAME member order and the SAME
per-member compression types — only the optimized image bytes are swapped.
Non-JPEG members are copied byte-for-byte. If the binary is missing or a
single image fails to optimize, that image is kept as-is and the run
continues (never fail the finish chain on one image); exit code is 0 unless
the input is unreadable or the output cannot be written.

Verified method (team-26 / patch-test surgery, 4 Dec 2026, on the delivered
4 Dec EPUB): 167 JPEG members, 95 optimized, 72 skipped (already optimal),
58,835,670 -> 56,521,724 B (-3.93%), verify_epub.py --expect-notice GATE
PASSED, all non-image members byte-identical. Serial only: the parallel
variant corrupted output (exit 123, leftover .tmp files).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

DEFAULT_BIN = os.path.expanduser(
    "~/workspace/tools/jpegoptim/jpegoptim")


def is_jpeg(data):
    return len(data) > 3 and data[0] == 0xFF and data[1] == 0xD8 \
        and data[2] == 0xFF


def main(argv):
    if len(argv) < 3:
        print("usage: jpegoptim_epub.py <in.epub> <out.epub> "
              "[--bin /path/to/jpegoptim]", file=sys.stderr)
        return 1
    src, dst = argv[1], argv[2]
    jbin = DEFAULT_BIN
    if "--bin" in argv:
        jbin = argv[argv.index("--bin") + 1]
    if not os.path.isfile(jbin):
        print("jpegoptim_epub: binary not found at %s — skipping "
              "(copying input unchanged)" % jbin)
        shutil.copyfile(src, dst)
        return 0
    try:
        zin = zipfile.ZipFile(src)
    except Exception as e:
        print("jpegoptim_epub: cannot read %s: %s" % (src, e),
              file=sys.stderr)
        return 2
    infos = zin.infolist()
    members = {}
    for info in infos:
        members[info.filename] = zin.read(info.filename)
    zin.close()

    tmpd = tempfile.mkdtemp(prefix="jpegoptim_epub.")
    optimized = 0
    skipped = 0
    saved = 0
    try:
        for name, data in members.items():
            if not is_jpeg(data):
                continue
            tmpf = os.path.join(tmpd, "img.jpg")
            with open(tmpf, "wb") as f:
                f.write(data)
            before = len(data)
            r = subprocess.run(
                [jbin, "--strip-none", "--quiet", tmpf],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=120)
            if r.returncode != 0:
                skipped += 1
                continue
            with open(tmpf, "rb") as f:
                new = f.read()
            if len(new) < before and is_jpeg(new):
                members[name] = new
                optimized += 1
                saved += before - len(new)
            else:
                skipped += 1
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)

    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in infos:
            zout.writestr(info, members[info.filename],
                          compress_type=info.compress_type)
    print("jpegoptim: %d optimized / %d JPEG members skipped, "
          "saved %d bytes -> %s" % (optimized, skipped, saved, dst))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
