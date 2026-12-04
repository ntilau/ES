"""Global degree-of-freedom numbering, transcribed from ``cpp/src/dof.cpp``.

Two things in the reference C++ decide a DOF number: the *layout* (``dof(project*)``)
and the *per-element map* (``dof(project*, dim, id)``).  Both are reproduced
here literally, index by index, because the assembled matrices are only
entry-for-entry identical if the numbering is.

Layout for a 2D mesh with ``nN`` nodes, ``nE`` edges and ``nF`` faces:

===================  ============================================  =========
order                scalar DOFs                                   vector
===================  ============================================  =========
1                    ``nN``                                        ``nE``
2                    ``nN + nE``                                   ``2(nE+nF)``
3                    ``nN + 2 nE + nF``                            ``3 nE + 6 nF``
4                    ``nN + 3 nE + 3 nF``                          ``4 nE + 12 nF``
===================  ============================================  =========

For a 3D mesh the same expressions apply, with ``nE`` the number of *all*
edges and ``nF`` the number of *all* faces (TetGen is run with ``-e -f``), plus
the interior unknowns of each tetrahedron at the highest order:

===================  ============================================  =========
order                scalar DOFs                                   vector
===================  ============================================  =========
1                    ``nN``                                        ``nE``
2                    ``nN + nE``                                   ``2(nE+nF)``
3                    ``nN + 2 nE + nF``                            ``3(nE+nT) + 6 nF``
4                    ``nN + 3 nE + 3 nF + nT``                     ``4 nE + 12 nF + 12 nT``
===================  ============================================  =========

Both families are *hierarchical*: the scalar block starts with the vertex
values and adds edge-interior then face-interior unknowns, while the vector
block starts with the lowest-order edge functions and adds the next layer on top.
``edge`` here means the entry of ``mesh.face_edges`` for that face (2D) or
``mesh.tet_edges`` for that tetrahedron (3D), so the numbers depend on the
global edge numbering the mesher produced.

The H(div) spaces use a separate numbering.  RT0 has one DOF per edge (2D) or
per face (3D), with the orientation signs returned by :func:`hdiv_dof_map` in
``HDivDOF.signs``.  RT1 has two DOFs per edge (2D) or three per face (3D),
followed by the element-interior moments, and its global orientation is the
generally full local-to-global matrix in ``HDivDOF.transform`` (local
coefficients ``d = transform @ c``); callers use it to assemble ``Bᵀ K B`` for
element matrices and ``(D B)ᵀ`` for the divergence coupling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, Optional

import numpy as np

from .quadrature import quadrature_2d, quadrature_3d
from .shape_hdiv import shape_hdiv_2d, shape_hdiv_3d

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..mesh.mesh2d import Mesh2D
    from ..mesh.mesh3d import Mesh3D

__all__ = [
    "MAX_ORDER",
    "FaceDOF",
    "HDivDOF",
    "face_dof_map",
    "hdiv_dof_count",
    "hdiv_dof_map",
    "scalar_dof_count",
    "scalar_dof_map",
    "vector_dof_count",
    "vector_dof_map",
    "vector_dof_map_batch",
]

#: Highest order ``dof.cpp`` implements (both the 2D and the 3D paths).
MAX_ORDER = 4


def _checked_order(order: int) -> int:
    order = int(order)
    if order < 1 or order > MAX_ORDER:
        raise ValueError(f"dof mapping order {order} not yet implemented")
    return order


def _is_3d(mesh) -> bool:
    return getattr(mesh, "dim", 2) == 3


class FaceDOF(NamedTuple):
    """The scalar and vector DOF numbers of one triangular face.

    Mirrors the two vectors a C++ ``dof(prj, 2, id)`` object carries.  On a 2D
    mesh *id* is a triangle (the face *is* the element); on a 3D mesh it is a
    boundary face and the numbers refer to the triangle's edge and interior
    unknowns inside the 3D global numbering.
    """

    s: np.ndarray
    v: np.ndarray


class HDivDOF(NamedTuple):
    """The global H(div) DOF numbers of one element.

    ``ids``       shape ``(3,)`` (2D RT0), ``(4,)`` (3D RT0), ``(8,)``
                  (2D RT1) or ``(15,)`` (3D RT1): the global DOF associated
                  with each local basis column.
    ``signs``     shape ``(3,)``/``(4,)`` for RT0, each ``+1`` or ``-1``:
                  multiply local basis column ``i`` by ``signs[i]`` so that
                  its flux through the global entity is ``+1`` along the
                  mesh-wide normal direction.  ``None`` for RT1.
    ``transform`` shape ``(ndof, ndof)`` for RT1, ``None`` for RT0: the local
                  coefficients ``d`` and the global DOF values ``c`` satisfy
                  ``d = transform @ c``.  It is the inverse of the matrix of
                  global functionals evaluated on the local basis columns and
                  therefore carries the edge/face orientation (including the
                  RT1 face-moment permutations) and the interior Piola scaling.
    """

    ids: np.ndarray
    signs: Optional[np.ndarray]
    transform: Optional[np.ndarray] = None


def _face_edges(mesh: "Mesh2D | Mesh3D", face_id: int) -> np.ndarray:
    if getattr(mesh, "face_edges", None) is None:
        builder = "build_face_edges()" if _is_3d(mesh) else "build_2d_edge_connectivity()"
        raise ValueError(f"mesh.face_edges is empty; run {builder} first")
    return np.asarray(mesh.face_edges[face_id], dtype=np.int64)


def _tet_edges(mesh: "Mesh3D", tet_id: int) -> np.ndarray:
    if mesh.tet_edges is None:
        raise ValueError(
            "mesh.tet_edges is empty; run build_tet_connectivity() first"
        )
    return np.asarray(mesh.tet_edges[tet_id], dtype=np.int64)


def _tet_faces(mesh: "Mesh3D", tet_id: int) -> np.ndarray:
    if mesh.tet_faces is None:
        raise ValueError(
            "mesh.tet_faces is empty; run build_tet_connectivity() first"
        )
    return np.asarray(mesh.tet_faces[tet_id], dtype=np.int64)


# ── scalar (nodal / H1) ─────────────────────────────────────────────────────


def scalar_dof_count(mesh: "Mesh2D | Mesh3D", order: int) -> int:
    """Return ``dof(project*)``'s ``dofnums`` for a 2D or 3D mesh."""
    order = _checked_order(order)
    n_nodes, n_edges, n_faces = mesh.n_nodes, mesh.n_edges, mesh.n_faces
    n_tetras = mesh.n_tetras  # 0 in 2D
    if order == 1:
        return n_nodes
    if order == 2:
        return n_nodes + n_edges
    if order == 3:
        return n_nodes + 2 * n_edges + n_faces
    return n_nodes + 3 * n_edges + 3 * n_faces + n_tetras


