#!/bin/sh
# 所要時間の比較の追加(CPU)。chainT.sh は S2 → 手置き A の順に1回ずつだった。順を逆にして path600 を2往復する(1回ずつは機械の混み具合で ±20% 振れる)。
# LAB_FEM_DEVICE=cpu を付けて start すること。
PY=.venv/Scripts/python.exe
for i in 2 3; do
  $PY r3/run_e2e.py path600 none THA$i --hand A
  $PY r3/run_e2e.py path600 S2 TS2$i
done
