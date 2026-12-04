#!/usr/bin/env python3
"""merge_notes.py — scripted, deterministic merge for the v1 Prothom Alo fast pipeline.

Turns per-page reader notes (notes/pNN.json, schema v1) into a patched EPUB.
No agent judgement anywhere in this path: validation, the feed diff, the
surgery and the gates are all code, and every decision is logged.

    python3 merge_notes.py --work <workdir> --notes <notesdir> --out <raw_patched.epub>

  --work  : edition work dir — must contain raw.epub (and report.json).
  --notes : notes dir (default <work>/notes). All 17 files p01..p17.json
            must be present with status "complete".
  --out   : patched EPUB to write (default <work>/raw_patched.epub).
            Written atomically: OUT.tmp + os.replace, same pattern as
            patch_print.py (patch 06).

Steps:
  1. VALIDATE — all 17 notes present, schema v1, every item has id/kind/
     body; date/edition match report.json when present; every in-place-fix
     target exists in raw.epub. FAIL LOUD (exit 2) naming the missing
     page/field/item — never a partial merge.
  2. SCOPE — scope A/B/C enforced on the notes themselves (same keyword
     thresholds as ~/workspace/check_scope.py): a tender/notice/job/
     corrigendum full text, a full bank/corporate ad body, or a puzzle
     grid in the notes is REJECTED (exit 2), not transcribed. Items
     recorded in dropped_as_picture are never transcribed by design.
  3. DETERMINISTIC DIFF — for each candidate item, check whether the feed
     already carries it, against the RAW EPUB's article text for that
     same page (read straight from raw.epub, NOT from patch_work — on a
     re-run patch_work already contains the new files, and diffing against
     it would self-match and drop everything). Normalization: NFC, strip
     punctuation/symbols, collapse whitespace. Drop when:
       (a) the candidate headline's words are all contained in one
           article's headline (token-subset), or
       (b) the first 40 chars of the candidate's normalized body match
           the START of an article's normalized body (lead match).
     A first-40 match in the MIDDLE of an article body is NOT a drop: it
     is a sidebar/pull-quote excerpt whose words the feed quotes inside a
     longer article (verified on 2 Dec: p07 'নির্বাহী ম্যাজিস্ট্রেটের
     ক্ষমতা' — its whole body sits inside p07_03, but the human patch
     kept it as a standalone box and audit_diff.py requires it). Such
     excerpt matches are logged as excerpt_match and the item is KEPT.
     v1.2 adds a FUZZY lead match alongside the exact one (first 10
     NFC words, sliding-window token overlap >= 0.60; auto-drop only
     for items >= 100 words, shorter matches are flagged for review) —
     the exact 40-char rule fails on single-token diffs (591 vs 599)
     and let 5 API-covered continuations reach the readers on 4 Dec.
     Every drop decision and every near-miss (similarity 0.5-0.9) is
     logged to <work>/merge_audit.json.
  4. SURGERY — same format as patch_print.py (2 Dec ground truth):
     new pNN_xNN.xhtml files (prayer article first on its page, from the
     notes prayer block with PRINTED times), registered in content.opf
     manifest+spine, nav.xhtml and toc.ncx; in-place fixes applied to
     existing files; gallery removals; XML validation + stray sweep;
     atomic re-zip to --out. A record of the generated patch in the same
     ITEMS format is written to <work>/patch_generated.py.
  5. AUDIT + one-line summary on stdout:
       pages=17 items added=N items dropped by diff=M in-place fixes=F unclear spans=U

Exit codes: 0 = merged; 2 = validation / scope / surgery failure (message
names the page/field/item); 1 = usage error.

SEC is reused verbatim from patch_print.py (including the p05/p06 swap
quirk: file page 06 is printed p.6 'দেশ-ঢাকার চারপাশ', file page 07 is
printed p.6 'খবর', etc.). Deriving SEC generally from the API page list
is a noted swap point, not v1.

v1.1 changes (2 Dec 2026 retest):
  - FIX_FIELDS gains "body_replace" (exact-once body fragment replace).
  - Cross-page continuation check (diff_item_crosspage): a candidate whose
    headline words sit inside a feed headline on ANOTHER page AND whose
    body lead appears in that article's body is dropped as a continuation
    dupe (v1 kept 8 such dupes).
  - --decisions-only: stop after the diff, write merge_audit.json, no
    surgery — the coordinator reviews near_misses first (fix 6).
  - --review FILE: {"drops": {item_id: reason}} applies reviewed drops.

v1.2 changes (4 Dec 2026 shadow test, team 06):
  - Fuzzy lead dedupe (FUZZY_LEAD_N=10, FUZZY_DROP_T=0.60,
    FUZZY_MIN_WORDS=100): NFC word-overlap on the first ~10 words,
    sliding-window over the article body (start-anchored same-page,
    anywhere cross-page with headline containment). Long-form matches
    auto-drop; short matches are flagged (fuzzy_flag) for review.
    Shadow-tested on saved 4 Dec notes: drops p04_04/05/06 + p07_07
    (3,170 w) and flags p07_08/p08_02/p11_04 (151 w); no other
    decision changes vs the v1.1 audit.
"""
import argparse
import difflib
import html
import json
import os
import re
import shutil
import sys
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

SEC = {
 "01": "পৃষ্ঠা ১ · প্রথম পাতা", "02": "পৃষ্ঠা ২ · খবর", "03": "পৃষ্ঠা ৩ · খবর",
 "04": "পৃষ্ঠা ৪ · খবর", "05": "পৃষ্ঠা ৫ · অভিমত – বিশ্লেষণ",
 "06": "পৃষ্ঠা ৬ · দেশ-ঢাকার চারপাশ", "07": "পৃষ্ঠা ৪ · খবর",
 "08": "পৃষ্ঠা ৬ · খবর", "09": "পৃষ্ঠা ৭ · রাজধানী",
 "10": "পৃষ্ঠা ৮ · অর্থ-বাণিজ্য", "11": "পৃষ্ঠা ৯ · অর্থ-বাণিজ্য",
 "12": "পৃষ্ঠা ১০ · মতামত", "13": "পৃষ্ঠা ১১ · পড়াশোনা",
 "14": "পৃষ্ঠা ১২ · আন্তর্জাতিক", "15": "পৃষ্ঠা ১৩ · বিজ্ঞাপন",
 "16": "পৃষ্ঠা ১৪ · অন্য আলো", "17": "পৃষ্ঠা ১৫ · অন্য আলো",
 "18": "পৃষ্ঠা ১৬ · চাকরি বাকরি", "19": "পৃষ্ঠা ১৭ · চাকরি বাকরি",
 "20": "পৃষ্ঠা ১৮ · বিনোদন", "21": "পৃষ্ঠা ১৯ · খেলা",
 "22": "পৃষ্ঠা ২০ · শেষ পাতা",
}

ALLOWED_KINDS = {"comic", "clues", "brief", "weather", "prayer", "caption",
                 "supplement", "box", "other"}