def scalar_dof_map(mesh: "Mesh2D | Mesh3D", order: int, element_id: int) -> np.ndarray:
    """Return the scalar DOF numbers of one element.

    *element_id* is a triangle id for a 2D mesh and a tetrahedron id for a 3D
    one.  The length is 3/6/10/15 (2D) or 4/10/20/35 (3D), matching the
    columns of :func:`fes.core.shape.shape_2d` and
    :func:`fes.core.shape3d.shape_3d`.

    For scalar DOFs on a *boundary face* of a 3D mesh use
    :func:`face_dof_map`: ``dof.cpp``'s ``case 2`` block is shared with the 2D
    element path.
    """
    order = _checked_order(order)
    if _is_3d(mesh):
        return _scalar_dof_map_tet(mesh, order, element_id)
    return face_dof_map(mesh, order, element_id).s


def face_dof_map(mesh: "Mesh2D | Mesh3D", order: int, face_id: int) -> FaceDOF:
    """Return ``dof(prj, 2, face_id)``: the scalar and vector blocks of a face.

    The oracle uses this branch both for every element of a 2D mesh and for
    every boundary face of a 3D one.  The face node and edge tables differ
    between those paths only in how the mesh was built — in particular the 3D
    ``face_edges`` columns are reversed, so the vector block permutes the
    three edge functions here rather than at the call site.
    """
    order = _checked_order(order)
    edges = _face_edges(mesh, face_id)
    nodes = np.asarray(mesh.faces[face_id], dtype=np.int64)
    n_nodes, n_edges, n_faces = mesh.n_nodes, mesh.n_edges, mesh.n_faces

    if order == 1:
        s = nodes.copy()
        v = edges.copy()
        return FaceDOF(s=s, v=v)

    if order == 2:
        s = np.concatenate([nodes, n_nodes + edges])
        v = np.empty(8, dtype=np.int64)
        v[0:3] = edges
        v[3:6] = n_edges + edges
        v[6] = 2 * n_edges + face_id
        v[7] = 2 * n_edges + n_faces + face_id
        return FaceDOF(s=s, v=v)

    if order == 3:
        s = np.concatenate(
            [
                nodes,
                n_nodes + edges,
                n_nodes + n_edges + edges,
                [n_nodes + 2 * n_edges + face_id],
            ]
        )
        v = np.empty(15, dtype=np.int64)
        v[0:3] = edges
        v[3:6] = n_edges + edges
        v[6] = 2 * n_edges + face_id
        v[7] = 2 * n_edges + n_faces + face_id
        v[8:11] = 2 * n_edges + 2 * n_faces + edges
        v[11] = 3 * n_edges + 2 * n_faces + face_id
        v[12] = 3 * n_edges + 3 * n_faces + face_id
        v[13] = 3 * n_edges + 4 * n_faces + face_id
        v[14] = 3 * n_edges + 5 * n_faces + face_id
        return FaceDOF(s=s, v=v)

    s = np.concatenate(
        [
            nodes,
            n_nodes + edges,
            n_nodes + n_edges + edges,
            n_nodes + 2 * n_edges + edges,
            [
                n_nodes + 3 * n_edges + face_id,
                n_nodes + 3 * n_edges + n_faces + face_id,
                n_nodes + 3 * n_edges + 2 * n_faces + face_id,
            ],
        ]
    )
    v = np.empty(24, dtype=np.int64)
    # DoF.cpp, dim=2, case 4: four edge types, then 4 + 8 face functions.
    v[0:3] = edges
    v[3:6] = n_edges + edges
    v[6:9] = 2 * n_edges + 4 * n_faces + edges
    v[9:12] = 3 * n_edges + 4 * n_faces + edges
    for k in range(4):
        v[12 + k] = 2 * n_edges + k * n_faces + face_id
    for k in range(8):
        v[16 + k] = 4 * n_edges + (4 + k) * n_faces + face_id
    return FaceDOF(s=s, v=v)


