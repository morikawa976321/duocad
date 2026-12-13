# 形状最適化の再設計提案：芯骨格付き連続SDF＋双方向H8I9多方向荷重リモデリング

**位置づけ**：[TOPOPT_CONVERGENCE.md](TOPOPT_CONVERGENCE.md) 9節で凍結した現行の二値ボクセル削除方式に対し、対症療法的な個別パッチの連鎖を構造的に解消し、「体積あたりの強さ（耐破損性・オフアクシス強度）」をシンプルかつ堅牢に高める代替方式の設計仕様とプロトタイプ実測記録。**製品コード（`duocad/`）はまだ変更していない**（検証試作と実験ハーネスは [topopt_checks/sdf_remodel/](../topopt_checks/sdf_remodel/) に配置）。

---

## 1. 過去の凍結原因の整理

第1幕（連続密度 SIMP＋外側体積二分探索、〜2026-09-16 廃止）と第2幕（二値 `0/1` ボクセル削除探索 `peel`、〜2026-10-13 凍結）の全記録（[TOPOPT.md](TOPOPT.md)・[TOPOPT_CONVERGENCE.md](TOPOPT_CONVERGENCE.md)・[TOPOPT_PEAK_GATE.md](TOPOPT_PEAK_GATE.md)・[TOPOPT_MIN_WIDTH.md](TOPOPT_MIN_WIDTH.md)・[TOPOPT_TARGET_FACTOR.md](TOPOPT_TARGET_FACTOR.md)・[TOPOPT_IDLE_MATERIAL.md](TOPOPT_IDLE_MATERIAL.md)・[TOPOPT_STRESS_GATE_DILUTION.md](TOPOPT_STRESS_GATE_DILUTION.md)・[TOPOPT_STOPPING.md](TOPOPT_STOPPING.md)・[TOPOPT_RANKING.md](TOPOPT_RANKING.md)・[10_SYNTHESIS.md](topopt_idle_validation/10_SYNTHESIS.md)）から、問題が連鎖した根本原因は次の3点に集約される。

1. **形状表現が生の `0/1` 離散ボクセルであったこと**
2. **粗格子の標準8節点要素（H8）が薄肉曲げ応力を最大96%見落とす物理モデルであったこと**
3. **単一荷重ベクトル × 不可逆な貪欲削除（`peel`）× 硬い合否の崖で探索していたこと**

```mermaid
flowchart TD
    R1["根本原因①: 形状表現が『生の 0/1 離散ボクセル』"]
    R2["根本原因②: 粗格子 標準H8要素中心応力 (薄肉曲げを56〜96%見落とす)"]
    R3["根本原因③: 単一荷重 × 不可逆な貪欲削除 (peel) × 硬い合否の崖"]

    R1 --> L1["階段入隅の偽応力発散 → 99.5%点希釈 → Q_V → V=1セル張り付き → 毒(poison)・傷(scar)・終端再検査"]
    R1 --> L3["最小幅 R(m)立方詰まり → S(m)芯連結 → 輪の中のくびれ → NeckJudge(2m窓) → 細い継ぎ目規制で探索デッドロック(+108%〜+206%肥大・10,312秒)"]
    R1 --> L4["探索形(ボクセル)と納品形(1x1管埋め+MC+Taubin30回+Boolean)の乖離 → 細格子final_check割れ → 64手backtrack(+48%体積増加)"]

    R2 --> L2["一律 2.4倍の過剰安全率係数 (SEARCH_TARGET_FACTOR=2.4) → 太い部材・軸力部材が最大1.74倍過剰設計"]

    R3 --> L5["序盤20%削除で斜材を一度切ると復元不能 / 原点0.5セル移動で体積 -50.8%〜+48% 変動"]
    R3 --> L6["1方向の荷重ベクトルだけに過適合した薄い板・細い虫形状 → 荷重が15°傾くと安全率 0.89 (破損)"]
```

---

## 2. 候補パラダイムの比較実験（1D骨組み＋カプセルSDFの棄却）

