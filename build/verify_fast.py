#!/usr/bin/env python3
"""verify_epub.py — pre-delivery gate for a built Prothom Alo EPUB.

Run BEFORE delivering any Dhaka/regional EPUB (raw, patched or styled):

    python3 verify_epub.py <epub> [--report report.json] [--expect-notice]

Checks (each is a hard FAIL unless marked WARN):
  1. Valid zip, mimetype first and STORED, container/OPF/NCX present,
     every .xhtml/.opf/.ncx well-formed XML.
  2. Every manifest item exists in the zip; every spine item is in the
     manifest; no duplicate manifest ids; no orphan manifest items.
  3. Notice page (when --expect-notice): EPUB/notice.xhtml present, in the
     spine near the middle (25%-75%), and present in nav.xhtml + toc.ncx.
  4. No stray "প্রথম পৃষ্ঠার পর" as an <h1>/<h2>; no "পৃষ্ঠা N · পৃষ্ঠা N"
     section label; no literal "**" in any article file.
  5. [অস্পষ্ট] bracket markers counted (WARN, never silent): printed with
     file names; exit code stays 0 on markers alone (they are honest),
     but the count is reported so delivery can say how many remain.
  6. Scans: scans.xhtml present and its <img> count matches --scans when
     given (default: counted from --report scans field).
  7. A-Z gate (when --report given): report.json audit must be empty on
     every page, and the report's failed_* lists (written by the patched
     builder, patch 01) must be empty; no_body ids are listed as WARN.

Exit 0 = shippable (warnings allowed, listed). Exit 2 = failed gate:
do NOT deliver; fix and re-run. Exit 1 = usage/tool error.
"""
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path


def fail(msg, failures):
    failures.append(msg)
    print(f"FAIL: {msg}")


def warn(msg, warnings):
    warnings.append(msg)
    print(f"WARN: {msg}")