def _scalar_dof_map_tet(mesh: "Mesh3D", order: int, tet_id: int) -> np.ndarray:
    edges = _tet_edges(mesh, tet_id)
    faces = _tet_faces(mesh, tet_id)
    nodes = np.asarray(mesh.tetras[tet_id], dtype=np.int64)
    n_nodes, n_edges, n_faces = mesh.n_nodes, mesh.n_edges, mesh.n_faces

    if order == 1:
        return nodes.copy()
    if order == 2:
        return np.concatenate([nodes, n_nodes + edges])
    if order == 3:
        return np.concatenate(
            [
                nodes,
                n_nodes + edges,
                n_nodes + n_edges + edges,
                n_nodes + 2 * n_edges + faces,
            ]
        )
    return np.concatenate(
        [
            nodes,
            n_nodes + edges,
            n_nodes + n_edges + edges,
            n_nodes + 2 * n_edges + edges,
            n_nodes + 3 * n_edges + faces,
            n_nodes + 3 * n_edges + n_faces + faces,
            n_nodes + 3 * n_edges + 2 * n_faces + faces,
            [n_nodes + 3 * n_edges + 3 * n_faces + tet_id],
        ]
    )


# ── vector (H(curl)) ────────────────────────────────────────────────────────


def vector_dof_count(mesh: "Mesh2D | Mesh3D", order: int) -> int:
    """Return ``dof(project*)``'s ``dofnumv`` for a 2D or 3D mesh."""
    order = _checked_order(order)
    n_edges, n_faces = mesh.n_edges, mesh.n_faces
    n_tetras = mesh.n_tetras  # 0 in 2D; kept for fidelity with the oracle
    if order == 1:
        return n_edges
    if order == 2:
        return 2 * (n_edges + n_faces)
    if order == 3:
        return 3 * (n_edges + n_tetras) + 6 * n_faces
    return 4 * n_edges + 12 * n_faces + 12 * n_tetras


