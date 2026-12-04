"""HFSS ``.hfss`` project reader.

ElectroSoft's native mesh pipeline reads Triangle/TetGen ``.poly`` files, and
CST exports come as ``.tet``/``bc3d.tet`` pairs.  HFSS exports a project as a
``<name>.hfss`` text project plus the mesh it solves on: ``current.pnt``
(nodes), ``current.fac`` (faces with boundary tags) and ``current.hyd``
(tetrahedra).  This module parses those files and builds a
:class:`fes.mesh.mesh3d.Mesh3D` so the imported HFSS projects can be solved
directly with ``fes run``, mirroring EPCOS' ``src/io/hfss.cpp``.

File layout of an HFSS model directory (one project per directory)::

    <name>.hfss        project: materials, solids, boundaries
    current.pnt        nodes:      "points N" then "p id x y z"
    current.fac        faces:      "faces_v2 N" then tagged face records
    current.hyd        tetrahedra: "hydras N" then hydra records

All ids in the HFSS files are 1-indexed; they are remapped to 0-based row
indices here.  Only tetrahedra belonging to solids with ``SolveInside=true``
are kept (the rest of the exported domain is dropped, exactly as the C++
importer does), and nodes/faces are compacted in first-use order.

Boundary types
--------------

HFSS ``BoundType`` values map to ElectroSoft boundary names:

* ``Perfect E`` -> ``PerfectE``
* ``Perfect H`` -> ``PerfectH``
* ``Radiation`` -> ``Radiation``
* ``Wave Port`` -> ``WavePort``
* ``Lumped Port`` -> ``LumpedPort``
* ``Finite Conductivity`` -> ``PerfectE`` (no loss model is ported yet)

Anything else falls back to ``PerfectH`` with a warning.

Face labeling
-------------

``current.fac`` tags each face with one or more HFSS face tags, and its
``NumFaces`` table maps tags to solid labels.  A face receives a boundary
label when one of its tags appears in a boundary's ``Faces(...)`` list, or
when one of its tags maps (through ``NumFaces``) to a solid listed in the
boundary's ``Objects(...)`` list; later boundaries win on ties.  Unmarked
faces get :data:`fes.mesh.constants.MAX_LABEL`.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from .constants import MAX_LABEL
from .mesh3d import Mesh3D
from .poly_header import Boundary, ModelInfo, Solid

logger = logging.getLogger(__name__)

__all__ = [
    "read_hfss",
    "mesh3d_from_hfss",
    "read_hfss_metadata",
]

#: HFSS ``BoundType`` (spaces removed) -> ElectroSoft boundary type name.
_HFSS_BC_TYPE_MAP: Dict[str, str] = {
    "PerfectE": "PerfectE",
    "PerfectH": "PerfectH",
    "Radiation": "Radiation",
    "WavePort": "WavePort",
    "LumpedPort": "LumpedPort",
    "FiniteConductivity": "PerfectE",
}


def _hfss_bc_type(raw: str) -> str:
    """Map an HFSS ``BoundType`` string to an ElectroSoft boundary name."""
    key = raw.replace("'", "").replace(" ", "")
    if key in _HFSS_BC_TYPE_MAP:
        return _HFSS_BC_TYPE_MAP[key]
    logger.warning(
        "HFSS boundary type %r has no ElectroSoft equivalent; using PerfectH",
        raw,
    )
    return "PerfectH"


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


_BEGIN_RE = re.compile(r"^\s*\$begin\s+'([^']+)'\s*$")
_END_RE = re.compile(r"^\s*\$end\s+'([^']+)'\s*$")
_KV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


@dataclass
class _HfssMaterial:
    """Material properties from the HFSS ``Materials`` block."""

    name: str
    permittivity: float = 1.0
    permeability: float = 1.0
    conductivity: float = 0.0
    dielectric_loss_tangent: float = 0.0


@dataclass
class _HfssPart:
    """A top-level geometry part from the HFSS ``ToplevelParts`` block."""

    name: str
    material: str = ""
    part_id: int = -1  # ParentPartID of the last operation; matches hydra ids
    solve_inside: bool = False


@dataclass
class _HfssBoundary:
    """A boundary assignment from the HFSS ``Boundaries`` block."""

    name: str
    type: str = "PerfectH"
    num_modes: int = 1
    label: int = 0  # assigned in project order by read_hfss
    faces: List[int] = field(default_factory=list)   # HFSS face tags
    solids: List[int] = field(default_factory=list)  # solid labels


@dataclass
class HfssProject:
    """Parsed HFSS project: materials, solids and boundaries."""

    materials: Dict[str, _HfssMaterial] = field(default_factory=dict)
    parts: List[_HfssPart] = field(default_factory=list)
    boundaries: List[_HfssBoundary] = field(default_factory=list)


def read_hfss(hfss_path: str | Path) -> HfssProject:
    """Parse an HFSS ``.hfss`` project file.

    Returns the materials, top-level parts and boundaries declared in the
    project.  Nodes, faces and tetrahedra live in the sibling ``current.*``
    files and are read by :func:`mesh3d_from_hfss`.
    """
    path = Path(hfss_project := hfss_path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    project = HfssProject()
    stack: List[str] = []  # section names, plus ("mat"/"part"/...) markers
    material: Optional[_HfssMaterial] = None
    part: Optional[_HfssPart] = None
    boundary: Optional[_HfssBoundary] = None
    in_attr = in_op = False

    for line in lines:
        s = line.strip()
        begin = _BEGIN_RE.match(s)
        if begin:
            name = begin.group(1)
            if name in ("Materials", "ToplevelParts", "Boundaries"):
                stack.append(name)
            elif stack and stack[-1] == "Materials":
                material = _HfssMaterial(name=_strip_quotes(name))
                stack.append(("mat", name))
            elif stack and stack[-1] == "ToplevelParts" and name == "GeometryPart":
                part = _HfssPart(name=_strip_quotes(name))
                stack.append(("part", name))
            elif part is not None and name == "Attributes":
                in_attr = True
                stack.append(("attr", name))
            elif part is not None and name == "Operation":
                in_op = True
                stack.append(("op", name))
            elif stack and stack[-1] == "Boundaries" and name != "Modes":
                boundary = _HfssBoundary(name=_strip_quotes(name))
                stack.append(("bound", name))
            continue

        end = _END_RE.match(s)
        if end:
            name = end.group(1)
            if stack and isinstance(stack[-1], tuple) and stack[-1][-1] == name:
                kind = stack.pop()
                if kind[0] == "mat":
                    assert material is not None
                    project.materials[material.name] = material
                    material = None
                elif kind[0] == "part":
                    assert part is not None
                    project.parts.append(part)
                    part = None
                    in_attr = in_op = False
                elif kind[0] == "attr":
                    in_attr = False
                elif kind[0] == "op":
                    in_op = False
                elif kind[0] == "bound":
                    assert boundary is not None
                    project.boundaries.append(boundary)
                    boundary = None
            elif stack and stack[-1] == name:
                stack.pop()
            continue

        kv = _KV_RE.match(s)
        if kv:
            key, val = kv.group(1), kv.group(2)
            if material is not None and key in (
                "permittivity",
                "permeability",
                "conductivity",
                "dielectric_loss_tangent",
            ):
                try:
                    setattr(material, key, float(_strip_quotes(val)))
                except ValueError:
                    pass
            if in_attr and part is not None:
                if key == "Name":
                    part.name = _strip_quotes(val)
                elif key in ("MaterialName", "MaterialValue"):
                    part.material = _strip_quotes(val)
                elif key == "SolveInside":
                    part.solve_inside = _strip_quotes(val).lower() == "true"
            if in_op and part is not None and key == "ParentPartID":
                try:
                    part.part_id = int(val)
                except ValueError:
                    pass

        if boundary is not None:
            if key := _bound_scalar(s, boundary):
                continue
            _bound_list(s, boundary)

    # Boundary labels are assigned in project order, mirroring the C++
    # importer (bnd->label = fac_bc.size()).
    for index, boundary in enumerate(project.boundaries):
        boundary.label = index

    return project


def _bound_scalar(s: str, boundary: _HfssBoundary) -> Optional[bool]:
    if s.startswith("BoundType="):
        boundary.type = _hfss_bc_type(s.split("=", 1)[1])
        return True
    if s.startswith("NumModes="):
        try:
            boundary.num_modes = int(s.split("=", 1)[1])
        except ValueError:
            pass
        return True
    return None


def _bound_list(s: str, boundary: _HfssBoundary) -> None:
    if s.startswith("Faces("):
        boundary.faces = _ints_in_parens(s)
    elif s.startswith("Objects("):
        boundary.solids = _ints_in_parens(s)


def _ints_in_parens(s: str) -> List[int]:
    start = s.find("(")
    if start < 0:
        return []
    return [int(match) for match in re.findall(r"\d+", s[start + 1:])]


def _read_points(path: Path) -> Dict[int, Tuple[float, float, float]]:
    """Parse ``current.pnt``: ``points N`` then ``p id x y z``."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0].split()[0] != "points":
        raise ValueError(f"{path} is not of points type")
    nodes: Dict[int, Tuple[float, float, float]] = {}
    expected = int(lines[0].split()[1])
    count = 0
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 5 or parts[0] != "p":
            continue
        nid = int(parts[1])
        nodes[nid] = (float(parts[2]), float(parts[3]), float(parts[4]))
        count += 1
    if count != expected:
        logger.warning(
            "%s declared %d points but parsed %d", path, expected, count
        )
    return nodes


