#!/bin/sh
# 所要時間の比較(自動の除外 S2 と手置き A を、同じ CPU 条件で交互に)。LAB_FEM_DEVICE=cpu を付けて start すること。
PY=.venv/Scripts/python.exe
until grep -q '"state": "done"' <lab>/jobs/keepout-chainX.json; do sleep 20; done
for c in path600 dilution120; do
  $PY r3/run_e2e.py $c S2 TS2
  $PY r3/run_e2e.py $c none THA --hand A
done
sh r3/chainW2.sh
sh r3/chainT2.sh
sh r3/chainW3.sh