def vector_dof_map(mesh: "Mesh2D | Mesh3D", order: int, element_id: int) -> np.ndarray:
    """Return the H(curl) DOF numbers of one element.

    *element_id* is a triangle id for a 2D mesh and a tetrahedron id for a 3D
    one.  The length is 3/8/15/24 (2D) or 6/20/45/84 (3D), matching the
    columns of :func:`fes.core.shape.shape_2d`'s and
    :func:`fes.core.shape3d.shape_3d`'s vector bases.

    For a *boundary face* of a 3D mesh use :func:`face_dof_map`.
    """
    order = _checked_order(order)
    if _is_3d(mesh):
        return _vector_dof_map_tet(mesh, order, element_id)
    return face_dof_map(mesh, order, element_id).v


def _vector_dof_map_tet(mesh: "Mesh3D", order: int, tet_id: int) -> np.ndarray:
    edges = _tet_edges(mesh, tet_id)
    faces = _tet_faces(mesh, tet_id)
    n_edges, n_faces, n_tetras = mesh.n_edges, mesh.n_faces, mesh.n_tetras

    size = {1: 6, 2: 20, 3: 45, 4: 84}[order]
    v = np.empty(size, dtype=np.int64)

    if order == 1:
        return edges.copy()

    v[0:6] = edges
    v[6:12] = n_edges + edges
    for i in range(4):
        v[12 + 2 * i] = 2 * n_edges + faces[i]
        v[13 + 2 * i] = 2 * n_edges + n_faces + faces[i]

    if order == 2:
        return v

    v[20:26] = 2 * n_edges + 2 * n_faces + edges
    for i in range(4):
        v[26 + 4 * i] = 3 * n_edges + 2 * n_faces + faces[i]
        v[27 + 4 * i] = 3 * n_edges + 3 * n_faces + faces[i]
        v[28 + 4 * i] = 3 * n_edges + 4 * n_faces + faces[i]
        v[29 + 4 * i] = 3 * n_edges + 5 * n_faces + faces[i]
    v[42] = 3 * n_edges + 6 * n_faces + tet_id
    v[43] = 3 * n_edges + 6 * n_faces + n_tetras + tet_id
    v[44] = 3 * n_edges + 6 * n_faces + 2 * n_tetras + tet_id

    if order == 3:
        return v

    # DoF.cpp, dim=3, case 4: edges type 0-1, faces type 0-3, edges type 2-3,
    # faces type 4-11, then the 12 interior functions.
    v[0:6] = edges
    v[6:12] = n_edges + edges
    for i in range(4):
        for k in range(4):
            v[12 + 4 * i + k] = 2 * n_edges + k * n_faces + faces[i]
    v[28:34] = 2 * n_edges + 4 * n_faces + edges
    v[34:40] = 3 * n_edges + 4 * n_faces + edges
    for i in range(4):
        for k in range(8):
            v[40 + 8 * i + k] = 4 * n_edges + (4 + k) * n_faces + faces[i]
    for k in range(12):
        v[72 + k] = 4 * n_edges + 12 * n_faces + k * n_tetras + tet_id
    return v


