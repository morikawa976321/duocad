#!/usr/bin/env bash
# 今の方式(除外つき)と1回目のレベルセットを、同じ条件で交互に1本ずつ回して所要時間を測る
export PYTHONIOENCODING=utf-8 OMP_NUM_THREADS=3 OPENBLAS_NUM_THREADS=3 MKL_NUM_THREADS=3
LAB=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for c in dilution120 path600 dilution300; do
  cd $LAB/ref
  s=$(date +%s); repo/.venv/Scripts/python.exe -u keepout.py baseline $c A > ../logs/timing_base_$c.log 2>&1; e=$(date +%s)
  echo "current  $c wall=$((e-s))s $(grep '^baseline' ../logs/timing_base_$c.log | cut -c1-120)"
  cd $LAB/lanes/levelset
  s=$(date +%s); .venv/Scripts/python.exe -u ls_timing/lsopt.py $c > $LAB/logs/timing_ls_$c.log 2>&1; e=$(date +%s)
  cd $LAB/ref
  r=$(repo/.venv/Scripts/python.exe score2.py $c ../lanes/levelset/ls_timing_out/cand_$c.npz --json rescored/timing_ls_$c.json > /dev/null 2>&1; repo/.venv/Scripts/python.exe -c "import json;d=json.load(open('rescored/timing_ls_$c.json',encoding='utf-8'));print(d['valid'],d['reasons'],'vol',round(d.get('volume_mm3') or 0),'sf',d.get('safety_factor') and round(d['safety_factor'],2),'fine',d.get('safety_factor_fine') and round(d['safety_factor_fine'],2))")
  echo "levelset $c wall=$((e-s))s $r"
done