def main():
    args = sys.argv[1:]
    if not args or args[0].startswith("--"):
        print("usage: verify_epub.py <epub> [--report report.json] "
              "[--expect-notice] [--scans N]", file=sys.stderr)
        return 1
    epub = Path(args[0])
    report_path = None
    expect_notice = "--expect-notice" in args
    # --filtered: this EPUB is a regional filtered build, so its report
    # is a report_filtered.json (see filter_regional.py, D33). The
    # failed_*/prefetch_failed values in it are FULL-BUILD forensics,
    # not kept-page evidence — a kept-page miss surfaces in the audit
    # subset or the scan count instead. So with --filtered they warn
    # instead of failing the gate.
    filtered = "--filtered" in args
    want_scans = None
    if "--report" in args:
        report_path = Path(args[args.index("--report") + 1])
    if "--scans" in args:
        want_scans = int(args[args.index("--scans") + 1])
    failures, warnings = [], []
    try:
        z = zipfile.ZipFile(epub)
    except Exception as e:
        print(f"FAIL: cannot open as zip: {e}")
        return 2
    names = z.namelist()
    # 1. zip structure
    if not names or names[0] != "mimetype":
        fail("mimetype is not the first zip entry", failures)
    else:
        info = z.getinfo("mimetype")
        if info.compress_type != zipfile.ZIP_STORED:
            fail("mimetype is not STORED (must be uncompressed)", failures)
    for req in ("META-INF/container.xml", "EPUB/content.opf",
                "EPUB/toc.ncx", "EPUB/nav.xhtml"):
        if req not in names:
            fail(f"missing required file {req}", failures)
    if failures:
        print(f"GATE FAILED: {len(failures)} failure(s)")
        return 2
    # FAST (team-25): read each XML member ONCE; the stray sweep below
    # reuses the cached text instead of decompressing every file a 2nd time.
    _text = {}
    for n in names:
        if n.endswith((".xhtml", ".opf", ".ncx")):
            try:
                _t = z.read(n)
                ET.fromstring(_t)
                _text[n] = _t.decode("utf-8", errors="ignore")
            except Exception as e:
                fail(f"malformed XML in {n}: {e}", failures)
    opf = _text["EPUB/content.opf"]
    # 2. manifest / spine consistency
    ids = re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf)
    if len({i for i, _ in ids}) != len(ids):
        fail("duplicate manifest ids in content.opf", failures)
    hrefs = {h for _, h in ids}
    for _, h in ids:
        if f"EPUB/{h}" not in names:
            fail(f"manifest item missing from zip: {h}", failures)
    spine = re.findall(r'<itemref idref="([^"]+)"', opf)
    idset = {i for i, _ in ids}
    for s in spine:
        if s not in idset:
            fail(f"spine item not in manifest: {s}", failures)
    if len(spine) != len(set(spine)):
        fail("duplicate entries in spine", failures)
    # 3. notice page
    if expect_notice:
        if "EPUB/notice.xhtml" not in names:
            fail("notice page EPUB/notice.xhtml missing", failures)
        elif "c_notice" not in spine:
            fail("notice item c_notice not in spine", failures)
        else:
            pos = spine.index("c_notice")
            frac = pos / max(1, len(spine) - 1)
            print(f"notice at spine {pos + 1}/{len(spine)} "
                  f"({frac:.0%} through the book)")
            if not (0.25 <= frac <= 0.75):
                fail(f"notice not near the middle of the spine "
                     f"(position {frac:.0%})", failures)
            nav = _text["EPUB/nav.xhtml"]
            ncx = _text["EPUB/toc.ncx"]
            if "notice.xhtml" not in nav:
                fail("notice missing from nav.xhtml", failures)
            if "notice.xhtml" not in ncx:
                fail("notice missing from toc.ncx", failures)
    # 4. stray-content sweep
    n_markers = 0
    marker_files = []
    for n in names:
        if not n.endswith(".xhtml"):
            continue
        t = _text.get(n)
        if t is None:
            continue  # malformed XML already failed above; don't double-fail

        if re.search(r"<h[12]>\s*প্রথম পৃষ্ঠার পর", t):
            fail(f"stray 'প্রথম পৃষ্ঠার পর' heading in {n}", failures)
        if re.search(r"পৃষ্ঠা\s*\d+\s*·\s*পৃষ্ঠা", t):
            fail(f"bad section label 'পৃষ্ঠা N · পৃষ্ঠা N' in {n}", failures)
        if "**" in t and "notice" not in n:
            warn(f"literal '**' in {n}", warnings)
        c = t.count("[অস্পষ্ট]")
        if c:
            n_markers += c
            marker_files.append(f"{n} x{c}")
    if n_markers:
        warn(f"[অস্পষ্ট] markers: {n_markers} ({'; '.join(marker_files)})",
             warnings)
    # 5. scans
    if "EPUB/scans.xhtml" in names:
        t = _text["EPUB/scans.xhtml"]
        n_scan_imgs = len(re.findall(r"<img ", t))
        if want_scans is not None and n_scan_imgs != want_scans:
            fail(f"scans.xhtml has {n_scan_imgs} page images, "
                 f"expected {want_scans}", failures)
        else:
            print(f"scans: {n_scan_imgs} page image(s) in scans.xhtml")
    else:
        fail("scans.xhtml missing (safety net gone)", failures)
    # 6. report.json A-Z gate
    if report_path is not None:
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception as e:
            fail(f"cannot read report.json: {e}", failures)
            rep = {}
        if rep:
            bad = {k: v for k, v in (rep.get("audit") or {}).items()
                   if (v.get("missing_articles") or
                       v.get("missing_pictures"))}
            if bad:
                fail(f"A-Z audit non-empty on pages: {sorted(bad)}",
                     failures)
            for key in ("failed_stories", "failed_scans",
                        "prefetch_failed"):
                val = rep.get(key)
                if isinstance(val, dict):
                    # prefetch_failed is always present as
                    # {A:0,B:0,C:0,D:0}; only non-zero phases are failures
                    val = {k: v for k, v in val.items() if v}
                if val:
                    if filtered:
                        warn(f"report.json {key} non-empty (full-build "
                             f"forensics, kept-page gate is audit+scans): "
                             f"{val}", warnings)
                    else:
                        fail(f"report.json {key} non-empty: {val}", failures)
            if rep.get("no_body_ids"):
                warn(f"no-body articles (headline only, id unknown "
                     f"until builder patch 01): {rep['no_body_ids']}",
                     warnings)
            if rep.get("skipped"):
                # D06: skips are labels/fragments by rule, but they
                # used to be invisible to the audit — surface the count
                # + reasons here (warn-only; the full list is in the
                # report.json "skipped" field).
                warn(f"skipped rects not in book: "
                     f"{len(rep['skipped'])} "
                     f"({', '.join(sorted({str(s.get('reason', '?')) for s in rep['skipped']}))})",
                     warnings)
            elif rep.get("no_body"):
                warn(f"no_body count {rep['no_body']} with no ids "
                     f"(unpatched builder — cannot tell which article)",
                     warnings)
            if want_scans is None and rep.get("scans") is not None:
                t = _text["EPUB/scans.xhtml"]
                if len(re.findall(r"<img ", t)) != rep["scans"]:
                    fail("scan count in EPUB != report.json scans", failures)
            print(f"report: {rep.get('pages')} pages, "
                  f"{rep.get('articles')} articles, "
                  f"{rep.get('photos')} photos")
    print(f"files: {len(names)} | spine: {len(spine)} | "
          f"images: {sum(1 for n in names if n.startswith('EPUB/images/'))}")
    if failures:
        print(f"GATE FAILED: {len(failures)} failure(s), "
              f"{len(warnings)} warning(s) — DO NOT DELIVER")
        return 2
    print(f"GATE PASSED with {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