def vector_dof_map_batch(mesh: "Mesh3D", order: int) -> np.ndarray:
    """Return the H(curl) DOF numbers of every tetrahedron, ``(ntet, numv)``.

    Vectorized twin of :func:`_vector_dof_map_tet`: identical arithmetic,
    applied to the whole ``tet_edges``/``tet_faces`` tables at once.  Row *t* is
    exactly ``_vector_dof_map_tet(mesh, order, t)``.
    """
    order = _checked_order(order)
    if getattr(mesh, "tet_edges", None) is None or getattr(mesh, "tet_faces", None) is None:
        raise ValueError(
            "mesh.tet_edges/tet_faces is empty; run build_tet_connectivity() first"
        )
    edges = np.asarray(mesh.tet_edges, dtype=np.int64)  # (ntet, 6)
    faces = np.asarray(mesh.tet_faces, dtype=np.int64)  # (ntet, 4)
    ntet = edges.shape[0]
    n_edges, n_faces, n_tetras = mesh.n_edges, mesh.n_faces, mesh.n_tetras
    tet_id = np.arange(ntet, dtype=np.int64)

    size = {1: 6, 2: 20, 3: 45, 4: 84}[order]
    v = np.empty((ntet, size), dtype=np.int64)

    v[:, 0:6] = edges
    if order == 1:
        return edges.copy()
    v[:, 6:12] = n_edges + edges

    # Order-2 face functions: two per face, interleaved (columns 12-19).
    v[:, 12:20:2] = 2 * n_edges + faces
    v[:, 13:20:2] = 2 * n_edges + n_faces + faces
    if order == 2:
        return v

    # Order-3 face functions: four per face, interleaved (columns 26-41);
    # then the three volume functions (42-44).
    v[:, 20:26] = 2 * n_edges + 2 * n_faces + edges
    for k in range(4):
        v[:, 26 + k:42 + k:4] = 3 * n_edges + (2 + k) * n_faces + faces
    v[:, 42] = 3 * n_edges + 6 * n_faces + tet_id
    v[:, 43] = 3 * n_edges + 6 * n_faces + n_tetras + tet_id
    v[:, 44] = 3 * n_edges + 6 * n_faces + 2 * n_tetras + tet_id
    if order == 3:
        return v

    # Order 4: face types 0-3 interleaved (columns 12-27), edge types 2-3,
    # face types 4-11 interleaved (columns 40-71), then 12 interior (72-83).
    v[:, 0:6] = edges
    v[:, 6:12] = n_edges + edges
    for k in range(4):
        v[:, 12 + k:28 + k:4] = 2 * n_edges + k * n_faces + faces
    v[:, 28:34] = 2 * n_edges + 4 * n_faces + edges
    v[:, 34:40] = 3 * n_edges + 4 * n_faces + edges
    for k in range(8):
        v[:, 40 + k:72 + k:8] = 4 * n_edges + (4 + k) * n_faces + faces
    for k in range(12):
        v[:, 72 + k] = 4 * n_edges + 12 * n_faces + k * n_tetras + tet_id
    return v


# ── H(div): Raviart-Thomas RT0 ─────────────────────────────────────────────

#: Local edges of the triangle, column ``i`` opposite local vertex ``i``.
_LOCAL_EDGES_2D = ((1, 2), (0, 2), (0, 1))

#: Local faces of the tetrahedron, column ``i`` opposite local vertex ``i``.
_LOCAL_FACES_3D = ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))

#: Flux of the reference RT0 basis through the associated reference entity,
#: measured along the normal built from the local vertex order in
#: :mod:`fes.core.shape_hdiv`.  These signs turn that flux into ``+1``.
_HDIV_EDGE_REF_SIGN = np.array([1.0, -1.0, 1.0])
_HDIV_FACE_REF_SIGN = np.array([1.0, -1.0, 1.0, -1.0])


