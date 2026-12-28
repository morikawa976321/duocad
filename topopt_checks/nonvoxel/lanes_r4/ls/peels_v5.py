"""pE-hull = pD-hull(peels_v4.py)の仕上げの幅の直しを repair.py に、出発形を start.py(つながる凸包)に替えたもの。引数は peels_v4.py と同じ。"""
import peels_v4
import repair
import start

repair.attach(peels_v4.run2c)
start.attach(peels_v4.run2c)
if __name__ == "__main__":
    peels_v4.main()
