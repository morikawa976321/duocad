"""shaveF.py の第16版(方式名 sG-・qG-)。違いは、大きい題材で進まない計算を省くことだけ: (1) 形が前の回と同じなら、距離の場の作り直しを試さない(結果は変わらない)。
(2) 場の格子が BIG_CELLS を超える題材では、作り直しが違う形で REDO_N 回続けて失敗したら、以後は REDO_EVERY 回に 1 回だけ試す。(3) 同じく、形が STILL_N 回続けて動かなければ、その周を終える。
(2)(3) を小さい題材にも掛けると、k3 のレベルセットで、7 回失敗した後の 8 回目に通る作り直しを逃し、1.8% 重くなった。
(4) BUDGET 秒を超えたら削るのをやめて確かめへ進む(外の時間切れだと形が残らない)。
(11) 補強の輪で、強度は足りて壁厚法だけで落ちた形は、押し出した形から 1 回だけ続け、なお落ちれば補強をやめる(補強は強度しか動かさないので、同じ形を傾きを下げながら確かめ直していた)。
     周ごとの歩数を extra.laps に、(9)(10) の押し出しの回数を extra.push に残す。
(10) (9) で押し出した形が製品の幅で落ちたら、その違反の組も同じように押し出す(押し出しは合わせて 3 回まで)。仕上げきれないときは、製品の幅と強度が通った形のうち壁厚法の細い面積が一番小さいものを返す。
(9) (8) で壁厚法だけに落ちた候補(製品の幅と強度は通る)は、薄い壁の両面を「足りない分の半分 + 0.05 mm」ずつ押し出して確かめ直す。
(8) 合格の候補は、製品の幅の判定に加えて壁厚法 P1 でも薄い壁が無いこと。削りを止める太さも「要求 − 要素/4 + 0.1 mm」より下げない(FIN_WALL=0 で両方外す)。
(7) 格子に結びつく mm の長さ(押し出し・戻しの半径、動かす帯、応力を拾う範囲、1 歩の削り、保持の近く、削りの体積の上限)を SH 倍にする。小さい題材は変わらない。
(6) 削りで幅を守る範囲(接触点から格子点まで)を、1.5 mm と 0.9×格子の大きい方にする。小さい題材(格子 1.2 mm 前後)は変わらない。
(5) 高応力の所だけの補強で 0° の目標に届かなかったら、最後に形全体を一様に太らせる(太らせても細い所はできない)。kb11 の剥がしは 0° 1.997、レベルセットは 1.797 で、補強の伸びが鈍って止まり、不合格の形を出していた。
shaveE.py の第15版(方式名 sF-・qF-)。違い(大きい題材の時間を減らす。小さい題材の形は第14版と変わらないはず):
m. 途中の形の幅を測るときは、自己交差の検査を省く(hanger90 で 1 回の削りの約 4 割)。場を作り直した直後・強度を解く前・渡す形では、これまでどおり検査する。
n. 強度が目標の 1.5 倍以上ある間は、歩幅を 2 倍(最大 0.8 mm)にする。
shaveD.py の第14版(方式名 sE-・qE-)。違い:
i. 周 0 の終わりに、採点の 2 格子(1/4・1/5)の比を実測して次の周の目標にする。第13版までは仮の値 0.95 で、実際は 0.90 の k2 で周 1 が削り過ぎ、周 2 の補強だけで 4% 太った。
j. 周 1 以降は、荷重の向きを確かめと同じ 24 方位で見る(解く回数は同じで、応力の合成だけ増える)。
k. 最後に、周 1 以降に通った形のうち、今の合格より軽く、1/4 格子で合格しているものを軽い順に 3 つまで確かめる。1 回の削りごとに安全率が数 % 揺れるので、予測で外した形にも合格があり得る。
l. 合格して余りが小さくても、体積がまだ減っている間は次の周へ進む。
shaveC.py の第13版(方式名 sD-・qD-)。違い:
g. 止める太さを少し割っている際どい点は、削りのついでに最大 0.1 mm ずつ外へ動かして割らないようにする。動かさないと、表面が動いていないのに標本の数え方が変わって違反になる(diag_rest.py)。
h. 場の作り直しで残った違反も、その 2 点だけを太らせて直す。第12版は作り直しを見送っていて、回の 2/3 で見送りになった。
shaveA.py の第12版(方式名 sC-・qC-)。違い:
f. 削るたびに、場を今の表面からの距離に作り直す(redist)。足し引きを重ねた場は距離でなくなり、場を 0.4 動かしても表面が 0.4 mm 動かない。k3 では 6 回目あたりから、1 回の削りで 1000 点前後の違反が出て、
   ほとんど戻す羽目になっていた。作り直した場から始めると、同じ形から 6 回で 11.75k → 11.02k まで、違反 100 点ほどで進んだ(diag_mass.py)。
d. 削りを止める太さ t を、その時の測り方の差の実測ではなく、板と丸棒のそれぞれで「必ず合格と測られる太さ」(slab_t.py・rod_t.py。採点と同じ数え方を格子の位置を変えて数えた)から決める。
   要求 5 mm・標本 0.625 mm で、板は向きにより 4.34〜4.91 mm、丸棒は 4.81〜5.13 mm。第10版は板でも最大 5.17 mm で止めていた。実測の差は格子との位置で変わるので、形が少し動くと一度に 1000 点以上が違反になることもあった(k3)。
e. (第11版では戻す範囲を 8 mm まで広げたが、残る違反は、表面が動いていないのに標本の数え方が変わった際どい点で、広げても消えなかった。2 回に戻した。diag_rest.py)
shave9.py の第10版(方式名 sA-・qA-)。違い:
a. 仕上げの後半(周 1 以降)は、採点の粗い方の格子(1/4)で削る。1/3 格子で見た強度と採点の格子との比は形とともに動き、k2 では 1.15 → 約 1.24 まで開いて、最後の補強で 4〜5% 太っていた。
b. 確かめ(採点の 2 格子)で出た過不足を目標 aim に入れ、削りへ戻って数歩進め、もう一度確かめる(LAPS 回)。補強だけで合わせるのは、それでも通らないときに限る。
c. 補強で幅の違反ができたら、その所だけ補強の前へ戻す。外へ動かして直すと、k5・k3 で 1 回 110〜165 mm3 増えていた。
shave8.py の第9版(方式名 s9-・q9-)。違い:
1. 強度が足りない回でも、応力の比が COLD2 未満の面は削り続ける(歩幅は半分)。第8版までは全部止まり、完成形に応力の比 0.6 未満の面が 25〜75% 残っていた(diag_cold.py)。
2. 削りを止める太さを、要求の 0.94 倍の固定値から、場所ごとの値(合格線 + 採点と細かい測り方の差)に替えた。第7・8版の違反の 87〜90% は、この差を見ていないためだった。
3. 削って生じた幅の違反は、外へ動かして直すのではなく、違反した所だけを削る前の形へ戻す(undo)。削る前の形は幅を満たしているので、元より太らず、全部戻せば必ず満たす。
   第7・8版は外へ動かしていて、k5 では 1 回に約 400 mm3 削って約 500 mm3 足し戻し、削りが進まなくなっていた。
5. 形が自己交差などの検査に落ちても、そこで終わらず、直前の形から半分の歩幅で続ける(4 回まで)。
6. 最後の補強は、足りない分に合わせて弱める。1.5% 足りないだけで強度を 10% 増やしていた。通ったら、直前の足りない形との間で半分ずつ戻す(2 回まで)。
4. 戻しても残る違反に、すぐ球を足さない。k2 では 1 点のために球が 2 回足され、そのたび約 5% 増えた。3 回動かしても消えない点は、まわりを削る・太らせるの両方を試し、違反が減って強度の道が切れない方を採る。球は最後だけ。
shave7.py の第8版(方式名 s8-・q8-)。違い: 大きい題材で、格子の細かさが上限(final_check.MAX_FINE_ELEMENTS)で頭打ちになり、確かめの 2 つの細かさが同じ格子になるとき、1 回だけ解く(hanger90 で 1 回 約 400 秒の無駄)。
1/4 格子で足りないのに、細かい格子との比 rho が 1 を超えると予測が 1.0 になり、補強せずに 10 回空回りしていたのも直した(予測で不合格のときは必ず 1 未満を返す)。メモリの枠(LAB_MEMGB)が 9 GB 以上の Windows では、45 万自由度まで直接法で解く(第7版までは 20 万)。答えは同じで 3〜4 倍速い。ほかは第7版と同じ。
shave6.py の第7版(方式名 s7-・q7-)。違い: 幅の違反を作ってから球で直すのをやめ、違反を作らずに削る(contacts・step・repair)。
第6版までは、幅を見ずに 4 回削り、細くなった点へ球を足していた。球は合格線より太いので体積が 6〜19% 増え、球と元の面の境がまた細い点になった。
強度も「直す前」で合わせるので、直した後に余った(k3 で 9〜13%、k1 で 11〜16%)。
第7版は、採点と同じ中軸の点ごとに、向かい合う 2 つの表面の点と太さ w を取り、その 2 点では (w − t)/2 までしか内へ動かさない(t = WT×要求)。板の縁や稜は 2 点に当たらないので、自由に削れる。
残った違反は、その 2 点だけを足りない分の半分ずつ外へ動かし、まわり 3 mm へなだらかにつなぐ。片側が設計空間の端なら、反対側を足りない分だけ余計に動かす。4 回で消えなければ、今までの球を使う。
shave5.py の第6版(方式名 s6-・q6-)。違い: 確かめで、粗い方の採点格子(1/4)の値に、測っておいた 2 格子の比 RHO を掛けて細かい方(1/5)の合否を予測し、
不合格と出たら細かい方を解かずに補強する。合格には、これまでどおり両方の格子が要る。第4版のログ 73 回では、両方解いて細かい方で落ちたのが 35 回、
直前の比による不合格の予測は 25 回中 22 回当たった(外れた 3 回は、わずかに余計に足すだけ)。
shave4.py の第5版(方式名 s5-・q5-)。違い: 題材 hanger* では、保持セルの中の細い点を、太らせる対象と幅の判定から外す。
製品の最小幅の規則と同じ(保持セルは対象外。binary_search._min_width_exempt、final_width.measure_samples の exempt)。hanger90 は棒を通す輪(保持)の
厚さが 4〜5 mm で、要求は 11.9 mm。第4版はその輪のまわりを太らせて 138k → 209k にした。小さい題材の採点(score2)は保持も数えるので、外さない(第4版と同じ動き)。
shave3.py の第4版(方式名 s4-・q4-)。違い: (a) CAL_AT 周目の幅の直しの後に採点の 2 格子を 1 回解き、粗い格子との比 aim(1.0〜1.15)で以後の目標を上げる。細/粗の比は 22 例で 0.86〜1.03、中央 0.954 と形ごとに違い、確かめで 3〜6 回かけて戻していた。(b) 合格した形があれば、次の候補は 4% 以上軽いものだけ試す。候補の並べ方は 体積 / 比^0.6(第3版の 0.3 乗は足りない形をひいきし、k6 で比 1.005 の 14.06k より先に比 0.903 の 13.39k を補強し続けた)。(c) 確かめで 15° を満たせずに終わったら、一番目標に近かった形から、目標の傾きを 10→5→0° と下げて補強を続ける(第3版の k6 のレベルセットは、0° が 1.97 のまま不合格で終わった)。
shave2.py の第3版(方式名 s3-・q3-)。違い: (A) 設計空間の縁(除外の際)で太れない高応力の山は、R_PUSH 以内の表面(部材の反対側)も太らせる。k6 の山は縁まで 0.2 mm しか無く、近くだけ太らせても効かなかった。(B) 目標に届かない間は、どこも薄くしない(第2版は薄くし続け、k6 で比 0.94 → 0.80 に下がった)。(C) 確かめの補強も同じやり方にする。
shave.py の第2版(方式名 s2-〈元の方式〉)。違い: (1) 目標の傾き AL を、元の形が満たしている角度(15→10→5→0°)に合わせる。(2) 応力を拾う範囲 R_U を 3.5 → 2.5 mm(幅 5 mm の部材の裏面を拾わない)。(3) 確かめの補強が効かない形(2 回で比が 0.03 も上がらない)は早めにあきらめる。(4) 元に骨組みの場(探索の psi、.npy、負が内側)も渡せる(方式名 q2-〈元の方式〉。各方式の仕上げを飛ばす)。(5) 1 周で GAIN 以上軽くならなければ周回を止める。
どの方式の完成形にも掛けられる共通の仕上げ(12/20)。表面の応力が余っている所を薄く、足りない所を厚くするのを繰り返す。骨組み(部材の数とつながり方)は変えない。
方式名は sh-<元の方式>(one.py)。元の形 out/<元の方式>_<題材>_s0.npz を読み、軽くならなければ元の形をそのまま返す。
第17版(方式名 sH-・qH-)。違い: (13) 一様に太らせた形の幅の違反も押し出す。(14) 削る所・盛る所を、表面の応力の大きさではなく随伴感度(1 mm3 で一番きつい応力がいくら変わるか)で選ぶ。(15) 周 0 の候補が目標の 0.9 に届かなくても、周 1・2 を飛ばさない。

1. 形を符号付き距離の場(正が内側、探索格子の 1/G)にする。
2. 1/3 格子で 0〜15° の応力を解き、表面の各点の「目標の応力に対する比」の近く R_U の最大 U を取る。U > 1 は外へ 0.1〜0.6 mm、U < COLD は内へ最大 0.4 mm ずらす。幅を見ずに INNER 回ずらすごとに、採点と同じ判定で細くなった所だけ、要求の太さの球(半径 + MARGIN)で戻す。
   (幅を守りながらずらすと、場の格子 1.25 mm の粗さで早く止まり、k5 が 13.4k。この交互のやり方の 1 回目が 12.8k)
3. 15° を満たした中で一番軽い形を、採点の 2 つの格子で確かめ、足りなければ高応力の所だけ足す(sdf_v10 の補強と同じ)。
閾値・刻みは自分で置いた値。"""
import math, os, sys, time
from types import SimpleNamespace as NS
import numpy as np
import scipy.ndimage as ndi
from scipy.spatial import cKDTree
import sdf_v11 as S
from duocad.topopt import acceptance, anchor, fem, final_check, final_width, stress, voxelize
import tiltlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "widthshift", "r3")); import widthlib as WL  # noqa: E402
import cases4  # noqa: E402
import slab_t, fincache2 as fincache, nub, adjlib as AD, fastlib
fincache.install()
import fixmem
if sys.platform == "darwin" or float(os.environ.get("LAB_MEMGB", "8")) >= 9: fixmem.BIG = 450_000      # 直接法は 40 万自由度で 7.5 GB、5.6 秒。GPU の反復解法は 21.4 秒(diag_direct.py、PC が空いているとき)
G, CYCLES, INNER, COLD, R_U, STEP_IN, MARGIN = 2, 4, 4, 0.80, 2.5, 0.40, 0.10
AL, GAIN, R_PUSH, CAL_AT, NEXT = [15], 0.005, 7.5, 2, 0.96
edt = ndi.distance_transform_edt
LOG = lambda *a: print(*a, flush=True)


