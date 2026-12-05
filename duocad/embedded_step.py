"""読み込んだSTEPの本文を操作ログに入れる形(verb `import_step` の `args["step_gzip_base64"]`)。

本文を UTF-8 にして gzip で縮め、base64 で JSON の文字列にする。保存ファイルからは
`base64 -d | gunzip` で元の本文に戻る(保存形式 version 4。version 3 までは生テキストの `args["step"]`)。
"""
from __future__ import annotations

import base64
import binascii
import gzip
import zlib

ARG = "step_gzip_base64"


def pack(text: str) -> str:
    """STEP本文を `ARG` に入れる文字列にする。"""
    # 時刻を0に固定: 同じ本文はいつ縮めても同じバイト列になり、保存し直しても内容が変わらない
    # (失敗の控え `failure_log` は内容のハッシュで同じ文書を1つにまとめる)。
    data = gzip.compress(text.encode("utf-8"), mtime=0)
    return base64.b64encode(data).decode("ascii")


def unpack(packed: str) -> str:
    """`pack` の逆。壊れていれば ValueError(再生の失敗を、ほかの壊れたログと同じ例外で断る)。"""
    if not isinstance(packed, str):
        raise ValueError(f"埋め込まれたSTEP本文は文字列であること: {type(packed).__name__}")
    try:
        return gzip.decompress(base64.b64decode(packed, validate=True)).decode("utf-8")
    except (binascii.Error, OSError, EOFError, zlib.error, UnicodeDecodeError) as error:
        raise ValueError(f"埋め込まれたSTEP本文を展開できない({len(packed)}文字): {error}") from error
