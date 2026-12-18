#!/bin/bash
# 段取り4の残り: 交差と段取り2の形を、反復の網目と細かい網目で測る(丸めは1形 7 分かかるので反復全体の形だけ)。
cd <lab>/lanes/tetloop
export PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
O=r3/out
items=""
for s in x_dilution120_TV x_path600_VT x_path600_TV s2b_dilution120_V s2b_dilution120_T s2b_path600_V s2b_path600_T s2b_dilution300_V s2b_dilution300_T s3_dilution300_V; do
  c=${s#*_}; c=${c%_*}
  [ -f $O/score2_$s.json ] || $P <lab>/ref/score2.py $c $O/$s.npz --json $O/score2_$s.json > /dev/null 2>&1
  items="$items $c=$O/$s.npz=$O/m_$s.json"
done
$P r3/measure.py $items --what loop,fine
$P r3/measure.py dilution120=$O/s3_dilution120_T.npz=$O/m_s3_dilution120_T_round.json --what round