def context(prob):
    sp, cond = prob.prepared.space, prob.prepared.conditions; g = sp.grid; up = lambda a: np.asarray(a, bool).repeat(G, 0).repeat(G, 1).repeat(G, 2); h = float(g.spacing) / G
    fine = voxelize.Grid(origin=g.origin, spacing=h, shape=tuple(int(n) * G for n in g.shape)); dm = up(sp.mask); km = up(cond.keep_cells) & dm if cond.keep_cells is not None else np.zeros(fine.shape, bool)
    ids = np.concatenate([anchor.face_node_ids(cond.table, f) for f in tuple(cond.fixed_faces) + tuple(cond.load_faces)]); es = np.asarray(sp.mask) & False if cond.keep_cells is None else np.asarray(cond.keep_cells, bool) & np.asarray(sp.mask)
    act = acceptance.active_nodes(es).ravel(); un = [n for n in ids if not act[n]]
    if un: es = es | (stress.boundary_layer_cells(g.shape, np.asarray(un, np.int64)) & np.asarray(sp.mask))
    em = up(es); pd, pk, cap = S.build_geometry(prob, NS(grid=fine, obstacle=up(sp.obstacle)), cond, em, km, dm, h, True, 0.15); r = 0.5 * float(prob.resolved.min_width.requested_mm)
    if TRIM: em = em & (np.asarray(pk) >= -0.5 * h)
    return NS(h=h, r_min=r, grid=fine, design_mask=dm, keep_mask=km, essential_mask=em, phi_design=pd, phi_keep=pk, phi_cap=cap)


def field_of(v, f, ctx, k=3):
    """メッシュ → 符号付き距離(mm、内側が正)。場の格子の 1/k で占有化して距離を取り、セル中心の値を読む。"""
    g = ctx.grid; fg = voxelize.Grid(origin=g.origin, spacing=g.spacing / k, shape=tuple(int(n) * k for n in g.shape)); soup = voxelize.TriangleSoup(positions=np.asarray(v, float), triangles=np.asarray(f), face_index=np.zeros(len(f), np.int64))
    m = voxelize.occupancy(soup, fg, allow_empty=True)[0]; sd = (np.where(m, edt(m) - 0.5, 0.5 - edt(~m)) * float(fg.spacing)).astype(np.float32); return ndi.gaussian_filter(sd, 1.0)[k // 2::k, k // 2::k, k // 2::k].astype(float)


def field_of_psi(psi, ctx):
    """探索の場(1/2 格子、負が内側)→ 符号付き距離(mm、内側が正)。"""
    m = psi < 0; assert m.shape == tuple(ctx.grid.shape), (m.shape, ctx.grid.shape); return ndi.gaussian_filter(np.where(m, edt(m) - 0.5, 0.5 - edt(~m)) * ctx.h, 0.7)


def tidy(phi, ctx):
    """保持を残し、設計空間からはみ出さず、保持とつながらない塊と閉じた空洞を無くす。"""
    phi = np.where(ctx.essential_mask, np.maximum(phi, 0.45 * ctx.h), np.minimum(phi, np.maximum(ctx.phi_design, -0.5 * ctx.h))); phi = np.minimum(phi, ctx.phi_cap); pos = phi > 0; lab, n = ndi.label(pos)
    ids = np.unique(lab[ctx.essential_mask & pos]); ids = ids[ids > 0]; ok = np.isin(lab, ids); phi = np.where(pos & ~ok, -0.25 * ctx.h, phi); hole = ndi.binary_fill_holes(ok) & ~ok & ctx.design_mask; return np.where(hole, 0.25 * ctx.h, phi), len(ids) == 1


FAT = 1.5      # 強度がこの倍以上余っている間は歩幅を 2 倍にする。自分で置いた値
FAR = 10.0      # 表面からこれより遠い所は値をそろえる(mm)。後で使うのは表面から 6 mm 以内だけ。全部の点で探すと hanger90 で 1 回 256 秒かかる


def redist(ev, phi, ctx):
    """場を、今の表面(場の 0 の面)からの符号付き距離(mm、内側が正)に作り直す。表面は動かさない。"""
    v, f = ev.mesh(phi); T = np.asarray(v, float)[np.asarray(f)]; c = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); ar = 0.5 * np.linalg.norm(c, axis=1); nm = c / np.maximum(2.0 * ar, 1e-12)[:, None]; g = np.random.default_rng(0); i = np.repeat(np.arange(len(T)), np.ceil(ar / 0.06).astype(int)); r = g.random((len(i), 2)); r[r.sum(1) > 1] = 1 - r[r.sum(1) > 1]
    P = T[i, 0] + r[:, :1] * (T[i, 1] - T[i, 0]) + r[:, 1:] * (T[i, 2] - T[i, 0]); X = np.asarray(ctx.grid.origin) + (np.indices(phi.shape).reshape(3, -1).T + 0.5) * ctx.h; d, j = cKDTree(P).query(X, distance_upper_bound=FAR); d = np.minimum(d, FAR); j = np.minimum(j, len(P) - 1); s = np.where(phi.ravel() > 0, 1.0, -1.0); pl = np.abs(np.einsum("ij,ij->i", X - P[j], nm[i[j]]))
    return (s * np.where(d < 0.6, np.minimum(pl, d), d)).reshape(phi.shape)      # 表面のすぐ近くは、撒いた点までではなく面までの距離


