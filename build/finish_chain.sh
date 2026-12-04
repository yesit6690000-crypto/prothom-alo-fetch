#!/usr/bin/env bash
# finish_chain.sh — ONE shell step for the v1 Prothom Alo fast pipeline.
#   finish_chain.sh <workdir> <raw_patched.epub> <final.epub>
# Runs, exit-code gated, stopping on the first failure (naming the step):
#   1. check_scope.py  <workdir>/raw.epub  <raw_patched.epub>
#   2. finish_fast.py <raw_patched.epub> --out <tmpdir>
#      (restyle+notice in ONE pass, team-25; replaces the old restyle
#      step + add_notice step. If finish_fast.py is missing, falls back
#      to the old two-step path: restyle_epub.py + add_notice_251.py.)
#   3. jpegoptim_epub.py <styled.epub> <tmpfile> + mv <tmpfile> <final.epub>
#      (lossless JPEG pass, team-26; skips gracefully if the binary or
#      script is missing — never fails the chain on its own.)
#   4. verify_fast.py <final.epub> --expect-notice
# All paths are arguments (work dir, raw-patched EPUB, final EPUB). The
# helper scripts default to their fixed workspace paths and can be
# overridden with CHECK_SCOPE_PY / FINISH_FAST_PY / RESTYLE_PY /
# ADD_NOTICE_PY / JPEGOPTIM_PY / JPEGOPTIM_BIN / VERIFY_PY
# (used by tests). Every log line is timestamped. Exit code is the failing
# step's code (2 for a gate failure). The temp dir is kept on failure so
# the intermediate files can be inspected; it is removed on success.
set -u
# Temp space: /tmp is a 512 MB tmpfs and EPUB-scale work fills it
# (2 Dec retest: restyle died Errno 28). Default to ~/tmp (big disk).
export TMPDIR="${TMPDIR:-$HOME/tmp}"
mkdir -p "$TMPDIR"

WORK="${1:-}"; PATCHED="${2:-}"; FINAL="${3:-}"
CHECK_SCOPE_PY="${CHECK_SCOPE_PY:-$HOME/workspace/check_scope.py}"
# PATCH-TEST (4 Dec 2026): finish_fast.py folds restyle+notice into one
# pass (team-25, verified member-identical to the old two-step output).
FINISH_FAST_PY="${FINISH_FAST_PY:-$HOME/workspace/epaper-restyle/finish_fast.py}"
RESTYLE_PY="${RESTYLE_PY:-$HOME/workspace/epaper-restyle/restyle_epub.py}"
# D25 (2 Dec 2026): default notice script is the fragment-tolerant fixed
# copy. The live default (easel-builder/add_notice_251.py) fails step 3
# when the middle spine item is a digest (nav links carry #fragments).
# At promotion, apply the same fix to the live script or keep this default.
ADD_NOTICE_PY="${ADD_NOTICE_PY:-$HOME/workspace/documents/print-pass-build/add_notice_251_fixed.py}"
# PATCH-TEST (4 Dec 2026): jpegoptim pass (team-26, -3.93% size, zero
# quality loss) + fast verifier (team-25, stdout byte-identical).
JPEGOPTIM_PY="${JPEGOPTIM_PY:-$HOME/workspace/documents/prothom-alo-speedup-15min/build-v1/jpegoptim_epub.py}"
JPEGOPTIM_BIN="${JPEGOPTIM_BIN:-$HOME/workspace/tools/jpegoptim/jpegoptim}"
VERIFY_PY="${VERIFY_PY:-$HOME/workspace/verify_fast.py}"

# LIVE PATCH (4 Dec 2026, team 10): path-slip guard — refuse a work dir
# that resolves outside ~/workspace. A literal '~' or '..' in the argument
# would make the chain restyle/verify the wrong tree; /tmp is refused by
# design (512 MB tmpfs, wiped by a VM restart on 3 Dec).
case "$WORK" in
  *'~'*|*'..'*) echo "finish_chain: refusing suspicious work dir: $WORK" >&2; exit 2;;
