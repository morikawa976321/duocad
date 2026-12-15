# 残りの条件を 2 本ずつ流す。path3000 の 0.667 mm 段が終わるのを待ってから 2 本目の列を始める
cd "$(dirname "$0")/.."
PY=.venv/Scripts/python.exe
( for c in path600 dilution300; do $PY gs2/run.py $c > gs2/out/run_$c.txt 2>&1; done ) &
( until grep -q "wrote\|無かった\|Error" gs2/out/run_path3000_tierA3.txt; do sleep 30; done
  $PY gs2/p3000_diag.py gs2/out/path3000_tierA3.npz gs2/out/path3000_tierA3_psi3.npy ../levelset/submissions/path3000.npz > gs2/out/p3000_diag.txt 2>&1
  $PY gs2/run.py hanger90 > gs2/out/run_hanger90.txt 2>&1 ) &
wait
