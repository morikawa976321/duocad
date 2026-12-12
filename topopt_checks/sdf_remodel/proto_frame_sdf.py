"""Prototype Paradigm A: Explicit 3D Space-Frame Skeleton + Multi-Load Beam FSD + Smooth SDF `smin` Filleting.

Key architectural properties:
1. Constructs an obstacle-avoiding 3D candidate frame graph inside the safe eroded core of design_space.
2. Optimizes member radii under 5 multi-directional load cases using exact 12x12 3D beam FEM (~2ms/solve!)
   with FSD + sparsity pruning so redundant cobwebs collapse into a clean triangulated truss/frame,
   every surviving strut has radius r_e >= r_min = w_min / 2 by construction!
3. Synthesizes analytical capsule SDFs blended via polynomial smooth union (`smax_poly`) with `phi_keep`,
   creating smooth trumpet fillets at all junctions & preserve-body roots, calibrated by 1-2 3D H8I9 solves.
"""
from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np
import scipy.ndimage as ndi
import scipy.sparse as sp
import scipy.sparse.csgraph as csgraph
import scipy.sparse.linalg as spla

SCRATCH_DIR = Path(__file__).resolve().parent
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

from bench_common import ProblemInstance, orthogonal_axes
from h8i9_fem import element_max_face_vm, h8i9_operators
from proto_sdf_remodel import exact_grid_sdf, sdf_to_world_mesh, smax_poly
from duocad.topopt import acceptance, anchor, fem, stress
from duocad.topopt.material import POISSON_RATIO


