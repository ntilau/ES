"""Tests for the RT0 H(div) kernels (:mod:`fes.core.shape_hdiv`, dof, matrices).

The central property of RT0 is unit normal flux: basis column ``i`` has flux
``+1`` through the entity opposite local vertex ``i`` (edge in 2D, face in
3D) and zero flux through the other entities.  The orientation signs from
:func:`fes.core.dof.hdiv_dof_map` then make the flux unit *along the global
normal*, so a constant vector field is reproduced exactly from its edge/face
fluxes.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.dof import hdiv_dof_count, hdiv_dof_map
from fes.core.element_matrix import div_hdiv, mass_hdiv
from fes.core.shape_hdiv import (
    hdiv_dof_count_2d,
    hdiv_dof_count_3d,
    shape_hdiv_2d,
    shape_hdiv_3d,
)
from fes.mesh.mesh2d import Mesh2D
from fes.mesh.mesh3d import Mesh3D

#: Reference triangle vertices and the local edge order (opposite vertex i).
V2 = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
EDGES2 = ((1, 2), (0, 2), (0, 1))

#: Reference tetrahedron vertices and the local face order (opposite vertex i).
V3 = np.array(
    [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
)
FACES3 = ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))


def _two_triangles(nodes: np.ndarray | None = None) -> Mesh2D:
    """A unit square split into two triangles, optionally with skewed nodes."""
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


#: Global connectivity of the two-tet mesh used in ``test_dof3d``.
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
    """Two tetrahedra sharing face ``(0, 1, 2)``, optionally with skewed nodes."""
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


# ── counts and reference fluxes ─────────────────────────────────────────────


def test_hdiv_dof_counts() -> None:
    assert hdiv_dof_count_2d(1) == 3
    assert hdiv_dof_count_3d(1) == 4
    assert hdiv_dof_count_2d(2) == 8
    assert hdiv_dof_count_3d(2) == 15
    with pytest.raises(ValueError):
        hdiv_dof_count_2d(3)
    with pytest.raises(ValueError):
        hdiv_dof_count_3d(3)


def test_rt0_flux_identity_2d() -> None:
    flux = np.zeros((3, 3))
    for basis_id in range(3):
        for edge_id, (j, k) in enumerate(EDGES2):
            tangent = V2[k] - V2[j]
            normal = np.array([tangent[1], -tangent[0]])
            midpoint = 0.5 * (V2[j] + V2[k])
            if np.dot(normal, midpoint - V2.mean(axis=0)) < 0.0:
                normal = -normal
            normal /= np.linalg.norm(normal)
            value = shape_hdiv_2d(1, midpoint[None, :]).N[0, basis_id]
            flux[basis_id, edge_id] = np.dot(value, normal) * np.linalg.norm(
                tangent
            )
    np.testing.assert_allclose(flux, np.eye(3), atol=1e-13)


def test_rt0_flux_identity_3d() -> None:
    flux = np.zeros((4, 4))
    for basis_id in range(4):
        for face_id, (j, k, ell) in enumerate(FACES3):
            pj, pk, pl = V3[j], V3[k], V3[ell]
            cross = np.cross(pk - pj, pl - pj)
            normal = cross / np.linalg.norm(cross)
            centroid = (pj + pk + pl) / 3.0
            if np.dot(normal, centroid - V3[face_id]) < 0.0:
                normal = -normal
            area = 0.5 * np.linalg.norm(cross)
            value = shape_hdiv_3d(1, centroid[None, :]).N[0, basis_id]
            flux[basis_id, face_id] = np.dot(value, normal) * area
    np.testing.assert_allclose(flux, np.eye(4), atol=1e-13)


# ── divergence and mass matrix ──────────────────────────────────────────────


def test_rt0_divergence_is_constant() -> None:
    points_2d = np.array([[0.2, 0.3], [0.05, 0.1], [0.6, 0.2]])
    assert np.allclose(shape_hdiv_2d(1, points_2d).div, 2.0)

    points_3d = np.array([[0.1, 0.2, 0.3], [0.05, 0.1, 0.2]])
    assert np.allclose(shape_hdiv_3d(1, points_3d).div, 6.0)


@pytest.mark.parametrize(
    "geo",
    [
        V3,
        np.array(
            [[0.0, 0.0, 0.0], [1.2, 0.1, 0.2], [0.1, 0.9, 0.3], [0.3, 0.2, 1.1]]
        ),
        np.array(
            [[0.0, 0.0], [1.1, 0.1], [0.2, 0.9]],
        ),
    ],
)
def test_mass_hdiv_is_symmetric_positive_definite(geo: np.ndarray) -> None:
    matrix = mass_hdiv(1, geo)
    np.testing.assert_allclose(matrix, matrix.T, atol=1e-13)
    assert np.all(np.linalg.eigvalsh(matrix) > 0.0)


def test_divergence_matrix_integrates_to_unit_flux() -> None:
    """Row sums are the element's outflow, ``+1`` for a positively oriented tet."""
    geo = np.array(
        [[0.0, 0.0, 0.0], [1.2, 0.1, 0.2], [0.1, 0.9, 0.3], [0.3, 0.2, 1.1]]
    )
    divergence = div_hdiv(1, geo)
    assert divergence.shape == (4, 4)
    np.testing.assert_allclose(divergence.sum(axis=1), 1.0, atol=1e-13)

    geo2 = np.array([[0.0, 0.0], [1.1, 0.1], [0.2, 0.9]])
    divergence2 = div_hdiv(1, geo2)
    assert divergence2.shape == (3, 3)
    np.testing.assert_allclose(divergence2.sum(axis=1), 1.0, atol=1e-13)


