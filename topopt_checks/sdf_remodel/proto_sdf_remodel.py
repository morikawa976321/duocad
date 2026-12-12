"""Prototype Paradigm B (v5): Core-Backbone Smooth SDF + Bi-Directional H8I9 Multi-Load Stress Remodeling.

Key architectural properties (eliminating all whack-a-mole loops by construction):
1. Physics: Wilson-Taylor Incompatible-Modes Hex (H8I9) + 6-face von Mises stress + 3-basis 360-deg cone load envelope.
   -> Eliminates thin-member bending blindness (no 2.4x safety-factor inflation needed) and builds off-axis break-resistance.
2. Optimization: Smooth continuous structural potential psi(x) updated bi-directionally (both growth & shrinkage)
   with void-halo stress diffusion over ~21 deterministic steps (0% wasted FEM solves; hot roots grow smooth fillets).
3. Geometry:
   - 26-connected Euclidean-weighted Steiner backbone + Taubin (lam|mu) graph-faired sub-voxel core skeleton/manifold
     queried via narrow-band cKDTree (eliminates 6-connected staircase zig-zags and pearl beading at any 3D angle).
   - Pinch-free tip resolution via O(N) EDT nearest-core projection + smooth fillet union `smax_poly(phi_struts, phi_keep, r_fillet)`.
   - Direct level=0.0 sub-voxel Marching Cubes on continuous SDF phi(x).
"""
from __future__ import annotations

import itertools
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import scipy.ndimage as ndi
import scipy.sparse as sp
import scipy.sparse.csgraph as csgraph
import scipy.sparse.linalg as spla
from scipy.spatial import cKDTree

SCRATCH_DIR = Path(__file__).resolve().parent
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

from bench_common import ProblemInstance, orthogonal_axes
from h8i9_fem import h8i9_operators
from duocad.topopt import acceptance, anchor, fem, final_check, mesh, stress


def exact_grid_sdf(mask: np.ndarray, h: float) -> np.ndarray:
    """Signed distance field (mm, >0 inside, <0 outside) crossing 0 at exact voxel half-cell interfaces."""
    m = np.asarray(mask, dtype=bool)
    if not m.any():
        return np.full(m.shape, -1e6, dtype=np.float64)
    if m.all():
        return np.full(m.shape, 1e6, dtype=np.float64)
    d_in = ndi.distance_transform_edt(m, sampling=h)
    d_out = ndi.distance_transform_edt(~m, sampling=h)
    return np.maximum(d_in - 0.5 * h, 0.0) - np.maximum(d_out - 0.5 * h, 0.0)


