#!/usr/bin/env bash
# Privacy scan: tracked files, then all history (git log -p --all, including
# author/committer lines and commit messages), case-insensitive.
#
#   scripts/privacy_scan.sh                full: private terms + generic leaks
#   scripts/privacy_scan.sh --generic-only generic leaks only (used by CI)
#
# Private terms: one per line in the file named by $HOST_HEADROOM_PRIVATE_TERMS,
# else ~/.config/host-headroom-dev/private-terms. That list is private and never
# lives in the repo. The scan prints locations only, never the matched text.
# Generic leaks: home-directory paths other than the documented examples, and
# email addresses other than noreply@anthropic.com, noreply@github.com (the
# committer on GitHub web merges), *@users.noreply.github.com and reserved
# example domains.
# Binary files are scanned as bytes (NUL bytes become newlines).
# Exit: 0 clean, 1 hits, 2 cannot run or a step failed (never a silent pass).
set -u
set -o pipefail
export LC_ALL=C

generic_only=0
case "${1:-}" in
  --generic-only) generic_only=1 ;;
  "") ;;
  *) echo "usage: privacy_scan.sh [--generic-only]" >&2; exit 2 ;;
esac

terms_file=""
if [ "$generic_only" = 0 ]; then
  terms_file="${HOST_HEADROOM_PRIVATE_TERMS:-$HOME/.config/host-headroom-dev/private-terms}"
  if [ ! -f "$terms_file" ] || ! grep -qv '^[[:space:]]*\(#\|$\)' "$terms_file"; then
    echo "no private-terms file; set HOST_HEADROOM_PRIVATE_TERMS" >&2
    exit 2
  fi
fi

git rev-parse --git-dir >/dev/null 2>&1 || { echo "not a git repository" >&2; exit 2; }
cd "$(git rev-parse --show-toplevel)" || exit 2

# Reads lines; prints "<label>:<line>" per hit (never the text) and a final count.
AWK_PROG='
function lower(s) { return tolower(s) }
# Image and video bytes: compressed data turns up short email-shaped runs by chance,
# so the email rule is skipped for them. The /Users/ path rule and the private terms
# still apply (paths do leak into PNG and MP4 metadata).
function media(f) { return tolower(f) ~ /\.(gif|png|jpe?g|mp4)$/ }
function generic(l, ismedia,   rest, tok, hit) {
  hit = 0
  rest = l
  while (match(rest, /\/(users|home)\/[a-z][a-z0-9_.-]*/)) {
    tok = substr(rest, RSTART, RLENGTH)
    sub(/[.-]+$/, "", tok)
    if (tok != "/users/alex" && tok != "/home/alex") hit = 1
    rest = substr(rest, RSTART + RLENGTH)
  }
  if (ismedia) return hit
  rest = l
  while (match(rest, /[a-z0-9._%+-]+@[a-z0-9-][a-z0-9.-]*\.[a-z][a-z]+/)) {
    tok = substr(rest, RSTART, RLENGTH)
    if (tok != "noreply@anthropic.com" && tok != "noreply@github.com" && tok !~ /@users\.noreply\.github\.com$/ &&
        tok !~ /@([a-z0-9-]+\.)*example\.(com|org|net)$/) hit = 1
    rest = substr(rest, RSTART + RLENGTH)
  }
  return hit
}
function check(l, label, ismedia,   low, i) {
  low = lower(l)
  for (i = 1; i <= nterms; i++)
    if (index(low, terms[i])) { print label; hits++; return }
  if (generic(low, ismedia)) { print label; hits++ }
}
BEGIN {
  nterms = 0
  if (tf != "") {
    while ((getline t < tf) > 0) {
      sub(/\r$/, "", t)
      if (t ~ /^[ \t]*(#|$)/) continue
      terms[++nterms] = lower(t)
    }
    close(tf)
  }
}
mode == "tree" { check($0, "tree " name ":" FNR, media(name)); next }
mode == "history" {
  if ($0 ~ /^@@COMMIT /) { sha = substr($0, 10, 7); file = ""; indiff = 0; ln = 0; next }
  if (!indiff && $0 ~ /^diff --git /) { indiff = 1; next }
  if (!indiff) {
    l = $0; sub(/^@@(AUTH|COMM|MSG) /, "", l)
    if ($0 ~ /^@@END/) next
    check(l, "history " sha " (author/committer/message)")
    next
  }
  if ($0 ~ /^diff --git /) { file = ""; next }
  if ($0 ~ /^\+\+\+ /) { file = substr($0, 7); if ($0 ~ /^\+\+\+ \/dev\/null/) file = ""; next }
  if ($0 ~ /^--- /) { if (file == "") ofile = substr($0, 7); next }
  if ($0 ~ /^@@ /) {
    match($0, /\+[0-9]+/); ln = substr($0, RSTART + 1, RLENGTH - 1) + 0; next
  }
  c = substr($0, 1, 1)
  if (c == "+" || c == "-" || c == " ") {
    if (c != " ") check(substr($0, 2), "history " sha " " (file == "" ? ofile : file) ":" ln (c == "-" ? " (removed line)" : ""), media(file == "" ? ofile : file))
    if (c != "-") ln++
  } else if (c != "\\") {
    # a NUL-split continuation of a binary line: still content, check it
    check($0, "history " sha " " (file == "" ? ofile : file) ":" ln, media(file == "" ? ofile : file))
  }
}
END { exit (hits > 0 ? 1 : 0) }
'

out=$(mktemp) || exit 2
log=$(mktemp) || exit 2
trap 'rm -f "$out" "$log"' EXIT

# Run the matcher; status 0 (clean) and 1 (hits) are fine, anything else is a failure.
fail() { echo "scan failed: $1" >&2; exit 2; }
scan() { # scan <step> <awk args...>; reads stdin
  local step="$1"; shift
  tr '\0' '\n' | awk "$@" >>"$out"
  local st=("${PIPESTATUS[@]}")
  [ "${st[0]}" = 0 ] || fail "$step (tr)"
  case "${st[1]}" in 0|1) ;; *) fail "$step (awk)" ;; esac
}

# 1. Working tree: every tracked file, binaries as bytes, NUL-separated names.
files=$(mktemp) || exit 2
trap 'rm -f "$out" "$log" "$files"' EXIT
git ls-files -z >"$files" || fail "git ls-files"
while IFS= read -r -d '' f; do
  if [ -L "$f" ]; then
    readlink "$f" | scan "tree $f" -v mode=tree -v name="$f" -v tf="$terms_file" "$AWK_PROG"
  elif [ -f "$f" ] && [ -r "$f" ]; then
    scan "tree $f" -v mode=tree -v name="$f" -v tf="$terms_file" "$AWK_PROG" <"$f"
  else
    echo "scan failed: tracked path is not a readable file: $f" >&2
    exit 2
  fi
done <"$files"

# 2. History, every ref (binary diffs as text).
if [ -n "$(git for-each-ref 2>/dev/null)" ]; then
  git log -p --all --text --no-color --format='@@COMMIT %H%n@@AUTH %an <%ae>%n@@COMM %cn <%ce>%n@@MSG %B%n@@END' >"$log" \
    || fail "git log"
  scan history -v mode=history -v tf="$terms_file" "$AWK_PROG" <"$log"
fi

total=$(wc -l <"$out" | tr -d ' ')
if [ "$total" -gt 0 ]; then
  sort -u "$out"
  echo "privacy scan: $total hits"
  exit 1
fi
echo "privacy scan: clean"
exit 0
