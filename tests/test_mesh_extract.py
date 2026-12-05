"""Tests for the 3D-face-group to 2D mesh extraction."""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.assemblers.hdiv import assemble_mixed_poisson
from fes.mesh.constants import MAX_LABEL
from fes.mesh.extract import mesh2d_from_mesh3d
from fes.mesh.mesh3d import Mesh3D
from fes.mesh.poly_header import Solid

BASE_FACES = ((0, 1, 2), (0, 2, 3))


def _rotation(axis, angle: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=float)
    axis /= np.linalg.norm(axis)
    x, y, z = axis
    c, s = np.cos(angle), np.sin(angle)
    one_c = 1.0 - c
    return np.array(
        [
            [c + x * x * one_c, x * y * one_c - z * s, x * z * one_c + y * s],
            [y * x * one_c + z * s, c + y * y * one_c, y * z * one_c - x * s],
            [z * x * one_c - y * s, z * y * one_c + x * s, c + z * z * one_c],
        ]
    )


def _tent(rotation: np.ndarray | None = None) -> Mesh3D:
    """Two tets over a unit square base (label 5); the apex is at z = 0.6.

    Faces are stored in lexicographic order:
    0 (0,1,2)*, 1 (0,1,4), 2 (0,2,3)*, 3 (0,2,4), 4 (0,3,4),
    5 (1,2,4), 6 (2,3,4) -- the starred ones are the base (label 5).
    """
    nodes = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.5, 0.5, 0.6],
        ]
    )
    tets = np.array([[0, 1, 2, 4], [0, 2, 3, 4]], dtype=np.int64)
    face_keys = set()
    edge_keys = set()
    for tet in tets:
        a, b, c, d = (int(v) for v in tet)
        for i, j, k in ((b, c, d), (a, c, d), (a, b, d), (a, b, c)):
            face_keys.add(tuple(sorted((i, j, k))))
    for tet in tets:
        for i in range(4):
            for j in range(i + 1, 4):
                edge_keys.add(tuple(sorted((int(tet[i]), int(tet[j])))))
    faces = np.array(sorted(face_keys), dtype=np.int64)
    labels = np.array(
        [5 if tuple(int(v) for v in face) in BASE_FACES else 0 for face in faces],
        dtype=np.int64,
    )
    edges = np.array(sorted(edge_keys), dtype=np.int64)
    if rotation is not None:
        nodes = nodes @ rotation.T
    mesh = Mesh3D(
        nodes=nodes,
        tetras=np.sort(tets, axis=1),
        tet_labels=np.array([3, 3], dtype=np.int64),
        edges=edges,
        edge_labels=np.zeros(edges.shape[0], dtype=np.int64),
        faces=faces,
        face_labels=labels,
        materials={3: Solid(name="dielectric", epsr=4.0, mur=1.0, label=3)},
        name="tent",
    )
    mesh.build_topology()
    return mesh


def test_extracts_the_labelled_base_square() -> None:
    source = _tent()
    mesh = mesh2d_from_mesh3d(source, 5, edge_label=7)

    assert mesh.dim == 2
    assert mesh.n_nodes == 4
    assert mesh.n_faces == 2
    assert mesh.n_edges == 5
    assert mesh.n_boundary_edges == 4
    np.testing.assert_array_equal(mesh.faces, [[0, 1, 2], [0, 2, 3]])
    np.testing.assert_allclose(mesh.nodes, source.nodes[:4])
    np.testing.assert_array_equal(mesh.face_labels, [3, 3])
    assert mesh.materials[3].epsr == 4.0
    assert mesh.material_for_face(0).name == "dielectric"
    assert mesh.name == "tent[5]"

    # The outline is (0,1), (0,3), (1,2), (2,3); (0,2) is interior.
    np.testing.assert_array_equal(
        mesh.edges[:4], [[0, 1], [0, 3], [1, 2], [2, 3]]
    )
    np.testing.assert_array_equal(mesh.edge_labels[:4], np.full(4, 7))
    assert mesh.edge_labels[4] == MAX_LABEL


