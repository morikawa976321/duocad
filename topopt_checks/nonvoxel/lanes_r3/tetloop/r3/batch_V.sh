#!/bin/bash
# 段取り2(仕上げだけ)と段取り3(反復全体)の V。1本の仕事で順に回す。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
for c in dilution120 path600 dilution300; do
  $P r3/tloop.py $c --arm V --from-psi2 <lab>/lanes/levelset/ls_out2/${c}_psi2.npy --tag s2b_${c}_V
done
for c in dilution120 path600 dilution300; do
  $P r3/tloop.py $c --arm V --tag s3_${c}_V
done