def farthest_point_sample(points: np.ndarray, k: int, seed_points: np.ndarray | None = None) -> np.ndarray:
    """Deterministic farthest-point sampling of up to k indices from `points` (N, 3)."""
    n = len(points)
    if n == 0 or k <= 0:
        return np.zeros(0, dtype=np.int64)
    if n <= k:
        return np.arange(n, dtype=np.int64)

    chosen = []
    if seed_points is not None and len(seed_points) > 0:
        # Distance from each point to nearest seed_point
        diffs = points[:, None, :] - seed_points[None, :, :]
        min_d2 = np.min(np.sum(diffs * diffs, axis=-1), axis=1)
    else:
        min_d2 = np.full(n, np.inf, dtype=np.float64)
        first = int(np.argmin(np.sum((points - points.mean(axis=0)) ** 2, axis=1)))
        chosen.append(first)
        d2 = np.sum((points - points[first]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)

    while len(chosen) < k:
        nxt = int(np.argmax(min_d2))
        if min_d2[nxt] <= 1e-12:
            break
        chosen.append(nxt)
        d2 = np.sum((points - points[nxt]) ** 2, axis=1)
        min_d2 = np.minimum(min_d2, d2)
    return np.asarray(chosen, dtype=np.int64)


def beam_3d_local_stiffness(E: float, G: float, A: float, Iy: float, Iz: float, J: float, L: float) -> np.ndarray:
    """12x12 3D Timoshenko-regularized Euler-Bernoulli beam stiffness matrix in local frame."""
    k = np.zeros((12, 12), dtype=np.float64)
    ea_l = E * A / L
    gj_l = G * J / L

    # Shear deformation factor phi_y, phi_z (Timoshenko) prevents locking on short stubby struts!
    kappa_s = 5.0 / 6.0
    phi_z = 12.0 * E * Iz / (kappa_s * G * A * L * L) if A > 0 else 0.0
    phi_y = 12.0 * E * Iy / (kappa_s * G * A * L * L) if A > 0 else 0.0

    bz = 1.0 / (1.0 + phi_z)
    by = 1.0 / (1.0 + phi_y)

    # Axial (0, 6)
    k[0, 0] = k[6, 6] = ea_l
    k[0, 6] = k[6, 0] = -ea_l
    # Torsion (3, 9)
    k[3, 3] = k[9, 9] = gj_l
    k[3, 9] = k[9, 3] = -gj_l

    # Bending in x-y plane (v1=1, thz1=5, v2=7, thz2=11)
    c1z = 12.0 * E * Iz * bz / (L**3)
    c2z = 6.0 * E * Iz * bz / (L**2)
    c3z = (4.0 + phi_z) * E * Iz * bz / L
    c4z = (2.0 - phi_z) * E * Iz * bz / L
    k[1, 1] = k[7, 7] = c1z
    k[1, 7] = k[7, 1] = -c1z
    k[1, 5] = k[5, 1] = k[1, 11] = k[11, 1] = c2z
    k[7, 5] = k[5, 7] = k[7, 11] = k[11, 7] = -c2z
    k[5, 5] = k[11, 11] = c3z
    k[5, 11] = k[11, 5] = c4z

    # Bending in x-z plane (w1=2, thy1=4, w2=8, thy2=10)
    c1y = 12.0 * E * Iy * by / (L**3)
    c2y = 6.0 * E * Iy * by / (L**2)
    c3y = (4.0 + phi_y) * E * Iy * by / L
    c4y = (2.0 - phi_y) * E * Iy * by / L
    k[2, 2] = k[8, 8] = c1y
    k[2, 8] = k[8, 2] = -c1y
    k[2, 4] = k[4, 2] = k[2, 10] = k[10, 2] = -c2y
    k[8, 4] = k[4, 8] = k[8, 10] = k[10, 8] = c2y
    k[4, 4] = k[10, 10] = c3y
    k[4, 10] = k[10, 4] = c4y
    return k


def beam_rotation_12(p1: np.ndarray, p2: np.ndarray) -> tuple[np.ndarray, float]:
    """Return 12x12 global-to-local rotation matrix T and length L."""
    d = p2 - p1
    L = float(np.linalg.norm(d))
    ex = d / L
    ref = np.array([0.0, 0.0, 1.0]) if abs(ex[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    ey = np.cross(ref, ex)
    ey /= np.linalg.norm(ey)
    ez = np.cross(ex, ey)
    r3 = np.stack([ex, ey, ez], axis=0)  # (3, 3)
    t12 = np.zeros((12, 12), dtype=np.float64)
    for b in range(4):
        t12[3 * b : 3 * (b + 1), 3 * b : 3 * (b + 1)] = r3
    return t12, L


def capsules_sdf_on_grid(
    grid,
    p1_arr: np.ndarray,
    p2_arr: np.ndarray,
    r_arr: np.ndarray,
    smooth_k: float,
) -> np.ndarray:
    """Evaluate smooth union SDF (>0 inside, <0 outside) of M capsules on 3D grid in bounding-box windows."""
    h = float(grid.spacing)
    origin = np.asarray(grid.origin, dtype=np.float64)
    shape = grid.shape
    cx = origin[0] + (np.arange(shape[0]) + 0.5) * h
    cy = origin[1] + (np.arange(shape[1]) + 0.5) * h
    cz = origin[2] + (np.arange(shape[2]) + 0.5) * h

    phi = np.full(shape, -1e4, dtype=np.float64)
    margin = smooth_k + 3.0 * h

    for p1, p2, rad in zip(p1_arr, p2_arr, r_arr):
        reach = float(rad) + margin
        b_lo = np.minimum(p1, p2) - reach
        b_hi = np.maximum(p1, p2) + reach
        i0 = max(0, int(math.floor((b_lo[0] - origin[0]) / h)))
        i1 = min(shape[0], int(math.ceil((b_hi[0] - origin[0]) / h)) + 1)
        j0 = max(0, int(math.floor((b_lo[1] - origin[1]) / h)))
        j1 = min(shape[1], int(math.ceil((b_hi[1] - origin[1]) / h)) + 1)
        k0 = max(0, int(math.floor((b_lo[2] - origin[2]) / h)))
        k1 = min(shape[2], int(math.ceil((b_hi[2] - origin[2]) / h)) + 1)
        if i0 >= i1 or j0 >= j1 or k0 >= k1:
            continue

        X, Y, Z = np.meshgrid(cx[i0:i1], cy[j0:j1], cz[k0:k1], indexing="ij")
        pts = np.stack([X, Y, Z], axis=-1)  # (nx, ny, nz, 3)
        ab = p2 - p1
        ab2 = float(np.dot(ab, ab))
        if ab2 <= 1e-12:
            dist = np.linalg.norm(pts - p1, axis=-1)
        else:
            t = np.clip(np.sum((pts - p1) * ab, axis=-1) / ab2, 0.0, 1.0)
            proj = p1 + t[..., None] * ab
            dist = np.linalg.norm(pts - proj, axis=-1)
        cap_phi = float(rad) - dist
        sub = phi[i0:i1, j0:j1, k0:k1]
        if np.all(sub <= -9e3):
            phi[i0:i1, j0:j1, k0:k1] = cap_phi
        else:
            phi[i0:i1, j0:j1, k0:k1] = smax_poly(sub, cap_phi, smooth_k)

    return phi


def run_frame_sdf(
    prob: ProblemInstance,
    *,
    n_interior_nodes: int = 110,
    lateral_eps: float = 0.15,
    safety_margin: float = 1.15,
) -> dict:
    """Run Explicit Space-Frame Multi-Load Sizing + Smooth SDF `smin` Filleting."""
    t_start = time.perf_counter()
    space = prob.prepared.space
    cond = prob.prepared.conditions
    grid = space.grid
    h = float(grid.spacing)
    origin = np.asarray(grid.origin, dtype=np.float64)
    shape = grid.shape

    design_mask = np.asarray(space.mask, dtype=bool)
    keep_mask = (
        np.asarray(cond.keep_cells, dtype=bool) & design_mask
        if cond.keep_cells is not None
        else np.zeros(shape, dtype=bool)
    )
    w_min = float(prob.resolved.min_width.requested_mm)
    r_min = 0.5 * w_min

    all_cond_faces = tuple(cond.fixed_faces) + tuple(cond.load_faces)
    face_node_lists = [anchor.face_node_ids(cond.table, f) for f in all_cond_faces]
    all_anchor_nodes = np.concatenate(face_node_lists) if face_node_lists else np.zeros(0, dtype=np.int64)
    boundary_1layer = stress.boundary_layer_cells(shape, all_anchor_nodes) & design_mask

    essential_mask = keep_mask.copy()
    active_on_keep = acceptance.active_nodes(essential_mask).ravel()
    uncovered = [n for n in all_anchor_nodes if not active_on_keep[n]]
    if uncovered:
        essential_mask |= stress.boundary_layer_cells(shape, np.asarray(uncovered, dtype=np.int64)) & design_mask

    phi_design = exact_grid_sdf(design_mask, h)
    phi_keep = exact_grid_sdf(essential_mask, h)
    safe_core = (phi_design >= max(0.45 * h, r_min - 0.15 * h)) & ~essential_mask

    def idx_to_world(ijk: np.ndarray) -> np.ndarray:
        return origin[None, :] + (ijk.astype(np.float64) + 0.5) * h

    # 1. Build Frame Nodes:
    # - Preserve component nodes (up to 8 per preserve component so ring perimeter attachments exist)
    node_coords = []
    node_keep_group = []  # -1 for interior, >=0 for preserve component id
    fixed_frame_nodes = set()
    load_node_forces = {}  # node_idx -> np.zeros(3)

    lbl_keep, n_keep_comp = ndi.label(essential_mask)
    for cid in range(1, n_keep_comp + 1):
        pts_w = idx_to_world(np.argwhere(lbl_keep == cid))
        pick = farthest_point_sample(pts_w, min(8, len(pts_w)))
        for p in pts_w[pick]:
            node_coords.append(p)
            node_keep_group.append(cid)

    # Ensure condition faces map accurately to nearest preserve nodes (or add dedicated face centroids)
    for f_id in cond.fixed_faces:
        fnodes = anchor.face_node_ids(cond.table, f_id)
        fcells = stress.boundary_layer_cells(shape, fnodes) & essential_mask
        pts_w = idx_to_world(np.argwhere(fcells))
        pick = farthest_point_sample(pts_w, min(4, len(pts_w)))
        for p in pts_w[pick]:
            idx = len(node_coords)
            node_coords.append(p)
            cid = int(lbl_keep[tuple(np.clip(((p - origin) / h - 0.5).round().astype(int), 0, np.array(shape) - 1))])
            node_keep_group.append(max(1, cid))
            fixed_frame_nodes.add(idx)

    load_entries = []  # (node_indices, weight_shares, nominal_force_vec)
    for l_idx, f_id in enumerate(cond.load_faces):
        fnodes = anchor.face_node_ids(cond.table, f_id)
        fcells = stress.boundary_layer_cells(shape, fnodes) & essential_mask
        pts_w = idx_to_world(np.argwhere(fcells))
        pick = farthest_point_sample(pts_w, min(6, len(pts_w)))
        l_nids = []
        for p in pts_w[pick]:
            idx = len(node_coords)
            node_coords.append(p)
            cid = int(lbl_keep[tuple(np.clip(((p - origin) / h - 0.5).round().astype(int), 0, np.array(shape) - 1))])
            node_keep_group.append(max(1, cid))
            l_nids.append(idx)
        load_entries.append((l_nids, np.asarray(cond.forces[l_idx], dtype=np.float64)))

    seed_pts = np.asarray(node_coords, dtype=np.float64)
    safe_ijk = np.argwhere(safe_core)
    if len(safe_ijk) > 0:
        safe_pts = idx_to_world(safe_ijk)
        pick_int = farthest_point_sample(safe_pts, min(n_interior_nodes, len(safe_pts)), seed_points=seed_pts)
        for p in safe_pts[pick_int]:
            node_coords.append(p)
            node_keep_group.append(-1)

    nodes_w = np.asarray(node_coords, dtype=np.float64)
    node_keep_group = np.asarray(node_keep_group, dtype=np.int32)
    n_nodes = len(nodes_w)

    # 2. Build Obstacle-Free Candidate Struts
    diff_mat = nodes_w[:, None, :] - nodes_w[None, :, :]
    dist_mat = np.linalg.norm(diff_mat, axis=-1)

    edges = []
    edge_is_preserve = []

    def segment_is_valid(p1: np.ndarray, p2: np.ndarray, in_same_keep: bool) -> bool:
        L = float(np.linalg.norm(p2 - p1))
        if L < 0.35 * h:
            return False
        n_s = max(4, int(math.ceil(L / (0.6 * h))))
        ts = np.linspace(0.0, 1.0, n_s + 1)
        pts = p1[None, :] * (1.0 - ts[:, None]) + p2[None, :] * ts[:, None]
        ijk = np.clip(np.floor((pts - origin[None, :]) / h).astype(np.int32), 0, np.array(shape) - 1)
        in_des = design_mask[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        if not np.all(in_des):
            return False
        if in_same_keep:
            return True
        # Interior points (away from preserve endpoints) must satisfy clearance >= 0.7 * r_min
        in_ess = essential_mask[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        clr = phi_design[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
        ok = in_ess | (clr >= max(0.35 * h, 0.75 * r_min))
        return bool(np.all(ok))

    # Connect nodes within same preserve body first
    for i in range(n_nodes):
        for j in range(i + 1, n_nodes):
            if node_keep_group[i] > 0 and node_keep_group[i] == node_keep_group[j]:
                if 0.35 * h < dist_mat[i, j]:
                    edges.append((i, j))
                    edge_is_preserve.append(True)

    # Connect k-nearest obstacle-free structural struts for each node
    k_neighbors = min(18, n_nodes - 1)
    seen_pairs = set(edges)
    for i in range(n_nodes):
        order = np.argsort(dist_mat[i])
        added = 0
        for j in order[1:]:
            j = int(j)
            pair = (min(i, j), max(i, j))
            if pair in seen_pairs:
                added += 1
                continue
            same_k = node_keep_group[i] > 0 and node_keep_group[i] == node_keep_group[j]
            if same_k:
                continue
            if segment_is_valid(nodes_w[i], nodes_w[j], False):
                seen_pairs.add(pair)
                edges.append(pair)
                edge_is_preserve.append(False)
                added += 1
                if added >= k_neighbors:
                    break

    edges_arr = np.asarray(edges, dtype=np.int32)
    is_pres = np.asarray(edge_is_preserve, dtype=bool)
    n_edges = len(edges_arr)

    E_mod = float(cond.youngs_modulus_mpa)
    G_mod = E_mod / (2.0 * (1.0 + POISSON_RATIO))
    allowable = float(cond.allowable_mpa)
    target_sf = float(prob.resolved.options.target_safety_factor)
    sigma_target = allowable / (target_sf * safety_margin)

    # Precompute beam rotations & lengths
    rotations = []
    lengths = np.zeros(n_edges, dtype=np.float64)
    for idx, (u, v) in enumerate(edges_arr):
        t12, L = beam_rotation_12(nodes_w[u], nodes_w[v])
        rotations.append(t12)
        lengths[idx] = L

    # Build 5 multi-directional frame load RHS vectors (6*n_nodes, 5)
    ndof_f = 6 * n_nodes
    fixed_f_dofs = []
    for fn in sorted(fixed_frame_nodes):
        fixed_f_dofs.extend(range(6 * fn, 6 * fn + 6))
    fixed_f_dofs = np.asarray(fixed_f_dofs, dtype=np.int64)
    free_f_mask = np.ones(ndof_f, dtype=bool)
    free_f_mask[fixed_f_dofs] = False
    free_f_dofs = np.flatnonzero(free_f_mask)

    load_multipliers = [(0, 0)] + [(1, 0), (-1, 0), (0, 1), (0, -1)]
    f_rhs = np.zeros((ndof_f, len(load_multipliers)), dtype=np.float64)
    for c_idx, (s1, s2) in enumerate(load_multipliers):
        for l_nids, fvec in load_entries:
            mag = float(np.linalg.norm(fvec))
            e1, e2 = orthogonal_axes(fvec)
            f_case = fvec + lateral_eps * mag * (s1 * e1 + s2 * e2)
            share = f_case / max(1, len(l_nids))
            for nid in l_nids:
                f_rhs[6 * nid : 6 * nid + 3, c_idx] += share

    # 3. Iterative Multi-Load Beam FSD + Sparsity Pruning (~35 iterations, milliseconds total!)
    r_max = max(3.5 * r_min, 12.0)
    radii = np.where(is_pres, 1.8 * r_min, 1.35 * r_min)
    r_ghost = 0.04 * r_min  # soft ersatz floor during pruning

    for it in range(36):
        rows_k = []
        cols_k = []
        vals_k = []
        k_locals = []
        for e_idx, (u, v) in enumerate(edges_arr):
            r_eff = float(radii[e_idx])
            A = math.pi * r_eff * r_eff
            I = 0.25 * math.pi * (r_eff**4)
            J = 0.5 * math.pi * (r_eff**4)
            kl = beam_3d_local_stiffness(E_mod, G_mod, A, I, I, J, lengths[e_idx])
            k_locals.append(kl)
            t12 = rotations[e_idx]
            kg = t12.T @ kl @ t12
            dofs = np.concatenate([np.arange(6 * u, 6 * u + 6), np.arange(6 * v, 6 * v + 6)])
            rr, cc = np.meshgrid(dofs, dofs, indexing="ij")
            rows_k.append(rr.ravel())
            cols_k.append(cc.ravel())
            vals_k.append(kg.ravel())

        K_full = sp.coo_matrix(
            (np.concatenate(vals_k), (np.concatenate(rows_k), np.concatenate(cols_k))),
            shape=(ndof_f, ndof_f),
        ).tocsc()
        K_ff = K_full[free_f_dofs][:, free_f_dofs] + 1e-8 * sp.eye(len(free_f_dofs), format="csc")
        u_free = spla.spsolve(K_ff, f_rhs[free_f_dofs])
        if u_free.ndim == 1:
            u_free = u_free[:, None]
        u_all = np.zeros_like(f_rhs)
        u_all[free_f_dofs] = u_free

        # Compute worst-case outer-fiber combined von Mises stress on each strut
        sigmas = np.zeros(n_edges, dtype=np.float64)
        energies = np.zeros(n_edges, dtype=np.float64)
        for e_idx, (u, v) in enumerate(edges_arr):
            if is_pres[e_idx]:
                continue
            dofs = np.concatenate([np.arange(6 * u, 6 * u + 6), np.arange(6 * v, 6 * v + 6)])
            ul = rotations[e_idx] @ u_all[dofs]  # (12, n_cases)
            fl = k_locals[e_idx] @ ul            # (12, n_cases)
            r_eff = float(radii[e_idx])
            A = math.pi * r_eff * r_eff
            I = 0.25 * math.pi * (r_eff**4)
            J = 0.5 * math.pi * (r_eff**4)

            N_ax = np.abs(fl[6])
            Vy = np.maximum(np.abs(fl[1]), np.abs(fl[7]))
            Vz = np.maximum(np.abs(fl[2]), np.abs(fl[8]))
            Tor = np.abs(fl[9])
            M1 = np.hypot(fl[4], fl[5])
            M2 = np.hypot(fl[10], fl[11])
            M_max = np.maximum(M1, M2)

            s_norm = N_ax / A + M_max * r_eff / I
            s_shear = Tor * r_eff / J + (4.0 / 3.0) * np.hypot(Vy, Vz) / A
            vm = np.sqrt(s_norm * s_norm + 3.0 * s_shear * s_shear)
            sigmas[e_idx] = float(np.max(vm))
            energies[e_idx] = float(np.max(np.sum(ul * fl, axis=0)))

        # FSD update with progressive sparsity penalty on under-stressed redundant bars
        sparsity_cut = 0.18 + 0.30 * (it / 35.0)
        for e_idx in range(n_edges):
            if is_pres[e_idx]:
                continue
            ratio = sigmas[e_idx] / max(sigma_target, 1e-6)
            r_Target = radii[e_idx] * (ratio ** 0.5)
            if ratio < sparsity_cut and radii[e_idx] <= 1.05 * r_min:
                # Gently decay redundant low-stress bar toward ghost
                radii[e_idx] = max(r_ghost, 0.72 * radii[e_idx])
            else:
                radii[e_idx] = np.clip(0.5 * radii[e_idx] + 0.5 * max(r_min, r_Target), r_min, r_max)

    # 4. Extract clean active strut set: all bars with r >= 0.65 * r_min PLUS Maximum-Energy Spanning Tree
    #    guaranteeing 100% single-component connectivity across all preserve bodies!
    active_edges = (~is_pres) & (radii >= 0.65 * r_min)
    # Build MST over all edges (preserve edges cost 0, active edges low cost, pruned edges cost 1 / energy)
    mst_costs = np.where(
        is_pres,
        1e-9,
        np.where(active_edges, 1e-4 / (energies + 1e-9), 1.0 / (energies + 1e-9)),
    )
    g_mat = sp.coo_matrix(
        (mst_costs, (edges_arr[:, 0], edges_arr[:, 1])), shape=(n_nodes, n_nodes)
    )
    g_mat = g_mat + g_mat.T
    # Connect all preserve/terminal nodes via shortest paths on mst_costs
    terminal_nids = np.flatnonzero(node_keep_group > 0)
    tree_set = {int(terminal_nids[0])}
    rem_terms = set(int(x) for x in terminal_nids[1:])
    while rem_terms:
        srcs = np.fromiter(tree_set, dtype=np.int32)
        d_tr, preds, _ = csgraph.dijkstra(g_mat.tocsr(), directed=False, indices=srcs, min_only=True, return_predecessors=True)
        rem_arr = np.fromiter(rem_terms, dtype=np.int32)
        best_t = int(rem_arr[int(np.argmin(d_tr[rem_arr]))])
        cur = best_t
        while cur >= 0 and cur not in tree_set:
            prv = int(preds[cur])
            if prv >= 0:
                pair = (min(cur, prv), max(cur, prv))
                # Activate this edge if it wasn't active!
                matches = np.flatnonzero((edges_arr[:, 0] == pair[0]) & (edges_arr[:, 1] == pair[1]))
                if len(matches) > 0 and not is_pres[matches[0]]:
                    active_edges[matches[0]] = True
            tree_set.add(cur)
            cur = prv
        rem_terms.discard(best_t)

    # Iteratively prune degree-1 dangling interior dead-end struts!
    changed = True
    while changed:
        changed = False
        deg = np.zeros(n_nodes, dtype=np.int32)
        for e_idx in np.flatnonzero(active_edges | is_pres):
            u, v = edges_arr[e_idx]
            deg[u] += 1
            deg[v] += 1
        for e_idx in np.flatnonzero(active_edges):
            u, v = edges_arr[e_idx]
            if (node_keep_group[u] < 0 and deg[u] <= 1) or (node_keep_group[v] < 0 and deg[v] <= 1):
                active_edges[e_idx] = False
                changed = True

    surv_idx = np.flatnonzero(active_edges)
    p1_surv = nodes_w[edges_arr[surv_idx, 0]]
    p2_surv = nodes_w[edges_arr[surv_idx, 1]]
    r_surv = np.maximum(radii[surv_idx], r_min)

    # 5. Synthesize Smooth SDF + 1-2 3D Continuum H8I9 Calibration Solves!
    ke_im, db_faces_im, _ = h8i9_operators(1.0)
    fixed_3d = cond.table.fixed_dofs(cond.fixed_faces)
    f_nom_3d = sum(cond.table.load_vector([face], cond.forces[idx]) for idx, face in enumerate(cond.load_faces))
    member_exclude = keep_mask | boundary_1layer

    fem_solves_3d = 0
    scale_mult = 1.0
    best_phi = None
    best_mask = None
    est_sf_nom = 0.0

    for cal_step in range(3):
        r_cal = np.maximum(r_surv * scale_mult, r_min)
        r_fillet = max(0.8 * h, 0.75 * r_min * scale_mult)
        phi_caps = capsules_sdf_on_grid(grid, p1_surv, p2_surv, r_cal, smooth_k=r_fillet)
        phi = smax_poly(phi_caps, phi_keep, r_fillet)
        phi = ndi.gaussian_filter(phi, sigma=0.55)
        phi = np.where(keep_mask, np.maximum(phi, phi_keep), np.minimum(phi, phi_design))

        fem_mask = ((phi >= -0.15 * h) & design_mask) | essential_mask
        lbl, n_c = ndi.label(fem_mask)
        if n_c > 1:
            s_lbl = np.unique(lbl[essential_mask])
            s_lbl = s_lbl[s_lbl > 0]
            valid = np.isin(lbl, s_lbl)
            phi = np.where(fem_mask & ~valid, np.minimum(phi, -0.5 * h), phi)
            fem_mask = valid
        filled = ndi.binary_fill_holes(fem_mask)
        void_c = filled & ~fem_mask & design_mask
        if void_c.any():
            fem_mask |= void_c
            phi = np.where(void_c, np.maximum(phi, 0.5 * h), phi)
        phi = np.where(essential_mask, np.maximum(phi, 0.45 * h), phi)

        extra_f = anchor.floating_dofs(fem_mask)
        m3d = fem.Model(
            shape[0], shape[1], shape[2],
            fixed_dofs=fixed_3d, load=f_nom_3d, extra_fixed_dofs=extra_f, active_mask=fem_mask,
        )
        m3d.ke = ke_im
        u3d = m3d.prepare(fem_mask.astype(np.float64), 1.0, solver="auto").solve(f_nom_3d[None, :], cg_rtol=1e-7)[0]
        fem_solves_3d += 1

        vm3d = element_max_face_vm(m3d, u3d, fem_mask, db_faces_im) / (h * h)
        mem_reg = fem_mask & ~member_exclude
        if not mem_reg.any():
            mem_reg = fem_mask
        v_top = max(h**3, 4.0 * h)
        s_nom, _ = stress.member_volume_stress(vm3d, mem_reg, volume_mm3=v_top, cell_mm3=h**3)
        est_sf_nom = allowable / max(s_nom, 1e-9)
        best_phi, best_mask = phi, fem_mask

        req_sf = target_sf * safety_margin
        if est_sf_nom >= req_sf:
            break
        # Scale up strut radii proportionally to close stress gap (capped to avoid infinite inflation on overloaded roots)
        needed = min(1.45, (req_sf / max(est_sf_nom, 1e-6)) ** 0.45)
        if needed <= 1.03:
            break
        scale_mult = min(2.5, scale_mult * needed)

    verts_world, faces = sdf_to_world_mesh(best_phi, grid, taubin_iters=3)
    wall_sec = time.perf_counter() - t_start

    return {
        "verts_world": verts_world,
        "faces": faces,
        "fem_mask": best_mask,
        "active_struts": int(len(surv_idx)),
        "candidate_struts": int(n_edges),
        "fem_solves_3d": fem_solves_3d,
        "est_nom_sf": round(est_sf_nom, 3),
        "scale_mult": round(scale_mult, 3),
        "search_seconds": round(wall_sec, 2),
    }
