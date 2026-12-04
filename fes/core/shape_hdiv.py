"""Raviart-Thomas H(div) reference bases on triangles and tetrahedra.

This module provides the lowest-order Raviart-Thomas space (RT0) and its
next member (RT1) for H(div)-conforming discretizations.  It mirrors the
layout of :mod:`fes.core.shape3d`: the caller supplies quadrature points in
reference coordinates and the element geometry, and receives the physical
basis values and their divergence.

Reference elements
------------------
* Triangle: ``v0=(0,0)``, ``v1=(1,0)``, ``v2=(0,1)``.
* Tetrahedron: ``v0=(0,0,0)``, ``v1=(1,0,0)``, ``v2=(0,1,0)``, ``v3=(0,0,1)``.

Basis ordering
--------------
RT0: column ``i`` is associated with the entity *opposite* local vertex ``i``
(edge ``i`` in 2D, face ``i`` in 3D), matching ``mesh.face_edges`` (2D) and
``mesh.tet_faces`` (3D).

RT0 reference basis (unit normal flux through the associated entity)::

    2D:  phi_i(xi) = xi - v_i                 div phi_i = 2
    3D:  phi_i(xi) = 2 (xi - v_i)             div phi_i = 6

RT1: the reference basis is dual to the integral moments

    2D:  int_e (N.n) q ds for q in {1, linear mean-zero}, int_K N.e_a dx
    3D:  int_f (N.n) q dA for q in {1, xi, eta},           int_K N.e_a dx

so column ``2*i + m`` (2D) / ``3*i + m`` (3D) belongs to edge/face ``i`` and
moment ``m``, and the trailing ``dim`` columns are the interior (cell)
moments.  The reference linear edge moment uses the barycentric difference of
the edge's local endpoints; face moments use the barycentric coordinates of
the face's first two local vertices.  A global, mesh-wide orientation is
imposed by :func:`fes.core.dof.hdiv_dof_map`, which returns the (generally
full) local-to-global transformation for RT1.

Push-forward
------------
With ``J[i, k] = dx_k / dxi_i`` (the codebase convention, ``J = dNs_ref @
geo``) the affine Piola transform is::

    N(x) = J^T N_ref(xi) / det(J)             div N = div_ref / det(J)

The signed determinant is used, so the pushed-forward basis keeps the
orientation implied by the element's vertex ordering.  The caller restores a
global, mesh-wide normal orientation with the transform returned by
:func:`fes.core.dof.hdiv_dof_map`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import NamedTuple

import numpy as np

from .quadrature import quadrature_2d, quadrature_3d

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

#: Two-point Gauss rule on ``[0, 1]`` (exact through degree 3), used for the
#: reference edge moments of RT1.
_EDGE_POINTS = 0.5 + 0.5 * np.array([-1.0, 1.0]) / np.sqrt(3.0)
_EDGE_WEIGHTS = np.array([0.5, 0.5])

#: Local edges/faces, in the same order as :mod:`fes.core.dof`.
_LOCAL_EDGES_2D = ((1, 2), (0, 2), (0, 1))
_LOCAL_FACES_3D = ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))


class ShapeHDiv(NamedTuple):
    """Physical H(div) basis values and divergences.

    ``N``   shape ``(nq, ndof, dim)`` — basis values at each quadrature point.
    ``div`` shape ``(nq, ndof)``     — divergence at each quadrature point.
    """

    N: np.ndarray
    div: np.ndarray


def _checked_rt_order(order: int) -> int:
    order = int(order)
    if order not in (1, 2):
        raise ValueError(
            "only RT0 (order 1) and RT1 (order 2) are implemented; "
            f"got order {order}"
        )
    return order


def hdiv_dof_count_2d(order: int) -> int:
    """Number of H(div) DOFs on one triangle: 3 for RT0, 8 for RT1."""
    order = _checked_rt_order(order)
    return 3 if order == 1 else 8


def hdiv_dof_count_3d(order: int) -> int:
    """Number of H(div) DOFs on one tetrahedron: 4 for RT0, 15 for RT1."""
    order = _checked_rt_order(order)
    return 4 if order == 1 else 15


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


def _piola(n_ref: np.ndarray, div_ref, dns_ref: np.ndarray, geo: np.ndarray):
    """Push reference ``(N, div)`` forward to one physical element.

    *div_ref* is either a scalar (RT0) or an ``(nq, ndof)`` array (RT1).
    """
    jac = dns_ref @ geo  # jac[i, k] = dx_k / dxi_i
    det = float(np.linalg.det(jac))
    if det == 0.0:
        raise ValueError("degenerate element: Jacobian is singular")
    # N[q, i, k] = (1/det) sum_m jac[m, k] N_ref[q, i, m]
    n_phys = np.einsum("mk,qim->qik", jac, n_ref) / det
    div_ref = np.asarray(div_ref, dtype=float)
    if div_ref.ndim == 0:
        div_phys = np.full(n_ref.shape[:2], float(div_ref) / det)
    else:
        div_phys = div_ref / det
    return n_phys, div_phys


# ── RT1 reference bases ─────────────────────────────────────────────────────
#
# The reference basis is dual to the local integral moments below.  It is
# obtained once by inverting the moment matrix of a monomial spanning set:
# RT1 = [P1]^dim + x . P~1.  The candidates are the 8 (2D) / 15 (3D)
# monomials of that decomposition, and ``_rt1_reference_inverse_*`` returns
# ``A^{-1}`` with ``A[m, a] = ell_m(candidate_a)``.  The shape values are
# ``N_ref[:, m] = sum_a candidate_a A^{-1}[a, m]``.


def _rt1_candidates_2d(points: np.ndarray):
    """Monomial spanning set of RT1 on the reference triangle.

    Returns ``(values, divergence)`` with shapes ``(nq, 8, 2)`` and
    ``(nq, 8)`` in the order ``[P1]^2`` (six monomials) then ``x.P~1`` (two).
    """
    pts = np.asarray(points, dtype=float)
    x, y = pts[:, 0], pts[:, 1]
    values = np.zeros((pts.shape[0], 8, 2))
    values[:, 0, 0] = 1.0
    values[:, 1, 1] = 1.0
    values[:, 2, 0] = x
    values[:, 3, 1] = x
    values[:, 4, 0] = y
    values[:, 5, 1] = y
    values[:, 6, 0] = x * x
    values[:, 6, 1] = x * y
    values[:, 7, 0] = x * y
    values[:, 7, 1] = y * y
    divergence = np.zeros((pts.shape[0], 8))
    divergence[:, 2] = 1.0
    divergence[:, 5] = 1.0
    divergence[:, 6] = 3.0 * x
    divergence[:, 7] = 3.0 * y
    return values, divergence


def _rt1_candidates_3d(points: np.ndarray):
    """Monomial spanning set of RT1 on the reference tetrahedron.

    Returns ``(values, divergence)`` with shapes ``(nq, 15, 3)`` and
    ``(nq, 15)``: ``[P1]^3`` (twelve monomials) then ``x.P~1`` (three).
    """
    pts = np.asarray(points, dtype=float)
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    values = np.zeros((pts.shape[0], 15, 3))
    divergence = np.zeros((pts.shape[0], 15))
    for column in range(3):
        for monomial, scalar in enumerate((1.0, x, y, z)):
            values[:, 4 * column + monomial, column] = scalar
        # The gradient monomial is x/y/z for the x/y/z basis component, so
        # the divergence of column ``column`` sits at offset ``column + 1``.
        divergence[:, 4 * column + column + 1] = 1.0
    values[:, 12, 0] = x * x
    values[:, 12, 1] = x * y
    values[:, 12, 2] = x * z
    values[:, 13, 0] = x * y
    values[:, 13, 1] = y * y
    values[:, 13, 2] = y * z
    values[:, 14, 0] = x * z
    values[:, 14, 1] = y * z
    values[:, 14, 2] = z * z
    divergence[:, 12] = 4.0 * x
    divergence[:, 13] = 4.0 * y
    divergence[:, 14] = 4.0 * z
    return values, divergence


def _outward_normal(points: np.ndarray, interior: np.ndarray) -> np.ndarray:
    """Unit normal of a reference edge/face, pointing away from *interior*."""
    if points.shape[1] == 2:
        tangent = points[1] - points[0]
        normal = np.array([tangent[1], -tangent[0]])
    else:
        normal = np.cross(points[1] - points[0], points[2] - points[0])
    normal = normal / np.linalg.norm(normal)
    if np.dot(normal, points.mean(axis=0) - interior) < 0.0:
        normal = -normal
    return normal


@lru_cache(maxsize=None)
def _rt1_reference_inverse_2d() -> np.ndarray:
    """Return ``A^{-1}`` for the RT1 reference moments on a triangle."""
    triangle = _VERTICES_2D
    interior = triangle.mean(axis=0)
    params = _EDGE_POINTS[:, None]
    weights = _EDGE_WEIGHTS
    matrix = np.zeros((8, 8))
    for i, (j, k) in enumerate(_LOCAL_EDGES_2D):
        endpoints = triangle[[j, k]]
        normal = _outward_normal(endpoints, interior)
        length = float(np.linalg.norm(endpoints[1] - endpoints[0]))
        points = (1.0 - params) * endpoints[0] + params * endpoints[1]
        values, _ = _rt1_candidates_2d(points)
        lam = np.column_stack([1.0 - points.sum(axis=1), points])
        flux = values @ normal
        matrix[2 * i] = length * (weights @ flux)
        matrix[2 * i + 1] = length * (
            weights @ ((lam[:, j] - lam[:, k])[:, None] * flux)
        )

    points, weights = quadrature_2d(4)
    values, _ = _rt1_candidates_2d(points)
    matrix[6] = np.einsum("q,qa->a", weights, values[:, :, 0])
    matrix[7] = np.einsum("q,qa->a", weights, values[:, :, 1])
    return np.linalg.inv(matrix)


@lru_cache(maxsize=None)
def _rt1_reference_inverse_3d() -> np.ndarray:
    """Return ``A^{-1}`` for the RT1 reference moments on a tetrahedron."""
    tetrahedron = _VERTICES_3D
    interior = tetrahedron.mean(axis=0)
    points, weights = quadrature_2d(4)
    local = np.column_stack([1.0 - points.sum(axis=1), points])
    matrix = np.zeros((15, 15))
    for i, (j, k, ell) in enumerate(_LOCAL_FACES_3D):
        vertices = tetrahedron[[j, k, ell]]
        normal = _outward_normal(vertices, interior)
        area = float(
            np.linalg.norm(np.cross(vertices[1] - vertices[0],
                                    vertices[2] - vertices[0]))
        )
        at = local @ vertices
        values, _ = _rt1_candidates_3d(at)
        flux = values @ normal
        matrix[3 * i] = area * (weights @ flux)
        matrix[3 * i + 1] = area * (weights @ (local[:, 0, None] * flux))
        matrix[3 * i + 2] = area * (weights @ (local[:, 1, None] * flux))

    points, weights = quadrature_3d(4)
    values, _ = _rt1_candidates_3d(points)
    for axis in range(3):
        matrix[12 + axis] = np.einsum("q,qa->a", weights, values[:, :, axis])
    return np.linalg.inv(matrix)


def shape_hdiv_2d(
    order: int,
    points: np.ndarray,
    geo: np.ndarray | None = None,
) -> ShapeHDiv:
    """Evaluate an H(div) basis on a triangle.

    Parameters
    ----------
    order : int
        ``1`` for RT0, ``2`` for RT1.
    points : ndarray, shape (nq, 2)
        Reference coordinates.
    geo : ndarray, shape (3, 2), optional
        Physical triangle vertices.  When omitted the reference triangle is
        used (identity mapping).

    RT1 columns follow ``[edge 0 moment 0, edge 0 moment 1, edge 1 moment 0,
    ...]`` then the two interior moments, i.e. ``[2*edge + moment]``.
    """
    order = _checked_rt_order(order)
    pts = _as_points(points, 2)
    if geo is None:
        geo = _VERTICES_2D
    geo = _as_geo(geo, 2)

    if order == 1:
        n_ref = pts[:, None, :] - _VERTICES_2D[None, :, :]
        div_ref = np.full(n_ref.shape[:2], _DIV_REF_2D)
    else:
        values, divergence = _rt1_candidates_2d(pts)
        inverse = _rt1_reference_inverse_2d()
        n_ref = np.einsum("qak,al->qlk", values, inverse)
        div_ref = divergence @ inverse
    return ShapeHDiv(*_piola(n_ref, div_ref, _DNS_REF_2D, geo))


def shape_hdiv_3d(
    order: int,
    points: np.ndarray,
    geo: np.ndarray | None = None,
) -> ShapeHDiv:
    """Evaluate an H(div) basis on a tetrahedron.

    Parameters
    ----------
    order : int
        ``1`` for RT0, ``2`` for RT1.
    points : ndarray, shape (nq, 3)
        Reference coordinates.
    geo : ndarray, shape (4, 3), optional
        Physical tetrahedron vertices.  When omitted the reference tetrahedron
        is used (identity mapping).

    RT1 columns follow ``[face 0 moment 0, face 0 moment 1, face 0 moment 2,
    face 1 ...]`` then the three interior moments, i.e.
    ``[3*face + moment]``.
    """
    order = _checked_rt_order(order)
    pts = _as_points(points, 3)
    if geo is None:
        geo = _VERTICES_3D
    geo = _as_geo(geo, 3)

    if order == 1:
        n_ref = 2.0 * (pts[:, None, :] - _VERTICES_3D[None, :, :])
        div_ref = np.full(n_ref.shape[:2], _DIV_REF_3D)
    else:
        values, divergence = _rt1_candidates_3d(pts)
        inverse = _rt1_reference_inverse_3d()
        n_ref = np.einsum("qak,al->qlk", values, inverse)
        div_ref = divergence @ inverse
    return ShapeHDiv(*_piola(n_ref, div_ref, _DNS_REF_3D, geo))
