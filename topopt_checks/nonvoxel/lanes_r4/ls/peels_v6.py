"""pF-hull = pE-hull(peels_v5.py)+ floor.py(採点が数えない太さの点を直さない・粗い格子で落ちた形は細かい格子を解かない)。引数は peels_v4.py と同じ。"""
import floor
import peels_v5

floor.attach(peels_v5.peels_v4.run2c)
if __name__ == "__main__":
    peels_v5.peels_v4.main()
