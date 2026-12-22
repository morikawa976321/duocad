"""各担当の実行口へ、新しい題材を登録してから渡す。"""
import runpy, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; sys.path.insert(0, str(HERE)); import cases4, fixmem   # fixmem は各担当の duocad を読み込んだ後に掛ける
kind, case, npz, last = sys.argv[1:5]
if kind == "core":
    p = LAB / "lanes/coresdf/r3"; sys.path.insert(0, str(p)); src = (p / "run_sdf.py").read_text(encoding="utf-8"); import core; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    g = {"__name__": "run_sdf_wrapped", "__file__": str(p / "run_sdf.py")}; exec(compile(src, str(p / "run_sdf.py"), "exec"), g)
    for k, v in cases4.NEW.items(): g["CASES"][k] = (v["model"], v["kw"])
    sys.argv = ["run_sdf.py", case, "--out", npz, "--module", "sdf_v2", *(["--shift", last] if float(last) else [])]; g["main"]()
elif kind in ("corec", "corec2", "corec3", "corec4", "corec5", "corec6", "corec7", "corec8", "corec9", "corec10", "corec11", "corec13"):  # 芯骨格の改良版(傾き込み・採点と同じ細かさで確認・やり直し)。corec2 = 細格子の頭打ちと大きい題材の組み立てない解法(sdf_v4)
    p = LAB / "lanes/coresdf/r3"; sys.path.insert(0, str(p)); src = (p / "run_sdf.py").read_text(encoding="utf-8"); import core, geo, judge, fastfem, widthloc, sdf_v2
    keep = list(sys.path); sys.path.insert(0, str(LAB / "lanes/tilt/r3")); import tiltlib; sys.path[:] = keep; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    g = {"__name__": "run_sdf_wrapped", "__file__": str(p / "run_sdf.py")}; exec(compile(src, str(p / "run_sdf.py"), "exec"), g)
    for k, v in cases4.NEW.items(): g["CASES"][k] = (v["model"], v["kw"])
    sys.argv = ["run_sdf.py", case, "--out", npz, "--module", {"corec2": "sdf_v4", "corec3": "sdf_v5", "corec4": "sdf_v6", "corec5": "sdf_v7", "corec6": "sdf_v8", "corec7": "sdf_v9", "corec8": "sdf_v10", "corec9": "sdf_v11", "corec10": "sdf_v12", "corec11": "sdf_v13", "corec13": "sdf_v13"}.get(kind, "sdf_v3"), *(["--opt", "backbone_on=false"] if kind == "corec13" else [])]; g["main"]()      # corec13 = corec11 で、先に主な通り道を引かない
elif kind in ("shave", "shave2", "shave3", "shave4", "shave5", "shave6", "shave7", "shave8", "shave9", "shaveA", "shaveB", "shaveC", "shaveD", "shaveE", "shaveE1", "shaveF", "shaveG", "shaveH", "prune"):   # 共通の仕上げ shave.py と、部材の間引き prune.py。last = 元の形の npz
    p = LAB / "lanes/coresdf/r3"; sys.path.insert(0, str(p)); src = (p / "run_sdf.py").read_text(encoding="utf-8"); import core, geo, judge, fastfem, widthloc, sdf_v2
    keep = list(sys.path); sys.path.insert(0, str(LAB / "lanes/tilt/r3")); import tiltlib; sys.path[:] = keep; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    g = {"__name__": "run_sdf_wrapped", "__file__": str(p / "run_sdf.py")}; exec(compile(src, str(p / "run_sdf.py"), "exec"), g)
    for k, v in cases4.NEW.items(): g["CASES"][k] = (v["model"], v["kw"])
    sys.argv = ["run_sdf.py", case, "--out", npz, "--module", kind, "--opt", f"src={last}"]; g["main"]()
