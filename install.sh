#!/bin/sh
{
# User-level dolios installer. No sudo, no system packages.
# One-liner:
#   curl -fsSL https://raw.githubusercontent.com/themark-net/dolios/main/install.sh | sh
# A missing closing brace makes a truncated pipe a syntax error, so nothing runs.
# Optional DOLIOS_REF pins a branch, tag, or SHA. The default remains the main
# branch. Once a release tag exists, pin it (for example DOLIOS_REF=v0.5.0):
#   curl -fsSL https://raw.githubusercontent.com/themark-net/dolios/main/install.sh | DOLIOS_REF=v0.5.0 sh

set -eu

REPO=themark-net/dolios
REPO_URL=https://github.com/${REPO}.git
DEFAULT_REF=main
SHIM="${HOME:-}/.local/bin/dolios"

stage=
shimtmp=

cleanup() {
  if [ -n "${stage:-}" ] && [ -d "$stage" ]; then
    rm -rf "$stage"
  fi
  if [ -n "${shimtmp:-}" ] && [ -e "$shimtmp" ]; then
    rm -rf "$shimtmp"
  fi
  return 0
}
trap cleanup EXIT

# Refuse root before flags, dry-run, or version. Tests stub `id` on PATH.
uid=$(id -u)
if [ "$uid" = "0" ] && [ "${DOLIOS_ALLOW_ROOT:-}" != "1" ]; then
  printf '%s\n' "dolios install: refusing to run as root. Set DOLIOS_ALLOW_ROOT=1 to override (containers only)." >&2
  exit 1
fi

if [ -z "${HOME:-}" ]; then
  printf '%s\n' "dolios install: HOME is not set" >&2
  exit 1
fi

if [ "${DOLIOS_REF+x}" = "x" ]; then
  case "${DOLIOS_REF}" in
    *[![:space:]]*) ;;
    *)
      printf '%s\n' "dolios install: DOLIOS_REF is empty" >&2
      exit 1
      ;;
  esac
fi
REF=$(printf '%s' "${DOLIOS_REF:-$DEFAULT_REF}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
case "$REF" in
  ""|*..*|/*|*/|*'*'*|*['$`']*)
    printf '%s\n' "dolios install: invalid ref" >&2
    exit 1
    ;;
esac
# Directory name for ~/.local/share/dolios/<ref>; slashes become dashes.
REF_DIR=$(printf '%s' "$REF" | tr '/' '-')
DEST="${HOME}/.local/share/dolios/${REF_DIR}"

version=0
dry_run=0
no_setup=0
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version=1 ;;
    --dry-run) dry_run=1 ;;
    --no-setup) no_setup=1 ;;
    -h|--help)
      printf '%s\n' "Usage: install.sh [--dry-run] [--version] [--no-setup]"
      printf '%s\n' "Installs ${REF} under \$HOME/.local/share/dolios and a shim at \$HOME/.local/bin/dolios."
      printf '%s\n' "Default ref is ${DEFAULT_REF}. DOLIOS_REF: pin a branch, tag, or SHA."
      printf '%s\n' "DOLIOS_INSTALL_SOURCE: copy that directory instead of cloning."
      printf '%s\n' "DOLIOS_ALLOW_ROOT=1: allow uid 0."
      exit 0
      ;;
    *)
      printf '%s\n' "dolios install: unknown argument: $1" >&2
      exit 2
      ;;
  esac
  shift
done

if [ "$version" = "1" ]; then
  printf '%s\n' "$REF"
  exit 0
fi

src="${DOLIOS_INSTALL_SOURCE:-}"
if [ "$dry_run" = "1" ]; then
  printf '%s\n' "ref: ${REF}"
  printf '%s\n' "dry_run: true"
  if [ -n "$src" ] && [ -d "$src" ]; then
    printf '%s\n' "copy: ${src} -> ${DEST}"
    printf '%s\n' "git fetch --depth 1 origin ${REF} (skipped; DOLIOS_INSTALL_SOURCE is set)"
  else
    printf '%s\n' "git fetch --depth 1 origin ${REF} -> ${DEST}"
  fi
  printf '%s\n' "shim: ${SHIM}"
  exit 0
fi

parent=$(dirname "$DEST")
mkdir -p "$parent"
stage="${parent}/.stage.$$"
rm -rf "$stage"

if [ -n "$src" ] && [ -d "$src" ]; then
  mkdir -p "$stage"
  cp -a "${src}/." "$stage/"
else
  if ! command -v git >/dev/null 2>&1; then
    printf '%s\n' "dolios install: git is required, or set DOLIOS_INSTALL_SOURCE to a local checkout" >&2
    exit 1
  fi
  GIT_TERMINAL_PROMPT=0
  export GIT_TERMINAL_PROMPT
  mkdir -p "$stage"
  git init --quiet "$stage"
  git -C "$stage" remote add origin "$REPO_URL"
  if ! git -C "$stage" fetch --depth 1 origin "$REF"; then
    printf '%s\n' "dolios install: ref '${REF}' does not exist on ${REPO}" >&2
    exit 1
  fi
  git -C "$stage" checkout --force --quiet FETCH_HEAD
fi

if [ ! -f "${stage}/dolios" ]; then
  printf '%s\n' "dolios install: ${REF} has no dolios launcher" >&2
  exit 1
fi
chmod +x "${stage}/dolios"

old="${DEST}.old.$$"
rm -rf "$old"
if [ -e "$DEST" ]; then
  mv "$DEST" "$old"
fi
mv "$stage" "$DEST"
stage=
rm -rf "$old"

mkdir -p "$(dirname "$SHIM")"
shimtmp="${SHIM}.tmp.$$"
# shellcheck disable=SC2016
printf '%s\n' '#!/bin/sh' "exec '$(printf '%s' "${DEST}/dolios" | sed "s/'/'\\\\''/g")' \"\$@\"" > "$shimtmp"
chmod 755 "$shimtmp"
mv "$shimtmp" "$SHIM"
shimtmp=

printf '%s\n' "installed: ${REF}"
printf '%s\n' "shim: ${SHIM}"

if [ "$no_setup" = "0" ] && [ -t 0 ]; then
  exec "${DEST}/dolios" setup
fi

if [ "$no_setup" = "0" ]; then
  printf '%s\n' "no TTY; run: dolios setup"
fi
}
