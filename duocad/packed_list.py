"""配信の生バイトを添えて持つ数の list。

三角形の `positions` / `indices` は list のまま配る(STL の書き出し・境界箱・最適化が list として読む)。配信(`net/wire.py`)は
それを float32 / uint32 の生バイトにして送るので、スナップショットから戻した三角形は、その生バイトを最初から添えて持つ
(`array(code, list)` の変換が 22 千面で 0.27 秒かかっていた)。

**層をまたぐ契約**: `wire` は「この list の中身を配信の形(リトルエンディアンの float32 / uint32)にしたバイト列」で、list を書き換えたら
合わなくなる。三角形の list は作ったあと書き換えない(`kernel.tessellate_faces` が返すものは別の list を新しく作る)ので、
読む側は長さだけを確かめて使う(`wire.encode`)。`wire` は代入するまで無い(`getattr(values, "wire", None)` で読む)。
"""
from __future__ import annotations


class PackedList(list):
    """ふつうの list として読める。`wire` に配信の生バイトを持つ(無いことがある)。"""

    __slots__ = ("wire",)
