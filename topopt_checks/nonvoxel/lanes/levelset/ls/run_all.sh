#!/usr/bin/env bash
# 4 条件を作り直して採点する: bash ls/run_all.sh [case ...]（LSARGS で lsopt.py の引数を足せる）
# 候補は ls_out/cand_<case>.npz。合格かつ今の提出物より軽いときだけ submissions/ を差し替える。
set -e
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
CASES=${@:-dilution120 dilution300 path600 path3000}
mkdir -p ls_out
for c in $CASES; do
  $PY ls/lsopt.py "$c" $LSARGS > "ls_out/run_$c.txt" 2>&1 || echo "$c lsopt failed"
  $PY ls/accept.py "$c" || echo "$c accept failed"
done