SOL = []


def solve(ev, phi, factors, n_az, width, adj=False):
    """solve_ の控え(直近 40 個)。同じ場・同じ格子・同じ方位・同じ目標の傾きなら解き直さない。adj なら、最初の格子の随伴感度も r["adj"] に入れる。"""
    r = next((q for p, k, q in SOL if p is phi and k == (factors, n_az, AL[0]) and (not adj or "adj" in q)), None)
    if r is None:
        r = solve_(ev, phi, factors, n_az, False, adj)
        if r["ok"]: SOL.append((phi, (factors, n_az, AL[0]), r)); del SOL[:-40]
    r = dict(r)
    if r["ok"]:
        r["sf"] = dict(r["sf"])
        if width: v2, f2 = fincache.finalized(ev, phi); c = ev.judge.case_at(ev.name, 1, light=True); r["width"] = final_width.measure(v2, f2, spacing=float(c.grid.spacing), required_mm=c.min_width)
    return r


def wider(ev, s):
    """応力を数える範囲に、粗いセルでは保持だが本当の保持の立体の外(0.4 mm より外)にある材料を足す。固定・荷重の面に接する層は足さない。"""
    c = CTX[0]; fine, mat, cond = s["fine"], s["material"], s["cond"]; g = ev.judge.case_at(ev.name, 1, light=True).prob.prepared.space.grid; k = int(round(float(g.spacing) / float(fine.spacing))); lo = np.round((np.asarray(fine.origin) - np.asarray(g.origin)) / float(g.spacing)).astype(int); hi = lo + np.array(mat.shape) // k
    ids = np.concatenate([anchor.face_node_ids(cond.table, x) for x in tuple(cond.fixed_faces) + tuple(cond.load_faces)]); lay = final_check._refine_cells(stress.boundary_layer_cells(g.shape, ids), lo, hi, k); x = np.argwhere(mat & ~s["region"] & ~lay); q = (np.asarray(fine.origin) + (x + 0.5) * float(fine.spacing) - np.asarray(c.grid.origin)) / c.h - 0.5; d = ndi.map_coordinates(np.asarray(c.phi_keep, float), q.T, order=1, mode="nearest"); r = s["region"].copy(); r[tuple(x[d < -0.4].T)] = True; return r


CTX = [None]


def solve_(ev, phi, factors, n_az, width, adj=False):
    """安全率 {分割数: {0,5,10,15}} と、全部の表面の点・目標の応力に対する比 util(15° までの最悪方向)。"""
    j = ev.judge
    try: v2, f2 = fincache.finalized(ev, phi)
    except Exception as e: return dict(ok=False, reason=f"finalize:{e}"[:120])  # noqa: BLE001
    tri = v2[f2]; c = j.case_at(ev.name, 1, light=True); out = dict(ok=True, vol=float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0), sf={}); P, U = [], []
    lo, hi = final_check._crop(c.prob.prepared.space.grid, v2); kmax = max(1, int((final_check.MAX_FINE_ELEMENTS / max(1, int(np.prod(hi - lo)))) ** (1 / 3) + 1e-9)); out["kmax"] = kmax; W, meta = tiltlib.cone_weights(15.0, 5.0, n_az); th = np.array([x[0] for x in meta]); W = W * np.where(th > 0, TILT, 1.0)[:, None]
    for k in factors:
        try:
            s = tiltlib.fine_setup(c.prob, v2, f2, min(k, kmax)); fine, mat, tb, cond = s["fine"], s["material"], s["table"], s["cond"]; s["region"] = wider(ev, s) if TRIM else s["region"]; f0 = sum(tb.load_vector([x], cond.forces[i]) for i, x in enumerate(cond.load_faces))
            m = fem.Model(*mat.shape, fixed_dofs=tb.fixed_dofs(cond.fixed_faces), load=f0, extra_fixed_dofs=anchor.floating_dofs(mat), active_mask=mat); so = AD.Sol(m, mat); us = stress.UnitScale(element_mm=float(fine.spacing), load_n=1.0, youngs_modulus_mpa=float(cond.youngs_modulus_mpa), solved_load=1.0, solved_youngs_modulus=float(m.E))
            try:
                X = so.solve(np.stack([f0, *tiltlib.tilted_loads(tb, cond.load_faces, cond.forces)])); T, ids = tiltlib.exposed_face_tensors(m, X, mat, s["region"], us)
                if adj and k == factors[0]: out["adj"] = AD.sens(m, mat, s["region"], fine, X, so, us.stress_factor, AL[0], p=20.0 if "p" in OPT else 10.0, tilt=TILT, n_az=24 if "z" in OPT else 8)
            finally: so.free()
        except Exception as e:  # noqa: BLE001
            if isinstance(e, MemoryError): raise
            return dict(ok=False, reason=f"solve:{type(e).__name__}:{e}"[:160])
        al, n = float(cond.allowable_mpa), tiltlib.top_count(fine.spacing); sf = al / tiltlib.top_values(T, W, n); out["sf"][k] = {a: float(sf[th <= a + 1e-6].min()) for a in (0, 5, 10, 15)}; u = np.zeros(T.shape[1])
        Wa = W[th <= AL[0] + 1e-6]
        for i in range(0, len(Wa), 4): u = np.maximum(u, stress.von_mises(np.einsum("kb,bnc->knc", Wa[i:i + 4], T)).max(axis=0))
        face = ids % 6; x = np.stack(np.unravel_index(ids // 6, mat.shape), axis=1) + 0.5; x[np.arange(len(x)), face // 2] += np.where(face % 2 == 0, -0.5, 0.5); P.append(np.asarray(fine.origin) + x * float(fine.spacing)); U.append(u / (al / 2.0))
        if min(out["sf"][k][0] / 2.01, out["sf"][k][AL[0]] / 2.0) < 1.0: break      # 粗い方で足りなければ細かい方は解かない
    out["pts"], out["util"] = np.concatenate(P), np.concatenate(U)
    if width: out["width"] = final_width.measure(v2, f2, spacing=float(c.grid.spacing), required_mm=c.min_width)
    return out


def lack(r, al=None):
    al = AL[0] if al is None else al; return min(min([x[0] / 2.01, *(x[a] / 2.0 for a in (5, 10, 15) if a <= al)]) for x in r["sf"].values())      # 傾き 0° のときも並びで渡す(第4版は min(数値) になって落ちる)


def amount(u, req): return np.clip(0.3 * req * (u - 1.0) + 0.10, 0.10, 0.60)


CAL_STEP, STEPS, COLD2 = 8, 28, 0.60
SPARE = float(os.environ.get("SHAVE_SPARE", "0.05"))      # 採点に通る太さへの余裕(mm)。自分で置いた値


CC = []


def contacts(ev, phi, ctx, req):
    """contacts_ の、直近 4 つの場の控え(場は書き換えず、毎回新しい配列を作るので、同じ配列なら同じ結果)。"""
    for p, c in CC:
        if p is phi: return c
    c = contacts_(ev, phi, ctx, req); CC.append((phi, c)); del CC[:-4]; return c


def contacts_(ev, phi, ctx, req):
    """採点(final_width.measure_samples)と同じ標本格子・同じ中軸で、向かい合う表面の 2 点と太さを返す。太さは、表面に撒いた点で標本の刻みより細かく測り直す。"""
    v, f = fincache.finalized(ev, phi, light=True); sg = final_width._sampling_grid(v, float(ev.h0), final_width.MAX_SAMPLES); hs = float(sg.spacing)
    ins = voxelize.occupancy(voxelize.TriangleSoup(positions=v, triangles=f, face_index=np.zeros(len(f), np.int64)), sg, allow_empty=True)[0]; ft = edt(ins, return_distances=False, return_indices=True); lim = math.cos(math.radians(final_width.MEDIAL_MIN_ANGLE_DEG)); O = [[], [], [], []]
    for ax in range(3):
        a, b = [slice(None)] * 3, [slice(None)] * 3; a[ax], b[ax] = slice(None, -1), slice(1, None); p = np.argwhere(ins[tuple(a)] & ins[tuple(b)]); q = p.copy(); q[:, ax] += 1
        fp, fq = (ft[:, i[:, 0], i[:, 1], i[:, 2]].T.astype(float) for i in (p, q)); m = (p + q) / 2.0; u, w = fp - m, fq - m; nu, nw = np.linalg.norm(u, axis=1), np.linalg.norm(w, axis=1)
        k = (np.einsum("ij,ij->i", u, w) / np.maximum(nu * nw, 1e-12) < lim) & (nu + nw - 1.0 > final_width.NOISE_FLOOR_SAMPLES) & ((nu + nw - 1.0) * hs < 2.0 * req)
        for o, y in zip(O, (m[k], fp[k], fq[k], (nu + nw - 1.0)[k] * hs)): o.append(y)
    m, fp, fq, ws = (np.concatenate(o) for o in O); at = lambda x: np.asarray(sg.origin) + (x + 0.5) * hs; m, fp, fq = at(m), at(fp), at(fq); k = fixable(m, ctx); m, fp, fq, ws = m[k], fp[k], fq[k], ws[k]
    T = v[f]; ar = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1); g = np.random.default_rng(0); i = np.repeat(np.arange(len(f)), np.ceil(ar / 0.12).astype(int)); r = g.random((len(i), 2)); r[r.sum(1) > 1] = 1 - r[r.sum(1) > 1]; tr = cKDTree(T[i, 0] + r[:, :1] * (T[i, 1] - T[i, 0]) + r[:, 1:] * (T[i, 2] - T[i, 0]))
    if len(m): p2, q2 = (tr.data[tr.query(x)[1]] for x in (fp, fq)); w = np.linalg.norm(p2 - m, axis=1) + np.linalg.norm(q2 - m, axis=1)
    else: p2, q2, w = fp, fq, ws
    if len(m):      # 向かい合う向きが近所(2.5 mm)でそろっていれば板、ばらけていれば棒とみなし、板と棒の値の間を取る
        n = q2 - p2; n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9); k = (req - hs) / hs; d, j = cKDTree(m).query(m, k=min(24, len(m)), distance_upper_bound=2.5 * SH(ctx)); j = j.reshape(len(m), -1); ok = j < len(m); c2 = np.where(ok, np.einsum("ij,ikj->ik", n, n[np.minimum(j, len(m) - 1)]) ** 2, 0.0).sum(1) / np.maximum(ok.sum(1), 1)
        s = slab_t.look(n, k); t = hs * (s + np.maximum(k + ROD - s, 0.0) * np.clip((0.97 - c2) / 0.27, 0.0, 1.0)) + SPARE
        if WALL: t = np.maximum(t, req - cases4.NEW.get(ev.name, {}).get("kw", {}).get("element_size_mm", float(ev.h0)) / 4 + WALL_PAD)      # (8) 採点の数え方では板を 4.34 mm まで削れるが、壁厚法では 4.375 mm 未満が細い
    else: t = w
    return NS(p=p2, q=q2, w=w, ws=ws, t=t, bad=ws < req - hs, m=m)


