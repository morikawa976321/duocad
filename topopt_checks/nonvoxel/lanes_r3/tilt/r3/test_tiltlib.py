"""tiltlib の純粋な数値部の検査(小さい合成の格子。数秒)。落ちたら、円錐の応力の足し合わせか上位値の取り方が採点と食い違う。"""
import numpy as np

import tiltlib as T
from duocad.topopt import fem, final_check, stress


def test_face_tensors_match_product():
    rng = np.random.default_rng(0)
    n = (5, 4, 4)
    material = rng.random(n) > 0.25
    model = fem.Model(*n, fixed_dofs=np.arange(3 * 8), load=rng.random(3 * 6 * 5 * 5),
                      active_mask=material, extra_fixed_dofs=None)
    us = rng.normal(size=(3, model.ndof))
    scale = stress.UnitScale(0.667, 1.0, 70000.0, solved_load=1.0, solved_youngs_modulus=float(model.E))
    region = rng.random(n) > 0.2
    t, ids = T.exposed_face_tensors(model, us, material, region, scale)
    ref = stress.exposed_face_von_mises(model, us[0], material, scale, cells=region)
    got = np.full(ref.size, np.nan)
    W, _ = T.cone_weights(0)
    got[ids] = stress.von_mises(np.einsum("kb,bnc->knc", W, t))[0]
    assert np.allclose(np.nan_to_num(got.reshape(ref.shape), nan=-1), np.nan_to_num(ref, nan=-1))
    # 線形性: 傾けた荷重の変位 cos·u0 + sin·u1 の面応力と、テンソルの足し合わせが一致する
    th = np.radians(15.0)
    W2 = np.array([[np.cos(th), np.sin(th), 0.0]])
    ref2 = stress.exposed_face_von_mises(model, np.cos(th) * us[0] + np.sin(th) * us[1], material, scale, cells=region)
    got2 = np.full(ref.size, np.nan)
    got2[ids] = stress.von_mises(np.einsum("kb,bnc->knc", W2, t))[0]
    assert np.allclose(np.nan_to_num(got2.reshape(ref.shape), nan=-1), np.nan_to_num(ref2, nan=-1))


def test_top_values_match_product():
    rng = np.random.default_rng(1)
    t = rng.normal(size=(3, 500, 6))
    W, _ = T.cone_weights(10.0, 5.0, 8)
    count = T.top_count(0.667)
    got = T.top_values(t, W, count)
    for k in range(len(W)):
        vm = stress.von_mises(np.einsum("b,bnc->nc", W[k], t))
        assert np.isclose(got[k], final_check.top_area_value(vm, final_check.TOP_AREA_MM2, 0.667))
    assert np.isclose(T.top_values(t[:, :3], W[:1], 100)[0], stress.von_mises(t[0, :3]).min())  # 面が足りなければ最小


def test_cone_weights():
    W, meta = T.cone_weights(15.0, 5.0, 8)
    assert W.shape == (1 + 3 * 8, 3) and np.allclose(np.linalg.norm(W, axis=1), 1.0)
    assert sorted(set(meta[:, 0])) == [0.0, 5.0, 10.0, 15.0]
    assert T.cone_weights(0.0)[0].shape == (1, 3)
    assert sorted(set(T.cone_weights(7.5, 5.0, 4)[1][:, 0])) == [0.0, 5.0, 7.5]