esac
WORK_REAL="$(realpath -m "$WORK")"
case "$WORK_REAL" in
  "$HOME/workspace"/*) ;;
  *) echo "finish_chain: work dir resolves outside ~/workspace: $WORK_REAL" >&2; exit 2;;
esac

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$*"; }

fail() { # fail <step-name> <exit-code> [detail]
    log "FAIL: step $1 exited $2${3:+ — $3}"
    log "FAIL: finish chain stopped at step $1; temp dir kept at ${TMPD:-<none>}"
    exit "$2"
}

[ -n "$WORK" ] && [ -n "$PATCHED" ] && [ -n "$FINAL" ] || {
    log "FAIL: usage: finish_chain.sh <workdir> <raw_patched.epub> <final.epub>"
    exit 1
}
[ -d "$WORK" ] || { log "FAIL: work dir not found: $WORK"; exit 1; }
[ -f "$WORK/raw.epub" ] || { log "FAIL: raw EPUB not found: $WORK/raw.epub"; exit 1; }
[ -f "$PATCHED" ] || { log "FAIL: patched EPUB not found: $PATCHED"; exit 1; }
for s in "$CHECK_SCOPE_PY" "$VERIFY_PY"; do
    [ -f "$s" ] || { log "FAIL: helper script not found: $s"; exit 1; }
done
if [ -f "$FINISH_FAST_PY" ]; then
    log "finish: using finish_fast.py (restyle+notice, one pass)"
else
    log "finish: finish_fast.py missing — falling back to restyle+notice"
    for s in "$RESTYLE_PY" "$ADD_NOTICE_PY"; do
        [ -f "$s" ] || { log "FAIL: helper script not found: $s"; exit 1; }
    done
fi
mkdir -p "$(dirname "$FINAL")" || { log "FAIL: cannot create output dir for $FINAL"; exit 1; }

TMPD="$(mktemp -d "${TMPDIR:-/tmp}/finish_chain.XXXXXX")" \
    || { log "FAIL: cannot create temp dir"; exit 1; }
log "finish chain starting: work=$WORK patched=$PATCHED final=$FINAL tmp=$TMPD"

# --- Step 1: scope gate (raw vs patched) ---
log "STEP 1/4: check_scope.py (raw vs raw_patched)"
python3 "$CHECK_SCOPE_PY" "$WORK/raw.epub" "$PATCHED"
rc=$?
[ "$rc" = "0" ] || fail "check_scope.py" "$rc" "scope A/B/C violation in $PATCHED"
log "STEP 1/4 OK: scope gate passed"

# --- Step 2: finish — restyle+notice in one pass (team-25) ---
# finish_fast.py prints "তৈরি:<path> ..." and writes one .epub into --out,
# same contract as restyle_epub.py. Fallback (finish_fast.py missing):
# the old two-step path (restyle, then notice with temp file + mv).
if [ -f "$FINISH_FAST_PY" ]; then
    log "STEP 2/4: finish_fast.py (restyle+notice)"
    FINISH_OUT="$(python3 "$FINISH_FAST_PY" "$PATCHED" --out "$TMPD" 2>&1)"
    rc=$?
    echo "$FINISH_OUT" | while IFS= read -r line; do log "  finish_fast: $line"; done
    [ "$rc" = "0" ] || fail "finish_fast.py" "$rc" "finish_fast failed (see log above)"
    STYLED="$(printf '%s\n' "$FINISH_OUT" | sed -n 's/^তৈরি: \([^ ]*\).*/\1/p' | head -n 1)"
    if [ -z "$STYLED" ] || [ ! -f "$STYLED" ]; then
        STYLED="$(ls -t "$TMPD"/*.epub 2>/dev/null | head -n 1)"
    fi
    [ -n "$STYLED" ] && [ -f "$STYLED" ] || fail "finish_fast.py" 2 "no styled EPUB produced in $TMPD"
