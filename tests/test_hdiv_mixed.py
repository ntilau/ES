"""Tests for the mixed RT0×P0 Poisson assembler.

The manufactured problems use fields that the RT0 space represents exactly:
a constant flux (``div u = 0``) and ``u = x`` (``div u = dim``).  RT0 is
reproduced exactly from its normal-flux DOFs, so the discrete flux must equal
the manufactured one to round-off, and the piecewise-constant pressure must
equal the elementwise average of the exact pressure up to one additive
constant.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.assemblers.hdiv import assemble_mixed_poisson, hdiv_boundary_dofs
from fes.core.element_matrix import div_hdiv, div_hdiv_p0
from fes.mesh.mesh2d import Mesh2D
from fes.mesh.mesh3d import Mesh3D


def _two_triangles() -> Mesh2D:
    """A unit square split into two triangles (five edges)."""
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
    """Two tetrahedra sharing face (0, 1, 2) (seven faces)."""
    nodes = np.zeros((5, 3))
    nodes[1] = (1.0, 0.0, 0.0)
    nodes[2] = (0.0, 1.0, 0.0)
    nodes[3] = (0.0, 0.0, 1.0)
    nodes[4] = (0.0, 0.0, -1.0)
    mesh = Mesh3D(
        nodes=nodes,
        tetras=np.array([[0, 1, 2, 3], [0, 1, 2, 4]], dtype=np.int64),
        tet_labels=np.zeros(2, dtype=np.uint64),
        edges=_TET_EDGES.copy(),
        edge_labels=np.zeros(9, dtype=np.uint64),
        faces=_TET_FACES.copy(),
        face_labels=np.zeros(7, dtype=np.uint64),
    )
    mesh.normalize_order()
    mesh.build_tet_connectivity()
    return mesh


def _dofs_2d(mesh: Mesh2D, field) -> np.ndarray:
    """Global RT0 DOFs of an affine field: ``int_e field . n ds``."""
    nodes = mesh.nodes[:, :2]
    dofs = np.zeros(mesh.n_edges)
    for edge_id, (a, b) in enumerate(mesh.edges):
        xa, xb = nodes[a], nodes[b]
        vector_area = np.array([xb[1] - xa[1], xa[0] - xb[0]])
        dofs[edge_id] = np.dot(field(0.5 * (xa + xb)), vector_area)
    return dofs


def _dofs_3d(mesh: Mesh3D, field) -> np.ndarray:
    """Global RT0 DOFs of an affine field: ``int_f field . n dA``."""
    nodes = mesh.nodes
    dofs = np.zeros(mesh.n_faces)
    for face_id, face in enumerate(mesh.faces):
        q0, q1, q2 = nodes[face]
        cross = np.cross(q1 - q0, q2 - q0)
        dofs[face_id] = np.dot(field((q0 + q1 + q2) / 3.0), 0.5 * cross)
    return dofs


def _areas_2d(mesh: Mesh2D) -> np.ndarray:
    geo = mesh.nodes[mesh.faces][:, :, :2]
    edge_a = geo[:, 1] - geo[:, 0]
    edge_b = geo[:, 2] - geo[:, 0]
    return 0.5 * np.abs(edge_a[:, 0] * edge_b[:, 1] - edge_a[:, 1] * edge_b[:, 0])


def _volumes_3d(mesh: Mesh3D) -> np.ndarray:
    geo = mesh.nodes[mesh.tetras]
    edge_a = geo[:, 1] - geo[:, 0]
    edge_b = geo[:, 2] - geo[:, 0]
    edge_c = geo[:, 3] - geo[:, 0]
    return np.abs(np.einsum("ij,ij->i", edge_a, np.cross(edge_b, edge_c))) / 6.0


# ── divergence kernel ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "geo, signs",
    [
        (np.array([[0.0, 0.0], [1.1, 0.1], [0.2, 0.9]]), np.array([1.0, -1.0, 1.0])),
        (
            np.array(
                [[0.0, 0.0, 0.0], [1.2, 0.1, 0.2], [0.1, 0.9, 0.3], [0.3, 0.2, 1.1]]
            ),
            np.array([1.0, -1.0, 1.0, -1.0]),
        ),
    ],
)
def test_div_hdiv_p0_sums_the_p1_divergence(geo, signs) -> None:
    p0 = div_hdiv_p0(1, geo, signs)
    p1 = div_hdiv(1, geo, signs)
    assert p0.shape == (1, p1.shape[0])
    np.testing.assert_allclose(p0[0], p1.sum(axis=1), atol=1e-14)


# ── boundary detection ──────────────────────────────────────────────────────


def test_boundary_dofs_follow_connectivity() -> None:
    mesh_2d = _two_triangles()
    assert hdiv_boundary_dofs(mesh_2d).tolist() == [0, 1, 2, 3]

    mesh_3d = _tet_pair()
    boundary = hdiv_boundary_dofs(mesh_3d)
    # Face 6, (0, 1, 2), is shared by both tets and is the only interior face.
    assert boundary.tolist() == [0, 1, 2, 3, 4, 5]


# ── exact reproduction of RT0 fields ────────────────────────────────────────


def test_mixed_poisson_2d_reproduces_constant_flux() -> None:
    mesh = _two_triangles()
    u0 = np.array([0.7, -0.3])
    dofs = _dofs_2d(mesh, lambda _x: u0)

    system = assemble_mixed_poisson(mesh, 0.0, flux=dofs)

    np.testing.assert_allclose(system.u, dofs, atol=1e-11)
    np.testing.assert_allclose(system.divergence @ system.u, 0.0, atol=1e-11)

    centers = mesh.nodes[mesh.faces].mean(axis=1)[:, :2]
    p_exact = centers @ u0
    deviation = system.p - p_exact
    np.testing.assert_allclose(deviation, np.full_like(deviation, deviation[0]),
                               atol=1e-11)


def test_mixed_poisson_2d_reproduces_linear_flux() -> None:
    mesh = _two_triangles()
    dofs = _dofs_2d(mesh, lambda x: x)

    system = assemble_mixed_poisson(mesh, 2.0, flux=dofs)

    np.testing.assert_allclose(system.u, dofs, atol=1e-10)
    np.testing.assert_allclose(
        system.divergence @ system.u, 2.0 * _areas_2d(mesh), atol=1e-10
    )


def test_mixed_poisson_3d_reproduces_constant_flux() -> None:
    mesh = _tet_pair()
    u0 = np.array([0.3, -0.5, 0.8])
    dofs = _dofs_3d(mesh, lambda _x: u0)

    system = assemble_mixed_poisson(mesh, 0.0, flux=dofs)

    np.testing.assert_allclose(system.u, dofs, atol=1e-11)
    np.testing.assert_allclose(system.divergence @ system.u, 0.0, atol=1e-11)

    centers = mesh.nodes[mesh.tetras].mean(axis=1)
    p_exact = centers @ u0
    deviation = system.p - p_exact
    np.testing.assert_allclose(deviation, np.full_like(deviation, deviation[0]),
                               atol=1e-11)


def test_mixed_poisson_3d_reproduces_linear_flux() -> None:
    mesh = _tet_pair()
    dofs = _dofs_3d(mesh, lambda x: x)

    system = assemble_mixed_poisson(mesh, 3.0, flux=dofs)

    np.testing.assert_allclose(system.u, dofs, atol=1e-10)
    np.testing.assert_allclose(
        system.divergence @ system.u, 3.0 * _volumes_3d(mesh), atol=1e-10
    )


def test_mixed_poisson_callable_source_matches_constant() -> None:
    mesh = _two_triangles()
    dofs = _dofs_2d(mesh, lambda x: x)
    constant = assemble_mixed_poisson(mesh, 2.0, flux=dofs)
    callable_source = assemble_mixed_poisson(
        mesh, lambda points: np.full(points.shape[0], 2.0), flux=dofs
    )
    np.testing.assert_allclose(callable_source.source, constant.source, atol=1e-12)
    np.testing.assert_allclose(callable_source.u, constant.u, atol=1e-12)


# ── block structure and errors ──────────────────────────────────────────────


def test_mixed_poisson_returns_expected_blocks() -> None:
    mesh = _two_triangles()
    system = assemble_mixed_poisson(mesh, 0.0, solve=False)

    assert system.u is None and system.p is None
    assert system.mass.shape == (mesh.n_edges, mesh.n_edges)
    assert system.divergence.shape == (mesh.n_faces, mesh.n_edges)
    np.testing.assert_allclose(
        system.mass.toarray(), system.mass.toarray().T, atol=1e-13
    )
    np.testing.assert_allclose(
        system.matrix.toarray(), system.matrix.toarray().T, atol=1e-13
    )
    assert len(system.boundary) + len(system.free) == mesh.n_edges
    assert system.matrix.shape == (len(system.free) + mesh.n_faces,) * 2


def test_mixed_poisson_rejects_higher_order() -> None:
    with pytest.raises(ValueError):
        assemble_mixed_poisson(_two_triangles(), order=2)


def test_mixed_poisson_rejects_bad_source() -> None:
    with pytest.raises(ValueError):
        assemble_mixed_poisson(_two_triangles(), np.zeros(3))


def test_mixed_poisson_rejects_bad_flux() -> None:
    with pytest.raises(ValueError):
        assemble_mixed_poisson(_two_triangles(), flux=np.zeros(2))
