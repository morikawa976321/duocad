"""`run_script`(AI が書いた Python のスクリプトで、計算と反映を1回の呼び出しにまとめる道具)の実行系。

    `engine.py`  子プロセスの中身。Python の一部(AST の許可リスト)を走らせる。標準ライブラリだけで、duocad を import しない
    `host.py`    親側。子の起動・期限・メモリの上限・ツール呼び出しの往復

ツールとしての結線(説明文・全部取り消し・寸法のガード)は `duocad/mcp_server.py` の `DocumentTools.run_script`。
"""
