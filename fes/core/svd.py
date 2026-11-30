"""Singular value decomposition utilities.

Port of the EPCOS ``SVD`` solver class and the ``TestSVD`` test program.
Wraps :func:`numpy.linalg.svd` with the EPCOS-style calling convention::

    U, s, Vh = calc_svd(A)          # A is overwritten with U
    A_recon = replace_svd(U, s, Vh)  # A = U @ diag(s) @ V^H

The singular values live in the same units as the input matrix.
"""

from __future__ import annotations

import numpy as np

__all__ = [
    "sing_val_dim",
    "calc_svd",
    "replace_svd",
]


def sing_val_dim(n_rows: int, n_cols: int) -> int:
    """Dimension of the singular-value vector: ``min(n_rows, n_cols)``."""
    return min(int(n_rows), int(n_cols))


def calc_svd(A: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute the SVD of ``A``.

    Parameters
    ----------
    A : (M, N) array_like
        Input matrix.  On return, ``A`` is overwritten with ``U`` (matching
        the EPCOS ``SVD::calcSVD`` behaviour).

    Returns
    -------
    U : (M, K) ndarray
        Left singular vectors.
    s : (K,) ndarray
        Singular values, ``K = min(M, N)``.
    Vh : (K, N) ndarray
        Right singular vectors (conjugate-transposed).
    """
    A = np.asarray(A, dtype=float)
    U, s, Vh = np.linalg.svd(A, full_matrices=False)
    A[:] = U  # overwrite in place, matching EPCOS behaviour
    return U, s, Vh


def replace_svd(
    U: np.ndarray,
    s: np.ndarray,
    Vh: np.ndarray,
    A: np.ndarray | None = None,
) -> np.ndarray:
    """Reconstruct ``A = U @ diag(s) @ V^H`` from SVD factors.

    Parameters
    ----------
    U : (M, K) ndarray
        Left singular vectors.
    s : (K,) ndarray
        Singular values.
    Vh : (K, N) ndarray
        Right singular vectors (conjugate-transposed).
    A : (M, N) ndarray, optional
        If provided, the reconstruction is written into ``A`` in place.

    Returns
    -------
    A_recon : (M, N) ndarray
        The reconstructed matrix ``U @ diag(s) @ V^H``.
    """
    recon = U @ np.diag(s) @ Vh
    if A is not None:
        A[:] = recon
    return recon
