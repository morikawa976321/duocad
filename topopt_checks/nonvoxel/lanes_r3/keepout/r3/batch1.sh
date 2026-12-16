#!/bin/sh
# 小型3条件の自動除外(S2)を順に回す。1本ずつ(1担当2本まで)。
PY=.venv/Scripts/python.exe
for c in dilution120 path3000 dilution300; do
  $PY r3/run_e2e.py $c S2 S2
done
