"""3D domain eigenmodes (EM_EigenModeSolver): cavity resonances on a tetrahedral mesh.

Solves the generalized eigenproblem

    S x = lambda T x,   lambda = k0^2 = (2*pi f / c0)^2

where ``S`` is the H(curl) curl-curl stiffness and ``T`` the (epsr-weighted)
mass matrix, both assembled over every tetrahedron with ``PerfectE`` (n x E = 0)
edge DOFs constrained on PEC boundary faces.  The eigenvalues give the cavity
cutoff wavenumbers kc = sqrt(lambda) and the resonant frequencies

    f_res = c0 * sqrt(lambda) / (2*pi).

Only order-1 Nédélec edge elements are assembled here (one vector DOF per mesh
edge); higher orders are accepted by signature but follow the same code path
through the shared dof/element-matrix machinery.

The eigenproblem is solved densely (``scipy.linalg.eig``) for deterministic,
bit-comparable results; ``solver="arpack"`` requests shift-invert ARPACK with
a dense fallback.  Static (curl-free) modes at lambda ~ 0 are filtered out, and
the remaining physical modes are ordered by ascending resonant frequency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np
import scipy.linalg
import scipy.sparse as sp
import scipy.sparse.linalg

from ...constants import C0, PI
from ..dof import face_dof_map, vector_dof_count, vector_dof_map
from ..element_matrix import Material, element_matrices_3d
from .errors import NullRightHandSideError

__all__ = ["FDEigSystem", "assemble_em_e_fd_eig"]

#: Eigenvalues below this (relative to the largest) are treated as static
#: curl-free modes and discarded.
_STATIC_TOL = 1e-9


@dataclass
class FDEigSystem:
    """Everything the 3D domain eigenmode assembler produced."""

    mesh: object
    freq: float
    order: int
    k0: float
    kk: float
    dofnum: int
    #: Full (dofnum x dofnum) curl-curl stiffness, upper-triangle storage.
    S: sp.csr_matrix
    #: Full (dofnum x dofnum) epsr-weighted mass matrix, upper-triangle storage.
    T: sp.csr_matrix
    #: Constrained H(curl) DOFs (PerfectE boundary faces), ascending.
    dirichlet: np.ndarray
    #: Free H(curl) DOFs (dofnum - dirichlet), ascending.
    free: np.ndarray
    #: Generalized eigenvalues ``lambda = k0^2``, ascending, physical only.
    eigenvalues: np.ndarray = field(default_factory=lambda: np.zeros(0, complex))
    #: Resonant frequencies ``c0 * sqrt(lambda) / (2*pi)``, ascending.
    resonant_frequencies: np.ndarray = field(default_factory=lambda: np.zeros(0, float))
    #: Cutoff wavenumbers ``sqrt(lambda)``, ascending.
    cutoff_wavenumbers: np.ndarray = field(default_factory=lambda: np.zeros(0, float))
    #: Eigenvectors in global DOF numbering, ``(dofnum, n_modes)``; zero rows on
    #: Dirichlet DOFs.  ``None`` when ``solve=False``.
    eigenvectors: Optional[np.ndarray] = None
    #: Actual solver path: ``"dense"`` or ``"arpack"``.
    solver: str = "dense"
    n_modes: int = 0

    @property
    def n_modes_computed(self) -> int:
        return int(self.eigenvalues.size)


def _upper_triplets(v: np.ndarray, block: np.ndarray):
    """Triplets selected by the reference's ``cdof.v(i) <= cdof.v(j)`` test."""
    rows, cols = np.nonzero(v[:, None] <= v[None, :])
    return v[rows], v[cols], block[rows, cols]


def _dense_to_sparse(parts, size: int) -> sp.csr_matrix:
    if not parts:
        return sp.csr_matrix((size, size), dtype=complex)
    rows = np.concatenate([p[0] for p in parts])
    cols = np.concatenate([p[1] for p in parts])
    vals = np.concatenate([p[2] for p in parts])
    matrix = sp.coo_matrix((vals, (rows, cols)), shape=(size, size), dtype=complex)
    matrix.sum_duplicates()
    matrix.eliminate_zeros()
    return matrix.tocsr()


