"""必ず残す所(保持)の体積を、梁の計算と同じ格子で数える。../final から coresdf の .venv で: python keepvol.py <出力.json> <始め> <終わり>"""
import sys, os, json; sys.path.insert(0, os.getcwd()); import beam as BM
o = {}
for c in [f"kb{i:02d}" for i in range(int(sys.argv[2]), int(sys.argv[3]) + 1)]:
    P = BM.Prob(c); o[c] = float((P.pk > 0).sum() * P.h ** 3); print(c, round(o[c]), flush=True)
json.dump(o, open(sys.argv[1], "w"))