def hdiv_dof_count(mesh: "Mesh2D | Mesh3D", order: int = 1) -> int:
    """Return the number of global H(div) DOFs on a 2D or 3D mesh.

    RT0 has one DOF per edge (2D) or face (3D).  RT1 has two (2D) or three
    (3D) moments per edge/face plus two (2D) or three (3D) interior moments
    per element:

    ==========  =========================  =============================
    order       2D                         3D
    ==========  =========================  =============================
    1           ``n_edges``                ``n_faces``
    2           ``2 n_edges + 2 n_faces``  ``3 n_faces + 3 n_tetras``
    ==========  =========================  =============================
    """
    order = int(order)
    if order == 1:
        return mesh.n_faces if _is_3d(mesh) else mesh.n_edges
    if order == 2:
        if _is_3d(mesh):
            return 3 * int(mesh.n_faces) + 3 * int(mesh.n_tetras)
        return 2 * int(mesh.n_edges) + 2 * int(mesh.n_faces)
    raise ValueError(
        "only RT0 (order 1) and RT1 (order 2) are implemented; "
        f"got order {order}"
    )


def hdiv_dof_map(
    mesh: "Mesh2D | Mesh3D", order: int, element_id: int
) -> HDivDOF:
    """Return the global H(div) DOF numbers of one element.

    *element_id* is a triangle id on a 2D mesh and a tetrahedron id on a 3D
    one.  The local columns follow :func:`fes.core.shape_hdiv.shape_hdiv_2d` /
    :func:`~fes.core.shape_hdiv.shape_hdiv_3d`.

    RT0 (order 1) has one DOF per edge/face.  A shared edge/face receives a
    single global id.  Its normal direction is fixed by the sorted global
    edge/face row (2D: ``rot(p_b - p_a)`` with ``a < b``; 3D:
    ``(q1-q0) x (q2-q0)`` for the sorted face vertices).  The returned
    ``signs`` make each local basis column have unit flux along that global
    normal, so adjacent elements agree on the shared DOF.

    RT1 (order 2) numbers the two (2D) or three (3D) moments of edge/face
    ``e`` as ``2*e + m`` / ``3*e + m`` and appends the ``dim`` interior
    moments per element after ``2*n_edges`` / ``3*n_faces``.  Its global
    linear moments are the mean-zero edge polynomial ``2 s / L - 1`` (``s``
    from the first sorted endpoint) and, in 3D, the barycentric coordinates
    of the second and third sorted face vertices.  The ``transform`` field
    returns the local-to-global coefficient map; ``signs`` is ``None``
    because the face-moment map is not diagonal.
    """
    order = int(order)
    if order == 1:
        if _is_3d(mesh):
            return _hdiv_dof_map_tet(mesh, element_id)
        return _hdiv_dof_map_tri(mesh, element_id)
    if order == 2:
        if _is_3d(mesh):
            return _hdiv_dof_map_tet_rt1(mesh, element_id)
        return _hdiv_dof_map_tri_rt1(mesh, element_id)
    raise ValueError(
        "only RT0 (order 1) and RT1 (order 2) are implemented; "
        f"got order {order}"
    )


def _normal_dot_sign(a: np.ndarray, b: np.ndarray) -> float:
    scale = float(np.dot(a, b))
    if scale == 0.0:
        raise ValueError("degenerate element: edge/face normal is indeterminate")
    return 1.0 if scale > 0.0 else -1.0


def _hdiv_dof_map_tri(mesh: "Mesh2D", tri_id: int) -> HDivDOF:
    if getattr(mesh, "face_edges", None) is None:
        raise ValueError(
            "mesh.face_edges is empty; run build_2d_edge_connectivity() first"
        )
    nodes = np.asarray(mesh.nodes, dtype=float)
    if nodes.shape[1] > 2:
        nodes = nodes[:, :2]
    tri = np.asarray(mesh.faces[tri_id], dtype=np.int64)
    edges = np.asarray(mesh.face_edges[tri_id], dtype=np.int64)
    if edges.shape != (3,):
        raise ValueError("a triangle needs exactly three local edges")

    signs = np.ones(3)
    for i, (j, k) in enumerate(_LOCAL_EDGES_2D):
        a, b = int(tri[j]), int(tri[k])
        e_local = nodes[b] - nodes[a]
        edge_id = int(edges[i])
        ga, gb = int(mesh.edges[edge_id, 0]), int(mesh.edges[edge_id, 1])
        e_global = nodes[gb] - nodes[ga]
        signs[i] = _HDIV_EDGE_REF_SIGN[i] * _normal_dot_sign(e_local, e_global)
    return HDivDOF(ids=edges.copy(), signs=signs)


