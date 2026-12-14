"""REPORT の結果表を作る: python gs/table.py <case>=<score.json> ..."""
import json, sys
B = (__import__("pathlib").Path(__file__).resolve().parents[3].as_posix() + "/ref/baseline/")
print("| case | 体積 mm³ | 基準 mm³ | 差 | 安全率（基準） | 15° の安全率（基準） | peak MPa（基準） | 最小幅 mm（基準 / 要求） | 合格 |")
print("|---|---|---|---|---|---|---|---|---|")
for arg in sys.argv[1:]:
    case, path = arg.split("=")
    d, b = json.load(open(path)), json.load(open(B + case + ".json"))
    f = lambda x, n=2: "-" if x is None else f"{x:.{n}f}"
    print(f"| {case} | {d['volume_mm3']:,.0f} | {b['volume_mm3']:,.0f} | {100 * (d['volume_mm3'] / b['volume_mm3'] - 1):+.0f}% "
          f"| {f(d['safety_factor'])}（{f(b['safety_factor'])}） | {f(d['sf_tilt15_worst'])}（{f(b['sf_tilt15_worst'])}） "
          f"| {f(d['peak_mpa'], 1)}（{f(b['peak_mpa'], 1)}） | {f(d['min_width_mm'], 1)}（{f(b['min_width_mm'], 1)} / {d['min_width_requested_mm']:.0f}） "
          f"| {'○' if d['valid'] else '× ' + ','.join(d['reasons'])} |")
