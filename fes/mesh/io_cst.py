"""CST ``.tet`` / ``bc3d.tet`` mesh reader.

ElectroSoft's native mesh pipeline reads Triangle/TetGen ``.poly`` files.
CST exports tetrahedral meshes as ``<project>.tet`` with boundary conditions
in ``bc<project>.tet`` (the same format read by EPCOS' ``CST_MeshReader``).
This module parses those files and builds an :class:`fes.mesh.mesh3d.Mesh3D`
so the imported CST projects can be solved directly with ``fes run``.

File format (CST tetrahedral mesh, version 2.0).  All IDs are 1-indexed and
every section header is a comment line (``// ...``):

* ``NODES``       ``NodeID X Y Z Type UID``
* ``EDGES``       ``EdgeID NodeID0 NodeID1 Type UID``
* ``FACES``       ``FaceID EdgeID0 EdgeID1 EdgeID2 FaceType UID``
  (a negative edge id means the edge is traversed backwards)
* elements        ``ElemID NodeID0 NodeID1 NodeID2 NodeID3`` (the tetrahedra)
* ``Object3D``    ``GroupID #Elems ElemID...``          (material groups)
* ``Object2D``    ``GroupID #Faces FaceID...``          (boundary faces)
* ``Object1D``    ``GroupID #Edges EdgeID...``
* ``Object0D``    ``GroupID #Nodes NodeID...``

``bc3d.tet``:

* 3D objects ``Obj3D_ID MediaCode``, optionally followed by
  ``>> Material name:`` and a name line
* 2D objects ``Obj2D_ID BCCode``, optionally followed by a name line
* 1D objects ``Obj1D_ID BCCode``

BC codes: 0=Reg, 1=PEC, 2=PMC, 3=RHO, 4=OHM, 5=PORT, 6=OPEN, ...

Elements that belong to no Object3D group and faces that belong to no
Object2D group (interior faces) are labelled ``MAX_LABEL`` and fall back to
vacuum / an unmarked interior face, exactly like the TetGen path.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from .constants import MAX_LABEL
from .mesh3d import Mesh3D
from .poly_header import Boundary, ModelInfo, Solid

logger = logging.getLogger(__name__)

__all__ = [
    "read_tet",
    "read_bc3d",
    "mesh3d_from_cst",
    "read_cst_metadata",
]

#: CST boundary code -> ElectroSoft boundary type.
#: 1=PEC -> PerfectE, 2=PMC -> PerfectH, 3=RHO -> LumpedPort,
#: 5=PORT -> WavePort, 6=OPEN -> Radiation, 7=EXPANDEDOPEN -> Radiation,
#: 0=Reg -> PerfectH.  Codes without a direct equivalent fall back to
#: PerfectH with a warning.
_CST_BC_TYPE_MAP: Dict[int, str] = {
    0: "PerfectH",
    1: "PerfectE",
    2: "PerfectH",
    3: "LumpedPort",
    5: "WavePort",
    6: "Radiation",
    7: "Radiation",
}

_MEDIA_CODE_NAMES = {
    0: "Iso3D",
    1: "LossyIso3D",
    2: "PEC",
    3: "Aniso3D",
    4: "LossyAniso3D",
    5: "SurfaceImp",
}


def _cst_bc_type(code: int) -> str:
    """Map a CST boundary code to an ElectroSoft boundary type name."""
    if code in _CST_BC_TYPE_MAP:
        return _CST_BC_TYPE_MAP[code]
    logger.warning(
        "CST BC code %d has no ElectroSoft equivalent; using PerfectH", code
    )
    return "PerfectH"


#: Comment-line keywords that introduce a data section of a ``.tet`` file.
_SECTION_KEYWORDS = (
    ("NodeID, X, Y, Z", "nodes"),
    ("EdgeID, NodeID0, NodeID1", "edges"),
    ("FaceID, EdgeID0", "faces"),
    ("ElemID, FaceID0, FaceID1", "element_faces"),
    ("ElemID, NodeID0, NodeID1", "elements"),
    ("Object3D GroupID, #Elems", "object_3d"),
    ("Object2D GroupID, #Faces", "object_2d"),
    ("Object1D GroupID, #Edges", "object_1d"),
    ("Object0D GroupID, #Nodes", "object_0d"),
)

_COUNT_SECTIONS = ("nodes", "edges", "faces", "element_faces", "elements")


def _tet_sections(path: Path) -> Tuple[Dict[str, int], List[Tuple[str, List[str]]]]:
    """Yield ``(section, data_lines)`` blocks from a ``.tet`` file.

    Comment lines (``// ...``) delimit sections.  The ``// ^^^...`` underlines
    CST prints under every header are ignored, and count lines are scanned for
    (they never immediately follow their header).  Count-based sections consume
    exactly their declared number of data lines; object sections consume
    everything up to the next real comment line.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    n = len(lines)
    index = 0
    counts: Dict[str, int] = {}
    blocks: List[Tuple[str, List[str]]] = []

    section: Optional[str] = None  # current section name, None = between sections
    remaining = 0                  # data lines still to collect for *section*
    buf: List[str] = []

    def flush() -> None:
        nonlocal buf
        if buf:
            blocks.append((section, buf))  # type: ignore[arg-type]
            buf = []

    while index < n:
        line = lines[index]
        if line.startswith("//"):
            body = line[2:].strip()

            matched = False
            for keyword, name in _SECTION_KEYWORDS:
                if keyword in body:
                    # A section header closes the current (greedy) section and
                    # opens the new one.
                    flush()
                    section = name
                    remaining = (
                        counts.get(name, -1) if name in _COUNT_SECTIONS else -1
                    )
                    matched = True
                    break
            if matched:
                index += 1
                continue

            if body.startswith("Topological mesh-entity counts"):
                j = index + 1
                while j < n and lines[j].startswith("//"):
                    j += 1  # skip underlines between header and count line
                if j < n:
                    parts = lines[j].split()
                    if len(parts) >= 4:
                        counts = {
                            "elements": int(parts[0]),
                            "faces": int(parts[1]),
                            "edges": int(parts[2]),
                            "nodes": int(parts[3]),
                        }
                index = j + 1 if j < n else n
                continue

            if body.startswith(("Physical Object counts", "Number of Ports")):
                j = index + 1
                while j < n and lines[j].startswith("//"):
                    j += 1
                index = j + 1 if j < n else n
                continue

            index += 1
            continue

        # Data line.
        if section is not None and remaining != 0:
            buf.append(line)
            if remaining > 0:
                remaining -= 1
                if remaining == 0:
                    flush()
                    section = None
        index += 1

    flush()
    return counts, blocks


@dataclass
class _CstTetMesh:
    """Intermediate representation of a parsed ``.tet`` file.

    All ids are raw 1-based CST ids; :func:`mesh3d_from_cst` remaps them to
    0-based row indices (CST ids are contiguous from 1, but the map makes that
    explicit instead of assuming it).
    """

    nodes: Dict[int, Tuple[float, float, float]]  # node id -> (x, y, z)
    edges: Dict[int, Tuple[int, int]]  # edge id -> (node0, node1)
    faces: Dict[int, Tuple[int, int, int]]  # face id -> sorted node triple
    tets: Dict[int, Tuple[int, int, int, int]]  # tet id -> sorted node quad
    object3d: List[Tuple[int, List[int]]]  # (group id, [1-indexed elem ids])
    object2d: List[Tuple[int, List[int]]]  # (group id, [1-indexed face ids])


def read_tet(tet_path: str | Path) -> _CstTetMesh:
    """Parse a CST ``.tet`` file into an intermediate mesh representation.

    All ids are raw 1-based CST ids; :func:`mesh3d_from_cst` remaps them to
    0-based row indices.
    """
    path = Path(tet_path)
    _, blocks = _tet_sections(path)

    nodes: Dict[int, Tuple[float, float, float]] = {}
    edges: Dict[int, Tuple[int, int]] = {}
    faces: Dict[int, Tuple[int, int, int]] = {}
    tets: Dict[int, Tuple[int, int, int, int]] = {}
    object3d: List[Tuple[int, List[int]]] = []
    object2d: List[Tuple[int, List[int]]] = []

    for section, block in blocks:
        if section == "nodes":
            for line in block:
                parts = line.split()
                if len(parts) < 4:
                    continue
                nid = int(parts[0])
                nodes[nid] = (float(parts[1]), float(parts[2]), float(parts[3]))
        elif section == "edges":
            for line in block:
                parts = line.split()
                if len(parts) < 3:
                    continue
                eid = int(parts[0])
                edges[eid] = (int(parts[1]), int(parts[2]))
        elif section == "faces":
            for line in block:
                parts = line.split()
                if len(parts) < 4:
                    continue
                fid = int(parts[0])
                node_set: set[int] = set()
                for edge_id in parts[1:4]:
                    a, b = edges[abs(int(edge_id))]  # edges parsed before faces
                    node_set.add(a)
                    node_set.add(b)
                if len(node_set) == 3:
                    faces[fid] = tuple(sorted(node_set))  # type: ignore[arg-type]
        elif section == "elements":
            for line in block:
                parts = line.split()
                if len(parts) < 5:
                    continue
                eid = int(parts[0])
                tets[eid] = tuple(sorted(int(v) for v in parts[1:5]))  # type: ignore[arg-type]
        elif section == "object_3d":
            cursor = 0
            while cursor < len(block):
                parts = block[cursor].split()
                if len(parts) < 2:
                    cursor += 1
                    continue
                gid = int(parts[0])
                count = int(parts[1])
                elems: List[int] = []
                cursor += 1
                while cursor < len(block) and len(elems) < count:
                    tokens = block[cursor].split()
                    cursor += 1
                    if tokens:
                        elems.append(int(tokens[0]))
                object3d.append((gid, elems))
        elif section == "object_2d":
            cursor = 0
            while cursor < len(block):
                parts = block[cursor].split()
                if len(parts) < 2:
                    cursor += 1
                    continue
                gid = int(parts[0])
                count = int(parts[1])
                face_ids: List[int] = []
                cursor += 1
                while cursor < len(block) and len(face_ids) < count:
                    tokens = block[cursor].split()
                    cursor += 1
                    if tokens:
                        face_ids.append(int(tokens[0]))
                object2d.append((gid, face_ids))

    def _array(rows: Dict[int, tuple], width: int) -> np.ndarray:
        if not rows:
            return np.zeros((0, width), dtype=np.int64)
        size = max(rows)
        out = np.zeros((size, width), dtype=np.int64)
        for rid, row in rows.items():
            out[rid - 1] = row
        return out

    return _CstTetMesh(
        nodes=nodes,
        edges=edges,
        faces=faces,
        tets=tets,
        object3d=object3d,
        object2d=object2d,
    )


def read_bc3d(
    bc_path: str | Path,
) -> Tuple[Dict[int, Solid], List[Boundary], List[Tuple[int, int]]]:
    """Parse a CST ``bc3d.tet`` file into materials, boundaries, and port defs.

    Returns ``(materials, boundaries, port_defs)`` where ``materials`` maps the CST
    Object3D id to a :class:`Solid` (epsr/mur default to 1 with a warning), and
    ``boundaries`` holds one :class:`Boundary` per Object2D with the CST BC code
    mapped to an ElectroSoft boundary type.

    ``port_defs`` holds ``(face_id, num_modes, impedance)`` tuples parsed from
    1D object port definitions (lines like ``1 + 1 139 35`` following an
    ``Obj1D_ID 5`` line).  The referenced CST face id is 1-based; callers remap
    it to a mesh face index.
    """
    path = Path(bc_path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    n = len(lines)

    materials: Dict[int, Solid] = {}
    boundaries: List[Boundary] = []
    port_defs: List[Tuple[int, int, float]] = []  # (cst_face_id_1based, num_modes, impedance)

    index = 0
    state: Optional[str] = None  # "objects_3d" | "objects_2d" | "objects_1d"
    _two_ints = re.compile(r"^-?\d+\s+-?\d+\s*$")
    _port_def = re.compile(r"^(\d+)\s*\+\s*(\d+)\s*(\d+)(?:\s+(\d+(?:\.\d+)?))?\s*$")

    while index < n:
        line = lines[index].strip()

        if line.startswith("//"):
            low = line.lower()
            if "number 3d objects" in low:
                state = "objects_3d"
            elif "number 2d objects" in low:
                state = "objects_2d"
            elif "number 1d objects" in low:
                state = "objects_1d"
            elif "obj3d_id" in low:
                state = "objects_3d"
            elif "obj2d_id" in low:
                state = "objects_2d"
            elif "obj1d_id" in low:
                state = "objects_1d"
            index += 1
            continue

        if state == "objects_3d":
            parts = line.split()
            if len(parts) >= 2:
                gid = int(parts[0])
                media = int(parts[1])
                index += 1
                name = ""
                if index < n and lines[index].strip().startswith(">> Material name:"):
                    index += 1
                    if index < n:
                        name = lines[index].strip()
                        index += 1
                solid_name = name or f"MediaCode {media} ({_MEDIA_CODE_NAMES.get(media, '?')})"
                logger.warning(
                    "CST material %r (media code %d): no epsr/mur in .tet; "
                    "defaulting to epsr=1, mur=1",
                    solid_name,
                    media,
                )
                materials[gid] = Solid(
                    name=solid_name,
                    epsr=1.0,
                    mur=1.0,
                    sigma=0.0,
                    tand=0.0,
                    label=gid,
                )
            else:
                index += 1
            continue

        if state == "objects_2d":
            parts = line.split()
            if len(parts) >= 2:
                gid = int(parts[0])
                code = int(parts[1])
                index += 1
                name = ""
                if index < n:
                    peek = lines[index].strip()
                    # A name line is anything that is not another id pair and not
                    # a comment/section header.
                    if (
                        peek
                        and not peek.startswith("//")
                        and not _two_ints.fullmatch(peek)
                    ):
                        name = peek
                        index += 1
                boundaries.append(
                    Boundary(
                        name=name,
                        label=gid,
                        type=_cst_bc_type(code),
                        num_modes=1,
                    )
                )
            else:
                index += 1
            continue

        if state == "objects_1d":
            parts = line.split()
            if len(parts) >= 2:
                obj_id = int(parts[0])
                bccode = int(parts[1])
                index += 1
                # CST 1D objects use BCCode 3 (PORT), 4 (Lumped), or 5 (PORT alias)
                # to mark a port on an edge.  The next line, when it matches
                # ``<port_index> + <num_modes> <ref_face_id> [impedance]``,
                # defines the port.
                if bccode in (3, 4, 5) and index < n:
                    port_match = _port_def.match(lines[index].strip())
                    if port_match:
                        ref_id = int(port_match.group(3))
                        num_modes = int(port_match.group(2))
                        impedance = float(port_match.group(4)) if port_match.group(4) else 50.0
                        port_defs.append((ref_id, num_modes, impedance))
                        index += 1  # consume the port definition line
                continue

        index += 1

    return materials, boundaries, port_defs


def mesh3d_from_cst(
    tet_path: str | Path,
    bc_path: str | Path | None = None,
    *,
    name: str = "",
) -> Mesh3D:
    """Build a :class:`Mesh3D` from a CST ``.tet`` (+ optional ``bc3d.tet``).

    If *bc_path* is omitted, ``bc<tet_name>.tet`` next to the mesh file is used
    when it exists (e.g. ``3d.tet`` -> ``bc3d.tet``).
    """
    tet_path = Path(tet_path)
    if bc_path is None:
        candidate = tet_path.with_name("bc" + tet_path.name)
        bc_path = candidate if candidate.is_file() else None

    mesh_data = read_tet(tet_path)

    # Remap raw 1-based CST ids to 0-based row indices.
    sorted_nids = sorted(mesh_data.nodes)
    nid_to_row = {nid: row for row, nid in enumerate(sorted_nids)}
    nodes = np.asarray([mesh_data.nodes[nid] for nid in sorted_nids], dtype=float)

    def _remap(rows: Dict[int, tuple], width: int) -> np.ndarray:
        out = np.zeros((len(rows), width), dtype=np.int64)
        for row, (rid, values) in enumerate(sorted(rows.items())):
            out[row] = [nid_to_row[v] for v in values]
        return out

    tetras = _remap(mesh_data.tets, 4)
    edges = _remap(mesh_data.edges, 2)
    faces = _remap(mesh_data.faces, 3)

    n_tetras = tetras.shape[0]
    tet_labels = np.full(n_tetras, MAX_LABEL, dtype=np.int64)
    for gid, elem_ids in mesh_data.object3d:
        for eid in elem_ids:
            if 1 <= eid <= n_tetras and tet_labels[eid - 1] == MAX_LABEL:
                # First group wins: a face/tet can appear in several CST groups
                # (a port face is often also listed in a PEC group), and the
                # port/BC groups come first in the file, so they must not be
                # overwritten by later groups.
                tet_labels[eid - 1] = gid

    n_faces = faces.shape[0]
    face_labels = np.full(n_faces, MAX_LABEL, dtype=np.int64)
    for gid, face_ids in mesh_data.object2d:
        for fid in face_ids:
            if 1 <= fid <= n_faces and face_labels[fid - 1] == MAX_LABEL:
                face_labels[fid - 1] = gid

    materials: Dict[int, Solid] = {}
    boundaries: List[Boundary] = []
    port_defs: List[Tuple[int, int, float]] = []
    if bc_path is not None:
        materials, boundaries, port_defs = read_bc3d(bc_path)
        # 1D object port definitions (e.g. ``1 + 1 139``) reference CST face ids.
        # Override the face label with a unique port label so the assembler can
        # find it as a LumpedPort boundary.  Port labels start at 1000000 to avoid
        # clashing with CST Object2D group ids (which are small integers).
        for port_index, (ref_id, num_modes, impedance) in enumerate(port_defs):
            if 1 <= ref_id <= n_faces:
                port_label = 1000000 + port_index
                face_labels[ref_id - 1] = port_label
                boundaries.append(
                    Boundary(
                        name=f"port_{port_index}",
                        label=port_label,
                        type="LumpedPort",
                        num_modes=num_modes,
                        impedance=impedance,
                    )
                )

    mesh = Mesh3D(
        nodes=nodes,
        tetras=tetras,
        tet_labels=tet_labels,
        edges=edges,
        edge_labels=np.zeros(edges.shape[0], dtype=np.int64),
        faces=faces,
        face_labels=face_labels,
        materials=materials,
        boundaries=boundaries,
        name=name or tet_path.stem,
    )
    mesh.build_topology()
    return mesh


def read_cst_metadata(tet_path: str | Path, name: Optional[str] = None) -> ModelInfo:
    """Read ``.tet`` model metadata (dimension, counts, solids, boundaries)."""
    path = Path(tet_path)
    mesh_data = read_tet(path)

    bc_path = path.with_name("bc" + path.name)
    materials, boundaries, port_defs = ({}, [], [])
    if bc_path.is_file():
        materials, boundaries, port_defs = read_bc3d(bc_path)
        # Add LumpedPort boundaries for 1D object port definitions.
        for port_index, (ref_id, num_modes, impedance) in enumerate(port_defs):
            boundaries.append(
                Boundary(
                    name=f"port_{port_index}",
                    label=1000000 + port_index,
                    type="LumpedPort",
                    num_modes=num_modes,
                    impedance=impedance,
                )
            )

    node_count = len(mesh_data.nodes)
    face_count = len(mesh_data.faces)
    xs = [c[0] for c in mesh_data.nodes.values()]
    ys = [c[1] for c in mesh_data.nodes.values()]
    zs = [c[2] for c in mesh_data.nodes.values()]
    bbox = (
        (min(xs), min(ys), min(zs)),
        (max(xs), max(ys), max(zs)),
    ) if xs else None

    return ModelInfo(
        name=name or path.stem,
        path=str(path),
        dimension=3,
        formula=None,
        n_nodes=node_count,
        n_faces=face_count,
        solids=sorted(materials.values(), key=lambda solid: solid.label),
        boundaries=boundaries,
        bbox=bbox,
    )
