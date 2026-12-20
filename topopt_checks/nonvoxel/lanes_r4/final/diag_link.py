"""芯骨格の最初の形(強度の計算なし)で、必要な所どうしがつながっているか。 python diag_link.py <題材>"""
import sys; from pathlib import Path
HERE = Path(__file__).resolve().parent; LAB = HERE.parents[1]; sys.path.insert(0, str(HERE)); import cases4, fixmem
p = LAB / "lanes/coresdf/r3"; sys.path.insert(0, str(p)); src = (p / "run_sdf.py").read_text(encoding="utf-8"); import core, geo, judge, fastfem, widthloc, sdf_v2
keep = list(sys.path); sys.path.insert(0, str(LAB / "lanes/tilt/r3")); import tiltlib; sys.path[:] = keep; fixmem.install()
for k, v in cases4.NEW.items(): core.CASES[k] = (v["model"], v["kw"])
import numpy as np, scipy.ndimage as ndi; import importlib; S = importlib.import_module(sys.argv[2])
case = sys.argv[1]; orig = S.core_to_phi; s26 = np.ones((3, 3, 3), bool)
class Stop(Exception): pass
def parts(m, st=None):
    l, n = ndi.label(m, structure=st); return n, sorted(np.bincount(l.ravel())[1:].tolist(), reverse=True)[:5]
def probe(c0, ctx, **kw):
    E, h = ctx.essential_mask, ctx.h; box = lambda m: [(int(a.min()), int(a.max())) for a in np.nonzero(m)]
    print(case, "格子", E.shape, "h", h, "r_min", round(ctx.r_min, 2), "芯の必要なすき間", round(ctx.min_clearance_mm, 2))
    le, ne = ndi.label(E); print("  必要な所の塊", ne, [(int((le == i).sum()), box(le == i)) for i in range(1, ne + 1)], "端の組", [len(g) for g in ctx.terminal_groups])
    print("  設計空間", parts(ctx.design_mask), "芯を通せる所(6近傍)", parts(ctx.safe_core), "(26近傍)", parts(ctx.safe_core, s26))
    bb = ctx.graph.steiner_backbone(np.where(ctx.design_mask, 1.0, 0.0), ctx.safe_core, ctx.phi_design, h, ctx.terminal_groups); print("  背骨のマス", int(bb.sum()), "うち通せる所の外", int((bb & ~ctx.safe_core).sum()), "背骨＋必要な所", parts(bb | E, s26))
    for name, c in (("背骨だけ", bb), ("最初の芯", c0)):
        phi, mask = orig(c, ctx); m, n = parts(phi > 0); lm, nm = ndi.label(phi > 0); print(f"  {name}: phi>0 の塊 {m} {n}  解析のマス {parts(mask)}  必要な所が入る塊", [np.unique(lm[(le == i) & (lm > 0)]).tolist() for i in range(1, ne + 1)])
    import proto_sdf_remodel as PR; comp = ((0.65 * h) ** 2) / max(2.0 * ctx.r_min, h) * 0.45; r_t = ctx.r_min + comp
    for nm, dm in (("設計空間の中だけ", ctx.design_mask), ("外のマスも", np.ones_like(ctx.design_mask))):
        st = PR.faired_core_sdf(c0, dm, ctx.phi_design, E, ctx.min_clearance_mm, r_t, h); sm = S.smax_poly(st, ctx.phi_keep, max(0.85 * h, 0.72 * ctx.r_min)); ga = ndi.gaussian_filter(sm, sigma=0.65)
        edge = ctx.design_mask & (ctx.phi_design > 0) & (ctx.phi_design < 1.5 * h) & (st > 0) & ~E; cut = np.minimum(sm, ctx.phi_design)[edge] - np.minimum(ga, ctx.phi_design)[edge]
        print(f"  {nm}: 縁のマス {int(edge.sum())} ぼかしで消えた {int((edge & (ga <= 0)).sum())} 下がった量 中央 {np.median(cut):.2f} 最大 {cut.max():.2f} mm")
        for q in [(12, 11, z) for z in range(17, 21)] if case == "kb11" else []: print("     ", q, "管の場 %.2f 合わせた後 %.2f ぼかした後 %.2f" % (st[q], sm[q], ga[q]))
    pd, pk, pc = ctx.phi_design, ctx.phi_keep, ctx.phi_cap; D = ctx.design_mask
    for nm, m in (("設計空間の距離>0", (pd > 0) & D), ("上限の場>0", (pc > 0) & D), ("両方>0", (pd > 0) & (pc > 0) & D), ("上限>0 か必要な所", ((pc > 0) & D) | E)): print("  ", nm, parts(m))
    phi, mask = orig(c0, ctx); lm, nm2 = ndi.label(phi > 0); ids = np.argwhere(bb & (phi <= 0)); print("  背骨のうち材料にならなかったマス", len(ids))
    for i in map(tuple, ids): print("    ", i, "必要" if E[i] else "", "設計までの距離 %.2f 保持 %.2f 上限 %.2f できた場 %.2f" % (pd[i], pk[i], pc[i], phi[i]))
    big = [ndi.binary_dilation(lm == k, iterations=1) for k in range(1, nm2 + 1)]
    if nm2 == 2:
        d1 = ndi.distance_transform_edt(lm != 1, sampling=ctx.h); gap = np.argwhere((lm == 2) & (d1 == d1[lm == 2].min())); print("  2 つの塊の最短の間", round(float(d1[lm == 2].min()), 2), "mm 例", gap[:3].tolist()); n = np.argwhere(big[0] & big[1]); print("  両方に隣り合うマス", len(n))
        for i in map(tuple, n[:12]): print("    ", i, "設計内" if D[i] else "設計外", "設計までの距離 %.2f 上限 %.2f できた場 %.2f" % (pd[i], pc[i], phi[i]))
    raise Stop
S.core_to_phi = probe; sys.modules["sdf_v12"] = S; MOD = sys.argv[2]
g = {"__name__": "run_sdf_wrapped", "__file__": str(p / "run_sdf.py")}; exec(compile(src, str(p / "run_sdf.py"), "exec"), g)
for k, v in cases4.NEW.items(): g["CASES"][k] = (v["model"], v["kw"])
sys.argv = ["run_sdf.py", case, "--out", str(HERE / "old" / f"diag_link_{case}.npz"), "--module", MOD]
try: g["main"]()
except Stop: pass