def _hdiv_dof_map_tet(mesh: "Mesh3D", tet_id: int) -> HDivDOF:
    if getattr(mesh, "tet_faces", None) is None:
        raise ValueError(
            "mesh.tet_faces is empty; run build_tet_connectivity() first"
        )
    nodes = np.asarray(mesh.nodes, dtype=float)
    tet = np.asarray(mesh.tetras[tet_id], dtype=np.int64)
    faces = np.asarray(mesh.tet_faces[tet_id], dtype=np.int64)
    if faces.shape != (4,):
        raise ValueError("a tetrahedron needs exactly four local faces")

    signs = np.ones(4)
    for i, (j, k, ell) in enumerate(_LOCAL_FACES_3D):
        pj, pk, pl = nodes[tet[j]], nodes[tet[k]], nodes[tet[ell]]
        local_cross = np.cross(pk - pj, pl - pj)
        q0, q1, q2 = nodes[np.asarray(mesh.faces[int(faces[i])], dtype=np.int64)]
        global_cross = np.cross(q1 - q0, q2 - q0)
        signs[i] = _HDIV_FACE_REF_SIGN[i] * _normal_dot_sign(
            local_cross, global_cross
        )
    return HDivDOF(ids=faces.copy(), signs=signs)


# ── RT1 DOF maps ────────────────────────────────────────────────────────────
#
# The RT1 global DOFs are integral moments.  Their local-to-global map is the
# inverse of the matrix of those functionals evaluated on the fixed local
# basis columns of :func:`fes.core.shape_hdiv.shape_hdiv_2d` (order 2).  The
# matrix is built by quadrature on the physical entity, which automatically
# accounts for normal orientation, the reversal of the edge parameter and the
# permutation of the barycentric face basis used by adjacent elements.

