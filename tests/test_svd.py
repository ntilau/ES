"""Tests for the SVD module (:mod:`fes.core.svd`).

Reproduce the behaviour of the EPCOS ``TestSVD`` program: build a diagonal
matrix, compute its SVD, reconstruct it, and verify round-trip accuracy.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.svd import calc_svd, replace_svd, sing_val_dim


def test_sing_val_dim():
    assert sing_val_dim(5, 3) == 3
    assert sing_val_dim(3, 5) == 3
    assert sing_val_dim(4, 4) == 4


def test_svd_round_trip_diagonal():
    """Reproduce TestSVD: diagonal matrix 1, 2, 3, ... -> SVD -> reconstruct."""
    n = 6
    A = np.zeros((n, n))
    for i in range(n):
        A[i, i] = i + 1

    U, s, Vh = calc_svd(A.copy())
    # numpy returns singular values in descending order
    np.testing.assert_allclose(s, np.arange(n, 0, -1), rtol=1e-12)

    A_recon = replace_svd(U, s, Vh)
    np.testing.assert_allclose(A_recon, A, rtol=1e-12, atol=1e-12)


def test_svd_rectangular():
    m, n = 8, 5
    rng = np.random.default_rng(0)
    A = rng.standard_normal((m, n))

    U, s, Vh = calc_svd(A.copy())
    assert s.shape == (sing_val_dim(m, n),)
    assert U.shape == (m, sing_val_dim(m, n))
    assert Vh.shape == (sing_val_dim(m, n), n)

    A_recon = replace_svd(U, s, Vh)
    np.testing.assert_allclose(A_recon, A, rtol=1e-10, atol=1e-10)


def test_replace_svd_in_place():
    m, n = 4, 4
    rng = np.random.default_rng(1)
    A = rng.standard_normal((m, n))

    U, s, Vh = calc_svd(A.copy())
    A_out = np.zeros((m, n))
    replace_svd(U, s, Vh, A_out)
    np.testing.assert_allclose(A_out, A, rtol=1e-10, atol=1e-10)


def test_calc_svd_overwrites_input_with_u():
    """EPCOS behaviour: calcSVD overwrites the input matrix with U."""
    n = 4
    rng = np.random.default_rng(2)
    A = rng.standard_normal((n, n))
    A_copy = A.copy()

    U, s, Vh = calc_svd(A)
    np.testing.assert_allclose(A, U, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(U @ np.diag(s) @ Vh, A_copy, rtol=1e-10, atol=1e-10)
