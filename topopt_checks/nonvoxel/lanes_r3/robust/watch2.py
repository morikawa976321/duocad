"""一覧の済んだ数が n に届くか、異常で終わる。 python watch2.py <n> <一覧…>"""
import subprocess, sys, time; from pathlib import Path
import memguard
H = Path(__file__).resolve().parent; O = H / "out"; n = int(sys.argv[1]); T = [l.split()[2] for p in sys.argv[2:] for l in (H / p).read_text().splitlines() if l.strip()]; low = 0; t0 = time.time()
ok = lambda t: (O / f"{t}.score2.json").exists() or ((O / f"{t}.json").exists() and not (O / f"{t}.npz").exists())
while True:
    k = sum(map(ok, T)); low = low + 1 if memguard._avail() < 1.5 else 0; J = H.parents[1] / "jobs"; oom = sum(p.read_text(encoding="utf-8", errors="replace").count("メモリ切れ(やり直し)") for p in J.glob("*.log") if p.stat().st_mtime > t0)
    ls = subprocess.run([sys.executable, str(H.parents[1] / "job.py"), "list"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    why = "数がそろった" if k >= n else "空きメモリ不足" if low >= 4 else "係が全部止まった" if ls.count(" running ") == 0 else None
    if why: print(time.strftime("%H:%M"), why, f"済 {k}/{len(T)} メモリ切れ {oom} 空き {memguard._avail():.1f} GB"); print(ls); break
    time.sleep(30)
