#!/usr/bin/env bash
# 사용: make_engine.sh <base|halt|name|all> <대상 폴더>  — 엔진 사본에 수정안을 적용한다(저장소 엔진은 그대로).
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd); here=$root/research/engine_fixes; dst=$2
mkdir -p "$dst"; cp -r "$root/minervini" "$root/tests" "$root/.github" "$root/docs" "$dst/"
case "$1" in base) p=() ;; halt) p=(1-halt) ;; name) p=(2-name) ;; all) p=(1-halt 2-name 3-time 4-halt-warning) ;; *) echo "unknown $1"; exit 1 ;; esac
cd "$dst"; for x in "${p[@]}"; do patch -p1 --no-backup-if-mismatch < "$here/patches/$x.patch"; done
