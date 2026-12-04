#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
প্রথম আলো দৈনিক EPUB রি-স্টাইলার (Kindle-friendly)
ব্যবহার:  python restyle_epub.py raw.epub [--hijri "৫ জমাদিউস সানি ১৪৪৮"] [--out DIR]
প্রয়োজন: Python 3 + Pillow (pip install pillow)
ফন্ট:    fonts/kalpurush.ttf রাখলে EPUB-এ এমবেড হবে।
লোগো:   masthead_logo.png স্ক্রিপ্টের পাশে রাখুন (না থাকলে লেখা দিয়ে মাস্টহেড হবে)।
কোনো ছবি/বিজ্ঞাপন বাদ যায় না — সব ছবি রাখা হয়, শুধু সাইজ অপটিমাইজ হয়।
"""
import re, sys, os, io, zipfile, datetime, argparse, html
from PIL import Image

# ================= এখানে স্টাইল বদলান =================
THEME = dict(
    font_family='"Kalpurush", "Noto Sans Bengali", serif',
    base_size="100%",          # মূল লেখার সাইজ
    line_height="1.5",
    accent="#d8321f",          # সূর্য-লাল (রঙিন Kindle/অ্যাপে)
    ink="#111111",
    muted="#555555",
    headline_size="1.45em",
    lead_headline_size="1.7em",
    byline_size="0.9em",
    caption_size="0.85em",
    rule_thick="3px",          # শিরোনামের ওপরের মোটা দাগ
    ribbon_bg="#111111",       # সেকশন ব্যান্ডের ব্যাকগ্রাউন্ড (e-ink এ কালো)
    ribbon_fg="#ffffff",
    para_gap="0.8em",
    para_indent="0",
)
IMG = dict(max_width=2000, quality=92, scan_width=2000, scan_quality=88,
           gallery_width=2000, gallery_quality=92)  # আসল কোয়ালিটি রাখতে — D'load করা আসল ফাইলের মান কমানো যাবে না; 2000w-এর নিচে রিসাইজ নয়, কোয়ালিটি ৯২
DIGEST_MAX_PARAS = 2           # এর কম/সমান অনুচ্ছেদের খবর "সংক্ষেপে" বক্সে যাবে
DIGEST_TITLE = {"বিনোদন": "টুকরো খবর"}   # সেকশন অনুযায়ী নাম; ডিফল্ট: সংক্ষেপে
# =========================================================

BN = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
bn = lambda x: str(x).translate(BN)
WEEK = ["সোমবার","মঙ্গলবার","বুধবার","বৃহস্পতিবার","শুক্রবার","শনিবার","রবিবার"]
GMON = ["","জানুয়ারি","ফেব্রুয়ারি","মার্চ","এপ্রিল","মে","জুন","জুলাই","আগস্ট","সেপ্টেম্বর","অক্টোবর","নভেম্বর","ডিসেম্বর"]
BMON = ["বৈশাখ","জ্যৈষ্ঠ","আষাঢ়","শ্রাবণ","ভাদ্র","আশ্বিন","কার্তিক","অগ্রহায়ণ","পৌষ","মাঘ","ফাল্গুন","চৈত্র"]

def bangla_date(d):
    """বাংলাদেশ সংশোধিত বঙ্গাব্দ (১৪ এপ্রিল = ১ বৈশাখ)"""
    y = d.year if d >= datetime.date(d.year,4,14) else d.year-1
    start = datetime.date(y,4,14)
    leap = (y+1) % 4 == 0 and ((y+1) % 100 != 0 or (y+1) % 400 == 0)
    lens = [31,31,31,31,31,31,30,30,30,30,29+(1 if leap else 0),30]
    n = (d-start).days
    for i,l in enumerate(lens):
        if n < l: return n+1, BMON[i], y-593
        n -= l
    return 1, BMON[0], y-592


# ---- notice page (team-25 FAST): folded in from add_notice_251_fixed.py ----
# Same PAGE/CSS/URL/TITLE bytes; applied to the in-memory strings before the
# single zip write, so restyle+notice costs ONE 58 MB read + ONE 58 MB write
# instead of two full EPUB rewrites.
NOTICE_URL = "https://t.me/+xm4tgEmJ0AgxYTQ1"
NOTICE_TITLE = "পাঠকের প্রতি বার্তা"
NOTICE_PAGE = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="bn" xml:lang="bn">
<head><meta charset="utf-8"/><title>{NOTICE_TITLE}</title><link rel="stylesheet" type="text/css" href="style/main.css"/></head>
<body class="plain">
<p class="kicker">★ ★ ★ বিশেষ ঘোষণা ★ ★ ★</p>
<h1>{NOTICE_TITLE}</h1>
<hr class="orn"/>
<div class="notice">
<p class="nt-hello">হ্যালো সুপ্রিয় পাঠক,</p>
<p class="nt-body">আমার কাছে বাংলাদেশের সকল প্রকাশনীর নতুন বই এর ও পিডিএফ/ ইপাব রয়েছে।</p>
<p class="nt-label">Telegram Group For Regular New Epub updates:</p>
<p class="nt-btn"><a href="{NOTICE_URL}">✈ Join Telegram Group</a></p>
<p class="nt-url"><a href="{NOTICE_URL}">{NOTICE_URL}</a></p>
<p class="nt-thanks">ধন্যবাদ 🤍</p>
</div>
</body>
</html>
'''
NOTICE_CSS = '''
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

def esc(s): return html.escape(s, quote=False)
def read(z,n): return z.read(n).decode("utf-8")

def css(font_embedded):
    T=THEME
    ff = ('@font-face{font-family:"Kalpurush";src:url(fonts/kalpurush.ttf);}\n' if font_embedded else '')
    return ff + f"""