def test_divergence_matrix_applies_orientation_signs() -> None:
    geo = np.array([[0.0, 0.0], [1.1, 0.1], [0.2, 0.9]])
    signs = np.array([1.0, -1.0, 1.0])
    divergence = div_hdiv(1, geo, signs=signs)
    np.testing.assert_allclose(
        divergence.sum(axis=1), signs, atol=1e-13
    )


# ── DOF maps and global orientation ─────────────────────────────────────────


def test_hdiv_dof_map_2d_shapes() -> None:
    mesh = _two_triangles()
    assert hdiv_dof_count(mesh, 1) == mesh.n_edges == 5
    dof = hdiv_dof_map(mesh, 1, 0)
    assert dof.ids.shape == (3,)
    assert dof.signs.shape == (3,)
    assert set(np.unique(dof.signs)) <= {-1.0, 1.0}


def test_hdiv_dof_map_3d_shapes() -> None:
    mesh = _tet_pair()
    assert hdiv_dof_count(mesh, 1) == mesh.n_faces == 7
    dof = hdiv_dof_map(mesh, 1, 0)
    assert dof.ids.shape == (4,)
    assert dof.signs.shape == (4,)
    assert set(np.unique(dof.signs)) <= {-1.0, 1.0}


def test_shared_face_uses_one_global_dof() -> None:
    mesh = _tet_pair()
    first = hdiv_dof_map(mesh, 1, 0)
    second = hdiv_dof_map(mesh, 1, 1)
    # Column 3 is the face opposite local vertex 3, i.e. (0, 1, 2), in both.
    assert first.ids[3] == second.ids[3]


def test_oriented_basis_has_unit_flux_2d() -> None:
    """Signs make the flux ``+1`` along the global edge normal on every element."""
    mesh = _two_triangles()
    nodes = mesh.nodes[:, :2]
    for tri_id in range(mesh.n_faces):
        dof = hdiv_dof_map(mesh, 1, tri_id)
        geo = nodes[mesh.faces[tri_id]]
        for i, (j, k) in enumerate(EDGES2):
            point = 0.5 * (V2[j] + V2[k])
            value = shape_hdiv_2d(1, point[None, :], geo).N[0, i]
            a, b = mesh.edges[dof.ids[i]]
            tangent = nodes[b] - nodes[a]
            normal = np.array([tangent[1], -tangent[0]])
            normal /= np.linalg.norm(normal)
            flux = dof.signs[i] * np.dot(value, normal) * np.linalg.norm(tangent)
            assert np.isclose(flux, 1.0, atol=1e-13)


