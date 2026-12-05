"""Tests for the ``em_e_fd_dd`` domain-decomposition solver policy."""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.assemblers import assemble_em_e_fd, assemble_em_e_fd_dd
from fes.core.multigrid import SolverOptions

#: Oblique incidence (normal incidence gives a zero RHS through
#: ``einc_face_vector``, which would make the solve trivial).
INCIDENCE = dict(
    e_inc=(np.sqrt(3.0) / 2.0, 0.0, -0.5),
    k_inc=(0.5, 0.0, np.sqrt(3.0) / 2.0),
)


def test_incident_wave_multigrid_matches_direct(box_mesh):
    """GMRES-MG reproduces the direct incident-wave solve.

    With no waveports the DD path has nothing to partition, so it falls back
    to ``em_e_fd``'s full-system solve.  The p-levels span the global vector
    DOFs and ``solver_stats`` reports them.
    """
    direct = assemble_em_e_fd_dd(box_mesh, 10e9, 2, **INCIDENCE)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-10, min_dof=0
    )
    mg = assemble_em_e_fd_dd(box_mesh, 10e9, 2, solver=options, **INCIDENCE)

    assert direct.solver_stats["method"] == "direct"
    assert mg.solver_stats["method"] == "gmres"
    assert mg.solver_stats["preconditioner"] == "mg"
    assert mg.solver_stats["converged"]
    # Vector-only nested levels: order 2 then order 1.
    assert len(mg.solver_stats["levels"]) == 2
    assert mg.solver_stats["levels"][0] == direct.dofnum
    np.testing.assert_allclose(mg.Sol, direct.Sol, rtol=1e-8, atol=1e-12)


def test_incident_wave_fallback_matches_em_e_fd(box_mesh):
    """The DD fallback applies the same Dirichlet treatment as ``em_e_fd``.

    Before the solver-policy integration the incident fallback solved the raw
    matrix (singular on the Dirichlet rows) and then discarded the solution
    through ``_extract_solution_full``.
    """
    dd = assemble_em_e_fd_dd(box_mesh, 10e9, 2, **INCIDENCE)
    ref = assemble_em_e_fd(box_mesh, 10e9, 2, **INCIDENCE)
    assert np.any(dd.Sol != 0)
    np.testing.assert_allclose(dd.Sol, ref.Sol, rtol=1e-10, atol=1e-12)


@pytest.mark.tetgen
def test_wr90_reduced_fallback_matches_em_e_fd():
    """``n_dd == 1`` solves the same reduced system as ``em_e_fd``."""
    from pathlib import Path

    from fes.mesh.mesh3d import mesh3d_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh3d_from_poly(repo / "data" / "WR90.poly")
    mesh.build_topology()

    ref = assemble_em_e_fd(mesh, 1e10, 1)
    dd = assemble_em_e_fd_dd(mesh, 1e10, 1, n_dd=1)

    assert dd.solver_stats["method"] == "direct"
    np.testing.assert_allclose(dd.S, ref.S, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(dd.Sol, ref.Sol, rtol=1e-12, atol=1e-14)


@pytest.mark.tetgen
def test_wr90_dd_final_solve_path_matches_em_e_fd():
    """``n_dd > 1`` reaches the final reduced solve and matches ``em_e_fd``."""
    from pathlib import Path

    from fes.mesh.mesh3d import mesh3d_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh3d_from_poly(repo / "data" / "WR90.poly")
    mesh.build_topology()

    ref = assemble_em_e_fd(mesh, 1e10, 1)
    dd = assemble_em_e_fd_dd(mesh, 1e10, 1, n_dd=2)

    assert dd.solver_stats["method"] == "direct"
    np.testing.assert_allclose(dd.S, ref.S, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(dd.Sol, ref.Sol, rtol=1e-12, atol=1e-14)


@pytest.mark.tetgen
def test_wr90_p2_reduced_multigrid_levels():
    """The reduced system's levels match ``em_e_fd``'s and MG reproduces it."""
    from pathlib import Path

    from fes.mesh.mesh3d import mesh3d_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh3d_from_poly(repo / "data" / "WR90.poly")
    mesh.build_topology()

    ref = assemble_em_e_fd(mesh, 1e10, 2)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-9, min_dof=0
    )
    dd = assemble_em_e_fd_dd(mesh, 1e10, 2, n_dd=1, solver=options)

    assert dd.solver_stats["preconditioner"] == "mg"
    assert dd.solver_stats["converged"]
    assert dd.solver_stats["levels"] == [11608, 1938]
    np.testing.assert_allclose(dd.S, ref.S, atol=1e-7)


@pytest.mark.tetgen
@pytest.mark.slow
def test_wr90_p2_dd_final_solve_multigrid_matches_direct():
    """The ``n_dd > 1`` final reduced solve honours GMRES-MG.

    WR90 at 10 GHz, order 2: the reduced system has the same vector levels
    as ``em_e_fd`` (``[11608, 1938]``).
    """
    from pathlib import Path

    from fes.mesh.mesh3d import mesh3d_from_poly

    repo = Path(__file__).resolve().parents[1]
    mesh = mesh3d_from_poly(repo / "data" / "WR90.poly")
    mesh.build_topology()

    direct = assemble_em_e_fd_dd(mesh, 1e10, 2, n_dd=2)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-9, min_dof=0
    )
    mg = assemble_em_e_fd_dd(mesh, 1e10, 2, n_dd=2, solver=options)

    assert direct.solver_stats["method"] == "direct"
    assert mg.solver_stats["preconditioner"] == "mg"
    assert mg.solver_stats["converged"]
    assert mg.solver_stats["levels"] == [11608, 1938]
    np.testing.assert_allclose(mg.S, direct.S, atol=1e-7)
