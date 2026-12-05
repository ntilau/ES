"""Mixed H(div) x H(grad) Poisson on triangular and tetrahedral meshes.

This module assembles the two lowest stable Raviart-Thomas pairs for the mixed
Poisson problem:

    u = grad p,
    (u, v) + (p, div v) = 0        for every v with v.n = 0 on the boundary,
    (div u, q)          = (f, q)   for every scalar q,

with the normal flux ``u.n`` prescribed on every boundary edge (2D) or face
(3D):

    * order 1: RT0 x P0 -- ``u`` in the lowest-order Raviart-Thomas space, ``p``
      piecewise constant with one unknown per element.
    * order 2: RT1 x P1 -- ``u`` in the next Raviart-Thomas space, ``p``
      continuous and piecewise linear at the nodes.

The global system is the symmetric saddle point

    [ M   B^T ] [u]   [ 0 ]
    [ B    0  ] [p] = [ f ]

where ``M`` is the H(div) mass, ``B`` the divergence coupling, and the constant
pressure mode is pinned by default (all boundary fluxes are prescribed, so
``p`` is determined only up to an additive constant).

RT0 × P0 is the lowest-order member of the stable Raviart-Thomas family.
RT1 × P1 is stable as well, since ``div RT1 = P1`` elementwise; pairing RT0
with P1 (:func:`fes.core.element_matrix.div_hdiv`) is *not* LBB-stable because
``div RT0`` is only elementwise constant.

This is a general numerical utility.  It is not wired into the ``.poly`` CLI
yet: the reference formulations have no mixed H(div) driver, and a CLI
formulation still needs a source/boundary data model and vector post-processing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Union

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg

from ..dof import hdiv_dof_count, hdiv_dof_map, scalar_dof_count, scalar_dof_map
from ..element_matrix import div_hdiv, div_hdiv_p0, mass_hdiv
from ..quadrature import quadrature_2d, quadrature_3d

__all__ = [
    "MixedPoissonSystem",
    "assemble_mixed_poisson",
    "hdiv_boundary_dofs",
]

#: Source term: a constant, one value per element, or ``f(x)`` evaluated at
#: quadrature points of shape ``(n, dim)``.
Source = Union[float, np.ndarray, Callable[[np.ndarray], np.ndarray]]
#: Boundary normal-flux data: a constant, a value per boundary DOF, or a full
#: ``(n_hdiv,)`` vector (interior entries are ignored).
Flux = Union[None, float, np.ndarray]


@dataclass
class MixedPoissonSystem:
    """Everything the mixed-Poisson assembler produced.

    ``boundary`` and ``free`` are the global H(div) DOF ids that were
    prescribed and left free.  ``mass`` and ``divergence`` are the full-size
    global blocks; ``matrix`` and ``rhs`` are the *reduced* saddle point
    system after eliminating the prescribed flux DOFs (and, when
    ``pin_pressure`` was set, pinning the first pressure unknown to zero).
    ``u`` is the full ``(n_hdiv,)`` flux vector and ``p`` the
    ``(n_pressure,)`` pressure vector -- piecewise constant per cell for
    order 1, nodal P1 for order 2; both are ``None`` when ``solve=False``.
    ``n_pressure`` is the number of pressure unknowns (``n_cells`` for order
    1, ``n_nodes`` for order 2).
    """

    mesh: object
    order: int
    n_hdiv: int
    n_cells: int
    n_pressure: int
    boundary: np.ndarray
    free: np.ndarray
    mass: sp.csr_matrix
    divergence: sp.csr_matrix
    source: np.ndarray
    flux: np.ndarray
    matrix: Optional[sp.csr_matrix] = None
    rhs: Optional[np.ndarray] = None
    u: Optional[np.ndarray] = None
    p: Optional[np.ndarray] = None


def _dimension(mesh) -> int:
    """Return 3 for a tetrahedral mesh, 2 otherwise."""
    return 3 if getattr(mesh, "dim", 2) == 3 else 2


def hdiv_boundary_dofs(mesh) -> np.ndarray:
    """Return the RT0 DOF ids on the boundary, in ascending order.

    An entity is a boundary entity when exactly one element references it in
    the connectivity table (``face_edges`` in 2D, ``tet_faces`` in 3D), which
    is independent of the mesh's boundary labels.  The connectivity is built
    if it is missing.
    """
    if _dimension(mesh) == 3:
        local = getattr(mesh, "tet_faces", None)
        if local is None:
            mesh.build_tet_connectivity()
            local = mesh.tet_faces
        count = int(mesh.n_faces)
    else:
        local = getattr(mesh, "face_edges", None)
        if local is None:
            mesh.build_2d_edge_connectivity()
            local = mesh.face_edges
        count = int(mesh.n_edges)
    used = np.bincount(np.asarray(local, dtype=np.int64).ravel(), minlength=count)
    return np.flatnonzero(used == 1).astype(np.int64)


def _geometry(mesh):
    """Return ``(geo, det, volumes)`` for every element.

    ``geo`` is ``(n_cells, 4, 3)`` or ``(n_cells, 3, 2)``.  ``det`` is the
    absolute reference Jacobian determinant (twice the area in 2D, six times
    the volume in 3D), so ``det * quadrature_weights`` integrates over the
    physical element.
    """
    dim = _dimension(mesh)
    nodes = np.asarray(mesh.nodes, dtype=float)[:, :dim]
    cells = mesh.tetras if dim == 3 else mesh.faces
    geo = nodes[np.asarray(cells, dtype=np.int64)]
    if dim == 3:
        edge_a = geo[:, 1] - geo[:, 0]
        edge_b = geo[:, 2] - geo[:, 0]
        edge_c = geo[:, 3] - geo[:, 0]
        det = np.abs(np.einsum("ij,ij->i", edge_a, np.cross(edge_b, edge_c)))
        volumes = det / 6.0
    else:
        edge_a = geo[:, 1] - geo[:, 0]
        edge_b = geo[:, 2] - geo[:, 0]
        det = np.abs(
            edge_a[:, 0] * edge_b[:, 1] - edge_a[:, 1] * edge_b[:, 0]
        )
        volumes = det / 2.0
    return geo, det, volumes


def _source_terms(source: Source, geo: np.ndarray, det: np.ndarray,
                  volumes: np.ndarray, dim: int) -> np.ndarray:
    """Return ``(f, q_e) = int_K f dx`` for every element."""
    n_cells = det.shape[0]
    if callable(source):
        if dim == 3:
            points, weights = quadrature_3d(2)
        else:
            points, weights = quadrature_2d(2)
        lam = np.column_stack([1.0 - points.sum(axis=1), points])
        # Physical quadrature points, (n_cells, nq, dim).
        at = np.einsum("qa,ead->eqd", lam, geo)
        values = np.asarray(source(at.reshape(-1, dim)), dtype=float)
        if values.size == 1 and n_cells * points.shape[0] > 1:
            values = np.full(n_cells * points.shape[0], float(values.flat[0]))
        if values.size != n_cells * points.shape[0]:
            raise ValueError(
                "source callable must return one value per point; expected "
                f"{n_cells * points.shape[0]}, got {values.size}"
            )
        values = values.reshape(n_cells, points.shape[0])
        return det * (values @ weights)

    values = np.asarray(source, dtype=float)
    if values.ndim == 0:
        return float(values) * volumes
    if values.shape != (n_cells,):
        raise ValueError(
            f"source must be a scalar, a ({n_cells},) array, or a callable; "
            f"got shape {values.shape}"
        )
    return values * volumes


def _boundary_flux(flux: Flux, n_hdiv: int, boundary: np.ndarray) -> np.ndarray:
    """Return the full ``(n_hdiv,)`` vector of prescribed flux DOFs."""
    prescribed = np.zeros(n_hdiv)
    if flux is None:
        return prescribed
    values = np.asarray(flux, dtype=float)
    if values.ndim == 0:
        prescribed[boundary] = float(values)
        return prescribed
    if values.shape == (n_hdiv,):
        prescribed = values.astype(float, copy=True)
    elif values.shape == boundary.shape:
        prescribed[boundary] = values
    else:
        raise ValueError(
            "flux must be None, a scalar, a full (n_hdiv,) vector, or one "
            f"value per boundary DOF ({boundary.size},); got shape "
            f"{values.shape}"
        )
    if not np.all(np.isfinite(prescribed[boundary])):
        raise ValueError("prescribed boundary flux values must be finite")
    return prescribed


def assemble_mixed_poisson(
    mesh,
    source: Source = 0.0,
    *,
    flux: Flux = None,
    order: int = 1,
    solve: bool = True,
    pin_pressure: bool = True,
) -> MixedPoissonSystem:
    """Assemble (and by default solve) the mixed Poisson system.

    Parameters
    ----------
    mesh : Mesh2D | Mesh3D
        Triangular or tetrahedral mesh.  Connectivity is built if missing.
    source : float, ndarray, or callable
        The right-hand side ``f`` in ``div u = f``: a constant, one value per
        element, or a function of the physical coordinates.
    flux : None, float, ndarray, optional
        Prescribed normal flux ``u.n`` on the boundary, given as values of the
        H(div) boundary DOFs (one per edge for RT0, all moments of every
        boundary edge/face for RT1).  ``None`` means a homogeneous boundary;
        a scalar or one value per boundary DOF is broadcast.  A full
        ``(n_hdiv,)`` vector is also accepted (its interior entries are
        ignored).  Flux data must be consistent with *source*: the total
        source ``int f`` equals the total boundary flux.
    order : int
        ``1`` for the RT0×P0 pair (piecewise-constant pressure) or ``2`` for
        the RT1×P1 pair (nodal, piecewise-linear pressure).  Any other value
        raises :class:`ValueError`.
    solve : bool
        When ``False`` only the matrices and right-hand side are built.
    pin_pressure : bool
        Pin the first pressure unknown to zero.  All boundary fluxes are
        prescribed, so the pressure is determined only up to an additive
        constant; pinning removes that null mode.  Set ``False`` to obtain the
        singular saddle-point matrix.

    Returns
    -------
    MixedPoissonSystem
    """
    order = int(order)
    if order not in (1, 2):
        raise ValueError(
            "only RT0 x P0 (order 1) and RT1 x P1 (order 2) are implemented; "
            f"got order {order}"
        )

    dim = _dimension(mesh)
    if dim == 3:
        if getattr(mesh, "tet_faces", None) is None:
            mesh.build_tet_connectivity()
        n_cells = int(mesh.n_tetras)
    else:
        if getattr(mesh, "face_edges", None) is None:
            mesh.build_2d_edge_connectivity()
        n_cells = int(mesh.n_faces)

    geo, det, volumes = _geometry(mesh)
    source_terms = _source_terms(source, geo, det, volumes, dim)
    n_hdiv = int(hdiv_dof_count(mesh, order))
    n_pressure = n_cells if order == 1 else int(scalar_dof_count(mesh, 1))

    # Boundary DOFs: entity ids for RT0; all moments of boundary entities for RT1.
    entities = hdiv_boundary_dofs(mesh)
    moment_count = 2 if dim == 2 else 3
    if order == 1:
        boundary = entities
    else:
        boundary = np.sort(
            np.concatenate(
                [moment_count * entities + m for m in range(moment_count)]
            )
        )
    is_boundary = np.zeros(n_hdiv, dtype=bool)
    is_boundary[boundary] = True
    free = np.flatnonzero(~is_boundary).astype(np.int64)
    prescribed = _boundary_flux(flux, n_hdiv, boundary)

    # P1 pressure source terms are evaluated element by element on the same
    # rules the mass/divergence kernels use.
    points, weights = (
        quadrature_2d(3) if dim == 2 else quadrature_3d(3)
    )
    lam = np.column_stack([1.0 - points.sum(axis=1), points])

    mass_rows, mass_cols, mass_vals = [], [], []
    div_rows, div_cols, div_vals = [], [], []
    rhs_p = np.zeros(n_pressure, dtype=float)
    for cell in range(n_cells):
        dof = hdiv_dof_map(mesh, order, cell)
        ids = np.asarray(dof.ids, dtype=np.int64)
        n_local = ids.size

        if order == 1:
            local_mass = mass_hdiv(1, geo[cell], dof.signs)
            local_div = div_hdiv_p0(1, geo[cell], dof.signs)[0]
            press = np.array([cell], dtype=np.int64)
            rhs_p[cell] += source_terms[cell]
        else:
            transform = np.asarray(dof.transform, dtype=float)
            local_mass = (
                transform.T @ mass_hdiv(2, geo[cell], None) @ transform
            )
            # Local divergence D_loc[i, a] = int div N_i lambda_a; with local
            # coefficients d = transform @ c, the row for pressure dof a is
            # (D_loc.T @ transform).T, i.e. rows = pressure dofs.
            local_div = div_hdiv(2, geo[cell], None).T @ transform
            press = scalar_dof_map(mesh, 1, cell)
            if callable(source):
                at = np.einsum("qa,ad->qd", lam, geo[cell])
                values = np.asarray(source(at), dtype=float)
                if values.size == 1:
                    values = np.full(points.shape[0], float(values.flat[0]))
                if values.size != points.shape[0]:
                    raise ValueError(
                        "source callable must return one value per quadrature "
                        f"point; expected {points.shape[0]}, got {values.size}"
                    )
            else:
                values = np.asarray(source, dtype=float)
                if values.ndim == 0:
                    values = float(values)
                elif values.shape == (n_cells,):
                    values = float(values[cell])
                else:
                    raise ValueError(
                        "source must be a scalar, a "
                        f"({n_cells},) array, or a callable; got shape "
                        f"{values.shape}"
                    )
            rhs_p[press] += det[cell] * (weights * values) @ lam

        mass_rows.append(np.repeat(ids, n_local))
        mass_cols.append(np.tile(ids, n_local))
        mass_vals.append(local_mass.ravel())
        div_rows.append(np.repeat(press, n_local))
        div_cols.append(np.tile(ids, press.size))
        div_vals.append(local_div.ravel())

    if n_cells:
        mass = sp.coo_matrix(
            (
                np.concatenate(mass_vals),
                (np.concatenate(mass_rows), np.concatenate(mass_cols)),
            ),
            shape=(n_hdiv, n_hdiv),
        ).tocsr()
        divergence = sp.coo_matrix(
            (
                np.concatenate(div_vals),
                (np.concatenate(div_rows), np.concatenate(div_cols)),
            ),
            shape=(n_pressure, n_hdiv),
        ).tocsr()
    else:
        mass = sp.csr_matrix((n_hdiv, n_hdiv))
        divergence = sp.csr_matrix((0, n_hdiv))

    # Eliminate the prescribed flux DOFs:
    #   M_FF u_F + B_F^T p = -M_FI g_I
    #   B_F u_F            = f - B_I g_I
    mass_ff = mass[free][:, free]
    mass_fi = mass[free][:, boundary]
    div_f = divergence[:, free]
    div_i = divergence[:, boundary]
    matrix = sp.bmat([[mass_ff, div_f.T], [div_f, None]], format="csr")
    rhs = np.concatenate(
        [-mass_fi @ prescribed[boundary], rhs_p - div_i @ prescribed[boundary]]
    )

    if pin_pressure and n_pressure:
        # Fix p_0 = 0; the pressure is otherwise determined up to a constant.
        pinned = matrix.tolil()
        index = int(free.size)
        pinned[index, :] = 0.0
        pinned[:, index] = 0.0
        pinned[index, index] = 1.0
        matrix = pinned.tocsr()
        rhs[index] = 0.0

    u = None
    p = None
    if solve and matrix.shape[0]:
        solution = scipy.sparse.linalg.spsolve(matrix, rhs)
        u = prescribed.copy()
        u[free] = solution[: free.size]
        p = np.asarray(solution[free.size :], dtype=float)

    return MixedPoissonSystem(
        mesh=mesh,
        order=order,
        n_hdiv=n_hdiv,
        n_cells=n_cells,
        n_pressure=n_pressure,
        boundary=boundary,
        free=free,
        mass=mass,
        divergence=divergence,
        source=rhs_p,
        flux=prescribed,
        matrix=matrix,
        rhs=rhs,
        u=u,
        p=p,
    )