def _full_symmetric(matrix: sp.spmatrix) -> sp.csr_matrix:
    """Expand a one-triangle matrix to its full symmetric form."""
    matrix = matrix.tocsr()
    diagonal = sp.diags(matrix.diagonal())
    return (matrix + matrix.T - diagonal).tocsr()


def _material_for_tet(mesh, tet_id: int) -> Material:
    return Material.from_solid(mesh.material_for_tet(int(tet_id)))


def _dirichlet_vector_dofs(mesh, order: int) -> np.ndarray:
    """Collect the H(curl) DOFs constrained by ``PerfectE`` boundary faces.

    For order 1 these are the edge DOFs on PEC face edges; for higher orders the
    face-interior and edge-interior levels are included through ``face_dof_map``.
    """
    parts: List[np.ndarray] = []
    for bc in mesh.boundaries:
        if bc.type != "PerfectE":
            continue
        for fid in mesh.faces_for_boundary(bc):
            cdof = face_dof_map(mesh, order, int(fid))
            parts.append(cdof.v)
    if not parts:
        return np.zeros(0, dtype=np.int64)
    return np.unique(np.concatenate(parts))


def _assemble_ST(mesh, order: int, dofnum: int):
    """Assemble the curl-curl stiffness S and mass matrix T over all tets."""
    parts_s: List[tuple] = []
    parts_t: List[tuple] = []
    for tet_id in range(mesh.n_tetras):
        material = _material_for_tet(mesh, tet_id)
        lmat = element_matrices_3d(order, mesh.tet_geo(tet_id), material)
        v = vector_dof_map(mesh, order, tet_id)
        parts_s.append(_upper_triplets(v, lmat.S))
        parts_t.append(_upper_triplets(v, lmat.T))
    S = _dense_to_sparse(parts_s, dofnum)
    T = _dense_to_sparse(parts_t, dofnum)
    return S, T


def _eig_arpack(S_free, T_free, nmodes: int, shift: float, eig_tol: float):
    """Shift-invert ARPACK for the smallest eigenvalues of S x = l T x.

    Factorises ``S/shift - T`` once and asks ARPACK for the Ritz values of the
    inverse operator nearest the shift.  Returns ``(lam, vectors)`` or ``None``
    when ARPACK does not converge.
    """
    n = S_free.shape[0]
    if n < 2:
        return None
    S_c = S_free.tocsc() if sp.issparse(S_free) else sp.csc_matrix(S_free)
    T_c = T_free.tocsc() if sp.issparse(T_free) else sp.csc_matrix(T_free)
    A_s = (S_c / shift - T_c).tocsc()
    try:
        lu = scipy.sparse.linalg.splu(A_s)
    except RuntimeError:
        return None

    def matvec(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=complex).reshape(n)
        y = np.asarray(T_c @ x, dtype=complex).reshape(n) / shift
        return lu.solve(y)

    operator = scipy.sparse.linalg.LinearOperator((n, n), matvec=matvec, dtype=complex)
    rng = np.random.default_rng(0)
    v0 = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    v0 = v0 / np.linalg.norm(v0)
    k = min(max(nmodes * 6, 16), n - 1)
    if k < 1:
        return None
    ncv = min(2 * k + 1, n - 1)
    if ncv <= k:
        return None
    try:
        theta, vectors = scipy.sparse.linalg.eigs(
            operator, k=k, which="LM", ncv=ncv, tol=eig_tol, v0=v0,
            return_eigenvectors=True,
        )
    except scipy.sparse.linalg.ArpackNoConvergence:
        return None
    if vectors is None:
        return None
    theta = np.asarray(theta, dtype=complex)
    lam = shift + 1.0 / theta
    vectors = np.asarray(vectors, dtype=complex)
    return lam, vectors


