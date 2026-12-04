"""Tests for the RT1 H(div) kernels.

RT1 adds one more moment per edge/face and ``dim`` interior moments per
element to RT0.  On a triangle it has 8 DOFs (six edge moments, two interior);
on a tetrahedron 15 (twelve face moments, three interior).  The global
moments are

* 2D — ``int_e (u.n) q ds`` with ``q in {1, 2 s/L - 1}`` (``s`` measured from
  the first sorted endpoint) and ``int_K u.e_a dx``;
* 3D — ``int_f (u.n) q dA`` with ``q in {1, mu_b, mu_c}`` (``mu`` are the
  barycentric coordinates of the second/third sorted face vertices) and
  ``int_K u.e_a dx``.

The central test is exact reproduction of a linear vector field, which lies
in RT1.  The same global DOF vector is used by every element sharing an
entity, so the test also exercises the transformation returned by
``hdiv_dof_map``.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.dof import hdiv_dof_count, hdiv_dof_map
from fes.core.element_matrix import div_hdiv, div_hdiv_p0, mass_hdiv
from fes.core.quadrature import quadrature_2d, quadrature_3d
from fes.core.shape_hdiv import (
    hdiv_dof_count_2d,
    hdiv_dof_count_3d,
    shape_hdiv_2d,
    shape_hdiv_3d,
)
from fes.mesh.mesh2d import Mesh2D
from fes.mesh.mesh3d import Mesh3D

V2 = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
EDGES2 = ((1, 2), (0, 2), (0, 1))
V3 = np.array(
    [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
)
FACES3 = ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))

_EDGE_POINTS = 0.5 + 0.5 * np.array([-1.0, 1.0]) / np.sqrt(3.0)
_EDGE_WEIGHTS = np.array([0.5, 0.5])


def _two_triangles(nodes: np.ndarray | None = None) -> Mesh2D:
    if nodes is None:
        nodes = np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0]]
        )
    mesh = Mesh2D(
        nodes=np.asarray(nodes, dtype=float),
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


def _tet_pair(nodes: np.ndarray | None = None) -> Mesh3D:
    if nodes is None:
        nodes = np.zeros((5, 3))
        nodes[1] = (1.0, 0.0, 0.0)
        nodes[2] = (0.0, 1.0, 0.0)
        nodes[3] = (0.0, 0.0, 1.0)
        nodes[4] = (0.0, 0.0, -1.0)
    mesh = Mesh3D(
        nodes=np.asarray(nodes, dtype=float),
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


# ── counts ──────────────────────────────────────────────────────────────────


def test_rt1_dof_counts() -> None:
    assert hdiv_dof_count_2d(1) == 3
    assert hdiv_dof_count_2d(2) == 8
    assert hdiv_dof_count_3d(1) == 4
    assert hdiv_dof_count_3d(2) == 15
    with pytest.raises(ValueError):
        hdiv_dof_count_2d(3)
    with pytest.raises(ValueError):
        hdiv_dof_count_3d(0)

    mesh_2d = _two_triangles()
    assert hdiv_dof_count(mesh_2d, 2) == 2 * 5 + 2 * 2
    mesh_3d = _tet_pair()
    assert hdiv_dof_count(mesh_3d, 2) == 3 * 7 + 3 * 2
    with pytest.raises(ValueError):
        hdiv_dof_count(mesh_2d, 3)


# ── reference dual basis ────────────────────────────────────────────────────


def test_rt1_reference_moments_are_identity_2d() -> None:
    """The reference basis reproduces the defining edge/interior moments."""
    matrix = np.zeros((8, 8))
    interior = V2.mean(axis=0)
    for i, (j, k) in enumerate(EDGES2):
        endpoints = V2[[j, k]]
        tangent = endpoints[1] - endpoints[0]
        length = np.linalg.norm(tangent)
        normal = np.array([tangent[1], -tangent[0]]) / length
        if np.dot(normal, endpoints.mean(axis=0) - interior) < 0.0:
            normal = -normal
        params = _EDGE_POINTS[:, None]
        points = (1.0 - params) * endpoints[0] + params * endpoints[1]
        lam = np.column_stack([1.0 - points.sum(axis=1), points])
        flux = shape_hdiv_2d(2, points).N @ normal
        matrix[2 * i] = length * (_EDGE_WEIGHTS @ flux)
        matrix[2 * i + 1] = length * (
            _EDGE_WEIGHTS @ ((lam[:, j] - lam[:, k])[:, None] * flux)
        )

    points, weights = quadrature_2d(4)
    values = shape_hdiv_2d(2, points).N
    matrix[6] = np.einsum("q,qi->i", weights, values[:, :, 0])
    matrix[7] = np.einsum("q,qi->i", weights, values[:, :, 1])
    np.testing.assert_allclose(matrix, np.eye(8), atol=1e-12)


def test_rt1_reference_moments_are_identity_3d() -> None:
    """The reference basis reproduces the defining face/interior moments."""
    matrix = np.zeros((15, 15))
    interior = V3.mean(axis=0)
    points, weights = quadrature_2d(4)
    local = np.column_stack([1.0 - points.sum(axis=1), points])
    for i, (j, k, ell) in enumerate(FACES3):
        vertices = V3[[j, k, ell]]
        cross = np.cross(vertices[1] - vertices[0], vertices[2] - vertices[0])
        area = np.linalg.norm(cross)
        normal = cross / area
        if np.dot(normal, vertices.mean(axis=0) - interior) < 0.0:
            normal = -normal
        flux = shape_hdiv_3d(2, local @ vertices).N @ normal
        matrix[3 * i] = area * (weights @ flux)
        matrix[3 * i + 1] = area * (weights @ (local[:, 0, None] * flux))
        matrix[3 * i + 2] = area * (weights @ (local[:, 1, None] * flux))

    points, weights = quadrature_3d(4)
    values = shape_hdiv_3d(2, points).N
    for axis in range(3):
        matrix[12 + axis] = np.einsum(
            "q,qi->i", weights, values[:, :, axis]
        )
    np.testing.assert_allclose(matrix, np.eye(15), atol=1e-9)


# ── element matrices ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "geo",
    [
        np.array([[0.0, 0.0], [1.1, 0.1], [0.2, 0.9]]),
        np.array([[0.0, 0.0], [0.2, 0.9], [1.1, 0.1]]),
    ],
)
def test_rt1_mass_is_symmetric_positive_definite_2d(geo: np.ndarray) -> None:
    matrix = mass_hdiv(2, geo)
    assert matrix.shape == (8, 8)
    np.testing.assert_allclose(matrix, matrix.T, atol=1e-12)
    assert np.all(np.linalg.eigvalsh(matrix) > 0.0)


@pytest.mark.parametrize(
    "geo",
    [
        np.array(
            [[0.0, 0.0, 0.0], [1.2, 0.1, 0.2], [0.1, 0.9, 0.3], [0.3, 0.2, 1.1]]
        ),
        np.array(
            [[0.0, 0.0, 0.0], [0.3, 0.2, 1.1], [0.1, 0.9, 0.3], [1.2, 0.1, 0.2]]
        ),
    ],
)
def test_rt1_mass_is_symmetric_positive_definite_3d(geo: np.ndarray) -> None:
    matrix = mass_hdiv(2, geo)
    assert matrix.shape == (15, 15)
    np.testing.assert_allclose(matrix, matrix.T, atol=1e-11)
    assert np.all(np.linalg.eigvalsh(matrix) > 0.0)


def test_rt1_divergence_integrals_2d() -> None:
    # Each edge's constant moment integrates to one; its linear moment and
    # both interior functions have zero net divergence.
    expected = np.array([1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(div_hdiv_p0(2, V2)[0], expected, atol=1e-9)
    np.testing.assert_allclose(
        div_hdiv(2, V2).sum(axis=1), expected, atol=1e-9
    )


def test_rt1_divergence_integrals_3d() -> None:
    expected = np.array(
        [1.0, 0.0, 0.0] * 4 + [0.0, 0.0, 0.0]
    )
    np.testing.assert_allclose(div_hdiv_p0(2, V3)[0], expected, atol=1e-8)
    np.testing.assert_allclose(
        div_hdiv(2, V3).sum(axis=1), expected, atol=1e-8
    )


# ── global DOF maps ─────────────────────────────────────────────────────────


def test_rt1_dof_maps_cover_every_global_dof() -> None:
    for mesh, cells in ((_two_triangles(), 2), (_tet_pair(), 2)):
        count = hdiv_dof_count(mesh, 2)
        seen = set()
        for cell in range(cells):
            dof = hdiv_dof_map(mesh, 2, cell)
            assert dof.signs is None
            assert dof.transform.shape == (dof.ids.size, dof.ids.size)
            assert np.linalg.matrix_rank(dof.transform) == dof.ids.size
            assert len(np.unique(dof.ids)) == dof.ids.size
            seen.update(int(value) for value in dof.ids)
        assert seen == set(range(count))


def test_rt1_shared_edge_moments_are_global() -> None:
    mesh = _two_triangles()
    first = hdiv_dof_map(mesh, 2, 0)
    second = hdiv_dof_map(mesh, 2, 1)
    # The two triangles share the interior edge; both of its moments must be
    # the same global DOFs in each element.
    used = np.bincount(mesh.face_edges.ravel(), minlength=mesh.n_edges)
    (shared_edge,) = np.flatnonzero(used == 2)
    shared = set(first.ids.tolist()) & set(second.ids.tolist())
    assert len(shared) == 2
    assert {2 * int(shared_edge), 2 * int(shared_edge) + 1} <= shared


def test_rt1_shared_face_moments_are_global() -> None:
    mesh = _tet_pair()
    first = hdiv_dof_map(mesh, 2, 0)
    second = hdiv_dof_map(mesh, 2, 1)
    shared = set(first.ids.tolist()) & set(second.ids.tolist())
    # Face 6 is (0, 1, 2); its three moments are shared.
    assert {3 * 6, 3 * 6 + 1, 3 * 6 + 2} <= shared
    assert len(shared) == 3


# ── exact reproduction of linear fields ─────────────────────────────────────


def _global_dofs_2d(mesh: Mesh2D, field) -> np.ndarray:
    nodes = mesh.nodes[:, :2]
    values = np.zeros(hdiv_dof_count(mesh, 2))
    params = _EDGE_POINTS[:, None]
    for edge_id, (a, b) in enumerate(mesh.edges):
        pa, pb = nodes[a], nodes[b]
        tangent = pb - pa
        squared = float(tangent @ tangent)
        normal = np.array([tangent[1], -tangent[0]]) / np.sqrt(squared)
        points = (1.0 - params) * pa + params * pb
        flux = field(points) @ normal
        fraction = ((points - pa) @ tangent) / squared
        q = 2.0 * fraction - 1.0
        length = np.sqrt(squared)
        values[2 * edge_id] = length * (_EDGE_WEIGHTS @ flux)
        values[2 * edge_id + 1] = length * (
            _EDGE_WEIGHTS @ (q * flux)
        )

    points, weights = quadrature_2d(4)
    lam = np.column_stack([1.0 - points.sum(axis=1), points])
    for cell in range(mesh.n_faces):
        geo = nodes[mesh.faces[cell]]
        edge_a, edge_b = geo[1] - geo[0], geo[2] - geo[0]
        det = abs(edge_a[0] * edge_b[1] - edge_a[1] * edge_b[0])
        at = lam @ geo
        base = 2 * mesh.n_edges + 2 * cell
        values[base] = det * np.sum(weights * field(at)[:, 0])
        values[base + 1] = det * np.sum(weights * field(at)[:, 1])
    return values


def _global_dofs_3d(mesh: Mesh3D, field) -> np.ndarray:
    nodes = mesh.nodes
    values = np.zeros(hdiv_dof_count(mesh, 2))
    points, weights = quadrature_2d(4)
    lam = np.column_stack([1.0 - points.sum(axis=1), points])
    for face_id, face in enumerate(mesh.faces):
        p0, p1, p2 = nodes[np.sort(face)]
        cross = np.cross(p1 - p0, p2 - p0)
        area = np.linalg.norm(cross)
        normal = cross / area
        flux = field(lam @ np.array([p0, p1, p2])) @ normal
        values[3 * face_id] = area * np.sum(weights * flux)
        values[3 * face_id + 1] = area * np.sum(weights * lam[:, 1] * flux)
        values[3 * face_id + 2] = area * np.sum(weights * lam[:, 2] * flux)

    points, weights = quadrature_3d(4)
    lam = np.column_stack([1.0 - points.sum(axis=1), points])
    for cell in range(mesh.n_tetras):
        geo = nodes[mesh.tetras[cell]]
        edge_a, edge_b, edge_c = geo[1] - geo[0], geo[2] - geo[0], geo[3] - geo[0]
        det = abs(float(np.dot(edge_a, np.cross(edge_b, edge_c))))
        at = lam @ geo
        base = 3 * mesh.n_faces + 3 * cell
        for axis in range(3):
            values[base + axis] = det * np.sum(weights * field(at)[:, axis])
    return values


def _check_reconstruction_2d(mesh: Mesh2D, matrix: np.ndarray, shift) -> None:
    def field(x):
        return x @ matrix.T + shift

    global_dofs = _global_dofs_2d(mesh, field)
    nodes = mesh.nodes[:, :2]
    tests = np.array([[0.2, 0.2], [0.1, 0.6], [0.6, 0.1]])
    for cell in range(mesh.n_faces):
        dof = hdiv_dof_map(mesh, 2, cell)
        local = dof.transform @ global_dofs[dof.ids]
        geo = nodes[mesh.faces[cell]]
        lam = np.column_stack([1.0 - tests.sum(axis=1), tests])
        at = lam @ geo
        shape = shape_hdiv_2d(2, tests, geo).N
        value = np.einsum("i,qik->qk", local, shape)
        np.testing.assert_allclose(value, field(at), atol=1e-10)


def _check_reconstruction_3d(mesh: Mesh3D, matrix: np.ndarray, shift) -> None:
    def field(x):
        return x @ matrix.T + shift

    global_dofs = _global_dofs_3d(mesh, field)
    nodes = mesh.nodes
    tests = np.array(
        [[0.2, 0.2, 0.2], [0.1, 0.5, 0.1], [0.1, 0.1, 0.6]]
    )
    for cell in range(mesh.n_tetras):
        dof = hdiv_dof_map(mesh, 2, cell)
        local = dof.transform @ global_dofs[dof.ids]
        geo = nodes[mesh.tetras[cell]]
        lam = np.column_stack([1.0 - tests.sum(axis=1), tests])
        at = lam @ geo
        shape = shape_hdiv_3d(2, tests, geo).N
        value = np.einsum("i,qik->qk", local, shape)
        np.testing.assert_allclose(value, field(at), atol=1e-10)


_MATRIX_2D = np.array([[1.5, -0.7], [0.3, 2.1]])
_SHIFT_2D = np.array([0.4, -1.2])
_MATRIX_3D = np.array(
    [[1.5, -0.7, 0.2], [0.3, 2.1, -0.4], [-0.1, 0.6, 0.9]]
)
_SHIFT_3D = np.array([0.4, -1.2, 0.7])


def test_rt1_reproduces_linear_field_2d() -> None:
    _check_reconstruction_2d(_two_triangles(), _MATRIX_2D, _SHIFT_2D)


def test_rt1_reproduces_linear_field_skewed_2d() -> None:
    nodes = np.array(
        [[0.0, 0.0, 0.0], [1.3, 0.1, 0.0], [0.2, 0.9, 0.0], [1.5, 1.1, 0.0]]
    )
    _check_reconstruction_2d(_two_triangles(nodes), _MATRIX_2D, _SHIFT_2D)


def test_rt1_reproduces_linear_field_3d() -> None:
    _check_reconstruction_3d(_tet_pair(), _MATRIX_3D, _SHIFT_3D)


def test_rt1_reproduces_linear_field_skewed_3d() -> None:
    nodes = np.zeros((5, 3))
    nodes[1] = (1.3, 0.1, 0.2)
    nodes[2] = (0.1, 0.9, 0.3)
    nodes[3] = (0.2, 0.1, 1.1)
    nodes[4] = (0.1, -0.2, -0.9)
    _check_reconstruction_3d(_tet_pair(nodes), _MATRIX_3D, _SHIFT_3D)
