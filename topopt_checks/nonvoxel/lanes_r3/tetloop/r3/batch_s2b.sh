#!/bin/bash
# 段取り2(仕上げだけ)の残り。V と T を順に。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
PS=<lab>/lanes/levelset/ls_out2
for c in dilution120 path600 dilution300; do
  $P r3/tloop.py $c --arm V --from-psi2 $PS/${c}_psi2.npy --tag s2b_${c}_V
done
for c in path600 dilution300; do
  $P r3/tloop.py $c --arm T --from-psi2 $PS/${c}_psi2.npy --tag s2b_${c}_T
done
