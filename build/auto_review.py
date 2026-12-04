#!/usr/bin/env python3
"""auto_review.py — scripted near-miss adjudication (team-10).
Replaces the human fix-pass review of merge_audit.json near-misses.

RULE (two signals must agree, same safety shape as the v1.1 cross-page rule):
  DROP a near-miss item iff
    (a) the feed already has an article with the SAME id stem
        (EPUB/pNN_SS.xhtml for candidate pNN_SS), AND
    (b) the candidate's full normalized body is covered >= 97.8% by that
        article's normalized body (SequenceMatcher matching-blocks coverage).
  Otherwise KEEP (log the coverage so a human can audit after delivery).

Why this rule: in the 3 Dec fix test the human dropped exactly 3 items
(p03_02, p06_03, p09_03) — all three matched the SAME-stem feed article
with 100% body coverage (the feed article IS the item; a separate file
would duplicate the text). The 5 kept near-misses fail at least one
signal: p07_04 matches a DIFFERENT article (p07_02, 96% cov), p12_05
matches the same stem but only 80% coverage, p14_05/p14_06/p17_01 match
different articles at 38-88%. The 2 Dec keep (p07 box fully inside
p07_03, different stem) also stays KEPT under this rule.

Usage: auto_review.py --work <workdir> [--audit merge_audit.json]
  Writes <work>/review_auto.json {"drops": {id: reason}} and prints a
  one-line summary. Exit 0 always (a drop set is advisory; the merge
  still runs with --review and logs every drop).
"""
import argparse, difflib, json, os, sys, unicodedata, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # LIVE: merge_notes.py sits next to this file in build-v1
import merge_notes as mn

def coverage(nb, ab):
    if not nb:
        return 0.0
    if nb in ab:
        return 1.0
    sm = difflib.SequenceMatcher(None, nb, ab, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / len(nb)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work', required=True)
    ap.add_argument('--audit', default=None)
    ap.add_argument('--notes', default=None)
    a = ap.parse_args()
    work = a.work
    audit_path = a.audit or os.path.join(work, 'merge_audit.json')
    notes_dir = a.notes or os.path.join(work, 'notes')
    with open(audit_path, encoding='utf-8') as f:
        audit = json.load(f)
    notes, _ = mn.load_and_validate_notes(notes_dir, audit.get('pages', 17), None)
    with zipfile.ZipFile(os.path.join(work, 'raw.epub')) as zf:
        corpus = mn.load_corpus(zf)
    by_stem = {}
    for page, arts in corpus.items():
        for fname, ah, ab, ah_raw in arts:
            by_stem[os.path.basename(fname)[:-6]] = (fname, ah, ab, ah_raw)
    drops, kept = {}, []
    checked = audit.get('near_misses', []) or []
    for nm in checked:
        iid = nm['id']
        page = iid[1:3]
        it = next(i for n in notes.values() for i in n['items'] if i['id'] == iid)
        nb = mn.normalize(mn.plain_body_text(it['body']))
        stem = by_stem.get(iid)
        cov = coverage(nb, stem[2]) if stem else 0.0
        same_stem = stem is not None
        if same_stem and cov >= 0.978:
            drops[iid] = ("অটো-রিভিউ: পুরো পাঠ (%.1f%%) ফিড নিবন্ধ %s-এর ভেতরে আছে — "
                          "আলাদা ফাইল করলে একই পাঠ দুবার থাকত" % (cov * 100, stem[0]))
        else:
            kept.append((iid, round(cov, 3), same_stem))
    out_path = os.path.join(work, 'review_auto.json')
    tmp = out_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'drops': drops}, f, ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(tmp, out_path)
    print('auto-review: %d near-miss(es) checked, %d auto-drop(s) %s, %d kept %s'
          % (len(checked), len(drops), sorted(drops),
             len(kept), [k[0] for k in kept]))
    print('kept detail (id, same-stem coverage, same-stem article?): %s' % kept)
    print('wrote %s' % out_path)
    return 0

if __name__ == '__main__':
    sys.exit(main())
