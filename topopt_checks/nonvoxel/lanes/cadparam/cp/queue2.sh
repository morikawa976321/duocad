#!/bin/bash
# queue1 の終了(out/queue1.done)を待ってから path600 と path3000 を回し、提出物を作って採点する
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
until [ -f out/queue1.done ]; do sleep 30; done
submit() {  # case model
  mkdir -p results
  [ -f out/$1_$2.json ] && cp out/$1_$2.json results/$1.json && $PY cp/make_submissions.py $1 >> out/scores.txt 2>&1
}
submit dilution300 dil_deep
$PY cp/opt.py path_column path600 250 > out/path600_path_column.out 2>&1; submit path600 path_column
echo done > out/queue2.done
