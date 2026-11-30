"""Analytic (structured) 3D box mesh generator.

Port of the EPCOS ``AnalyticMesher`` utility: builds a rectangular box
``[0, sizeX] x [0, sizeY] x [0, sizeZ]`` subdivided into ``dimX x dimY x dimZ``
cells, each split into 6 tetrahedra around a body diagonal.  Returns a
:class:`~fes.mesh.mesh3d.Mesh3D` ready for the FEM assemblers, bypassing
Triangle/TetGen entirely.

Boundary faces carry labels 1..6 (up, low, front, back, waveport1, waveport2)
so they can be referenced by ``#Boundaries`` in a ``.poly`` or passed directly
to a driver.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from .constants import MAX_LABEL
from .mesh3d import LOCAL_EDGES, LOCAL_FACES, Mesh3D
from .poly_header import Boundary, Solid

__all__ = ["build_analytic_box"]

#: Boundary label -> face name, matching the EPCOS AnalyticMesher face groups.
_BOUNDARY_LABELS = {
    1: "up",        # y = sizeY
    2: "low",       # y = 0
    3: "front",     # x = 0
    4: "back",      # x = sizeX
    5: "waveport1", # z = 0
    6: "waveport2", # z = sizeZ
}

#: One cube -> 6 tetrahedra, expressed as local corner indices 0..7.
#: Corner layout (local x, y, z in {0,1}):
#:   5=(0,0,0) 0=(1,0,0) 7=(0,1,0) 3=(1,1,0)
#:   4=(0,0,1) 6=(1,0,1) 2=(0,1,1) 1=(1,1,1)
#: All six tets share the body diagonal (0, 2) = ((1,0,0), (0,1,1)).
_CUBE_TETS = (
    (0, 1, 2, 3),
    (0, 2, 4, 5),
    (0, 2, 4, 6),
    (0, 1, 2, 6),
    (0, 2, 5, 7),
    (0, 2, 3, 7),
)



def _node_id(ix: int, iy: int, iz: int, ny: int, nz: int) -> int:
    """Linear node id for grid position (ix, iy, iz)."""
    return (ix * ny + iy) * nz + iz


def build_analytic_box(
    sizeX: float,
    sizeY: float,
    sizeZ: float,
    dimX: int,
    dimY: int,
    dimZ: int,
    *,
    name: str = "",
) -> Mesh3D:
    """Build a structured tetrahedral box mesh.

    Parameters
    ----------
    sizeX, sizeY, sizeZ : float
        Physical box dimensions.
    dimX, dimY, dimZ : int
        Number of cells along each axis (>= 1).
    name : str
        Mesh name.

    Returns
    -------
    Mesh3D
        The mesh with ``nodes``, ``tetras`` (6 per cell), ``tet_labels`` all
        set to :data:`~fes.mesh.constants.MAX_LABEL`, ``edges``, ``faces``,
        ``face_labels`` (boundary marker 1..6), and full topology built.
    """
    dimX, dimY, dimZ = int(dimX), int(dimY), int(dimZ)
    if dimX < 1 or dimY < 1 or dimZ < 1:
        raise ValueError("dimX, dimY, dimZ must be >= 1")

    nx, ny, nz = dimX + 1, dimY + 1, dimZ + 1
    hx, hy, hz = sizeX / dimX, sizeY / dimY, sizeZ / dimZ

    # ── nodes ─────────────────────────────────────────────────────────────────
    n_nodes = nx * ny * nz
    nodes = np.zeros((n_nodes, 3), dtype=float)
    nid = 0
    for ix in range(nx):
        x = ix * hx
        for iy in range(ny):
            y = iy * hy
            for iz in range(nz):
                nodes[nid] = (x, y, iz * hz)
                nid += 1

    # ── tetrahedra ────────────────────────────────────────────────────────────
    n_tetras = dimX * dimY * dimZ * 6
    tetras = np.zeros((n_tetras, 4), dtype=np.int64)
    t = 0
    for ix in range(dimX):
        for iy in range(dimY):
            for iz in range(dimZ):
                # 8 corner node ids of this cell (local n0..n7 mapping)
                corners = [
                    _node_id(ix + 1, iy, iz, ny, nz),      # n0 = (1,0,0)
                    _node_id(ix + 1, iy + 1, iz + 1, ny, nz),  # n1 = (1,1,1)
                    _node_id(ix, iy + 1, iz + 1, ny, nz),   # n2 = (0,1,1)
                    _node_id(ix + 1, iy + 1, iz, ny, nz),   # n3 = (1,1,0)
                    _node_id(ix, iy, iz + 1, ny, nz),       # n4 = (0,0,1)
                    _node_id(ix, iy, iz, ny, nz),           # n5 = (0,0,0)
                    _node_id(ix + 1, iy, iz + 1, ny, nz),   # n6 = (1,0,1)
                    _node_id(ix, iy + 1, iz, ny, nz),       # n7 = (0,1,0)
                ]
                for tet in _CUBE_TETS:
                    tetras[t] = [corners[i] for i in tet]
                    t += 1

    tet_labels = np.full(n_tetras, MAX_LABEL, dtype=np.int64)

    # ── faces: collect from all tets, deduplicate, flag boundary ──────────────
    face_map: Dict[tuple, int] = {}  # sorted node triple -> face id
    face_nodes_list: List[tuple] = []
    face_tet_count: Dict[tuple, int] = {}

    for tet in tetras:
        a, b, c, d = (int(v) for v in tet)
        faces_of_tet = ((b, c, d), (a, c, d), (a, b, d), (a, b, c))
        for face_nodes in faces_of_tet:
            key = tuple(sorted(face_nodes))
            face_tet_count[key] = face_tet_count.get(key, 0) + 1
            if key not in face_map:
                face_map[key] = len(face_nodes_list)
                face_nodes_list.append(face_nodes)

    n_faces = len(face_nodes_list)
    faces = np.zeros((n_faces, 3), dtype=np.int64)
    face_labels = np.full(n_faces, MAX_LABEL, dtype=np.int64)
    for face_id, fn in enumerate(face_nodes_list):
        faces[face_id] = fn

    # ── edges: collect from all faces, deduplicate ────────────────────────────
    edge_map: Dict[tuple, int] = {}
    edge_nodes_list: List[tuple] = []
    for fn in face_nodes_list:
        for a, b in ((fn[0], fn[1]), (fn[1], fn[2]), (fn[2], fn[0])):
            key = (a, b) if a < b else (b, a)
            if key not in edge_map:
                edge_map[key] = len(edge_nodes_list)
                edge_nodes_list.append(key)

    n_edges = len(edge_nodes_list)
    edges = np.zeros((n_edges, 2), dtype=np.int64)
    edge_labels = np.zeros(n_edges, dtype=np.int64)
    for edge_id, (a, b) in enumerate(edge_nodes_list):
        edges[edge_id] = (a, b)

    # ── boundary face labels ──────────────────────────────────────────────────
    # A face is on the boundary if it belongs to exactly one tet.
    for key, count in face_tet_count.items():
        if count != 1:
            continue
        face_id = face_map[key]
        # Determine which box face this lies on by checking coordinates.
        pts = nodes[list(key)]
        xs, ys, zs = pts[:, 0], pts[:, 1], pts[:, 2]
        # All points on the face share one coordinate at min or max.
        if np.allclose(ys, 0.0):
            face_labels[face_id] = 2  # low
        elif np.allclose(ys, sizeY):
            face_labels[face_id] = 1  # up
        elif np.allclose(xs, 0.0):
            face_labels[face_id] = 3  # front
        elif np.allclose(xs, sizeX):
            face_labels[face_id] = 4  # back
        elif np.allclose(zs, 0.0):
            face_labels[face_id] = 5  # waveport1
        elif np.allclose(zs, sizeZ):
            face_labels[face_id] = 6  # waveport2

    mesh = Mesh3D(
        nodes=nodes,
        tetras=tetras,
        tet_labels=tet_labels,
        edges=edges,
        edge_labels=edge_labels,
        faces=faces,
        face_labels=face_labels,
        name=name,
    )
    mesh.build_topology()
    return mesh
