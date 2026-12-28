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
PEELS = {"pA-hull": ["--score", "adjoint"], "pB": [], "pC-hull": ["--score", "adjoint"], "pD-hull": ["--score", "adjoint"], "pE-hull": ["--score", "adjoint"], "pF-hull": ["--score", "adjoint"], "pG-hull": ["--score", "adjoint"], "pH-hull": ["--score", "adjoint"], "pI-hull": ["--score", "adjoint"], "pI-dom": ["--score", "adjoint", "--start", "domain"], "pI-sig": ["--score", "adjoint"], "pI-mix": ["--score", "adjoint"], "pI-dsig": ["--score", "adjoint", "--start", "domain"], "pI-str": ["--score", "stress"], "pI-a0": ["--score", "adjoint", "--alpha", "0"], "pK-hull": ["--score", "adjoint"], "pL-hull": ["--score", "adjoint"]}   # 削る方式の試作(peels_wrap.py。pA- の頭は第1版 peels_v1.py で回る)
if method not in PEELS and method not in ("peel", "plus", "core", "corec", "corec2", "corec3", "corec4", "corec5", "corec6", "corec7", "corec8", "corec9", "corec10", "corec11", "corec12", "corec13", "plus2", "ls", "lsc", "lsc2", "lsc3", "lsc4", "lsc5", "lsc6", "lsc7", "lsc8", "lsc9", "lsc10", "lsc11", "grow", "gs", "solid") and not method.startswith(("fix-", "ball-", "sh-", "s2-", "s3-", "s4-", "s5-", "s6-", "s7-", "s8-", "s9-", "sA-", "sB-", "sC-", "sD-", "sE-", "sF-", "sG-", "sH-", "pr-", "q2-", "q3-", "q4-", "q5-", "q6-", "q7-", "q8-", "q9-", "qA-", "qB-", "qC-", "qD-", "qE-", "qF-", "qG-", "qH-")): raise SystemExit(f"知らない方式: {method}")
if method.endswith("-mix"): os.environ["PEEL_START2"] = str(HERE / "mix" / f"{case}.npy")      # mix.py で作っておく
if "-alt" in method: b_ = method[method.index("pI-alt"):]; os.environ["PEEL_BLOCK"] = str(HERE / "alt" / f"{case}_{b_[6:]}.npz"); PEELS[b_] = list(PEELS["pI-hull"])      # alt.py で作っておく
if method.endswith("sig"): os.environ["PEEL_SIG"] = "1.5"
npz = OUT / f"{tag}.npz"; start = OUT / f"peel_{case}_s0.npz"
if not (npz.exists() or (OUT / f"{tag}.json").exists()):
    if method == "grow" and not start.exists(): print("RESULT", tag, "出発形が無い", start.name, flush=True); raise SystemExit(2)   # 方式の結果ではないので json は残さない
    LAST.clear()
    if method in ("peel", "plus"):
        run([PY("tilt"), HERE / "peelplus.py", case, tag, "--shift", *sh, *(["--alpha", 0, "--no-ball"] if method == "peel" else [])], LAB / "lanes" / "tilt")
    elif method == "core":
        run([PY("coresdf"), HERE / "wrap9.py", "core", case, npz, sh[0] / 2.0], LAB / "lanes" / "coresdf")
    elif method == "plus2":
        if not (OUT / f"plus_{case}_s0.json").exists(): print("RESULT", tag, "plus がまだ", flush=True); (HERE / "claims" / tag).unlink(missing_ok=True); raise SystemExit(2)
        run([PY("tilt"), HERE / "plus2.py", case, tag], LAB / "lanes" / "tilt")
    elif method in ("corec", "corec2", "corec3", "corec4", "corec5", "corec6", "corec7", "corec8", "corec9"):
        run([PY("coresdf"), HERE / "wrap9.py", method, case, npz, 0], LAB / "lanes" / "coresdf")
    elif method == "ls":
        run([PY("lsnull"), HERE / "wrap9.py", "ls", case, npz, sh[0] / 2.0], LAB / "lanes" / "lsnull")
    elif method == "lsc":
        run([PY("tilt"), HERE / "wrap9.py", "lsc", case, npz, 0], LAB / "lanes" / "tilt")
    elif method in ("lsc2", "lsc3", "lsc4", "lsc5", "lsc6", "lsc7", "lsc8", "lsc9", "lsc10", "lsc11"):
        run([PY("tilt"), HERE / "wrap9.py", method, case, npz, 0], LAB / "lanes" / "tilt")
    elif method == "grow":
        run([PY("relight"), HERE / "wrap9.py", "grow", case, npz, start], LAB / "lanes" / "relight")
    elif method.startswith("fix-"):   # fix-<方式>: その方式の完成形に共通の仕上げを掛ける
        src = OUT / f"{method[4:]}_{case}_s0.npz"
        if not src.exists(): print("RESULT", tag, "直す形が無い", flush=True); raise SystemExit(2)
        run([PY("relight"), HERE / "wrap9.py", "fix", case, npz, src], LAB / "lanes" / "relight")
    elif method.startswith(("sh-", "s2-", "s3-", "s4-", "s5-", "s6-", "s7-", "s8-", "s9-", "sA-", "sB-", "sC-", "sD-", "sE-", "sF-", "sG-", "sH-", "pr-")):   # sh-<方式>: その方式の完成形に、削る・足すを繰り返す共通の仕上げ(shave.py)を掛ける。pr-<方式>: 部材を間引く(prune.py)
        src = OUT / f"{method[3:]}_{case}_s0.npz"
        if method[3:].startswith("pol"): __import__("os").environ["FIN_AL"] = "15"; src = src.with_suffix(".phi.npy") if src.with_suffix(".phi.npy").exists() else src      # pol<k>: 仕上げた形の続きから削る(印に o)。場があれば場から(shaveH.py の pj)
        if method[3:] in ("corec10", "corec11", "corec13") and not src.exists(): run([PY("coresdf"), HERE / "wrap9.py", method[3:], case, src, "0"], LAB / "lanes" / "coresdf")   # 骨組みは途中の形なので、単独では採点しない
        if method[3:] == "corec12" and not src.exists():      # corec10 と corec11 の骨組みを両方作り、corec10 が corec11 の C12_RATIO 倍より重いときだけ corec11 を採る(縁で材料が消えて骨組みが切れた題材だけを拾う)
            import numpy as np, shutil; C12_RATIO = 1.5      # 自分で置いた値。手元では kb11 が約 5.97 倍(Mac の corec10 と Windows の corec11)、ほかで一番大きいのは k6 の 1.21 倍
            vol = {}
            for m in ("corec10", "corec11"):
                q = OUT / f"{m}_{case}_s0.npz"
                if not q.exists(): run([PY("coresdf"), HERE / "wrap9.py", m, case, q, "0"], LAB / "lanes" / "coresdf")
                if q.exists(): z = np.load(q); t3 = np.asarray(z["vertices"], float)[np.asarray(z["faces"])]; vol[m] = float(np.einsum("ij,ij->i", t3[:, 0], np.cross(t3[:, 1], t3[:, 2])).sum() / 6.0)
            pick = "corec11" if "corec10" not in vol or ("corec11" in vol and vol["corec10"] > C12_RATIO * vol["corec11"]) else "corec10"
            if pick in vol: shutil.copy2(OUT / f"{pick}_{case}_s0.npz", src); put_json(OUT / f"corec12_{case}_s0.pick.json", dict(pick=pick, vol=vol, ratio=C12_RATIO)); print("  骨組みの選択", pick, {k: round(v) for k, v in vol.items()}, flush=True)
        if method[3:].startswith("beam"):      # 梁の骨組み(beam.py が 1 題材で 3 形をまとめて作る)。beami<k> は、それを太らせてから(infl.py)。弱い形から始めるので、傾きの目標は 15° に固定する
            import time; os.environ["FIN_AL"] = "15"; k_ = method[-1]; pre = "beam" if method[7:-1] == "i" else method[3:-1]; os.environ["BEAM_PRE"] = pre; b0 = OUT / f"{pre}{k_}_{case}_s0.npz"; lk = OUT / f"{pre}_{case}.lock"      # beamj = 合流点つき・開始位置を変えて解く版
            fit = method[3:7 + 1] in ("beamr", "beamf", "beamh")      # beamr<k> = beame<k> を立体の随伴感度で直したもの(beamfit.py)。beamf<k> は、採点の格子での続き(fit2)まで。beamh<k> は、回数で打ち切る梁(beamg<k>)から、中間点 3 にして fit2 まで
            if fit: fp = method[3:-1]; os.environ["FIT_FINE"] = "0" if fp == "beamr" else "1"; os.environ["FIT_M3"] = "1" if fp == "beamh" else "0"; pre = "beamg" if fp == "beamh" else "beame"; os.environ["BEAM_PRE"] = pre; b1, b0, lk1, lk = b0, OUT / f"{pre}{k_}_{case}_s0.npz", OUT / f"{fp}{k_}_{case}.lock", OUT / f"{pre}_{case}.lock"
            if not b0.exists():
                try: os.close(os.open(lk, os.O_CREAT | os.O_EXCL)); mine = True
                except FileExistsError: mine = False
                if mine:
                    try: run([PY("coresdf"), HERE / "beam.py", case, "3", "240"], HERE)
                    finally: lk.unlink(missing_ok=True)
                else:
                    for _ in range(480):      # 40 分まで待つ(大きい題材では、梁の計算と直しで 10 分を超える)
                        if b0.exists() or not lk.exists(): break
                        time.sleep(5)
            if fit and b0.exists() and not b1.exists():
                try: os.close(os.open(lk1, os.O_CREAT | os.O_EXCL)); mine = True
                except FileExistsError: mine = False
                if mine:
                    try: run([PY("coresdf"), HERE / "beamfit.py", case, f"{pre}{k_}", f"{fp}{k_}", "40", "240"], HERE)
                    finally: lk1.unlink(missing_ok=True)
                else:
                    for _ in range(480):      # 40 分まで待つ(大きい題材では、梁の計算と直しで 10 分を超える)
                        if b1.exists() or not lk1.exists(): break
                        time.sleep(5)
            if method[3:].startswith("beami") and b0.exists() and not src.exists(): run([PY("coresdf"), HERE / "infl.py", case, f"beam{k_}", f"beami{k_}"], HERE)
        if not src.exists(): (HERE / "claims" / tag).unlink(missing_ok=True); print("RESULT", tag, "元の形が無い(あとでやり直す)", flush=True); raise SystemExit(2)
        run([PY("coresdf"), HERE / "wrap9.py", {"sh-": "shave", "s2-": "shave2", "s3-": "shave3", "s4-": "shave4", "s5-": "shave5", "s6-": "shave6", "s7-": "shave7", "s8-": "shave8", "s9-": "shave9", "sA-": "shaveA", "sB-": "shaveB", "sC-": "shaveC", "sD-": "shaveD", "sE-": "shaveE", "sF-": "shaveF", "sG-": "shaveG", "sH-": "shaveH", "pr-": "prune"}[method[:3]] + ("1" if method == "sE-corec11" else ""), case, npz, src], LAB / "lanes" / "coresdf")
    elif method.startswith(("q2-", "q3-", "q4-", "q5-", "q6-", "q7-", "q8-", "q9-", "qA-", "qB-", "qC-", "qD-", "qE-", "qF-", "qG-", "qH-")):   # q2-<方式>: その方式の探索の場(剥がしは _peel_psi2、レベルセットは _psi2)に、じかに共通の仕上げ(shave2.py)を掛ける
        D = LAB / "lanes/tilt/r3/out_ls/ls_out2"; find = lambda: next((p for p in (D / f"{method[3:]}_{case}_s0_peel_psi2.npy", D / f"{method[3:]}_{case}_s0_psi2.npy") if p.exists()), None); src = find()
        if src is None:   # 場が無ければ探索だけ流す(searchonly.py)
            import os, time; b = method[3:]; t0 = time.time(); os.environ["SEARCH_ONLY"] = "1"; o = OUT / f"{b}_{case}_s0.npz"
            if b in PEELS: run([PY("tilt"), "-u", HERE / "peels_wrap9.py", case, o, *PEELS[b]], LAB / "lanes" / "tilt")
            elif b.startswith("lsc"): run([PY("tilt"), HERE / "wrap9.py", b, case, o, 0], LAB / "lanes" / "tilt")
            os.environ.pop("SEARCH_ONLY"); src = find(); print(f"  探索だけ {time.time() - t0:.0f}s", flush=True)
            if src is not None: put_json(OUT / f"{tag}.search.json", {"seconds": round(time.time() - t0, 1)})
        if src is None: (HERE / "claims" / tag).unlink(missing_ok=True); print("RESULT", tag, "探索の場が無い(あとでやり直す)", flush=True); raise SystemExit(2)
        run([PY("coresdf"), HERE / "wrap9.py", "shave" + method[1], case, npz, src], LAB / "lanes" / "coresdf")
    elif method == "ball-peel":   # 今の方式の完成形に球だけ足す(傾きなし)
        src = OUT / f"peel_{case}_s0.npz"
        if not src.exists(): print("RESULT", tag, "直す形が無い", flush=True); raise SystemExit(2)
        run([PY("tilt"), HERE / "ballonly.py", case, src, npz], LAB / "lanes" / "tilt")
    elif method in PEELS:
        run([PY("tilt"), "-u", HERE / "peels_wrap9.py", case, npz, *PEELS[method]], LAB / "lanes" / "tilt")
    elif method == "solid":   # 全部埋めた形(解があるかの確かめ。15° の採点は掛けない)
        run([PY("tilt"), HERE / "wrap9.py", "solid", case, npz, 0], LAB / "lanes" / "tilt")
    elif method == "gs":
        run([PY("groundstructure"), HERE / "wrap9.py", "gs", case, npz, 0], LAB / "lanes" / "groundstructure")
    if not (npz.exists() or (OUT / f"{tag}.json").exists()):
        rc, tail = LAST.get("rc"), LAST.get("tail") or []
        why = " | ".join(tail[-5:])[-700:] or f"終了コード {rc}"
        if rc == 77:   # メモリの見張りが止めた。方式の結果ではないので残さず、印を外して後で流し直す
            (HERE / "claims" / tag).unlink(missing_ok=True); print("RESULT", tag, "メモリ切れ(やり直し)", flush=True); raise SystemExit(77)
        if rc == 0: why = "終了コード 0 だが形も json も残らなかった。" + (why if tail else "")
        put_json(OUT / f"{tag}.json", {"state": "fail", "warning": why, "returncode": rc}); print("作る段階が形を残さず終わった", rc, why, flush=True)
if npz.exists():
    if method != "solid" and not (OUT / f"{tag}.tilt.json").exists(): run([PY("tilt"), HERE / "wrap9.py", "tilt", case, npz, OUT / f"{tag}.tilt.json"], LAB / "lanes" / "tilt")
    if not (OUT / f"{tag}.score2.json").exists(): run([PY("tilt"), HERE / "wrap9.py", "score2", case, npz, OUT / f"{tag}.score2.json"], LAB / "lanes" / "tilt")
    s, t = (json.loads((OUT / f"{tag}.{k}.json").read_text(encoding="utf-8")) if (OUT / f"{tag}.{k}.json").exists() else {} for k in ("score2", "tilt"))
    print("RESULT", tag, "合格" if s["valid"] else s["reasons"], round(s.get("volume_mm3") or 0), s.get("safety_factor"), s.get("min_width_mm"), {k: v for k, v in t.get("factor3", {}).items() if not isinstance(v, list)}, flush=True)
else: print("RESULT", tag, "形なし", flush=True)
