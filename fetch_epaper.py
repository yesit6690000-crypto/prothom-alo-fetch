#!/usr/bin/env python3
"""Build a text-based Prothom Alo e-paper EPUB straight from the site's own
article data (no visual transcription, no OCR).

How it works (verified 2026-11-17 against epaper.prothomalo.com):
  1. Home/GetAllpages?editionid=1&editiondate=DD/MM/YYYY returns the
     edition's page list as clean JSON (PageId, PageNo, HighResolution
     image URL) — and each page carries its REAL Bengali section name
     in NewsProPageTitle, so no --sections map is needed. (DIndex HTML
     is the fallback if GetAllpages ever fails.) The CDN images are
     public; a browser User-Agent is required. Fetches run in
     parallel (10 workers) via a prefetch phase, then the book is
     built in the same order as before, so the output is unchanged.
  2. Home/getStoriesOnPage?pageid=<PageId> lists the page's stories
     (storyid, OrgId, storyTitle, LinkPicture, Linked_storyId).
     Its Content field is only a 100-char preview.
  3. User/ShowArticleView?OrgId=<OrgId> returns the FULL article body as
     HTML (StoryContent[0].Body) + headline, byline and LinkedStoryId.
     Its LinkPicture list holds the article's real PHOTOS: each entry has
     fullpathlinkpic (the _mr file — exactly what the site's "D'load
     Image" button downloads, e.g. 239 KB, 1222x1146) + caption + PictureId.
     NOTE: filepathstorypic is NOT the photo — it is the whole article
     clipped as one tall image (headline + text + photo baked in).
     Never embed it; the user rejected that.
     PHOTO RULE (user, 2026-11-17): only the photo you can tap and D'load
     in the article goes in — a real photo, judged by size and shape
     (at least 200x150, and width/height between 0.4 and 3.0). The
     LinkPicture list also contains tiny strips/slivers (e.g. 590x82,
     590x150, 590x86) — those are NOT photos and are left out. The Lead
     flag is unreliable (it marks slivers too), so it is NOT used.
     If the article's list is empty (e.g. the front-page lead), fall
     back to the story-list LinkPicture string. Images that are
     downloaded but filtered out are NOT copied into the EPUB at all.
  4. Home/getstorydetail?Storyid=<id> returns a continued article's full
     body (starts with "প্রথম পৃষ্ঠার পর").
  5. Standalone page pictures (ads, photo features) are NOT in the story
     feed. Home/getingRectangleObject?pageid=<PageId> lists every
     clickable object on a page: ObjectType 2 = article, ObjectType 4 =
     picture (ObjectId = PictureId, OrgId = ShareImage Pictureid,
     RelatedStoryID = 0 when standalone). Download each standalone
     picture via Home/DownloadArticleImg?&StoryId=<ObjectId>&ImgType=1 —
     the same file the D'load Image button saves (note: ads come back as
     PNG, e.g. 3.0 MB, 1858x1266, despite the .jpg filename).
     Skip tiny header/decoration strips (Area < 8000) and any picture
     already embedded as an article photo.
  6. EPUB structure — the "Kindle-fluent" format (modelled on the
     user's Claude-organised EPUB, Prothom-Alo-2026-11-16-Kindle,
     2026-11-17; use this for ALL e-paper EPUBs, including the daily
     cron): EPUB3, EPUB/content.opf + nav.xhtml + toc.ncx +
     style/main.css, images as EPUB/images/img_N.jpg (article photos,
     first-use order), EPUB/images/scan_N.jpg (page scans, continuing
     the img sequence), EPUB/images/cover.jpg (front page, 1200w).
     ONE file per article, p<NN>_<MM>.xhtml (NN = page position
     01..17 in viewer order, MM = article index on the page):
     <p class="section">পৃষ্ঠা N · Section</p>, <h1> headline,
     <p class="kicker"> (after the h1, only if present),
     <p class="reporter"> byline (only if present), photos as
     <div class="fig"><img/> (+<p class="caption"> only if a caption
     exists) before the body, body as plain <p> paragraphs (no wrapper
     div), subheads as <h2>. ONE photo file per page,
     p<NN>_ph.xhtml ("ছবি" — all that page's standalone pictures).
     ONE scans file, scans.xhtml ("ছাপা পাতার প্রতিলিপি" — every
     printed page at 1400w, caption above each image), last in the
     spine. Cover: cover.xhtml + cover.jpg, first in the spine.
     Title inside the book: "প্রথম আলো — DD Month YYYY" (Bangla
     date). No title page.
     CSS (Kindle-fluent): body margin 0 4%, line-height 1.5, text
     LEFT-aligned (not justified), paragraphs spaced by margin
     (no indent). Colours (user's request): section label and
     subheads (h2) in Prothom Alo red (#d71920).
  7. Continuations are merged SEAMLESSLY: the "প্রথম পৃষ্ঠার পর"
     lead-in is stripped and there is no rule/hr between the parts.
     A story listed on two pages (same headline) is kept only ONCE
     (first occurrence); the duplicate is dropped.
  8. TOC/index rule (user, 2026-11-17): the index must read like the
     physical paper — one page, all its articles. The nav has an
     <h1>সূচিপত্র</h1>; each page group is a LINK (<a> to the page's
     first article, label "পৃষ্ঠা N · Section"), NOT a <span>:
     readers that flatten the TOC only list links, so a span heading
     vanishes and the index becomes one long flat list of headlines.
     Each group's nested list holds its articles plus ONE "ছবি"
     entry (the page's photo file). The scans file gets a group
     entry at the end. A page with no articles at all (16 Nov p.13
     has only pictures) still gets a group entry linking to its
     photo file. NCX is 2-level (groups + articles), with a "কভার"
     navPoint first and playOrder throughout. The nav also carries a
     hidden landmarks nav (cover + bodymatter).

What it does NOT include (not in the article feed): weather box, prayer
times, "সংক্ষেপে" briefs, crossword/sudoku, opinion-page side columns.
Ads ARE now included as standalone pictures (see 5).

Usage:
  python3 build_epaper_api.py [DD/MM/YYYY] [--sections file.json]
    [--masthead "বর্ষ ২৯, সংখ্যা ১৪"] [--out dir]
"""
import argparse
import os
import hashlib
import html as htmlmod
import io
import json
import re
import sys
import time
import unicodedata
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://epaper.prothomalo.com"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
UEMAIL = os.environ.get("PA_UEMAIL", "")  # account token for the DIndex page — from repo secret on the runner

# Parallel prefetch: how many HTTP calls run at once. 10 is polite to
# the site and fast enough (the whole edition's API calls finish in
# ~30s instead of ~5 min sequential). Caches below are filled by the
# prefetch phase in main(); every getter checks its cache first and
# falls back to a live fetch if the prefetch missed something, so a
# prefetch failure only costs speed, never content.
WORKERS = 10
_CACHE = {"stories": {}, "rects": {}, "article": {}, "linked": {}, "img": {}}

BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
BN_MONTHS = ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
             "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর"]
BN_DAYS = ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার",
           "শনিবার", "রবিবার"]


def bn_num(n):
    return str(n).translate(BN_DIGITS)


def fetch(url, binary=False, delay=0.15):
    # Retry: one transient failure used to drop a whole article / image
    # (D10). 3 attempts, 1s then 2s backoff; the last error propagates
    # so the caller can record it instead of silently continuing.
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            time.sleep(delay)
            return data if binary else data.decode("utf-8", errors="ignore")
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
    raise last


def fetch_json(url):
    return json.loads(fetch(url))


def fetch_many(items):
    """Fetch many URLs in parallel (ThreadPoolExecutor, WORKERS threads).
    items: list of (key, url, binary). Returns {key: result} where result
    is the response text (binary=False) or bytes (binary=True), or None
    on failure (the caller falls back to a live fetch). No per-call
    delay here — the worker limit is the politeness. Order of the
    returned dict does not matter; callers look items up by key."""
    out = {}
    if not items:
        return out
    def _one(item):
        key, url, binary = item
        try:
            return key, fetch(url, binary=binary, delay=0)
        except Exception as e:
            print(f"    !! prefetch failed {url}: {e}")
            return key, None
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for key, res in ex.map(_one, items):
            out[key] = res
    return out


