#!/usr/bin/env python3
"""check_scope.py — code enforcement for scope A+B+C (D21).

The scope rules used to live only in cron prose, so the 1 Dec patch
transcribed 6 bank ads in full against the standing rule and nobody
noticed until the audit. This checker runs on the PATCHED epub
against the RAW epub and FAILS LOUD (exit 2) when the visual pass
transcribed a scope item as text:

  A: tender / notice / job circular / corrigendum as full text
  B: bank / corporate ad as full body copy (advertiser + main
     message only is the rule)
  C: puzzle grid (sudoku / crossword solution) as <pre> text

Usage:
    python3 check_scope.py <raw.epub> <patched.epub> [--allow FILE]
    --allow FILE: one headline per line to whitelist (exact match
    on the article <h1>); use only for a named, reviewed exception.

Method (heuristic, with thresholds chosen so real news does NOT
false-positive — verified on the 1 Dec Dhaka build, see below):
only files ADDED or CHANGED between raw and patched are scanned
(the feed's own text is out of scope). For each such article:
  A fails when >=2 distinct tender/notice keywords appear AND the
  text is >800 chars, OR a tender-ID pattern (দরপত্র নং / e-tender
  no. / EOI no.) appears. A news story *about* a tender is short
  and carries at most one of these markers.
  B fails when >=2 ad-CTA markers (hotline / যোগাযোগ / বিস্তারিত
  জানতে / website / phone number) appear AND the text is >600 chars.
  A short ad (advertiser + main message) passes.
  C fails when a <pre> block has >=5 lines that are mostly digits
  (a sudoku/crossword-solution grid). Clues stay text and pass.

Verified 1 Dec 2026 (Dhaka raw.epub vs raw_patched.epub):
positive control FAILS listing the transcribed scope items
(6 full bank ads + tender/notice items); raw-vs-raw negative
control PASSES. If a future pass trips this gate on a genuine news
item, whitelist that ONE headline with --allow and say so in the
delivery note — do not weaken the thresholds silently.
"""
import re
import sys
import zipfile

A_KEYWORDS = ["দরপত্র", "টেন্ডার", "e-tender", "ই-টেন্ডার", "e-GP",
              "নিয়োগ বিজ্ঞপ্তি", "দরপত্র বিজ্ঞপ্তি", "সংশোধনী",
              "corrigendum", "EOI", "নিলাম বিজ্ঞপ্তি", "দরপত্র আহ্বান"]
A_ID_RE = re.compile(r"(দরপত্র|টেন্ডার|EOI)\s*(নং|নম্বর|no\.?|নোটিশ)", re.I)
B_CTA = ["হটলাইন", "যোগাযোগ করুন", "বিস্তারিত জানতে", "www.", ".com",
         "হেল্পলাইন", "কল করুন"]
PHONE_RE = re.compile(r"(?:\+?880|০১[3-9])[0-9০-৯\s\-]{8,}")
PRE_RE = re.compile(r"<pre[^>]*>(.*?)</pre>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")
H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S | re.I)


def visible_text(xhtml):
    t = TAG_RE.sub(" ", xhtml)
    return re.sub(r"\s+", " ", t).strip()


def check_article(fname, text, pre_blocks):
    """Return list of (scope, reason) violations for one article."""
    bad = []
    if len(text) > 800:
        found = [k for k in A_KEYWORDS if k in text]
        if len(found) >= 2 or A_ID_RE.search(text):
            bad.append(("A", f"tender/notice/job text ({len(text)} chars; "
                             f"markers: {found[:4]})"))
    if len(text) > 600:
        cta = [c for c in B_CTA if c in text]
        if PHONE_RE.search(text):
            cta.append("phone")
        if len(cta) >= 2:
            bad.append(("B", f"full ad body copy ({len(text)} chars; "
                             f"CTA markers: {cta[:4]})"))
    for pre in pre_blocks:
        lines = [ln for ln in pre.splitlines() if ln.strip()]
        # Grid-like line: every whitespace-separated token is a single
        # character (a digit, a letter, or _). A sudoku row
        # ("৬ ৫ _ ৯ ৮ _ _ _ _") and a crossword-solution row qualify;
        # a data table does NOT — its rows carry multi-char tokens
        # ("মার্কিন", "ডলার", "১২৪.৭৫"). Verified on 1 Dec: the
        # মুদ্রা বিনিময় হার and bank-default tables pass, the sudoku
        # grid (9 rows) fails.
        grid_lines = 0
        for ln in lines:
            toks = ln.split()
            if len(toks) >= 5 and all(len(t) == 1 for t in toks):
                grid_lines += 1
        if grid_lines >= 5:
            bad.append(("C", f"puzzle grid as <pre> text "
                             f"({grid_lines} grid-like rows)"))
            break
    return bad


def main():
    args = sys.argv[1:]
    if len(args) < 2 or args[0].startswith("--"):
        print("usage: check_scope.py <raw.epub> <patched.epub> "
              "[--allow FILE]", file=sys.stderr)
        return 1
    raw_epub, patched_epub = args[0], args[1]
    allow = set()
    if "--allow" in args:
        with open(args[args.index("--allow") + 1],
                  encoding="utf-8") as f:
            allow = {ln.strip() for ln in f if ln.strip()}
    zr = zipfile.ZipFile(raw_epub)
    zp = zipfile.ZipFile(patched_epub)
    raw_names = set(zr.namelist())
    # Generated index files aggregate every headline, so they would
    # trip the keyword rules on their own — they are not articles.
    SKIP = {"nav.xhtml", "toc.ncx", "cover.xhtml", "scans.xhtml"}
    failures, warnings = [], []
    for name in sorted(zp.namelist()):
        if not name.endswith(".xhtml"):
            continue
        if name.split("/")[-1] in SKIP:
            continue
        data = zp.read(name).decode("utf-8", errors="ignore")
        if name in raw_names:
            old = zr.read(name).decode("utf-8", errors="ignore")
            if old == data:
                continue  # unchanged: feed text, out of scope
        # added or changed file: this is pass-transcribed (or fixed) text
        text = visible_text(data)
        if not text:
            continue
        h1 = H1_RE.search(data)
        headline = TAG_RE.sub("", h1.group(1)).strip() if h1 else name
        if headline in allow:
            warnings.append(f"ALLOWED (whitelisted): {name} :: {headline}")
            continue
        pres = PRE_RE.findall(data)
        for scope, reason in check_article(name, text, pres):
            failures.append(f"[{scope}] {name} :: {headline} — {reason}")
    for w in warnings:
        print("WARN:", w)
    if failures:
        print(f"SCOPE GATE FAILED: {len(failures)} violation(s) — "
              f"scope A+B+C says these stay pictures, not text:")
        for f in failures:
            print("  FAIL:", f)
        return 2
    print("SCOPE GATE PASSED: no tender/ad-full-text/puzzle-grid "
          "transcriptions in the patched EPUB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