def test_face_edges_reference_the_geometric_edges() -> None:
    mesh = mesh2d_from_mesh3d(_tent(), 5)
    for face_id, face in enumerate(mesh.faces):
        n0, n1, n2 = (int(v) for v in face)
        expected = {
            tuple(sorted((n1, n2))),
            tuple(sorted((n0, n2))),
            tuple(sorted((n0, n1))),
        }
        actual = {
            tuple(sorted(int(v) for v in mesh.edges[edge_id]))
            for edge_id in mesh.face_edges[face_id]
        }
        assert actual == expected


def test_nodes_are_renumbered_in_ascending_source_order() -> None:
    source = _tent()
    # Prepend two unreferenced nodes; the base square now uses ids 2..5.
    shift = 2
    nodes = np.vstack([np.full((shift, 3), 100.0), source.nodes])
    shifted = Mesh3D(
        nodes=nodes,
        tetras=source.tetras + shift,
        tet_labels=source.tet_labels.copy(),
        edges=source.edges + shift,
        edge_labels=source.edge_labels.copy(),
        faces=source.faces + shift,
        face_labels=source.face_labels.copy(),
        materials=dict(source.materials),
        name=source.name,
    )
    shifted.build_topology()

    mesh = mesh2d_from_mesh3d(shifted, 5)

    assert mesh.n_nodes == 4
    np.testing.assert_allclose(mesh.nodes, nodes[[2, 3, 4, 5]])
    np.testing.assert_array_equal(mesh.faces, [[0, 1, 2], [0, 2, 3]])


def test_missing_label_raises() -> None:
    with pytest.raises(ValueError, match="no faces with label 11"):
        mesh2d_from_mesh3d(_tent(), 11)


def test_nonplanar_group_raises() -> None:
    with pytest.raises(ValueError, match="not coplanar"):
        mesh2d_from_mesh3d(_tent(), 0)


def test_rotated_planar_group_is_projected() -> None:
    source = _tent(rotation=_rotation((1.0, -2.0, 0.3), 0.7))
    mesh = mesh2d_from_mesh3d(source, 5)

    assert mesh.n_edges == 5
    np.testing.assert_allclose(mesh.nodes[:, 2], 0.0, atol=1e-14)
    # Rotation is an isometry: pairwise distances must survive.
    original = source.nodes[:4]
    for a in range(4):
        for b in range(4):
            np.testing.assert_allclose(
                np.linalg.norm(mesh.nodes[a] - mesh.nodes[b]),
                np.linalg.norm(original[a] - original[b]),
                atol=1e-12,
            )
    geo = mesh.nodes[mesh.faces][:, :, :2]
    along_a = geo[:, 1] - geo[:, 0]
    along_b = geo[:, 2] - geo[:, 0]
    area = 0.5 * np.abs(
        along_a[:, 0] * along_b[:, 1] - along_a[:, 1] * along_b[:, 0]
    )
    np.testing.assert_allclose(area, 0.5, atol=1e-12)


def test_project_false_keeps_the_source_coordinates() -> None:
    source = _tent(rotation=_rotation((0.2, 1.0, 0.5), 0.9))
    mesh = mesh2d_from_mesh3d(source, 5, project=False)
    np.testing.assert_array_equal(mesh.nodes, source.nodes[:4])
    assert np.max(np.abs(mesh.nodes[:, 2])) > 0.1


def test_edge_label_is_validated() -> None:
    with pytest.raises(ValueError, match="edge_label"):
        mesh2d_from_mesh3d(_tent(), 5, edge_label=-1)
    with pytest.raises(ValueError, match="edge_label"):
        mesh2d_from_mesh3d(_tent(), 5, edge_label=MAX_LABEL)


def test_overrides_for_name_materials_and_boundaries() -> None:
    other = {3: Solid(name="override", epsr=2.0, mur=1.0, label=3)}
    mesh = mesh2d_from_mesh3d(
        _tent(), 5, name="base", materials=other, boundaries=[]
    )
    assert mesh.name == "base"
    assert mesh.materials[3].name == "override"
    assert mesh.boundaries == []


def test_extracted_mesh_feeds_the_mixed_poisson_assembler() -> None:
    mesh = mesh2d_from_mesh3d(_tent(), 5)
    system = assemble_mixed_poisson(mesh, 0.0, solve=False)
    assert system.mass.shape == (mesh.n_edges, mesh.n_edges)
    assert system.divergence.shape == (mesh.n_faces, mesh.n_edges)
    # Four boundary edges plus the derived interior edge (0,2).
    assert len(system.boundary) == 4
    assert len(system.free) == 1
