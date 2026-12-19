"""状態とプレビューの配信の形: 1枚のバイナリフレームと、接続が既に持っているものを省く規則(issue #166・#170)。

JSON テキストのままだと PC ケース(27 部品)の初回配信が 6.1 MB で、サーバの `json.dumps` 72〜77 ms・画面の
`JSON.parse` と数の写しが受信のたびにかかり、カメラを1回動かすたびにも 4.5 MB 流れていた。

**フレーム**(`encode` / `decode`)。三角形(`positions` と `indices` を両方持つ辞書の2つの数の並び)だけを生のバイトにし、
残りは JSON のまま運ぶ:

    [u32 LE: ヘッダの長さ H][ヘッダ: UTF-8 の JSON。末尾を空白で埋め、H を 4 の倍数にする][配列の生バイト...]

ヘッダは配りものそのもので、数の並びを `{"$f32": [バイト位置, 個数]}` / `{"$u32": [バイト位置, 個数]}` に置き換える
(バイト位置は配列の生バイトの先頭から)。`positions` は float32(画面がこれまで `Float32Array` に写していたのと同じ丸め
なので、STL の書き出しとのビット単位の一致は変わらない)、`indices` は uint32。バイト順はリトルエンディアン。

**省く規則**(`Delivered`)。接続ごとに、送り届けたものを覚えて次の配信から省く:

- 面: 版の変わったボディでも、接続が今持っている面と同じもの(`serial` が同じ。`view._FaceTessellations` が測るたびに振り、
  別の形にそのまま残った面は同じ `serial` を引き継ぐ)は `{"index", "serial", "detail"}` だけにする。持っている面は全ボディの
  直前に送った面で、添字やボディが変わっていても省く(操作で形が変わっても大半の面はそのまま残る。カメラを動かして測り方の
  変わる面も一部)。読む側は省かれた面を `serial` で引き、`index` と `detail` を届いた値にする
- 操作ログ: 前回と同じなら `state` から `log` を落とす(長方形 150 個のスケッチで領域を1つ選ぶたびに 33 KB 流れていた)。
  変わったときも前回と同じ先頭は省き、`log_keep`(前回の先頭から残す件数)と `log_tail`(その後ろに足す分)だけ送る
  (操作は末尾に足すか、undo で末尾を削るので、ふつうは数件)
- スケッチ: 前回と同じなら `{"sketch_id", "unchanged": true}` だけにする(同 78 KB)

**AI への応答の本文**(`ai_text`)もここに置く。MCP(`mcp_server._call_tool`)とアプリ内AI(`agent/loop.py`)が同じ文字列を
モデルへ渡す(アプリ内AIの方針「道具の定義を第二の場所に書かない」の、書き出しの側)。大きな選択は、ここで
`set_selection` の refs と同じまとめ書きにする(issue #346)。

**層をまたぐ契約**: 読む側は `web/src/wire.ts`(画面。省かれたものを前回の写しで埋め戻す)と `tests/session_support.py`
(テストの接続)。省くのは「この接続へ送り届けたと記録したもの」だけで、記録は送信が成功してから(`Server._push`)。
接続が切れたら両側とも忘れる。
"""
from __future__ import annotations

import json
import math
import struct
import sys
from array import array
from typing import Any, Dict, List, Optional

#: 1枚のバイナリフレームで送る上りの種類(他は JSON テキストのまま)。
BINARY_TYPES = frozenset({"state", "preview"})

if array("I").itemsize != 4 or array("f").itemsize != 4:  # pragma: no cover - 主要な環境ではどれも 4 バイト
    raise ImportError("array('I') / array('f') が 4 バイトでない環境では三角形を uint32 / float32 で詰められない")


def encode(payload: dict) -> bytes:
    """配りものを1枚のフレームにする(形はモジュールの docstring)。`payload` は書き換えない。"""
    chunks: List[bytes] = []
    size = 0

    def pack(values: list, code: str, marker: str) -> dict:
        nonlocal size
        data = getattr(values, "wire", None)  # スナップショットから戻した三角形は、配信の生バイトを添えて持つ(`PackedList`)
        if data is None or len(data) != 4 * len(values):
            packed = array(code, values)
            if sys.byteorder != "little":
                packed.byteswap()
            data = packed.tobytes()
        chunks.append(data)
        at, size = size, size + len(data)
        return {marker: [at, len(data) // 4]}

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            if isinstance(value.get("positions"), list) and isinstance(value.get("indices"), list):
                packed: dict = {}
                for key, item in value.items():  # 面は数が多い(2 万面で 0.5 秒)ので、数の項目を `walk` へ戻さない
                    if key == "positions":
                        packed[key] = pack(item, "f", "$f32")
                    elif key == "indices":
                        packed[key] = pack(item, "I", "$u32")
                    elif isinstance(item, dict) or (
                        isinstance(item, (list, tuple)) and item and isinstance(item[0], (dict, list, tuple))
                    ):
                        packed[key] = walk(item)
                    else:
                        packed[key] = item
                return packed
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], (dict, list, tuple)):
            return [walk(item) for item in value]
        return value

    header = dumps(walk(payload)).encode("utf-8")
    header += b" " * (-len(header) % 4)
    return b"".join([struct.pack("<I", len(header)), header, *chunks])