def spread(x, P, A, r0, r1):
    """点 P の量 A(正)を、距離 r0 までそのまま、r1 で 0 になるように広げた最大値。"""
    d, j = cKDTree(P).query(x, k=min(24, len(P)), distance_upper_bound=r1); d, j = d.reshape(len(x), -1), j.reshape(len(x), -1); return (np.append(A, 0.0)[j] * np.clip((r1 - np.where(np.isfinite(d), d, r1)) / (r1 - r0), 0.0, 1.0)).max(axis=1)


def push(phi, ctx, req, c, extra):
    """違反した 2 点を、足りない分の半分 + extra ずつ外へ動かす。片側がふさがれていれば、反対側をその分だけ余計に動かす。"""
    need = np.maximum(0.5 * (c.t[c.bad] - c.w[c.bad]), 0.05) + extra; P, Q = c.p[c.bad], c.q[c.bad]; org = np.asarray(ctx.grid.origin); room = lambda X: np.maximum(ctx.phi_design[tuple(np.clip(np.floor((X - org) / ctx.h).astype(int), 0, np.array(phi.shape) - 1).T)], 0.0)
    a, b = room(P), room(Q); na, nb = need + np.maximum(need - b, 0.0), need + np.maximum(need - a, 0.0); g = np.argwhere(np.abs(phi) <= 4.0 * SH(ctx)); D = np.zeros(phi.shape); D[tuple(g.T)] = spread(org + (g + 0.5) * ctx.h, np.vstack([P, Q]), np.concatenate([na, nb]), 1.2 * SH(ctx), 3.0 * SH(ctx)); return tidy(phi + D, ctx)[0]


def carve(phi, ctx, req, c, extra):
    """違反した所を削り落とす。中軸の点のまわり、太さの半分 + extra の球を抜く(必要領域は tidy が残す)。"""
    org = np.asarray(ctx.grid.origin); g = np.argwhere(phi > -1.0); x = org + (g + 0.5) * ctx.h; m, w = c.m[c.bad], c.w[c.bad]; d, j = cKDTree(m).query(x, k=min(8, len(m))); d, j = d.reshape(len(x), -1), j.reshape(len(x), -1); b = phi.copy(); tt = tuple(g.T); b[tt] = np.minimum(phi[tt], (d - 0.5 * w[j] - extra).min(axis=1)); return tidy(b, ctx)


