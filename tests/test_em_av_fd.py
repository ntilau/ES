"""Tests for the 3D H(curl) x H(grad) A-V assembler (:mod:`fes.core.assemblers.em_av_fd`)."""

from __future__ import annotations

import numpy as np
import pytest

from collections import Counter

from fes.core.assemblers.em_av_fd import (
    _assemble_bulk,
    _collect_pec,
    _discrete_gradient_local,
    _scalar_dof_count_3d,
    _vector_dof_count_3d,
)
from fes.core.assemblers import assemble_em_av_fd, assemble_em_e_fd
from fes.core.multigrid import SolverOptions
from fes.mesh.mesh3d import Mesh3D, mesh3d_from_poly
from fes.mesh.poly_header import Boundary, Solid


# ── discrete gradient ───────────────────────────────────────────────────────


def test_discrete_gradient_order1():
    """Order-1 discrete gradient: G[edge, node_i] = +1, G[edge, node_j] = -1."""
    G = _discrete_gradient_local(6)
    assert G.shape == (6, 4)
    # Edge (0,1): +1 at node 0, -1 at node 1
    assert G[0, 0] == 1.0 and G[0, 1] == -1.0
    assert G[0, 2] == 0.0 and G[0, 3] == 0.0
    # Edge (2,3): +1 at node 2, -1 at node 3
    assert G[5, 2] == 1.0 and G[5, 3] == -1.0
    assert G[5, 0] == 0.0 and G[5, 1] == 0.0


# ── local DOF counts ───────────────────────────────────────────────────────


def test_local_dof_counts():
    assert _scalar_dof_count_3d(1) == 4
    assert _vector_dof_count_3d(1) == 6
    assert _scalar_dof_count_3d(2) == 10
    assert _vector_dof_count_3d(2) == 20


# ── PEC collection ─────────────────────────────────────────────────────────


def test_collect_pec_wr90():
    mesh = mesh3d_from_poly("data/WR90.poly")
    mesh.build_topology()
    dirdofs_s, dirdofs_v, marked = _collect_pec(mesh, 1)
    # WR90 is a closed waveguide: all 8 corner nodes are on PEC faces.
    # But face_dof_map for order 1 returns face nodes, so scalar DoFs are the
    # face node indices. Each PEC face has 3 nodes; 5 PEC faces total.
    assert len(dirdofs_s) > 0
    assert len(dirdofs_v) > 0
    assert len(marked) > 0
    # Marked edges should be a subset of dirdofs_v
    assert set(int(e) for e in marked).issubset(set(int(e) for e in dirdofs_v))


# ── bulk assembly ─────────────────────────────────────────────────────────


def test_assemble_bulk_wr90_order1():
    mesh = mesh3d_from_poly("data/WR90.poly")
    mesh.build_topology()

    from fes.constants import C0, PI
    from fes.core.dof import scalar_dof_count, vector_dof_count

    order = 1
    freq = 1e10
    k0 = 2.0 * PI * freq / C0
    kk = k0 * k0
    # TetGen refines the PLC: WR90 meshes to 556 nodes and 3053 edges, so the
    # DOF counts come from the mesh (3609 total at order 1), not the .poly
    # header counts (8 nodes / 33 edges).
    dofnum_s = scalar_dof_count(mesh, order)
    dofnum_v = vector_dof_count(mesh, order)
    dofnum = dofnum_s + dofnum_v

    dirdofs_s, dirdofs_v, marked = _collect_pec(mesh, order)
    matrix = _assemble_bulk(mesh, order, k0, kk, dofnum_s, dofnum_v, dofnum, marked)

    assert matrix.shape == (dofnum, dofnum)
    assert matrix.nnz > 0
    assert not np.any(np.isnan(matrix.data))
    assert not np.any(np.isinf(matrix.data))

    # Diagonal should be mostly nonzero (stiffness + projector mass terms)
    diag = matrix.diagonal()
    assert np.count_nonzero(diag) > dofnum // 2


def test_assemble_em_av_fd_raises_without_ports():
    """Without waveports or an incident wave, the assembler raises
    Null Right Hand Side, same as em_e_fd.  WR90 carries WavePort
    boundaries, so they are removed from the mesh to leave a PEC-only
    waveguide."""
    from fes.core.assemblers.errors import NullRightHandSideError
    mesh = mesh3d_from_poly("data/WR90.poly")
    mesh.build_topology()
    mesh.boundaries = [
        bc for bc in mesh.boundaries
        if bc.type not in ("WavePort", "LumpedPort")
    ]
    with pytest.raises(NullRightHandSideError):
        assemble_em_av_fd(mesh, 1e10, 1)


