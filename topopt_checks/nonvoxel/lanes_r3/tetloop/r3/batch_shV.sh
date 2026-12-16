#!/bin/bash
# 段取り5: V の反復全体を格子の原点をずらして回す(0.667 mm のセルの 1/2 と 1/4)。採点は元の格子。
# 続けて、同じ形を網目の種だけ変えて測る(SF_T の網目による揺れ)。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
O=r3/out
for c in dilution120 path600; do
  for d in 0.333 0.167; do
    t=sh_${c}_V_d${d#0.}
    $P r3/tloop.py $c --arm V --shift $d --tag $t
    $P <lab>/ref/score2.py $c $O/$t.npz --json $O/score2_$t.json > /dev/null 2>&1
  done
done
$P r3/measure.py dilution120=$O/s3_dilution120_V.npz=$O/mseed_s3_dilution120_V.json path600=$O/s3_path600_V.npz=$O/mseed_s3_path600_V.json --what loop --seeds 1,2,3