else
    log "STEP 2/4: restyle_epub.py (fallback)"
    RESTYLE_OUT="$(python3 "$RESTYLE_PY" "$PATCHED" --out "$TMPD" 2>&1)"
    rc=$?
    echo "$RESTYLE_OUT" | while IFS= read -r line; do log "  restyle: $line"; done
    [ "$rc" = "0" ] || fail "restyle_epub.py" "$rc" "restyle failed (see log above)"
    STYLED="$(printf '%s\n' "$RESTYLE_OUT" | sed -n 's/^তৈরি: \([^ ]*\).*/\1/p' | head -n 1)"
    if [ -z "$STYLED" ] || [ ! -f "$STYLED" ]; then
        STYLED="$(ls -t "$TMPD"/*.epub 2>/dev/null | head -n 1)"
    fi
    [ -n "$STYLED" ] && [ -f "$STYLED" ] || fail "restyle_epub.py" 2 "no styled EPUB produced in $TMPD"
    # notice page (temp file + mv, never same in/out)
    log "STEP 2/4: add_notice_251.py (fallback, temp file + mv)"
    NOTICE_TMP="$TMPD/notice_tmp.epub"
    [ "$STYLED" != "$NOTICE_TMP" ] || \
        fail "add_notice_251.py" 1 "refusing: notice temp path collides with input"
    python3 "$ADD_NOTICE_PY" "$STYLED" "$NOTICE_TMP"
    rc=$?
    [ "$rc" = "0" ] || fail "add_notice_251.py" "$rc" "notice insertion failed"
    [ -f "$NOTICE_TMP" ] || fail "add_notice_251.py" 2 "no notice EPUB produced"
    STYLED="$TMPD/styled_notice.epub"
    mv "$NOTICE_TMP" "$STYLED" || fail "add_notice_251.py" 2 "mv to $STYLED failed"
fi
log "STEP 2/4 OK: styled=$STYLED"

# --- Step 3: jpegoptim (lossless JPEG pass, team-26) ---
# Skips gracefully if the script or binary is missing — the styled EPUB is
# copied to FINAL unchanged. Never fails the chain on its own.
log "STEP 3/4: jpegoptim_epub.py"
JPEGOPT_TMP="$TMPD/jpegoptim_tmp.epub"
if [ -f "$JPEGOPTIM_PY" ] && [ -x "$JPEGOPTIM_BIN" ]; then
    python3 "$JPEGOPTIM_PY" "$STYLED" "$JPEGOPT_TMP" --bin "$JPEGOPTIM_BIN"
    rc=$?
    [ "$rc" = "0" ] || fail "jpegoptim_epub.py" "$rc" "jpegoptim pass failed"
    [ -f "$JPEGOPT_TMP" ] || fail "jpegoptim_epub.py" 2 "no optimized EPUB produced"
    mv "$JPEGOPT_TMP" "$FINAL" || fail "jpegoptim_epub.py" 2 "mv to $FINAL failed"
    log "STEP 3/4 OK: optimized final=$FINAL"
else
    log "STEP 3/4 SKIP: jpegoptim missing (script or binary) — styled EPUB copied as final"
    cp "$STYLED" "$FINAL" || fail "jpegoptim_epub.py" 2 "cp to $FINAL failed"
fi

# --- Step 4: verify (notice expected) ---
log "STEP 4/4: verify_fast.py --expect-notice"
python3 "$VERIFY_PY" "$FINAL" --expect-notice
rc=$?
[ "$rc" = "0" ] || fail "verify_fast.py" "$rc" "final EPUB failed verification"
log "STEP 4/4 OK: verify passed"

rm -rf "$TMPD"
log "FINISH CHAIN OK: $FINAL"
exit 0
