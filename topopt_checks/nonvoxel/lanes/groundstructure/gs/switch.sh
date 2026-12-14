#!/bin/sh
while ! grep -q "^H path600" gs/out/summary.txt; do sleep 15; done
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='sh.exe'\" | Where-Object { \$_.CommandLine -like '*batch.sh H*' -or \$_.CommandLine -like '*--tilt-guard 1.0*' } | ForEach-Object { Stop-Process -Id \$_.ProcessId -Force }"
sleep 3
sh gs/batch.sh I "dilution120 --tilt-sf 0 --iters 30" "path3000 --tilt-sf 1.0 --iters 30"
sh gs/batch.sh J "path3000 --lp-pickle gs/out/lp_path3000.pkl --iters 30 --tilt-guard 1.0"
