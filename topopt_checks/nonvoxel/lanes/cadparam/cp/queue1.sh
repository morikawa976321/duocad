#!/bin/bash
# dilution120 の最適化が終わるのを待ってから、残りの条件を順に回す
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
while MSYS2_ARG_CONV_EXCL="*" tasklist /FI "PID eq 40860" | grep -q 40860; do sleep 30; done
$PY cp/opt.py path_column path600 250 > out/path600_path_column.out 2>&1
$PY cp/opt.py dil_deep dilution300 250 > out/dilution300_dil_deep.out 2>&1
echo done > out/queue1.done
