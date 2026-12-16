#!/usr/bin/env bash
# Checks the entry points a plugin library exports: both V2 entry points, and
# neither the V1 nor the legacy one. jobworkerp falls back to those when a
# library exports them, and calling them across separately built binaries is
# undefined behaviour.
#
# Usage: check-plugin-exports.sh LIBRARY...
#
# A shell script, not Python, so that it also runs on build runners without
# Python. Reads the symbols with nm: `nm -D` on Linux, `nm -gU` on macOS, where
# symbols carry a leading underscore. Bash 3.2 compatible (macOS).
set -euo pipefail

REQUIRED="load_multi_method_plugin_v2 free_multi_method_plugin_v2"
FORBIDDEN="load_multi_method_plugin load_plugin"

if [ "$#" -eq 0 ]; then
  echo "::error::no library was given"
  exit 1
fi
if ! command -v nm >/dev/null 2>&1; then
  echo "::error::nm is not installed"
  exit 1
fi

if [ "$(uname -s)" = Darwin ]; then
  prefix=_
  exported_symbols() { nm -gU "$1" | awk '{ print $NF }'; }
else
  prefix=
  # Versioned symbols print as name@VERSION.
  exported_symbols() { nm -D --defined-only "$1" | awk '{ sub(/@.*/, "", $NF); print $NF }'; }
fi

failed=0
for file in "$@"; do
  if [ ! -f "${file}" ]; then
    echo "::error::${file} does not exist"
    failed=1
    continue
  fi
  if ! exported=$(exported_symbols "${file}"); then
    echo "::error::could not read the exported symbols of ${file}"
    failed=1
    continue
  fi
  ok=1
  # Checking the required symbols first also guards the absence checks: a
  # symbol list that could not be read would pass every one of them.
  for symbol in ${REQUIRED}; do
    if ! grep -qxF -- "${prefix}${symbol}" <<<"${exported}"; then
      echo "::error::${file} does not export the entry point ${symbol}"
      ok=0
    fi
  done
  for symbol in ${FORBIDDEN}; do
    if grep -qxF -- "${prefix}${symbol}" <<<"${exported}"; then
      echo "::error::${file} exports the legacy entry point ${symbol}"
      ok=0
    fi
  done
  if [ "${ok}" = 1 ]; then
    echo "${file}: exports the V2 entry points only"
  else
    failed=1
  fi
done
exit "${failed}"
