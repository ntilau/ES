"""Tests for the CST ``.tet`` / ``bc3d.tet`` mesh reader (fes/mesh/io_cst.py).

The fixtures are minimal hand-written CST files in ``tmp_path``; every expected
value is computed by hand from the file contents.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.mesh.constants import MAX_LABEL
from fes.mesh.io_cst import (
    mesh3d_from_cst,
    read_bc3d,
    read_cst_metadata,
    read_tet,
)

TET = """\
// CST tetrahedral mesh version 2.0
// Topological mesh-entity counts: #elements #faces #edges #nodes
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 4 6 4
// NODES
// NodeID, X, Y, Z, Type, UID
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 0.0 0.0 0.0 0 0
2 1.0 0.0 0.0 0 0
3 0.0 1.0 0.0 0 0
4 0.0 0.0 1.0 0 0
// EDGES
// EdgeID, NodeID0, NodeID1, Type, UID
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 1 2 0 0
2 1 3 0 0
3 1 4 0 0
4 2 3 0 0
5 2 4 0 0
6 3 4 0 0
// FACES
// FaceID, EdgeID0, EdgeID1, EdgeID2, FaceType, UID
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 1 2 4 0 0
2 1 3 5 0 0 P
3 2 3 6 0 0
4 4 5 6 0 0
// Elements by nodes
// ElemID, NodeID0, NodeID1, NodeID2, NodeID3
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 1 2 3 4
// Object3D GroupID, #Elems <newline> ElemID list
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
5 1
1
// Object2D GroupID, #Faces <newline> FaceID list
// Face 1 is listed in groups 1 and 9; group 1 wins.
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 1
1
2 1
2
9 1
1
"""

BC3D = """\
// Number 3D OBJECTS:
// ^^^^^^^^^^^^^^^^^^
1
// Obj3D_ID, MediaCode (2=PEC)
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^
5 2
>> Material name:
pecmetal
// Number 2D OBJECTS:
// ^^^^^^^^^^^^^^^^^^
2
// Obj2D_ID, BCCode (1=PEC, 6=OPEN, 3=RHO)
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
1 1
pec boundary
2 6
3 3
rho boundary
// Number 1D OBJECTS:
// ^^^^^^^^^^^^^^^^^^
2
// Obj1D_ID, BCCode (0=Reg,1=PEC,2=PMC,3=PORT,4=Lumped):
// ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
0 0
1 5
1 + 1 2 35
"""


def _write(tmp_path, name: str, content: str):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_read_tet_counts_and_coordinates(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    mesh = read_tet(tet_path)

    assert mesh.nodes == {
        1: (0.0, 0.0, 0.0),
        2: (1.0, 0.0, 0.0),
        3: (0.0, 1.0, 0.0),
        4: (0.0, 0.0, 1.0),
    }
    assert mesh.edges == {
        1: (1, 2),
        2: (1, 3),
        3: (1, 4),
        4: (2, 3),
        5: (2, 4),
        6: (3, 4),
    }
    #: Face 2's line carries a trailing flag ("P"); only the edge ids count.
    assert mesh.faces == {
        1: (1, 2, 3),
        2: (1, 2, 4),
        3: (1, 3, 4),
        4: (2, 3, 4),
    }
    assert mesh.tets == {1: (1, 2, 3, 4)}


def test_read_tet_object_groups(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    mesh = read_tet(tet_path)

    assert mesh.object3d == [(5, [1])]
    assert mesh.object2d == [(1, [1]), (2, [2]), (9, [1])]


def test_read_bc3d_materials_and_boundaries(tmp_path) -> None:
    bc_path = _write(tmp_path, "bcdemo.tet", BC3D)
    materials, boundaries, port_defs = read_bc3d(bc_path)

    assert set(materials) == {5}
    solid = materials[5]
    assert solid.name == "pecmetal"
    assert solid.epsr == 1.0 and solid.mur == 1.0 and solid.sigma == 0.0
    assert solid.label == 5

    assert port_defs == [(2, 1, 35.0)]

    assert [(b.name, b.label, b.type, b.num_modes) for b in boundaries] == [
        ("pec boundary", 1, "PerfectE", 1),
        ("", 2, "Radiation", 1),
        ("rho boundary", 3, "LumpedPort", 1),
    ]


def test_read_bc3d_warns_on_default_material(tmp_path, caplog) -> None:
    bc_path = _write(tmp_path, "bcdemo.tet", BC3D)
    with caplog.at_level("WARNING"):
        read_bc3d(bc_path)
    assert any("defaulting to epsr=1, mur=1" in rec.getMessage() for rec in caplog.records)


def test_mesh3d_from_cst_builds_the_mesh(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    bc_path = _write(tmp_path, "bcdemo.tet", BC3D)
    mesh = mesh3d_from_cst(tet_path, bc_path, name="demo")

    assert mesh.name == "demo"
    assert mesh.n_nodes == 4
    np.testing.assert_array_equal(mesh.tetras, [[0, 1, 2, 3]])
    np.testing.assert_array_equal(mesh.tet_labels, [5])
    #: Face 1 is claimed by groups 1 and 9; the first group wins.
    #: Face 2 is overridden by the 1D port definition (1 + 1 2) to LumpedPort.
    np.testing.assert_array_equal(mesh.face_labels, [1, 1000000, MAX_LABEL, MAX_LABEL])
    np.testing.assert_array_equal(mesh.edge_labels, np.zeros(6, dtype=np.int64))

    assert set(mesh.materials) == {5}
    solid = mesh.materials[5]
    assert solid.name == "pecmetal" and solid.label == 5

    assert [(b.name, b.label, b.type) for b in mesh.boundaries] == [
        ("pec boundary", 1, "PerfectE"),
        ("", 2, "Radiation"),
        ("rho boundary", 3, "LumpedPort"),
        ("port_0", 1000000, "LumpedPort"),
    ]
    port = next(b for b in mesh.boundaries if b.name == "port_0")
    assert port.impedance == 35.0

    #: Topology got built.
    assert mesh.face_edges is not None and mesh.face_edges.shape == (4, 3)
    assert mesh.tet_edges is not None and mesh.tet_edges.shape == (1, 6)
    assert mesh.tet_faces is not None and mesh.tet_faces.shape == (1, 4)
    assert mesh.face_adj_tet is not None and len(mesh.face_adj_tet) == 4


def test_mesh3d_from_cst_without_bc_file(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    mesh = mesh3d_from_cst(tet_path)

    assert mesh.materials == {}
    assert mesh.boundaries == []
    #: Boundary labels come from the .tet Object2D groups even without a bc file.
    np.testing.assert_array_equal(mesh.face_labels, [1, 2, MAX_LABEL, MAX_LABEL])
    assert mesh.name == "demo"


def test_mesh3d_from_cst_resolves_sibling_bc3d(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    _write(tmp_path, "bcdemo.tet", BC3D)
    mesh = mesh3d_from_cst(tet_path)

    assert [(b.label, b.type) for b in mesh.boundaries] == [
        (1, "PerfectE"),
        (2, "Radiation"),
        (3, "LumpedPort"),
        (1000000, "LumpedPort"),
    ]
    port = next(b for b in mesh.boundaries if b.label == 1000000)
    assert port.impedance == 35.0


def test_read_cst_metadata(tmp_path) -> None:
    tet_path = _write(tmp_path, "demo.tet", TET)
    _write(tmp_path, "bcdemo.tet", BC3D)
    info = read_cst_metadata(tet_path, name="demo")

    assert info.name == "demo"
    assert info.dimension == 3
    assert info.n_nodes == 4
    assert info.n_faces == 4
    assert [s.label for s in info.solids] == [5]
    assert [(b.label, b.type) for b in info.boundaries] == [
        (1, "PerfectE"),
        (2, "Radiation"),
        (3, "LumpedPort"),
        (1000000, "LumpedPort"),
    ]
    port = next(b for b in info.boundaries if b.label == 1000000)
    assert port.impedance == 35.0