# Kinds that must never be transcribed as items (scope A/B). They are not
# in the v1 enum at all; this is a defence-in-depth check if a future
# worker writes one anyway.
SCOPE_FORBIDDEN_KINDS = {"tender", "notice", "job", "corrigendum", "ad"}
FIX_FIELDS = {"headline", "kicker", "body_append", "caption_append",
              "remove_paragraph", "remove_gallery_images", "body_replace"}
PRAYER_SOURCE_LINE = "সূত্র: ইসলামিক ফাউন্ডেশন"
PRAYER_LINES = [("ফজর", "fajr"), ("জোহর", "johr"), ("আসর", "asr"),
                ("মাগরিব", "magrib"), ("এশা", "esha"), ("কাল ফজর", "next_fajr")]

# --- scope A/B/C data: same keywords + thresholds as check_scope.py ---
A_KEYWORDS = ["দরপত্র", "টেন্ডার", "e-tender", "ই-টেন্ডার", "e-GP",
              "নিয়োগ বিজ্ঞপ্তি", "দরপত্র বিজ্ঞপ্তি", "সংশোধনী",
              "corrigendum", "EOI", "নিলাম বিজ্ঞপ্তি", "দরপত্র আহ্বান"]
A_ID_RE = re.compile(r"(দরপত্র|টেন্ডার|EOI)\s*(নং|নম্বর|no\.?|নোটিশ)", re.I)
B_CTA = ["হটলাইন", "যোগাযোগ করুন", "বিস্তারিত জানতে", "www.", ".com",
         "হেল্পলাইন", "কল করুন"]
PHONE_RE = re.compile(r"(?:\+?880|০১[3-9])[0-9০-৯\s\-]{8,}")

TAG_RE = re.compile(r"<[^>]+>")
H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S | re.I)
ARTICLE_RE = re.compile(r"^EPUB/p(\d\d)_\d+\.xhtml$")


class MergeError(Exception):
    """Validation / scope / surgery failure — exit 2, message names the cause."""


def log(msg):
    print(msg, file=sys.stderr)


def esc(s):
    return html.escape(s, quote=False)


def P(t):
    return "<p>%s</p>" % esc(t)


def H2(t):
    return "<h2>%s</h2>" % esc(t)


def PRE(t):
    return "<pre>%s</pre>" % esc(t)


def normalize(s):
    """NFC, strip punctuation + symbols, collapse whitespace (diff matching)."""
    s = unicodedata.normalize("NFC", s or "")
    s = "".join(ch for ch in s
                if not unicodedata.category(ch).startswith(("P", "S")))
    return re.sub(r"\s+", " ", s).strip()


def strip_block_prefix(block):
    """'H2::text' -> ('h2', 'text'); 'PRE::text' -> ('pre', 'text'); else ('p', block)."""
    if block.startswith("H2::"):
        return "h2", block[4:]
    if block.startswith("PRE::"):
        return "pre", block[5:]
    return "p", block


def block_html(block):
    kind, text = strip_block_prefix(block)
    if kind == "h2":
        return H2(text)
    if kind == "pre":
        return PRE(text)
    return P(text)


def plain_body_text(blocks):
    """Body blocks as plain text (prefixes stripped), for diff matching."""
    return " ".join(strip_block_prefix(b)[1].strip() for b in blocks).strip()


# --- fuzzy lead dedupe (v1.2, shadow-tested on 4 Dec 2026 data) -----------
# The exact 40-char lead match fails on single-token diffs (591 vs 599,
# আটঘরিয়া vs আটঘোরি, কপোতাক্ষ vs বনপাড়া), so API-covered continuations
# reached the readers. The fuzzy rule compares the candidate's FIRST 10
# words (NFC-normalised tokens) against the article body with a sliding
# 10-token window: score = |set(lead) & set(window)| / |set(lead)|.
# Shadow run on the saved 4 Dec notes (85 candidates): proven missed
# dupes score 0.60-0.90 (p04_04 0.60, p04_06 0.70, p04_05/p07_07 0.90);
# the next headline-contained item below them scores 0.30, so the drop
# threshold 0.60 has a 0.30 margin on the drop side. A fuzzy match is
# trusted to AUTO-DROP only for long-form items (>= 100 words): a short
# box/brief can share an obituary-style lead formula yet differ on
# load-bearing facts (4 Dec p07_08: same lead as p04_04 bar the village
# name কাশিগঞ্জ/ধলাইমান and the date ২৬/২৯ নভেম্বর) — those are FLAGGED
# for human review instead of dropped. The exact 40-char checks are
# RETAINED as a fallback (a verbatim match always scores ~1.0 fuzzy, so
# they are subsumed; keeping them means no previously-caught dupe can
# ever regress on a future edition).
FUZZY_LEAD_N = 10       # first N words of the candidate body ("lead")
FUZZY_DROP_T = 0.60     # min windowed token overlap to auto-drop
FUZZY_MIN_WORDS = 100   # fuzzy auto-drop applies to long-form items only


def candidate_words(item):
    """Headline + body words (same count as the team-06 acceptance test)."""
    return len(str(item["headline"]).split()) + \
        len(plain_body_text(item["body"]).split())


def lead_overlap(lead_toks, body_toks, n=FUZZY_LEAD_N):
    """Max over sliding n-token windows of the lead-token overlap ratio."""
    lead_set = set(lead_toks[:n])
    if not lead_set:
        return 0.0
    if len(body_toks) < n:
        return len(lead_set & set(body_toks)) / len(lead_set)
    best = 0.0
    for i in range(len(body_toks) - n + 1):
        ov = len(lead_set & set(body_toks[i:i + n])) / len(lead_set)
        if ov > best:
            best = ov
            if best >= 1.0:
                break
    return best


def start_overlap(lead_toks, body_toks, n=FUZZY_LEAD_N):
    """Lead tokens vs the FIRST n tokens of the article body (start-anchored)."""
    lead_set = set(lead_toks[:n])
    if not lead_set:
        return 0.0
    return len(lead_set & set(body_toks[:n])) / len(lead_set)


def xhtml_file(page, title, kicker, reporter, blocks):
    h = ["<?xml version='1.0' encoding='utf-8'?>",
         '<!DOCTYPE html>',
         '<html xmlns="http://www.w3.org/1999/xhtml" lang="bn">',
         "<head><meta charset='utf-8'/><title>%s</title></head>" % esc(title),
         "<body>",
         '<p class="section">%s</p>' % esc(SEC[page]),
         "<h1>%s</h1>" % esc(title)]
    if kicker:
        h.append('<p class="kicker">%s</p>' % esc(kicker))
    if reporter:
        h.append('<p class="reporter">%s</p>' % esc(reporter))
    h.extend(blocks)
    h.append("</body></html>")
    return unicodedata.normalize("NFC", "\n".join(h) + "\n")


# ---------------------------------------------------------------- validation