# --- Body HTML -> structured blocks ---
class BodyParser(HTMLParser):
    """Turns the article Body HTML into a list of blocks:
    ('p', text, is_bold) | ('h3', text) | ('br',). Bold runs become **..**."""

    def __init__(self):
        super().__init__()
        self.blocks = []
        self._cur = []          # (text, bold) runs in current <p>
        self._bold = 0
        self._in_p = False

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self._in_p = True
            self._cur = []
        elif tag in ("b", "strong"):
            self._bold += 1
        elif tag == "br":
            self._cur.append(("\n", False))

    def handle_endtag(self, tag):
        if tag == "p":
            self._in_p = False
            self._flush()
        elif tag in ("b", "strong"):
            self._bold = max(0, self._bold - 1)

    def handle_data(self, data):
        if self._in_p:
            self._cur.append((data, self._bold > 0))

    def _flush(self):
        if not self._cur:
            return
        # join runs; a run of "\n" is a line break
        text = "".join(t for t, _ in self._cur)
        if not text.strip():
            self._cur = []
            return
        all_bold = all(b for t, b in self._cur if t.strip()) and len(text.strip()) < 120
        # rebuild with **..** for bold runs. Leading/trailing whitespace
        # (incl. newlines) stays OUTSIDE the markers, so a bold span is
        # never split by the paragraph splitter in article_body (a
        # trailing newline inside **..** left a dangling '**' behind).
        # A bold run that is just the letter 'u' is a stray artifact in
        # the feed (e.g. '<b>u </b>' before a subhead); drop it.
        out = []
        for t, b in self._cur:
            if b and t.strip():
                if t.strip() == "u":
                    continue
                lead = t[:len(t) - len(t.lstrip())]
                trail = t[len(t.rstrip()):]
                out.append(lead + "**" + t.strip() + "**" + trail)
            else:
                out.append(t)
        joined = "".join(out)
        joined = re.sub(r"[ \t]+", " ", joined)
        joined = re.sub(r"\n +", "\n", joined)
        self.blocks.append(("h3" if all_bold else "p", joined.strip()))
        self._cur = []


def parse_body(html_text):
    """Returns (paragraphs, byline_or_None). Paragraphs are (kind, text)
    with kind 'p' | 'h3'. The first paragraph is usually the byline
    ('নিজস্ব প্রতিবেদক, ঢাকা' in bold)."""
    p = BodyParser()
    p.feed(html_text or "")
    p.close()
    blocks = [b for b in p.blocks if b[1].strip()]
    byline = None
    if blocks and blocks[0][0] == "p":
        t = blocks[0][1].replace("**", "")
        if len(t) < 80 and ("প্রতিবেদক" in t or "প্রতিনিধি" in t or "সংবাদদাতা" in t
                            or t.startswith("নিজস্ব") or "ঢাকা" in t):
            byline = t
            blocks = blocks[1:]
    return blocks, byline


MARKER_CONT = "প্রথম পৃষ্ঠার পর"


def _strip_cont_marker(kind, text):
    """Remove a 'প্রথম পৃষ্ঠার পর' continuation marker from ONE block.

    Returns (kind, text) with the marker removed, or None if the block
    was only the marker. The marker is a print cue, never body text.
    An h3 that is (or ends with) the marker is dropped; an h3 starting
    with it keeps the rest. A paragraph loses a leading marker, or a
    line that is only the marker; any real text after the marker is kept.
    """
    norm = re.sub(r"\s+", " ", text.replace("**", "")).strip()
    if kind == "h3":
        if norm == MARKER_CONT or norm.endswith(MARKER_CONT):
            return None
        if norm.startswith(MARKER_CONT):
            rest = norm[len(MARKER_CONT):].strip("।,;: ")
            if rest:
                return ("h3", "**" + rest + "**")
            return None
        return (kind, text)
    if kind != "p":
        return (kind, text)
    out_lines = []
    for line in text.split("\n"):
        s = line.strip()
        n = re.sub(r"\s+", " ", s.replace("**", "")).strip()
        if n == MARKER_CONT or n.rstrip("।,;: ") == MARKER_CONT:
            continue
        m = re.match(r"^(\*\*)?প্রথম পৃষ্ঠার পর(\*\*)?[।,;:\s]*", s)
        if m and m.group(0).strip():
            rest = s[m.end():]
            if rest.strip():
                out_lines.append(rest)
            continue
        out_lines.append(line)
    if not out_lines:
        return None
    joined = "\n".join(out_lines)
    if joined.strip() == text.strip():
        return (kind, text)
    return (kind, joined) if joined.strip() else None


def strip_cont_lead(blocks):
    """Remove every 'প্রথম পৃষ্ঠার পর' from an article's blocks, so it
    reads as one flowing article (no 'continued from page 1'
    interruption). The marker is stripped at ANY position, not only at
    the start: the feed can carry it mid-article (22 Nov, the কারখানা
    continuation, whose marker is the 2nd block), where the old
    leading-only version left it printing as a stray <h2>. The marker
    is either the start of the first paragraph, a bold heading on its
    own line (sometimes with a prefix like 'বিশেষ আয়োজন'), or a bold
    heading mid-article."""
    if not blocks:
        return blocks
    out = []
    for kind, text in blocks:
        cleaned = _strip_cont_marker(kind, text)
        if cleaned is not None:
            out.append(cleaned)
    return out


def esc(s):
    return htmlmod.escape(s or "", quote=True)


def bold_html(s):
    """**...** -> <b>...</b>, rest escaped."""
    parts = re.split(r"(\*\*[^*]+\*\*)", s or "")
    out = []
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            out.append("<b>" + esc(part[2:-2]) + "</b>")
        else:
            out.append(esc(part))
    return "".join(out)


CSS = """
body{margin:0 4%;line-height:1.5}
h1{font-size:1.35em;line-height:1.3;margin:.2em 0 .3em}
h2{font-size:1.1em;margin:1.1em 0 .4em;color:#d71920}
p{margin:0 0 .8em;text-align:left;text-indent:0}
.section{font-size:.8em;color:#d71920;margin:0 0 .4em}
.kicker{font-size:.85em;color:#555;margin:0 0 .4em}
.reporter{font-weight:bold;margin:0 0 .8em}
.fig{margin:.8em 0;text-align:center}
.fig img,img{max-width:100%;height:auto}
.caption{font-size:.8em;color:#555;text-align:center}
.toc li{margin:.3em 0}
"""


def _pages_from_list(raw_pages):
    """Normalise a page list (from GetAllpages or DIndex) into the
    script's page dicts, in viewer order. Each page carries its real
    Bengali section name in 'Section' (from NewsProPageTitle when
    available). The DIndex sometimes lists a supplement BEFORE the
    main paper (both start at PageNo "1"). Rotate so the main paper's
    front page (the LAST PageNo "1") comes first; the supplement then
    falls last."""
    out = []
    for p in raw_pages:
        title = (p.get("NewsProPageTitle") or "").strip()
        title = re.sub(r"\s+", " ", title)
        out.append({
            "PageNo": str(p["PageNo"]),
            "PageId": p["PageId"],
            "SectionCode": p.get("SectionName"),
            "Section": title,
            "HR": p.get("HighResolution") or "",
        })
    firsts = [i for i, p in enumerate(out) if p["PageNo"] == "1"]
    if len(firsts) > 1:
        out = out[firsts[-1]:] + out[:firsts[-1]]
    return out


def get_pages(edate, edition=1):
    """Fetch the page list for the date. Primary source is
    Home/GetAllpages (clean JSON, incl. the real section name per
    page). Falls back to parsing the DIndex HTML if GetAllpages
    fails or returns nothing."""
    url = f"{BASE}/Home/GetAllpages?editionid={edition}&editiondate={edate}"
    try:
        data = fetch_json(url)
        if isinstance(data, list) and data:
            pages = _pages_from_list(data)
            print(f"  page list via GetAllpages: {len(pages)} pages")
            return pages
        print("  !! GetAllpages returned empty, falling back to DIndex")
    except Exception as e:
        print(f"  !! GetAllpages failed ({e}), falling back to DIndex")
    url = (f"{BASE}/Home/DIndex?eid={edition}&edate={edate}&sedId=1&isProductPanel=true"
           f"&MagazineEdID=0&MagEdDate={edate}&isIssueRefresh=False&uemail={UEMAIL}")
    html_text = fetch(url)
    m = re.search(r'\[\{"contentdetails.*?\}\]', html_text, re.S)
    if not m:
        raise SystemExit(f"No page JSON found in DIndex for {edate}")
    pages = json.loads(m.group(0))
    print(f"  page list via DIndex: {len(pages)} pages")
    return _pages_from_list(pages)


def get_stories(page_id):
    if page_id in _CACHE["stories"]:
        return _CACHE["stories"][page_id]
    return fetch_json(f"{BASE}/Home/getStoriesOnPage?pageid={page_id}")


