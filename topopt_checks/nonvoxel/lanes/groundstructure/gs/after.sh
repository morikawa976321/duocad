#!/bin/sh
# 前のバッチ(run.py)が終わるのを待ってから batch.sh を回す
while powershell -NoProfile -Command "if (Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { \$_.CommandLine -like '*gs/run.py*' -or \$_.CommandLine -like '*score.py*' }) { exit 0 } else { exit 1 }"; do sleep 20; done
sh gs/batch.sh "$@"