def assemble_em_e_fd_eig(
    mesh,
    freq: float,
    order: int = 1,
    *,
    n_modes: Optional[int] = None,
    shift: Optional[float] = None,
    solver: str = "auto",
    eig_tol: float = 0.0,
    solve: bool = True,
) -> FDEigSystem:
    """Assemble and (by default) solve the 3D domain eigenproblem.

    Parameters
    ----------
    mesh : fes.mesh.mesh3d.Mesh3D
        A 3D tetrahedral mesh (topology already built).
    freq : float
        Frequency in Hz; ``k0 = 2*pi*f/c0`` sets the shift default.
    order : int
        Polynomial order (1-4).  Order 1 assembles one vector DOF per edge.
    n_modes : int | None
        Number of eigenmodes to compute; ``None`` or 0 uses all physical modes.
    shift : float | None
        Shift for the ARPACK path; defaults to ``-kk`` (near the bottom of the
        spectrum, targeting the lowest cutoff wavenumbers).
    solver : str
        ``"dense"`` (full generalized eigensolve, default), ``"arpack"``
        (shift-invert with dense fallback), or ``"auto"`` (alias for arpack).
    eig_tol : float
        ARPACK tolerance.
    solve : bool
        When ``False`` only the matrices and DOF bookkeeping are returned.
    """
    if getattr(mesh, "n_tetras", 0) == 0:
        raise ValueError("em_e_fd_eig requires a 3D tetrahedral mesh")

    order = int(order)
    freq = float(freq)
    mesh.build_topology()

    k0 = 2.0 * PI * freq / C0
    kk = k0 * k0
    dofnum = vector_dof_count(mesh, order)

    # ── bulk assembly: S and T separately ────────────────────────────────────
    S, T = _assemble_ST(mesh, order, dofnum)
    S = _full_symmetric(S)
    T = _full_symmetric(T)

    # ── PerfectE Dirichlet DOFs ──────────────────────────────────────────────
    dirichlet = _dirichlet_vector_dofs(mesh, order)
    free = np.setdiff1d(np.arange(dofnum, dtype=np.int64), dirichlet)

    system = FDEigSystem(
        mesh=mesh,
        freq=freq,
        order=order,
        k0=k0,
        kk=kk,
        dofnum=dofnum,
        S=S,
        T=T,
        dirichlet=dirichlet,
        free=free,
        n_modes=0,
    )

    if not solve or free.size < 2:
        return system

    S_free = S[free][:, free].toarray()
    T_free = T[free][:, free].toarray()

    if solver == "arnoldi":
        solver = "arpack"
    if solver not in ("dense", "arpack", "auto"):
        raise ValueError(
            f"unknown solver {solver!r}; use 'dense', 'arpack' or 'auto'"
        )

    if solver in ("arpack", "auto"):
        if shift is None:
            shift = -kk  # near the bottom: target lowest kc^2
        if shift == 0:
            raise ValueError(
                "shift must be non-zero for the shift-invert eigen-solver; "
                f"got shift={shift} (freq={freq} Hz gives kk={kk})"
            )
        result = _eig_arpack(S_free, T_free, int(n_modes or free.size), shift, eig_tol)
        if result is not None:
            cand_lam, cand_vec = result
            system.solver = "arpack"
        else:
            cand_lam = cand_vec = None
            system.solver = "dense"
    else:
        cand_lam = cand_vec = None
        system.solver = "dense"

    if cand_lam is None:
        lam, vectors = scipy.linalg.eig(S_free, T_free)
        system.solver = "dense"
    else:
        lam, vectors = cand_lam, cand_vec

    lam = np.asarray(lam, dtype=complex)
    vectors = np.asarray(vectors, dtype=complex)

    # Discard static (curl-free) modes at lambda ~ 0, keep physical kc^2 > 0.
    scale = np.max(np.abs(lam)) if lam.size else 0.0
    physical = np.real(lam) > _STATIC_TOL * max(scale, np.finfo(float).tiny)
    lam = lam[physical]
    vectors = vectors[:, physical]

    # Order by ascending cutoff wavenumber (ascending resonant frequency).
    order_idx = np.argsort(np.real(lam), kind="stable")
    lam = lam[order_idx]
    vectors = vectors[:, order_idx]

    take = lam.size
    if n_modes is not None and int(n_modes) > 0:
        take = min(int(n_modes), take)
    lam = lam[:take]
    vectors = vectors[:, :take]

    kc = np.sqrt(np.real(lam))
    f_res = C0 * kc / (2.0 * PI)

    # Map eigenvectors back to global DOF numbering (zero on Dirichlet DOFs).
    full = np.zeros((dofnum, take), dtype=complex)
    full[free, :] = vectors

    system.eigenvalues = lam
    system.cutoff_wavenumbers = kc
    system.resonant_frequencies = f_res
    system.eigenvectors = full
    system.n_modes = take
    return system
