#!/usr/bin/env bash
# 5 条件(引数で絞れる)の提出物 submissions2/<case>.npz を同じ既定値で作り直す。時間は ls_out2/<case>_time.json
set -u
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=3
for c in ${@:-dilution120 path600 dilution300 path3000 hanger90}; do
  .venv/Scripts/python.exe ls/run2.py "$c" > "ls_out2/run_$c.txt" 2>&1
  tail -1 "ls_out2/run_$c.txt"
done