def _nfc_deep(obj):
    """Recursively NFC-normalize every string in a loaded notes file.

    Bengali text arrives in mixed normalization: the feed's own h1 for
    p02_01 writes 'আবহাওয়া' with য + nukta instead of precomposed য়,
    so the notes 'from' string for a headline fix is non-NFC while the
    patch_work files are NFC-normalized on read. Without this, an exact
    str.count() label lookup silently misses (the 2 Dec self-test caught
    exactly this: nav/toc kept the truncated headline). Normalizing on
    ingest — the single choke point — makes every later exact match work,
    whatever normalization a worker wrote.
    """
    if isinstance(obj, str):
        return unicodedata.normalize("NFC", obj)
    if isinstance(obj, list):
        return [_nfc_deep(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _nfc_deep(v) for k, v in obj.items()}
    return obj


def load_and_validate_notes(notes_dir, npages, report):
    """Return (notes_by_page, warnings). Raises MergeError naming page/field."""
    notes, warnings = {}, []
    for n in range(1, npages + 1):
        pnn = "%02d" % n
        path = os.path.join(notes_dir, "p%s.json" % pnn)
        if not os.path.isfile(path):
            raise MergeError("missing notes file for page %s: %s "
                             "(status: not started — refusing partial merge)"
                             % (pnn, path))
        try:
            with open(path, encoding="utf-8") as f:
                note = _nfc_deep(json.load(f))
        except (OSError, ValueError) as e:
            raise MergeError("page %s: notes file is not valid JSON: %s" % (pnn, e))
        if not isinstance(note, dict):
            raise MergeError("page %s: notes must be a JSON object" % pnn)
        if note.get("schema") != 1:
            raise MergeError("page %s: schema must be 1, got %r"
                             % (pnn, note.get("schema")))
        if note.get("status") != "complete":
            raise MergeError("page %s: status is %r, not 'complete' "
                             "(refusing partial merge)" % (pnn, note.get("status")))
        if "page" in note and int(note["page"]) != n:
            raise MergeError("page %s: 'page' field is %r (does not match filename)"
                             % (pnn, note.get("page")))
        if report is not None:
            if note.get("date") != report.get("date"):
                raise MergeError("page %s: date %r does not match report.json "
                                 "date %r" % (pnn, note.get("date"), report.get("date")))
            if "edition" in note and report.get("edition") is not None \
                    and int(note["edition"]) != int(report["edition"]):
                raise MergeError("page %s: edition %r does not match report.json "
                                 "edition %r" % (pnn, note.get("edition"),
                                                 report.get("edition")))
        for opt in ("worker", "started_at", "finished_at"):
            if not note.get(opt):
                warnings.append("page %s: optional field %r missing" % (pnn, opt))
        items = note.get("items")
        if not isinstance(items, list):
            raise MergeError("page %s: 'items' must be a list" % pnn)
        for i, it in enumerate(items):
            where = "page %s items[%d]" % (pnn, i)
            if not isinstance(it, dict):
                raise MergeError("%s: item must be an object" % where)
            for field in ("id", "kind", "body"):
                if field not in it:
                    raise MergeError("%s: missing field %r" % (where, field))
            if not re.match(r"^p\d\d_\d\d$", str(it["id"])):
                raise MergeError("%s: bad id %r (want pNN_SS)" % (where, it["id"]))
            if str(it["id"])[:3] != "p%s" % pnn:
                raise MergeError("%s: id %r does not belong to page %s"
                                 % (where, it["id"], pnn))
            if it["kind"] in SCOPE_FORBIDDEN_KINDS:
                raise MergeError("%s: kind %r is scope A/B — never transcribed "
                                 "(record it in dropped_as_picture instead)"
                                 % (where, it["kind"]))
            if it["kind"] not in ALLOWED_KINDS:
                raise MergeError("%s: unknown kind %r (want one of %s)"
                                 % (where, it["kind"], sorted(ALLOWED_KINDS)))
            if not isinstance(it["headline"], str) or not it["headline"].strip():
                raise MergeError("%s: headline must be a non-empty string" % where)
            if not isinstance(it["body"], list) or not it["body"] \
                    or any(not isinstance(b, str) or not b.strip() for b in it["body"]):
                raise MergeError("%s: body must be a non-empty list of "
                                 "non-empty strings" % where)
            for u in it.get("unclear", []) or []:
                if not isinstance(u, dict) or not u.get("span") or not u.get("note"):
                    raise MergeError("%s: unclear entries need 'span' and 'note'"
                                     % where)
        for j, fx in enumerate(note.get("in_place_fixes", []) or []):
            where = "page %s in_place_fixes[%d]" % (pnn, j)
            if not isinstance(fx, dict):
                raise MergeError("%s: fix must be an object" % where)
            for field in ("target", "field"):
                if field not in fx:
                    raise MergeError("%s: missing field %r" % (where, field))
            if fx["field"] not in FIX_FIELDS:
                raise MergeError("%s: unknown field %r" % (where, fx["field"]))
            if fx["field"] in ("headline", "kicker") and not fx.get("to"):
                raise MergeError("%s: field %r needs non-empty 'to'"
                                 % (where, fx["field"]))
            if fx["field"] in ("body_append", "caption_append") \
                    and not fx.get("to") and not fx.get("blocks"):
                raise MergeError("%s: field %r needs 'to' or 'blocks'"
                                 % (where, fx["field"]))
            if fx["field"] == "remove_paragraph" and not fx.get("from"):
                raise MergeError("%s: remove_paragraph needs 'from'" % where)
            if fx["field"] == "remove_gallery_images" and not fx.get("from"):
                raise MergeError("%s: remove_gallery_images needs 'from' "
                                 "(comma-separated image filenames)" % where)
            if fx["field"] == "body_replace" \
                    and (not fx.get("from") or not fx.get("to")):
                raise MergeError("%s: body_replace needs 'from' and 'to' "
                                 "(exact body fragment -> replacement)" % where)
        prayer = note.get("prayer")
        if prayer is not None:
            if not isinstance(prayer, dict):
                raise MergeError("page %s: 'prayer' must be an object" % pnn)
            for k in ("fajr", "johr", "asr", "magrib", "esha", "next_fajr"):
                if not prayer.get(k):
                    raise MergeError("page %s: prayer missing %r" % (pnn, k))
        for d in note.get("dropped_as_picture", []) or []:
            if not isinstance(d, dict) or not d.get("id") or not d.get("kind") \
                    or not d.get("headline") or not d.get("reason"):
                raise MergeError("page %s: dropped_as_picture entries need "
                                 "id/kind/headline/reason" % pnn)
        notes[n] = note
    seen_ids = {}
    for n, note in notes.items():
        for it in note["items"]:
            if it["id"] in seen_ids:
                raise MergeError("duplicate item id %r (pages %s and %s)"
                                 % (it["id"], seen_ids[it["id"]], "%02d" % n))
            seen_ids[it["id"]] = "%02d" % n
    prayers = [n for n, note in notes.items() if note.get("prayer")]
    if len(prayers) > 1:
        raise MergeError("prayer block on more than one page: %s "
                         "(at most one page carries the prayer box)"
                         % ["%02d" % n for n in prayers])
    return notes, warnings


def check_fix_targets(notes, raw_names):
    """Every in-place-fix target (and gallery image) must exist in raw.epub."""
    for n in sorted(notes):
        for fx in notes[n].get("in_place_fixes", []) or []:
            target = str(fx["target"])
            fname = target if target.endswith(".xhtml") else target + ".xhtml"
            if "EPUB/" + fname not in raw_names:
                raise MergeError("page %02d: in-place fix target %r does not "
                                 "exist in raw.epub" % (n, target))
            if fx["field"] == "remove_gallery_images":
                for img in str(fx["from"]).split(","):
                    img = img.strip()
                    if not img:
                        continue
                    if "EPUB/images/" + img not in raw_names:
                        raise MergeError("page %02d: gallery image %r does not "
                                         "exist in raw.epub" % (n, img))


def scope_check_item(item):
    """Scope A/B/C on one candidate item. Returns [(scope, reason)] or []."""
    text = (item["headline"] + " " + plain_body_text(item["body"]))
    pre_blocks = [strip_block_prefix(b)[1] for b in item["body"]
                  if strip_block_prefix(b)[0] == "pre"]
    bad = []
    if len(text) > 800:
        found = [k for k in A_KEYWORDS if k in text]
        if len(found) >= 2 or A_ID_RE.search(text):
            bad.append(("A", "tender/notice/job text (%d chars; markers: %s)"
                        % (len(text), found[:4])))
    if len(text) > 600:
        cta = [c for c in B_CTA if c in text]
        if PHONE_RE.search(text):
            cta.append("phone")
        if len(cta) >= 2:
            bad.append(("B", "full ad body copy (%d chars; CTA markers: %s)"
                        % (len(text), cta[:4])))
    for pre in pre_blocks:
        lines = [ln for ln in pre.splitlines() if ln.strip()]
        grid_lines = 0
        for ln in lines:
            toks = ln.split()
            if len(toks) >= 5 and all(len(t) == 1 for t in toks):
                grid_lines += 1
        if grid_lines >= 5:
            bad.append(("C", "puzzle grid as <pre> text (%d grid-like rows)"
                        % grid_lines))
            break
    return bad


# ------------------------------------------------------------------- the diff

def load_corpus(zf):
    """{file_page: [(fname, h1_norm, body_norm, h1_raw)]} from raw.epub.

    Body = the article's own paragraphs (<p> except section/kicker/
    reporter/caption) + subheads, in order. The section label, headline,
    kicker and byline are NOT part of the body: a candidate's lead must
    match the start of the article's body paragraphs, not the masthead.
    Gallery files (_ph) are not articles and are excluded.
    """
    corpus = {}
    for name in zf.namelist():
        m = ARTICLE_RE.match(name)
        if not m:
            continue
        t = zf.read(name).decode("utf-8", errors="ignore")
        h1m = H1_RE.search(t)
        h1 = TAG_RE.sub(" ", h1m.group(1)).strip() if h1m else ""
        parts = []
        for pm in re.finditer(r"<(p|h2)([^>]*)>(.*?)</\1>", t, re.S | re.I):
            tag, attrs, inner = pm.group(1), pm.group(2), pm.group(3)
            if tag == "p" and re.search(
                    r'class="(section|kicker|reporter|caption)"', attrs):
                continue
            parts.append(TAG_RE.sub(" ", inner).strip())
        body = re.sub(r"\s+", " ", " ".join(p for p in parts if p)).strip()
        corpus.setdefault(m.group(1), []).append(
            (name, normalize(h1), normalize(body), h1))
    return corpus


def diff_item(page, item, articles):
    """Decide kept/dropped for one candidate. Returns an audit dict."""
    headline = item["headline"]
    nh = normalize(headline)
    ntoks = set(nh.split())
    nb = normalize(plain_body_text(item["body"]))
    first40 = nb[:40]
    lead_toks = nb.split()[:FUZZY_LEAD_N]
    nwords = candidate_words(item)
    fuzzy_flag = None  # (score, fname, ah_raw): start-overlap >= T, too short to drop
    best_sim, best_art = 0.0, None
    decision = {"id": item["id"], "page": page, "headline": headline,
                "kind": item["kind"], "decision": "kept", "reason": "",
                "matched_article": None, "matched_headline": None,
                "similarity": 0.0, "excerpt_match": False}
    for fname, ah, ab, ah_raw in articles:
        if ntoks and ntoks <= set(ah.split()):
            decision.update(decision="dropped",
                            reason="headline words contained in article headline",
                            matched_article=fname, matched_headline=ah_raw)
            return decision
        if len(first40) >= 40 and ab.startswith(first40):
            decision.update(decision="dropped",
                            reason="body first 40 chars match the start of "
                                   "an article body (lead match)",
                            matched_article=fname, matched_headline=ah_raw)
            return decision
        # v1.2 fuzzy lead: start-anchored token overlap (exact rule above kept
        # as fallback). Long-form only for auto-drop; short items are flagged.
        so = start_overlap(lead_toks, ab.split())
        if so >= FUZZY_DROP_T:
            if nwords >= FUZZY_MIN_WORDS:
                decision.update(decision="dropped",
                                reason="fuzzy lead: first-%d-word overlap %.2f "
                                       "with the start of article body %s "
                                       "(continuation dupe)"
                                       % (FUZZY_LEAD_N, so, fname),
                                matched_article=fname, matched_headline=ah_raw)
                decision["fuzzy_lead"] = round(so, 3)
                return decision
            if fuzzy_flag is None or so > fuzzy_flag[0]:
                fuzzy_flag = (so, fname, ah_raw)
        if len(first40) >= 40 and first40 in ab:
            decision["excerpt_match"] = True
            decision["matched_article"] = fname
            decision["matched_headline"] = ah_raw
        r = max(difflib.SequenceMatcher(None, nh, ah).ratio(),
                difflib.SequenceMatcher(None, nb[:200], ab[:200]).ratio())
        if r > best_sim:
            best_sim, best_art = r, fname
    decision["similarity"] = round(best_sim, 3)
    if decision["excerpt_match"]:
        decision["reason"] = ("kept: body excerpt appears mid-article in %s "
                              "(sidebar/quote box, not the article itself — "
                              "lead does not match)" % decision["matched_article"])
    elif best_sim >= 0.5:
        decision["reason"] = "kept: near-miss only (best similarity %.2f, %s)" \
                             % (best_sim, best_art)
    else:
        decision["reason"] = "kept: no feed article carries it"
    if fuzzy_flag is not None:
        # v1.2: fuzzy lead matched an article start, but the item is too
        # short to auto-drop — flag for human review, keep the item.
        decision["fuzzy_flag"] = True
        decision["fuzzy_lead"] = round(fuzzy_flag[0], 3)
        decision["matched_article"] = fuzzy_flag[1]
        decision["matched_headline"] = fuzzy_flag[2]
        decision["reason"] = ("kept: fuzzy lead near-miss (first-%d-word "
                              "overlap %.2f with the start of %s; %d words — "
                              "too short to auto-drop, needs human review)"
                              % (FUZZY_LEAD_N, fuzzy_flag[0],
                                 fuzzy_flag[1], nwords))
    return decision


def diff_item_crosspage(page, item, corpus):
    """v1.1 — cross-page continuation check. A candidate is a continuation
    dupe when TWO signals agree on ANOTHER page: (a) its headline words are
    all contained in one article headline on that page, AND (b) its body
    lead appears inside that same article's body. Either signal alone is too
    weak cross-page (a short headline can coincide; a quoted sentence can
    reappear) — both together mean the feed already carries this text as
    part of a longer article (v1 kept 8 such dupes: p04 x5, p02 x2, p07 x1,
    all 'প্রথম পৃষ্ঠার পর' continuations of p01 stories). Returns a
    decision dict or None (no cross-page match).

    v1.2 — signal (b) is fuzzy as well as exact: the lead is the first 10
    NFC-normalised words and the score is the best sliding-window token
    overlap against the article body (threshold 0.60, shadow-tested on
    4 Dec). A fuzzy match auto-drops only long-form items (>= 100 words);
    a short item that matches is FLAGGED (decision kept, fuzzy_flag True)
    for human review instead. The scan checks every article: a drop
    anywhere beats a flag anywhere. Exact lead-substring matches still
    drop at any length (unchanged v1.1 behaviour)."""
    headline = item["headline"]
    nh = normalize(headline)
    ntoks = set(nh.split())
    nb = normalize(plain_body_text(item["body"]))
    lead = nb[:40] if len(nb) >= 40 else nb
    lead_toks = nb.split()[:FUZZY_LEAD_N]
    nwords = candidate_words(item)
    flag = None  # (score, fname, ah_raw, other_page): fuzzy match, too short to drop
    for other_page in sorted(corpus):
        if other_page == page:
            continue
        for fname, ah, ab, ah_raw in corpus[other_page]:
            if not (ntoks and ntoks <= set(ah.split())):
                continue
            if lead and lead in ab:
                return {"id": item["id"], "page": page, "headline": headline,
                        "kind": item["kind"], "decision": "dropped",
                        "reason": ("cross-page: headline words contained in "
                                   "feed headline %s on p%s AND body lead "
                                   "appears in that article's body "
                                   "(continuation dupe)" % (fname, other_page)),
                        "matched_article": fname, "matched_headline": ah_raw,
                        "similarity": 0.0, "excerpt_match": False,
                        "cross_page": True}
            ov = lead_overlap(lead_toks, ab.split())
            if ov >= FUZZY_DROP_T:
                if nwords >= FUZZY_MIN_WORDS:
                    return {"id": item["id"], "page": page,
                            "headline": headline,
                            "kind": item["kind"], "decision": "dropped",
                            "reason": ("cross-page fuzzy: headline words "
                                       "contained in feed headline %s on p%s "
                                       "AND first-%d-word lead overlap %.2f "
                                       "with that article's body "
                                       "(continuation dupe)"
                                       % (fname, other_page, FUZZY_LEAD_N, ov)),
                            "matched_article": fname,
                            "matched_headline": ah_raw,
                            "similarity": 0.0, "excerpt_match": False,
                            "cross_page": True, "fuzzy_lead": round(ov, 3)}
                if flag is None or ov > flag[0]:
                    flag = (ov, fname, ah_raw, other_page)
    if flag is not None:
        ov, fname, ah_raw, other_page = flag
        return {"id": item["id"], "page": page, "headline": headline,
                "kind": item["kind"], "decision": "kept",
                "reason": ("kept: cross-page fuzzy near-miss — headline "
                           "words contained in feed headline %s on p%s AND "
                           "first-%d-word lead overlap %.2f with that "
                           "article's body; %d words — too short to "
                           "auto-drop, needs human review"
                           % (fname, other_page, FUZZY_LEAD_N, ov, nwords)),
                "matched_article": fname, "matched_headline": ah_raw,
                "similarity": 0.0, "excerpt_match": False,
                "cross_page": True, "fuzzy_flag": True,
                "fuzzy_lead": round(ov, 3)}
    return None
    return None


# ------------------------------------------------------------------ the patch

def build_patch_generated(work, kept_items, prayer_page, prayer, fixes):
    """Record of the applied patch in patch_print.py's ITEMS format."""
    lines = []
    lines.append("# Generated by merge_notes.py — record of the patch applied to")
    lines.append("# raw.epub in this work dir. Data format matches patch_print.py")
    lines.append("# (SEC + ITEMS with P()/H2()/PRE() blocks + IN_PLACE_FIXES).")
    lines.append("# This file is an audit record; the surgery was performed by")
    lines.append("# merge_notes.py itself, not by running this file.")
    lines.append("import html")
    lines.append("")
    lines.append("def esc(s): return html.escape(s, quote=False)")
    lines.append("def P(t): return \"<p>%s</p>\" % esc(t)")
    lines.append("def H2(t): return \"<h2>%s</h2>\" % esc(t)")
    lines.append("def PRE(t): return \"<pre>%s</pre>\" % esc(t)")
    lines.append("")
    lines.append("SEC = %r" % (SEC,))
    lines.append("")
    lines.append("ITEMS = []")
    by_page = {}
    for page, title, kicker, reporter, blocks in kept_items:
        by_page.setdefault(page, []).append((title, kicker, reporter, blocks))
    for page in sorted(by_page):
        lines.append("")
        lines.append("# ---------------- p%s ----------------" % page)
        lines.append("ITEMS += [")
        for title, kicker, reporter, blocks in by_page[page]:
            lines.append(" (%r, %r, %r, %r, [" % (page, title, kicker, reporter))
            for b in blocks:
                kind, text = strip_block_prefix(b)
                fn = {"p": "P", "h2": "H2", "pre": "PRE"}[kind]
                lines.append("   %s(%r)," % (fn, text))
            lines.append(" ]),")
        lines.append("]")
    lines.append("")
    lines.append("IN_PLACE_FIXES = %r" % (fixes,))
    if prayer_page:
        lines.append("PRAYER_PAGE = %r  # printed times from the notes prayer block"
                     % prayer_page)
    return "\n".join(lines) + "\n"


def run_merge(work, notes_dir, out_path, npages, decisions_only=False,
              review_path=None):
    raw_epub = os.path.join(work, "raw.epub")
    if not os.path.isfile(raw_epub):
        raise MergeError("raw.epub not found in work dir: %s" % raw_epub)
    report = None
    report_path = os.path.join(work, "report.json")
    if os.path.isfile(report_path):
        try:
            with open(report_path, encoding="utf-8") as f:
                # NFC at ingest (same choke point as the notes files):
                # report.json's date/edition strings are compared against
                # the NFC-normalized notes, so a non-NFC report must not
                # make the comparison silently mismatch.
                report = _nfc_deep(json.load(f))
        except (OSError, ValueError) as e:
            raise MergeError("cannot read report.json: %s" % e)
    log("merge: validating %d notes files in %s" % (npages, notes_dir))
    notes, warnings = load_and_validate_notes(notes_dir, npages, report)
    with zipfile.ZipFile(raw_epub) as zf:
        raw_names = set(zf.namelist())
        corpus = load_corpus(zf)
    check_fix_targets(notes, raw_names)

    # ---- scope gate on the notes themselves (before any diff/surgery) ----
    for n in sorted(notes):
        for it in notes[n]["items"]:
            bad = scope_check_item(it)
            if bad:
                raise MergeError(
                    "page %02d item %s (%s): SCOPE REJECTED — %s. "
                    "Scope A/B/C says this stays a picture, not text; "
                    "record it in dropped_as_picture instead."
                    % (n, it["id"], it["headline"],
                       "; ".join("[%s] %s" % b for b in bad)))

    # ---- deterministic diff (prayer article is authoritative print: not diffed) ----
    # v1.1: --review FILE applies the coordinator's fix-pass decisions
    # (item id -> reason) BEFORE the diff runs; a reviewed drop overrides.
    review_drops = {}
    if review_path:
        try:
            with open(review_path, encoding="utf-8") as f:
                # NFC at ingest: review reasons are Bengali free text that
                # flows into merge_audit.json decisions verbatim.
                review_drops = _nfc_deep(json.load(f)).get("drops", {}) or {}
        except (OSError, ValueError) as e:
            raise MergeError("cannot read review file %s: %s"
                             % (review_path, e))
        log("merge: fix-pass review loaded: %d reviewed drop(s)"
            % len(review_drops))
    decisions, near_misses = [], []
    kept_by_page = {}
    total_candidates = 0
    for n in sorted(notes):
        pnn = "%02d" % n
        kept = []
        for it in notes[n]["items"]:
            total_candidates += 1
            if it["id"] in review_drops:
                d = {"id": it["id"], "page": pnn, "headline": it["headline"],
                     "kind": it["kind"], "decision": "dropped",
                     "reason": "fix-pass review: %s" % review_drops[it["id"]],
                     "matched_article": None, "matched_headline": None,
                     "similarity": 0.0, "excerpt_match": False}
                decisions.append(d)
                log("merge: DROP %s (%s) — %s"
                    % (it["id"], it["headline"], d["reason"]))
                continue
            d = diff_item(pnn, it, corpus.get(pnn, []))
            if d["decision"] == "kept":
                # v1.1 fix 5: cross-page continuation check (two signals).
                xd = diff_item_crosspage(pnn, it, corpus)
                if xd is not None:
                    if xd["decision"] == "kept":
                        # v1.2 flag: keep the same-page difflib score so
                        # the audit record stays complete.
                        xd["similarity"] = d["similarity"]
                    d = xd
            decisions.append(d)
            if d["decision"] == "dropped":
                log("merge: DROP %s (%s) — %s" % (it["id"], it["headline"], d["reason"]))
            else:
                kept.append(it)
                if 0.5 <= d["similarity"] < 0.9 or d["excerpt_match"] \
                        or d.get("fuzzy_flag"):
                    near_misses.append(d)
        kept_by_page[n] = kept
    dropped = [d for d in decisions if d["decision"] == "dropped"]
    log("merge: diff done — %d candidates, %d kept, %d dropped"
        % (total_candidates, total_candidates - len(dropped), len(dropped)))

    # v1.1 fix 6: decisions-only mode — stop after the diff, write the audit
    # (decisions + near_misses) and return WITHOUT surgery. The coordinator
    # reviews every near-miss (excerpt_match / similarity 0.5-0.9) in
    # merge_audit.json, writes a review file, and re-runs with --review.
    if decisions_only:
        unclear_spans = sum(len(it.get("unclear", []) or [])
                            for n in notes.values() for it in n["items"])
        audit = {
            "work": work, "notes_dir": notes_dir, "out": out_path,
            "date": report.get("date") if report else None,
            "pages": npages, "mode": "decisions-only",
            "candidates": total_candidates,
            "items_kept": total_candidates - len(dropped),
            "items_dropped": [d["id"] for d in dropped],
            "unclear_spans": unclear_spans,
            "decisions": decisions,
            "near_misses": near_misses,
            "warnings": warnings,
        }
        audit_tmp = os.path.join(work, "merge_audit.json.tmp")
        with open(audit_tmp, "w", encoding="utf-8") as f:
            json.dump(audit, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(audit_tmp, os.path.join(work, "merge_audit.json"))
        log("merge: decisions-only — audit written to %s "
            "(%d near-miss(es) need fix-pass review)"
            % (os.path.join(work, "merge_audit.json"), len(near_misses)))
        return {"pages": npages,
                "items_added": total_candidates - len(dropped),
                "items_dropped": len(dropped), "fixes": 0,
                "unclear": unclear_spans}

    # ---- assemble kept items in patch_print.py ITEMS order ----
    kept_items = []   # (page, title, kicker, reporter, [block html strings])
    prayer_page = None
    for n in sorted(notes):
        pnn = "%02d" % n
        note = notes[n]
        if note.get("prayer"):
            prayer_page = pnn
            pr = note["prayer"]
            blocks = [P("%s %s" % (label, pr[key]))
                      for label, key in PRAYER_LINES]
            blocks.append(P(PRAYER_SOURCE_LINE))
            kept_items.append((pnn, pr.get("source") or "নামাজের সূচি",
                               "", "", blocks))
        for it in kept_by_page[n]:
            kept_items.append((pnn, it["headline"], it.get("kicker", ""),
                               it.get("byline", ""),
                               [block_html(b) for b in it["body"]]))

    # ---- surgery (team-25 FAST): in-memory members, no extractall ----
    # Same bytes in/out as the disk version; patch_work never touches disk.
    with zipfile.ZipFile(raw_epub) as z:
        _members = {n: z.read(n) for n in z.namelist()}
    log("merge: loaded raw.epub members into memory (%d files)" % len(_members))

    new_ids, by_page = [], {}
    for page, title, kicker, reporter, blocks in kept_items:
        seq = by_page.get(page, 0) + 1
        by_page[page] = seq
        fid = "p%s_x%02d" % (page, seq)
        _members["EPUB/" + fid + ".xhtml"] = xhtml_file(
            page, title, kicker, reporter, blocks).encode("utf-8")
        new_ids.append((fid, page, title))

    def read(p):
        return unicodedata.normalize(
            "NFC", _members["EPUB/" + p].decode("utf-8"))

    def write(p, t):
        _members["EPUB/" + p] = unicodedata.normalize(
            "NFC", t).encode("utf-8")

    def replace_h1_title(p, new_title, old_title):
        new_title = unicodedata.normalize("NFC", new_title)
        old_title = unicodedata.normalize("NFC", old_title or "")
        s = read(p)
        s2 = re.sub(r"(<h1>).*?(</h1>)",
                    lambda m: m.group(1) + esc(new_title) + m.group(2),
                    s, count=1)
        s2 = re.sub(r"(<title>).*?(</title>)",
                    lambda m: m.group(1) + esc(new_title) + m.group(2),
                    s2, count=1)
        if s2 == s:
            raise MergeError("in-place fix %s: h1/title replace failed "
                             "(headline not found)" % p)
        write(p, s2)
        # nav + ncx label fix: the old headline is the nav label too.
        if old_title:
            for f in ("nav.xhtml", "toc.ncx"):
                t = read(f)
                cnt = t.count(old_title)
                if cnt >= 1:
                    write(f, t.replace(old_title, new_title))
                    log("merge: nav/ncx label %s: %r -> %r (%d occurrence(s))"
                        % (f, old_title, new_title, cnt))
                else:
                    warnings.append("in-place fix %s: old headline %r not "
                                    "found in %s (label already differs — "
                                    "left as-is)" % (p, old_title, f))

    def append_before_body(p, *blocks):
        s = read(p)
        idx = s.rfind("</body>")
        if idx <= 0:
            raise MergeError("in-place fix %s: no </body>" % p)
        write(p, s[:idx] + "\n" + "\n".join(blocks) + "\n" + s[idx:])

    def replace_kicker(p, old, new):
        s = read(p)
        if old:
            needle = '<p class="kicker">%s</p>' % esc(old)
            if s.count(needle) != 1:
                raise MergeError("in-place fix %s: kicker %r count=%d (want 1)"
                                 % (p, old, s.count(needle)))
            write(p, s.replace(needle,
                               '<p class="kicker">%s</p>' % esc(new), 1))
        else:
            if '<p class="kicker">' in s:
                raise MergeError("in-place fix %s: kicker insert requested "
                                 "but a kicker already exists" % p)
            idx = s.find("</h1>")
            if idx < 0:
                raise MergeError("in-place fix %s: no </h1> for kicker insert" % p)
            idx += len("</h1>")
            write(p, s[:idx] + '\n<p class="kicker">%s</p>' % esc(new) + s[idx:])

    def replace_body_text(p, old, new):
        # v1.1 fix 7: replace one exact body fragment (NFC) with new text.
        # Must occur exactly once in the file (raw or escaped form).
        old = unicodedata.normalize("NFC", old)
        new = unicodedata.normalize("NFC", new)
        s = read(p)
        for frag, repl in ((old, new), (esc(old), esc(new))):
            if s.count(frag) == 1:
                write(p, s.replace(frag, repl, 1))
                log("merge: body_replace %s: %r -> %r" % (p, old, new))
                return
        raise MergeError("in-place fix %s: body_replace %r count=%d "
                         "(want exactly 1)" % (p, old, s.count(old)))

    def remove_paragraph(p, fragment):
        fragment = unicodedata.normalize("NFC", fragment)
        s = read(p)
        matched = False
        for frag in (fragment, esc(fragment)):
            pat = re.compile(r"<p[^>]*>[^<]*" + re.escape(frag) + r"[^<]*</p>\n?",
                             re.S)
            s2, n = pat.subn("", s, count=1)
            if n == 1:
                write(p, s2)
                matched = True
                break
        if not matched:
            raise MergeError("in-place fix %s: remove_paragraph %r matched "
                             "no paragraph (want exactly 1)" % (p, fragment))

    removed_images = []
    fixes_applied = 0
    all_fixes = []
    for n in sorted(notes):
        for fx in notes[n].get("in_place_fixes", []) or []:
            all_fixes.append(fx)
            target = str(fx["target"])
            p = target if target.endswith(".xhtml") else target + ".xhtml"
            field = fx["field"]
            if field == "headline":
                replace_h1_title(p, fx["to"], fx.get("from", ""))
            elif field == "kicker":
                replace_kicker(p, fx.get("from", ""), fx["to"])
            elif field == "body_append":
                blocks = fx.get("blocks") or [fx["to"]]
                append_before_body(p, *[block_html(b) for b in blocks])
            elif field == "caption_append":
                blocks = fx.get("blocks") or [fx["to"]]
                append_before_body(
                    p, *['<p class="caption">%s</p>' % esc(b) for b in blocks])
            elif field == "remove_paragraph":
                remove_paragraph(p, fx["from"])
            elif field == "body_replace":
                replace_body_text(p, fx["from"], fx["to"])
            elif field == "remove_gallery_images":
                s = read(p)
                for img in [i.strip() for i in str(fx["from"]).split(",") if i.strip()]:
                    pat = re.compile(
                        r'<div class="fig"><img[^>]*src="images/%s"[^>]*/></div>\s*'
                        % re.escape(img), re.S)
                    s, cnt = pat.subn("", s)
                    if cnt < 1:
                        raise MergeError(
                            "in-place fix %s: gallery image %s — no <div "
                            "class=\"fig\"> found (want >= 1)" % (p, img))
                    removed_images.append(img)
                    log("merge: gallery removal %s: removed %d figure(s) "
                        "for %s" % (p, cnt, img))
                    ipath = "EPUB/images/" + img
                    if ipath in _members:
                        del _members[ipath]
                write(p, s)
            fixes_applied += 1
    log("merge: applied %d in-place fix(es)" % fixes_applied)

    # ---- register new files in opf / nav / ncx (patch_print.py order) ----
    opf = read("content.opf")
    for img in removed_images:
        opf2, n1 = re.subn(r'<item[^>]*href="images/%s"[^>]*/>\s*'
                           % re.escape(img), "", opf)
        if n1 != 1:
            raise MergeError("opf image removal for %s: n=%d (want 1)" % (img, n1))
        opf = opf2
    nav = read("nav.xhtml")
    ncx = read("toc.ncx")
    orders = [int(x) for x in re.findall(r'playOrder="(\d+)"', ncx)]
    nxt = max(orders) + 1
    navpoints = re.findall(r'<navPoint id="([^"]+)" playOrder="(\d+)">', ncx)
    last_n = max(int(i[1:]) for i, _ in navpoints if i.startswith("n"))
    grouped = {}
    for fid, page, title in new_ids:
        grouped.setdefault(page, []).append((fid, title))
    for page in sorted(grouped):
        anchor = "c_p%s_ph" % page
        anchor_file = "p%s_ph" % page
        if '<itemref idref="%s"/>' % anchor not in opf:
            arts = re.findall(r'<itemref idref="(c_p%s_\d+)"/>' % page, opf)
            if not arts:
                raise MergeError("no spine anchor for page %s" % page)
            anchor = arts[-1]
            anchor_file = anchor[2:]
        m = re.search(r'(<navPoint id="n\d+" playOrder="\d+"><navLabel><text>[^<]*</text></navLabel><content src="%s\.xhtml"/></navPoint>)' % anchor_file, ncx)
        if not m:
            raise MergeError("ncx anchor missing: %s" % anchor_file)
        last_ncx = m.group(1)
        m2 = re.search(r'(<li><a href="%s\.xhtml">[^<]*</a></li>)' % anchor_file, nav)
        if not m2:
            raise MergeError("nav anchor missing: %s" % anchor_file)
        last_li = m2.group(1)
        last_ref = '<itemref idref="%s"/>' % anchor
        for fid, title in grouped[page]:
            opf = opf.replace('</manifest>',
                              '  <item id="c_%s" href="%s.xhtml" media-type="application/xhtml+xml"/>\n</manifest>' % (fid, fid), 1)
            opf = opf.replace(last_ref, last_ref + '<itemref idref="c_%s"/>' % fid, 1)
            last_ref = '<itemref idref="c_%s"/>' % fid
            new_li = '<li><a href="%s.xhtml">%s</a></li>' % (fid, esc(title))
            nav = nav.replace(last_li, last_li + '\n' + new_li, 1)
            last_li = new_li
            last_n += 1
            new_np = '<navPoint id="n%d" playOrder="%d"><navLabel><text>%s</text></navLabel><content src="%s.xhtml"/></navPoint>' % (last_n, nxt, esc(title), fid)
            ncx = ncx.replace(last_ncx, last_ncx + '\n' + new_np, 1)
            last_ncx = new_np
            nxt += 1
    seq = [0]

    def _renumber(m):
        seq[0] += 1
        return 'playOrder="%d"' % seq[0]
    ncx = re.sub(r'playOrder="\d+"', _renumber, ncx)
    write("content.opf", opf)
    write("nav.xhtml", nav)
    write("toc.ncx", ncx)

    # ---- validate all XML + stray sweep, ONE pass over in-memory members ----
    # (was: two os.walk passes over extracted files; same checks, same errors)
    bad, strays = [], []
    for _arc in sorted(_members):
        if not _arc.endswith((".xhtml", ".opf", ".ncx")):
            continue
        _rel = _arc[5:] if _arc.startswith("EPUB/") else _arc
        _data = _members[_arc]
        try:
            ET.fromstring(_data)
        except Exception as e:
            bad.append("%s: %s" % (_rel, e))
        _t = _data.decode("utf-8", errors="ignore")
        if re.search(r"(^|[\s>])u([\s<])", _t):
            strays.append((_rel, "stray u"))
        if "**" in _t:
            strays.append((_rel, "stray **"))
    if bad:
        raise MergeError("XML errors after patch:\n" + "\n".join(bad))

    if strays:
        raise MergeError("stray-content sweep failed: %s"
                         % ["%s in %s" % (k, p) for p, k in strays])

    # ---- record the generated patch + audit, then re-zip atomically ----
    gen_items = []
    for page, title, kicker, reporter, blocks in kept_items:
        raw_blocks = []
        for b in blocks:
            # blocks here are already HTML; recover the note-level form.
            mm = re.match(r"<(p|h2|pre)>(.*)</\1>$", b, re.S)
            tag, inner = mm.group(1), html.unescape(mm.group(2))
            raw_blocks.append({"p": inner, "h2": "H2::" + inner,
                               "pre": "PRE::" + inner}[tag])
        gen_items.append((page, title, kicker, reporter, raw_blocks))
    gen_text = build_patch_generated(work, gen_items,
                                     prayer_page,
                                     notes[int(prayer_page)]["prayer"]
                                     if prayer_page else None,
                                     all_fixes)
    with open(os.path.join(work, "patch_generated.py"), "w", encoding="utf-8") as f:
        f.write(gen_text)

    unclear_spans = sum(len(it.get("unclear", []) or [])
                        for n in notes.values() for it in n["items"])
    unclear_spans += sum(len(fx.get("unclear", []) or [])
                         for n in notes.values()
                         for fx in n.get("in_place_fixes", []) or [])
    audit = {
        "work": work, "notes_dir": notes_dir, "out": out_path,
        "date": report.get("date") if report else None,
        "pages": npages,
        "candidates": total_candidates,
        "items_added": len(new_ids),
        "items_dropped": [d["id"] for d in dropped],
        "prayer_article": ("p%s_x01" % prayer_page) if prayer_page else None,
        "in_place_fixes": fixes_applied,
        "unclear_spans": unclear_spans,
        "diff_rule": ("headline: candidate headline tokens subset of one "
                      "article headline (same page). body: first 40 chars of "
                      "the candidate's normalized body must match the START "
                      "of an article's normalized body (lead match), OR "
                      "v1.2 fuzzy lead: first-10-word NFC token overlap "
                      ">= 0.60 against the article body (sliding 10-token "
                      "window; start-anchored same-page, anywhere "
                      "cross-page with headline containment) auto-drops "
                      "long-form items (>= 100 words) and flags shorter "
                      "matches for human review. A mid-body substring match "
                      "is an excerpt (sidebar/quote box) — logged as "
                      "excerpt_match and KEPT. Corpus: article files "
                      "(pNN_NN.xhtml, no _ph) read from raw.epub. "
                      "Normalization: NFC, strip punctuation and symbols, "
                      "collapse whitespace."),
        "decisions": decisions,
        "near_misses": near_misses,
        "warnings": warnings,
        "scope_rejected": [],
    }
    audit_tmp = os.path.join(work, "merge_audit.json.tmp")
    with open(audit_tmp, "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(audit_tmp, os.path.join(work, "merge_audit.json"))

    tmp = out_path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub", compress_type=zipfile.ZIP_STORED)
        for arc in sorted(_members, key=lambda a: (os.path.dirname(a), a)):  # == live: dirs.sort()+sorted(files) per dir
            if arc == "mimetype":
                continue
            # FAST PATH (team-10, live patch 4 Dec 2026): EPUB images are
            # already-compressed JPEG/PNG — re-deflating them at level 6
            # burns CPU for ~0 bytes saved. Store them; text still
            # deflates. Decompressed content is identical either way.
            if arc.startswith("EPUB/images/"):
                z.writestr(arc, _members[arc], compress_type=zipfile.ZIP_STORED)
            else:
                z.writestr(arc, _members[arc], compress_type=zipfile.ZIP_DEFLATED)
    os.replace(tmp, out_path)
    log("merge: wrote %s (%d bytes; %d new files)"
        % (out_path, os.path.getsize(out_path), len(new_ids)))
    return {
        "pages": npages, "items_added": len(new_ids),
        "items_dropped": len(dropped), "fixes": fixes_applied,
        "unclear": unclear_spans,
    }


def main(argv):
    ap = argparse.ArgumentParser(
        description="Scripted deterministic merge: notes/*.json -> patched EPUB.")
    ap.add_argument("--work", required=True, help="edition work dir (has raw.epub)")
    ap.add_argument("--notes", default=None, help="notes dir (default <work>/notes)")
    ap.add_argument("--out", default=None, help="patched EPUB (default <work>/raw_patched.epub)")
    ap.add_argument("--pages", type=int, default=17, help="expected pages (default 17)")
    ap.add_argument("--decisions-only", action="store_true",
                    help="v1.1: stop after the diff; write merge_audit.json "
                         "(decisions + near_misses) and exit 0 without surgery")
    ap.add_argument("--review", default=None,
                    help="v1.1: JSON file {\"drops\": {item_id: reason}} from "
                         "the coordinator's fix-pass review of near-misses")
    a = ap.parse_args(argv)
    notes_dir = a.notes or os.path.join(a.work, "notes")
    out_path = a.out or os.path.join(a.work, "raw_patched.epub")
    try:
        res = run_merge(a.work, notes_dir, out_path, a.pages,
                        decisions_only=a.decisions_only,
                        review_path=a.review)
    except MergeError as e:
        print("MERGE FAILED: %s" % e, file=sys.stderr)
        return 2
    print("pages=%d items added=%d items dropped by diff=%d in-place fixes=%d "
          "unclear spans=%d" % (res["pages"], res["items_added"],
                                 res["items_dropped"], res["fixes"], res["unclear"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
