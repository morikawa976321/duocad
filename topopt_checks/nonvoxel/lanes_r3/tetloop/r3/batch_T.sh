#!/bin/bash
# 段取り3(反復全体)と段取り2(仕上げだけ)の T。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
$P r3/tloop.py dilution120 --arm T --tag s3_dilution120_T
for c in path600 dilution300; do
  $P r3/tloop.py $c --arm T --from-psi2 <lab>/lanes/levelset/ls_out2/${c}_psi2.npy --tag s2b_${c}_T
done
for c in path600 dilution300; do
  $P r3/tloop.py $c --arm T --tag s3_${c}_T
done
