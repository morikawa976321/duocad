"""shaveG.py(第16版)から shaveH.py(第17版)を作る。"""
s=open('shaveG.py',encoding='utf8').read()
def rep(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a[:90]); s=s.replace(a,b)
rep("import slab_t, fincache2 as fincache", "import slab_t, fincache2 as fincache, adjlib as AD, fastlib")
# 解く所: 分解を使い回して随伴も返せるようにする
rep('''def solve(ev, phi, factors, n_az, width):
    """solve_ の控え(直近 40 個)。同じ場・同じ格子・同じ方位・同じ目標の傾きなら解き直さない。"""
    r = next((q for p, k, q in SOL if p is phi and k == (factors, n_az, AL[0])), None)
    if r is None:
        r = solve_(ev, phi, factors, n_az, False)
''','''def solve(ev, phi, factors, n_az, width, adj=False):
    """solve_ の控え(直近 40 個)。同じ場・同じ格子・同じ方位・同じ目標の傾きなら解き直さない。adj なら、最初の格子の随伴感度も r["adj"] に入れる。"""
    r = next((q for p, k, q in SOL if p is phi and k == (factors, n_az, AL[0]) and (not adj or "adj" in q)), None)
    if r is None:
        r = solve_(ev, phi, factors, n_az, False, adj)
''')
rep("def solve_(ev, phi, factors, n_az, width):","def solve_(ev, phi, factors, n_az, width, adj=False):")
rep('X, _ = tiltlib.solve3(m, mat, np.stack([f0, *tiltlib.tilted_loads(tb, cond.load_faces, cond.forces)]), "pardiso")\n            T, ids = tiltlib.exposed_face_tensors(m, X, mat, s["region"], stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E)))\n',
'''so = AD.Sol(m, mat); us = stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E))
            try:
                X = so.solve(np.stack([f0, *tiltlib.tilted_loads(tb, cond.load_faces, cond.forces)])); T, ids = tiltlib.exposed_face_tensors(m, X, mat, s["region"], us)
                if adj and k == factors[0]: out["adj"] = AD.sens(m, mat, s["region"], fine, X, so, us.stress_factor, AL[0], tilt=TILT)
            finally: so.free()
''')
# 削りの 1 歩
rep('''def fixable(q, ctx):
''','''OPT = set((__import__("re").search(r"_([a-z]+)\\d+[A-Za-z]*(\\.npz)?$", str(sys.argv[sys.argv.index("--out") + 1])) or [0, ""])[1]) if "--out" in sys.argv else set(); ADJ = "up" if "u" in OPT else "0" if "n" in OPT else "both"; FIXC, FREE, TRIM, MORE, TILT = "b" not in OPT, "d" in OPT, "k" in OPT, "m" in OPT, 0.7 if "t" in OPT else 1.0; KC = [2.0]      # FIXC: 削る側の見積もりを、実際に出た変化で直しながら使う(KC 倍、始めの 2.0 は自分で置いた値)。FREE: 効き目が負の面は、応力の比が 1 未満なら削ってよい
# up: 盛る所だけ随伴で選び、削る所は応力の大きさで選ぶ / both: 両方 / 0: 使わない
NEED_MAX = 0.10; EFF, BETA, COLD_A, ADD_MM = 0.5, float(os.environ.get("FIN_BETA", "0.02")), 0.90, 0.30      # 自分で置いた値。1 次の見積もりに対する実際の効き(kb35 で 5% の見積もりが 2%)、1 回に入れ替える応力の割合、削ってよい応力の比、1 回に盛る厚み(mm)


PRED, BG = [], [1.0, None]      # BG: 補強の倍率と、前の回の比


def swap(phi, ctx, r, L, aim, req, calm, con=None, hold=None, beta=0.0):
    """(14) 随伴で削る所と盛る所を選ぶ。応力の p ノルムを上げる量が beta までの範囲で、1 mm3 あたりの効き目が小さい面から削り、その分と目標に足りない分を、効き目が大きい面へ盛って戻す。
    応力の高い面を盛る step は、設計空間の角でその面がふさがれていると効かない(kb35 の剥がしは 23 回盛っても目標の 0.92 で止まり、これは 8 回で届いた)。戻り (場, 保持がつながっているか, 覚え書き)。"""
    A = r["adj"]; P, s, J, o, sh_ = A["pts"], A["s"], A["J"], np.asarray(ctx.grid.origin), SH(ctx); t = cKDTree(P); nb = t.query(P, k=min(48, len(P)), distance_upper_bound=2.0 * sh_)[1]; ok = nb < len(P); ss = (np.append(s, 0.0)[nb] * ok).sum(1) / np.maximum(ok.sum(1), 1)      # 階段状の面ごとの揺れをならす
    U = cKDTree(r["pts"]); far, _ = U.query(P); d, i = U.query(P, k=min(64, len(r["pts"])), distance_upper_bound=R_U * sh_); u = np.append(r["util"] * aim, 0.0)[np.where(np.isfinite(d), i, len(r["util"]))].max(axis=1)
    near = far <= 6.0 * sh_; ix = tuple(np.clip(np.floor((P - o) / ctx.h).astype(int), 0, np.array(phi.shape) - 1).T); room = np.clip(ctx.phi_design[ix], 0.0, ADD_MM); keep = ctx.essential_mask[ix]
    # 削る: 効き目の小さい順
    dn = np.where(near & ~keep & (u < COLD_A), np.minimum(STEP_IN * sh_, 1.2 * (COLD_A - u)) * calm, 0.0)
    if FREE: dn = np.where(near & ~keep & (ss < 0) & (u < 1.0), np.maximum(dn, 0.12 * calm), dn)
    if hold is not None and len(hold): dn[cKDTree(hold).query(P)[0] < 4.0 * sh_] = 0.0
    q = np.argsort(ss); ed = KC[0] if FIXC else EFF; cost = np.cumsum((np.maximum(ss, 0.0) * dn * A["a"])[q]) * ed; m = np.zeros(len(P), bool); m[q[:int(np.searchsorted(cost, beta * J, side="right"))]] = True; dn[~m] = 0.0; used = float((np.maximum(ss, 0.0) * dn).sum() * A["a"]) * ed; lo = float(ss[m & (dn > 0)].max()) if (m & (dn > 0)).any() else 0.0
    # 盛る: 効き目の大きい順。余っている強度の分は戻さない。削った面より効き目の小さい面には盛らない
    need = float(np.clip(used / J + (1.0 - L) * (1.2 if L < 1.0 else 1.0), 0.0, NEED_MAX)) * J; up = np.where((room > 0.02) & ~keep & (ss > max(lo, 0.0)) & near, room, 0.0); q = np.argsort(-ss); gain = np.cumsum((ss * up * A["a"])[q]) * EFF; n = min(int(np.searchsorted(gain, need)) + 1, int((ss > max(lo, 0.0)).sum())) if need > 0 else 0; m = np.zeros(len(P), bool); m[q[:n]] = True; up[~m] = 0.0; hi = float(ss[q[min(n, len(q)) - 1]]) if n else 0.0
    if n: dn[up > 0] = 0.0
    c = np.argwhere(np.abs(phi) <= 4.0 * sh_); x = o + (c + 0.5) * ctx.h; far2, j = t.query(x); a = np.where(up[j] > 0, ADD_MM, -dn[j]); a[far2 > 6.0 * sh_] = 0.0; D, W = np.zeros(phi.shape), np.zeros(phi.shape); D[tuple(c.T)] = a; W[tuple(c.T)] = 1.0; D = ndi.gaussian_filter(D, 1.0) / np.maximum(ndi.gaussian_filter(W, 1.0), 0.2) * (W > 0)
    if con is not None and len(con.w):      # 向かい合う 2 点では、太さが t を割る所まで内へ動かさない(step と同じ)
        Q = np.vstack([con.p, con.q]); go = np.tile(np.clip(0.5 * (con.w - con.t), -0.1, None), 2); d, k = cKDTree(Q).query(x, k=min(12, len(Q)), distance_upper_bound=max(1.5, 0.9 * ctx.h)); go = np.append(go, np.inf)[k.reshape(len(x), -1)].min(axis=1); D[tuple(c.T)] = np.maximum(D[tuple(c.T)], -go)
    p2, one = tidy(phi + D, ctx); return p2, one, dict(削る=round(float((dn > 0).mean()), 2), 盛る=round(float((up > 0).mean()), 2), 効き目=(round(lo * 1e3, 1), round(hi * 1e3, 1)), 要る=round(need / J, 3), 上げ=round(used / J, 4), 負=round(float(((ss < 0) & (dn > 0)).mean()), 2), KC=round(KC[0], 2), J=J, 盛=n)


def fixable(q, ctx):
''')
rep('r = solve(ev, phi, cf, 8 if first else 24, False); redo = not r["ok"]','r = solve(ev, phi, cf, 8 if first else 24, False, ADJ != "0"); redo = not r["ok"]')
rep("r2 = solve(ev, phi, cf, 8, False) if AL[0] < 15 else r;","r2 = solve(ev, phi, cf, 8, False, ADJ != '0') if AL[0] < 15 else r;")
a='nxt, one = step(phi, ctx, r["pts"], r["util"] * aim, req, calm, con, cold, held)'
assert s.count(a)==2; i=s.index(a); ind='        '
line=s[s.rindex("\n",0,i)+1:s.index("\n",i)]
s=s.replace(line,'''        if FIXC and "adj" in r:
            if PRED and PRED[0]["盛"] == 0 and PRED[0]["上げ"] > 1e-4:
                act = r["adj"]["J"] / PRED[0]["J"] - 1.0; KC[0] = float(np.clip(KC[0] * np.clip(act / PRED[0]["上げ"], 0.5, 3.0) ** 0.7, 0.5, 12.0)); LOG("    見積もりの直し", round(act, 4), PRED[0]["上げ"], round(KC[0], 2))
            PRED.clear()
        def move(c_):
            if ADJ != "both":
                p_, one_ = step(phi, ctx, r["pts"], r["util"] * aim, req, c_, con, cold, held)
                if ADJ == "0" or L >= 0.995: return p_, one_
                up_, _, note = swap(phi, ctx, r, L, aim, req, c_); LOG("    盛る", note); return tidy(np.maximum(p_, up_), ctx)
            p_, one_, note = swap(phi, ctx, r, L, aim, req, c_, con, held, (BETA + min(max(L - 1.0, 0.0), 0.10)) * c_ if L >= 0.97 else 0.0); LOG("    入れ替え", {k: v for k, v in note.items() if k not in ("J", "盛")}); PRED[:] = [note]; return p_, one_
        if ADJ == "both": calm = base if L >= 0.97 else 0.0
        nxt, one = move(calm)''',1)