_REF_VERTICES_2D = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
_REF_VERTICES_3D = np.array(
    [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
)
#: Two-point Gauss rule on ``[0, 1]``.
_EDGE_POINTS = 0.5 + 0.5 * np.array([-1.0, 1.0]) / np.sqrt(3.0)
_EDGE_WEIGHTS = np.array([0.5, 0.5])


def _as_nodes_2d(mesh) -> np.ndarray:
    nodes = np.asarray(mesh.nodes, dtype=float)
    return nodes[:, :2] if nodes.shape[1] > 2 else nodes


def _hdiv_dof_map_tri_rt1(mesh: "Mesh2D", tri_id: int) -> HDivDOF:
    if getattr(mesh, "face_edges", None) is None:
        raise ValueError(
            "mesh.face_edges is empty; run build_2d_edge_connectivity() first"
        )
    nodes = _as_nodes_2d(mesh)
    tri = np.asarray(mesh.faces[tri_id], dtype=np.int64)
    edges = np.asarray(mesh.face_edges[tri_id], dtype=np.int64)
    if edges.shape != (3,):
        raise ValueError("a triangle needs exactly three local edges")
    geo = nodes[tri]

    ids = np.empty(8, dtype=np.int64)
    for i, edge_id in enumerate(edges):
        ids[2 * i] = 2 * int(edge_id)
        ids[2 * i + 1] = 2 * int(edge_id) + 1
    base = 2 * int(mesh.n_edges) + 2 * int(tri_id)
    ids[6] = base
    ids[7] = base + 1

    matrix = np.zeros((8, 8))
    params = _EDGE_POINTS[:, None]
    for i, (j, k) in enumerate(_LOCAL_EDGES_2D):
        pj, pk = geo[j], geo[k]
        a, b = np.sort(np.asarray(mesh.edges[int(edges[i])], dtype=np.int64))
        pa, pb = nodes[int(a)], nodes[int(b)]
        tangent = pb - pa
        squared = float(tangent @ tangent)
        normal = np.array([tangent[1], -tangent[0]]) / np.sqrt(squared)

        local = (1.0 - params) * _REF_VERTICES_2D[j] + params * _REF_VERTICES_2D[k]
        at = (1.0 - params) * pj + params * pk
        values = shape_hdiv_2d(2, local, geo).N
        flux = values @ normal
        # Mean-zero global linear moment: q = 2 s / L - 1 from a to b.
        fraction = ((at - pa) @ tangent) / squared
        q = 2.0 * fraction - 1.0
        length = float(np.linalg.norm(pk - pj))
        matrix[2 * i] = length * (_EDGE_WEIGHTS @ flux)
        matrix[2 * i + 1] = length * (
            _EDGE_WEIGHTS @ (q[:, None] * flux)
        )

    points, weights = quadrature_2d(4)
    values = shape_hdiv_2d(2, points, geo).N
    edge_a, edge_b = geo[1] - geo[0], geo[2] - geo[0]
    det = abs(edge_a[0] * edge_b[1] - edge_a[1] * edge_b[0])
    matrix[6] = det * np.einsum("q,qi->i", weights, values[:, :, 0])
    matrix[7] = det * np.einsum("q,qi->i", weights, values[:, :, 1])
    return HDivDOF(ids=ids, signs=None, transform=np.linalg.inv(matrix))


def _hdiv_dof_map_tet_rt1(mesh: "Mesh3D", tet_id: int) -> HDivDOF:
    if getattr(mesh, "tet_faces", None) is None:
        raise ValueError(
            "mesh.tet_faces is empty; run build_tet_connectivity() first"
        )
    nodes = np.asarray(mesh.nodes, dtype=float)
    tet = np.asarray(mesh.tetras[tet_id], dtype=np.int64)
    faces = np.asarray(mesh.tet_faces[tet_id], dtype=np.int64)
    if faces.shape != (4,):
        raise ValueError("a tetrahedron needs exactly four local faces")
    geo = nodes[tet]

    ids = np.empty(15, dtype=np.int64)
    for i, face_id in enumerate(faces):
        ids[3 * i : 3 * i + 3] = 3 * int(face_id) + np.arange(3)
    base = 3 * int(mesh.n_faces) + 3 * int(tet_id)
    ids[12:15] = base + np.arange(3)

    points, weights = quadrature_2d(4)
    local = np.column_stack([1.0 - points.sum(axis=1), points])
    matrix = np.zeros((15, 15))
    for i, (j, k, ell) in enumerate(_LOCAL_FACES_3D):
        face_id = int(faces[i])
        global_vertices = np.sort(
            np.asarray(mesh.faces[face_id], dtype=np.int64)
        )
        g0, g1, g2 = (int(v) for v in global_vertices)
        p0, p1, p2 = nodes[g0], nodes[g1], nodes[g2]
        cross = np.cross(p1 - p0, p2 - p0)
        normal = cross / np.linalg.norm(cross)

        values = shape_hdiv_3d(2, local @ _REF_VERTICES_3D[[j, k, ell]], geo).N
        flux = values @ normal
        area = float(np.linalg.norm(np.cross(geo[k] - geo[j], geo[ell] - geo[j])))
        matrix[3 * i] = area * (weights @ flux)
        # Global P1 face basis: barycentric coordinates of the second and
        # third sorted global face vertices.
        for moment, vertex in enumerate((g1, g2), start=1):
            position = int(np.flatnonzero(tet[[j, k, ell]] == vertex)[0])
            matrix[3 * i + moment] = area * (
                weights @ (local[:, position, None] * flux)
            )

    points, weights = quadrature_3d(4)
    values = shape_hdiv_3d(2, points, geo).N
    edge_a = geo[1] - geo[0]
    edge_b = geo[2] - geo[0]
    edge_c = geo[3] - geo[0]
    det = abs(float(np.dot(edge_a, np.cross(edge_b, edge_c))))
    for axis in range(3):
        matrix[12 + axis] = det * np.einsum(
            "q,qi->i", weights, values[:, :, axis]
        )
    return HDivDOF(ids=ids, signs=None, transform=np.linalg.inv(matrix))
