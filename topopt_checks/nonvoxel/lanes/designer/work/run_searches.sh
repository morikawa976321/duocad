cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)/lanes/designer"
.venv/Scripts/python.exe designer/search.py path600 path two_bar work/spec_p600.json 55 p600 > work/s_p600.out 2>&1
.venv/Scripts/python.exe designer/search.py dilution120 dilution fan_beam work/spec_d120.json 40 d120 > work/s_d120.out 2>&1
.venv/Scripts/python.exe designer/search.py dilution300 dilution plate_b work/spec_d300.json 32 d300 > work/s_d300.out 2>&1
