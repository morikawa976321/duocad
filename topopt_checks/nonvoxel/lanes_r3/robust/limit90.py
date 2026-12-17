"""wrap.py gs / grow が 90 分を超えたら、その計算だけを止める(one.py が「形なし」として記録する)。aft-4・aft-5 が終われば終わる。"""
import json, subprocess, time
from pathlib import Path
L = Path(__file__).resolve().parents[2]
PS = "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | ? { $_.CommandLine -match 'wrap.py (gs|grow) ' } | % { '{0} {1:n0} {2}' -f $_.ProcessId, ((Get-Date)-$_.CreationDate).TotalMinutes, $_.CommandLine }"
while True:
    out = subprocess.run(["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", PS], capture_output=True, text=True, errors="replace", creationflags=0x08000000).stdout
    for l in out.splitlines():
        p = l.split()
        if len(p) > 2 and p[0].isdigit() and int(p[1].replace(",", "")) >= 90: print(time.strftime("%H:%M"), "打ち切り", l[:200], flush=True); subprocess.run(["taskkill", "/F", "/T", "/PID", p[0]], capture_output=True, creationflags=0x08000000)
    if not any(json.loads((L / f"jobs/{j}.json").read_text(encoding="utf-8")).get("state") in ("running", "queued") for j in ("aft-4", "aft-5")): break
    time.sleep(60)