def smax_poly(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Polynomial smooth maximum (SDF smooth union for >0 inside convention) with fillet radius k > 0."""
    if k <= 1e-9:
        return np.maximum(a, b)
    diff = np.maximum(k - np.abs(a - b), 0.0)
    return np.maximum(a, b) + (diff * diff) / (4.0 * k)


class DesignGraph:
    """Precomputed 26-connected Euclidean-length-weighted adjacency graph over `design_mask`."""

    def __init__(self, design_mask: np.ndarray) -> None:
        self.design_mask = np.asarray(design_mask, dtype=bool)
        self.shape = self.design_mask.shape
        self.cells_zyx = np.argwhere(self.design_mask)
        self.n_nodes = len(self.cells_zyx)
        self.grid_to_id = np.full(self.shape, -1, dtype=np.int32)
        self.grid_to_id[self.design_mask] = np.arange(self.n_nodes, dtype=np.int32)

        u_list = []
        v_list = []
        len_list = []
        nx, ny, nz = self.shape
        for dx, dy, dz in itertools.product((-1, 0, 1), repeat=3):
            if (dx, dy, dz) <= (0, 0, 0):
                continue  # half-space of 13 undirected offset directions
            sx_a = slice(max(0, -dx), min(nx, nx - dx))
            sy_a = slice(max(0, -dy), min(ny, ny - dy))
            sz_a = slice(max(0, -dz), min(nz, nz - dz))
            sx_b = slice(max(0, dx), min(nx, nx + dx))
            sy_b = slice(max(0, dy), min(ny, ny + dy))
            sz_b = slice(max(0, dz), min(nz, nz + dz))

            id_a = self.grid_to_id[sx_a, sy_a, sz_a]
            id_b = self.grid_to_id[sx_b, sy_b, sz_b]
            both = (id_a >= 0) & (id_b >= 0)
            if not both.any():
                continue
            ua = id_a[both].ravel()
            vb = id_b[both].ravel()
            step_len = math.sqrt(float(dx * dx + dy * dy + dz * dz))
            u_list.append(ua)
            v_list.append(vb)
            len_list.append(np.full(ua.size, step_len, dtype=np.float64))

        self.edge_u = np.concatenate(u_list) if u_list else np.zeros(0, dtype=np.int32)
        self.edge_v = np.concatenate(v_list) if v_list else np.zeros(0, dtype=np.int32)
        self.edge_len = np.concatenate(len_list) if len_list else np.zeros(0, dtype=np.float64)

    def steiner_backbone(
        self,
        psi: np.ndarray,
        safe_core: np.ndarray,
        phi_design: np.ndarray,
        h: float,
        terminal_groups: list[np.ndarray],
    ) -> np.ndarray:
        """Connect all terminal groups along high-psi centered geodesics inside safe_core."""
        if len(terminal_groups) <= 1:
            out = np.zeros(self.shape, dtype=bool)
            if terminal_groups and len(terminal_groups[0]) > 0:
                pts = self.cells_zyx[terminal_groups[0][:1]]
                out[pts[:, 0], pts[:, 1], pts[:, 2]] = True
            return out

        psi_flat = np.asarray(psi, dtype=np.float64)[self.design_mask]
        p_max = float(np.percentile(psi_flat, 99.0)) if psi_flat.size else 1.0
        p_norm = np.clip(psi_flat / max(p_max, 1e-12), 1e-3, 10.0)
        safe_flat = np.asarray(safe_core, dtype=bool)[self.design_mask]
        phi_d_flat = np.maximum(np.asarray(phi_design, dtype=np.float64)[self.design_mask] / h, 0.0)

        # Gentle medial-axis centering tie-breaker prevents zig-zagging between left/right plate faces
        center_bias = 1.0 + 0.12 / (1.0 + phi_d_flat * phi_d_flat)
        node_cost = (1.0 / (p_norm * p_norm + 1e-3)) * center_bias * np.where(safe_flat, 1.0, 40.0)
        w = 0.5 * (node_cost[self.edge_u] + node_cost[self.edge_v]) * self.edge_len
        rows = np.concatenate([self.edge_u, self.edge_v])
        cols = np.concatenate([self.edge_v, self.edge_u])
        weights = np.concatenate([w, w])
        adj = sp.csr_matrix((weights, (rows, cols)), shape=(self.n_nodes, self.n_nodes))

        tree_nodes = set(int(x) for x in terminal_groups[0])
        remaining = [set(int(x) for x in g) for g in terminal_groups[1:] if len(g) > 0]
        path_nodes: set[int] = set()

        while remaining:
            sources = np.fromiter(tree_nodes, dtype=np.int32)
            dist, predecessors, _ = csgraph.dijkstra(
                adj, directed=False, indices=sources, min_only=True, return_predecessors=True
            )
            best_g_idx = -1
            best_target = -1
            best_dist = float("inf")
            for gi, grp in enumerate(remaining):
                arr = np.fromiter(grp, dtype=np.int32)
                d_grp = dist[arr]
                min_pos = int(np.argmin(d_grp))
                if float(d_grp[min_pos]) < best_dist:
                    best_dist = float(d_grp[min_pos])
                    best_g_idx = gi
                    best_target = int(arr[min_pos])

            if best_g_idx < 0 or not math.isfinite(best_dist):
                break

            curr = best_target
            while curr >= 0:
                path_nodes.add(curr)
                if curr in tree_nodes:
                    break
                tree_nodes.add(curr)
                curr = int(predecessors[curr])

            tree_nodes.update(remaining.pop(best_g_idx))

        backbone = np.zeros(self.shape, dtype=bool)
        if path_nodes:
            idx_arr = np.fromiter(path_nodes, dtype=np.int32)
            pts = self.cells_zyx[idx_arr]
            backbone[pts[:, 0], pts[:, 1], pts[:, 2]] = True
        return backbone


def resolve_core_pinches(
    core: np.ndarray,
    backbone: np.ndarray,
    safe_core: np.ndarray,
    r_min: float,
    h: float,
) -> np.ndarray:
    """Detect and eliminate near-kissing core tips (which would form thin lens necks < 2*r_min)
    using exact Euclidean nearest-core projection in O(N) time.
    """
    if not core.any():
        return core
    c = core.copy()
    d_core, nearest = ndi.distance_transform_edt(~c, sampling=h, return_indices=True)
    solid_zone = d_core <= (r_min + 0.35 * h)

    jump_sq_thresh = (2.35) ** 2
    pinch_pairs = []
    for axis in range(3):
        sl_a = [slice(None)] * 3
        sl_b = [slice(None)] * 3
        sl_a[axis] = slice(None, -1)
        sl_b[axis] = slice(1, None)
        both = solid_zone[tuple(sl_a)] & solid_zone[tuple(sl_b)]
        if not both.any():
            continue
        na = nearest[(slice(None),) + tuple(sl_a)][:, both]
        nb = nearest[(slice(None),) + tuple(sl_b)][:, both]
        diff_sq = np.sum((na - nb) ** 2, axis=0)
        far = diff_sq > jump_sq_thresh
        if far.any():
            pairs = np.stack([na[:, far].T, nb[:, far].T], axis=1)
            pinch_pairs.append(pairs)

    if not pinch_pairs:
        return c

    all_pairs = np.concatenate(pinch_pairs, axis=0)
    mids = (all_pairs[:, 0, :] + all_pairs[:, 1, :]) // 2
    _, uniq_idx = np.unique(mids, axis=0, return_index=True)
    rad_cells = int(math.ceil(r_min / h)) + 2
    struct26 = ndi.generate_binary_structure(3, 3)

    for idx in uniq_idx[:200]:
        p = all_pairs[idx, 0]
        q = all_pairs[idx, 1]
        lo = np.maximum(np.minimum(p, q) - rad_cells, 0)
        hi = np.minimum(np.maximum(p, q) + rad_cells + 1, c.shape)
        sub = c[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
        lbl, _ = ndi.label(sub, structure=struct26)
        lp = lbl[p[0] - lo[0], p[1] - lo[1], p[2] - lo[2]]
        lq = lbl[q[0] - lo[0], q[1] - lo[1], q[2] - lo[2]]
        if lp > 0 and lq > 0 and lp != lq:
            n_steps = int(np.max(np.abs(q - p))) + 1
            ts = np.linspace(0.0, 1.0, n_steps + 1)
            seg = np.rint(p[None, :] * (1.0 - ts[:, None]) + q[None, :] * ts[:, None]).astype(np.int32)
            if np.all(safe_core[seg[:, 0], seg[:, 1], seg[:, 2]]):
                c[seg[:, 0], seg[:, 1], seg[:, 2]] = True
            else:
                sub_bb = backbone[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
                if not bool((sub_bb & (lbl == lp)).any()):
                    sub[lbl == lp] &= sub_bb[lbl == lp]
                if not bool((sub_bb & (lbl == lq)).any()):
                    sub[lbl == lq] &= sub_bb[lbl == lq]
                c[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = sub
    return c


def faired_core_sdf(
    core: np.ndarray,
    design_mask: np.ndarray,
    phi_design: np.ndarray,
    essential_mask: np.ndarray,
    min_clearance_mm: float,
    r_tube: float,
    h: float,
    *,
    n_taubin: int = 12,
) -> np.ndarray:
    """Relax the entire 26-connected core skeleton/cloud into a smooth sub-voxel manifold via Taubin graph fairing,
    subdivide edges, and evaluate exact narrow-band Euclidean SDF (r_tube - d_core) via cKDTree!
    """
    out = np.full(core.shape, -1e6, dtype=np.float64)
    if not core.any():
        return out

    pts_ijk = np.argwhere(core)
    k_pts = len(pts_ijk)
    pts = pts_ijk.astype(np.float64)
    pinned = essential_mask[pts_ijk[:, 0], pts_ijk[:, 1], pts_ijk[:, 2]]

    # Build 26-connected neighbor graph (Euclidean distance <= sqrt(3) + eps = 1.75 cells)
    tree0 = cKDTree(pts)
    pairs = tree0.query_pairs(r=1.75, output_type="ndarray")

    if len(pairs) > 0 and k_pts > 2:
        u = pairs[:, 0]
        v = pairs[:, 1]
        rows = np.concatenate([u, v])
        cols = np.concatenate([v, u])
        adj = sp.coo_matrix((np.ones(len(rows), dtype=np.float64), (rows, cols)), shape=(k_pts, k_pts)).tocsr()
        deg = np.asarray(adj.sum(axis=1)).ravel()
        inv_deg = np.where(deg > 0, 1.0 / np.maximum(deg, 1.0), 0.0)
        lap = sp.diags(inv_deg) @ adj - sp.eye(k_pts, format="csr")

        hi_bound = np.asarray(core.shape, dtype=np.float64) - 1.0
        phi_init = ndi.map_coordinates(phi_design, pts.T, order=1, mode="nearest")
        lam, mu = 0.45, -0.47
        for _ in range(n_taubin):
            for step_w in (lam, mu):
                cand = np.clip(pts + step_w * (lap @ pts), 0.0, hi_bound)
                phi_cand = ndi.map_coordinates(phi_design, cand.T, order=1, mode="nearest")
                ok = (~pinned) & ((phi_cand >= min_clearance_mm) | (phi_cand >= phi_init))
                pts = np.where(ok[:, None], cand, pts)

        # Subdivide every 26-connected edge into 4 sub-segments (spacing <= 0.43*h) for pearl-free tubes!
        p_u = pts[u]
        p_v = pts[v]
        dense_pts = np.vstack(
            [
                pts,
                0.75 * p_u + 0.25 * p_v,
                0.50 * p_u + 0.50 * p_v,
                0.25 * p_u + 0.75 * p_v,
            ]
        )
    else:
        dense_pts = pts

    band_cells = int(math.ceil((r_tube + 3.0 * h) / h)) + 2
    d_rough = ndi.distance_transform_edt(~core)
    band_mask = design_mask & (d_rough <= band_cells)
    q_ijk = np.argwhere(band_mask)
    if len(q_ijk) == 0:
        return out

    d_mm, _ = cKDTree(dense_pts * h).query(q_ijk.astype(np.float64) * h, k=1, workers=-1)
    out[q_ijk[:, 0], q_ijk[:, 1], q_ijk[:, 2]] = r_tube - d_mm
    return out


def core_to_sdf_and_mask(
    core: np.ndarray,
    keep_mask: np.ndarray,
    essential_mask: np.ndarray,
    design_mask: np.ndarray,
    phi_design: np.ndarray,
    phi_keep: np.ndarray,
    min_clearance_mm: float,
    r_min: float,
    h: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Build smooth filleted continuous SDF phi (>0 inside) and crisp single-component void-free FEM mask."""
    sigma_cells = 0.65
    comp = ((sigma_cells * h) ** 2) / max(2.0 * r_min, h) * 0.45
    r_tube = r_min + comp

    phi_struts = faired_core_sdf(
        core, design_mask, phi_design, essential_mask, min_clearance_mm, r_tube, h
    )

    # Smooth fillet union between struts and preserve bodies (eliminates root stress concentration!)
    r_fillet = max(0.85 * h, 0.72 * r_min)
    phi = smax_poly(phi_struts, phi_keep, r_fillet)

    # Smooth grid staircasing in SDF space
    phi = ndi.gaussian_filter(phi, sigma=sigma_cells)

    # Constrain non-keep region to design_mask while preserving keep bodies
    phi = np.where(keep_mask, np.maximum(phi, phi_keep), np.minimum(phi, phi_design))

    # Enforce single 6-connected component touching essential_mask and fill any closed internal voids
    fem_mask = ((phi >= -0.15 * h) & design_mask) | essential_mask
    lbl, n_comp = ndi.label(fem_mask)
    if n_comp > 1:
        seed_labels = np.unique(lbl[essential_mask])
        seed_labels = seed_labels[seed_labels > 0]
        valid = np.isin(lbl, seed_labels)
        dropped = fem_mask & ~valid
        fem_mask = valid
        phi = np.where(dropped, np.minimum(phi, -0.5 * h), phi)

    filled = ndi.binary_fill_holes(fem_mask)
    void_cells = filled & ~fem_mask & design_mask
    if void_cells.any():
        fem_mask |= void_cells
        phi = np.where(void_cells, np.maximum(phi, 0.5 * h), phi)

    phi = np.where(essential_mask, np.maximum(phi, 0.45 * h), phi)

    # Guarantee level=0.0 isosurface has 1 single connected solid and 0 internal cavities!
    pos = phi > 0.0
    lbl_p, n_cp = ndi.label(pos)
    if n_cp > 1:
        p_seeds = np.unique(lbl_p[essential_mask])
        p_seeds = p_seeds[p_seeds > 0]
        valid_p = np.isin(lbl_p, p_seeds)
        phi = np.where(pos & ~valid_p, -0.25 * h, phi)
        pos = valid_p
    filled_p = ndi.binary_fill_holes(pos)
    cav_p = filled_p & ~pos & design_mask
    if cav_p.any():
        phi = np.where(cav_p, 0.25 * h, phi)
        fem_mask |= cav_p

    return phi, fem_mask


def sdf_to_world_mesh(phi: np.ndarray, grid, *, taubin_iters: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """Extract sub-voxel level=0.0 surface from continuous SDF phi (>0 inside) and convert to world mm."""
    h = float(grid.spacing)
    phi_padded = np.pad(phi, 1, mode="constant", constant_values=-float(h))
    verts, faces, _ = mesh.run_marching_cubes(phi_padded, level=0.0, pad_width=1)
    if taubin_iters > 0:
        verts = mesh.taubin_smooth(verts, faces, lam=0.33, mu=-0.35, n_iter=taubin_iters)
    verts_world = np.asarray(grid.origin, dtype=np.float64) + verts * h
    return verts_world, faces


@dataclass
class RemodelCandidate:
    step: int
    vol_fraction: float
    fem_cells: int
    fem_volume_mm3: float
    est_nominal_sf: float
    est_robust_sf: float
    specific_strength: float
    phi: np.ndarray
    fem_mask: np.ndarray


def run_sdf_remodel(
    prob: ProblemInstance,
    *,
    n_steps: int = 18,
    polish_steps: int = 3,
    lateral_eps: float = 0.15,
    safety_margin: float = 1.15,
) -> dict:
    """Run Core-Backbone Smooth SDF + Bi-Directional Stress Remodeling."""
    t_start = time.perf_counter()
    space = prob.prepared.space
    cond = prob.prepared.conditions
    grid = space.grid
    h = float(grid.spacing)
    shape = grid.shape
    design_mask = np.asarray(space.mask, dtype=bool)
    keep_mask = (
        np.asarray(cond.keep_cells, dtype=bool) & design_mask
        if cond.keep_cells is not None
        else np.zeros(shape, dtype=bool)
    )

    w_min = float(prob.resolved.min_width.requested_mm)
    r_min = 0.5 * w_min

    # Ensure all anchor nodes are supported by essential_mask
    all_cond_faces = tuple(cond.fixed_faces) + tuple(cond.load_faces)
    face_node_lists = [anchor.face_node_ids(cond.table, f) for f in all_cond_faces]
    all_anchor_nodes = np.concatenate(face_node_lists) if face_node_lists else np.zeros(0, dtype=np.int64)
    boundary_1layer = stress.boundary_layer_cells(shape, all_anchor_nodes) & design_mask

    essential_mask = keep_mask.copy()
    active_on_keep = acceptance.active_nodes(essential_mask).ravel()
    uncovered = [n for n in all_anchor_nodes if not active_on_keep[n]]
    if uncovered:
        essential_mask |= stress.boundary_layer_cells(shape, np.asarray(uncovered, dtype=np.int64)) & design_mask

    # Exact grid SDFs for design_mask and essential_mask (guarantees M overlaps P cleanly across manifold3d boolean!)
    phi_design = exact_grid_sdf(design_mask, h)
    phi_keep = exact_grid_sdf(essential_mask, h)

    min_clearance_mm = max(0.45 * h, r_min - 0.15 * h)
    safe_core = (phi_design >= min_clearance_mm) | essential_mask
    safe_non_keep = safe_core & ~essential_mask

    # Allow core chords to anchor 1..2 layers into the interior attachment interface of preserve blocks
    # (where phi_design >= min_clearance_mm guarantees zero protrusion outside outer preserve faces!)
    dist_into_keep = ndi.distance_transform_edt(essential_mask, sampling=h)
    keep_attach_collar = (
        essential_mask
        & (dist_into_keep <= max(1.6 * h, 0.65 * r_min))
        & (phi_design >= min_clearance_mm)
    )
    core_domain = safe_non_keep | keep_attach_collar

    # Build terminal groups for Steiner backbone
    graph = DesignGraph(design_mask)
    terminal_groups = []
    lbl_keep, n_keep_comp = ndi.label(essential_mask)
    for cid in range(1, n_keep_comp + 1):
        ids = graph.grid_to_id[lbl_keep == cid]
        ids = ids[ids >= 0]
        if ids.size > 0:
            terminal_groups.append(ids)
    for fnodes in face_node_lists:
        fcells = stress.boundary_layer_cells(shape, fnodes) & essential_mask
        ids = graph.grid_to_id[fcells]
        ids = ids[ids >= 0]
        if ids.size > 0:
            terminal_groups.append(ids)

    ke_im, db_faces_im, _ = h8i9_operators(1.0)
    fixed_dofs = cond.table.fixed_dofs(cond.fixed_faces)

    def _make_rhs(forces_seq):
        return sum(cond.table.load_vector([face], forces_seq[idx]) for idx, face in enumerate(cond.load_faces))

    f_nom = _make_rhs(cond.forces)
    basis_rhs = [f_nom]
    if lateral_eps > 0.0:
        f_e1_seq = []
        f_e2_seq = []
        for fvec in cond.forces:
            fv = np.asarray(fvec, dtype=float)
            mag = float(np.linalg.norm(fv))
            e1, e2 = orthogonal_axes(fv)
            f_e1_seq.append(tuple(float(x) for x in (mag * e1)))
            f_e2_seq.append(tuple(float(x) for x in (mag * e2)))
        basis_rhs.append(_make_rhs(tuple(f_e1_seq)))
        basis_rhs.append(_make_rhs(tuple(f_e2_seq)))
    rhs_matrix = np.stack(basis_rhs, axis=0)

    cone_angles = [0.25 * math.pi * k for k in range(8)]
    member_exclude = keep_mask | boundary_1layer
    allowable = float(cond.allowable_mpa)
    target_sf = float(prob.resolved.options.target_safety_factor)
    req_sf = target_sf * safety_margin

    psi = np.where(design_mask, 1.0, 0.0)
    candidates: list[RemodelCandidate] = []
    fem_solves = 0
    struct26 = ndi.generate_binary_structure(3, 3)

    def exposed_face_mask_6(active: np.ndarray) -> np.ndarray:
        padded = np.pad(active, 1, mode="constant", constant_values=False)
        return np.stack(
            [
                ~padded[:-2, 1:-1, 1:-1],
                ~padded[2:, 1:-1, 1:-1],
                ~padded[1:-1, :-2, 1:-1],
                ~padded[1:-1, 2:, 1:-1],
                ~padded[1:-1, 1:-1, :-2],
                ~padded[1:-1, 1:-1, 2:],
            ],
            axis=-1,
        )

    def solve_and_update(fem_mask: np.ndarray, psi_cur: np.ndarray, beta: float = 0.55):
        nonlocal fem_solves
        extra_fixed = anchor.floating_dofs(fem_mask)
        m = fem.Model(
            shape[0], shape[1], shape[2],
            fixed_dofs=fixed_dofs,
            load=rhs_matrix[0],
            extra_fixed_dofs=extra_fixed,
            active_mask=fem_mask,
        )
        m.ke = ke_im
        rho = fem_mask.astype(np.float64)
        chosen_solver = "direct" if 0 < int(m.free.size) <= 28_000 else "cg"
        prep = m.prepare(rho, 1.0, solver=chosen_solver)
        if prep.solver == "direct":
            ff_mat = rhs_matrix[:, m.free].T
            u_free_mat = spla.spsolve(prep.kf.tocsc(), ff_mat)
            if u_free_mat.ndim == 1:
                u_free_mat = u_free_mat[:, None]
            u_basis = np.zeros((len(rhs_matrix), m.ndof), dtype=np.float64)
            u_basis[:, m.free] = u_free_mat.T
        else:
            u_basis = prep.solve(rhs_matrix, cg_rtol=1e-7)
        fem_solves += 1

        stress_factor = 1.0 / (h * h)
        active_flat = np.flatnonzero(fem_mask.ravel())
        exp_6 = exposed_face_mask_6(fem_mask).reshape(-1, 6)[active_flat]

        db36 = db_faces_im.reshape(36, 24).T
        t_nom = (u_basis[0][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
        vm_faces_nom = stress.von_mises(t_nom)

        vm_nom = np.zeros(m.nele, dtype=np.float64)
        vm_nom[active_flat] = vm_faces_nom.max(axis=1)
        vm_nom = vm_nom.reshape(shape)

        vm_faces_env = vm_faces_nom.copy()
        if len(u_basis) == 3:
            t_e1 = (u_basis[1][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
            t_e2 = (u_basis[2][m.edof[active_flat]] @ db36).reshape(-1, 6, 6) * stress_factor
            for ang in cone_angles:
                t_cone = t_nom + lateral_eps * (math.cos(ang) * t_e1 + math.sin(ang) * t_e2)
                vm_faces_env = np.maximum(vm_faces_env, stress.von_mises(t_cone))

        vm_max_env = np.zeros(m.nele, dtype=np.float64)
        vm_max_env[active_flat] = vm_faces_env.max(axis=1)
        vm_max_env = vm_max_env.reshape(shape)

        mem_reg = fem_mask & ~member_exclude
        if not mem_reg.any():
            mem_reg = fem_mask
        mem_on_act = mem_reg.ravel()[active_flat]
        exp_mem = exp_6[mem_on_act]
        nom_exp_vals = vm_faces_nom[mem_on_act][exp_mem]
        env_exp_vals = vm_faces_env[mem_on_act][exp_mem]

        penalty = final_check.coarse_penalty(h)
        if nom_exp_vals.size > 0:
            s_nom = final_check.top_area_value(nom_exp_vals, final_check.TOP_AREA_MM2, h) * penalty
            s_rob = final_check.top_area_value(env_exp_vals, final_check.TOP_AREA_MM2, h) * penalty
        else:
            s_nom = float(vm_nom[mem_reg].max()) * penalty
            s_rob = float(vm_max_env[mem_reg].max()) * penalty
        est_sf_nom = allowable / max(s_nom, 1e-9)
        est_sf_rob = allowable / max(s_rob, 1e-9)

        mem_cap = float(np.percentile(vm_max_env[mem_reg], 99.5)) * 1.25 if mem_reg.any() else 1.0
        stim_active = np.minimum(vm_max_env, max(mem_cap, 1e-6))
        stim_active = 0.7 * stim_active + 0.3 * np.minimum(vm_nom, max(mem_cap, 1e-6))

        d_to_act, act_idx = ndi.distance_transform_edt(~fem_mask, sampling=h, return_indices=True)
        nearest_stim = stim_active[act_idx[0], act_idx[1], act_idx[2]]
        decay = np.exp(-0.5 * (d_to_act / max(0.80 * r_min, h)) ** 2)
        stim_extended = np.where(fem_mask, stim_active, nearest_stim * decay * 0.85)
        stim_smooth = ndi.gaussian_filter(stim_extended, sigma=max(1.30, 0.75 * r_min / h))
        stim_smooth = np.where(design_mask, stim_smooth, 0.0)

        ref_scale = float(np.percentile(stim_smooth[fem_mask], 90.0)) if fem_mask.any() else 1.0
        stim_norm = stim_smooth / max(ref_scale, 1e-12)

        psi_next = (1.0 - beta) * psi_cur + beta * (stim_norm ** 0.85)
        psi_next = np.where(design_mask, np.maximum(psi_next, 1e-4), 0.0)
        return psi_next, est_sf_nom, est_sf_rob

    # Step 0: initial opened domain evaluation (use raw EDT on full domain for fast 1st step)
    bb0 = graph.steiner_backbone(psi, safe_core, phi_design, h, terminal_groups)
    c0 = core_domain | bb0
    phi0, mask0 = core_to_sdf_and_mask(
        c0, keep_mask, essential_mask, design_mask, phi_design, phi_keep, min_clearance_mm, r_min, h
    )
    psi, sf_nom0, sf_rob0 = solve_and_update(mask0, psi, beta=0.80)
    vol0 = float(mask0.sum()) * (h**3)
    candidates.append(
        RemodelCandidate(
            step=0, vol_fraction=1.0, fem_cells=int(mask0.sum()), fem_volume_mm3=vol0,
            est_nominal_sf=sf_nom0, est_robust_sf=sf_rob0,
            specific_strength=sf_rob0 / (vol0 / 1000.0), phi=phi0, fem_mask=mask0,
        )
    )

    effective_req_sf = req_sf if sf_nom0 >= req_sf else 0.90 * sf_nom0
    c_frac = 0.36
    total_iters = n_steps + polish_steps

    for step_idx in range(1, total_iters + 1):
        prev_sf = candidates[-1].est_nominal_sf
        if step_idx > 1:
            if prev_sf >= effective_req_sf:
                ratio = max(0.70, (effective_req_sf / max(prev_sf, 1e-6)) ** 0.42)
                ratio = min(ratio, 0.92)
                c_frac = max(0.0, c_frac * ratio - 0.0015)
            else:
                grow = min(1.30, (effective_req_sf / max(prev_sf, 1e-6)) ** 0.35)
                c_frac = min(0.75, max(c_frac * grow, c_frac + 0.006))

        backbone = graph.steiner_backbone(psi, safe_core, phi_design, h, terminal_groups)
        if c_frac <= 0.0 or not safe_non_keep.any():
            core = backbone.copy()
        else:
            pool_vals = psi[safe_non_keep]
            tau = float(np.quantile(pool_vals, max(0.0, min(1.0, 1.0 - c_frac))))
            raw_core = ((psi >= tau) & core_domain) | backbone
            raw_core = (ndi.binary_closing(raw_core, structure=struct26) & (core_domain | backbone)) | backbone
            lbl_c, n_cc = ndi.label(raw_core | essential_mask, structure=struct26)
            if n_cc > 1:
                bb_lbls = np.unique(lbl_c[backbone | essential_mask])
                bb_lbls = bb_lbls[bb_lbls > 0]
                core = np.isin(lbl_c, bb_lbls) & raw_core
            else:
                core = raw_core
            core = resolve_core_pinches(core, backbone, safe_core, r_min, h)

        phi_t, mask_t = core_to_sdf_and_mask(
            core, keep_mask, essential_mask, design_mask, phi_design, phi_keep, min_clearance_mm, r_min, h
        )
        beta_t = 0.55 if step_idx <= n_steps else 0.40
        psi, sf_nom, sf_rob = solve_and_update(mask_t, psi, beta_t)
        vol_t = float(mask_t.sum()) * (h**3)
        candidates.append(
            RemodelCandidate(
                step=step_idx,
                vol_fraction=float(c_frac),
                fem_cells=int(mask_t.sum()),
                fem_volume_mm3=vol_t,
                est_nominal_sf=sf_nom,
                est_robust_sf=sf_rob,
                specific_strength=sf_rob / (vol_t / 1000.0),
                phi=phi_t,
                fem_mask=mask_t,
            )
        )

    feasible = [c for c in candidates if c.est_nominal_sf >= req_sf]
    selection_mode = "target_sf_met"
    if feasible:
        best_polished = min(feasible, key=lambda c: c.fem_volume_mm3)
    else:
        feasible_raw = [c for c in candidates if c.est_nominal_sf >= target_sf]
        if feasible_raw:
            best_polished = min(feasible_raw, key=lambda c: c.fem_volume_mm3)
            selection_mode = "target_sf_tight"
        else:
            max_sf = max(c.est_nominal_sf for c in candidates)
            near_peak = [c for c in candidates if c.est_nominal_sf >= 0.88 * max_sf]
            best_polished = max(near_peak, key=lambda c: c.specific_strength)
            selection_mode = "pareto_knee_overload_fallback"

    verts_world, faces = sdf_to_world_mesh(best_polished.phi, grid, taubin_iters=3)
    wall_sec = time.perf_counter() - t_start

    return {
        "verts_world": verts_world,
        "faces": faces,
        "fem_mask": best_polished.fem_mask,
        "chosen": best_polished,
        "selection_mode": selection_mode,
        "fem_solves": fem_solves,
        "search_seconds": round(wall_sec, 2),
        "trajectory_summary": [
            {
                "step": c.step,
                "core_frac": round(c.vol_fraction, 4),
                "fem_vol_mm3": round(c.fem_volume_mm3, 1),
                "est_nom_sf": round(c.est_nominal_sf, 3),
                "est_rob_sf": round(c.est_robust_sf, 3),
            }
            for c in candidates
        ],
    }