def severs(a, b, ctx, req, m):
    """点 m のまわり(半径 1.2×要求の箱)で、場 a の材料が b では 2 つ以上に分かれるか。部材を切る削りを採らないため。"""
    org = np.asarray(ctx.grid.origin); R0 = int(math.ceil(1.2 * req / ctx.h)); q = np.floor((m - org) / ctx.h).astype(int); st = np.ones((3, 3, 3)); cnt = lambda p, s: sum(1 for z in np.bincount(ndi.label(p[s] > 0, structure=st)[0].ravel())[1:] if z >= 4)
    for i in q[:: max(1, len(q) // 24)]:
        s = tuple(slice(max(0, j - R0), j + R0 + 1) for j in i)
        if cnt(b, s) > cnt(a, s): return True
    return False


RAD = ((1.2, 2.4), (1.8, 3.6))      # 戻す範囲(そのまま戻す半径、なだらかに消える半径)


def SH(ctx):
    """(7) mm で置いた長さの倍率。小さい題材(格子 1.25 mm)は 1 で変わらない。hanger90(1.98 mm)は 1.59。"""
    return max(1.0, ctx.h / 1.25)


def undo(ev, phi, prev, ctx, req, rounds=2, both=False):
    """幅の違反の所だけ、削る前の場 prev へ戻す(まわり 1.2〜2.7 mm)。太らせた所はそのまま残す。戻すと縁に次の違反が出て連鎖するので、広げるのは 2 回まで。戻り (場, 残った違反の数, 最初の違反の点)。"""
    base = phi; back = prev - base if both else np.maximum(prev - base, 0.0); g = np.argwhere(np.abs(back) > 1e-6); tt = tuple(g.T); x = np.asarray(ctx.grid.origin) + (g + 0.5) * ctx.h; W = np.zeros(len(g)); first = np.zeros((0, 3)); n = 0; hist = []
    for k in range(rounds + 1):
        try: c = contacts(ev, phi, ctx, req)
        except Exception: return phi, -1, first  # noqa: BLE001
        n = int(c.bad.sum()); hist.append(n); first = c.m[c.bad] if k == 0 else first
        if not n or not len(g) or k == rounds: break
        W = np.maximum(W, spread(x, np.vstack([c.m[c.bad], c.p[c.bad], c.q[c.bad]]), np.ones(3 * n), *(SH(ctx) * np.asarray(RAD[k])))); d = np.zeros(phi.shape); d[tt] = W * back[tt]; phi, _ = tidy(base + d, ctx)
    UNDO.append(hist); return phi, n, first


ROD = 1.1      # 丸棒で、合格線より余分に要る太さ(標本単位。rod_t.py で 0.7〜1.2)
HOLD_IT = 5      # 直せなかった所のまわりを、削る対象から外す回数。自分で置いた値
UNDO, STUCK = [], []


def repair(ev, phi, ctx, req, rounds=9, prev=None):
    """残った幅の違反を、向かい合う 2 点を外へ動かして直す。3 回で消えない点は、削る・太らせるの両方を試して違反の少ない方(同じなら軽い方)を採る。戻り (場, 残った違反の数)。"""
    vol = lambda p: float(np.clip(p / ctx.h + 0.5, 0, 1).sum() * ctx.h ** 3); v0 = vol(phi); c = None; n = -1; note = []
    def look(p):
        try: return contacts(ev, p, ctx, req)
        except Exception: return None  # noqa: BLE001
    if prev is not None:
        phi, n, first = undo(ev, phi, prev, ctx, req)
        if not n: return phi, 0
    c = look(phi)
    for k in range(rounds):
        if c is None: return phi, -1
        n = int(c.bad.sum())
        if not n: break
        if k < 3: phi = push(phi, ctx, req, c, 0.05 * k); c = look(phi); continue
        if k == rounds - 1 and prev is not None: STUCK.append(np.vstack([first, c.m[c.bad]])); return prev, 0      # 全体を削る前へ戻し、直せなかった所のまわりを数回削らない
        if k == rounds - 1: note.append("球"); phi, n = widen(ev, phi, ctx, req, 3); break
        opt = []; p1 = push(phi, ctx, req, c, 0.05 * k); c1 = look(p1); opt += [(int(c1.bad.sum()), vol(p1), p1, c1, "太")] if c1 is not None else []; p2, one = carve(phi, ctx, req, c, 0.3 + 0.1 * (k - 3)); c2 = look(p2) if one and vol(phi) - vol(p2) < (60.0 * n + 100.0) * SH(ctx) ** 3 and not severs(phi, p2, ctx, req, c.m[c.bad]) else None; opt += [(int(c2.bad.sum()), vol(p2), p2, c2, "削")] if c2 is not None else []
        if not opt: return phi, n
        b = min(opt, key=lambda o: o[:2]); note.append(f"{b[4]}{n}→{b[0]}"); phi, c = b[2], b[3]
    if note: LOG("    幅の直し", " ".join(note), "体積", round(v0), "→", round(vol(phi)), "残り", n)
    return phi, n


def step(phi, ctx, pts, util, req, calm, con=None, cold=COLD, hold=None):
    """表面の応力の比から、場を外(+)か内(−)へずらす。幅は見ないが、部材が消えないよう、直径が要求の 7 割の球が入らない所は内へずらさない。"""
    h = ctx.h; sh_ = SH(ctx); c = np.argwhere(np.abs(phi) <= 4.0 * sh_); x = np.asarray(ctx.grid.origin) + (c + 0.5) * h; tr = cKDTree(pts); far, near = tr.query(x); d, i = tr.query(pts, k=min(96, len(pts)), distance_upper_bound=R_U * sh_)
    u = np.where(np.isfinite(d), np.append(util, 0.0)[np.where(np.isfinite(d), i, len(util))], 0.0).max(axis=1)[near]
    ix = np.clip(((pts - np.asarray(ctx.grid.origin)) / h).astype(int), 0, np.array(phi.shape) - 1); room = ctx.phi_design[tuple(ix.T)]; stuck = (ADJ == "0") & (util > 1.0) & (room < amount(util, req) + 0.3)
    if stuck.any(): ds, js = cKDTree(pts[stuck]).query(x, k=min(32, int(stuck.sum())), distance_upper_bound=R_PUSH); ds, js = ds.reshape(len(x), -1), js.reshape(len(x), -1); u = np.maximum(u, np.append(util[stuck], 0.0)[js].max(axis=1))      # 届かない番号は末尾の 0 を指す
    a = np.where(u > 1.0, amount(u, req), np.where(u < cold, -np.minimum(STEP_IN * sh_, 1.2 * (cold - u)) * calm, 0.0)); a[far > 6.0 * sh_] = 0.0     # 応力を数えない所(固定・荷重・保持の近く)は動かさない
    D, W = np.zeros(phi.shape), np.zeros(phi.shape); D[tuple(c.T)] = a; W[tuple(c.T)] = 1.0; D = ndi.gaussian_filter(D, 1.0) / np.maximum(ndi.gaussian_filter(W, 1.0), 0.2) * (W > 0)
    if con is not None and len(con.w):      # 向かい合う 2 点では、太さが t を割る所まで内へ動かさない
        P = np.vstack([con.p, con.q]); go = np.tile(np.clip(0.5 * (con.w - con.t), -0.1, None), 2); d, j = cKDTree(P).query(x, k=min(12, len(P)), distance_upper_bound=max(1.5, 0.9 * h));      # 格子点から接触点までは最大で格子の対角の半分(0.87h)。hanger90 の h=1.98 では 1.5 mm に届かない点ができる
        go = np.append(go, np.inf)[j.reshape(len(x), -1)].min(axis=1); D[tuple(c.T)] = np.maximum(D[tuple(c.T)], -go)
    if hold is not None and len(hold): D[tuple(c.T)] = np.where(cKDTree(hold).query(x)[0] < 4.0 * sh_, np.maximum(D[tuple(c.T)], 0.0), D[tuple(c.T)])
    return tidy(phi + D, ctx)


OPT = set((__import__("re").search(r"_([a-z]+)\d+[A-Za-z]*(\.npz)?$", str(sys.argv[sys.argv.index("--out") + 1])) or [0, ""])[1]) if "--out" in sys.argv else set(); ADJ = "up" if "u" in OPT else "0" if "n" in OPT else "both"; FIXC, FREE, TRIM, MORE, TILT = "b" not in OPT, "d" in OPT, "k" in OPT, "m" in OPT, 0.7 if "t" in OPT else 1.0; HOLD_L = 3; KC = [2.0]; GROW = "g" in OPT; KA = [0.5]      # FIXC: 削る側の見積もりを、実際に出た変化で直しながら使う(KC 倍、始めの 2.0 は自分で置いた値)。FREE: 効き目が負の面は、応力の比が 1 未満なら削ってよい
# up: 盛る所だけ随伴で選び、削る所は応力の大きさで選ぶ / both: 両方 / 0: 使わない
NEED_MAX = 0.10; EFF, BETA, COLD_A, ADD_MM = 0.5, float(os.environ.get("FIN_BETA", "0.02")), 0.90, 0.30      # 自分で置いた値。1 次の見積もりに対する実際の効き(kb35 で 5% の見積もりが 2%)、1 回に入れ替える応力の割合、削ってよい応力の比、1 回に盛る厚み(mm)


PRED, BG = [], [1.0, None]      # BG: 補強の倍率と、前の回の比


def swap(phi, ctx, r, L, aim, req, calm, con=None, hold=None, beta=0.0):
    """(14) 随伴で削る所と盛る所を選ぶ。応力の p ノルムを上げる量が beta までの範囲で、1 mm3 あたりの効き目が小さい面から削り、その分と目標に足りない分を、効き目が大きい面へ盛って戻す。
    応力の高い面を盛る step は、設計空間の角でその面がふさがれていると効かない(kb35 の剥がしは 23 回盛っても目標の 0.92 で止まり、これは 8 回で届いた)。戻り (場, 保持がつながっているか, 覚え書き)。"""
    A = r["adj"]; P, s, J, o, sh_ = A["pts"], A["s"], A["J"], np.asarray(ctx.grid.origin), SH(ctx); t = cKDTree(P); nb = t.query(P, k=min(48, len(P)), distance_upper_bound=2.0 * sh_)[1]; ok = nb < len(P); ss = (np.append(s, 0.0)[nb] * ok).sum(1) / np.maximum(ok.sum(1), 1)      # 階段状の面ごとの揺れをならす
    U = cKDTree(r["pts"]); far, _ = U.query(P); d, i = U.query(P, k=min(64, len(r["pts"])), distance_upper_bound=R_U * (0.5 if "r" in OPT else 1.0) * sh_); u = np.append(r["util"] * aim, 0.0)[np.where(np.isfinite(d), i, len(r["util"]))].max(axis=1)
    near = far <= 6.0 * sh_; ix = tuple(np.clip(np.floor((P - o) / ctx.h).astype(int), 0, np.array(phi.shape) - 1).T); room = np.clip(ctx.phi_design[ix], 0.0, ADD_MM); keep = ctx.essential_mask[ix]
    # 削る: 効き目の小さい順
    dn = np.where(near & ~keep & (u < COLD_A), np.minimum(STEP_IN * sh_, 1.2 * (COLD_A - u)) * calm, 0.0)
    if FREE: dn = np.where(near & ~keep & (ss < 0) & (u < 1.0), np.maximum(dn, 0.12 * calm), dn)
    if hold is not None and len(hold): dn[cKDTree(hold).query(P)[0] < 4.0 * sh_] = 0.0
    q = np.argsort(ss); ed = KC[0] if FIXC else EFF; cost = np.cumsum((np.maximum(ss, 0.0) * dn * A["a"])[q]) * ed; m = np.zeros(len(P), bool); m[q[:int(np.searchsorted(cost, beta * J, side="right"))]] = True; dn[~m] = 0.0; used = float((np.maximum(ss, 0.0) * dn).sum() * A["a"]) * ed; lo = float(ss[m & (dn > 0)].max()) if (m & (dn > 0)).any() else 0.0
    # 盛る: 効き目の大きい順。余っている強度の分は戻さない。削った面より効き目の小さい面には盛らない
    need = float(np.clip(used / J + (1.0 - L) * (1.2 if L < 1.0 else 1.0), 0.0, NEED_MAX)) * J; up = np.where((room > 0.02) & ~keep & (ss > max(lo, 0.0)) & near, room, 0.0); q = np.argsort(-ss); gain = np.cumsum((ss * up * A["a"])[q]) * (KA[0] if GROW else EFF); n = min(int(np.searchsorted(gain, need)) + 1, int((ss > max(lo, 0.0)).sum())) if need > 0 else 0
    cap = 0.06 if "x" in OPT else 0.12 if "w" in OPT else 1.0
    if n > int(cap * len(P)): n = max(1, int(cap * len(P))); need = min(need, float(gain[n - 1]))      # w・x: 1 回に盛るのは効き目の大きい面の上位 12%・6% まで。足りない分は次の回に回す。盛っただけの 462 回で、強度 1% あたりの体積は、面の 6% までなら 0.10%、6〜12% なら 0.26%、54% 以上なら 1.10%
    m = np.zeros(len(P), bool); m[q[:n]] = True; up[~m] = 0.0; hi = float(ss[q[min(n, len(q)) - 1]]) if n else 0.0
    if n: dn[up > 0] = 0.0
    c = np.argwhere(np.abs(phi) <= 4.0 * sh_); x = o + (c + 0.5) * ctx.h; far2, j = t.query(x); a = np.where(up[j] > 0, ADD_MM, -dn[j]); a[far2 > 6.0 * sh_] = 0.0; D, W = np.zeros(phi.shape), np.zeros(phi.shape); D[tuple(c.T)] = a; W[tuple(c.T)] = 1.0; D = ndi.gaussian_filter(D, 1.0) / np.maximum(ndi.gaussian_filter(W, 1.0), 0.2) * (W > 0)
    if con is not None and len(con.w):      # 向かい合う 2 点では、太さが t を割る所まで内へ動かさない(step と同じ)
        Q = np.vstack([con.p, con.q]); go = np.tile(np.clip(0.5 * (con.w - con.t), -0.1, None), 2); d, k = cKDTree(Q).query(x, k=min(12, len(Q)), distance_upper_bound=max(1.5, 0.9 * ctx.h)); go = np.append(go, np.inf)[k.reshape(len(x), -1)].min(axis=1); D[tuple(c.T)] = np.maximum(D[tuple(c.T)], -go)
    p2, one = tidy(phi + D, ctx); return p2, one, dict(削る=round(float((dn > 0).mean()), 2), 盛る=round(float((up > 0).mean()), 2), 効き目=(round(lo * 1e3, 1), round(hi * 1e3, 1)), 要る=round(need / J, 3), 上げ=round(used / J, 4), 負=round(float(((ss < 0) & (dn > 0)).mean()), 2), KC=round(KC[0], 2), J=J, 盛=n)


def fixable(q, ctx):
    """点 q のうち、幅の規則の対象になるもの(保持セルの外)。"""
    if not getattr(ctx, "keep_free", False): return np.ones(len(q), bool)
    i = np.clip(np.floor((q - np.asarray(ctx.grid.origin)) / ctx.h).astype(int), 0, np.array(ctx.grid.shape) - 1); return ~ctx.keep_mask[tuple(i.T)]


WS = [None]; WA = [0.0]      # 直前の wall_thin が見つけた薄い壁(製品の幅は通ったとき)と、その面積。(9) の押し出しと、仕上げきれないときの形の選びに使う
WALL = os.environ.get("FIN_WALL", "1") == "1"; WALL_PAD = 0.1      # 壁厚法の射線の測りの粗さ分(自分で置いた値)


def wall_thin(ev, phi, ctx, req):
    """(8) 壁厚法 P1(lanes/final/wall4.py と同じ規則)で、保持の外に「要求 − 要素/4」より薄い壁が 4 mm² 以上あるか。
    製品の幅の判定は、中軸の点が出ない所の壁を測らない。第14版の芯骨格は、そこを削り込んでいた(kb04 で 38.6 mm²、壁 3.3〜4.4 mm)。"""
    v, f = ev.mesh(phi); v, f = ev.judge.finalized(ev.name, v, f); lo, hi = v.min(0) - 1, v.max(0) + 1; sp = max(req / 20, (float(np.prod(hi - lo)) / 40e6) ** (1 / 3))
    w = WL.wall_thickness(WL.Window(v, f, lo, hi, sp, need_D=False), v, f, 1.6 * req); kw = cases4.NEW.get(ev.name, {}).get("kw", {}); tol = kw.get("element_size_mm", float(ev.h0)) / 4
    thin = (w["L"] < req - tol) & w["aligned"]
    if getattr(ctx, "keep_free", False): thin &= fixable(w["point"], ctx)
    T = v[f[w["tri"][thin]]]; n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12); P = w["point"][thin]; L = w["L"][thin]      # 射線は -法線(widthlib.wall_thickness)
    WS[0] = NS(p=P, q=P - n * L[:, None], w=L, t=np.full(len(L), req - tol + WALL_PAD), bad=np.ones(len(L), bool)); WA[0] = float(w["area"][thin].sum())
    return WA[0] >= 4.0


def wide_ok(r, ev, phi, ctx, req):
    """幅の合否。保持セルを外す題材では、保持の外に細い点が残っていないかで見る。WALL のときは壁厚法でも見る。"""
    if r["width"]["status"] == "pass" or not getattr(ctx, "keep_free", False): ok = r["width"]["status"] == "pass"
    else: v, f = ev.mesh(phi); v, f = ev.judge.finalized(ev.name, v, f); q, bad, *_ = S.product_thin(v, f, float(ev.h0), req); ok = not (np.asarray(bad, bool) & fixable(q, ctx)).any()
    WS[0] = None
    return ok and not (WALL and wall_thin(ev, phi, ctx, req))


def confirm(ev, phi, rho):
    """採点の 2 格子で解く。粗い方の値と比 rho[0] から細かい方の不合格が予測できたら、細かい方は解かず、応力の比を rho で割って返す。"""
    if len(ev.fine) < 2: r = solve(ev, phi, ev.fine, 24, True); return r, r["ok"] and lack(r) >= 1.0
    a, b = ev.fine[0], ev.fine[-1]; r = solve(ev, phi, (a,), 24, True)
    if not r["ok"]: return r, False
    La = lack(r)
    if min(a, r["kmax"]) == min(b, r["kmax"]): r["sf"][b] = r["sf"][a]; return r, La >= 1.0
    if La < 1.0 or La * rho[0] < 0.985: r["util"] = r["util"] / min(1.0, rho[0]); r["guess"] = round(min(0.999, La, La * rho[0]), 4); return r, False
    s = solve(ev, phi, (b,), 24, False)
    if not s["ok"]: return s, False
    rho[0] = float(np.clip(lack(s) / La, 0.8, 1.1)); s["width"] = r["width"]; s["sf"] = {**r["sf"], **s["sf"]}; s["pts"], s["util"] = np.concatenate([r["pts"], s["pts"]]), np.concatenate([r["util"], s["util"]]); return s, lack(s) >= 1.0


def widen(ev, phi, ctx, req, rounds=5):
    """採点で幅不足になる点(と、あと半標本で不足になる点)に、半径 要求/2 + MARGIN の球を足す。前に足した球の中心から 2.5 mm 以内がまた細いときだけ、片側で届く半径にする。戻り (場, 残った幅不足の点の数)。"""
    h = ctx.h; h0 = float(ev.h0); Q, RR = np.zeros((0, 3)), np.zeros(0); n = -1
    for k in range(rounds + 1):
        v, f = ev.mesh(phi)
        try: v, f = ev.judge.finalized(ev.name, v, f)
        except Exception: return phi, -1  # noqa: BLE001
        q, bad, _, _, w = S.product_thin(v, f, h0, req); fx = fixable(q, ctx); q, bad, w = q[fx], np.asarray(bad)[fx], np.asarray(w)[fx] if np.ndim(w) else w; n = int(bad.sum())
        if not n or k == rounds: break
        ag = cKDTree(Q).query(q)[0] < 2.5 if len(Q) else np.zeros(len(q), bool); Q = np.vstack([Q, q]); RR = np.concatenate([RR, np.where(ag, np.maximum(0.5 * req, req - 0.5 * w), 0.5 * req) + MARGIN])
        c = np.argwhere(phi > -2.0 * req); x = np.asarray(ctx.grid.origin) + (c + 0.5) * h; kk = min(8, len(Q)); d, ix = cKDTree(Q).query(x, k=kk); d, ix = d.reshape(len(x), kk), ix.reshape(len(x), kk); t = tuple(c.T); b = phi.copy(); b[t] = np.maximum(phi[t], np.minimum((RR[ix] - d).max(axis=1), ctx.phi_design[t])); phi, _ = tidy(np.where(ctx.keep_mask, phi, b), ctx)
    return phi, n


LAPS, LAP_STEPS, AIM_MAX = 3, (40, 30, 10) if MORE else (16, 12, 5), 1.4      # 自分で置いた値
REDO_N, REDO_EVERY, STILL_N, BUDGET, BIG_CELLS = 3, 4, 4, float(os.environ.get("FIN_BUDGET_S", "3600")), 1_000_000      # 自分で置いた値。手元の小さい題材は 20〜36 万、hanger90 は 168 万
EVEN_ROUNDS, EVEN_GAIN = 4, 1.5      # 自分で置いた値


POOL = []      # 周 1 以降の形(体積, 1/4 格子での比そのもの, 場, 残った違反)


def nbad(ev, phi, ctx, req, full=False):
    """幅の違反の数。網目が検査に通らない場は -1。full=True なら自己交差も見る。"""
    try:
        if full: fincache.finalized(ev, phi)
        return int(contacts(ev, phi, ctx, req).bad.sum())
    except Exception: return -1  # noqa: BLE001


def search(ev, phi, nt, ctx, req, cf, aim, steps, t0, name, first=False, cal=None):
    """削る・足す・幅を戻すを steps 回まで繰り返す。戻り (履歴 [(体積, 比, 場, 残った違反)], aim)。cal があれば CAL_STEP 回目に採点の格子と比べて aim を直す。"""
    hist, frozen = [], []; flat = fails = still = skips = 0; big = phi.size > BIG_CELLS; calm = base = 1.0 if first else 0.6; last_r = None; tried = None
    for it in range(steps + 1):
        r = solve(ev, phi, cf, 8 if first else 24, False, ADJ != "0"); redo = not r["ok"]
        if redo:
            fails += 1; LOG("  削り", name, it, r["reason"][:70], "→ 前の形へ戻して歩幅を半分に" if hist and fails <= 4 else "")
            if not hist or fails > 4: break
            _, L, phi, nt = hist[-1]; r = last_r; base *= 0.5
        last_r = r
        if first and it == 0:
            AL[0] = int(os.environ["FIN_AL"]) if "FIN_AL" in os.environ else next((a for a in (15, 10, 5) if lack(r, a) >= 0.85), 0); r2 = solve(ev, phi, cf, 8, False, ADJ != '0') if AL[0] < 15 else r; r = r2 if r2["ok"] else r; last_r = r; LOG("  目標の傾き", AL[0])
        if cal and it >= CAL_STEP and not redo:
            q = solve(ev, phi, (ev.fine[0],), 8, False); cal = None
            if q["ok"]: a2 = float(np.clip(lack(r) / max(lack(q), 1e-6), 1.0, AIM_MAX)); hist = [(v_, L_ * aim / a2, p_, n_) for v_, L_, p_, n_ in hist]; aim = a2; LOG("  採点の格子との比", round(aim, 3))
        L = lack(r) / aim
        LOG("  削り", name, dict(it=it, vol=round(r["vol"]), lack=round(L, 3), thin=nt, 戻し=UNDO[-1] if UNDO else None, sf={k: round(x, 2) for k, x in r["sf"][cf[0]].items()}, calm=round(calm, 2), s=round(time.perf_counter() - t0)))
        old = min((x[0] / min(1.0, x[1]) ** 0.6 for x in hist if x[1] >= 0.97), default=math.inf); hist.append((r["vol"], L, phi, nt)); first or redo or POOL.append((r["vol"], lack(r), phi, nt)); new = r["vol"] / min(1.0, L) ** 0.6 if L >= 0.97 else math.inf; flat = 0 if new < 0.997 * old or (not first and max(x[1] for x in hist[:-1] or [(0, 0)]) < 0.995) else flat + 1      # 周 1 以降は、目標に届くまでの補強を停滞に数えない
        if "l" in OPT and not redo and it < steps and len(hist) > 1 and L < 0.985 and hist[-2][1] >= 0.985 and hist[-2][3] == 0 and hist[-1][0] < hist[-2][0]:      # l: 削って強度が落ちたら、目標を超えた所のまわりだけを直前の形へ戻し、HOLD_L 回は削らない。広い面へ盛って取り戻すより軽い。強度が足りた形から進めた 1,711 回のうち 26% で 3% 以上落ちていた
            hot = r["pts"][r["util"] * aim > 1.0]; pv = hist[-2][2]; c = np.argwhere(pv > phi + 1e-3)
            if len(hot) and len(c):
                d = cKDTree(hot).query(np.asarray(ctx.grid.origin) + (c + 0.5) * ctx.h, distance_upper_bound=6.5)[0]; w = np.clip((6.0 - np.minimum(d, 6.0)) / 3.0, 0.0, 1.0); t_ = tuple(c.T); b = phi.copy(); b[t_] += w * (pv[t_] - phi[t_]); b, o_ = tidy(b, ctx)
                if o_ and nbad(ev, b, ctx, req, True) == 0: phi = b; nt = 0; tried = None; frozen.append((it + 1 + HOLD_L, hot)); base = max(0.4, base * 0.8); PRED.clear(); LOG("    強度が落ちた所を直前の形へ戻す", len(hot), "面", round(float((w > 0).mean()), 2)); continue
        if it == steps or (flat >= (8 if MORE else 3) and (not first or it > CAL_STEP + 2)): break
        if big and still >= STILL_N: LOG("  削り", name, "形が動かないので、この周を終える"); break
        if time.perf_counter() - t0 > BUDGET: LOG("  削り", name, "時間の上限を超えたので、確かめへ進む"); break
        base = base if redo else min(1.0, base * 1.2) if L >= 1.0 else max(0.4, base * 0.8); calm, cold = (base * (2.0 if L >= FAT else 1.0), COLD) if L >= 1.0 else (0.5 * base if L >= 0.85 else 0.0, COLD2)
        if phi is not tried and (not big or skips < REDO_N or it % REDO_EVERY == 0):
            tried = phi
            p2, o2 = tidy(redist(ev, phi, ctx), ctx); n2 = nbad(ev, p2, ctx, req, True) if o2 else -1; p0 = p2      # 作り直した場の自己交差は、ここで見つけないと後で前の形まで戻ることになる
            if n2 > 0: p2, n2, _ = undo(ev, p2, phi, ctx, req, both=True)
            for k in range(3):
                if n2 <= 0: break
                p2 = push(p2, ctx, req, contacts(ev, p2, ctx, req), 0.03 * k); n2 = nbad(ev, p2, ctx, req)
            if n2 == 0 and p2 is not p0: n2 = nbad(ev, p2, ctx, req, True)
            if n2 == 0: phi = p2; skips = 0
            else: skips += 1; LOG("    場の作り直しを見送る", n2)
        con = contacts(ev, phi, ctx, req); frozen = [z for z in frozen if z[0] > it]; held = np.vstack([z[1] for z in frozen]) if frozen else None
        if FIXC and "adj" in r:
            if PRED and PRED[0]["盛"] == 0 and PRED[0]["上げ"] > 1e-4:
                act = r["adj"]["J"] / PRED[0]["J"] - 1.0; KC[0] = float(np.clip(KC[0] * np.clip(act / PRED[0]["上げ"], 0.5, 3.0) ** 0.7, 0.5, 12.0)); LOG("    見積もりの直し", round(act, 4), PRED[0]["上げ"], round(KC[0], 2))
            if GROW and PRED and PRED[0]["盛"] and not still and PRED[0]["要る"] - PRED[0]["上げ"] > 0.005:
                act = 1.0 - r["adj"]["J"] / PRED[0]["J"]; want = PRED[0]["要る"] - PRED[0]["上げ"]; KA[0] = float(np.clip(KA[0] * np.clip(act / want, 0.25, 1.5), 0.05, 1.0)); LOG("    盛る見積もりの直し", round(act, 4), round(want, 4), round(KA[0], 3))
            PRED.clear()
        def move(c_):
            if ADJ != "both":
                p_, one_ = step(phi, ctx, r["pts"], r["util"] * aim, req, c_, con, cold, held)
                if ADJ == "0" or L >= 0.995: return p_, one_
                up_, _, note = swap(phi, ctx, r, L, aim, req, c_); LOG("    盛る", note); return tidy(np.maximum(p_, up_), ctx)
            p_, one_, note = swap(phi, ctx, r, L, aim, req, c_, con, held, (BETA + min(max(L - 1.0, 0.0), 0.10)) * c_ if L >= 0.97 else 0.0); LOG("    入れ替え", {k: v for k, v in note.items() if k not in ("J", "盛")}); PRED[:] = [note]; return p_, one_
        if ADJ == "both": calm = base if L >= 0.97 else 0.5 * base if "h" in OPT else 0.0
        nxt, one = move(calm)
        if not one: LOG("  削り 保持が切れた → 薄くする量を半分に"); base *= 0.5; calm *= 0.5; nxt, one = move(calm)
        if not one: break
        was = phi; phi, nt = repair(ev, nxt, ctx, req, prev=phi if nt == 0 else None); still = still + 1 if phi is was else 0
        while STUCK: frozen.append((it + 1 + HOLD_IT, STUCK.pop())); LOG("    直せない所を削る対象から外す", len(frozen[-1][1]), "点")
    return hist, aim


def pick(hist, strict):
    """次へ渡す形。strict(周 1 以降)では、目標を満たした中で一番軽い形を先に採る。k2 では、足りない形を軽いという理由で選び、同じ形を 2 回確かめていた。"""
    ok = [x for x in hist if x[1] >= 0.995 and x[3] == 0] if strict else []
    return min(ok, key=lambda x: x[0]) if ok else min((x for x in hist if x[1] >= 0.9), key=lambda x: (x[3] != 0, x[0] / min(1.0, x[1]) ** (1.5 if strict else 0.6)), default=None)


def boost(ev, ph, r, L, g, wid, ctx, req):
    """高応力の所だけ外へ動かす(割合 g)。幅の違反ができたら、その所だけ元へ戻す。戻しても消えなければ、向かい合う 2 点を外へ動かす。"""
    nx = ph
    if L < 1.0 and ADJ != "0":
        r2 = solve(ev, ph, (ev.fine[0],), 24, False, True)
        if r2["ok"]: BG[0] = min(8.0, 2.0 * BG[0]) if BG[1] is not None and abs(L - BG[1]) < 0.005 else 1.0; BG[1] = L; nx, _, note = swap(ph, ctx, r2, 1.0 - float(np.clip((1.0 - L) * BG[0], 0.008, 0.08)), 1.0, req, 0.0); LOG("    盛る", {k: v for k, v in note.items() if k not in ("J", "盛")}, "倍率", BG[0])
    elif L < 1.0: p2, _ = step(ph, ctx, r["pts"], np.maximum(r["util"] / 0.97, 0.9), req, 0.0); nx, _ = tidy(ph + g * (p2 - ph), ctx)
    if wid and nx is not ph and BG[0] < 2.0:      # 前の回で盛った分が戻しで全部消えたときは、戻さずに押し出す
        p3, n, _ = undo(ev, nx, ph, ctx, req, both=True)
        if n == 0: return p3
    return repair(ev, nx, ctx, req)[0]


def run_sdf_remodel(prob, *, case_name, src):
    t0 = time.perf_counter(); z = np.load(src); pj = str(src).endswith(".phi.npy"); raw = str(src).endswith(".npy") and not pj; rough = raw or "corec1" in str(src) or os.path.basename(str(src)).startswith(("cut", "beam")); ctx = context(prob); CTX[0] = ctx; ev = S.RealEval(case_name, ctx.grid); h0 = float(prob.prepared.space.grid.spacing); ev.fine, ev.coarse = tuple(sorted({math.ceil(h0 / .67 - 1e-9), math.ceil(h0 / .5 - 1e-9)})), max(2, math.ceil(h0 - 1e-9)); req = 2.0 * ctx.r_min; ctx.keep_free = case_name.startswith("hanger")
    if pj: _, em = nub.denub(z.astype(float), ctx); ctx = NS(**{**vars(ctx), "essential_mask": em}); CTX[0] = ctx; phi, one = tidy(z.astype(float), ctx); phi0 = phi; sv, sf_ = ev.mesh(phi)      # 仕上げた形の場(.phi.npy)から続ける。メッシュから作り直すと、ならしで太り、外した保持の粒も戻る(kb15 で 7,902 → 8,302)ので、場をそのまま使い、粒を外した保持の印も引き継ぐ
    elif raw: phi, one = tidy(field_of_psi(z, ctx), ctx); sv, sf_ = ev.mesh(phi)
    else: sv, sf_ = np.asarray(z["vertices"], float), np.asarray(z["faces"])
    vs, fs_ = ev.judge.finalized(case_name, sv, sf_); tri = vs[fs_]; v_src = float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0)
    if not raw and not pj: phi, one = tidy(field_of(vs, fs_, ctx), ctx)
    LOG("  元", "随伴", ADJ, round(v_src), "場の格子", round(ctx.h, 3), ctx.grid.shape, "つながる", one)
    ev.h0 = h0; rho = [0.95]; AL[0] = 15; best = None; tried = []; good = []; near = []; allh = []; laps = []; npush = [0, 0]; aim = 1.0; r = {"vol": v_src}; last = phi
    phi, nt = repair(ev, phi, ctx, req)

    def check(ph, tag, depth=0):
        """採点の 2 格子で確かめ、通れば best に入れる。戻り (結果, 比, 幅の合否)。"""
        nonlocal best, last
        r, both = confirm(ev, ph, rho)
        if not r["ok"]: LOG("  ", tag, r["reason"]); return None, 0.0, False
        L, wid = r.get("guess", lack(r)), wide_ok(r, ev, ph, ctx, req); last = ph; tried.append((L, ph)); wid and good.append((L, ph)); LOG("  " + tag, dict(al=AL[0], vol=round(r["vol"]), lack=round(L, 3), width=wid, sf={k: {a: round(q, 2) for a, q in x.items()} for k, x in r["sf"].items()}, rho=round(rho[0], 3), s=round(time.perf_counter() - t0)))
        if both and L >= 1.0 and wid and (best is None or r["vol"] < best[0]): best = (r["vol"], ph, r)
        if WALL and both and L >= 1.0 and not wid and WS[0] is not None: near.append((WA[0], r["vol"], ph))
        if WALL and both and L >= 1.0 and not wid and WS[0] is not None and len(WS[0].p) and depth < 3:      # (9) 製品の幅と強度は通り、壁厚法だけで落ちた: 薄い壁の両面を押し出して確かめ直す
            npush[0] += 1; ph2 = push(ph, ctx, req, WS[0], 0.05); LOG("  薄い壁を押し出す", len(WS[0].p), "点"); return check(ph2, tag + "・壁", depth + 1)
        if WALL and both and L >= 1.0 and not wid and WS[0] is None and (1 <= depth or tag.startswith("一様")) and depth < 3:      # (10) 押し出した形が製品の幅で落ちた(壁の形が変わって中軸の点が出た): その組も押し出す
            c = contacts(ev, ph, ctx, req)
            if c.bad.any(): npush[1] += 1; ph2 = push(ph, ctx, req, c, 0.05); LOG("  製品の幅の違反を押し出す", int(c.bad.sum()), "点"); return check(ph2, tag + "・幅", depth + 1)
        return r, L, wid

    if "o" in OPT:      # o: 仕上げた形の続きから削る。元の形を 2 つの格子で実際に解いて確かめ(比の見積もりで細かい方を飛ばさない)、幅が通れば best に入れる。仕上げ自身の目標(15° でも 2.0)にわずかに届かなくても前の仕上げが返した形なので、それより重い形も、傾きの目標を下げた形も返さない
        rho[0] = 1.0; r0, L0, w0 = check(phi, "元の形")
        if best is None and r0 is not None and w0: best = (r0["vol"], phi, r0)
    for lap in range(LAPS):
        cf = (ev.coarse,) if lap == 0 else (ev.fine[0],)
        if lap == 0 and "s" in OPT: hist, b = [], (0.0, 1.0, phi, nt); laps.append(0); LOG("  周0 を飛ばす")      # s: 採点の格子で直してある出発形(beamfit の fit2)は、粗い格子の周0 へ戻さない
        else: hist, aim = search(ev, phi, nt, ctx, req, cf, aim, LAP_STEPS[lap], t0, f"周{lap}", first=lap == 0, cal=lap == 0); allh += hist; laps.append(len(hist)); b = pick(hist, lap > 0)
        if b is None and lap == 0 and hist: b = max(hist, key=lambda x: x[1]); LOG("  比 0.9 以上の形が無いので、一番強い形から続ける", round(b[1], 3))      # (15)
        if b is None: break
        vol, L0, phi, nt = b
        if lap == 0:      # 次の周から採点の格子で見る。2 格子の比はここで測る
            q = [solve(ev, phi, (k,), 24, False) for k in ev.fine]
            if len(q) > 1 and all(x["ok"] for x in q) and min(ev.fine[0], q[0]["kmax"]) != min(ev.fine[-1], q[0]["kmax"]): rho[0] = float(np.clip(lack(q[1]) / max(lack(q[0]), 1e-6), 0.7, 1.1))
            elif len(q) < 2 or min(ev.fine[0], q[0].get("kmax", 99)) == min(ev.fine[-1], q[0].get("kmax", 99)): rho[0] = 1.0
            aim = max(1.0, 1.0 / rho[0]); LOG("  2 格子の比", round(rho[0], 3)); continue
        r, L, wid = check(phi, "確かめ")
        if r is None: break
        aim = float(np.clip(aim * L0 / max(L, 1e-6), 1.0, AIM_MAX))
        if best and abs(L - 1.0) < 0.012 and len(hist) < LAP_STEPS[lap] + 1: break      # 余りが小さく、削りも止まっていた
    for vol, l4, ph, n in sorted((x for x in POOL if x[3] == 0 and x[1] >= 1.0 and x[1] * rho[0] >= 0.98), key=lambda x: x[0])[:3]:
        if best and vol > 0.997 * best[0]: break
        if any(p is ph for _, p in tried): continue
        old = best; check(ph, "拾い直し")
        if best is not old: break
    cand = min(((x, p) for x, p in tried if x >= 0.9), key=lambda q: -q[0], default=None)
    late = best is None
    if best is None:      # 補強だけで合わせる
        ph = phi if cand is None else cand[1]
        stall = stop = False; nfat = 0
        for al in (a for a in (15, 10, 5, 0) if a <= AL[0]):
            AL[0] = al; Ls = []
            for rnd in range(8 if al == 15 else 4):
                r, L, wid = check(ph, "補強")
                if r is None or best: break
                if L >= 1.0 and not wid:      # (11') 強度は足りて幅だけが足りない: 傾きの目標は下げず、最後に見た形を少しずつ太らせて確かめ直す
                    nfat += 1
                    if nfat > 6: stop = True; break
                    ph, _ = tidy((last if nfat == 1 else ph) + 0.04 * nfat, ctx); LOG("  幅のために太らせる", nfat); continue
                Ls.append(L)
                if (not rough and r["vol"] >= 0.995 * v_src) or (len(Ls) > 2 and L < 0.97 and L - Ls[-3] < 0.03): break
                ph = boost(ev, ph, r, L, 1.0 if len(Ls) > 1 and L - Ls[-2] < 0.004 else float(np.clip((1.0 - L) / 0.03, 0.4, 1.0)), wid, ctx, req)
            if best or r is None or stop: break
            ph = max(tried, key=lambda x: x[0])[1]
    if best is None and good and EVEN_ROUNDS:      # (5) 一様に太らせる。曲げの部材は安全率が太さのおよそ 3 乗で効くとみて、足りない分から厚みを決め、EVEN_GAIN 倍だけ多めに盛る
        AL[0] = 0; rho[0] = 1.0; ph = max(good, key=lambda x: x[0])[1]; r, L, wid = check(ph, "一様の前")      # 幅で落ちていない形から始める(比は傾きの違う確かめが混ざるので、0° で測り直す)
        dp = Lp = None
        for k in range(EVEN_ROUNDS):
            if r is None or best or L >= 1.0: break
            if dp is None: d = EVEN_GAIN * ctx.r_min * ((1.0 / max(L, 0.5)) ** (1 / 3) - 1.0) + 0.01
            else: d = 1.2 * (1.0 - L) * dp / (L - Lp) + 0.005 if L > Lp + 1e-4 else 2.0 * dp      # 2 回目からは、直前の 1 回の伸びから要る量を決める(kb11 のレベルセットでは、3 乗の見積もりの約 1/3 しか伸びなかった)
            d = min(d, 1.0); ph, _ = tidy(ph + d, ctx); LOG("  一様に太らせる", round(d, 3), "mm"); Lp, dp = L, d
            r, L, wid = check(ph, "一様")
    seed = None
    if "e" in OPT and best is not None:
        old = best; seed, em = nub.denub(best[1], ctx); ctx = NS(**{**vars(ctx), "essential_mask": em}); CTX[0] = ctx; seed, nb, nt_ = undo(ev, seed, best[1], ctx, req, both=True); seed, n3 = repair(ev, seed, ctx, req); LOG("  粒を外したときの細い所", len(nt_), "→", nb, "→", n3); check(seed, "粒を外す")
        if best is not old: seed = None
    if "f" in OPT and best is not None:
        a_ = float(np.clip(1.0 / rho[0], 1.0, AIM_MAX))
        for k in range(3):
            if k == 0 and seed is None and not late and lack(best[2]) < 1.015: break
            v0 = best[0]; hist, _ = search(ev, best[1] if seed is None else seed, 0, ctx, req, (ev.fine[0],), a_, 8, t0, f"直{k}"); allh += hist; laps.append(len(hist)); b = pick(hist, True)
            if b is None: break
            old = best; r, L, wid = check(b[2], "削り直し"); seed = None if best is not old else seed
            if r is not None and L < 1.0: a_ = float(np.clip(a_ * 1.005 / max(L, 0.9), 1.0, AIM_MAX))
            elif best[0] > 0.995 * v0: break
    if best and not rough and best[0] >= 0.995 * v_src:
        keep = best; best = None; rho[0] = 1.0; r0, L0, w0 = check(phi0 if pj else tidy(field_of(vs, fs_, ctx), ctx)[0], "元の形")
        best = None if r0 is not None and L0 >= 1.0 and w0 else keep
    if best and "--out" in sys.argv: np.save(str(sys.argv[sys.argv.index("--out") + 1]).replace(".npz", ".phi.npy"), best[1].astype(np.float32))
    if best: v, f = ev.mesh(best[1]); vol, mode = best[0], "shaved"
    elif rough and near: _, vol, ph = min(near, key=lambda x: (x[0], x[1])); v, f = ev.mesh(ph); mode = "unfinished"      # (10) 製品の幅と強度は通り、壁厚法の細い面積が一番小さい形
    elif rough and tried: v, f = ev.mesh(last); vol, mode = (r or {}).get("vol", v_src), "unfinished"      # 確かめを通らなかった。不合格のまま採点へ出す
    else: v, f, vol, mode = sv, sf_, v_src, "source"
    LOG("  仕上げ", mode, round(v_src), "→", round(vol), f"{time.perf_counter() - t0:.0f}s")
    ch = NS(step=len(allh), est_nominal_sf=None, est_robust_sf=None, fem_volume_mm3=vol); return dict(verts_world=v, faces=f, fem_solves=ev.n_eval, selection_mode=mode, chosen=ch, extra=dict(adj=ADJ, src=str(src), src_vol=v_src, vol=vol, hist=[(round(a), round(b, 3)) for a, b, *_ in allh], laps=laps, push=npush, al=AL[0], aim=round(aim, 3), seconds=round(time.perf_counter() - t0, 1)), trajectory_summary=[])


if os.environ.get("SHAVE_FAST", "1") != "0": fastlib.install(sys.modules[__name__])      # 答えは同じで速い版(fastlib.py)に差し替える
