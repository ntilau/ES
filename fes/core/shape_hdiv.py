"""Raviart-Thomas H(div) reference bases on triangles and tetrahedra.

This module provides the lowest-order Raviart-Thomas space (RT0) used by
H(div)-conforming discretizations.  It mirrors the layout of
:mod:`fes.core.shape3d`: the caller supplies quadrature points in reference
coordinates and the element geometry, and receives the physical basis values
and their divergence.

Reference elements
------------------
* Triangle: ``v0=(0,0)``, ``v1=(1,0)``, ``v2=(0,1)``.
* Tetrahedron: ``v0=(0,0,0)``, ``v1=(1,0,0)``, ``v2=(0,1,0)``, ``v3=(0,0,1)``.

Basis ordering
--------------
Column ``i`` is associated with the entity *opposite* local vertex ``i``
(edge ``i`` in 2D, face ``i`` in 3D), matching ``mesh.face_edges`` (2D) and
``mesh.tet_faces`` (3D).

Reference basis (unit normal flux through the associated entity)::

    2D:  phi_i(xi) = xi - v_i                 div phi_i = 2
    3D:  phi_i(xi) = 2 (xi - v_i)             div phi_i = 6

Push-forward
------------
With ``J[i, k] = dx_k / dxi_i`` (the codebase convention, ``J = dNs_ref @
geo``) the affine Piola transform is::

    N(x) = J^T N_ref(xi) / det(J)             div N = div_ref / det(J)

The signed determinant is used, so the pushed-forward basis keeps the
orientation implied by the element's vertex ordering.  The caller restores a
global, mesh-wide normal orientation with the signs returned by
:func:`fes.core.dof.hdiv_dof_map`.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

__all__ = [
    "ShapeHDiv",
    "hdiv_dof_count_2d",
    "hdiv_dof_count_3d",
    "shape_hdiv_2d",
    "shape_hdiv_3d",
]

#: Reference vertices, in the local vertex order used by the meshes.
_VERTICES_2D = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]])
_VERTICES_3D = np.array(
    [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
)

#: Reference coordinate gradients, ``dns[i, a] = d xi_i / d lambda_a``.
_DNS_REF_2D = np.array([[-1.0, 1.0, 0.0], [-1.0, 0.0, 1.0]])
_DNS_REF_3D = np.array(
    [[-1.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 1.0, 0.0], [-1.0, 0.0, 0.0, 1.0]]
)

#: RT0 reference divergence, ``n!``.
_DIV_REF_2D = 2.0
_DIV_REF_3D = 6.0


class ShapeHDiv(NamedTuple):
    """Physical RT0 basis values and divergences.

    ``N``   shape ``(nq, ndof, dim)`` — basis values at each quadrature point.
    ``div`` shape ``(nq, ndof)``     — divergence at each quadrature point.
    """

    N: np.ndarray
    div: np.ndarray


def _checked_rt_order(order: int) -> int:
    order = int(order)
    if order != 1:
        raise ValueError(
            "only the lowest-order Raviart-Thomas space (RT0) is implemented; "
            f"got order {order}"
        )
    return order


def hdiv_dof_count_2d(order: int) -> int:
    """Number of H(div) DOFs on one triangle: 3 for RT0."""
    _checked_rt_order(order)
    return 3


def hdiv_dof_count_3d(order: int) -> int:
    """Number of H(div) DOFs on one tetrahedron: 4 for RT0."""
    _checked_rt_order(order)
    return 4


def _as_points(points: np.ndarray, dim: int) -> np.ndarray:
    pts = np.asarray(points, dtype=float)
    if pts.ndim != 2 or pts.shape[1] != dim:
        raise ValueError(f"points must have shape (nq, {dim})")
    return pts


def _as_geo(geo: np.ndarray, dim: int) -> np.ndarray:
    geo = np.asarray(geo, dtype=float)
    n_vertices = dim + 1
    if geo.shape != (n_vertices, dim):
        raise ValueError(f"geometry must have shape ({n_vertices}, {dim})")
    return geo


def _piola(n_ref: np.ndarray, div_ref: float, dns_ref: np.ndarray, geo: np.ndarray):
    """Push reference ``(N, div)`` forward to one physical element."""
    jac = dns_ref @ geo  # jac[i, k] = dx_k / dxi_i
    det = float(np.linalg.det(jac))
    if det == 0.0:
        raise ValueError("degenerate element: Jacobian is singular")
    # N[q, i, k] = (1/det) sum_m jac[m, k] N_ref[q, i, m]
    n_phys = np.einsum("mk,qim->qik", jac, n_ref) / det
    div_phys = np.full(n_ref.shape[:2], div_ref / det)
    return n_phys, div_phys


def shape_hdiv_2d(
    order: int,
    points: np.ndarray,
    geo: np.ndarray | None = None,
) -> ShapeHDiv:
    """Evaluate the RT0 basis on a triangle.

    Parameters
    ----------
    order : int
        Must be ``1`` (RT0, the lowest-order space).
    points : ndarray, shape (nq, 2)
        Reference coordinates.
    geo : ndarray, shape (3, 2), optional
        Physical triangle vertices.  When omitted the reference triangle is
        used (identity mapping).
    """
    _checked_rt_order(order)
    pts = _as_points(points, 2)
    if geo is None:
        geo = _VERTICES_2D
    geo = _as_geo(geo, 2)

    n_ref = pts[:, None, :] - _VERTICES_2D[None, :, :]
    div_ref = np.full(n_ref.shape[:2], _DIV_REF_2D)
    return ShapeHDiv(*_piola(n_ref, _DIV_REF_2D, _DNS_REF_2D, geo))


def shape_hdiv_3d(
    order: int,
    points: np.ndarray,
    geo: np.ndarray | None = None,
) -> ShapeHDiv:
    """Evaluate the RT0 basis on a tetrahedron.

    Parameters
    ----------
    order : int
        Must be ``1`` (RT0, the lowest-order space).
    points : ndarray, shape (nq, 3)
        Reference coordinates.
    geo : ndarray, shape (4, 3), optional
        Physical tetrahedron vertices.  When omitted the reference tetrahedron
        is used (identity mapping).
    """
    _checked_rt_order(order)
    pts = _as_points(points, 3)
    if geo is None:
        geo = _VERTICES_3D
    geo = _as_geo(geo, 3)

    n_ref = 2.0 * (pts[:, None, :] - _VERTICES_3D[None, :, :])
    div_ref = np.full(n_ref.shape[:2], _DIV_REF_3D)
    return ShapeHDiv(*_piola(n_ref, _DIV_REF_3D, _DNS_REF_3D, geo))
