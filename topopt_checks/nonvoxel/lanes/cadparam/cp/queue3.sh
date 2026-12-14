#!/bin/bash
# queue2(path600)の終了を待ってから、dilution300(頬板つき)と path3000 を回す
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
until [ -f out/queue2.done ]; do sleep 30; done
sub() { [ -f out/$1_$2.json ] && cp out/$1_$2.json results/$1.json && $PY cp/make_submissions.py $1 >> out/scores.txt 2>&1; }
$PY cp/opt.py dil_cheek dilution300 260 > out/dilution300_dil_cheek.out 2>&1; sub dilution300 dil_cheek
echo done > out/queue3a.done
$PY cp/opt.py path_column path3000 200 > out/path3000_path_column.out 2>&1; sub path3000 path_column
echo done > out/queue3.done