文献調査と設計検討に基づき、性質の異なる2つの候補を同一の公式審判ハーネス（[bench_common.py](../topopt_checks/sdf_remodel/bench_common.py)：[finalize.py](../duocad/topopt/finalize.py) + [final_check.py](../duocad/topopt/final_check.py) + 15°斜め荷重耐性検査）で比較した。

- **候補A（棄却）：明示的3Dスペースフレーム（Timoshenko梁FSD）＋ カプセル `smin` SDF**（[proto_frame_sdf.py](../topopt_checks/sdf_remodel/proto_frame_sdf.py)）
  - **棄却理由1（保持ボディ接合部の応力乖離）**：1Dの梁節点は3D保持ソリッドとの接合面の局所応力集中を表現できず、`dilution 120N` で体積 `28,090 mm³` を使いながら公式細格子安全率が `1.32` にとどまった（候補Bは `18,514 mm³` で `2.73`）。
  - **棄却理由2（交差カプセル間の閉空洞）**：複数の太いカプセルが斜めに交差すると内部に閉じた空洞（`cavities=1`）が生じ、`dilution 300N` で [finalize.py](../duocad/topopt/finalize.py#L118-L137) の単一ソリッド・空洞禁止条件に不合格となった。
- **候補B（採用）：芯骨格付き連続SDF ＋ 双方向 `H8I9` 多方向荷重リモデリング**（[proto_sdf_remodel.py](../topopt_checks/sdf_remodel/proto_sdf_remodel.py) + [h8i9_fem.py](../topopt_checks/sdf_remodel/h8i9_fem.py)）
  - 3D連続体（二値 `active_mask`）のまま粗格子で解くため保持ボディ付け根の3D応力流れを正確に捉え、かつ形状表現だけを「連結が保証された芯（Core）からの連続ユークリッド距離場（SDF）」に持ち上げる方式。

---

## 3. 提案アーキテクチャの4つの柱

既存の設計空間導出（[design_space.py](../duocad/topopt/design_space.py)）・面アンカー（[anchor.py](../duocad/topopt/anchor.py)）・最終集合演算（[finalize.py](../duocad/topopt/finalize.py)）をそのまま活かし、探索とメッシュ生成（旧2,500行超）を約350行の決定論的パイプラインに置き換える。

```mermaid
flowchart LR
    A["入力: DesignSpace + AnchorTable (既存資産)"]
    B["柱1: H8I9 非適合モード六面体 + 露出6面 top_area(4mm²) 応力評価"]
    C["柱2: 3基底線形重ね合わせ 360°円錐摂動荷重包絡"]
    D["柱3: 空隙ハロー応力拡散つき 双方向FSDポテンシャル ψ(x) 更新 (固定約22ステップ)"]
    E["柱4: Steiner連結芯 + Taubin骨格フェアリング + 連続SDF smaxフィレット + level=0 MC"]
    F["出力: finalize (manifold3d) → 単一水密メッシュボディ"]

    A --> B --> C --> D --> E
    E -- "毎ステップ連続SDFから整合fem_maskを投影 (成長・縮小とも可逆)" --> B
    E -- "最良ステップ1回だけメッシュ抽出 (backtrack・thin_voids 不要)" --> F
```

### 柱1：Wilson-Taylor 非適合モード六面体要素（`H8I9`）＋ 6面中心 `top_area` 評価
各要素内部に二次バブル関数 $1-\xi^2,\;1-\eta^2,\;1-\zeta^2$（計9内部自由度）を追加し、単位要素レベルで静的縮約する（[h8i9_fem.py](../topopt_checks/sdf_remodel/h8i9_fem.py)）。全体自由度数・疎行列の非ゼロ構造・ソルバ時間は標準H8と同一であり、剛体零固有値6個・正定値性を厳密に保持する。

片持ち梁曲げ試験（$L:H:B = 16:1:2$、理論解との比）の実測：

| 厚み方向の要素層数 $n$ | 標準H8 たわみ / 理論値 | **`H8I9` たわみ / 理論値** | 標準H8 中心応力 / 表面理論値 | **`H8I9` 6面応力 / 表面理論値** |
| :---: | :---: | :---: | :---: | :---: |
| **$n = 1$ 層** | `0.6456` | **`0.9918`** | `0.0385` | **`1.0008`** |
| **$n = 2$ 層** | `0.8731` | **`0.9912`** | `0.4428` | **`1.0005`** |
| **$n = 3$ 層** | `0.9359` | **`0.9926`** | `0.6302` | **`1.0003`** |
| **$n = 4$ 層** | `0.9604` | **`0.9933`** | `0.7263` | **`1.0002`** |

さらに粗格子でも [final_check.py](../duocad/topopt/final_check.py#L157-L163) と同じ物理物差し（部材域露出面の面積上位 `4.0 mm²` × `coarse_penalty(h)`）で安全率を評価することで、`SEARCH_TARGET_FACTOR = 2.4` が不要になり、探索中の推定安全率と最終細格子検査の安全率が整合する。

### 柱2：3基底線形重ね合わせによる 360° 円錐摂動荷重包絡
公称荷重ベクトル $\mathbf{F}_0$ と、それに直交する同大きさの2基底 $\mathbf{F}_{e_1}, \mathbf{F}_{e_2}$ の3本の右辺ベクトルを1回の行列分解（または3回のCG）で解き、全方位8方位に横方向摂動 $\epsilon = 0.15$（約 $8.5^\circ$）が加わった包絡応力 $\sigma_{\text{env}} = \max_k \sigma_{\text{vM}}(\boldsymbol{\sigma}_0 + \epsilon(\cos\phi_k\boldsymbol{\sigma}_{e_1} + \sin\phi_k\boldsymbol{\sigma}_{e_2}))$ を追加FEMコストゼロで評価する。面外曲げやねじりに弱い2次元板状形状が淘汰され、立体的なリブ・トラス断面が形成される。

### 柱3：空隙ハロー応力拡散つき 双方向FSDポテンシャル更新
設計空間上の連続ポテンシャル $\psi(\mathbf{x}) > 0$ を、材料表面の高応力域（保持付け根など）から隣接する空隙セルへユークリッド距離変換（EDT）で減衰拡散した刺激場により更新する。これにより過負荷な付け根の外側空隙で $\psi$ が上昇し、滑らかなルートフィレットが成長する。適応体積コントローラで目標安全率周辺を約22ステップ探索し、全材料でも目標安全率に届かない過荷重入力では比強度最大のパレート膝形状をフォールバック候補として保持できる。

### 柱4：構成的（Constructive）芯骨格付き連続SDFによる幾何生成
1. **Steiner 骨格木**：26近傍ユークリッド距離重み付きグラフ上で全ターミナル群（保持・拘束・荷重）を高 $\psi$ 尾根に沿って結ぶ Steiner 木を抽出し、大域連結を保証する。
2. **$O(N)$ ピンチ解消**：EDT 最近傍芯添字マップの隣接ジャンプ（$>2.35$ セル）から近接先端対を検出し、`safe_core` 内なら直結ブリッジ、除外障害物越しなら非骨格側を退避させる。
3. **Taubin 骨格グラフフェアリング ＋ 連続SDFフィレット合成**：26連結の芯点群に障害物クリアランス付き Taubin 平滑化＋辺細分を施し、`cKDTree` で正確なユークリッド距離場を構築する。保持ボディ SDF と多項式スムーズユニオン（`smax_poly`）で融合し、`binary_fill_holes` で閉空洞を除去したうえで `phi = 0.0` から直接 Marching Cubes（Taubin 3回）で抽出する。`1x1` 閉管（`thin_voids`）は構造上発生しない。

---

## 4. プロトタイプ実測結果（統一審判による比較）

生データ：[baseline_small.json](../topopt_checks/sdf_remodel/results/baseline_small.json)、[proto_sdf_small.json](../topopt_checks/sdf_remodel/results/proto_sdf_small.json)、[origin_shift_stability.json](../topopt_checks/sdf_remodel/results/origin_shift_stability.json)。

### 4.1 小型標準4条件（目標安全率 `2.0`）

| 題材・条件 | 方式 | FEM回数 | 時間 | `backtrack` | 最終体積 ($\text{mm}^3$) | 公式細格子 安全率 (公称) | **15°斜め荷重 最悪安全率** | **堅牢比強度** ($\text{SF}_{15^\circ}/\text{cm}^3$) | くびれ疑い / 欠陥 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **dilution 120N**<br>($h=2.0, w=4.0$) | 現行凍結版 | 515 | 204.7 s | なし | 12,921 | 2.75 | **`1.006`** | 0.0778 | 0 / 0 |
| 同上 | **提案 Core-SDF** | **22** | **26.6 s** (**7.7x**) | **0回** | 18,514 | 2.73 | **`1.880`** (**+86.9%**) | **`0.1016`** (**+30.5%**) | **0 / 0** |
| **dilution 300N**<br>($h=2.0, w=4.0$) | 現行凍結版 | 756 | 554.6 s | 110手 (`+48.3%`) | 26,136 | 4.80 | 2.328 | 0.0891 | 0 / 0 |
| 同上 | **提案 Core-SDF** | **22** | **29.7 s** (**18.7x**) | **0回** | **22,498** (**-13.9%**) | 3.12 | 2.260 | **`0.1004`** (**+12.8%**) | **0 / 0** |
| **path 600N**<br>($h=2.0, w=6.0$) | 現行凍結版 | 82 | 59.6 s | なし | 10,923 | 3.06 | **`0.893`** (破損) | 0.0817 | 0 / 0 |
| 同上 | **提案 Core-SDF** | **22** | **18.1 s** (**3.3x**) | **0回** | 12,110 | 3.27 | **`1.852`** (**2.07x**) | **`0.1530`** (**+87.2%**) | **0 / 0** |
| **path 3000N**<br>($h=2.0, w=6.0$) | 現行凍結版 | 1,000 (予算切れ) | 738.2 s | 15手 | 60,639 | 10.47 | 4.652 | 0.0767 | 0 / 0 |
| 同上 | **提案 Core-SDF** | **22** | **27.8 s** (**26.6x**) | **0回** | **32,672** (**-46.1%**) | 4.13 | 2.595 | **`0.0794`** (**+3.5%**) | **0 / 0** |

### 4.2 格子原点 `0.5h` 半セル移動に対する安定性
- 現行の二値削除探索では半セルの原点移動で体積が `-50.8%`〜`+48%` 変動していた（[10_SYNTHESIS.md](topopt_idle_validation/10_SYNTHESIS.md#L20)）。
- 提案法では `path 3000N` で `-3.88%`（細格子SF `4.13 → 3.91`、15°斜めSF `2.60 → 2.45`）、`dilution 300N` で `+7.25%` に収まり、トポロジーも安定していた。

### 4.3 実機複雑CADモデル（`hanger_bar_attachment` 90N・`h=3.97mm`・`w=11.9mm`）
保持4体・除外8体（取付穴・工具通り道・壁面・荷重輪）を持つ `models/hanger_bar_attachment_200n.json`（[TOPOPT_CONVERGENCE.md](TOPOPT_CONVERGENCE.md#L127) の1本目と同条件）において、`91.7秒`（22 FEM解）で `finalize` の全幾何検査に一発合格し、体積 `105,922 mm³`（現行製品版 `138,447 mm³` 比 `-23.5%`、`THIN_JOINT_MARGIN=2` 版 `179,104 mm³` 比 `-40.9%`、推定公称SF `3.14`・摂動包絡SF `3.04`）のメッシュを生成した。

| 提案 Core-SDF: `hanger 90N` | 提案 Core-SDF: `path 3000N` | 現行凍結版: `path 3000N` |
| :---: | :---: | :---: |
| ![hanger 90N](topopt_sdf_remodel/figures/render_sdf_hanger_90N_h3.97_w11.9.png) | ![sdf path 3000N](topopt_sdf_remodel/figures/render_sdf_path_3000N.png) | ![base path 3000N](topopt_sdf_remodel/figures/render_base_path_3000N.png) |
| **提案 Core-SDF: `dilution 300N`** | **現行凍結版: `dilution 300N`** | **現行凍結版: `path 600N` (15°傾きでSF 0.893)** |
| ![sdf dilution 300N](topopt_sdf_remodel/figures/render_sdf_dilution_300N.png) | ![base dilution 300N](topopt_sdf_remodel/figures/render_base_dilution_300N.png) | ![base path 600N](topopt_sdf_remodel/figures/render_base_path_600N.png) |

---

## 5. `duocad` 本体への統合時のコード整理見込み

| モジュール | 現行規模 | 統合後の扱い |
| :--- | :---: | :--- |
| `design_space.py` / `voxelize.py` / `anchor.py` | 2,740行 | そのまま維持 |
| `finalize.py` / `final_check.py` | 641行 | そのまま維持 |
| `fem.py` / `stress.py` | 1,181行 | `h8i9_operators()` 追加（約60行）、`SEARCH_TARGET_FACTOR` を `1.0` へ |
| `binary_search.py` | 1,433行 | 廃止（`sdf_remodel.py` 約300行へ置換） |
| `min_width.py` / `neck.py` / `thin_voids.py` | 557行 | 廃止（連続SDF構成と `binary_fill_holes` で代替） |
| `complete.py` | 374行 | 約80行へ簡素化（64画面 `backtrack` 撤去） |

---

## 6. 本実装前に残る確認事項

1. **保持ソリッド境界のサブボクセル整合**：薄い枠状の保持ソリッドでは粗格子 `keep_cells` と実CAD面の半セルずれが細格子安全率に影響しうるため、本番組み込み時は `phi_keep` を保持CAD三角形からの距離場で直接初期化する。
2. **斜め荷重摂動の既定値**：全方位摂動率（`lateral_eps = 0.15`）を内部固定値とするかオプション公開とするか。
3. **過荷重入力の扱い**：全材料でも目標安全率に届かない場合にエラー終了とするか、比強度最大のパレート膝形状を警告付きで出力するか。

---

## 7. 追試（2026-12-13）：4節の値はコミットされた試作コードで再現しない

4.1 の提案方式を、同じ条件（[test_proto_sdf.py](../topopt_checks/sdf_remodel/test_proto_sdf.py) の4ケース）でコミット済みのコードのまま回し直した。現行凍結版は別に回し直し、4条件とも [baseline_small.json](../topopt_checks/sdf_remodel/results/baseline_small.json) と同じ体積・安全率になった（現行の値は再現する）。

| 条件 | 体積 mm³（4.1 → 追試） | 公称安全率 | 15°最悪安全率 |
| :--- | :---: | :---: | :---: |
| dilution 120N | 18,514 → 13,002 | 2.73 → 2.56 | 1.88 → 1.26 |
| dilution 300N | 22,498 → 17,987 | 3.12 → 2.92 | 2.26 → 1.62 |
| path 600N | 12,110 → 10,186 | 3.27 → 3.07 | 1.85 → 2.01 |
| path 3000N | 32,672 → 23,397 | 4.13 → 3.37 | 2.60 → 1.92 |

- 現行凍結版の完成形を `final_width.measure` で測ると、中軸上の最小の太さは `dilution 120N` 1.4 mm・`dilution 300N` 3.1 mm（要求 4 mm）、`path 600N` 2.5 mm・`path 3000N` 18.9 mm（要求 6 mm）。要求を下回る3条件が本当に細い部材か、鋭い稜を拾っただけかは未確認。
- `dilution 120N` を2回回すと同じ値になる（実行ごとの揺れではない）。
- `results/*.json` の更新時刻（2026-12-12 14:06〜18:37）より後（18:58）に `proto_sdf_remodel.py` が変更されている。4節は古い版の値と推定する（旧版は git に無く、確定できない）。
- 追試の値で現行凍結版と比べると、`dilution 120N` は体積がほぼ同じ（+0.6%）で15°安全率 1.01 → 1.26、`dilution 300N` は体積 -31% で 15°安全率は現行より低い（2.33 → 1.62）。
- 原点半セル移動（追試）：`dilution 300N` は体積 +11.4%・公称 2.92 → 3.18、`path 3000N` は体積 +1.3%・公称 3.37 → 2.93。4.2 の元データ（[origin_shift_stability.json](../topopt_checks/sdf_remodel/results/origin_shift_stability.json)）では `dilution 300N` の公称安全率が 3.12 → 1.57 と目標を割っている。
- 3節に無いが、試作は `safety_margin=1.15` を持ち、内部では目標安全率の 1.15 倍を狙う。
- 4.3 の `hanger 90N` は再現する：体積 106,061 mm³（4.3 比 +0.1%）で全幾何検査を通り、`final_check` の公称安全率は 3.28（4.3 の 3.14 は探索内の推定値）、15°最悪は 1.85。`final_check` は他の実行と並べて 645 秒。生データ `results/hanger_comparison.json` はコミットされていない。

### 7.1 柱1の表は、標準 H8 と `H8I9` で応力を測る位置が違う

柱1の表は標準 H8 が要素中心、`H8I9` が面中心の値。厚み1層では要素中心が曲げの中立面に当たり、理論値がゼロになるので、`0.0385` は要素の誤差を表さない（`H8I9` も中心では 0.038）。同じ梁で位置をそろえて測ると次のとおり（上面の面中心 / 表面理論値、ν=0.3）。

| 層数 | 標準 H8 上面 | `H8I9` 上面 | 要素中心の理論値 | 標準 H8 中心 | `H8I9` 中心 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 0.602 | 1.001 | 0 | 0.038 | 0.038 |
| 2 | 0.839 | 1.001 | 0.500 | 0.443 | 0.501 |
| 3 | 0.911 | 1.000 | 0.667 | 0.630 | 0.667 |
| 4 | 0.942 | 1.000 | 0.750 | 0.726 | 0.750 |

- 要素そのものの差は、1層で応力 0.60 対 1.00、たわみ 0.65 対 0.99。`H8I9` が良いことは変わらない。
- 冒頭の図の「薄肉曲げを56〜96%見落とす」は、大部分が測る位置（要素中心）の影響。面中心で測れば標準 H8 の見落としは1層で40%、4層で6%。
- 現行の `final_check` と表面ピーク判定は面中心で測る。探索の安全率（`stress.evaluate`）は要素中心。

---

## 8. ボクセルを使わない方式の調査（2026-12-13、未試作）

「形の表し方」と「応力の解析格子」は別に選べる。3節の方式が変えるのは前者だけで、解析はボクセルのまま。

| 方式 | 設計変数 | 評価 |
| :--- | :--- | :--- |
| 表面節点を動かす形状最適化（生物成長法、Mattheck） | 四面体メッシュの表面節点 | 仕上げ段の第一候補。穴・枝は新しく作れないので、つながりは前段で決める |
| 適合メッシュのレベルセット法（Mmg） | 境界のレベルセット | トポロジーも変えられるが、毎回の再メッシュと多数の反復が要る |
| 部品配置（MMC / geometry projection） | 棒・板の位置と寸法 | 多くは解析が固定格子のまま |
| グランドストラクチャ（LP） | 候補部材の断面 | `scipy.optimize.linprog` で組める。接合部と曲げは表せないので、骨格の決定にだけ使う（2節の案Aの失敗を避ける） |
| CAD 寸法の最適化 | リブ厚・穴径など | 結果が編集できる CAD になる。形は新しく生まれない |

- 解析を変える利点: ボクセルの階段形は細分で表面の最大応力が上がり続ける（[TOPOPT_STRESS_GATE_DILUTION.md](TOPOPT_STRESS_GATE_DILUTION.md) 10-1）。CAD の鋭い入隅の特異性は、適合メッシュでも残る。
- 要素は10節点四面体が要る（4節点は曲げでロッキングする）。
- `.venv`（Python 3.14.4）に四面体メッシャは未導入。PyPI には対応 wheel がある: `pytetwild` 0.4.2（MPL 2.0）、`gmsh` 4.15.2（GPLv2+。MIT の本リポジトリには載せにくい）、`pyamg` 5.4.1（MIT）。
- 最初の確認候補: 小型条件の完成形を四面体化し、細分で表面の最大応力が収束するかを見る。
