"""Tests for the analytic box mesh generator (:mod:`fes.mesh.analytic`).

Port of the EPCOS ``AnalyticMesher`` utility: a structured rectangular box
subdivided into cells, each split into 6 tetrahedra.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.mesh.analytic import build_analytic_box
from fes.mesh.constants import MAX_LABEL


def test_single_cell_counts():
    """One cell: 8 nodes, 6 tets, 18 faces (12 boundary + 6 interior), 19 edges."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 1, 1, 1)
    assert mesh.n_nodes == 8
    assert mesh.n_tetras == 6
    assert mesh.n_faces == 18
    assert mesh.n_edges == 19


def test_two_cells_along_x():
    """2x1x1 cells: 12 nodes, 12 tets."""
    mesh = build_analytic_box(2.0, 1.0, 1.0, 2, 1, 1)
    assert mesh.n_nodes == 12
    assert mesh.n_tetras == 12


def test_node_coordinates():
    """Nodes lie on the regular grid."""
    mesh = build_analytic_box(2.0, 3.0, 4.0, 2, 1, 2)
    xs = np.unique(mesh.nodes[:, 0])
    ys = np.unique(mesh.nodes[:, 1])
    zs = np.unique(mesh.nodes[:, 2])
    np.testing.assert_allclose(xs, [0.0, 1.0, 2.0])
    np.testing.assert_allclose(ys, [0.0, 3.0])
    np.testing.assert_allclose(zs, [0.0, 2.0, 4.0])


def test_tets_non_degenerate():
    """Every tet has positive volume (no degenerate elements)."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 2, 2, 2)
    for tet_id in range(mesh.n_tetras):
        pts = mesh.tet_geo(tet_id)
        v0 = pts[1] - pts[0]
        v1 = pts[2] - pts[0]
        v2 = pts[3] - pts[0]
        vol = abs(np.dot(v0, np.cross(v1, v2))) / 6.0
        assert vol > 1e-12, f"tet {tet_id} is degenerate"


def test_boundary_labels_present():
    """All 6 boundary labels appear on the box surface."""
    mesh = build_analytic_box(1.0, 2.0, 3.0, 2, 2, 2)
    boundary_labels = set(int(v) for v in mesh.face_labels if v != MAX_LABEL)
    assert boundary_labels == {1, 2, 3, 4, 5, 6}


def test_boundary_face_geometry():
    """Boundary faces lie on the box surface; interior faces are MAX_LABEL."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 1, 1, 1)
    for face_id in range(mesh.n_faces):
        if mesh.face_labels[face_id] == MAX_LABEL:
            continue
        pts = mesh.fac_geo(face_id)
        xs, ys, zs = pts[:, 0], pts[:, 1], pts[:, 2]
        on_surface = (
            np.allclose(xs, 0.0) or np.allclose(xs, 1.0)
            or np.allclose(ys, 0.0) or np.allclose(ys, 1.0)
            or np.allclose(zs, 0.0) or np.allclose(zs, 1.0)
        )
        assert on_surface, f"face {face_id} is not on the box surface"


def test_topology_built():
    """build_topology fills all derived tables."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 1, 1, 1)
    assert mesh.tet_edges is not None and mesh.tet_edges.shape == (6, 6)
    assert mesh.tet_faces is not None and mesh.tet_faces.shape == (6, 4)
    assert mesh.face_edges is not None and mesh.face_edges.shape == (18, 3)
    assert mesh.face_adj_tet is not None and len(mesh.face_adj_tet) == 18


def test_tet_labels_default():
    """All tets carry MAX_LABEL (no materials assigned)."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 2, 2, 2)
    assert np.all(mesh.tet_labels == MAX_LABEL)


def test_edges_sorted():
    """Every edge row is sorted ascending (0-based)."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 2, 1, 1)
    assert np.all(np.diff(mesh.edges, axis=1) > 0)


def test_faces_sorted():
    """Every face row is sorted ascending (0-based)."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 2, 1, 1)
    assert np.all(np.diff(mesh.faces, axis=1) > 0)


def test_tetras_sorted():
    """Every tet row is sorted ascending (0-based)."""
    mesh = build_analytic_box(1.0, 1.0, 1.0, 2, 1, 1)
    assert np.all(np.diff(mesh.tetras, axis=1) > 0)


def test_invalid_dimensions():
    mesh = None
    with pytest.raises(ValueError):
        build_analytic_box(1.0, 1.0, 1.0, 0, 1, 1)
    with pytest.raises(ValueError):
        build_analytic_box(1.0, 1.0, 1.0, 1, 0, 1)
    with pytest.raises(ValueError):
        build_analytic_box(1.0, 1.0, 1.0, 1, 1, 0)


def test_mesh_dim():
    mesh = build_analytic_box(1.0, 1.0, 1.0, 1, 1, 1)
    assert mesh.dim == 3