def get_rects(page_id):
    if page_id in _CACHE["rects"]:
        return _CACHE["rects"][page_id]
    return fetch_json(f"{BASE}/Home/getingRectangleObject?pageid={page_id}")


def get_article(org_id):
    if org_id in _CACHE["article"]:
        return _CACHE["article"][org_id]
    return fetch_json(f"{BASE}/User/ShowArticleView?OrgId={org_id}")


def get_linked(story_id):
    if story_id in _CACHE["linked"]:
        return _CACHE["linked"][story_id]
    return fetch_json(f"{BASE}/Home/getstorydetail?Storyid={story_id}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("date", nargs="?", default=None,
                    help="edition date DD/MM/YYYY (default: today)")
    ap.add_argument("--sections", default=None,
                    help="JSON file mapping PageNo -> Bengali section name")
    ap.add_argument("--masthead", default=None,
                    help='e.g. "বর্ষ ২৯, সংখ্যা ১৪"')
    ap.add_argument("--edition", type=int, default=1,
                    help="edition id (1=Dhaka, 3=Chattogram; see probe notes)")
    ap.add_argument("--edition-name", default="",
                    help="Bangla edition name, e.g. চট্টগ্রাম — goes into the title")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="keep duplicate headlines (regional-only builds: the regional page reprints the common page's articles)")
    ap.add_argument("--out", default=None, help="output EPUB path")
    ap.add_argument("--work", default=None, help="work directory")
    args = ap.parse_args()

    import datetime as dt
    # Pin the edition date to Dhaka time (D13): the VM runs on UTC, so
    # bare date.today() is only accidentally right at 06:05 Dhaka.
    try:
        from zoneinfo import ZoneInfo
        today = dt.datetime.now(ZoneInfo("Asia/Dhaka")).date()
    except Exception:
        today = dt.date.today()
    if args.date:
        d, mth, y = (int(x) for x in args.date.split("/"))
        edate = dt.date(y, mth, d)
        edate_str = args.date
    else:
        edate = today
        edate_str = edate.strftime("%d/%m/%Y")
    day_name = BN_DAYS[edate.weekday()]
    bn_date = f"{bn_num(edate.day)} {BN_MONTHS[edate.month - 1]} {bn_num(edate.year)}"
    # issue number: 2026-11-16 was সংখ্যা ১৩, +1 per day
    issue_no = 13 + (edate - dt.date(2026, 11, 16)).days
    masthead = args.masthead or f"বর্ষ ২৯, সংখ্যা {bn_num(issue_no)}"
    title = f"প্রথম আলো ({args.edition_name}) - {bn_date}" if args.edition_name else f"প্রথম আলো - {bn_date}"
    slug = edate.strftime("%Y-%m-%d")
    work = Path(args.work or f"~/workspace/documents/epaper-{slug}-api").expanduser()
    (work / "images").mkdir(parents=True, exist_ok=True)
    (work / "epub").mkdir(parents=True, exist_ok=True)
    out = Path(args.out or f"~/workspace/your_files/{title}.epub").expanduser()

    sections = {}
    if args.sections:
        sections = json.load(open(args.sections, encoding="utf-8"))

    print(f"Edition: {day_name}, {bn_date} ({edate_str}) — {masthead}")
    pages = get_pages(edate_str, args.edition)
    print(f"pages in viewer: {len(pages)}")

    # --- PARALLEL PREFETCH (phases A-D) ---
    # Fetches everything the book needs up front, in parallel, into
    # _CACHE. The build below then runs in exactly the same order as
    # before, reading from the cache (each getter falls back to a live
    # fetch if the prefetch missed something). So the output is
    # unchanged — only the waiting is shorter.
    _t0 = time.time()
    prefetch_failed = {"A": 0, "B": 0, "C": 0, "D": 0}
    # Phase A: stories + rectangles for every page
    _items = []
    for pg in pages:
        _items.append((("stories", pg["PageId"]), f"{BASE}/Home/getStoriesOnPage?pageid={pg['PageId']}", False))
        _items.append((("rects", pg["PageId"]), f"{BASE}/Home/getingRectangleObject?pageid={pg['PageId']}", False))
    for (kind, pid), raw in fetch_many(_items).items():
        if raw is None:
            prefetch_failed["A"] += 1
            continue
        try:
            _CACHE[kind][pid] = json.loads(raw)
        except Exception:
            prefetch_failed["A"] += 1
            pass
    print(f"  prefetch A (stories+rects): {len(_CACHE['stories'])} pages, {time.time()-_t0:.1f}s")
    # Phase B: every article (story feed + rectangle extras)
    _orgs = set()
    for pg in pages:
        for s in _CACHE["stories"].get(pg["PageId"], []):
            if s.get("OrgId"):
                _orgs.add(s["OrgId"])
        for o in _CACHE["rects"].get(pg["PageId"], []):
            if o.get("ObjectType") == 2 and o.get("OrgId"):
                _orgs.add(o["OrgId"])
    for oid, raw in fetch_many([(oid, f"{BASE}/User/ShowArticleView?OrgId={oid}", False) for oid in sorted(_orgs)]).items():
        if raw is None:
            prefetch_failed["B"] += 1
            continue
        try:
            _CACHE["article"][oid] = json.loads(raw)
        except Exception:
            prefetch_failed["B"] += 1
            pass
    print(f"  prefetch B (articles): {len(_CACHE['article'])}/{len(_orgs)} fetched, {time.time()-_t0:.1f}s")
    # Phase C: continuations (LinkedStoryId from the fetched articles)
    _linked_ids = set()
    for art in _CACHE["article"].values():
        lid = art.get("LinkedStoryId") or 0
        if lid:
            _linked_ids.add(lid)
    for lid, raw in fetch_many([(lid, f"{BASE}/Home/getstorydetail?Storyid={lid}", False) for lid in sorted(_linked_ids)]).items():
        if raw is None:
            prefetch_failed["C"] += 1
            continue
        try:
            _CACHE["linked"][lid] = json.loads(raw)
        except Exception:
            prefetch_failed["C"] += 1
            pass
    print(f"  prefetch C (continuations): {len(_CACHE['linked'])}/{len(_linked_ids)} fetched, {time.time()-_t0:.1f}s")
    # Phase D: image bytes — article photos, story-list photos,
    # standalone pictures (DownloadArticleImg), and the page scans.
    _img_urls = set()
    def _collect_pic_urls(art):
        if not isinstance(art, dict):
            return
        for src in (art, (art.get("StoryContent") or [{}])[0]):
            if not isinstance(src, dict):
                continue
            pics = src.get("LinkPicture")
            if isinstance(pics, list):
                for p in pics:
                    u = (p.get("fullpathlinkpic") or "").replace("\\", "/")
                    if u:
                        _img_urls.add(u)
            elif isinstance(pics, str) and pics:
                _img_urls.add(pics.replace("\\", "/"))
    for art in list(_CACHE["article"].values()) + list(_CACHE["linked"].values()):
        _collect_pic_urls(art)
    for pg in pages:
        for s in _CACHE["stories"].get(pg["PageId"], []):
            lp = s.get("LinkPicture")
            if isinstance(lp, str) and lp and "missing-image" not in lp:
                _img_urls.add(lp.replace("\\", "/"))
        for o in _CACHE["rects"].get(pg["PageId"], []):
            if o.get("ObjectType") == 4 and (o.get("RelatedStoryID") or 0) == 0 and (o.get("Area") or 0) >= 8000:
                _img_urls.add(f"{BASE}/Home/DownloadArticleImg?&StoryId={o['ObjectId']}&ImgType=1")
        full = (pg.get("HR") or "").replace("_mr.jpg", ".jpg")
        if full:
            _img_urls.add(full)
    for u, data in fetch_many([(u, u, True) for u in sorted(_img_urls)]).items():
        if data is not None:
            _CACHE["img"][u] = data
        else:
            prefetch_failed["D"] += 1
    print(f"  prefetch D (images): {len(_CACHE['img'])}/{len(_img_urls)} fetched, {time.time()-_t0:.1f}s total")

    # --- fetch all stories ---
    consumed_as_continuation = set()   # storyids already appended to another article
    story_by_id = {}
    org_to_storyid = {}   # OrgId -> storyid (rects carry OrgId, but
    # consumed_as_continuation holds storyids; the audit needs the map)
    all_pages = []
    total_stories = 0
    def article_photos(art, story, used_ids=None):
        """The article's downloadable photo(s), as (filename, caption)
        pairs. Only the photo you can tap and D'load in the article:
        the lead photo (Lead == 1), or any real photo-sized picture
        (>= 500x300). Tiny strips/slivers in the list are NOT photos and
        are left out. filepathstorypic is deliberately NOT used: it is
        the whole article as one tall image. PictureIds of kept photos
        are added to used_ids when given."""
        def keep(fn):
            w, h = img_dims.get(fn, (0, 0))
            # a real photo: not tiny, and normal photo proportions.
            # Slivers/strips are very wide and short (590x82, 590x150,
            # 590x86) — the Lead flag is unreliable, it marks slivers
            # too, so size and shape alone decide.
            return w >= 200 and h >= 150 and 0.4 <= w / h <= 3.0

        out = []
        pics = art.get("LinkPicture")
        if isinstance(pics, list):
            for p in pics:
                url = (p.get("fullpathlinkpic") or "").replace("\\", "/")
                if not url:
                    continue
                fn = download_img(url)
                if not fn:
                    continue
                if keep(fn):
                    out.append((fn, (p.get("caption") or "").strip()))
                    if used_ids is not None and p.get("PictureId"):
                        used_ids.add(p["PictureId"])
            if out:
                return out
        elif isinstance(pics, str) and pics:
            fn = download_img(pics.replace("\\", "/"))
            if fn and keep(fn):
                out.append((fn, (art.get("Caption") or "").strip()))
                return out
        # fallback: the story-list picture (e.g. when the article's own
        # list is empty, like the front-page lead story)
        lp = story.get("LinkPicture") if story else None
        if isinstance(lp, str) and lp and "missing-image" not in lp:
            fn = download_img(lp.replace("\\", "/"))
            if fn and keep(fn):
                out.append((fn, (art.get("Caption") or "").strip()))
        return out

    for pg in pages:
        pno = pg["PageNo"]
        stories = get_stories(pg["PageId"])
        pg["stories"] = stories
        total_stories += len(stories)
        for s in stories:
            story_by_id[s["storyid"]] = s
            org_to_storyid[s["OrgId"]] = s["storyid"]
        print(f"  page {pno}: {len(stories)} stories")
    print(f"total stories listed: {total_stories}")

    # --- fetch each article's full text + photo ---
    from PIL import Image
    imgdir = work / "images"
    img_map = {}   # url -> filename
    img_hash = {}  # sha1 of raw bytes -> filename (content dedup)
    img_order = []  # filenames in first-use order (img_N.jpg)
    img_dims = {}  # filename -> original (width, height)
    n_photos = 0
    n_articles = 0
    n_continuations = 0
    n_no_body = 0
    no_body_ids = []       # (page_no, orgid/storyid) of no-body articles (D05)
    failed_story_orgs = [] # story-list articles whose fetch failed (D09)
    failed_scans = []      # page scan URLs that failed to download (D03)
    failed_images = []     # image URLs that failed to store (D04, warn only)

    def store_image(data, keep_full=False):
        """Save image bytes as a JPEG in imgdir, named img_N.jpg in
        first-use order, deduped by content hash. JPEGs at <=2000px wide
        are kept byte-for-byte (full quality, no resize); PNGs (e.g. ads
        from DownloadArticleImg) are converted to JPEG quality 90.
        keep_full=True keeps a JPEG byte-for-byte at any size (used for
        full-page images, which must stay readable when zoomed).
        Returns the stored filename, or None. Records original
        dimensions in img_dims."""
        nonlocal n_photos
        h = hashlib.sha1(data).hexdigest()
        if h in img_hash:
            return img_hash[h]
        try:
            im0 = Image.open(io.BytesIO(data))
            fmt = im0.format
            orig = im0.size
            im = im0.convert("RGB")
        except Exception:
            return None
        fname = f"img_{len(img_order)}.jpg"
        dest = imgdir / fname
        if fmt == "JPEG" and (keep_full or im.size[0] <= 2000):
            dest.write_bytes(data)
        else:
            if im.size[0] > 2000:
                im = im.resize((2000, round(im.size[1] * 2000 / im.size[0])), Image.LANCZOS)
            im.save(dest, "JPEG", quality=90)
        img_hash[h] = fname
        img_order.append(fname)
        img_dims[fname] = orig
        n_photos += 1
        return fname

    def download_img(url, keep_full=False):
        if not url:
            return None
        url = url.replace("\\", "/")
        if url in img_map:
            return img_map[url]
        if url in _CACHE["img"]:
            data = _CACHE["img"][url]
        else:
            try:
                data = fetch(url, binary=True)
            except Exception as e:
                print(f"    !! image failed {url}: {e}")
                if url not in failed_images:
                    failed_images.append(url)
                return None
        stored = store_image(data, keep_full=keep_full)
        if stored:
            img_map[url] = stored
        elif url not in failed_images:
            failed_images.append(url)
        return stored

    def download_picture(oid):
        """Download a page picture via the site's D'load Image endpoint
        (Home/DownloadArticleImg). Returns stored filename or None."""
        url = f"{BASE}/Home/DownloadArticleImg?&StoryId={oid}&ImgType=1"
        if url in img_map:
            return img_map[url]
        if url in _CACHE["img"]:
            data = _CACHE["img"][url]
        else:
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = r.read()
                time.sleep(0.15)
            except Exception as e:
                print(f"    !! picture download failed {oid}: {e}")
                return None
        stored = store_image(data)
        if stored:
            img_map[url] = stored
        return stored

    def clean_headline(raw):
        """Strip HTML from a Headlines entry (some briefs carry it as
        '<p><b>...') and collapse whitespace. Also drops any stray '<'
        or '>' left behind when a tag was cut short (e.g. a headline
        ending in a lone '<'), and a stray leading 'u' artifact the
        feed sometimes puts before a subhead ('<b>u </b>')."""
        if not raw:
            return ""
        t = re.sub(r"<[^>]+>", " ", raw)
        t = t.replace("<", "").replace(">", "")
        t = re.sub(r"\s+", " ", t).strip()
        t = re.sub(r"^u\s+", "", t)
        return t

    def blocks_text(blocks):
        """Normalised plain text of an article's blocks (for overlap
        checks). Strips ** markers and collapses whitespace."""
        parts = []
        for kind, text in blocks:
            if kind in ("p", "h3"):
                parts.append(text.replace("**", ""))
        t = re.sub(r"\s+", " ", " ".join(parts)).strip()
        return re.sub(r"^u\s+", "", t)

    def resolve_headline(story_title, headlines, blocks, head_kicker):
        """Pick the real headline. Returns (headline, kicker, blocks, byline).
        The feed sometimes gives only a short label as the title
        (e.g. 'গোপালগঞ্জ পরিস্থিতি', 'প্রকৃতি', 'ময়মনসিংহ') while the
        real headline is the leading bold paragraph(s) of the body.
        Headlines can also carry [kicker, headline] or [headline, subhead].
        When the headline is taken from the body's leading bold text,
        those paragraphs are removed from the body (and a following
        byline line is pulled out) so the headline is not printed twice."""
        st = clean_headline(story_title or "")
        heads = [clean_headline(h) for h in (headlines or [])]
        heads = [h for h in heads if h]
        # leading bold paragraphs (h3 blocks) at the start of the body
        n_lead = 0
        lead_parts = []
        while n_lead < len(blocks) and blocks[n_lead][0] == "h3":
            lead_parts.append(blocks[n_lead][1].replace("**", "").strip())
            n_lead += 1
        lead_text = re.sub(r"\s+", " ", " ".join(lead_parts)).strip()
        # Case A: real headline is the leading bold text (title is a label,
        # or there is no storyTitle at all, as for extra articles)
        if (lead_text
                and (not st or (len(lead_text.split()) > len(st.split())
                                and len(lead_text) > len(st)))
                and not lead_text.startswith("প্রথম পৃষ্ঠার পর")):
            kicker = st
            if not kicker:
                for h in heads:
                    if h != lead_text:
                        kicker = h
                        break
            rest = blocks[n_lead:]
            byline = None
            if rest and rest[0][0] == "p":
                t = rest[0][1].replace("**", "")
                if len(t) < 80 and ("প্রতিবেদক" in t or "প্রতিনিধি" in t
                                    or "সংবাদদাতা" in t or t.startswith("নিজস্ব")
                                    or "ঢাকা" in t):
                    byline = t
                    rest = rest[1:]
            return lead_text, kicker, rest, byline
        # Case B: headline is the storyTitle (or longest Headlines entry)
        headline = st
        if not headline and heads:
            headline = max(heads, key=len)
        kicker = ""
        for h in heads:
            if h != headline:
                kicker = h
                break
        if not kicker:
            kicker = clean_headline(head_kicker or "")
        return headline, kicker, blocks, None

    def extra_article_ok(headline, body_txt):
        """Decide whether an article found only in the page rectangles
        (not in the story list) is real content worth including.
        Excludes the colophon, ads, page-pointer boxes and bare labels.
        Returns "" when the article is OK, else the rule that rejected
        it (D06: the reason is recorded in report.json so a skip is
        visible instead of silently hidden from the audit)."""
        if len(body_txt) < 20:
            return "body<20"
        if len(body_txt) < 50 and not body_txt.rstrip().endswith("।"):
            return "body<50-no-dari"
        if headline.startswith("পৃষ্ঠা ") and len(body_txt) < 300:
            return "page-pointer"
        if "রেজি. নং" in body_txt:
            return "reg-no"
        if "শিক্ষাবৃত্তি" in body_txt and any(
                w in headline for w in ("বিজ্ঞপ্তি", "আবেদন", "দরখাস্ত", "ফরম", "নির্দেশনা")):
            return "scholarship-notice"
        return ""

    for pg in pages:
        pno = pg["PageNo"]
        pg["articles"] = []
        skipped_orgs = {}  # oid -> {"reason","headline"}: rects
        # deliberately left out (labels, colophon, ads, fragments).
        # Not gaps, so the audit ignores them — but they ARE recorded
        # in report.json ("skipped") so nothing is silently dropped.
        used_pic_ids = set()
        # page rectangles first: they list EVERY clickable item, including
        # articles the story feed omits (e.g. the main sports story and
        # the সংক্ষেপে briefs). They also give each article's on-page
        # position, so articles can be ordered left-to-right as printed.
        try:
            rects = get_rects(pg["PageId"])
        except Exception as e:
            print(f"  !! rects failed {pg['PageId']}: {e}")
            rects = []
        pos_by_org = {}
        for o in rects:
            if o.get("ObjectType") == 2 and o.get("OrgId"):
                pos_by_org[o["OrgId"]] = (o.get("Rect_Top") or 0,
                                          o.get("Rect_Left") or 0)
        story_orgs = {s["OrgId"] for s in pg["stories"]}
        for s in pg["stories"]:
            if s["storyid"] in consumed_as_continuation:
                continue
            try:
                art = get_article(s["OrgId"])
            except Exception as e:
                print(f"  !! article fetch failed {s['OrgId']}: {e}")
                failed_story_orgs.append(s["OrgId"])
                continue
            sc = (art.get("StoryContent") or [{}])[0]
            headlines = sc.get("Headlines") or []
            body_html = sc.get("Body") or ""
            blocks, byline = parse_body(body_html)
            if not blocks:
                n_no_body += 1
                no_body_ids.append((pno, s["OrgId"], s.get("storyTitle") or ""))
            # real headline: storyTitle, a Headlines entry, or the body's
            # leading bold text when the title is only a short label
            headline, kicker, blocks, lead_byline = resolve_headline(
                s.get("storyTitle") or "", headlines, blocks,
                art.get("HeadKicker") or "")
            if lead_byline and not byline:
                byline = lead_byline
            # continuation?
            linked_id = art.get("LinkedStoryId") or 0
            if linked_id:
                try:
                    linked = get_linked(linked_id)
                    lsc = (linked.get("StoryContent") or [{}])[0]
                    lblocks, _ = parse_body(lsc.get("Body") or "")
                    if lblocks:
                        lblocks = strip_cont_lead(lblocks)
                        blocks.extend(lblocks)
                        n_continuations += 1
                    consumed_as_continuation.add(linked_id)
                    # continuation's own photos, kept with its text
                    for fn, _cap in article_photos(linked, None, used_pic_ids):
                        blocks.append(("img", fn))
                except Exception as e:
                    print(f"  !! continuation fetch failed {linked_id}: {e}")
            # photos: the article's own downloaded photos, separate from text
            imgs = article_photos(art, s, used_pic_ids)
            caption = (art.get("Caption") or "").strip()
            byline = byline or (art.get("Byline") or "").strip() or None
            # continuation? Body starting with "প্রথম পৃষ্ঠার পর"
            is_cont = False
            if blocks:
                first_txt = blocks[0][1].replace("**", "").strip()
                is_cont = first_txt.startswith("প্রথম পৃষ্ঠার পর")
            pg["articles"].append({
                "headline": headline,
                "kicker": kicker,
                "byline": byline,
                "blocks": blocks,
                "body_text": blocks_text(blocks),
                "imgs": imgs,
                "caption": caption,
                "storyid": s["storyid"],
                "orgid": s["OrgId"],
                "is_cont": is_cont,
            })
            n_articles += 1
        # extra articles: article rectangles NOT in the story feed.
        # These are real stories the feed skips (main sports story,
        # সংক্ষেপে briefs, weather box, ...). Fetch them the same way.
        n_extra = 0
        for o in rects:
            if o.get("ObjectType") != 2:
                continue
            oid = o.get("OrgId")
            if not oid or oid in story_orgs:
                continue
            try:
                art = get_article(oid)
            except Exception as e:
                print(f"  !! extra article fetch failed {oid}: {e}")
                continue
            sc = (art.get("StoryContent") or [{}])[0]
            headlines = sc.get("Headlines") or []
            body_html = sc.get("Body") or ""
            body_txt = re.sub(r"<[^>]+>", " ", body_html)
            body_txt = re.sub(r"\s+", " ", body_txt).strip()
            blocks, byline = parse_body(body_html)
            if not blocks:
                n_no_body += 1
                no_body_ids.append((pno, oid, ""))  # headline not yet resolved here
            # real headline (extra articles have no storyTitle, so this
            # picks from Headlines or the body's leading bold text)
            headline, kicker, blocks, lead_byline = resolve_headline(
                "", headlines, blocks, art.get("HeadKicker") or "")
            if lead_byline and not byline:
                byline = lead_byline
            if not headline:
                # briefs carry the headline as the first bold line of the body
                headline = body_txt.split("।")[0].strip()[:80]
                headline = re.sub(r"^u\s+", "", headline)
            # fragment check: some rects are a sub-section of an article
            # already on this page (e.g. a pull-quote box repeating a
            # paragraph). Drop only when the extra's ENTIRE text already
            # appears inside an existing article (D08: the old 80-char
            # prefix probe also dropped a genuine brief that merely
            # quoted the same lead — a distinct brief continues
            # differently, so full-text containment is the safe test).
            # Short items (<=120 chars) keep the old opening-match test:
            # a "brief" that short sharing its whole opening with
            # another article on the same page is, in practice, the
            # same item.
            extra_txt = blocks_text(blocks)
            is_fragment = False
            frag_reason = ""
            if len(extra_txt) > 60:
                for a in pg["articles"]:
                    body = a.get("body_text", "")
                    if not body:
                        continue
                    if extra_txt in body:
                        is_fragment = True
                        frag_reason = "fragment"
                        break
                    if len(extra_txt) <= 120 and extra_txt[:80] in body:
                        is_fragment = True
                        frag_reason = "fragment-short"
                        break
            if is_fragment:
                print(f"  -- extra skipped ({oid}): fragment of an existing article: {headline[:40]}")
                skipped_orgs[oid] = {"reason": frag_reason,
                                     "headline": headline}
                continue
            skip_reason = extra_article_ok(headline, body_txt)
            if skip_reason:
                print(f"  -- extra skipped ({oid}): {headline[:40]}")
                skipped_orgs[oid] = {"reason": skip_reason,
                                     "headline": headline}
                continue
            linked_id = art.get("LinkedStoryId") or 0
            if linked_id:
                try:
                    linked = get_linked(linked_id)
                    lsc = (linked.get("StoryContent") or [{}])[0]
                    lblocks, _ = parse_body(lsc.get("Body") or "")
                    if lblocks:
                        lblocks = strip_cont_lead(lblocks)
                        blocks.extend(lblocks)
                        n_continuations += 1
                    consumed_as_continuation.add(linked_id)
                    for fn, _cap in article_photos(linked, None, used_pic_ids):
                        blocks.append(("img", fn))
                except Exception as e:
                    print(f"  !! extra continuation failed {linked_id}: {e}")
            imgs = article_photos(art, None, used_pic_ids)
            caption = (art.get("Caption") or "").strip()
            byline = byline or (art.get("Byline") or "").strip() or None
            is_cont = False
            if blocks:
                first_txt = blocks[0][1].replace("**", "").strip()
                is_cont = first_txt.startswith("প্রথম পৃষ্ঠার পর")
            pg["articles"].append({
                "headline": headline,
                "kicker": kicker,
                "byline": byline,
                "blocks": blocks,
                "body_text": blocks_text(blocks),
                "imgs": imgs,
                "caption": caption,
                "storyid": o.get("ObjectId"),
                "orgid": oid,
                "is_cont": is_cont,
            })
            n_articles += 1
            n_extra += 1
            print(f"  ++ extra article on page {pno}: {headline}")
        # order articles by their on-page position (top, then left),
        # so the reading order matches the printed page.
        pg["articles"].sort(
            key=lambda a: pos_by_org.get(a.get("orgid"), (9999, 9999)))
        # standalone page pictures (ads, photo features): ObjectType 4,
        # not linked to any story, not already an article photo, and big
        # enough to be real content (not a header strip).
        pg["extras"] = []
        standalone = []
        for o in rects:
            if o.get("ObjectType") != 4:
                continue
            if (o.get("RelatedStoryID") or 0) != 0:
                continue
            if o.get("ObjectId") in used_pic_ids:
                continue
            if (o.get("Area") or 0) < 8000:
                continue
            standalone.append(o)
        standalone.sort(key=lambda o: (o.get("Rect_Top") or 0, o.get("Rect_Left") or 0))
        for o in standalone:
            fn = download_picture(o["ObjectId"])
            if fn:
                pg["extras"].append(fn)
                used_pic_ids.add(o["ObjectId"])
        # --- completeness audit (the A-Z check) ---
        # Every clickable item on the printed page is a rectangle.
        # Record which article/picture rectangles did NOT make it into
        # the EPUB, so a real gap is visible instead of silent.
        included_orgs = {a.get("orgid") for a in pg["articles"] if a.get("orgid")}
        included_pics = set(used_pic_ids)
        audit = {"missing_articles": [], "missing_pictures": []}
        for o in rects:
            if o.get("ObjectType") == 2:
                oid = o.get("OrgId")
                sid = org_to_storyid.get(oid) if oid else None
                if oid and oid not in included_orgs and sid not in consumed_as_continuation and oid not in skipped_orgs:
                    audit["missing_articles"].append({
                        "orgid": oid,
                        "top": o.get("Rect_Top"), "left": o.get("Rect_Left")})
            elif o.get("ObjectType") == 4:
                if (o.get("RelatedStoryID") or 0) == 0 and (o.get("Area") or 0) >= 8000:
                    if o.get("ObjectId") not in included_pics:
                        audit["missing_pictures"].append({
                            "objectid": o.get("ObjectId"),
                            "area": o.get("Area"),
                            "top": o.get("Rect_Top"), "left": o.get("Rect_Left")})
        pg["audit"] = audit
        pg["skipped"] = [{"orgid": oid, **info}
                         for oid, info in skipped_orgs.items()]
        if audit["missing_articles"] or audit["missing_pictures"]:
            print(f"  !! page {pno} audit: {len(audit['missing_articles'])} article rects, "
                  f"{len(audit['missing_pictures'])} picture rects not in EPUB")
        print(f"  page {pno}: {len(pg['articles'])} articles with text "
              f"({n_extra} extra), "
              f"{len(pg['extras'])} standalone pictures")
    print(f"articles: {n_articles}, continuations joined: {n_continuations}, "
          f"no-body: {n_no_body}, photos: {n_photos}")

    # --- join continuations into their parent articles ---
    # A continuation's Body starts with "প্রথম পৃষ্ঠার পর" and its headline
    # matches (or is a prefix of) the parent article's headline on an
    # earlier page. Without this, front-page stories end mid-sentence.
    def norm_head(h):
        h = (h or "").strip()
        h = re.sub(r"^‘[^’]*’\s*", "", h)   # drop leading quoted kicker
        h = re.sub(r"\s+", " ", h).strip()
        return h

    def match_parent(cont_head):
        ch = norm_head(cont_head)
        if len(ch) < 8:
            return None
        best = None
        for pi, pg in enumerate(pages):
            for ai, a in enumerate(pg["articles"]):
                if a.get("is_cont"):
                    continue
                ph = norm_head(a["headline"])
                if not ph:
                    continue
                if (ph == ch or ph.startswith(ch) or ch.startswith(ph)
                        or (len(ch) >= 15 and ch in ph)
                        or (len(ph) >= 15 and ph in ch)):
                    score = min(len(ph), len(ch))
                    if best is None or score > best[0]:
                        best = (score, pi, ai)
        return (best[1], best[2]) if best else None

    n_joined = 0
    for pi, pg in enumerate(pages):
        kept = []
        for a in pg["articles"]:
            if not a.get("is_cont"):
                kept.append(a)
                continue
            parent = match_parent(a["headline"])
            if parent is None or parent[0] >= pi:
                kept.append(a)   # no earlier parent found: keep standalone
                continue
            ppi, pai = parent
            par = pages[ppi]["articles"][pai]
            par["blocks"].extend(strip_cont_lead(a["blocks"]))
            for fn, _cap in a.get("imgs", []):
                par["blocks"].append(("img", fn))
            n_joined += 1
        pg["articles"] = kept
    print(f"continuations joined by headline: {n_joined}")
    total_articles = sum(len(pg["articles"]) for pg in pages)

    # --- dedupe: the same story is sometimes listed on two pages
    # (e.g. one story on both page-6 pages). Keep the first occurrence
    # only, so the book has no repeated article. ---
    # (--no-dedupe keeps them: regional-only builds need the regional
    # page's own copies, which reprint the common page's articles.)
    seen_heads = set()
    seen_head_page = {}  # dedupe key -> PageNo of the kept copy (D07)
    dupes_dropped = []  # identities of dropped copies (D07)
    n_dupes = 0
    if args.no_dedupe:
        print("dedupe disabled (--no-dedupe)")
    else:
        for pg in pages:
            kept = []
            for a in pg["articles"]:
                # D07: dedupe key is headline + first 200 chars of
                # body, not headline alone — two different stories
                # sharing one headline keep both; a true dupe (same
                # story on two pages) has the same headline AND the
                # same lead. Record every drop with its identity.
                key = re.sub(r"\s+", " ", (a["headline"] or "")).strip()
                if key:
                    body_start = re.sub(
                        r"\s+", " ",
                        (a.get("body_text") or "")).strip()[:200]
                    key = (key, body_start)
                if key and key in seen_heads:
                    n_dupes += 1
                    print(f"  dupe dropped: {a['headline']}")
                    dupes_dropped.append({
                        "page": pg["PageNo"],
                        "orgid": a.get("orgid"),
                        "headline": a["headline"],
                        "body_len": len(a.get("body_text") or ""),
                        "kept_page": seen_head_page.get(key)})
                    continue
                if key:
                    seen_heads.add(key)
                    seen_head_page[key] = pg["PageNo"]
                kept.append(a)
            pg["articles"] = kept
    print(f"duplicate articles dropped: {n_dupes}")
    total_articles = sum(len(pg["articles"]) for pg in pages)

    # --- build EPUB, one file per article (Kindle-fluent format) ---
    # EPUB/content.opf, nav.xhtml, toc.ncx, style/main.css,
    # images/img_N.jpg + scan_N.jpg + cover.jpg,
    # p<NN>_<MM>.xhtml, p<NN>_ph.xhtml, scans.xhtml, cover.xhtml
    epubdir = work / "epub"
    odir = epubdir / "EPUB"
    (odir / "images").mkdir(parents=True, exist_ok=True)
    (odir / "style").mkdir(parents=True, exist_ok=True)
    (epubdir / "META-INF").mkdir(parents=True, exist_ok=True)
    (odir / "style" / "main.css").write_text(CSS, encoding="utf-8")
    book_id = f"prothom-alo-{edate_str.replace('/', '-')}"
    epub_title = f"প্রথম আলো — {bn_date}"
    used_imgs = set()  # image filenames actually referenced by a file

    def xhtml_head(title_text):
        return ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<!DOCTYPE html>\n"
                "<html xmlns=\"http://www.w3.org/1999/xhtml\" "
                "xmlns:epub=\"http://www.idpf.org/2007/ops\" "
                "lang=\"bn\" xml:lang=\"bn\">\n<head>"
                f"<meta charset=\"utf-8\"/><title>{esc(title_text)}</title>"
                "<link rel=\"stylesheet\" type=\"text/css\" href=\"style/main.css\"/></head>\n<body>\n")

    def img_div(fname, caption=""):
        s = f"    <div class=\"fig\"><img src=\"images/{fname}\" alt=\"ছবি\"/>"
        if caption:
            s += f"<p class=\"caption\">{esc(caption)}</p>"
        return s + "</div>\n"

    def section_label(pg):
        """'পৃষ্ঠা ১ · প্রথম পাতা' — printed page number + section."""
        section = pg.get("section_label", "")
        pno = pg["PageNo"]
        if not section or section.startswith("পৃষ্ঠা"):
            return f"পৃষ্ঠা {bn_num(int(pno))}"
        return f"পৃষ্ঠা {bn_num(int(pno))} · {section}"

    def article_body(a):
        """Body paragraphs. Subheads are <h2>; continuations are
        merged in seamlessly (no rule, no lead-in). Any leading
        'প্রথম পৃষ্ঠার পর' marker left on an un-joined continuation
        is dropped here so it never prints as a stray heading."""
        blocks = strip_cont_lead(a["blocks"])
        out = []
        for kind, text in blocks:
            if kind == "h3":
                out.append(f"<h2>{bold_html(text)}</h2>")
            elif kind == "img":
                used_imgs.add(text)
                out.append(img_div(text))
            elif text == "—":
                continue
            else:
                for para in text.split("\n"):
                    para = para.strip()
                    if para:
                        out.append(f"<p>{bold_html(para)}</p>")
        return "\n".join(out)

    def article_file(a, pg, nn, idx):
        label = section_label(pg)
        parts = [xhtml_head(a["headline"])]
        parts.append(f"<p class=\"section\">{esc(label)}</p>\n")
        parts.append(f"<h1>{esc(a['headline'])}</h1>\n")
        if a.get("kicker"):
            parts.append(f"<p class=\"kicker\">{esc(a['kicker'])}</p>\n")
        if a.get("byline"):
            parts.append(f"<p class=\"reporter\">{esc(a['byline'])}</p>\n")
        for fname, cap in a.get("imgs", []):
            used_imgs.add(fname)
            parts.append(img_div(fname, cap or a.get("caption", "")))
        parts.append(article_body(a) + "\n")
        parts.append("</body>\n</html>\n")
        fname = f"p{nn:02d}_{idx:02d}.xhtml"
        (odir / fname).write_text("".join(parts), encoding="utf-8")
        return fname

    def page_ph_file(fns, pg, nn):
        """One file per page holding all its standalone pictures."""
        label = section_label(pg)
        parts = [xhtml_head(f"ছবি — {label}")]
        parts.append(f"<p class=\"section\">{esc(label)}</p>\n")
        parts.append("<h1>ছবি</h1>\n")
        for fn in fns:
            used_imgs.add(fn)
            parts.append(img_div(fn))
        parts.append("</body>\n</html>\n")
        fname = f"p{nn:02d}_ph.xhtml"
        (odir / fname).write_text("".join(parts), encoding="utf-8")
        return fname

    def store_resized(data, name, max_w):
        """Save image bytes resized to max_w (JPEG q90) under `name`.
        Used for the page scans (1400w) and the cover (1200w).
        Each is stored once, so no content dedup here."""
        try:
            im0 = Image.open(io.BytesIO(data))
            orig = im0.size
            im = im0.convert("RGB")
        except Exception:
            return None
        if im.size[0] > max_w:
            im = im.resize((max_w, round(im.size[1] * max_w / im.size[0])), Image.LANCZOS)
        dest = imgdir / name
        im.save(dest, "JPEG", quality=90)
        img_order.append(name)
        img_dims[name] = orig
        return name

    # --- one file per article / one photo file per page, in order ---
    chapters = []    # (file, title) in spine order
    nav_groups = []  # (group label, [(file, title)], first file)
    total_articles = 0
    total_extras = 0
    scan_files = []  # (printed pno, scan filename) in page order
    for pi, pg in enumerate(pages):
        nn = pi + 1
        pno = pg["PageNo"]
        section = (sections.get(str(pg["PageId"]))
                   or sections.get(pno)
                   or pg.get("Section")
                   or f"পৃষ্ঠা {bn_num(int(pno))}")
        pg["section_label"] = section
        label = section_label(pg)
        items = []
        for j, a in enumerate(pg["articles"]):
            fn = article_file(a, pg, nn, j + 1)
            chapters.append((fn, a["headline"]))
            items.append((fn, a["headline"]))
            total_articles += 1
        ph = None
        if pg.get("extras"):
            ph = page_ph_file(pg["extras"], pg, nn)
            chapters.append((ph, "ছবি"))
            items.append((ph, "ছবি"))
            total_extras += len(pg["extras"])
        # full-page scan for scans.xhtml (1400w, Kindle-friendly)
        full_url = (pg.get("HR") or "").replace("_mr.jpg", ".jpg")
        if full_url:
            try:
                data = _CACHE["img"].get(full_url) or fetch(full_url, binary=True)
                sname = f"scan_{len(img_order)}.jpg"
                stored = store_resized(data, sname, 1400)
                if stored:
                    used_imgs.add(stored)
                    scan_files.append((pno, stored))
            except Exception as e:
                print(f"    !! page scan failed {full_url}: {e}")
                failed_scans.append(full_url)
        first = items[0][0] if items else None
        nav_groups.append((label, items, first))

    # --- scans.xhtml: all printed pages, at the end of the book ---
    scan_parts = [xhtml_head("ছাপা পাতার প্রতিলিপি")]
    scan_parts.append("<h1>ছাপা পাতার প্রতিলিপি</h1>\n")
    scan_parts.append("<p>ছাপা সংস্করণের প্রতিটি পাতার ছবি। জুম করে পড়ুন।</p>\n")
    for pno, sfn in scan_files:
        used_imgs.add(sfn)
        scan_parts.append(f"    <div class=\"fig\"><p class=\"caption\">পৃষ্ঠা {bn_num(int(pno))}</p>"
                          f"<img src=\"images/{sfn}\" alt=\"পৃষ্ঠা {bn_num(int(pno))}\"/></div>\n")
    scan_parts.append("</body>\n</html>\n")
    (odir / "scans.xhtml").write_text("".join(scan_parts), encoding="utf-8")
    chapters.append(("scans.xhtml", "ছাপা পাতার প্রতিলিপি"))

    # --- cover: the front page as the book cover (1200w) ---
    cover_fn = None
    if pages:
        full_url = (pages[0].get("HR") or "").replace("_mr.jpg", ".jpg")
        if full_url:
            try:
                data = _CACHE["img"].get(full_url) or fetch(full_url, binary=True)
                cover_fn = store_resized(data, "cover.jpg", 1200)
                if cover_fn:
                    used_imgs.add(cover_fn)
            except Exception as e:
                print(f"    !! cover failed: {e}")
                failed_images.append(full_url)
    if cover_fn:
        cover_parts = [xhtml_head("প্রথম আলো")]
        cover_parts.append(f"    <div style=\"text-align:center\"><img src=\"images/{cover_fn}\" alt=\"{esc(epub_title)}\" style=\"max-width:100%;height:auto\"/></div>\n")
        cover_parts.append("</body>\n</html>\n")
        (odir / "cover.xhtml").write_text("".join(cover_parts), encoding="utf-8")

    first_article = next((fn for fn, _t in chapters if fn.startswith("p") and "_ph" not in fn and fn != "scans.xhtml"), None)

    # --- nav: সূচিপত্র, grouped by page, groups are links ---
    nav_lis = []
    for group_label, items, first in nav_groups:
        if not first:
            continue
        sub = "".join(f'\n<li><a href="{fn}">{esc(t)}</a></li>' for fn, t in items)
        nav_lis.append(f'<li><a href="{first}">{esc(group_label)}</a>\n<ol style="list-style:none">{sub}\n</ol></li>')
    # scans group, at the end, with a nested self-link
    nav_lis.append('<li><a href="scans.xhtml">ছাপা পাতার প্রতিলিপি</a>\n<ol style="list-style:none">\n<li><a href="scans.xhtml">ছাপা পাতার প্রতিলিপি</a></li>\n</ol></li>')
    landmarks = ""
    if cover_fn:
        landmarks += '<li><a epub:type="cover" href="cover.xhtml">কভার</a></li>'
    if first_article:
        landmarks += f'<li><a epub:type="bodymatter" href="{first_article}">শুরু</a></li>'
    nav = ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<!DOCTYPE html>\n"
           "<html xmlns=\"http://www.w3.org/1999/xhtml\" xmlns:epub=\"http://www.idpf.org/2007/ops\" lang=\"bn\" xml:lang=\"bn\">\n"
           "<head><meta charset=\"utf-8\"/><title>সূচিপত্র</title>"
           "<link rel=\"stylesheet\" type=\"text/css\" href=\"style/main.css\"/></head>\n<body>\n"
           "<h1>সূচিপত্র</h1>\n"
           "<nav epub:type=\"toc\" id=\"toc\"><ol class=\"toc\" style=\"list-style:none;padding:0\">\n"
           + "\n".join(nav_lis) + "\n</ol></nav>\n"
           f"<nav epub:type=\"landmarks\" hidden=\"hidden\"><ol>{landmarks}</ol></nav>\n"
           "</body>\n</html>\n")
    (odir / "nav.xhtml").write_text(nav, encoding="utf-8")

    # --- NCX: 2-level (page groups + articles), cover first ---
    # D14: stable book UUID — uuid4() made every rebuild of the same
    # edition unidentifiable. uuid5 over edition+date is deterministic.
    import uuid
    book_uuid = str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"prothomalo-epaper:{args.edition}:{edate.isoformat()}"))
    ncx_pts, po = [], 1
    if cover_fn:
        ncx_pts.append(f'<navPoint id="n{po}" playOrder="{po}"><navLabel><text>কভার</text></navLabel><content src="cover.xhtml"/></navPoint>')
        po += 1
    for group_label, items, first in nav_groups:
        if not first:
            continue
        page_po = po
        po += 1
        sub = ""
        for fn, t in items:
            sub += (f'<navPoint id="n{po}" playOrder="{po}"><navLabel><text>{esc(t)}</text></navLabel>'
                    f'<content src="{fn}"/></navPoint>')
            po += 1
        ncx_pts.append(f'<navPoint id="g{page_po}" playOrder="{page_po}"><navLabel><text>{esc(group_label)}</text></navLabel>'
                       f'<content src="{first}"/>{sub}</navPoint>')
    scans_po = po
    po += 1
    ncx_pts.append(f'<navPoint id="g{scans_po}" playOrder="{scans_po}"><navLabel><text>ছাপা পাতার প্রতিলিপি</text></navLabel>'
                   f'<content src="scans.xhtml"/>'
                   f'<navPoint id="n{po}" playOrder="{po}"><navLabel><text>ছাপা পাতার প্রতিলিপি</text></navLabel>'
                   f'<content src="scans.xhtml"/></navPoint></navPoint>')
    ncx = ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
           "<ncx xmlns=\"http://www.daisy.org/z3986/2005/ncx/\" version=\"2005-1\">\n<head>"
           f"<meta name=\"dtb:uid\" content=\"urn:uuid:{book_uuid}\"/><meta name=\"dtb:depth\" content=\"2\"/>"
           "<meta name=\"dtb:totalPageCount\" content=\"0\"/><meta name=\"dtb:maxPageNumber\" content=\"0\"/></head>\n"
           f"<docTitle><text>{esc(epub_title)}</text></docTitle>\n<navMap>{''.join(ncx_pts)}</navMap>\n</ncx>\n")
    (odir / "toc.ncx").write_text(ncx, encoding="utf-8")

    # --- OPF: cover, nav, chapters, scans, images; spine cover first ---
    manifest = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="css" href="style/main.css" media-type="text/css"/>',
                '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>']
    spine = []
    if cover_fn:
        manifest.append('<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>')
        manifest.append('<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>')
        spine.append('<itemref idref="cover"/>')
    spine.append('<itemref idref="nav"/>')
    for i, (fn, _t) in enumerate(chapters):
        cid = "c_" + fn[:-6].replace(".", "_")
        manifest.append(f'<item id="{cid}" href="{fn}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="{cid}"/>')
    epub_imgs = [img for img in img_order if img in used_imgs]
    for img in epub_imgs:
        iid = "i_" + img[:-4].replace(".", "_")
        manifest.append(f'<item id="{iid}" href="images/{img}" media-type="image/jpeg"/>')
    # copy images into EPUB/images (only those actually referenced;
    # filtered-out slivers stay out of the file entirely)
    import shutil
    for img in epub_imgs:
        shutil.copy(imgdir / img, odir / "images" / img)
    mod = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    guide = ""
    if cover_fn:
        guide += '<reference type="cover" title="কভার" href="cover.xhtml"/>'
    guide += '<reference type="toc" title="সূচিপত্র" href="nav.xhtml"/>'
    if first_article:
        guide += f'<reference type="text" title="শুরু" href="{first_article}"/>'
    opf = ("<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
           "<package xmlns=\"http://www.idpf.org/2007/opf\" unique-identifier=\"bookid\" version=\"3.0\">\n"
           "  <metadata xmlns:dc=\"http://purl.org/dc/elements/1.1/\">\n"
           f"    <dc:identifier id=\"bookid\">urn:uuid:{book_uuid}</dc:identifier>\n"
           f"    <dc:title>{esc(epub_title)}</dc:title>"
           "<dc:creator>প্রথম আলো</dc:creator><dc:publisher>Prothom Alo</dc:publisher>"
           "<dc:language>bn</dc:language>"
           f"<dc:date>{edate.strftime('%Y-%m-%d')}</dc:date>\n"
           f"    <meta property=\"dcterms:modified\">{mod}</meta>"
           + ('<meta name="cover" content="cover-image"/>' if cover_fn else "") +
           "\n  </metadata>\n"
           f"  <manifest>\n    {''.join(manifest)}\n  </manifest>\n"
           f"  <spine toc=\"ncx\">\n    {''.join(spine)}\n  </spine>\n"
           f"  <guide>{guide}</guide>\n"
           "</package>\n")
    (odir / "content.opf").write_text(opf, encoding="utf-8")
    (epubdir / "META-INF" / "container.xml").write_text(
        "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
        "<container version=\"1.0\" xmlns=\"urn:oasis:names:tc:opendocument:xmlns:container\">\n"
        "<rootfiles><rootfile full-path=\"EPUB/content.opf\" media-type=\"application/oebps-package+xml\"/></rootfiles>\n"
        "</container>\n", encoding="utf-8")

    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for p in sorted(epubdir.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(epubdir).as_posix(), compress_type=zipfile.ZIP_DEFLATED)
    print(f"EPUB written: {out} ({out.stat().st_size // 1024} KB)")

    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert names[0] == "mimetype"
        assert "META-INF/container.xml" in names and "EPUB/content.opf" in names and "EPUB/toc.ncx" in names
        for n in names:
            if n.endswith((".xhtml", ".opf", ".ncx")):
                ET.fromstring(z.read(n))
        print(f"files in epub: {len(names)}; all XML well-formed OK")
    print(f"pages: {len(pages)}, articles: {total_articles}, photos embedded: {len(epub_imgs)}, standalone pictures: {total_extras}, scans: {len(scan_files)}, dupes dropped: {n_dupes}")

    report = {"date": edate_str, "title": title, "masthead": masthead,
              "edition": args.edition, "edition_name": args.edition_name,
              "pages": len(pages), "articles": total_articles,
              "photos": len(epub_imgs), "extras": total_extras,
              "scans": len(scan_files), "dupes": n_dupes,
              "dupes_dropped": dupes_dropped,
              "continuations": n_continuations + n_joined,
              "no_body": n_no_body, "no_body_ids": no_body_ids,
              "skipped": [{"page": pg["PageNo"], **s}
                          for pg in pages for s in pg.get("skipped", [])],
              "failed_stories": failed_story_orgs,
              "failed_scans": failed_scans,
              "failed_images": failed_images,
              "prefetch_failed": prefetch_failed,
              "out": str(out),
              "audit": {str(pg["PageId"]): pg.get("audit", {}) for pg in pages}}
    (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    # --- delivery gate (D01): the A-Z audit used to be print-only and
    # the builder exited 0 even with missing articles, so the cron's
    # step-3 "gate" was a manual instruction nobody could enforce.
    # Failed images are warn-only (the photo still shows in the scans);
    # missing text / missing scans fail the run.
    gate_bad = {k: v for k, v in report["audit"].items()
                if v.get("missing_articles") or v.get("missing_pictures")}
    if gate_bad or failed_story_orgs or failed_scans:
        print(f"GATE FAILED: audit gaps on {sorted(gate_bad)}; "
              f"failed stories {failed_story_orgs}; "
              f"failed scans {failed_scans}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
