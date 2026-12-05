"""Tests for the ``em_e_fd_nl`` solver-policy forwarding."""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.assemblers import assemble_em_e_fd_nl
from fes.core.multigrid import SolverOptions

INCIDENCE = dict(
    e_inc=(np.sqrt(3.0) / 2.0, 0.0, -0.5),
    k_inc=(0.5, 0.0, np.sqrt(3.0) / 2.0),
)


def test_kerr_zero_forwards_solver(box_mesh):
    """Without a nonlinear material the fallback forwards ``solver``.

    The returned ``solver_stats`` come from ``em_e_fd``'s solve, so GMRES-MG
    is visible and matches the direct field.
    """
    direct = assemble_em_e_fd_nl(box_mesh, 10e9, 2, kerr=0.0, **INCIDENCE)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-10, min_dof=0
    )
    mg = assemble_em_e_fd_nl(
        box_mesh, 10e9, 2, kerr=0.0, solver=options, **INCIDENCE
    )

    assert direct.solver_stats["method"] == "direct"
    assert mg.solver_stats["method"] == "gmres"
    assert mg.solver_stats["preconditioner"] == "mg"
    assert mg.solver_stats["converged"]
    np.testing.assert_allclose(mg.Sol, direct.Sol, rtol=1e-8, atol=1e-12)


def test_kerr_fixed_point_forwards_solver(box_mesh):
    """The Kerr fixed-point loop forwards ``solver`` on every iteration.

    The box material is named ``air``; a small positive ``kerr`` makes the
    loop re-assemble and re-solve.  The final ``solver_stats`` describe the
    last iteration, and the MG and direct runs reach the same fixed point.
    """
    kwargs = dict(nl_mtrl_name="air", kerr=1e-3, relax=0.5, **INCIDENCE)
    direct = assemble_em_e_fd_nl(box_mesh, 10e9, 2, **kwargs)
    options = SolverOptions(
        method="gmres", preconditioner="mg", tol=1e-10, min_dof=0
    )
    mg = assemble_em_e_fd_nl(box_mesh, 10e9, 2, solver=options, **kwargs)

    assert direct.solver_stats["method"] == "direct"
    assert mg.solver_stats["method"] == "gmres"
    assert mg.solver_stats["preconditioner"] == "mg"
    assert mg.solver_stats["converged"]
    np.testing.assert_allclose(mg.Sol, direct.Sol, rtol=1e-5, atol=1e-8)
