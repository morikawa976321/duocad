#!/bin/sh
# 使い方: sh gs/batch.sh <tag> "<case> <args>" ...   各行を順に作って採点し、gs/out/<tag>_<case>.{log,npz,score.json} に置く
tag=$1; shift
for spec in "$@"; do
  set -- $spec; c=$1; shift
  .venv/Scripts/python.exe -u gs/run.py $c --out gs/out/${tag}_$c.npz "$@" > gs/out/${tag}_$c.log 2>&1
  .venv/Scripts/python.exe <lab>/ref/score.py $c gs/out/${tag}_$c.npz --json gs/out/${tag}_$c.score.json > /dev/null 2>&1
  .venv/Scripts/python.exe -c "import json;d=json.load(open('gs/out/${tag}_$c.score.json'));print('$tag $c',d['valid'],d['reasons'],round(d.get('volume_mm3') or 0),d.get('safety_factor'),d.get('sf_tilt15_worst'),d.get('min_width_mm'))" >> gs/out/summary.txt
done
