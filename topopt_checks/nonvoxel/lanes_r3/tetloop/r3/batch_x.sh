#!/bin/bash
# 1 題材の 2×2(反復 V/T × 仕上げ V/T)の残りの仕上げと、完成形の測定(score2 と四面体の物差し)。 bash r3/batch_x.sh <case>
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
c=$1
O=r3/out
$P r3/tloop.py $c --arm V --finish T --from-psi2 $O/s3_${c}_V_psi2.npy --tag x_${c}_VT
$P r3/tloop.py $c --arm T --finish V --from-psi2 $O/s3_${c}_T_psi2.npy --tag x_${c}_TV
items=""
for s in s3_${c}_V s3_${c}_T x_${c}_VT x_${c}_TV s2b_${c}_V s2b_${c}_T; do
  [ -f $O/$s.npz ] || continue
  $P <lab>/ref/score2.py $c $O/$s.npz --json $O/score2_$s.json > /dev/null 2>&1
  items="$items $c=$O/$s.npz=$O/m_$s.json"
done
$P r3/measure.py $items --what loop,e02,fine,round