body{{margin:0;padding:0;font-family:{T['font_family']};font-size:{T['base_size']};line-height:{T['line_height']};color:{T['ink']};hyphens:none;-webkit-hyphens:none;}}
p{{margin:0 0 {T['para_gap']};text-indent:{T['para_indent']};text-align:left;orphans:2;widows:2;}}
h1,h2,h3{{page-break-after:avoid;}}
h1.hl{{font-size:{T['headline_size']};line-height:1.3;margin:.2em 0 .35em;padding-top:.35em;border-top:{T['rule_thick']} solid {T['ink']};font-weight:bold;}}
h1.lead{{font-size:{T['lead_headline_size']};}}
h2{{font-size:1.08em;margin:1.1em 0 .4em;padding-left:.5em;border-left:4px solid {T['accent']};}}
.tag{{font-size:.85em;color:{T['muted']};margin:0 0 .2em;}}
.kicker{{font-size:.95em;color:{T['accent']};font-weight:bold;margin:0 0 .2em;}}
.by{{font-size:{T['byline_size']};font-weight:bold;margin:0 0 .8em;padding-bottom:.4em;border-bottom:1px solid #999;}}
.fig{{margin:.9em 0;text-align:center;page-break-inside:avoid;}}
.fig img,img{{max-width:100%;height:auto;}}
.cap{{font-size:{T['caption_size']};color:{T['muted']};text-align:left;margin:.3em 0 0;padding-left:.6em;border-left:2px solid #aaa;}}
.ribbon{{background:{T['ribbon_bg']};color:{T['ribbon_fg']};text-align:center;font-size:1.6em;font-weight:bold;padding:.35em .2em;margin:0 0 .6em;}}
.pgno{{display:inline-block;border:2px solid {T['ribbon_fg']};padding:0 .45em;margin-right:.4em;}}
.opener{{page-break-before:always;}}
.minitoc{{margin:.6em 0;padding:0;list-style:none;}}
.minitoc li{{margin:.45em 0;padding-left:.6em;border-left:3px solid {T['accent']};}}
.minitoc a,.toc a{{color:{T['ink']};text-decoration:none;}}
.art{{page-break-before:always;}}
.digest{{border:2px solid {T['ink']};padding:.5em .7em;margin:0 0 1em;}}
.digest .dh{{font-weight:bold;background:{T['ink']};color:#fff;padding:.15em .5em;margin:-.5em -.7em .6em;}}
.digest h2{{margin:.9em 0 .3em;}}
.pull{{font-size:1.15em;font-weight:bold;border-top:1px solid {T['accent']};border-bottom:1px solid {T['accent']};padding:.4em 0;margin:.8em 0;}}
.center{{text-align:center;}}
.mast{{text-align:center;margin:.5em 0;}}
.dateline{{text-align:center;font-size:.9em;border-top:2px solid {T['ink']};border-bottom:2px solid {T['ink']};padding:.35em 0;margin:.4em 0 1em;}}
.sechead{{font-weight:bold;background:{T['ribbon_bg']};color:{T['ribbon_fg']};padding:.2em .5em;margin:1.1em 0 .3em;}}
.toc{{list-style:none;padding:0;margin:0;}}
.toc li{{margin:.35em 0;}}
.toc ol{{list-style:none;padding-left:1em;margin:.2em 0 .6em;}}
"""

def xh(title, body, extra_class=""):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
      '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="bn" xml:lang="bn">\n'
      f'<head><meta charset="utf-8"/><title>{esc(title)}</title><link rel="stylesheet" type="text/css" href="style/main.css"/></head>\n'
      f'<body class="{extra_class}">\n{body}\n</body>\n</html>')

def parse_article(txt):
    g=lambda p: (re.search(p,txt,re.S) or [None,None])[1]
    sec=g(r'<p class="section">(.*?)</p>'); h1=g(r'<h1>(.*?)</h1>')
    kick=g(r'<p class="kicker">(.*?)</p>'); rep=g(r'<p class="reporter">(.*?)</p>')
    body=re.search(r'<body[^>]*>(.*)</body>',txt,re.S).group(1)
    for p in (r'<p class="section">.*?</p>',r'<h1>.*?</h1>',r'<p class="kicker">.*?</p>',r'<p class="reporter">.*?</p>'):
        body=re.sub(p,'',body,count=1,flags=re.S)
    body=body.replace('class="caption"','class="cap"').strip()
    return dict(sec=sec,h1=h1 or "",kick=kick,rep=rep,body=body,
                paras=len(re.findall(r'<p>',body)),imgs=re.findall(r'src="images/([^"]+)"',body))

def optimise(data,width,q):
    # FAST PATH (team-10, live patch 4 Dec 2026): Image.open() parses headers
    # only; .format/.mode/.size are known WITHOUT decoding pixels. The old
    # code called im.load() (full JPEG decode, ~2.6 s over 143 images)
    # before the passthrough check, then returned the input bytes unchanged.
    # Skip the decode: only images that actually need re-encode (PNG,
    # oversize, other mode) pay for load()/convert()/resize(). Output bytes
    # are identical (proven byte-identical 303/303 by team 10).
    im=Image.open(io.BytesIO(data))
    if im.format=="JPEG" and im.mode in("RGB","L") and im.width<=width:
        return data
    im.load()
    if im.mode not in("RGB","L"): im=im.convert("RGB")
    if im.width>width: im=im.resize((width,round(im.height*width/im.width)),Image.LANCZOS)
    b=io.BytesIO(); im.save(b,"JPEG",quality=q,optimize=True); return b.getvalue()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("epub"); ap.add_argument("--hijri",default=""); ap.add_argument("--out",default="."); ap.add_argument("--edition",default="")
    a=ap.parse_args(); here=os.path.dirname(os.path.abspath(__file__))
    z=zipfile.ZipFile(a.epub); names=z.namelist()
    opf=[n for n in names if n.endswith(".opf")][0]; base=opf.rsplit("/",1)[0]+"/" if "/" in opf else ""
    o=read(z,opf); ds=re.search(r'<dc:date>(\d{4})-(\d\d)-(\d\d)',o)
    # D18: a missing/unparseable dc:date used to fall back to today
    # silently — a wrong-date book with no warning. Warn loudly.
    if not ds:
        print("WARN: restyle: no usable <dc:date> in OPF; falling back "
              "to today's date — check the book date before delivery",
              file=sys.stderr)
    d=datetime.date(*map(int,ds.groups())) if ds else datetime.date.today()
    bd,bm,by=bangla_date(d)
    wk=WEEK[d.weekday()]; gdate=f"{bn(d.day)} {GMON[d.month]} {bn(d.year)}"
    dateline=f"{wk}, {gdate} · {bn(bd)} {bm} {bn(by)}"+(f" · {a.edition} সংস্করণ" if a.edition else "")+(f" · {a.hijri}" if a.hijri else "")
    title=f"প্রথম আলো ({a.edition}) — {gdate}" if a.edition else f"প্রথম আলো — {gdate}"
    fnames=sorted(n for n in names if re.search(r'/p\d\d_[^/]+\.xhtml$',n))
    pages={}
    for n in fnames:
        pg=re.search(r'/p(\d\d)_',n).group(1); pages.setdefault(pg,[]).append(n)
    font=None
    for c in (os.path.join(here,"fonts","kalpurush.ttf"),os.path.join(here,"kalpurush.ttf")):
        if os.path.exists(c): font=c;break
    # D17: a missing Kalpurush font used to fall back silently (the
    # book just looked different). Warn so the run log shows it.
    if font is None:
        print("WARN: restyle: Kalpurush font not found (fonts/kalpurush.ttf); "
              "book will use the fallback font stack", file=sys.stderr)
    out={}; manifest=[]; spine=[]; toc=[]   # toc: (level,title,href)
    images={}
    def addimg(name,w,q):
        if name in images: return
        images[name]=optimise(z.read(base+"images/"+name),w,q)
    logo=os.path.join(here,"masthead_logo.png"); has_logo=os.path.exists(logo)
    # D17: same for the masthead logo — silent text-masthead fallback.
    if not has_logo:
        print("WARN: restyle: masthead_logo.png not found next to the "
              "script; masthead will be text-only", file=sys.stderr)
    # ---- masthead / সূচিপত্র মাস্ট
    parsed={}
    for pg,fl in pages.items():
        parsed[pg]=[(f,parse_article(read(z,f))) for f in fl]
    # ---- পৃষ্ঠা অনুযায়ী
    secbody=[]; pagefiles=[]
    for pg,items in parsed.items():
        lab=(items[0][1]['sec'] or f"পৃষ্ঠা {bn(int(pg))} · খবর")
        m=re.match(r'পৃষ্ঠা\s*(\S+)\s*·\s*(.+)',lab); pno,sname=(m.group(1),m.group(2)) if m else (bn(int(pg)),lab)
        arts=[(f,x) for f,x in items if not f.endswith("_ph.xhtml")]
        gal=[(f,x) for f,x in items if f.endswith("_ph.xhtml")]
        main=[(f,x) for f,x in arts if x['paras']>DIGEST_MAX_PARAS]
        dig=[(f,x) for f,x in arts if x['paras']<=DIGEST_MAX_PARAS]
        # opener
        mini="".join(f'<li><a href="a{pg}_{i:02d}.xhtml">{x["h1"]}</a></li>' for i,(f,x) in enumerate(main,1))
        # Digest (<=2-para) articles used to get ONE link to the whole
        # digest file, so their headlines were unreachable from the TOC
        # (D15: 1 Dec delivered nav has zero "#s" anchors, 16 digest
        # files). Link each short article to its own anchor instead;
        # the digest file already gives each one <h2 id="s{k}">.
        if dig: mini+="".join(f'<li><a href="d{pg}.xhtml#s{k}">{x["h1"]}</a></li>' for k,(f,x) in enumerate(dig,1))
        if gal: mini+=f'<li><a href="g{pg}.xhtml">ছবি ও বিজ্ঞাপন</a></li>'
        op=f'<div class="ribbon"><span class="pgno">{pno}</span>{sname}</div><p class="tag center">{dateline}</p><ul class="minitoc">{mini}</ul>'
        out[f"o{pg}.xhtml"]=xh(f"পৃষ্ঠা {pno} · {sname}",op,"opener"); spine.append(f"o{pg}.xhtml")
        toc.append((1,f"পৃষ্ঠা {pno} · {sname}",f"o{pg}.xhtml"))
        for i,(f,x) in enumerate(main,1):
            fn=f"a{pg}_{i:02d}.xhtml"
            lead = (pg=="01" and i==1)
            hd=(f'<p class="kicker">{x["kick"]}</p>' if x['kick'] else '')+f'<p class="tag">পৃষ্ঠা {pno} · {sname}</p>'+f'<h1 class="hl{" lead" if lead else ""}">{x["h1"]}</h1>'
            if x['rep']: hd+=f'<p class="by">{x["rep"]}</p>'
            out[fn]=xh(re.sub('<[^>]+>','',x['h1']),hd+x['body']); spine.append(fn); toc.append((2,re.sub('<[^>]+>','',x['h1']),fn))
            for im in x['imgs']: addimg(im,IMG['max_width'],IMG['quality'])
        if dig:
            dn=DIGEST_TITLE.get(sname,"সংক্ষেপে"); inner=""
            for k,(f,x) in enumerate(dig,1):
                inner+=f'<h2 id="s{k}">{x["h1"]}</h2>'+(f'<p class="by">{x["rep"]}</p>' if x['rep'] else '')+x['body']
                for im in x['imgs']: addimg(im,IMG['max_width'],IMG['quality'])
            out[f"d{pg}.xhtml"]=xh(dn,f'<div class="digest"><p class="dh">{sname}</p>{inner}</div>'); spine.append(f"d{pg}.xhtml")
            for k,(f,x) in enumerate(dig,1):
                toc.append((2,re.sub('<[^>]+>','',x["h1"]),f"d{pg}.xhtml#s{k}"))
        if gal:
            inner="".join(x['body'] for f,x in gal)
            for f,x in gal:
                for im in x['imgs']: addimg(im,IMG['gallery_width'],IMG['gallery_quality'])
            out[f"g{pg}.xhtml"]=xh("ছবি ও বিজ্ঞাপন",f'<p class="tag">পৃষ্ঠা {pno} · {sname}</p><h1 class="hl">ছবি ও বিজ্ঞাপন</h1>{inner}'); spine.append(f"g{pg}.xhtml")
            toc.append((2,f"ছবি ও বিজ্ঞাপন · পৃষ্ঠা {pno}",f"g{pg}.xhtml"))
    # ---- স্ক্যান
    scans=[n for n in names if "/scan_" in n]
    if base+"scans.xhtml" in names:
        t=read(z,base+"scans.xhtml"); b=re.search(r'<body[^>]*>(.*)</body>',t,re.S).group(1)
        b=re.sub(r'<h1>.*?</h1>','<h1 class="hl">ছাপা পাতার প্রতিলিপি</h1>',b,count=1,flags=re.S).replace('class="caption"','class="cap"')
        out["scans.xhtml"]=xh("ছাপা পাতার প্রতিলিপি",b); spine.append("scans.xhtml"); toc.append((1,"ছাপা পাতার প্রতিলিপি","scans.xhtml"))
        for s in scans: addimg(os.path.basename(s),IMG['scan_width'],IMG['scan_quality'])
    # বাকি যেকোনো ছবি (কিছুই বাদ যাবে না)
    for n in names:
        if "/images/" in n and n.endswith((".jpg",".jpeg",".png")) and os.path.basename(n)!="cover.jpg":
            addimg(os.path.basename(n),IMG['max_width'],IMG['quality'])
    # ---- কভার + মাস্টহেড + সূচিপত্র
    cover_jpg=z.read(base+"images/cover.jpg"); 
    out["cover.xhtml"]=xh(title,'<div class="center"><img src="images/cover.jpg" alt="প্রথম আলো"/></div>')
    mh=('<div class="mast"><img src="images/masthead.png" alt="প্রথম আলো"/></div>' if has_logo else '<h1 class="center">প্রথম আলো</h1>')
    tl="".join((f'<li><a href="{h}">{t}</a></li>' if lv==1 else '') for lv,t,h in toc)
    out["masthead.xhtml"]=xh(title,mh+f'<p class="dateline">{dateline}</p><p class="sechead">আজকের সংখ্যা</p><ul class="minitoc">{tl}</ul>')
    nav='<h1 class="hl">সূচিপত্র</h1><nav epub:type="toc" id="toc"><ol class="toc">'
    cur=None
    for lv,t,h in toc:
        if lv==1:
            if cur: nav+="</ol></li>"
            nav+=f'<li><a href="{h}">{t}</a><ol>'; cur=True
        else: nav+=f'<li><a href="{h}">{esc(t)}</a></li>'
    nav+="</ol></li></ol></nav>"
    out["nav.xhtml"]=xh("সূচিপত্র",nav)
    front=["cover.xhtml","masthead.xhtml","nav.xhtml"]; order=front+spine
    # ---- NCX
    pn=1; ncx='<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="prothomalo-%s"/><meta name="dtb:depth" content="2"/></head><docTitle><text>%s</text></docTitle><navMap>'%(d.isoformat(),esc(title))
    ncx+=f'<navPoint id="n0" playOrder="1"><navLabel><text>প্রচ্ছদ</text></navLabel><content src="cover.xhtml"/></navPoint>'
    ncx+=f'<navPoint id="n1" playOrder="2"><navLabel><text>সূচিপত্র</text></navLabel><content src="nav.xhtml"/></navPoint>'
    pn=2; opened=False
    for lv,t,h in toc:
        pn+=1
        if lv==1:
            if opened: ncx+="</navPoint>"
            ncx+=f'<navPoint id="n{pn}" playOrder="{pn}"><navLabel><text>{esc(t)}</text></navLabel><content src="{h}"/>'; opened=True
        else: ncx+=f'<navPoint id="n{pn}" playOrder="{pn}"><navLabel><text>{esc(t)}</text></navLabel><content src="{h}"/></navPoint>'
    ncx+="</navPoint>" if opened else ""; ncx+="</navMap></ncx>"
    # ---- OPF
    mi=['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>','<item id="css" href="style/main.css" media-type="text/css"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>']
    if has_logo: mi.append('<item id="masthead-img" href="images/masthead.png" media-type="image/png"/>')
    if font: mi.append('<item id="font1" href="fonts/kalpurush.ttf" media-type="font/ttf"/>')
    ids=[]
    for i,f in enumerate(order):
        if f=="nav.xhtml": ids.append("nav"); continue
        mi.append(f'<item id="x{i}" href="{f}" media-type="application/xhtml+xml"/>'); ids.append(f"x{i}")
    for i,n in enumerate(sorted(images)): mi.append(f'<item id="im{i}" href="images/{n}" media-type="image/jpeg"/>')
    pub=re.search(r'<dc:publisher>(.*?)</dc:publisher>',o); 
    opf_out=('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="bookid" version="3.0">\n<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
      f'<dc:identifier id="bookid">urn:prothomalo:{d.isoformat()}</dc:identifier><dc:title>{esc(title)}</dc:title><dc:creator>প্রথম আলো</dc:creator><dc:publisher>Prothom Alo</dc:publisher><dc:language>bn</dc:language><dc:date>{d.isoformat()}</dc:date>'
      f'<meta property="dcterms:modified">{d.isoformat()}T00:00:00Z</meta><meta name="cover" content="cover-image"/></metadata>\n<manifest>{"".join(mi)}</manifest>\n<spine toc="ncx">{"".join(f"<itemref idref=\"{i}\"/>" for i in ids)}</spine>\n'
      '<guide><reference type="cover" title="প্রচ্ছদ" href="cover.xhtml"/><reference type="toc" title="সূচিপত্র" href="nav.xhtml"/><reference type="text" title="শুরু" href="masthead.xhtml"/></guide>\n</package>')
    # ---- notice page, folded in (same string surgery as add_notice_251_fixed.py)
    # mid spine item: same rule — spine[len(spine)//2]; ids[] IS the spine.
    mid_id = ids[len(ids) // 2]
    mid_href = order[len(ids) // 2]
    _anchor = re.escape(mid_href) + r"(?:#[^\"]*)?"
    if not re.search(rf'<li><a href="{_anchor}">', out["nav.xhtml"]):
        raise SystemExit(f"notice anchor not found in nav.xhtml: {mid_href!r}")
    if not re.search(rf'<content src="{_anchor}"', ncx):
        raise SystemExit(f"notice anchor not found in toc.ncx: {mid_href!r}")
    opf_out = opf_out.replace("</manifest>", '<item id="c_notice" href="notice.xhtml" media-type="application/xhtml+xml"/>\n</manifest>', 1)
    opf_out = opf_out.replace(f'<itemref idref="{mid_id}"/>', f'<itemref idref="c_notice"/>\n<itemref idref="{mid_id}"/>', 1)
    _nav = out["nav.xhtml"]
    _m = re.search(rf'(<li><a href="{_anchor}">)', _nav)
    out["nav.xhtml"] = _nav[:_m.start()] + f'<li><a href="notice.xhtml">{NOTICE_TITLE}</a></li>\n' + _nav[_m.start():]
    _m = re.search(rf'<navPoint id="[^"]+" playOrder="\d+"><navLabel><text>[^<]*</text></navLabel><content src="{_anchor}"', ncx)
    ncx = ncx[:_m.start()] + f'<navPoint id="nnotice" playOrder="0"><navLabel><text>{NOTICE_TITLE}</text></navLabel><content src="notice.xhtml"/></navPoint>\n' + ncx[_m.start():]
    _n = [0]
    def _num(_):
        _n[0] += 1
        return f'playOrder="{_n[0]}"'
    ncx = re.sub(r'playOrder="\d+"', _num, ncx)
    out["notice.xhtml"] = NOTICE_PAGE
    _css_text = css(bool(font)) + NOTICE_CSS
    # ---- লেখা
    fname=f"প্রথম_আলো_{a.edition}_{bn(d.day)}_{GMON[d.month]}_{bn(d.year)}.epub" if a.edition else f"প্রথম_আলো_{bn(d.day)}_{GMON[d.month]}_{bn(d.year)}.epub"
    os.makedirs(a.out,exist_ok=True); path=os.path.join(a.out,fname)
    with zipfile.ZipFile(path,"w") as w:
        w.writestr(zipfile.ZipInfo("mimetype"),"application/epub+zip",compress_type=zipfile.ZIP_STORED)
        w.writestr("META-INF/container.xml",'<?xml version="1.0"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',compress_type=zipfile.ZIP_DEFLATED)
        w.writestr("EPUB/content.opf",opf_out,compress_type=zipfile.ZIP_DEFLATED); w.writestr("EPUB/toc.ncx",ncx,compress_type=zipfile.ZIP_DEFLATED)
        w.writestr("EPUB/style/main.css",_css_text,compress_type=zipfile.ZIP_DEFLATED)
        for n,t in out.items():
            if n == "notice.xhtml": continue  # written last, like add_notice
            w.writestr("EPUB/"+n,t,compress_type=zipfile.ZIP_DEFLATED)
        w.writestr("EPUB/images/cover.jpg",cover_jpg,compress_type=zipfile.ZIP_STORED)
        if has_logo: w.write(logo,"EPUB/images/masthead.png")
        if font: w.write(font,"EPUB/fonts/kalpurush.ttf")
        for n,b in images.items(): w.writestr("EPUB/images/"+n,b,compress_type=zipfile.ZIP_STORED)
        w.writestr("EPUB/notice.xhtml",NOTICE_PAGE,compress_type=zipfile.ZIP_DEFLATED)
    print("তৈরি:",path,round(os.path.getsize(path)/1e6,1),"MB | ছবি:",len(images)+1,"| ফাইল:",len(out))
main()
