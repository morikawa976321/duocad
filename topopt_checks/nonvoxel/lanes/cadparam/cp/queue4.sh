#!/bin/bash
# queue3 の終了を待ってから、path600 を幅の直った型でやり直す(前の最良形から始める)
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
until [ -f out/queue3.done ]; do sleep 30; done
cp results/path600.json out/path600_v1.json
mv out/path600_path_column.json out/path600_path_column_v1.json 2>/dev/null
$PY cp/opt.py path_column path600 200 out/path600_v1.json > out/path600_v2.out 2>&1
echo done > out/queue4.done
