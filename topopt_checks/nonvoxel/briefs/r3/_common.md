# 3回目の共通の決まり(全担当)

## 全体の目的
duocad(CAD アプリ)の形状最適化で、ボクセル・非ボクセルを問わず、まだ確かめる価値の残っている方法と疑問を全部つぶす。
今の方式は「2 mm 格子で材料セルを順に削る」(`duocad/topopt/binary_search.py` の peel。凍結中)。これまでの試作と結果は
`docs/TOPOPT_SDF_REMODEL.md` の 7〜9 節にある。**自分に関係する節だけ読む。**

担当は9つ: widthshift(細さの測定と格子ずらし) / keepout(置けない所の自動判定) / tilt(荷重の傾き) / surfstress(探索の応力を表面で測る) /
coresdf(芯骨格 SDF 方式の採点し直し) / cutcell(切断セル解析) / relight(1回目の単発方式の再挑戦) / lshybrid(レベルセットの多点出発と組み合わせ) /
tetloop(四面体解析を反復の中へ)。ほかに文献の調査役が1人いる。

## 場所
- `LAB` = <lab>。あなたの clone は `LAB/lanes/<担当名>/`(duocad の develop の複製。`.venv` に pypardiso と pyamg も入っている)。
- 採点: `LAB/ref/score2.py <case> <形.npz> --json <出力.json>`(置けない所・0.667 mm と 0.5 mm の格子の安全率・最小幅を見る。**書き換えない**)。
  case は dilution120 / dilution300 / path600 / path3000 / hanger90。1件 30秒〜2分、hanger90 は数分〜25分でメモリも使う。
  `spacing_mm` が 0.667 / 0.5 からずれていたら、空きメモリ不足で格子が粗くなっている。その値は使わず測り直す。
- 今の方式を「置けない所の除外つき」で回した形: `LAB/ref/baseline_keepout/A_<case>.npz` と `.json`。作り直すコードは `LAB/ref/keepout.py`
  (`baseline` は ref/ に書くので、そのまま走らせず自分の clone に写して出力先を変える)。
- 1・2回目の担当のコードと形: `LAB/lanes/{levelset,neural,designer,groundstructure,surface,components,cadparam,tetdensity,bodyfit}/`。読むだけ。
- 比べる相手(今の方式、除外つき。体積 mm³ / 安全率 / 15°傾きの最悪 / 最小幅(要求) / 探索の秒(1本ずつ・3コア)):
  dilution120 15,091 / 2.13 / 1.28 / 2.28(4) / 165、dilution300 19,524 / 2.21 / 1.48 / 2.10(4) / 583、
  path600 10,403 / 3.07 / 0.95 / 4.22(6) / 48、path3000 は解なし、hanger90 142,418 / 2.78 / — / 2.84(11.9)。
  今の方式の形は最小幅で score2 に落ちる。ほかが通れば参考として扱う。

## 重い計算は必ず job.py を通す
この PC は人とほかの担当も使っている。メモリの空きは全員で 9 GB しかない。数秒で終わらない Python は直接走らせず、順番待ちに入れる。

    cd LAB/lanes/<担当名>
    .venv/Scripts/python.exe LAB/job.py start <担当名>-<中身> --mem 1.5 --threads 2 -- .venv/Scripts/python.exe <script> <引数>
    .venv/Scripts/python.exe LAB/job.py wait <担当名>-<中身>      # 最長 540 秒待つ。終了コード 3 なら、もう一度 wait する

(LAB は絶対パスに置き換える。)`--mem` は実測の最大に合わせて申告する(最初に小さく測る)。同時に出すのは1担当2本まで。
Bash の timeout は 600000 にする。**待つものが残っているうちに作業を終えない**(wait を繰り返す。終えると続きをやる人がいない)。

## 進め方
- 測る前に、比べる指標と合否の線を REPORT に書く。結果を見てから変えたら、変えたことを書く。
- 早い段階で REPORT を書き始め、進むたびに更新して、自分の clone の中でコミットする。
- 数字には、それを出した JSON かスクリプトの名前を添える。**測っていないことを測ったように書かない。** 推定は推定と書く。
- 最初に思いついた方法が駄目でも、理由を調べて2〜3通りは手を変える。「作り込み不足で負けた」のか「方式の限界」なのかを分けて書く。
- 採点の癖を突いて数字を良くしない。見つけたら報告する。
- 1条件だけの結果で一般化しない。4つの小型条件で確かめ、効くものだけ hanger90 に進む。
- ログや大きなファイルの全文を読まない。

## 守ること
- 書き込んでよいのは、自分の clone、`LAB/shared/r3_<担当名>.md`、`LAB/jobs/`(job.py 経由)だけ。<mf>/duocad、
  <mf>/duocad-stable、<mf>/context-engine、LAB/ref、ほかの担当の clone には書かない。
- <mf>/key.txt と API キーの環境変数を読まない・表示しない。
- git push しない。サーバを立てない。ポート 8765 / 8766 / 8775 / 8776 に繋がない。
- 止めてよいのは自分の仕事だけ(`job.py kill <自分の仕事>`)。プロセス名での一括停止はしない。
- 追加の部品は PyPI から自分の .venv へだけ入れる(`uv pip install --python .venv/Scripts/python.exe <pkg>`)。GPU(RTX 5060 Ti)は VRAM 4 GB まで。
- 人に質問はできない。迷ったら決めて、REPORT に書く。

## 成果物
- `REPORT_r3.md`(自分の clone の直下、日本語): 結論を先頭に3〜6行 → 表 → 方法 → 限界と残り → 作り直すコマンド。
- 試したコードは `r3/` に、形は `r3/out/` に置く。
- `LAB/shared/r3_<担当名>.md` に、ほかの担当に効く気づき(ハマり所、速い解き方、採点の癖)を短く書く。開始時と行き詰まった時に、ほかの人の分も読む。
- 最後の返答: 結論と主な数字を 15 行以内。REPORT に書いたうち、自分でも確信の無い点を必ず1〜3個添える。