rep('calm *= 0.5; '+a,'calm *= 0.5; nxt, one = move(calm)')
# 補強
rep('''    nx = ph
    if L < 1.0: p2, _ = step(ph, ctx, r["pts"], np.maximum(r["util"] / 0.97, 0.9), req, 0.0); nx, _ = tidy(ph + g * (p2 - ph), ctx)
''','''    nx = ph
    if L < 1.0 and ADJ != "0":
        r2 = solve(ev, ph, (ev.fine[0],), 24, False, True)
        if r2["ok"]: BG[0] = min(8.0, 2.0 * BG[0]) if BG[1] is not None and abs(L - BG[1]) < 0.005 else 1.0; BG[1] = L; nx, _, note = swap(ph, ctx, r2, 1.0 - float(np.clip((1.0 - L) * BG[0], 0.008, 0.08)), 1.0, req, 0.0); LOG("    盛る", {k: v for k, v in note.items() if k not in ("J", "盛")}, "倍率", BG[0])
    elif L < 1.0: p2, _ = step(ph, ctx, r["pts"], np.maximum(r["util"] / 0.97, 0.9), req, 0.0); nx, _ = tidy(ph + g * (p2 - ph), ctx)
''')
rep('and not wid and WS[0] is None and 1 <= depth < 3:','and not wid and WS[0] is None and (1 <= depth or tag.startswith("一様")) and depth < 3:')      # (13)
rep("b = pick(hist, lap > 0)\n","b = pick(hist, lap > 0)\n        if b is None and lap == 0 and hist: b = max(hist, key=lambda x: x[1]); LOG(\"  比 0.9 以上の形が無いので、一番強い形から続ける\", round(b[1], 3))      # (15)\n")
rep('extra=dict(src=str(src),','extra=dict(adj=ADJ, src=str(src),')
rep('LOG("  元", ','LOG("  元", "随伴", ADJ, ')
i=s.index("1. 形を符号付き距離の場"); s=s[:i]+"第17版(方式名 sH-・qH-)。違い: (13) 一様に太らせた形の幅の違反も押し出す。(14) 削る所・盛る所を、表面の応力の大きさではなく随伴感度(1 mm3 で一番きつい応力がいくら変わるか)で選ぶ。(15) 周 0 の候補が目標の 0.9 に届かなくても、周 1・2 を飛ばさない。\n\n"+s[i:]
rep("stuck = (util > 1.0) &", "stuck = (ADJ == \"0\") & (util > 1.0) &")      # ふさがれた所は、随伴が離れた面も含めて選ぶ
rep("LAPS, LAP_STEPS, AIM_MAX = 3, (16, 12, 5), 1.4", "LAPS, LAP_STEPS, AIM_MAX = 3, (40, 30, 10) if MORE else (16, 12, 5), 1.4")
rep("if it == steps or (flat >= 3 and", "if it == steps or (flat >= (8 if MORE else 3) and")
# TILT: 傾いた荷重の安全率の目標を 2.0 × TILT にする(傾いた向きの応力に TILT を掛けて、目標 2.0 と比べる)
rep("n_az); th = np.array([x[0] for x in meta])\n", "n_az); th = np.array([x[0] for x in meta]); W = W * np.where(th > 0, TILT, 1.0)[:, None]\n")
# TRIM: 必ず残す所を、粗いセルでなく本当の保持の立体までに絞る。そこは製品の判定では応力を数えないので、仕上げの中では数える
rep("    return NS(h=h, r_min=r, grid=fine, design_mask=dm, keep_mask=km, essential_mask=em,", "    if TRIM: em = em & (np.asarray(pk) >= -0.5 * h)\n    return NS(h=h, r_min=r, grid=fine, design_mask=dm, keep_mask=km, essential_mask=em,")
rep('cond = s["fine"], s["material"], s["table"], s["cond"]; f0 =', 'cond = s["fine"], s["material"], s["table"], s["cond"]; s["region"] = wider(ev, s) if TRIM else s["region"]; f0 =')
rep("def solve_(ev, phi,", '''def wider(ev, s):
    """応力を数える範囲に、粗いセルでは保持だが本当の保持の立体の外(0.4 mm より外)にある材料を足す。固定・荷重の面に接する層は足さない。"""
    c = CTX[0]; fine, mat, cond = s["fine"], s["material"], s["cond"]; g = ev.judge.case_at(ev.name, 1, light=True).prob.prepared.space.grid; k = int(round(float(g.spacing) / float(fine.spacing))); lo = np.round((np.asarray(fine.origin) - np.asarray(g.origin)) / float(g.spacing)).astype(int); hi = lo + np.array(mat.shape) // k
    ids = np.concatenate([anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]); lay = final_check._refine_cells(stress.boundary_layer_cells(g.shape, ids), lo, hi, k); x = np.argwhere(mat & ~s["region"] & ~lay); q = (np.asarray(fine.origin) + (x + 0.5) * float(fine.spacing) - np.asarray(c.grid.origin)) / c.h - 0.5; d = ndi.map_coordinates(np.asarray(c.phi_keep, float), q.T, order=1, mode="nearest"); r = s["region"].copy(); r[tuple(x[d < -0.4].T)] = True; return r


CTX = [None]


def solve_(ev, phi,''')
rep("ctx = context(prob); ev = S.RealEval(", "ctx = context(prob); CTX[0] = ctx; ev = S.RealEval(")
rep("    if wid and nx is not ph:\n        p3, n, _ = undo(", "    if wid and nx is not ph and BG[0] < 2.0:      # 前の回で盛った分が戻しで全部消えたときは、戻さずに押し出す\n        p3, n, _ = undo(")
s = s.rstrip("\n") + '\n\n\nif os.environ.get("SHAVE_FAST", "1") != "0": fastlib.install(sys.modules[__name__])      # 答えは同じで速い版(fastlib.py)に差し替える\n'
# 印 p: 随伴の応力の p ノルムを 10 → 20(最大値に近づける)。印 r: 応力の高い所の周りを削らない範囲 R_U を半分にする(neon の案)
def one_(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80]); s = s.replace(a, b)
one_('us.stress_factor, AL[0], tilt=TILT)', 'us.stress_factor, AL[0], p=20.0 if "p" in OPT else 10.0, tilt=TILT)')
one_('distance_upper_bound=R_U * sh_); u = np.append(r["util"] * aim', 'distance_upper_bound=R_U * (0.5 if "r" in OPT else 1.0) * sh_); u = np.append(r["util"] * aim')
# 元の形より軽くならなかったときに元の形を返すのは、元の形が合格しているときだけ(窓を開けた kb35 で、合格した 17,740 を捨てて不合格の元の形を返していた)
one_('    if best and not rough and best[0] >= 0.995 * v_src: best = None\n', '''    if best and not rough and best[0] >= 0.995 * v_src:
        keep = best; best = None; r0, L0, w0 = check(tidy(field_of(vs, fs_, ctx), ctx)[0], "元の形")
        best = None if r0 is not None and L0 >= 1.0 and w0 else keep
''')
# 印 f: 補強で合格したとき(か、合格した形の強度が 1.5% より余っているとき)は、そこからもう一度削って確かめる。kb05 の剥がしは、2% 足りない所へ体積で 10% 盛って終わっていた
one_('    if best is None:      # 補強だけで合わせる\n', '    late = best is None\n    if best is None:      # 補強だけで合わせる\n')
one_('    if best and not rough and best[0] >= 0.995 * v_src:\n', '''    if "f" in OPT and best is not None:
        a_ = float(np.clip(1.0 / rho[0], 1.0, AIM_MAX))
        for k in range(3):
            if k == 0 and not late and lack(best[2]) < 1.015: break
            v0 = best[0]; hist, _ = search(ev, best[1], 0, ctx, req, (ev.fine[0],), a_, 8, t0, f"直{k}"); allh += hist; laps.append(len(hist)); b = pick(hist, True)
            if b is None: break
            r, L, wid = check(b[2], "削り直し")
            if r is not None and L < 1.0: a_ = float(np.clip(a_ * 1.005 / max(L, 0.9), 1.0, AIM_MAX))
            elif best[0] > 0.995 * v0: break
    if best and not rough and best[0] >= 0.995 * v_src:
''')
# Mac でも、20 万〜45 万自由度は直接法で解く(順番待ちは adjlib._gate)
one_('if sys.platform == "win32" and float(os.environ.get("LAB_MEMGB", "8")) >= 9: fixmem.BIG = 450_000', 'if sys.platform == "darwin" or float(os.environ.get("LAB_MEMGB", "8")) >= 9: fixmem.BIG = 450_000')
# 印 e: 合格した形から、保持の縁の粒(2.5 mm のセルで決めた保持のはみ出し)を外して確かめる。足りなければ、粒を戻さない条件で削り直す(nub.py)
one_('    if "f" in OPT and best is not None:\n', '''    seed = None
    if "e" in OPT and best is not None:
        old = best; seed, em = nub.denub(best[1], ctx); ctx = NS(**{**vars(ctx), "essential_mask": em}); CTX[0] = ctx; seed, nb, nt_ = undo(ev, seed, best[1], ctx, req, both=True); seed, n3 = repair(ev, seed, ctx, req); LOG("  粒を外したときの細い所", len(nt_), "→", nb, "→", n3); check(seed, "粒を外す")
        if best is not old: seed = None
    if "f" in OPT and best is not None:
''')
one_('            if k == 0 and not late and lack(best[2]) < 1.015: break\n            v0 = best[0]; hist, _ = search(ev, best[1], 0,', '            if k == 0 and seed is None and not late and lack(best[2]) < 1.015: break\n            v0 = best[0]; hist, _ = search(ev, best[1] if seed is None else seed, 0,')
one_('            r, L, wid = check(b[2], "削り直し")\n', '            old = best; r, L, wid = check(b[2], "削り直し"); seed = None if best is not old else seed\n')
one_('adjlib as AD', 'nub, adjlib as AD')
# 最後の場も残す(あとから仕上げの続きだけを試せるように)
one_('    if best: v, f = ev.mesh(best[1]);', '    if best and "--out" in sys.argv: np.save(str(sys.argv[sys.argv.index("--out") + 1]).replace(".npz", ".phi.npy"), best[1].astype(np.float32))\n    if best: v, f = ev.mesh(best[1]);')
# z: 随伴の向きの刻みを、合否の判定と同じ 24 方位にする(元は 8 方位。neon・Carbon の指摘 12/22)
one_('tilt=TILT)', 'tilt=TILT, n_az=24 if "z" in OPT else 8)')
# FIN_AL: 目標の傾きを固定する(弱い形から始めて比べるとき、目標が自動で緩まないように)
_a = "AL[0] = next((a for a in (15, 10, 5) if lack(r, a) >= 0.85), 0)"; assert s.count(_a) == 1
s = s.replace(_a, _a.replace("next(", 'int(os.environ["FIN_AL"]) if "FIN_AL" in os.environ else next('))
# 印 g: 盛る側の効きの見積もり(KA。はじめは EFF)も、実際に出た変化で直す。熱い点が小さいと 1 次の見積もりは「ごく少し盛れば足りる」と出て、窓を開けた kb35 は 30 回とも盛らずに終わった
def one(a, b):
    global s
    assert s.count(a) == 1, (s.count(a), a[:80]); s = s.replace(a, b)
