# MitCad の形状最適化と同じ6部品で比べた道具（2026-12-30）

結果と読み方は [docs/SIMILAR_CADS.md](../../../docs/SIMILAR_CADS.md) の「同じ6部品で MitCad と比べた結果」、全部の値は [results.json](results.json)。

| ファイル | すること |
|---|---|
| `export_case.py` | 題材を、置ける範囲と残す所の STEP、条件の `case.json` に書き出す |
| `mitcad_run.py` | MitCad の `mitcad-cli` で Topology Optimization（Target: Lightest）を画面なしで流し、形を `.npz` にする |
| `judge.py` | 形を duocad の試作と同じ採点に掛ける（`tilt34.py` が傾いた荷重、`xall.py` が最小幅） |
| `figure.py` | 採点した形を並べて描く |

環境変数 `DUOCAD_LAB`（試作の作業フォルダ）と `MITCAD_CLI`（`mitcad-cli.exe`）を置き、作業フォルダの `lanes/tilt/.venv` の Python で走らせる。

```powershell
python export_case.py kb46 work\kb46
python mitcad_run.py work\kb46 m5 --member 5
python judge.py kb46 work\kb46\m5.npz
```

- **このリポジトリだけでは採点は走らない。** 最小幅を測る `xball`（作業フォルダの `lanes/loop/diag21/`）がまだ入っていない。
- 既定の格子で1部品に1〜4時間かかる。重いので直接起動せず、順番待ちに並べる（[CLAUDE.md](../../../CLAUDE.md)）。
- 使うメモリは、既定の格子の途中で 0.3 GB ほど、格子を 1.2 mm にすると最大 4.8 GB（kb38、計算の途中までの値）。5本を並べたとき、メモリの割り当てに失敗して3本が止まった（同じ PC で他の計算も動いていた）。
