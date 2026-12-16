"""合否の線。測る前に書いた(このファイルのコミットが、測定結果のコミットより前にある)。変えたら下の CHANGES に書く。

題材は models/ にある最適化の条件つき5つ: topopt_idle_dilution_small(dilution120/300)、topopt_idle_path_small(path600/3000)、
hanger_bar_attachment_200n(hanger90)、hanger_bar_attachment、hanger_test。ほかの untitled-* は条件を持たない。

1. 域の当たり外れ(題材 x 規則)。設計空間 D = derive と同じ「余白つき凸包 - 保持ボディ」の格子セル(探索と同じ要素サイズ)。
   残る体積 R = 正解域 & D のうち規則の域に入らない体積(置けなくすべきなのに残る)。合格 R <= R_MAX_MM3
       (docs 9.1 が path 600N の壁の 69 mm3 を「ほぼ無害」と扱っていた量)。
   消す体積 O = 規則の域 & D のうち正解域に入らない体積(置けるはずなのに消す)。合格 O <= O_MAX_RATIO * D の体積。
   正解域: 小型4条件は LAB/ref/keepout.py の A(ボルト穴・座面・壁)。荷重面の前(L)は別に数える。
   hanger 系はモデルが持つ除外ソリッド(穴 r2.6 x3、穴の延長 r4.35 x3、壁、荷重の相手の棒)。
   座面の半径は親が決めた値で、物理的な唯一の正解ではない。
2. 問題の無い題材で変わらない: 手で除外を置いた hanger 系に自動の域を足しても、D の要素数の変化が <= SAME_MAX_RATIO。
3. 端から端まで(dilution120 / dilution300 / path600): 自動除外で探索を回して score2 で採点。
   手置き(ref/baseline_keepout の A)と比べて、体積 +-E2E_VOLUME_RATIO 以内・安全率(0.667 と 0.5 mm の両方)2.0 以上・
   探索時間 +-E2E_TIME_RATIO 以内・理由に keepout なし。最小幅は手置きの A 自身が落ちる(thin)ので比べるだけで合否に使わない。
4. path3000: 全材料(設計空間いっぱい)を score2 で採点し、安全率 2.0 以上なら「作れる」とみなす。
5. 警告案: 除外なしの完成形(ref/baseline/*.npz)で、警告の体積が実際に域に入る体積と WARN_TOL_MM3 以内で一致。
   除外つきの完成形(ref/baseline_keepout/A_*.npz)と手置きの hanger で、警告 <= WARN_FALSE_MM3(偽陽性なし)。

CHANGES(結果を見てから線や定義を変えたらここに足す):
- 2026-12-16 時間の比較は、手置き(tier A)を製品の経路で回し直した壁時計(HA_*)と、評価回数(探索の経路が同じなら一致する)で見る。
  ref の A_* は別の時刻に測った値で、同じ計算(path600 の tier A 相当、155 評価)の壁時計が 48.4 / 68.8 / 95.8 秒と
  走らせた時刻で 2 倍近く振れた(他の担当の仕事が同時に走る)ため。線(±25%)そのものは変えない。
"""

R_MAX_MM3 = 70.0
O_MAX_RATIO = 0.03
SAME_MAX_RATIO = 0.005
E2E_VOLUME_RATIO = 0.05
E2E_TIME_RATIO = 0.25
WARN_TOL_MM3 = 5.0
WARN_FALSE_MM3 = 2.0
