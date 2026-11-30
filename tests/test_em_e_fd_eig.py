"""Tests for the 3D domain eigenmode assembler (em_e_fd_eig).

These pin the S/T assembly, the PerfectE Dirichlet collection, the static-mode
filter and the resonant-frequency computation on a small hand-built tetrahedral
mesh whose free DOF count is known exactly.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.assemblers import assemble_em_e_fd_eig
from fes.core.assemblers.em_e_fd_eig import _dirichlet_vector_dofs
from fes.mesh.mesh3d import Mesh3D
from fes.mesh.poly_header import Boundary, Solid


def _two_tet_mesh() -> Mesh3D:
    """Two tetrahedra sharing face (1,2,3).

    Nodes: 0=(0,0,0), 1=(1,0,0), 2=(0,1,0), 3=(0,0,1), 4=(1,1,1).
    Tet 0 = (0,1,2,3), tet 1 = (1,2,3,4).  The three faces meeting at node 0
    are PEC (label 10); the three opposite outer faces are PerfectH (label 11).

    Boundary faces (belong to exactly one tet):
      (0,1,2) PEC, (0,1,3) PEC, (0,2,3) PEC,
      (1,2,4) open, (1,3,4) open, (2,3,4) open

    PEC edges: (0,1),(0,2),(0,3),(1,2),(1,3),(2,3)  -> 6 constrained
    All edges: the six above plus (1,4),(2,4),(3,4)  -> 9 total
    Free edges at order 1: (1,4),(2,4),(3,4)         -> 3 free DOFs
    """
    nodes = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 1.0, 1.0],
        ],
        dtype=float,
    )
    tetras = np.array([[0, 1, 2, 3], [1, 2, 3, 4]], dtype=np.int64)
    tet_labels = np.ones(2, dtype=np.int64)

    faces = np.array(
        [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 4], [1, 3, 4], [2, 3, 4]],
        dtype=np.int64,
    )
    face_labels = np.array([10, 10, 10, 11, 11, 11], dtype=np.int64)

    edges = np.array(
        [[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3], [1, 4], [2, 4], [3, 4]],
        dtype=np.int64,
    )
    edge_labels = np.zeros(9, dtype=np.int64)

    materials = {1: Solid(name="air", epsr=1.0, mur=1.0, sigma=0.0, tand=0.0,
                          material="air", label=1)}
    boundaries = [
        Boundary(name="PEC", label=10, type="PerfectE", num_modes=0),
        Boundary(name="OPEN", label=11, type="PerfectH", num_modes=0),
    ]
    mesh = Mesh3D(
        nodes=nodes, tetras=tetras, tet_labels=tet_labels,
        edges=edges, edge_labels=edge_labels,
        faces=faces, face_labels=face_labels,
        materials=materials, boundaries=boundaries, name="two_tet",
    )
    mesh.build_topology()
    return mesh


# ── assembly / bookkeeping ───────────────────────────────────────────────────


def test_dirichlet_collects_pec_edges() -> None:
    """Exactly the six edges touching node 0 are constrained."""
    mesh = _two_tet_mesh()
    d = _dirichlet_vector_dofs(mesh, 1)
    assert d.tolist() == [0, 1, 2, 3, 4, 5]


def test_free_dof_count_is_three() -> None:
    """Three edges are not on any PEC face."""
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1.0, solve=False)
    assert system.free.tolist() == [6, 7, 8]
    assert system.dirichlet.tolist() == [0, 1, 2, 3, 4, 5]


def test_s_and_t_are_symmetric() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1.0, solve=False)
    for name, mat in (("S", system.S), ("T", system.T)):
        dense = mat.toarray()
        np.testing.assert_allclose(dense, dense.T, atol=1e-12,
                                   err_msg=f"{name} not symmetric")


def test_t_is_positive_definite_on_free_dofs() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1.0, solve=False)
    tfree = system.T[system.free][:, system.free].toarray()
    np.testing.assert_allclose(tfree, tfree.T, atol=1e-12)
    assert np.all(np.linalg.eigvalsh(tfree) > 0.0)


def test_s_is_positive_semidefinite_on_free_dofs() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1.0, solve=False)
    sfree = system.S[system.free][:, system.free].toarray()
    np.testing.assert_allclose(sfree, sfree.T, atol=1e-12)
    assert np.all(np.linalg.eigvalsh(sfree) >= -1e-9)


# ── eigen-solve ──────────────────────────────────────────────────────────────


def test_eigenvalues_are_real_and_nonnegative() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solve=True)
    assert system.solver == "dense"
    # At most one eigenvalue per free DOF; static (curl-free) modes are
    # filtered out, so the count can be smaller than the free-DOF count.
    assert 0 < system.eigenvalues.size <= system.free.size
    np.testing.assert_allclose(system.eigenvalues.imag, 0.0, atol=1e-9)
    assert np.all(system.eigenvalues.real >= 0.0)


def test_static_modes_are_filtered() -> None:
    """No eigenvalue is (numerically) zero after the static filter."""
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solve=True)
    scale = np.max(np.abs(system.eigenvalues.real)) if system.eigenvalues.size else 1.0
    assert np.all(system.eigenvalues.real > 1e-9 * max(scale, 1.0))


def test_resonant_frequencies_are_ordered() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solve=True)
    rf = system.resonant_frequencies
    assert np.all(np.diff(rf) >= 0.0)
    kc = system.cutoff_wavenumbers
    np.testing.assert_allclose(kc, np.sqrt(system.eigenvalues.real), atol=1e-9)
    np.testing.assert_allclose(rf, 299792458.0 * kc / (2.0 * np.pi), atol=1e-6)


def test_eigenvectors_have_zero_dirichlet_rows() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solve=True)
    assert system.eigenvectors is not None
    assert system.eigenvectors.shape[0] == system.dofnum
    np.testing.assert_allclose(
        system.eigenvectors[system.dirichlet, :], 0.0, atol=1e-12
    )


def test_n_modes_clamped() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, n_modes=1, solve=True)
    assert system.n_modes == 1
    assert system.eigenvalues.size == 1
    assert system.eigenvectors.shape[1] == 1


def test_arpack_falls_back_to_dense() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solver="arpack", solve=True)
    assert system.solver in ("arpack", "dense")
    assert 0 < system.eigenvalues.size <= system.free.size


def test_zero_shift_is_rejected() -> None:
    mesh = _two_tet_mesh()
    with pytest.raises(ValueError, match="shift must be non-zero"):
        # shift=0 with solver='arpack' hits the division-by-zero guard
        # in the shift-invert operator via -kk default only when kk=0; here
        # freq=0 gives kk=0 and shift defaults to 0.
        assemble_em_e_fd_eig(mesh, 0.0, solver="arpack", solve=True)


def test_unknown_solver_raises() -> None:
    mesh = _two_tet_mesh()
    with pytest.raises(ValueError, match="unknown solver"):
        assemble_em_e_fd_eig(mesh, 1e9, solver="bogus", solve=True)


def test_2d_mesh_raises() -> None:
    from fes.mesh.mesh2d import Mesh2D
    mesh = Mesh2D(
        nodes=np.zeros((3, 3)), faces=np.zeros((1, 3), dtype=np.int64),
        face_labels=np.zeros(1, dtype=np.int64),
        edges=np.zeros((3, 2), dtype=np.int64),
        edge_labels=np.zeros(3, dtype=np.int64),
        materials={}, boundaries=[], n_boundary_edges=3,
    )
    with pytest.raises(ValueError, match="requires a 3D"):
        assemble_em_e_fd_eig(mesh, 1e9, solve=False)


def test_solve_false_returns_unsolved() -> None:
    mesh = _two_tet_mesh()
    system = assemble_em_e_fd_eig(mesh, 1e9, solve=False)
    assert system.eigenvalues.size == 0
    assert system.eigenvectors is None
    assert system.n_modes == 0
