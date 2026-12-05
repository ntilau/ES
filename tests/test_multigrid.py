"""Tests for the p-multigrid preconditioner and iterative solve helpers.

The hierarchy is algebraic: coarse levels are prefixes of the global DOF
ordering and their operators are principal submatrices of the fine one.  The
tests pin that nesting, the V-cycle's linearity and smoothing properties, and
the direct-fallback contract of :func:`~fes.core.multigrid.solve_linear_system`.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
import pytest
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from fes.core.assemblers import (
    assemble_em_e_qs,
    assemble_em_e_qs_3d,
    assemble_em_ez_fd,
)
from fes.core.assemblers.em_e_fd import (
    _assemble_bulk,
    _full_symmetric,
    assemble_em_e_fd,
)
from fes.core.assemblers.em_ez_fd import _assemble_volume
from fes.core.dof import scalar_dof_count, vector_dof_count
from fes.core.multigrid import (
    PMultigridPreconditioner,
    SolverOptions,
    default_level_orders,
    direct_solve,
    jacobi_preconditioner,
    mixed_level_indices,
    mixed_level_orders,
    nested_level_indices,
    solve_cg,
    solve_gmres,
    solve_linear_system,
)
from fes.mesh.mesh2d import Mesh2D
from fes.mesh.mesh3d import Mesh3D
from fes.mesh.poly_header import Boundary, Solid

_TET_EDGES = np.array(
    [[1, 2], [0, 3], [0, 1], [2, 4], [1, 4], [0, 2], [1, 3], [0, 4], [2, 3]],
    dtype=np.int64,
)
_TET_FACES = np.array(
    [
        [1, 2, 3],
        [0, 1, 4],
        [0, 2, 4],
        [1, 2, 4],
        [0, 1, 3],
        [0, 2, 3],
        [0, 1, 2],
    ],
    dtype=np.int64,
)


def _tet_pair() -> Mesh3D:
    """Two tetrahedra sharing face ``(0, 1, 2)``."""
    nodes = np.zeros((5, 3))
    nodes[1] = (1.0, 0.0, 0.0)
    nodes[2] = (0.0, 1.0, 0.0)
    nodes[3] = (0.0, 0.0, 1.0)
    nodes[4] = (0.0, 0.0, -1.0)
    mesh = Mesh3D(
        nodes=nodes,
        tetras=np.array([[0, 1, 2, 3], [0, 1, 2, 4]], dtype=np.int64),
        tet_labels=np.zeros(2, dtype=np.int64),
        edges=_TET_EDGES.copy(),
        edge_labels=np.zeros(9, dtype=np.int64),
        faces=_TET_FACES.copy(),
        face_labels=np.zeros(7, dtype=np.int64),
    )
    mesh.normalize_order()
    mesh.build_tet_connectivity()
    return mesh


def _square_mesh() -> Mesh2D:
    """A unit square split into two triangles."""
    mesh = Mesh2D(
        nodes=np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0]]
        ),
        faces=np.array([[0, 1, 2], [1, 2, 3]]),
        face_labels=np.ones(2, dtype=np.int64),
        edges=np.array([[0, 1], [1, 3], [2, 3], [0, 2]]),
        edge_labels=np.zeros(4, dtype=np.uint64),
        n_boundary_edges=4,
    )
    mesh.normalize_order()
    mesh.build_2d_edge_connectivity()
    return mesh


def _triangle_mesh() -> Mesh2D:
    """One triangle with a PerfectE boundary on edge 0-1."""
    nodes = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    edges = np.array([[0, 1], [0, 2], [1, 2]], dtype=np.int64)
    return Mesh2D(
        nodes=nodes,
        faces=np.array([[0, 1, 2]], dtype=np.int64),
        face_labels=np.zeros(1, dtype=np.int64),
        edges=edges,
        edge_labels=np.array([1, 2, 3], dtype=np.uint64),
        materials={0: Solid(name="m", epsr=1.0, label=0)},
        boundaries=[Boundary(name="A", label=1, type="PerfectE")],
        n_boundary_edges=3,
    )


def _grid_mesh() -> Mesh3D:
    """2x2x2 grid of cubes: ``phi = x`` between the x=0 and x=1 faces."""
    nodes = np.array(
        [(ix / 2, iy / 2, iz / 2)
         for ix in range(3) for iy in range(3) for iz in range(3)],
        dtype=float,
    )

    def nid(ix: int, iy: int, iz: int) -> int:
        return ix * 9 + iy * 3 + iz

    local = np.array([
        [0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
        [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1],
    ], dtype=float)
    tets_local = np.array([
        [0, 1, 2, 6], [0, 2, 3, 6], [0, 4, 5, 6],
        [0, 4, 5, 7], [0, 3, 7, 6], [0, 1, 5, 6],
    ])
    tets = []
    triangles = []
    for cx in range(2):
        for cy in range(2):
            for cz in range(2):
                base = [nid(cx + int(d[0]), cy + int(d[1]), cz + int(d[2]))
                        for d in local]
                for choice in tets_local:
                    corner = [base[int(i)] for i in choice]
                    tets.append(corner)
                    for face in ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)):
                        triangles.append(tuple(corner[int(i)] for i in face))

    counts = Counter(tuple(sorted(face)) for face in triangles)
    boundary = [face for face, n in counts.items() if n == 1]
    faces = np.array(boundary, dtype=np.int64)
    labels = np.zeros(len(faces), dtype=np.int64)
    for i, face in enumerate(boundary):
        xs = nodes[list(face), 0]
        labels[i] = 10 if np.all(xs == 0.0) else (11 if np.all(xs == 1.0) else 0)

    mesh = Mesh3D(
        nodes=nodes,
        tetras=np.array(tets, dtype=np.int64),
        tet_labels=np.ones(len(tets), dtype=np.int64),
        edges=np.zeros((0, 2), dtype=np.int64),
        edge_labels=np.zeros(0, dtype=np.int64),
        faces=faces,
        face_labels=labels,
        materials={1: Solid(name="m", epsr=1.0, label=1)},
        boundaries=[
            Boundary(name="GND", label=10, type="PerfectE"),
            Boundary(name="Elec", label=11, type="PerfectE"),
        ],
    )
    mesh.build_topology()
    return mesh


# ── level orders and nesting ────────────────────────────────────────────────


def test_default_level_orders() -> None:
    assert default_level_orders(1, "vector") == [1]
    assert default_level_orders(2, "vector") == [2, 1]
    assert default_level_orders(3, "vector") == [3, 2, 1]
    assert default_level_orders(4, "vector") == [4, 2, 1]
    assert default_level_orders(1, "scalar") == [1]
    assert default_level_orders(2, "scalar") == [2, 1]
    assert default_level_orders(3, "scalar") == [3, 2, 1]
    assert default_level_orders(4, "scalar") == [4]


def test_vector_leading_block_nesting() -> None:
    mesh = _tet_pair()
    k0, kk = 1.3, 2.1
    matrices = {
        order: _full_symmetric(
            _assemble_bulk(mesh, order, k0, kk, vector_dof_count(mesh, order))
        )
        for order in (1, 2, 3, 4)
    }
    counts = {order: vector_dof_count(mesh, order) for order in (1, 2, 3, 4)}

    def block(a: int, b: int) -> np.ndarray:
        size = counts[b]
        return matrices[a][:size, :size].toarray()

    np.testing.assert_allclose(block(2, 1), block(1, 1), atol=1e-12)
    np.testing.assert_allclose(block(3, 2), block(2, 2), atol=1e-12)
    np.testing.assert_allclose(block(4, 2), block(2, 2), atol=1e-12)
    np.testing.assert_allclose(block(4, 1), block(1, 1), atol=1e-12)
    # Order 4 is *not* nested with order 3: the cubic block is renumbered.
    assert not np.allclose(block(4, 3), block(3, 3), atol=1e-3)


def test_scalar_leading_block_nesting() -> None:
    mesh = _square_mesh()
    k0 = 0.7
    matrices = {
        order: _assemble_volume(mesh, order, k0, scalar_dof_count(mesh, order))
        for order in (1, 2, 3, 4)
    }
    counts = {order: scalar_dof_count(mesh, order) for order in (1, 2, 3, 4)}

    def block(a: int, b: int) -> np.ndarray:
        size = counts[b]
        return matrices[a][:size, :size].toarray()

    np.testing.assert_allclose(block(2, 1), block(1, 1), atol=1e-10)
    np.testing.assert_allclose(block(3, 2), block(2, 2), atol=1e-10)
    # Scalar P4 is the cardinal Lagrange basis, not hierarchical.
    assert not np.allclose(block(4, 3), block(3, 3), atol=1e-3)


def test_nested_level_indices_prefix_and_ports() -> None:
    mesh = _square_mesh()
    indices = np.arange(scalar_dof_count(mesh, 2), dtype=np.int64)
    levels = nested_level_indices(
        mesh, 2, indices, kind="scalar", port_count=2
    )
    assert [level.size for level in levels] == [indices.size + 2,
                                                scalar_dof_count(mesh, 1) + 2]
    np.testing.assert_array_equal(levels[0], np.arange(indices.size + 2))
    np.testing.assert_array_equal(levels[1][:2], [0, 1])
    np.testing.assert_array_equal(
        levels[1][2:], 2 + np.arange(scalar_dof_count(mesh, 1))
    )


def test_nested_level_indices_rejects_unsorted() -> None:
    mesh = _square_mesh()
    with pytest.raises(ValueError, match="strictly increasing"):
        nested_level_indices(mesh, 1, np.array([2, 1, 0]), kind="scalar")


def test_mixed_level_orders() -> None:
    assert mixed_level_orders(1) == [(1, 1)]
    assert mixed_level_orders(2) == [(2, 2), (1, 1)]
    assert mixed_level_orders(3) == [(3, 3), (2, 2), (1, 1)]
    # Scalar order 4 has no p-levels, so the scalar block stays at 4.
    assert mixed_level_orders(4) == [(4, 4), (4, 2), (4, 1)]


def test_mixed_level_indices_pair_the_scalar_and_vector_blocks() -> None:
    mesh = _tet_pair()
    scalar_fine = scalar_dof_count(mesh, 2)
    scalar_coarse = scalar_dof_count(mesh, 1)
    vector_coarse = vector_dof_count(mesh, 1)
    indices = np.arange(
        scalar_fine + vector_dof_count(mesh, 2), dtype=np.int64
    )

    levels = mixed_level_indices(mesh, 2, indices, scalar_offset=scalar_fine)

    assert [level.size for level in levels] == [indices.size,
                                                scalar_coarse + vector_coarse]
    np.testing.assert_array_equal(levels[0], np.arange(indices.size))
    np.testing.assert_array_equal(
        levels[1], np.concatenate(
            [np.arange(scalar_coarse),
             scalar_fine + np.arange(vector_coarse)]
        )
    )


def test_mixed_level_indices_keep_ports_and_nonwave_subset() -> None:
    mesh = _tet_pair()
    scalar_fine = scalar_dof_count(mesh, 2)
    # Drop the last scalar and last vector DOF (stand in for port DOFs).
    nonwave = np.concatenate(
        [
            np.arange(scalar_fine - 1),
            scalar_fine + np.arange(vector_dof_count(mesh, 2) - 1),
        ]
    ).astype(np.int64)
    n_scalar = nonwave.size - (vector_dof_count(mesh, 2) - 1)

    levels = mixed_level_indices(
        mesh, 2, nonwave, scalar_offset=scalar_fine, port_count=2
    )

    np.testing.assert_array_equal(levels[0], np.arange(2 + nonwave.size))
    coarse = levels[1]
    np.testing.assert_array_equal(coarse[:2], [0, 1])
    np.testing.assert_array_equal(
        coarse[2:2 + scalar_dof_count(mesh, 1)], 2 + np.arange(scalar_dof_count(mesh, 1))
    )
    base = 2 + scalar_dof_count(mesh, 1)
    np.testing.assert_array_equal(
        coarse[base:], 2 + n_scalar + np.arange(vector_dof_count(mesh, 1))
    )


def test_mixed_level_indices_scalar_stays_fine_at_order_four() -> None:
    mesh = _tet_pair()
    scalar_fine = scalar_dof_count(mesh, 4)
    vector_fine = vector_dof_count(mesh, 4)
    indices = np.arange(scalar_fine + vector_fine, dtype=np.int64)

    levels = mixed_level_indices(mesh, 4, indices, scalar_offset=scalar_fine)

    assert [level.size for level in levels] == [
        scalar_fine + vector_fine,
        scalar_fine + vector_dof_count(mesh, 2),
        scalar_fine + vector_dof_count(mesh, 1),
    ]
    # The scalar block is intact at every level; only the vector block shrinks.
    np.testing.assert_array_equal(levels[1][:scalar_fine], np.arange(scalar_fine))
    np.testing.assert_array_equal(levels[2][:scalar_fine], np.arange(scalar_fine))


def test_mixed_level_indices_validate() -> None:
    mesh = _tet_pair()
    with pytest.raises(ValueError, match="strictly increasing"):
        mixed_level_indices(mesh, 1, np.array([2, 1, 0]), scalar_offset=3)
    with pytest.raises(ValueError, match="scalar_offset"):
        mixed_level_indices(mesh, 1, np.array([0, 1]), scalar_offset=0)
    with pytest.raises(ValueError, match="port_count"):
        mixed_level_indices(mesh, 1, np.array([0, 1]), scalar_offset=3,
                            port_count=-1)
    with pytest.raises(ValueError, match="does not cover"):
        mixed_level_indices(mesh, 2, np.arange(20), scalar_offset=5,
                            level_orders=[(1, 1)])
    with pytest.raises(ValueError, match="at least one level"):
        mixed_level_indices(mesh, 2, np.arange(10), scalar_offset=5,
                            level_orders=[])


def test_pmg_coarse_operator_is_submatrix() -> None:
    rng = np.random.default_rng(4)
    dense = rng.standard_normal((40, 40))
    matrix = sp.csr_matrix(dense + dense.T + 40.0 * np.eye(40))
    levels = [np.arange(40), np.arange(20), np.arange(10)]
    cycle = PMultigridPreconditioner(matrix, levels)
    assert cycle.nlevels == 3
    for level, expected in zip(
        cycle.matrices[1:], [matrix[:20, :20], matrix[:10, :10]]
    ):
        np.testing.assert_allclose(level.toarray(), expected.toarray())


# ── V-cycle properties ──────────────────────────────────────────────────────


def test_adaptive_damping_is_capped_by_spectral_radius() -> None:
    n = 8
    matrix = sp.eye(n) + sp.diags(
        [np.ones(n - 1), np.ones(n - 1)], [1, -1], format="csr"
    )
    levels = [np.arange(n), np.arange(n // 2)]
    # rho(D^-1 A) = 3 for this path graph, so 0.4 is not a stable factor.
    cycle = PMultigridPreconditioner(matrix, levels, damping=0.4)
    assert cycle.level_damping[0] == pytest.approx(1.0 / 3.0, rel=0.05)
    fixed = PMultigridPreconditioner(
        matrix, levels, damping=0.4, adaptive_damping=False
    )
    assert fixed.level_damping == [0.4, 0.4]


def test_vcycle_is_linear() -> None:
    rng = np.random.default_rng(5)
    n = 60
    matrix = sp.csr_matrix(
        rng.standard_normal((n, n)) + 1j * rng.standard_normal((n, n))
        + n * np.eye(n)
    )
    levels = [np.arange(n), np.arange(30)]
    cycle = PMultigridPreconditioner(
        matrix, levels, damping=0.6, pre_sweeps=2, post_sweeps=2
    )
    b1 = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    b2 = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    np.testing.assert_allclose(cycle.apply(2.0 * b1), 2.0 * cycle.apply(b1),
                               atol=1e-12)
    np.testing.assert_allclose(
        cycle.apply(b1 + b2), cycle.apply(b1) + cycle.apply(b2), atol=1e-12
    )


def test_vcycle_spd_is_symmetric_and_positive() -> None:
    rng = np.random.default_rng(6)
    n = 50
    dense = rng.standard_normal((n, n))
    matrix = sp.csr_matrix(dense @ dense.T + 50.0 * np.eye(n))
    levels = [np.arange(n), np.arange(25)]
    cycle = PMultigridPreconditioner(matrix, levels, is_spd=True)
    u = rng.standard_normal(n)
    v = rng.standard_normal(n)
    assert u @ cycle.apply(v) == pytest.approx(v @ cycle.apply(u), abs=1e-10)
    assert u @ cycle.apply(u) > 0.0


def test_vcycle_reduces_residual() -> None:
    mesh = _square_mesh()
    matrix = sp.csr_matrix(
        _assemble_volume(mesh, 2, 1.0, scalar_dof_count(mesh, 2)) + sp.eye(9)
    )
    levels = nested_level_indices(
        mesh, 2, np.arange(scalar_dof_count(mesh, 2)), kind="scalar"
    )
    cycle = PMultigridPreconditioner(matrix, levels, damping=0.5)
    rng = np.random.default_rng(7)
    b = rng.standard_normal(matrix.shape[0])
    assert np.linalg.norm(b - matrix @ cycle.apply(b)) < np.linalg.norm(b)


# ── Krylov helpers and the solve policy ─────────────────────────────────────


def _complex_system(n: int = 80) -> sp.csr_matrix:
    rng = np.random.default_rng(8)
    sparse = sp.random(n, n, density=0.08, random_state=8).tocsr()
    dense = sparse.toarray()
    dense = dense + 1j * rng.standard_normal((n, n)) * (dense != 0)
    return sp.csr_matrix(dense + 10.0 * np.eye(n))


def test_gmres_with_jacobi_matches_direct() -> None:
    matrix = _complex_system()
    rng = np.random.default_rng(9)
    rhs = rng.standard_normal((matrix.shape[0], 2)) + 1j * rng.standard_normal(
        (matrix.shape[0], 2)
    )
    result = solve_gmres(matrix, rhs, jacobi_preconditioner(matrix), tol=1e-12,
                         restart=40)
    assert result.converged
    np.testing.assert_allclose(result.solution, direct_solve(matrix, rhs),
                               atol=1e-7)


def test_gmres_with_multigrid_matches_direct() -> None:
    matrix = _complex_system()
    fine = matrix.shape[0]
    levels = [np.arange(fine), np.arange(fine // 2)]
    cycle = PMultigridPreconditioner(matrix, levels, damping=0.6)
    rhs = np.arange(fine, dtype=float) + 0.5
    result = solve_gmres(matrix, rhs, cycle, tol=1e-12, restart=40)
    assert result.converged
    np.testing.assert_allclose(result.solution, direct_solve(matrix, rhs),
                               atol=1e-7)


def test_cg_with_jacobi_matches_direct_spd() -> None:
    rng = np.random.default_rng(10)
    n = 60
    dense = rng.standard_normal((n, n))
    matrix = sp.csr_matrix(dense @ dense.T + 60.0 * np.eye(n))
    rhs = rng.standard_normal(n)
    result = solve_cg(matrix, rhs, jacobi_preconditioner(matrix), tol=1e-12)
    assert result.converged
    np.testing.assert_allclose(result.solution, direct_solve(matrix, rhs),
                               atol=1e-7)


def test_solve_linear_system_direct_is_default() -> None:
    matrix = _complex_system(20)
    rhs = np.ones(20, dtype=complex)
    solution, stats = solve_linear_system(matrix, rhs)
    assert stats["method"] == "direct"
    assert stats["used_direct"] is True
    np.testing.assert_allclose(solution, direct_solve(matrix, rhs))


def test_solve_linear_system_below_threshold_is_direct() -> None:
    matrix = _complex_system(20)
    rhs = np.ones(20, dtype=complex)
    opts = SolverOptions(method="gmres", preconditioner="jacobi", min_dof=100)
    _, stats = solve_linear_system(matrix, rhs, opts=opts)
    assert stats["used_direct"] is True
    assert stats["fallback_reason"] == "below_min_dof"


def test_direct_fallback_on_stagnation() -> None:
    matrix = _complex_system(40)
    rhs = np.ones(40, dtype=complex)
    opts = SolverOptions(
        method="gmres", preconditioner="jacobi", tol=1e-14, maxiter=1,
        min_dof=0, direct_fallback=True,
    )
    solution, stats = solve_linear_system(matrix, rhs, opts=opts)
    assert stats["used_direct"] is True
    assert stats["fallback_reason"]
    np.testing.assert_allclose(solution, direct_solve(matrix, rhs))


def test_mg_downgrades_to_jacobi_without_levels() -> None:
    matrix = _complex_system(40)
    rhs = np.ones(40, dtype=complex)
    opts = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-10, min_dof=0,
        maxiter=800,
    )
    _, stats = solve_linear_system(matrix, rhs, levels=None, opts=opts)
    assert stats["preconditioner"] == "jacobi"


# ── assembler integration ───────────────────────────────────────────────────


def test_em_e_qs_cg_matches_direct() -> None:
    mesh = _triangle_mesh()
    direct = assemble_em_e_qs(mesh, 1, {"A": 1.0})
    solver = SolverOptions(
        method="cg", preconditioner="jacobi", tol=1e-12, min_dof=0
    )
    iterative = assemble_em_e_qs(
        mesh, 1, {"A": 1.0}, solver=solver
    )
    np.testing.assert_allclose(iterative.phi, direct.phi, atol=1e-10)
    assert iterative.solver_stats["method"] == "cg"
    assert iterative.solver_stats["converged"] is True


@pytest.mark.tetgen
@pytest.mark.slow
def test_wr90_p2_multigrid_matches_direct() -> None:
    from fes.mesh.mesh3d import mesh3d_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh3d_from_poly(repo / "data" / "WR90.poly")
    mesh.build_topology()
    direct = assemble_em_e_fd(mesh, 1e10, 2)
    solver = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-9, min_dof=0
    )
    iterative = assemble_em_e_fd(mesh, 1e10, 2, solver=solver)
    stats = iterative.solver_stats
    assert stats["preconditioner"] == "mg"
    assert stats["converged"] is True
    assert stats["levels"] == [11608, 1938]
    np.testing.assert_allclose(iterative.S, direct.S, atol=1e-7)


@pytest.mark.triangle
def test_em_ez_fd_multigrid_matches_direct() -> None:
    from fes.mesh.mesh2d import mesh_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh_from_poly(repo / "data" / "BilatFilter.poly")
    direct = assemble_em_ez_fd(mesh, 150e9, 2)
    solver = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-11, min_dof=0
    )
    iterative = assemble_em_ez_fd(mesh, 150e9, 2, solver=solver)
    assert iterative.solver_stats["preconditioner"] == "mg"
    assert iterative.solver_stats["converged"] is True
    scale = max(1.0, float(np.linalg.norm(direct.X)))
    assert np.linalg.norm(iterative.X - direct.X) / scale < 1e-7
    np.testing.assert_allclose(iterative.S, direct.S, atol=1e-7)


def test_em_e_qs_3d_cg_matches_direct() -> None:
    mesh = _grid_mesh()
    direct = assemble_em_e_qs_3d(mesh, 1, {"GND": 0.0, "Elec": 1.0})
    solver = SolverOptions(
        method="cg", preconditioner="jacobi", tol=1e-12, min_dof=0
    )
    iterative = assemble_em_e_qs_3d(
        mesh, 1, {"GND": 0.0, "Elec": 1.0}, solver=solver
    )
    np.testing.assert_allclose(iterative.phi, direct.phi, atol=1e-9)
    assert iterative.solver_stats["method"] == "cg"
    assert iterative.solver_stats["converged"] is True
