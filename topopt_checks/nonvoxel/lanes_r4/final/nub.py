"""必ず残す所を 2.5 mm のセルで決めているために、本当の保持の外へはみ出して残る粒を、できた形から外す。部材(保持のセル以外の材料)から NEAR mm 以内は残し、NEAR+2 mm までで滑らかにつなぐ。
python nub.py <題材> <形.npz> [NEAR]   前後の体積・安全率(h/4)・幅を出す。lanes/coresdf の .venv"""
import sys, numpy as np
from scipy.ndimage import distance_transform_edt as edt, binary_dilation as dil
def denub(phi, ctx, near=3.0):
    """戻り (粒を外した場, 残すセルを本当の保持と部材の付け根だけに絞った essential_mask)。"""
    pk = np.asarray(ctx.phi_keep, float); em2 = dil(ctx.essential_mask, iterations=2); d = edt(~((phi > 0) & ~em2)) * ctx.h      # 粒のふくらみ(保持のセルから 2 セル以内)は部材と数えない
    lim = pk + np.maximum(1.5 * (near + 1.5 - d), -0.8)      # 外す所は保持の面より 0.8 mm 内へ下げる(面に重なる薄い段を残さない)
    return np.where(em2, np.minimum(phi, lim), phi), ctx.essential_mask & (lim >= -0.5 * ctx.h)
if __name__ == "__main__":
    import adj_bench as B; from adj_bench import H, judge
    case, p = sys.argv[1:3]; near = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0; prob, ctx, ev, req = B.setup(case); z = np.load(p); v, f = judge.finalized(case, np.asarray(z["vertices"], float), np.asarray(z["faces"])); H.AL[0] = 15
    a = H.tidy(H.field_of(v, f, ctx), ctx)[0]; b = denub(a, ctx, near)[0]; R = [H.solve(ev, x, (4,), 24, True) for x in (a, b)]
    print(case, *(f"{n} 体積 {r['vol']:.0f} " + " ".join(f"{t}°:{r['sf'][4][t]:.3f}" for t in (0, 15)) + f" 幅 {r['width'].get('min_width_mm') if isinstance(r['width'], dict) else r['width']}" for n, r in zip(("前", "後"), R) if r["ok"]), f"差 {100 * (R[1]['vol'] / R[0]['vol'] - 1):.2f}%" if R[1]["ok"] else R[1]["reason"])
    if len(sys.argv) > 4: v2, f2 = ev.mesh(b); np.savez(sys.argv[4], vertices=v2, faces=f2)
