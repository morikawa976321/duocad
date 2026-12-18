#!/bin/bash
# 引数の仕事のどれかが終わるまで待つ(job.py wait を 60 秒ずつ回す)。終わった仕事の名前と末尾を出す。
cd <lab>/lanes/tetloop
while true; do
  for n in "$@"; do
    st=$(PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "import json,sys;print(json.load(open('../../jobs/$n.json')).get('state'))" 2>/dev/null)
    if [ "$st" = "done" ] || [ "$st" = "killed" ] || [ "$st" = "failed" ]; then
      echo "== $n $st"; tail -5 ../../jobs/$n.log | cut -c1-200; exit 0
    fi
  done
  sleep 60
done