one('KC = [2.0]      #', 'KC = [2.0]; GROW = "g" in OPT; KA = [0.5]      #')
one('gain = np.cumsum((ss * up * A["a"])[q]) * EFF;', 'gain = np.cumsum((ss * up * A["a"])[q]) * (KA[0] if GROW else EFF);')
one('            PRED.clear()\n', """            if GROW and PRED and PRED[0]["盛"] and not still and PRED[0]["要る"] - PRED[0]["上げ"] > 0.005:
                act = 1.0 - r["adj"]["J"] / PRED[0]["J"]; want = PRED[0]["要る"] - PRED[0]["上げ"]; KA[0] = float(np.clip(KA[0] * np.clip(act / want, 0.25, 1.5), 0.05, 1.0)); LOG("    盛る見積もりの直し", round(act, 4), round(want, 4), round(KA[0], 3))
            PRED.clear()
""")
one('rough = raw or "corec1" in str(src)', 'rough = raw or "corec1" in str(src) or os.path.basename(str(src)).startswith(("cut", "beam"))')      # 部材を外した形(cut.py)も途中の形として扱う
a_ = s.index("                if WALL and L >= 1.0 and not wid and WS[0] is not None:      # (11)"); b_ = s.index("                Ls.append(L)\n", a_)
s = s[:a_] + """                if L >= 1.0 and not wid:      # (11') 強度は足りて幅だけが足りない: 傾きの目標は下げず、最後に見た形を少しずつ太らせて確かめ直す
                    nfat += 1
                    if nfat > 6: stop = True; break
                    ph, _ = tidy((last if nfat == 1 else ph) + 0.04 * nfat, ctx); LOG("  幅のために太らせる", nfat); continue
""" + s[b_:]
one("        stall = stop = False\n", "        stall = stop = False; nfat = 0\n")
one('if ADJ == "both": calm = base if L >= 0.97 else 0.0', 'if ADJ == "both": calm = base if L >= 0.97 else 0.5 * base if "h" in OPT else 0.0')      # h: 強度が足りない間も、削っても応力が上がらない面(感度 0 以下)だけは半分の歩幅で削る(Carbon 相談 10 の案C)
one('if need > 0 else 0; m = np.zeros(len(P), bool); m[q[:n]] = True; up[~m] = 0.0; hi =', 'if need > 0 else 0\n    cap = 0.06 if "x" in OPT else 0.12 if "w" in OPT else 1.0\n    if n > int(cap * len(P)): n = max(1, int(cap * len(P))); need = min(need, float(gain[n - 1]))      # w・x: 1 回に盛るのは効き目の大きい面の上位 12%・6% まで。足りない分は次の回に回す。盛っただけの 462 回で、強度 1% あたりの体積は、面の 6% までなら 0.10%、6〜12% なら 0.26%、54% 以上なら 1.10%\n    m = np.zeros(len(P), bool); m[q[:n]] = True; up[~m] = 0.0; hi =')
one('        if it == steps or (flat >= (8 if MORE else 3) and', '''        if "l" in OPT and not redo and it < steps and len(hist) > 1 and L < 0.985 and hist[-2][1] >= 0.985 and hist[-2][3] == 0 and hist[-1][0] < hist[-2][0]:      # l: 削って強度が落ちたら、目標を超えた所のまわりだけを直前の形へ戻し、HOLD_L 回は削らない。広い面へ盛って取り戻すより軽い。強度が足りた形から進めた 1,711 回のうち 26% で 3% 以上落ちていた
            hot = r["pts"][r["util"] * aim > 1.0]; pv = hist[-2][2]; c = np.argwhere(pv > phi + 1e-3)
            if len(hot) and len(c):
                d = cKDTree(hot).query(np.asarray(ctx.grid.origin) + (c + 0.5) * ctx.h, distance_upper_bound=6.5)[0]; w = np.clip((6.0 - np.minimum(d, 6.0)) / 3.0, 0.0, 1.0); t_ = tuple(c.T); b = phi.copy(); b[t_] += w * (pv[t_] - phi[t_]); b, o_ = tidy(b, ctx)
                if o_ and nbad(ev, b, ctx, req, True) == 0: phi = b; nt = 0; tried = None; frozen.append((it + 1 + HOLD_L, hot)); base = max(0.4, base * 0.8); PRED.clear(); LOG("    強度が落ちた所を直前の形へ戻す", len(hot), "面", round(float((w > 0).mean()), 2)); continue
        if it == steps or (flat >= (8 if MORE else 3) and''')