def _without_non_finite(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _without_non_finite(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_without_non_finite(item) for item in value]
    return value


def dumps(payload: Any, **options: Any) -> str:
    """配信・応答の JSON 本文。**非有限の数は `null` にして送る**: JSON に `NaN` / `Infinity` は無く、裸のまま送ると
    ブラウザの `JSON.parse` が状態フレーム全体を読めなくなり、再接続しても全量フレームにまた載る。入口の検査
    (`catalog.check_arguments`)が通さないが、計算で出た NaN(退化した形の体積など)が混ざっても配信を壊さないための最後の砦。
    厳密に符号化し、失敗したときだけ(普通は走らない)全体を走査して直す。
    """
    try:
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False, **options)
    except ValueError:
        payload = _without_non_finite(payload)
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False, **options)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # 要求の `id` や未知の `method` を応答にそのまま写す口などに、UTF-8 に符号化できない孤立サロゲートが紛れたとき。
        # `\uXXXX` の書き方なら JSON として有効で、送る段(`.encode` / WebSocket)で落ちない。
        text = json.dumps(payload, ensure_ascii=True, allow_nan=False, **options)
    return text


#: AI に返す数の小数の桁(長さは mm)。計算の残差(`11.013129846467688`・`1.4e-14`)を落として応答を約1割縮める。
#: AI が丸めた座標を写し返しても誤差は 5e-10 mm 以下で、OCC が同じ点とみなす幅(Precision::Confusion = 1e-7)に収まる。
#: 6桁まで粗くするとこの幅を超える。述語の境界は丸めの幅を境界上とみなす(`predicates.BOUNDARY_TOLERANCE`)。
AI_DECIMALS = 9


