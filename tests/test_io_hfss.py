"""Tests for the HFSS ``.hfss`` mesh reader (fes/mesh/io_hfss.py).

The fixtures are minimal hand-written HFSS project directories in ``tmp_path``;
every expected value is computed by hand from the file contents.  One
integration test also reads the committed ``data/MagicT`` project.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from fes.api import load_model, mesh
from fes.mesh.constants import MAX_LABEL
from fes.paths import list_models, model_path
from fes.mesh.io_hfss import (
    mesh3d_from_hfss,
    read_hfss,
    read_hfss_metadata,
)

PROJECT = """\
$begin 'Materials'
$begin 'vacuum'
permittivity='1'
permeability='1'
$end 'vacuum'
$end 'Materials'
$begin 'ToplevelParts'
$begin 'GeometryPart'
$begin 'Attributes'
Name='Box1'
MaterialName='vacuum'
SolveInside=true
$end 'Attributes'
$begin 'Operation'
ParentPartID=7
$end 'Operation'
$end 'GeometryPart'
$end 'ToplevelParts'
$begin 'Boundaries'
$begin 'PerfE1'
BoundType='Perfect E'
NumModes=1
Faces(63)
$end 'PerfE1'
$end 'Boundaries'
"""

PNT = """\
points 4
p 1 0.0 0.0 0.0
p 2 1.0 0.0 0.0
p 3 0.0 1.0 0.0
p 4 0.0 0.0 1.0
"""

FAC = """\
faces_v2 4
f 1 1 2 3 h 0 0 1 63
f 2 1 2 4 h 0 0 1 65
f 3 1 3 4 h 0 0 0
f 4 2 3 4 h 0 0 0
end_face
NumFaces 2
63 7
65 7
"""

HYD = """\
hydras 2
h 1 1 2 3 4
f 1 1 2 3 4
b 0 0 0 0 0
l 0 0 0 0 0 0
s 7
h 2 1 2 4 3
f 2 1 2 4 3
b 0 0 0 0 0
l 0 0 0 0 0 0
s 7
"""


def _write_project(tmp_path, name: str = "demo") -> Path:
    directory = tmp_path / name
    directory.mkdir()
    (directory / f"{name}.hfss").write_text(PROJECT, encoding="utf-8")
    (directory / "current.pnt").write_text(PNT, encoding="utf-8")
    (directory / "current.fac").write_text(FAC, encoding="utf-8")
    (directory / "current.hyd").write_text(HYD, encoding="utf-8")
    return directory / f"{name}.hfss"


def test_read_hfss_parses_project(tmp_path) -> None:
    hfss_path = _write_project(tmp_path)
    project = read_hfss(hfss_path)

    assert set(project.materials) == {"vacuum"}
    material = project.materials["vacuum"]
    assert material.permittivity == 1.0 and material.permeability == 1.0

    assert len(project.parts) == 1
    part = project.parts[0]
    assert part.name == "Box1"
    assert part.material == "vacuum"
    assert part.part_id == 7
    assert part.solve_inside

    assert len(project.boundaries) == 1
    boundary = project.boundaries[0]
    assert boundary.name == "PerfE1"
    assert boundary.type == "PerfectE"
    assert boundary.num_modes == 1
    assert boundary.label == 0
    assert boundary.faces == [63]


def test_mesh3d_from_hfss_builds_the_mesh(tmp_path) -> None:
    hfss_path = _write_project(tmp_path)
    mesh = mesh3d_from_hfss(hfss_path, name="demo")

    assert mesh.name == "demo"
    assert mesh.n_nodes == 4
    #: normalize_order() sorts each tet row ascending, so the two hydras
    #: (same four nodes, opposite orientation) collapse to one row each.
    np.testing.assert_array_equal(
        mesh.tetras, [[0, 1, 2, 3], [0, 1, 2, 3]]
    )
    #: Both tetrahedra belong to the Box1 solid (material label 0).
    np.testing.assert_array_equal(mesh.tet_labels, [0, 0])
    #: Edges come from the faces; edge labels are left to the assembler.
    assert mesh.edge_labels.size == 0
    #: Face 1 carries tag 63, listed by the PerfE1 boundary; the others are
    #: unmarked (MAX_LABEL).
    np.testing.assert_array_equal(
        mesh.face_labels, [0, MAX_LABEL, MAX_LABEL, MAX_LABEL]
    )

    assert set(mesh.materials) == {0}
    solid = mesh.materials[0]
    assert solid.name == "Box1"
    assert solid.material == "vacuum"
    assert solid.epsr == 1.0 and solid.mur == 1.0
    assert solid.label == 0

    assert [(b.name, b.label, b.type, b.num_modes) for b in mesh.boundaries] == [
        ("PerfE1", 0, "PerfectE", 1)
    ]

    #: Topology got built.
    assert mesh.face_edges is not None and mesh.face_edges.shape == (4, 3)
    assert mesh.tet_edges is not None and mesh.tet_edges.shape == (2, 6)
    assert mesh.tet_faces is not None and mesh.tet_faces.shape == (2, 4)
    assert mesh.face_adj_tet is not None and len(mesh.face_adj_tet) == 4


def test_mesh3d_from_hfss_drops_non_solve_inside_tets(tmp_path) -> None:
    directory = _write_project(tmp_path).parent
    #: Only the last "s 7" record changes (the two s records are not adjacent
    #: in the file, so a simple substring replace would be a no-op).
    hyd = "s 9".join(HYD.rsplit("s 7", 1))
    (directory / "current.hyd").write_text(hyd, encoding="utf-8")
    mesh = mesh3d_from_hfss(directory / "demo.hfss")
    #: Only the tet stamped with the part id (7) survives.
    assert mesh.n_tetras == 1
    np.testing.assert_array_equal(mesh.tet_labels, [0])


def test_read_hfss_metadata(tmp_path) -> None:
    hfss_path = _write_project(tmp_path)
    info = read_hfss_metadata(hfss_path, name="demo")

    assert info.name == "demo"
    assert info.dimension == 3
    assert info.n_nodes == 4
    assert info.n_faces == 4
    assert [(s.name, s.material, s.epsr, s.label) for s in info.solids] == [
        ("Box1", "vacuum", 1.0, 0)
    ]
    assert [(b.name, b.label, b.type) for b in info.boundaries] == [
        ("PerfE1", 0, "PerfectE")
    ]


def test_magic_t_project_meshes() -> None:
    """The committed MagicT HFSS project yields a valid 3D mesh."""
    mesh = mesh3d_from_hfss("data/MagicT/MagicT.hfss", name="MagicT")

    assert mesh.n_nodes == 3589
    #: Only tetrahedra stamped with Box1's id (6) survive.
    assert mesh.n_tetras == 16411
    assert mesh.n_faces == 34269
    assert mesh.n_edges == 21446
    np.testing.assert_array_equal(mesh.tet_labels, np.zeros(16411, dtype=np.int64))
    assert set(mesh.materials) == {0}
    assert mesh.materials[0].epsr == 1.0
    #: Boundary labels come from the face-tag intersection in current.fac.
    assert {int(l) for l in np.unique(mesh.face_labels)} == {
        0,
        1,
        2,
        3,
        4,
        MAX_LABEL,
    }
    assert [(b.name, b.type) for b in mesh.boundaries] == [
        ("PerfE1", "PerfectE"),
        ("WavePort1", "WavePort"),
        ("WavePort2", "WavePort"),
        ("WavePort3", "WavePort"),
        ("WavePort4", "WavePort"),
    ]
    mesh.build_topology()  # idempotent


def test_api_loads_and_meshes_magic_t() -> None:
    info = load_model("MagicT")
    assert info.dimension == 3
    assert Path(info.path).suffix == ".hfss"
    assert info.path.endswith("data/MagicT/MagicT.hfss")

    result = mesh("MagicT", dry_run=False)
    assert result["dimension"] == 3
    assert result["n_tetras"] == 16411
    assert result["cache"] is None


def test_magic_t_is_listed_as_a_model() -> None:
    path = model_path("MagicT")
    assert Path(path).suffix == ".hfss"
    assert Path(path).name == "MagicT.hfss"
    assert "MagicT" in list_models()
