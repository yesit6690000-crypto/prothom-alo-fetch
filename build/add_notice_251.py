#!/usr/bin/env python3
"""Adds the styled "পাঠকের প্রতি বার্তা" page into the middle of an EPUB.
Usage: python3 add_notice.py input.epub output.epub [spine-id-to-insert-before]
Images are copied byte-for-byte (stored, not recompressed)."""
import os, re, sys, zipfile

URL = "https://t.me/+xm4tgEmJ0AgxYTQ1"
TITLE = "পাঠকের প্রতি বার্তা"

PAGE = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="bn" xml:lang="bn">
<head><meta charset="utf-8"/><title>{TITLE}</title><link rel="stylesheet" type="text/css" href="style/main.css"/></head>
<body class="plain">
<p class="kicker">★ ★ ★ বিশেষ ঘোষণা ★ ★ ★</p>
<h1>{TITLE}</h1>
<hr class="orn"/>
<div class="notice">
<p class="nt-hello">হ্যালো সুপ্রিয় পাঠক,</p>
<p class="nt-body">আমার কাছে বাংলাদেশের সকল প্রকাশনীর নতুন বই এর ও পিডিএফ/ ইপাব রয়েছে।</p>
<p class="nt-label">Telegram Group For Regular New Epub updates:</p>
<p class="nt-btn"><a href="{URL}">✈ Join Telegram Group</a></p>
<p class="nt-url"><a href="{URL}">{URL}</a></p>
<p class="nt-thanks">ধন্যবাদ 🤍</p>
</div>
</body>
</html>
'''

CSS = '''
/* ---- reader notice ---- */
div.notice { border: 3px solid #8a1f1f; background-color: #fff6e0; color: #000; margin: 1.2em 0; padding: 1.2em 0.8em; text-align: center; page-break-inside: avoid; }
div.notice p { text-indent: 0; text-align: center; margin: 0.7em 0; color: #000; }
p.nt-hello { font-size: 1.6em; font-weight: bold; color: #8a1f1f; }
p.nt-body { font-size: 1.2em; font-weight: bold; line-height: 1.6; }
p.nt-label { font-size: 1.05em; font-weight: bold; margin-top: 1.2em; }
p.nt-btn { margin: 1em 0; }
p.nt-btn a { display: block; background-color: #229ED9; color: #fff; text-decoration: none; font-weight: bold; font-size: 1.3em; padding: 0.6em 0.4em; border: 2px solid #0b6fa0; }
p.nt-url { font-size: 0.85em; }
p.nt-url a { color: #0b4f9e; text-decoration: underline; }
p.nt-thanks { font-size: 1.5em; font-weight: bold; color: #8a1f1f; margin-top: 1em; }
'''

def main(src, dst):
    # D24: same file in and out truncates the input to an empty zip
    # (seen on the Boom 75th). The cron prose says "never do this";
    # the script itself must refuse, because prose is not a guard.
    if os.path.abspath(src) == os.path.abspath(dst):
        raise SystemExit("refusing: input and output are the same file "
                         "(would truncate the EPUB to an empty zip)")
    zi = zipfile.ZipFile(src)
    opf_name = re.search(r'full-path="([^"]+)"', zi.read("META-INF/container.xml").decode()).group(1)
    base = opf_name.rsplit("/", 1)[0] + "/" if "/" in opf_name else ""
    opf = zi.read(opf_name).decode("utf8")
    spine = re.findall(r'<itemref idref="([^"]+)"', opf)
    # insert before this spine item (default: the comics chapter if present, else the middle item)
    mid = sys.argv[3] if len(sys.argv) > 3 else ("c_comic-chandra" if "c_comic-chandra" in spine else spine[len(spine) // 2])
    # D23: no idempotency — a second run adds a duplicate c_notice
    # manifest id and a duplicate spine entry (invalid EPUB).
    if 'id="c_notice"' in opf or "notice.xhtml" in zi.namelist():
        raise SystemExit("notice page already present in this EPUB; "
                         "refusing to add it a second time")
    # D22: the nav / NCX insertions used to be conditional no-ops
    # (missing anchor = silently no entry) while the script still
    # exited 0. Validate BEFORE opening the output zip, so a miss
    # fails loudly instead of shipping a half-added notice.
    if mid not in spine:
        raise SystemExit(f"spine item to insert before not found: {mid!r}")
    mid_href = re.search(rf'<item id="{mid}" href="([^"]+)"', opf).group(1)
    # D25 (2 Dec 2026): digest items link with fragments in nav/NCX
    # (e.g. d08.xhtml#s1), so the anchor must match the bare href OR
    # href + "#" + fragment. Plain hrefs match exactly as before.
    anchor = re.escape(mid_href) + r"(?:#[^\"]*)?"
    nav = zi.read(base + "nav.xhtml").decode("utf8")
    if not re.search(rf'<li><a href="{anchor}">', nav):
        raise SystemExit(f"notice anchor not found in nav.xhtml: {mid_href!r}")
    ncx = zi.read(base + "toc.ncx").decode("utf8")
    if not re.search(rf'<content src="{anchor}"', ncx):
        raise SystemExit(f"notice anchor not found in toc.ncx: {mid_href!r}")

    opf = opf.replace("</manifest>", '<item id="c_notice" href="notice.xhtml" media-type="application/xhtml+xml"/>\n</manifest>', 1)
    opf = opf.replace(f'<itemref idref="{mid}"/>', f'<itemref idref="c_notice"/>\n<itemref idref="{mid}"/>', 1)
    mid_href = re.search(rf'<item id="{mid}" href="([^"]+)"', opf).group(1)

    def edit(name, data):
        if name == opf_name:
            return opf.encode("utf8")
        if name == base + "nav.xhtml":
            t = data.decode("utf8")
            m = re.search(rf'(<li><a href="{anchor}">)', t)
            if m:
                t = t[:m.start()] + f'<li><a href="notice.xhtml">{TITLE}</a></li>\n' + t[m.start():]
            return t.encode("utf8")
        if name == base + "toc.ncx":
            t = data.decode("utf8")
            m = re.search(rf'<navPoint id="[^"]+" playOrder="\d+"><navLabel><text>[^<]*</text></navLabel><content src="{anchor}"', t)
            if m:
                t = t[:m.start()] + f'<navPoint id="nnotice" playOrder="0"><navLabel><text>{TITLE}</text></navLabel><content src="notice.xhtml"/></navPoint>\n' + t[m.start():]
                n = [0]
                def num(_):
                    n[0] += 1
                    return f'playOrder="{n[0]}"'
                t = re.sub(r'playOrder="\d+"', num, t)
            return t.encode("utf8")
        if name == base + "style/main.css":
            return data + CSS.encode("utf8")
        return data

    with zipfile.ZipFile(dst, "w") as zo:
        for i in zi.infolist():
            zinfo = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zinfo.compress_type = i.compress_type
            zo.writestr(zinfo, edit(i.filename, zi.read(i.filename)))
        zinfo = zipfile.ZipInfo(base + "notice.xhtml")
        zinfo.compress_type = zipfile.ZIP_DEFLATED
        zo.writestr(zinfo, PAGE.encode("utf8"))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
