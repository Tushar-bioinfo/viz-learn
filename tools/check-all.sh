#!/usr/bin/env bash
# Rebuild and check every example deck, lesson and page, recompute the example numbers, and check the manifests.
# Usage: tools/check-all.sh            Outputs: out/check/<example>/ (contact sheet, per-slide shots, numbers.txt)
# Passing = every build "0 errors  0 warnings", every check "check: 0 warnings", every verify "ALL OK", manifests "OK".
# The stages and which of them run side by side: tools/check_all.py
exec python3 "$(dirname "$0")/check_all.py"