def for_ai(value: Any) -> Any:
    """AI への応答の数を `AI_DECIMALS` 桁に丸め、整数になった数は整数で書く(`2.0` → `2`)。保存と計算の値は変えない。"""
    if isinstance(value, float):
        if not math.isfinite(value):
            return value
        rounded = round(value, AI_DECIMALS)
        return int(rounded) if rounded.is_integer() and abs(rounded) < 2 ** 53 else rounded
    if isinstance(value, dict):
        return {key: for_ai(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [for_ai(item) for item in value]
    return value


#: 選択ツールの応答をまとめ書きにする件数の境目(これを超えたらまとめる)。**自分で置いた値**で、測って決めていない。
#: 少ない選択を1件ずつのまま残すのは、辺ごとに値を変える依頼でモデルに何番目かを数え違えさせないため。
SELECTION_GROUP_ABOVE = 200

#: **層をまたぐ契約**: `selection.expand_grouped_refs` が受けるまとめ書きと同じキーにする(まとめた項目をそのまま
#: `set_selection` の refs に渡せ、展開すると元の並びに戻る)。
_BODY_GROUP_KEYS = {"face": "faces", "edge": "edges", "vertex": "vertices"}


def _group_key(item: Any) -> Optional[tuple]:
    """まとめられる参照なら `(親のキー, 親のID, まとめ書きのキー, 値)`。ボディそのもの・原点のパーツ・図形の点は None。"""
    if not isinstance(item, dict):
        return None
    keys = set(item)
    if keys == {"body", "kind", "index"} and item["kind"] in _BODY_GROUP_KEYS:
        return "body", item["body"], _BODY_GROUP_KEYS[item["kind"]], item["index"]
    if keys == {"sketch", "index"}:
        return "sketch", item["sketch"], "regions", item["index"]
    if keys == {"sketch", "entity", "point"} and item["point"] is None:
        return "sketch", item["sketch"], "entities", item["entity"]
    return None


def grouped_selection_items(items: List[Any]) -> List[Any]:
    """選択の項目のうち、続けて並ぶ同じボディ・スケッチの同じ種別を `{"body": B, "edges": [...]}` などへまとめる。
    並べ替えない。1件だけの並びとまとめられない参照は元の形のまま置く。"""
    runs: List[tuple] = []
    for item in items:
        key = _group_key(item)
        if key is not None and runs and runs[-1][0] == key[:3]:
            runs[-1][1].append(key[3])
        else:
            runs.append((key[:3] if key else None, [key[3] if key else item], item))
    out: List[Any] = []
    for key, values, first in runs:
        if key is None or len(values) == 1:
            out.append(first)
        else:
            parent, owner, plural = key
            out.append({parent: owner, plural: values})
    return out


def _grouped_selection(payload: Any) -> Any:
    """選択ツールの応答 `{"selection": {"items", "count"}}` で、件数が境目を超えたら項目をまとめ書きにする。`count` は全項目の数のまま。"""
    if not (isinstance(payload, dict) and set(payload) == {"selection"}):
        return payload
    selection = payload["selection"]
    if not (isinstance(selection, dict) and set(selection) == {"items", "count"} and isinstance(selection["items"], list)):
        return payload
    if len(selection["items"]) <= SELECTION_GROUP_ABOVE:
        return payload
    return {"selection": {"items": grouped_selection_items(selection["items"]), "count": selection["count"]}}


def ai_text(payload: Any) -> str:
    """ツールの応答と失敗の封筒を、AI へ渡す本文にする。区切りに空白を入れず、数は `for_ai` で丸める。非有限の数は `null`(`dumps`)。
    大きな選択はまとめ書きにする(`_grouped_selection`)。スクリプト(`run_script`)と画面へは、この本文でなく元の辞書が渡る。"""
    return dumps(for_ai(_grouped_selection(payload)), separators=(",", ":"))


def decode(frame: bytes) -> dict:
    """`encode` の逆(テストの接続と計測が使う)。数の並びは Python の list に戻す(float32 に丸めた値)。"""
    (length,) = struct.unpack_from("<I", frame, 0)
    base = 4 + length

    def revive(value: dict) -> Any:
        if len(value) == 1:
            for marker, code in (("$f32", "f"), ("$u32", "I")):
                if marker in value:
                    at, count = value[marker]
                    values = array(code)
                    values.frombytes(frame[base + at:base + at + count * 4])
                    if sys.byteorder != "little":
                        values.byteswap()
                    return values.tolist()
        return value

    return json.loads(frame[4:base].decode("utf-8"), object_hook=revive)


def _common_prefix(before: list, after: list) -> int:
    """2つの操作ログの、先頭から同じ件数。"""
    for at, (old, new) in enumerate(zip(before, after)):
        if old != new:
            return at
    return min(len(before), len(after))


class Delivered:
    """1つの接続へ送り届けたもの(`Server._push` が接続ごとに持つ)。次の配信で、同じものを省く。"""

    def __init__(self) -> None:
        #: body_id -> 版(`Session.delta` の基準)
        self.revisions: Dict[str, int] = {}
        #: body_id -> 形の版(送らずにおいてよいか = 画面が今の形を持っているか、の判定。`Server._deferrable`)
        self.shape_revisions: Dict[str, int] = {}
        #: body_id -> {面の添字: serial}(前回送ったそのボディの面。serial の無い面 = メッシュボディの面は入れない)。
        #: 接続が持っている面は、全ボディのこの値の和(画面は受け取るたびにボディごとに置き換え、消えたボディは忘れる)
        self.faces: Dict[str, Dict[int, int]] = {}
        self.log: Optional[list] = None
        #: sketch_id -> 前回送ったそのスケッチの配りもの
        self.sketches: Dict[str, dict] = {}

    def compose(self, meta: dict, bodies: list) -> dict:
        """`state` メッセージの中身(`{"state", "delta"}`)。送り届けたものと同じ部分を省く。`meta` / `bodies` は書き換えない。"""
        state = dict(meta)
        if self.log is not None:
            keep = _common_prefix(self.log, meta["log"])
            del state["log"]
            if keep < len(self.log) or keep < len(meta["log"]):
                state["log_keep"] = keep
                state["log_tail"] = meta["log"][keep:]
        state["sketches"] = [
            {"sketch_id": sketch["sketch_id"], "unchanged": True}
            if self.sketches.get(sketch["sketch_id"]) == sketch else sketch
            for sketch in meta["sketches"]
        ]
        held = {serial for faces in self.faces.values() for serial in faces.values()}
        return {"state": state, "delta": {"bodies": [self._omit_known_faces(body, held) for body in bodies]}}

    @staticmethod
    def _omit_known_faces(body: dict, held: set) -> dict:
        geometry = body.get("geometry")
        if not geometry or not held:
            return body
        faces = [
            {"index": face["index"], "serial": face["serial"], "detail": face.get("detail")}
            if face.get("serial") is not None and face["serial"] in held else face
            for face in geometry["faces"]
        ]
        return dict(body, geometry=dict(geometry, faces=faces))

    def record(self, meta: dict, bodies: list, deferred: frozenset = frozenset()) -> None:
        """`compose` で作った配りものを送り終えた(**送信が成功してから**呼ぶ)。`bodies` は省く前のもの。
        `deferred` のボディは三角形を送っていないので、前に送った版のまま覚える(次の配信で送り直す)。"""
        self.revisions = {
            body["body_id"]: self.revisions[body["body_id"]] if body["body_id"] in deferred else body["revision"]
            for body in meta["bodies"]
            if body["body_id"] not in deferred or body["body_id"] in self.revisions
        }
        self.shape_revisions = {body["body_id"]: body.get("shape_revision") for body in meta["bodies"]}
        for body in bodies:
            geometry = body.get("geometry")
            self.faces[body["body_id"]] = {
                face["index"]: face["serial"] for face in geometry["faces"] if face.get("serial") is not None
            } if geometry else {}
        for body_id in [key for key in self.faces if key not in self.revisions]:
            del self.faces[body_id]
        self.log = meta["log"]
        self.sketches = {sketch["sketch_id"]: sketch for sketch in meta["sketches"]}
