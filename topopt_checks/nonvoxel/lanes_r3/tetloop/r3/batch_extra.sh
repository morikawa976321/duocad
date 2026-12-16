#!/bin/bash
# 裏取り: 段取り2の1回目で T が 2.0 を割った修理後の形(15,619 mm³)をボクセルと細かい四面体で測る。
# 段取り6: levelset 2回目の path3000(ボクセルで 1.20)を四面体で測る。
cd <lab>/lanes/tetloop
export PYTHONIOENCODING=utf-8 LS_AMG_CELLS=50000
P=.venv/Scripts/python.exe
O=r3/out
LS=<lab>/lanes/levelset/submissions2
$P <lab>/ref/score2.py dilution120 $O/s2_dilution120_T.npz --json $O/score2_s2_dilution120_T.json > /dev/null 2>&1
$P <lab>/ref/score2.py path3000 $LS/path3000.npz --json $O/score2_ls2_path3000.json > /dev/null 2>&1
$P r3/measure.py dilution120=$O/s2_dilution120_T.npz=$O/m_s2_dilution120_T.json path3000=$LS/path3000.npz=$O/m_ls2_path3000.json --what loop,fine
$P r3/tloop.py dilution120 --arm V --shift 0.333 --tag sh_dilution120_V_d333
$P <lab>/ref/score2.py dilution120 $O/sh_dilution120_V_d333.npz --json $O/score2_sh_dilution120_V_d333.json > /dev/null 2>&1
