"""Build a 2D mesh from a labelled group of 3D faces.

A 3D model often reuses one of its boundary patches as a stand-alone 2D
problem: a wave-port plane, a symmetry plane, a sheet on which a surface
impedance is to be solved, or a cross-section for a local analysis.
:func:`mesh2d_from_mesh3d` isolates the faces whose boundary marker equals a
given ``label`` and emits them as a :class:`~fes.mesh.mesh2d.Mesh2D`.

Conventions
-----------
* Nodes used by the selected faces are renumbered in ascending order of their
  3D id, so the mapping is deterministic and independent of face order.
* The selected faces are stored in ascending 3D face-id order with their node
  indices sorted ascending, exactly like :meth:`Mesh2D.normalize_order`.
* The 2D regional attribute of each face is copied from the label of its
  first (lowest-id) adjacent tetrahedron, which is what
  :meth:`Mesh2D.material_for_face` expects.
* The outline of the face group -- the edges used by exactly one selected
  face -- becomes the PLC segment set (``n_boundary_edges``), all tagged with
  ``edge_label``.  Edges shared by two selected faces are interior and are
  derived by :meth:`Mesh2D.build_2d_edge_connectivity`, with ``MAX_LABEL`` as
  their marker.
* Planar face groups keep their coordinates when they lie in a ``z = const``
  plane; any other planar orientation is rotated into the ``xy`` plane (the
  in-plane axes are chosen deterministically from the singular value
  decomposition).  A non-planar group raises :class:`ValueError` by default,
  because the 2D solvers only read the first two coordinates.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

from .constants import MAX_LABEL
from .mesh2d import Mesh2D
from .mesh3d import Mesh3D
from .poly_header import Boundary, Solid

__all__ = ["mesh2d_from_mesh3d"]

#: Relative tolerance for the coplanarity check.
_PLANAR_TOL = 1e-9


def _canonical_sign(vector: np.ndarray) -> np.ndarray:
    """Flip *vector* so its largest-magnitude component is non-negative."""
    index = int(np.argmax(np.abs(vector)))
    return vector if vector[index] >= 0.0 else -vector


def _project_to_plane(points: np.ndarray, label: int) -> np.ndarray:
    """Return ``(m, 3)`` coordinates of a planar point set in the ``xy`` plane.

    Points already lying in a ``z = const`` plane keep their ``x``/``y`` values
    verbatim; any other orientation is expressed in a best-fit orthonormal
    frame.  The ``z`` column is zero.
    """
    centered = points - points.mean(axis=0)
    _, singular, right = np.linalg.svd(centered, full_matrices=False)
    scale = max(float(singular[0]) if singular.size else 0.0, 1.0)
    if singular.size < 2 or float(singular[1]) <= _PLANAR_TOL * scale:
        raise ValueError(
            f"faces with label {label} are degenerate (no in-plane extent)"
        )

    normal = right[-1]
    thickness = float(np.abs(centered @ normal).max())
    if thickness > _PLANAR_TOL * scale:
        raise ValueError(
            f"faces with label {label} are not coplanar "
            f"(out-of-plane deviation {thickness:.3g}); pass project=False to "
            "keep the raw 3D coordinates"
        )

    if abs(float(normal[2])) >= 1.0 - _PLANAR_TOL:
        coordinates = np.zeros_like(points)
        coordinates[:, :2] = points[:, :2]
        return coordinates

    first = _canonical_sign(right[0])
    normal = _canonical_sign(normal)
    second = np.cross(normal, first)
    coordinates = np.zeros((points.shape[0], 3))
    coordinates[:, :2] = centered @ np.column_stack((first, second))
    return coordinates


def _edge_keys(faces: np.ndarray) -> Dict[tuple, int]:
    """Count how many selected faces use each undirected edge."""
    counts: Dict[tuple, int] = {}
    for a, b, c in np.asarray(faces, dtype=np.int64):
        for u, v in ((a, b), (b, c), (a, c)):
            key = (int(u), int(v)) if u < v else (int(v), int(u))
            counts[key] = counts.get(key, 0) + 1
    return counts


def mesh2d_from_mesh3d(
    mesh3d: Mesh3D,
    label: int,
    *,
    project: bool = True,
    edge_label: int = 0,
    materials: Optional[Dict[int, Solid]] = None,
    boundaries: Optional[List[Boundary]] = None,
    name: Optional[str] = None,
) -> Mesh2D:
    """Return a :class:`Mesh2D` made of the 3D faces carrying *label*.

    Parameters
    ----------
    mesh3d : Mesh3D
        Source mesh.  ``tet_faces`` is built if it is missing.
    label : int
        Boundary marker (``mesh3d.face_labels`` value) selecting the face
        group.  A label with no faces raises :class:`ValueError`.
    project : bool
        When ``True`` (default), verify that the group is planar and express
        it in the ``xy`` plane.  When ``False`` the original 3D coordinates
        are stored unchanged (the 2D solvers then read ``x`` and ``y``).
    edge_label : int
        Marker assigned to every outline edge of the group.  It must be a
        non-negative value other than ``MAX_LABEL``, which is reserved for
        derived interior edges.  Defaults to ``0``.
    materials : dict, optional
        Material table for the new mesh.  Defaults to a copy of
        ``mesh3d.materials``, so the copied regional labels resolve the same
        way.
    boundaries : list of Boundary, optional
        Segment boundary conditions for the outline.  No conditions are
        inferred from the 3D mesh (its ``#Boundaries`` entries label the face
        groups, not their outlines), so the default is empty.
    name : str, optional
        Name of the new mesh.  Defaults to ``"<mesh3d.name>[<label>]"``.

    Returns
    -------
    Mesh2D
        Remapped nodes, sorted faces, a PLC outline of ``n_boundary_edges``
        segments, and the full 2D edge connectivity (``face_edges``).
    """
    label = int(label)
    edge_label = int(edge_label)
    if not 0 <= edge_label < MAX_LABEL:
        raise ValueError(
            f"edge_label must be in [0, {MAX_LABEL}); got {edge_label}"
        )

    selected = mesh3d.faces_with_label(label)
    if selected.size == 0:
        raise ValueError(
            f"no faces with label {label} in mesh {mesh3d.name!r}"
        )

    if mesh3d.tet_faces is None:
        mesh3d.build_tet_connectivity()
    tet_faces = np.asarray(mesh3d.tet_faces, dtype=np.int64)
    # Owner tet of every face: the lowest-id adjacent tetrahedron.
    owner = np.full(mesh3d.n_faces, mesh3d.n_tetras, dtype=np.int64)
    np.minimum.at(
        owner,
        tet_faces.ravel(),
        np.repeat(np.arange(mesh3d.n_tetras, dtype=np.int64), 4),
    )

    used = np.unique(mesh3d.faces[selected])
    remap = np.full(mesh3d.n_nodes, -1, dtype=np.int64)
    remap[used] = np.arange(used.size, dtype=np.int64)

    points = np.asarray(mesh3d.nodes, dtype=float)[used]
    nodes = _project_to_plane(points, label) if project else points.copy()

    faces = np.sort(remap[np.asarray(mesh3d.faces[selected], dtype=np.int64)], axis=1)

    owners = owner[selected]
    face_labels = np.zeros(selected.size, dtype=np.int64)
    known = owners < mesh3d.n_tetras
    if np.any(known):
        face_labels[known] = np.asarray(
            mesh3d.tet_labels, dtype=np.int64
        )[owners[known]]

    counts = _edge_keys(faces)
    outline = np.array(
        sorted(key for key, count in counts.items() if count == 1),
        dtype=np.int64,
    ).reshape(-1, 2)

    mesh = Mesh2D(
        nodes=nodes,
        faces=faces,
        face_labels=face_labels,
        edges=outline,
        edge_labels=np.full(outline.shape[0], edge_label, dtype=np.uint64),
        materials=dict(mesh3d.materials) if materials is None else dict(materials),
        boundaries=[] if boundaries is None else list(boundaries),
        name=f"{mesh3d.name or 'mesh3d'}[{label}]" if name is None else name,
        n_boundary_edges=int(outline.shape[0]),
    )
    mesh.build_2d_edge_connectivity()
    return mesh