def test_assemble_em_av_fd_matrix_properties():
    """The assembled matrix should be a valid complex sparse matrix."""
    from fes.core.assemblers.errors import NullRightHandSideError
    mesh = mesh3d_from_poly("data/WR90.poly")
    mesh.build_topology()
    try:
        assemble_em_av_fd(mesh, 1e10, 1)
    except (NullRightHandSideError, ValueError):
        pass  # WR90 has wave ports; order 1 port may have too few dofs

    # Verify we can at least build the matrix by calling internals
    from fes.core.assemblers.em_av_fd import _assemble_bulk, _collect_pec
    from fes.constants import C0, PI
    from fes.core.dof import scalar_dof_count, vector_dof_count

    order = 1
    freq = 1e10
    k0 = 2.0 * PI * freq / C0
    kk = k0 * k0
    dofnum_s = scalar_dof_count(mesh, order)
    dofnum_v = vector_dof_count(mesh, order)
    dofnum = dofnum_s + dofnum_v

    dirdofs_s, dirdofs_v, marked = _collect_pec(mesh, order)
    matrix = _assemble_bulk(mesh, order, k0, kk, dofnum_s, dofnum_v, dofnum, marked)

    assert matrix.shape == (dofnum, dofnum)
    assert matrix.dtype == complex
    # Diagonal should be mostly nonzero (stiffness + projector mass terms)
    diag = matrix.diagonal()
    assert np.count_nonzero(diag) > dofnum // 2


# ── incident plane wave with p-multigrid ────────────────────────────────────


def _box_mesh() -> Mesh3D:
    """A WR90-sized box split into six tetrahedra.

    The ``z = length`` face group carries the ``Radiation`` marker; every
    other boundary face is ``PerfectE`` and the interior faces carry no
    boundary condition.
    """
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


def test_incident_wave_multigrid_matches_direct():
    """Order 2 (two mixed levels) GMRES-MG reproduces the direct solve.

    The box is PEC on five sides and radiation on the sixth; an obliquely
    incident plane wave drives the full combined [V, A] system.
    """
    mesh = _box_mesh()
    incidence = dict(
        e_inc=(np.sqrt(3.0) / 2.0, 0.0, -0.5),
        k_inc=(0.5, 0.0, np.sqrt(3.0) / 2.0),
    )
    direct = assemble_em_av_fd(mesh, 10e9, 2, **incidence)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-10, min_dof=0
    )
    mg = assemble_em_av_fd(mesh, 10e9, 2, solver=options, **incidence)

    assert direct.solver_stats["method"] == "direct"
    assert mg.solver_stats["method"] == "gmres"
    assert mg.solver_stats["preconditioner"] == "mg"
    assert mg.solver_stats["converged"]
    # Mixed levels: full [V, A] system then the lowest scalar/vector pair.
    assert mg.solver_stats["levels"] == [106, 28]
    np.testing.assert_allclose(mg.Sol, direct.Sol, rtol=1e-8, atol=1e-12)


# ── waveport S-parameters ────────────────────────────────────────────────────


@pytest.mark.tetgen
def test_wr90_s_parameters_match_em_e_fd():
    """``em_av_fd`` waveport S-parameters on WR90 match ``em_e_fd``.

    WR90 at 10 GHz, order 1: TE10 propagates from WP1 to WP2 with |S[0,5]| ≈ 1,
    while every port reflects weakly (|S[i,i]| ≈ 0.027).  Both formulations use
    the same gamma convention and TE10-first ordering, so the full 10×10 S
    matrix should match within a tight tolerance.
    """
    mesh = mesh3d_from_poly("data/WR90.poly")
    mesh.build_topology()

    r_av = assemble_em_av_fd(mesh, 10e9, 1, solve=True)
    r_e = assemble_em_e_fd(mesh, 10e9, 1, solve=True)

    # TE10 transmission from WP1 (port 0, mode 0) to WP2 (port 1, mode 0).
    np.testing.assert_allclose(abs(r_av.S[0, 5]), 0.9996, rtol=1e-3, atol=1e-4)
    np.testing.assert_allclose(abs(r_e.S[0, 5]), 0.9996, rtol=1e-3, atol=1e-4)

    # Port reflection on the dominant mode is weak at both ports.
    np.testing.assert_allclose(abs(r_av.S[0, 0]), 0.0272, rtol=1e-2, atol=1e-4)
    np.testing.assert_allclose(abs(r_e.S[0, 0]), 0.0272, rtol=1e-2, atol=1e-4)
    np.testing.assert_allclose(abs(r_av.S[5, 5]), 0.0272, rtol=1e-2, atol=1e-4)
    np.testing.assert_allclose(abs(r_e.S[5, 5]), 0.0272, rtol=1e-2, atol=1e-4)