one('KC = [2.0]; GROW', 'HOLD_L = 3; KC = [2.0]; GROW')
one('cf = (ev.coarse,) if lap == 0 else (ev.fine[0],); hist, aim = search(ev, phi, nt, ctx, req, cf, aim, LAP_STEPS[lap], t0, f"周{lap}", first=lap == 0, cal=lap == 0); allh += hist; laps.append(len(hist)); b = pick(hist, lap > 0)', 'cf = (ev.coarse,) if lap == 0 else (ev.fine[0],)\n        if lap == 0 and "s" in OPT: hist, b = [], (0.0, 1.0, phi, nt); laps.append(0); LOG("  周0 を飛ばす")      # s: 採点の格子で直してある出発形(beamfit の fit2)は、粗い格子の周0 へ戻さない\n        else: hist, aim = search(ev, phi, nt, ctx, req, cf, aim, LAP_STEPS[lap], t0, f"周{lap}", first=lap == 0, cal=lap == 0); allh += hist; laps.append(len(hist)); b = pick(hist, lap > 0)')
one('raw = str(src).endswith(".npy"); rough = raw or ', 'pj = str(src).endswith(".phi.npy"); raw = str(src).endswith(".npy") and not pj; rough = raw or ')
one('    if raw: phi, one = tidy(field_of_psi(z, ctx), ctx); sv, sf_ = ev.mesh(phi)\n', '    if pj: _, em = nub.denub(z.astype(float), ctx); ctx = NS(**{**vars(ctx), "essential_mask": em}); CTX[0] = ctx; phi, one = tidy(z.astype(float), ctx); phi0 = phi; sv, sf_ = ev.mesh(phi)      # 仕上げた形の場(.phi.npy)から続ける。メッシュから作り直すと、ならしで太り、外した保持の粒も戻る(kb15 で 7,902 → 8,302)ので、場をそのまま使い、粒を外した保持の印も引き継ぐ\n    elif raw: phi, one = tidy(field_of_psi(z, ctx), ctx); sv, sf_ = ev.mesh(phi)\n')
one('    if not raw: phi, one = tidy(field_of(vs, fs_, ctx), ctx)', '    if not raw and not pj: phi, one = tidy(field_of(vs, fs_, ctx), ctx)')
one('r0, L0, w0 = check(tidy(field_of(vs, fs_, ctx), ctx)[0], "元の形")', 'rho[0] = 1.0; r0, L0, w0 = check(phi0 if pj else tidy(field_of(vs, fs_, ctx), ctx)[0], "元の形")')
one('    for lap in range(LAPS):\n', '    if "o" in OPT:      # o: 仕上げた形の続きから削る。元の形を 2 つの格子で実際に解いて確かめ(比の見積もりで細かい方を飛ばさない)、幅が通れば best に入れる。仕上げ自身の目標(15° でも 2.0)にわずかに届かなくても前の仕上げが返した形なので、それより重い形も、傾きの目標を下げた形も返さない\n        rho[0] = 1.0; r0, L0, w0 = check(phi, "元の形")\n        if best is None and r0 is not None and w0: best = (r0["vol"], phi, r0)\n    for lap in range(LAPS):\n')
open('shaveH.py','w',encoding='utf8',newline='\n').write(s)
