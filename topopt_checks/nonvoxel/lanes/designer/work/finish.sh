cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)/lanes/designer"
until grep -q "^DONE" work/search_d300.log 2>/dev/null || grep -q Traceback work/s_d300.out 2>/dev/null; do sleep 10; done
mkdir -p designer/tuned
cp work/best_p600.json designer/tuned/path600.json
cp work/best_d120.json designer/tuned/dilution120.json
[ -f work/best_d300.json ] && cp work/best_d300.json designer/tuned/dilution300.json
.venv/Scripts/python.exe designer/build.py > /dev/null
for c in dilution120 dilution300 path600 path3000; do
  .venv/Scripts/python.exe <lab>/ref/score.py $c submissions/$c.npz --json work/score_$c.json > /dev/null 2>&1
  .venv/Scripts/python.exe -c "
import json; r=json.load(open('work/score_$c.json')); print('$c', {k: (round(r[k],2) if isinstance(r.get(k),float) else r.get(k)) for k in ['valid','reasons','volume_mm3','safety_factor','peak_mpa','sf_tilt15_worst','min_width_mm','thin_points']})"
done
