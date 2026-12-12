"""Wilson-Taylor Incompatible-Modes Hexahedron (H8I9) implementation & verification.

Standard trilinear hex (H8) suffers severe parasitic shear locking in bending and
misses bending stress at element center (0% at 1 layer, 42% at 2 layers).
H8I9 adds 3 quadratic bubble functions (1 - xi^2), (1 - eta^2), (1 - zeta^2) x 3 DOFs = 9 internal DOFs,
statically condensed out at the unit-element level to produce a drop-in (24, 24) stiffness matrix K_h8i9
and a 6-face-center stress recovery operator S_faces of shape (6, 6, 24)!
Zero extra global DOFs, identical sparsity pattern, zero runtime overhead.
"""
from __future__ import annotations

import sys
from pathlib import Path
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from duocad.topopt import fem, stress
from duocad.topopt.material import POISSON_RATIO


def h8i9_operators(E: float = 1.0, nu: float = POISSON_RATIO) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return:
    - ke_condensed: (24, 24) drop-in element stiffness matrix for unit cube (h=1)
    - db_faces: (6, 6, 24) stress recovery matrices at the 6 face centers (-x,+x,-y,+y,-z,+z)
    - db_center: (6, 24) stress recovery matrix at element center
    """
    d = fem.elasticity_matrix(E, nu)
    g = 1.0 / np.sqrt(3.0)

    kuu = np.zeros((24, 24), dtype=np.float64)
    kua = np.zeros((24, 9), dtype=np.float64)
    kaa = np.zeros((9, 9), dtype=np.float64)

    # 9 incompatible modes: m=0,1,2 correspond to N_m = 1 - xi_m^2
    # d(1 - xi^2)/dxi = -2*xi, and Jacobian from [-1,1]^3 to [0,1]^3 has dx/dxi = 0.5 -> d/dx = 2 * d/dxi = -4*xi
    for xi in (-g, g):
        for eta in (-g, g):
            for zeta in (-g, g):
                dn = np.empty((8, 3), dtype=np.float64)
                for l in range(8):
                    s = fem.NODE_SIGNS[l]
                    dn[l, 0] = 0.125 * s[0] * (1.0 + s[1] * eta) * (1.0 + s[2] * zeta)
                    dn[l, 1] = 0.125 * (1.0 + s[0] * xi) * s[1] * (1.0 + s[2] * zeta)
                    dn[l, 2] = 0.125 * (1.0 + s[0] * xi) * (1.0 + s[1] * eta) * s[2]
                bu = fem.strain_displacement(dn * 2.0)  # (6, 24)

                grad_a = np.diag([-4.0 * xi, -4.0 * eta, -4.0 * zeta])  # (3, 3) mode, axis
                ba = np.zeros((6, 9), dtype=np.float64)
                for m in range(3):
                    gx, gy, gz = grad_a[m]
                    ba[0, 3 * m + 0] = gx
                    ba[1, 3 * m + 1] = gy
                    ba[2, 3 * m + 2] = gz
                    ba[3, 3 * m + 0] = gy
                    ba[3, 3 * m + 1] = gx
                    ba[4, 3 * m + 1] = gz
                    ba[4, 3 * m + 2] = gy
                    ba[5, 3 * m + 0] = gz
                    ba[5, 3 * m + 2] = gx

                det_j = 0.125
                kuu += (bu.T @ d @ bu) * det_j
                kua += (bu.T @ d @ ba) * det_j
                kaa += (ba.T @ d @ ba) * det_j

    # Static condensation: alpha = -kaa^{-1} kua^T u
    a_rec = -np.linalg.solve(kaa, kua.T)  # (9, 24)
    ke_condensed = kuu + kua @ a_rec
    ke_condensed = 0.5 * (ke_condensed + ke_condensed.T)

    def db_at(xi: float, eta: float, zeta: float) -> np.ndarray:
        dn = np.empty((8, 3), dtype=np.float64)
        for l in range(8):
            s = fem.NODE_SIGNS[l]
            dn[l, 0] = 0.125 * s[0] * (1.0 + s[1] * eta) * (1.0 + s[2] * zeta)
            dn[l, 1] = 0.125 * (1.0 + s[0] * xi) * s[1] * (1.0 + s[2] * zeta)
            dn[l, 2] = 0.125 * (1.0 + s[0] * xi) * (1.0 + s[1] * eta) * s[2]
        bu = fem.strain_displacement(dn * 2.0)
        grad_a = np.diag([-4.0 * xi, -4.0 * eta, -4.0 * zeta])
        ba = np.zeros((6, 9), dtype=np.float64)
        for m in range(3):
            gx, gy, gz = grad_a[m]
            ba[0, 3 * m + 0] = gx
            ba[1, 3 * m + 1] = gy
            ba[2, 3 * m + 2] = gz
            ba[3, 3 * m + 0] = gy
            ba[3, 3 * m + 1] = gx
            ba[4, 3 * m + 1] = gz
            ba[4, 3 * m + 2] = gy
            ba[5, 3 * m + 0] = gz
            ba[5, 3 * m + 2] = gx
        return d @ (bu + ba @ a_rec)  # (6, 24)

    face_pts = [
        (-1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (0.0, -1.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, -1.0),
        (0.0, 0.0, 1.0),
    ]
    db_faces = np.stack([db_at(*pt) for pt in face_pts], axis=0)  # (6, 6, 24)
    db_center = db_at(0.0, 0.0, 0.0)
    return ke_condensed, db_faces, db_center


def element_max_face_vm(
    model: fem.Model,
    u: np.ndarray,
    active_mask: np.ndarray,
    db_faces: np.ndarray,
    *,
    exposed_only: bool = False,
) -> np.ndarray:
    """Compute maximum von Mises stress across the 6 faces of each active element in vectorized numpy.
    Returns array of shape (nelx, nely, nelz) in dimensionless units (multiply by scale.stress_factor for MPa).
    """
    active_flat = np.flatnonzero(active_mask.ravel())
    out = np.zeros(model.nele, dtype=np.float64)
    if active_flat.size == 0:
        return out.reshape(model.nelx, model.nely, model.nelz)

    ue = u[model.edof[active_flat]]  # (n_act, 24)
    # db_faces: (6_faces, 6_comp, 24) -> reshape to (36, 24)
    tensors = (ue @ db_faces.reshape(36, 24).T).reshape(-1, 6, 6)  # (n_act, 6_faces, 6_comp)
    vm_faces = stress.von_mises(tensors)  # (n_act, 6_faces)

    if exposed_only:
        padded = np.pad(active_mask, 1, mode="constant", constant_values=False)
        exp = np.stack(
            [
                ~padded[:-2, 1:-1, 1:-1],  # -x
                ~padded[2:, 1:-1, 1:-1],   # +x
                ~padded[1:-1, :-2, 1:-1],  # -y
                ~padded[1:-1, 2:, 1:-1],   # +y
                ~padded[1:-1, 1:-1, :-2],  # -z
                ~padded[1:-1, 1:-1, 2:],   # +z
            ],
            axis=-1,
        ).reshape(-1, 6)[active_flat]
        vm_faces = np.where(exp, vm_faces, 0.0)

    out[active_flat] = vm_faces.max(axis=1)
    return out.reshape(model.nelx, model.nely, model.nelz)


def verify_cantilever_bending() -> None:
    """Reproduce TOPOPT_TARGET_FACTOR.md §4.3: 1..4 layer cantilever bending accuracy."""
    ke_std = fem.element_stiffness(1.0, POISSON_RATIO)
    ke_im, db_faces_im, db_center_im = h8i9_operators(1.0, POISSON_RATIO)
    db_center_std = fem.elasticity_matrix(1.0, POISSON_RATIO) @ stress.strain_displacement_center()

    # Check eigenvalues of ke_im: must have exactly 6 zero rigid-body eigenvalues and 18 positive!
    eigvals = np.linalg.eigvalsh(ke_im)
    n_zero = int(np.sum(np.abs(eigvals) < 1e-10))
    min_pos = float(eigvals[6])
    print(f"H8I9 stiffness check: zero_eigs={n_zero} (expected 6), min_pos_eig={min_pos:.4f}")
    assert n_zero == 6 and min_pos > 0.05

    print("Cantilever beam (L:H:B = 16:1:2) accuracy vs Euler-Bernoulli beam theory:")
    for n in (1, 2, 3, 4):
        nx, ny, nz = 16 * n, 2 * n, n
        L, B, H = float(nx), float(ny), float(nz)
        P = 1.0
        I_yy = B * (H**3) / 12.0
        w_theory = P * (L**3) / (3.0 * 1.0 * I_yy)
        # Mid-span x = L/2 surface bending stress: M = P*(L - L/2) = P*L/2, sigma = M*(H/2)/I_yy
        ix_mid = nx // 2
        x_mid = ix_mid + 0.5
        sigma_theory = P * (L - x_mid) * (H / 2.0) / I_yy

        # Fix x=0 plane nodes
        ny1, nz1 = ny + 1, nz + 1
        fixed_nodes = np.arange(0, ny1 * nz1, dtype=np.int64)
        fixed_dofs = np.concatenate([3 * fixed_nodes + d for d in range(3)])
        # Apply total downward force -P in z at x=nx plane nodes
        tip_nodes = np.arange(nx * ny1 * nz1, (nx + 1) * ny1 * nz1, dtype=np.int64)
        f = np.zeros(3 * (nx + 1) * ny1 * nz1, dtype=np.float64)
        f[3 * tip_nodes + 2] = -P / len(tip_nodes)

        active = np.ones((nx, ny, nz), dtype=bool)
        rho = np.ones((nx, ny, nz), dtype=np.float64)

        m_std = fem.Model(nx, ny, nz, fixed_dofs=fixed_dofs, load=f, active_mask=active)
        m_std.ke = ke_std
        u_std = m_std.prepare(rho, 1.0, solver="direct").solve(f[None, :])[0]
        w_std = -float(u_std[3 * tip_nodes + 2].mean())
        vm_c_std = float(stress.element_stress(m_std, u_std).von_mises[ix_mid, ny // 2, -1])

        m_im = fem.Model(nx, ny, nz, fixed_dofs=fixed_dofs, load=f, active_mask=active)
        m_im.ke = ke_im
        u_im = m_im.prepare(rho, 1.0, solver="direct").solve(f[None, :])[0]
        w_im = -float(u_im[3 * tip_nodes + 2].mean())
        vm_f_im = float(element_max_face_vm(m_im, u_im, active, db_faces_im)[ix_mid, ny // 2, -1])

        print(
            f"  layers n={n}: disp/theory std={w_std/w_theory:.4f} vs H8I9={w_im/w_theory:.4f} | "
            f"stress/theory std_center={vm_c_std/sigma_theory:.4f} vs H8I9_face={vm_f_im/sigma_theory:.4f}"
        )


if __name__ == "__main__":
    verify_cantilever_bending()
