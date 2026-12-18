#!/bin/bash
# 引数1 のログに 引数2 の文字列が N 個(引数3)以上現れるか、引数4.. の仕事のどれかが終わるまで待つ。
cd <lab>/lanes/tetloop
log=$1; pat=$2; n=$3; shift 3
while true; do
  c=$(grep -c "$pat" "$log" 2>/dev/null); c=${c:-0}
  if [ "$c" -ge "$n" ]; then echo "== $pat x$c in $log"; exit 0; fi
  for j in "$@"; do
    st=$(PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "import json;print(json.load(open('../../jobs/$j.json')).get('state'))" 2>/dev/null)
    if [ "$st" = "done" ] || [ "$st" = "killed" ] || [ "$st" = "failed" ]; then echo "== $j $st"; tail -3 ../../jobs/$j.log | cut -c1-200; exit 0; fi
  done
  sleep 60
done
