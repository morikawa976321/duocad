"""1本を「作る → 15°の採点(0.667 mm・24方向) → score2」の順に回す。できているものは飛ばす。

    python one.py <peel|plus|core|ls|lsc|grow|gs> <case> <tag> [dx dy dz(mm)]

grow = 表面の成長 → 修理(出発形は out/peel_<case>_s0.npz。無ければ何もせず戻る)、gs = 骨組み配置の2回目。
作る段階が形(.npz)も .json も残さずに終わったとき(例外・強制終了など)は、out/<tag>.json に
{"state":"fail","warning":<標準エラーの最後の数行か終了コード>,"returncode":<終了コード>} を残す。
"""
import collections, json, os, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; OUT = HERE / "out"
PY = lambda lane: str(LAB / "lanes" / lane / ".venv" / "Scripts" / "python.exe")
if (HERE / "threads.txt").exists():   # 流している途中でも1本あたりのスレッド数を変えられるように
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"): os.environ[k] = (HERE / "threads.txt").read_text().strip()
LAST = {}   # 直近の run() の終了コードと標準エラーの末尾
def run(cmd, cwd):
    print(">>", " ".join(map(str, cmd)), flush=True); tail = collections.deque(maxlen=12)
    p = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd), stderr=subprocess.PIPE)
    for raw in p.stderr:
        try: line = raw.decode("utf-8")
        except UnicodeDecodeError: line = raw.decode("cp932", "replace")
        try: sys.stderr.write(line); sys.stderr.flush()
        except Exception: pass
        if line.strip(): tail.append(line.rstrip())
    rc = p.wait(); LAST.update(rc=rc, tail=list(tail)); return rc
def put_json(path, d):
    t = path.with_name(path.name + f".{os.getpid()}.tmp"); t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(t, path)
method, case, tag = sys.argv[1:4]; sh = [float(x) for x in sys.argv[4:7]] or [0, 0, 0]
if method not in ("peel", "plus", "core", "corec", "plus2", "ls", "lsc", "grow", "gs") and not method.startswith(("fix-", "ball-")): raise SystemExit(f"知らない方式: {method}")
npz = OUT / f"{tag}.npz"; start = OUT / f"peel_{case}_s0.npz"
if not (npz.exists() or (OUT / f"{tag}.json").exists()):
    if method == "grow" and not start.exists(): print("RESULT", tag, "出発形が無い", start.name, flush=True); raise SystemExit(2)   # 方式の結果ではないので json は残さない
    LAST.clear()
    if method in ("peel", "plus"):
        run([PY("tilt"), HERE / "peelplus.py", case, tag, "--shift", *sh, *(["--alpha", 0, "--no-ball"] if method == "peel" else [])], LAB / "lanes" / "tilt")
    elif method == "core":
        run([PY("coresdf"), HERE / "wrap.py", "core", case, npz, sh[0] / 2.0], LAB / "lanes" / "coresdf")
    elif method == "plus2":
        if not (OUT / f"plus_{case}_s0.json").exists(): print("RESULT", tag, "plus がまだ", flush=True); (HERE / "claims" / tag).unlink(missing_ok=True); raise SystemExit(2)
        run([PY("tilt"), HERE / "plus2.py", case, tag], LAB / "lanes" / "tilt")
    elif method == "corec":
        run([PY("coresdf"), HERE / "wrap.py", "corec", case, npz, 0], LAB / "lanes" / "coresdf")
    elif method == "ls":
        run([PY("lsnull"), HERE / "wrap.py", "ls", case, npz, sh[0] / 2.0], LAB / "lanes" / "lsnull")
    elif method == "lsc":
        run([PY("tilt"), HERE / "wrap.py", "lsc", case, npz, 0], LAB / "lanes" / "tilt")
    elif method == "grow":
        run([PY("relight"), HERE / "wrap.py", "grow", case, npz, start], LAB / "lanes" / "relight")
    elif method.startswith("fix-"):   # fix-<方式>: その方式の完成形に共通の仕上げを掛ける
        src = OUT / f"{method[4:]}_{case}_s0.npz"
        if not src.exists(): print("RESULT", tag, "直す形が無い", flush=True); raise SystemExit(2)
        run([PY("relight"), HERE / "wrap.py", "fix", case, npz, src], LAB / "lanes" / "relight")
    elif method == "ball-peel":   # 今の方式の完成形に球だけ足す(傾きなし)
        src = OUT / f"peel_{case}_s0.npz"
        if not src.exists(): print("RESULT", tag, "直す形が無い", flush=True); raise SystemExit(2)
        run([PY("tilt"), HERE / "ballonly.py", case, src, npz], LAB / "lanes" / "tilt")
    elif method == "gs":
        run([PY("groundstructure"), HERE / "wrap.py", "gs", case, npz, 0], LAB / "lanes" / "groundstructure")
    if not (npz.exists() or (OUT / f"{tag}.json").exists()):
        rc, tail = LAST.get("rc"), LAST.get("tail") or []
        why = " | ".join(tail[-5:])[-700:] or f"終了コード {rc}"
        if rc == 77:   # メモリの見張りが止めた。方式の結果ではないので残さず、印を外して後で流し直す
            (HERE / "claims" / tag).unlink(missing_ok=True); print("RESULT", tag, "メモリ切れ(やり直し)", flush=True); raise SystemExit(77)
        if rc == 0: why = "終了コード 0 だが形も json も残らなかった。" + (why if tail else "")
        put_json(OUT / f"{tag}.json", {"state": "fail", "warning": why, "returncode": rc}); print("作る段階が形を残さず終わった", rc, why, flush=True)
if npz.exists():
    if not (OUT / f"{tag}.tilt.json").exists(): run([PY("tilt"), HERE / "wrap.py", "tilt", case, npz, OUT / f"{tag}.tilt.json"], LAB / "lanes" / "tilt")
    if not (OUT / f"{tag}.score2.json").exists(): run([PY("tilt"), HERE / "wrap.py", "score2", case, npz, OUT / f"{tag}.score2.json"], LAB / "lanes" / "tilt")
    s, t = (json.loads((OUT / f"{tag}.{k}.json").read_text(encoding="utf-8")) for k in ("score2", "tilt"))
    print("RESULT", tag, "合格" if s["valid"] else s["reasons"], round(s.get("volume_mm3") or 0), s.get("safety_factor"), s.get("min_width_mm"), {k: v for k, v in t.get("factor3", {}).items() if not isinstance(v, list)}, flush=True)
else: print("RESULT", tag, "形なし", flush=True)
