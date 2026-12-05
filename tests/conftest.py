"""Shared pytest configuration.

Mesh-generation tests are marked ``triangle`` (2D) or ``tetgen`` (3D) and are
skipped when the matching shared library is unavailable.  CI does not ship
``dep/``, so those tests run only where ``python tools/build_triangle.py`` /
``python tools/build_tetgen.py`` has produced a library.
"""

from __future__ import annotations

import pytest

from fes.mesh.tetgen_backend import TetGenUnavailable, library_path as tetgen_path
from fes.mesh.triangle_backend import TriangleUnavailable, library_path


def _triangle_available() -> bool:
    try:
        library_path()
    except TriangleUnavailable:
        return False
    return True


def _tetgen_available() -> bool:
    try:
        tetgen_path()
    except TetGenUnavailable:
        return False
    return True


_MESHERS = {
    "triangle": (
        _triangle_available,
        "Triangle shared library not available (see tools/build_triangle.py)",
    ),
    "tetgen": (
        _tetgen_available,
        "TetGen shared library not available (see tools/build_tetgen.py)",
    ),
}


@pytest.fixture
def box_mesh():
    """A WR90-sized box split into six tetrahedra.

    The ``z = length`` face group carries the ``Radiation`` marker; every
    other boundary face is ``PerfectE`` and the interior faces carry no
    boundary condition.  Shared by the incident-wave solver-policy tests.
    """
    from collections import Counter

    import numpy as np

    from fes.mesh.mesh3d import Mesh3D
    from fes.mesh.poly_header import Boundary, Solid

    a, b, length = 0.02286, 0.01016, 0.03
    nodes = np.array(
        [
            [0.0, 0.0, 0.0], [a, 0.0, 0.0], [a, b, 0.0], [0.0, b, 0.0],
            [0.0, 0.0, length], [a, 0.0, length], [a, b, length],
            [0.0, b, length],
        ]
    )
    tets = np.array(
        [
            [0, 1, 2, 6], [0, 2, 3, 6], [0, 4, 5, 6],
            [0, 4, 5, 7], [0, 3, 7, 6], [0, 1, 5, 6],
        ],
        dtype=np.int64,
    )
    edge_keys = set()
    face_counts: Counter = Counter()
    for tet in tets:
        for i in range(4):
            for j in range(i + 1, 4):
                edge_keys.add(tuple(sorted((int(tet[i]), int(tet[j])))))
        for local in ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2)):
            face_counts[tuple(sorted(int(tet[i]) for i in local))] += 1
    edges = np.array(sorted(edge_keys), dtype=np.int64)
    faces = np.array(sorted(face_counts), dtype=np.int64)
    labels = np.array(
        [
            1
            if np.all(np.isclose(nodes[face, 2], length))
            else (2 if face_counts[tuple(int(v) for v in face)] == 1 else 0)
            for face in faces
        ],
        dtype=np.int64,
    )
    mesh = Mesh3D(
        nodes=nodes,
        tetras=tets,
        tet_labels=np.ones(tets.shape[0], dtype=np.int64),
        edges=edges,
        edge_labels=np.zeros(edges.shape[0], dtype=np.int64),
        faces=faces,
        face_labels=labels,
        materials={1: Solid(name="air", epsr=1.0, mur=1.0, label=1)},
        boundaries=[
            Boundary(name="PEC", label=2, type="PerfectE"),
            Boundary(name="ABC", label=1, type="Radiation"),
        ],
        name="box",
    )
    mesh.build_topology()
    return mesh


def pytest_collection_modifyitems(config, items):
    skips = {
        marker: pytest.mark.skip(reason=reason)
        for marker, (available, reason) in _MESHERS.items()
        if not available()
    }
    if not skips:
        return
    for item in items:
        for marker, skip in skips.items():
            if marker in item.keywords:
                item.add_marker(skip)
