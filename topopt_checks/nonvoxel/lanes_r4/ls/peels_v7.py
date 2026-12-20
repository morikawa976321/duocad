"""pG-hull = pF-hull(peels_v6.py)+ deskin.py(必要領域をくるむ薄い皮を落とす)。引数は peels_v4.py と同じ。"""
import deskin
import peels_v6

deskin.attach(peels_v6.peels_v5.peels_v4.run2c)
if __name__ == "__main__":
    peels_v6.peels_v5.peels_v4.main()
