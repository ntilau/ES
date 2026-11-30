"""Tests for the model-order reduction module (:mod:`fes.core.mor`).

These pin the pole-residue fit/evaluate round trip against a known rational
response and the TouchStone import path against the bundled example file.
"""

from __future__ import annotations

import numpy as np
import pytest

from fes.core.mor import (
    ReducedWaveModel,
    evaluate_wave_model,
    reduce_from_touchstone,
    reduce_wave_model,
)

import rfm  # bundled


# ── helpers ───────────────────────────────────────────────────────────────────


def _known_model(n_ports: int, n_poles: int, seed: int = 0):
    """Build a known stable pole-residue model and a frequency grid.

    Each port pair gets its own set of ``n_poles`` stable poles (negative real
    part), matching the per-entry fit performed by :func:`reduce_wave_model`.
    """
    rng = np.random.default_rng(seed)
    base_poles = np.array(
        [
            -1e8 + 1j * 5e8,
            -1e8 - 1j * 5e8,
            -2e8 + 1j * 1.2e9,
            -2e8 - 1j * 1.2e9,
            -3e8 + 1j * 2.0e9,
            -3e8 - 1j * 2.0e9,
        ],
        dtype=complex,
    )
    poles = np.zeros((n_ports, n_ports, n_poles), dtype=complex)
    for i in range(n_ports):
        for j in range(n_ports):
            # Shift each entry's poles slightly so they differ per pair.
            offset = (i - j) * 5e6
            poles[i, j] = base_poles[:n_poles] + offset
    residues = (
        rng.standard_normal((n_ports, n_ports, n_poles))
        + 1j * rng.standard_normal((n_ports, n_ports, n_poles))
    ) * 1e-3
    d_term = (
        rng.standard_normal((n_ports, n_ports))
        + 1j * rng.standard_normal((n_ports, n_ports))
    ) * 0.1
    freqs = np.linspace(1e8, 3e9, 41)
    return poles, residues, d_term, freqs


def _sample_model(poles, residues, d_term, freqs):
    """Evaluate the known model on *freqs* via H = sum(r/(jf - p)) + d."""
    jw = 1j * freqs
    n_ports = poles.shape[0]
    n_poles = poles.shape[2]
    S = np.zeros((freqs.size, n_ports, n_ports), dtype=complex)
    for i in range(n_ports):
        for j in range(n_ports):
            h = np.zeros_like(jw, dtype=complex)
            for k in range(n_poles):
                h += residues[i, j, k] / (jw - poles[i, j, k])
            S[:, i, j] = h + d_term[i, j]
    return S


# ── fit/evaluate round trip ─────────────────────────────────────────────────


def test_reduce_recovers_known_model():
    n_ports, n_poles = 2, 3
    poles, residues, d_term, freqs = _known_model(n_ports, n_poles)
    S = _sample_model(poles, residues, d_term, freqs)

    model = reduce_wave_model(freqs, S, max_poles=n_poles)
    assert isinstance(model, ReducedWaveModel)
    assert model.n_ports == n_ports
    assert model.n_poles == n_poles
    assert model.freqs.shape == (freqs.size,)

    S_fit = model.evaluate(freqs)
    np.testing.assert_allclose(S_fit, S, rtol=1e-6, atol=1e-9)


def test_reduce_uses_fewer_poles_than_samples():
    """A 41-sample response is fit with at most 20 poles (Nf // 2)."""
    n_ports, n_poles = 2, 3
    poles, residues, d_term, freqs = _known_model(n_ports, n_poles)
    S = _sample_model(poles, residues, d_term, freqs)

    model = reduce_wave_model(freqs, S, max_poles=20)
    assert model.n_poles <= freqs.size // 2


def test_evaluate_at_new_frequencies_matches_direct():
    """The ROM extrapolates to frequencies not in the training grid."""
    n_ports, n_poles = 2, 3
    poles, residues, d_term, freqs = _known_model(n_ports, n_poles)
    S = _sample_model(poles, residues, d_term, freqs)

    model = reduce_wave_model(freqs, S, max_poles=n_poles)
    new_freqs = np.linspace(5e8, 2.5e9, 17)
    S_new = model.evaluate(new_freqs)
    S_expected = _sample_model(poles, residues, d_term, new_freqs)
    np.testing.assert_allclose(S_new, S_expected, rtol=1e-5, atol=1e-8)
    assert S_new.shape == (new_freqs.size, n_ports, n_ports)


def test_single_frequency_input():
    """A 2D (n_ports, n_ports) S array is treated as one frequency sample."""
    n_ports, n_poles = 2, 2
    poles, residues, d_term, freqs = _known_model(n_ports, n_poles)
    S = _sample_model(poles, residues, d_term, freqs)

    model = reduce_wave_model(freqs[0:2], S[0:2], max_poles=n_poles)
    assert model.n_ports == n_ports
    assert model.freqs.shape == (2,)


def test_mismatched_shapes_raise():
    with pytest.raises(ValueError, match="S must have shape"):
        reduce_wave_model(np.linspace(1e8, 2e9, 5), np.zeros((5, 2, 3)))
    with pytest.raises(ValueError, match="freqs and S must agree"):
        reduce_wave_model(np.linspace(1e8, 2e9, 4), np.zeros((5, 2, 2)))
    with pytest.raises(ValueError, match="n_ports does not match"):
        reduce_wave_model(np.linspace(1e8, 2e9, 5), np.zeros((5, 2, 2)), n_ports=3)
    with pytest.raises(ValueError, match="Not enough frequency samples"):
        reduce_wave_model(np.array([1e9]), np.zeros((1, 2, 2)))


# ── TouchStone import path ──────────────────────────────────────────────────


def test_reduce_from_touchstone_reproduces_samples():
    path = rfm.__file__
    from pathlib import Path

    snp = Path(path).with_name("data") / "example_model.s2p"
    model = reduce_from_touchstone(snp, max_poles=50)
    assert model.n_ports == 2
    assert 1 <= model.n_poles <= 50

    S_fit = model.evaluate(model.freqs)
    dum = rfm.read_touchstone(snp)
    # rfm returns S as (n_ports, n_ports, Nf); compare on (Nf, n_ports, n_ports)
    S_ref = np.asarray(dum.S, dtype=complex).transpose(2, 0, 1)
    np.testing.assert_allclose(S_fit, S_ref, rtol=2e-2, atol=1e-2)


def test_model_properties():
    n_ports, n_poles = 2, 3
    poles, residues, d_term, freqs = _known_model(n_ports, n_poles)
    S = _sample_model(poles, residues, d_term, freqs)
    model = reduce_wave_model(freqs, S, max_poles=n_poles)
    assert model.n_poles == n_poles
    assert model.poles.shape == (n_ports, n_ports, n_poles)
    assert model.residues.shape == (n_ports, n_ports, n_poles)
    assert model.d_term.shape == (n_ports, n_ports)
