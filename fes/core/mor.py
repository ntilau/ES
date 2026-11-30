"""Model-order reduction for multiport wave (S-parameter) responses.

``EM_WaveModelReduction`` / ``EM_WaveModelEvaluator``: a projection-based ROM
built from frequency-sampled S-parameters (e.g. the output of an ``em_e_fd``
sweep or a TouchStone file).  Each S-parameter entry is fitted independently
with the bundled :mod:`rfm` Vector Fitting algorithm to a pole-residue model

    S_ij(f) = d_term_ij + sum_k residue_ij,k / (j*2*pi*f - pole_ij,k)

so the reduced model needs only ``n_poles`` complex poles per port pair
instead of every training frequency sample.  The resulting
:class:`ReducedWaveModel` is evaluated at arbitrary frequencies with
:func:`evaluate_wave_model` (or :meth:`ReducedWaveModel.evaluate`) without
re-running the full-wave solver.

The poles live in the same frequency units as the training samples (Hz when
the samples are in Hz) and the model uses ``s = j*f``, matching
:func:`rfm.vector_fit` and :func:`rfm.rfm_response`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

import rfm

__all__ = [
    "ReducedWaveModel",
    "reduce_wave_model",
    "evaluate_wave_model",
    "reduce_from_touchstone",
]


@dataclass
class ReducedWaveModel:
    """Pole-residue macromodel of a multiport S-parameter response.

    ``poles`` and ``residues`` have one entry per port pair and one column per
    retained pole, so evaluating the model at ``N`` new frequencies costs
    ``O(N * n_ports^2 * n_poles)`` instead of re-solving the full-wave system.
    """

    n_ports: int
    freqs: np.ndarray          # (Nf,) training frequencies, Hz
    poles: np.ndarray          # (n_ports, n_ports, n_poles) complex, Hz units
    residues: np.ndarray       # (n_ports, n_ports, n_poles) complex
    d_term: np.ndarray         # (n_ports, n_ports) complex

    @property
    def n_poles(self) -> int:
        return int(self.poles.shape[2])

    def evaluate(self, freqs: np.ndarray) -> np.ndarray:
        """Evaluate the reduced model at *freqs* (Hz).

        Returns an ``(Nf_new, n_ports, n_ports)`` complex S-parameter array.
        """
        return evaluate_wave_model(self, freqs)


def reduce_wave_model(
    freqs: np.ndarray,
    S: np.ndarray,
    n_ports: Optional[int] = None,
    *,
    max_poles: int = 20,
    max_iter: int = 100,
    conv_tol: float = 1e-8,
    relax: float = 0.5,
    enforce_stability: bool = True,
) -> ReducedWaveModel:
    """Fit a pole-residue macromodel to frequency-sampled S-parameters.

    Parameters
    ----------
    freqs : (Nf,) array_like
        Training frequencies (must be positive and increasing).  Units are
        arbitrary but consistent with the returned poles (Hz when the samples
        are in Hz).
    S : (Nf, n_ports, n_ports) or (n_ports, n_ports) array_like
        Complex S-parameter samples.  A 2D array is treated as a single
        frequency sample.
    n_ports : int, optional
        Number of ports.  Inferred from *S* when omitted.
    max_poles : int
        Maximum poles per port-pair fit.  The actual count is capped at
        ``Nf // 2`` so the linear problem stays determined.
    max_iter, conv_tol, relax, enforce_stability
        Passed through to :func:`rfm.vector_fit`.

    Returns
    -------
    ReducedWaveModel
        The fitted macromodel.
    """
    freqs = np.asarray(freqs, dtype=float).ravel()
    S = np.asarray(S, dtype=complex)
    if S.ndim == 2:
        S = S[None, :, :]
    if S.ndim != 3 or S.shape[1] != S.shape[2]:
        raise ValueError("S must have shape (Nf, n_ports, n_ports)")
    if freqs.size != S.shape[0]:
        raise ValueError("freqs and S must agree on the number of samples")
    if n_ports is None:
        n_ports = int(S.shape[1])
    elif int(n_ports) != S.shape[1]:
        raise ValueError("n_ports does not match S")

    n_poles = min(int(max_poles), freqs.size // 2)
    if n_poles < 1:
        raise ValueError("Not enough frequency samples for a rational fit")

    poles = np.zeros((n_ports, n_ports, n_poles), dtype=complex)
    residues = np.zeros((n_ports, n_ports, n_poles), dtype=complex)
    d_term = np.zeros((n_ports, n_ports), dtype=complex)
    for i in range(n_ports):
        for j in range(n_ports):
            p, r, d = rfm.vector_fit(
                freqs,
                S[:, i, j],
                max_poles=n_poles,
                max_iter=max_iter,
                conv_tol=conv_tol,
                relax=relax,
                enforce_stability=enforce_stability,
            )
            if p.size != n_poles:
                raise ValueError(
                    f"inconsistent pole count for entry ({i},{j}): "
                    f"{p.size} != {n_poles}"
                )
            poles[i, j] = p
            residues[i, j] = r
            d_term[i, j] = d

    return ReducedWaveModel(
        n_ports=int(n_ports),
        freqs=freqs,
        poles=poles,
        residues=residues,
        d_term=d_term,
    )


def evaluate_wave_model(model: ReducedWaveModel, freqs: np.ndarray) -> np.ndarray:
    """Evaluate *model* at *freqs* (Hz).

    Returns an ``(Nf_new, n_ports, n_ports)`` complex S-parameter array computed
    as ``S_ij(f) = d_term_ij + sum_k residue_ij,k / (j*f - pole_ij,k)``.
    """
    freqs = np.asarray(freqs, dtype=float).ravel()
    n_ports = model.n_ports
    n_poles = model.n_poles
    S = np.zeros((freqs.size, n_ports, n_ports), dtype=complex)
    jw = 1j * freqs
    for i in range(n_ports):
        for j in range(n_ports):
            h = np.zeros_like(jw, dtype=complex)
            for p, r in zip(
                np.asarray(model.poles[i, j]).ravel(),
                np.asarray(model.residues[i, j]).ravel(),
            ):
                h += r / (jw - p)
            h += model.d_term[i, j]
            S[:, i, j] = h
    return S


def reduce_from_touchstone(
    path: str,
    *,
    max_poles: int = 20,
    max_iter: int = 100,
    conv_tol: float = 1e-8,
    relax: float = 0.5,
    enforce_stability: bool = True,
) -> ReducedWaveModel:
    """Fit a macromodel directly from a TouchStone ``.sNp`` file.

    Reads the frequency samples and S-parameters with :func:`rfm.read_touchstone`
    and fits :func:`reduce_wave_model` on them.
    """
    dum = rfm.read_touchstone(path)
    # rfm returns S as (n_ports, n_ports, Nf); reduce_wave_model wants (Nf, n_ports, n_ports)
    S = np.asarray(dum.S, dtype=complex).transpose(2, 0, 1)
    return reduce_wave_model(
        dum.f,
        S,
        dum.Nports,
        max_poles=max_poles,
        max_iter=max_iter,
        conv_tol=conv_tol,
        relax=relax,
        enforce_stability=enforce_stability,
    )