def _read_faces(
    path: Path,
) -> Tuple[Dict[int, Tuple[int, int, int]], Dict[int, List[int]], Dict[int, int]]:
    """Parse ``current.fac``.

    Returns ``(faces, face_tags, tag_to_label)`` where ``faces`` maps the 1-based
    face id to its node triple, ``face_tags`` maps the face id to its HFSS
    tags, and ``tag_to_label`` maps a tag to the solid label from the
    ``NumFaces`` table.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0].split()[0] != "faces_v2":
        raise ValueError(f"{path} is not of faces_v2 type")

    faces: Dict[int, Tuple[int, int, int]] = {}
    face_tags: Dict[int, List[int]] = {}
    index = 1
    n = len(lines)
    while index < n:
        parts = lines[index].split()
        if not parts:
            index += 1
            continue
        if parts[0] == "end_face":
            index += 1
            break
        if parts[0] != "f" or len(parts) < 7:
            index += 1
            continue
        fid = int(parts[1])
        nodes = (int(parts[2]), int(parts[3]), int(parts[4]))
        # parts[5] == 'h', then two skip fields, then the tag count and tags.
        try:
            tag_count = int(parts[8])
            tags = [int(t) for t in parts[9:9 + tag_count]]
        except (IndexError, ValueError):
            tags = []
        faces[fid] = nodes
        face_tags[fid] = tags
        index += 1

    tag_to_label: Dict[int, int] = {}
    if index < n and lines[index].split()[:1] == ["NumFaces"]:
        try:
            count = int(lines[index].split()[1])
        except (IndexError, ValueError):
            count = 0
        index += 1
        for _ in range(count):
            if index >= n:
                break
            pair = lines[index].split()
            index += 1
            if len(pair) >= 2:
                try:
                    tag_to_label[int(pair[0])] = int(pair[1])
                except ValueError:
                    pass
    return faces, face_tags, tag_to_label


def _read_hydras(
    path: Path,
) -> Tuple[
    List[Tuple[int, int, int, int]],  # tet node ids (1-based), per record
    List[Tuple[int, int, int, int]],  # tet face ids (1-based), per record
    List[int],                        # solid id stamped on each tet
]:
    """Parse ``current.hyd``.

    Returns three parallel lists indexed by tetrahedron record order:
    ``(tet_nodes, tet_faces, hfss_id)``.  A hydra record stores both the four
    node ids (``h`` line) and the four face ids (``f`` line); ``hfss_id`` is
    the solid id stamped on the tet (the ``s`` record).
    """
    lines = [
        line
        for line in path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
        if line.strip()
    ]
    if not lines or lines[0].split()[0] != "hydras":
        raise ValueError(f"{path} is not of hydras type")

    tet_nodes: List[Tuple[int, int, int, int]] = []
    tet_faces: List[Tuple[int, int, int, int]] = []
    hfss_id: List[int] = []
    index = 1
    n = len(lines)
    while index < n:
        parts = lines[index].split()
        index += 1
        if not parts or parts[0] != "h":
            continue
        if len(parts) < 5:
            break
        nodes_ids = tuple(int(x) for x in parts[2:6])
        if index >= n:
            break
        face_parts = lines[index].split()
        index += 1
        if len(face_parts) < 5 or face_parts[0] != "f":
            break
        faces_ids = tuple(int(x) for x in face_parts[1:5])
        # Skip the ``b`` (region flags) and ``l`` (edge ids) records.
        while index < n and lines[index].split()[:1] not in (["s"], ["h"]):
            index += 1
        solid = 0
        if index < n and lines[index].split()[:1] == ["s"]:
            try:
                solid = int(lines[index].split()[1])
            except (IndexError, ValueError):
                solid = 0
            index += 1
        tet_nodes.append(nodes_ids)
        tet_faces.append(faces_ids)
        hfss_id.append(solid)
    return tet_nodes, tet_faces, hfss_id


def _label_face(
    tags: List[int],
    tag_to_label: Dict[int, int],
    boundaries: List[_HfssBoundary],
) -> int:
    """Label one face the way the C++ importer does.

    Faces listed in a boundary's ``Faces(...)`` take the boundary label;
    otherwise a face whose tag maps (via ``NumFaces``) to a solid in a
    boundary's ``Objects(...)`` takes that label.  Later boundaries win.
    """
    label = MAX_LABEL
    tag_set = set(tags)
    for boundary in boundaries:
        if tag_set & set(boundary.faces):
            label = boundary.label
        elif boundary.solids and any(
            tag_to_label.get(tag) in boundary.solids for tag in tags
        ):
            label = boundary.label
    return label


def mesh3d_from_hfss(
    hfss_path: str | Path,
    *,
    name: str = "",
) -> Mesh3D:
    """Build a :class:`Mesh3D` from an HFSS project directory.

    *hfss_path* is the ``<name>.hfss`` project file; ``current.pnt``,
    ``current.fac`` and ``current.hyd`` are read from the same directory.
    """
    path = Path(hfss_path)
    directory = path.parent
    project = read_hfss(path)
    nodes_raw = _read_points(directory / "current.pnt")
    faces_raw, face_tags, tag_to_label = _read_faces(directory / "current.fac")
    tet_nodes_raw, tet_faces_raw, hfss_id = _read_hydras(directory / "current.hyd")

    # Select the tetrahedra of the solve-inside solids, mirroring
    # preprocessing::Createmesh: only flagged tets survive.
    keep_flags = [False] * len(tet_nodes_raw)
    part_of_tet: List[Optional[int]] = [None] * len(tet_nodes_raw)
    for part_index, part in enumerate(project.parts):
        if not part.solve_inside or part.part_id < 0:
            continue
        for tet_index, solid in enumerate(hfss_id):
            if solid == part.part_id:
                keep_flags[tet_index] = True
                part_of_tet[tet_index] = part_index

    kept = [i for i, flag in enumerate(keep_flags) if flag]
    if not kept:
        raise ValueError(
            f"{path}: no tetrahedra belong to a solve-inside solid; "
            "nothing to mesh"
        )

    # Materials: one label per solve-inside part (in project order), only for
    # parts that actually own kept tetrahedra.
    part_label: Dict[int, int] = {}
    materials: Dict[int, Solid] = {}
    for tet_index in kept:
        part_index = part_of_tet[tet_index]
        if part_index in part_label:
            continue
        part = project.parts[part_index]
        material_props = project.materials.get(part.material)
        if material_props is None:
            logger.warning(
                "part %r uses material %r which is not defined in the HFSS "
                "project; skipping its material", part.name, part.material
            )
            continue
        label = len(materials)
        part_label[part_index] = label
        materials[label] = Solid(
            name=part.name,
            material=part.material,
            epsr=material_props.permittivity,
            mur=material_props.permeability,
            sigma=material_props.conductivity,
            tand=material_props.dielectric_loss_tangent,
            label=label,
        )

    # Compact tetrahedra in original record order.
    tetras = np.zeros((len(kept), 4), dtype=np.int64)
    tet_labels = np.zeros(len(kept), dtype=np.int64)
    for new_id, tet_index in enumerate(kept):
        part_index = part_of_tet[tet_index]
        tet_labels[new_id] = part_label.get(part_index, MAX_LABEL)

    # Compact nodes in first-use order (the oracle iterates kept tets in
    # record order and their four node ids in hydra order).
    node_map: Dict[int, int] = {}
    for tet_index in kept:
        for nid in tet_nodes_raw[tet_index]:
            if nid not in node_map:
                node_map[nid] = len(node_map)
    ordered_nids = sorted(node_map, key=node_map.__getitem__)
    nodes = np.asarray([nodes_raw[nid] for nid in ordered_nids], dtype=float)

    # Compact faces in first-use order, carrying their boundary labels.
    face_map: Dict[int, int] = {}
    face_rows: List[Tuple[int, int, int]] = []
    face_label_list: List[int] = []
    for tet_index in kept:
        for fid in tet_faces_raw[tet_index]:
            if fid not in face_map:
                face_map[fid] = len(face_rows)
                face_rows.append(tuple(node_map[nid] for nid in faces_raw[fid]))
                face_label_list.append(
                    _label_face(
                        face_tags.get(fid, []), tag_to_label, project.boundaries
                    )
                )
    faces = np.asarray(face_rows, dtype=np.int64)
    face_labels = np.asarray(face_label_list, dtype=np.int64)

    for new_id, tet_index in enumerate(kept):
        tetras[new_id] = [node_map[nid] for nid in tet_nodes_raw[tet_index]]

    mesh = Mesh3D(
        nodes=nodes,
        tetras=tetras,
        tet_labels=tet_labels,
        edges=_unique_edges(faces),
        edge_labels=np.zeros(0, dtype=np.int64),
        faces=faces,
        face_labels=face_labels,
        materials=materials,
        boundaries=[
            Boundary(
                name=boundary.name,
                label=boundary.label,
                type=boundary.type,
                num_modes=boundary.num_modes,
            )
            for boundary in project.boundaries
        ],
        name=name or path.stem,
    )
    mesh.build_topology()
    return mesh


def _unique_edges(faces: np.ndarray) -> np.ndarray:
    """Unique sorted node pairs referenced by *faces*."""
    pairs: set[Tuple[int, int]] = set()
    for face in faces:
        a, b, c = (int(v) for v in face)
        for pair in ((a, b), (a, c), (b, c)):
            pairs.add(pair if pair[0] < pair[1] else (pair[1], pair[0]))
    if not pairs:
        return np.zeros((0, 2), dtype=np.int64)
    return np.asarray(sorted(pairs), dtype=np.int64)


def read_hfss_metadata(
    hfss_path: str | Path, name: Optional[str] = None
) -> ModelInfo:
    """Read ``.hfss`` model metadata (dimension, counts, solids, boundaries)."""
    path = Path(hfss_path)
    directory = path.parent
    project = read_hfss(path)
    nodes_raw = _read_points(directory / "current.pnt")
    faces_raw, _face_tags, _tag_to_label = _read_faces(directory / "current.fac")

    materials: Dict[int, Solid] = {}
    for part in project.parts:
        if not part.solve_inside or part.part_id < 0:
            continue
        material_props = project.materials.get(part.material)
        if material_props is None:
            continue
        label = len(materials)
        materials[label] = Solid(
            name=part.name,
            material=part.material,
            epsr=material_props.permittivity,
            mur=material_props.permeability,
            sigma=material_props.conductivity,
            tand=material_props.dielectric_loss_tangent,
            label=label,
        )

    boundaries = [
        Boundary(
            name=boundary.name,
            label=index,
            type=boundary.type,
            num_modes=boundary.num_modes,
        )
        for index, boundary in enumerate(project.boundaries)
    ]

    return ModelInfo(
        name=name or path.stem,
        path=str(path),
        dimension=3,
        formula=None,
        n_nodes=len(nodes_raw),
        n_faces=len(faces_raw),
        solids=sorted(materials.values(), key=lambda solid: solid.label),
        boundaries=boundaries,
    )