elif kind == "ls":
    p = LAB / "lanes/lsnull/r3/ls"; sys.path.insert(0, str(p)); import core; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    sys.argv = ["run3.py", case, "--out", npz, "--update", "quant", "--iters3", "6", *(["--shift", last, last, last] if float(last) else [])]; runpy.run_path(str(p / "run3.py"), run_name="__main__")
elif kind == "lsc":   # 2回目のレベルセットに傾いた荷重(15°)を入れたもの。格子のずらしには未対応
    p = LAB / "lanes/tilt/r3/ls"; sys.path.insert(0, str(p)); import core; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    sys.argv = ["run2.py", case, "--out", npz, "--alpha", "15"]; runpy.run_path(str(p / "run2.py"), run_name="__main__")
elif kind in ("lsc2", "lsc3", "lsc4", "lsc5", "lsc6", "lsc7", "lsc8", "lsc9", "lsc10", "lsc11"):  # lsc の直し(run2c.py): 幅の修理の後も空洞を埋め、空洞を自己検査に入れ、採点と同じ分割数で測る
    p = LAB / "lanes/tilt/r3/ls"; sys.path.insert(0, str(p)); import core; fixmem.install()
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    import searchonly; searchonly.install(); sys.argv = ["run2c.py", case, "--out", npz, "--alpha", "15"]; runpy.run_path(str(p / {"lsc3": "run2d.py", "lsc4": "run2e.py", "lsc5": "run2f.py", "lsc6": "run2g.py", "lsc7": "run2h.py", "lsc8": "run2i.py", "lsc9": "run2j.py", "lsc10": "run2k.py", "lsc11": "run2m.py"}.get(kind, "run2c.py")), run_name="__main__")
elif kind == "solid":   # 設計空間を全部埋めた形(保持を含む)。題材に解があるかを方式に依らず確かめる(lanes/loop/README「区切りA の題材の判定」)
    p = LAB / "lanes/tilt/r3/ls"; sys.path.insert(0, str(p)); import core
    for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
    import judge, run2c, numpy as np
    c3 = judge.case_at(case, 3); v, f = run2c.write_mesh(c3, c3.domain | c3.keep); np.savez(npz, vertices=v, faces=f)
elif kind == "tilt":
    p = LAB / "lanes/tilt/r3"; sys.path.insert(0, str(p)); import tiltlib as T; cases4.register_tilt(T); fixmem.install()
    sys.argv = ["tiltscore.py", case, npz, "--factors", "3", "--solver", "pardiso", "--json", last]; runpy.run_path(str(p / "tiltscore.py"), run_name="__main__")
elif kind == "score2":
    p = LAB / "ref"; sys.path.insert(0, str(p)); import score, score2, keepout; fixmem.install()
    for k, v in cases4.NEW.items(): score.CASES[k] = (v["model"], v["kw"])
    z = keepout.zones; keepout.zones = lambda c, t: [] if c in cases4.NEW else z(c, t)
    if case in cases4.NEW:   # 2回目(0.5 mm)の採点で使わない計算を省く。傾きは tiltscore、幅は1回目の値を使い回す。合否の計算は同じ
        score.evaluate_off_axis_sf = lambda *x, **k: {"worst_tilted_sf": None}; _m, _c = score.final_width.measure, {}
        score.final_width.measure = lambda v, f, **k: _c.setdefault((len(v), len(f)), None) or _c.__setitem__((len(v), len(f)), _m(v, f, **k)) or _c[(len(v), len(f))]
    sys.argv = ["score2.py", case, npz, "--json", last]; score2.main()
elif kind == "grow":   # 表面の成長 → 修理(relight の python で)。last = 出発形(今の方式の完成形 out/peel_<case>_s0.npz)
    import grow; fixmem.install(); grow.main(case, npz, last)
elif kind == "fix":    # 共通の仕上げ(relight の python で)。last = 直す形
    import fix; fixmem.install(); fix.main(case, npz, last)
elif kind == "gs":     # 骨組み配置の2回目(groundstructure の python で)
    import gs_run; fixmem.install(); gs_run.main(case, npz)