def test_oriented_basis_has_unit_flux_3d() -> None:
    """Signs make the flux ``+1`` along the global face normal on every element."""
    mesh = _tet_pair()
    nodes = mesh.nodes
    for tet_id in range(mesh.n_tetras):
        dof = hdiv_dof_map(mesh, 1, tet_id)
        geo = nodes[mesh.tetras[tet_id]]
        for i, (j, k, ell) in enumerate(FACES3):
            point = (V3[j] + V3[k] + V3[ell]) / 3.0
            value = shape_hdiv_3d(1, point[None, :], geo).N[0, i]
            q0, q1, q2 = nodes[mesh.faces[dof.ids[i]]]
            cross = np.cross(q1 - q0, q2 - q0)
            normal = cross / np.linalg.norm(cross)
            flux = dof.signs[i] * np.dot(value, normal) * 0.5 * np.linalg.norm(
                cross
            )
            assert np.isclose(flux, 1.0, atol=1e-13)


# ── constant-field reproduction (patch tests) ───────────────────────────────


def _check_constant_field_2d(mesh: Mesh2D, u0: np.ndarray) -> None:
    nodes = mesh.nodes[:, :2]
    for tri_id in range(mesh.n_faces):
        dof = hdiv_dof_map(mesh, 1, tri_id)
        coefficients = np.empty(3)
        for i in range(3):
            a, b = mesh.edges[dof.ids[i]]
            tangent = nodes[b] - nodes[a]
            vector_area = np.array([tangent[1], -tangent[0]])
            coefficients[i] = dof.signs[i] * np.dot(u0, vector_area)

        geo = nodes[mesh.faces[tri_id]]
        points = np.array([[0.2, 0.2], [0.1, 0.6], [0.6, 0.1]])
        basis = shape_hdiv_2d(1, points, geo)
        value = np.einsum("i,qik->qk", coefficients, basis.N)
        np.testing.assert_allclose(value, np.broadcast_to(u0, value.shape),
                                   atol=1e-12)


def _check_constant_field_3d(mesh: Mesh3D, u0: np.ndarray) -> None:
    nodes = mesh.nodes
    for tet_id in range(mesh.n_tetras):
        dof = hdiv_dof_map(mesh, 1, tet_id)
        coefficients = np.empty(4)
        for i in range(4):
            q0, q1, q2 = nodes[mesh.faces[dof.ids[i]]]
            cross = np.cross(q1 - q0, q2 - q0)
            coefficients[i] = dof.signs[i] * 0.5 * np.dot(u0, cross)

        geo = nodes[mesh.tetras[tet_id]]
        points = np.array([[0.2, 0.2, 0.2], [0.1, 0.5, 0.1], [0.1, 0.1, 0.6]])
        basis = shape_hdiv_3d(1, points, geo)
        value = np.einsum("i,qik->qk", coefficients, basis.N)
        np.testing.assert_allclose(value, np.broadcast_to(u0, value.shape),
                                   atol=1e-12)


def test_constant_field_reproduced_on_2d_mesh() -> None:
    _check_constant_field_2d(_two_triangles(), np.array([0.7, -0.3]))


def test_constant_field_reproduced_on_skewed_2d_mesh() -> None:
    nodes = np.array(
        [[0.0, 0.0, 0.0], [1.3, 0.1, 0.0], [0.2, 0.9, 0.0], [1.5, 1.1, 0.0]]
    )
    _check_constant_field_2d(_two_triangles(nodes), np.array([0.4, 0.9]))


def test_constant_field_reproduced_on_3d_mesh() -> None:
    _check_constant_field_3d(_tet_pair(), np.array([0.3, -0.5, 0.8]))


def test_constant_field_reproduced_on_skewed_3d_mesh() -> None:
    nodes = np.zeros((5, 3))
    nodes[1] = (1.3, 0.1, 0.2)
    nodes[2] = (0.1, 0.9, 0.3)
    nodes[3] = (0.2, 0.1, 1.1)
    nodes[4] = (0.1, -0.2, -0.9)
    _check_constant_field_3d(_tet_pair(nodes), np.array([0.3, -0.5, 0.8]))
