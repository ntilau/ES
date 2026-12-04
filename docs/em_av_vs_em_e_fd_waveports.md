# em_av_fd vs em_e_fd — waveport comparison

This note compares how the two 3D H(curl) formulations handle WavePort /
LumpedPort / TerminalPort boundaries:

* **`em_e_fd`** (phase 6) — curl-curl H(curl) formulation, unknowns = vector edge DOFs only (`A`). Assembler: `fes/core/assemblers/em_e_fd.py`, driver `run_em_e_fd`.
* **`em_av_fd`** (phase 12) — A-V mixed H(curl) × H(grad) formulation, unknowns = [V, A] = scalar nodal DOFs + vector edge DOFs. Assembler: `fes/core/assemblers/em_av_fd.py`, driver `run_em_av_fd`.

Both are registered in `fes.drivers.install()` and reachable via `fes run <model> +formula em_e_fd` / `+formula em_av_fd`. Each has its own test file: `tests/test_em_e_fd.py`, `tests/test_em_av_fd.py`.

---

## 1. Unknowns and DoF layout

| | `em_e_fd` | `em_av_fd` |
|---|---|---|
| Unknowns | `A` only (H(curl) edge DOFs) | `[V, A]`: `V` scalar H(grad) nodal DOFs, then `A` vector H(curl) edge DOFs |
| Global DoF count | `dofnum = vector_dof_count(mesh, order)` | `dofnum = dofnum_s + dofnum_v` |
| DoF layout | single vector block | `[scalar_dofs, dofnum_s + vector_dofs]` |
| Bulk matrix | `S + k0*Z - kk*T` on vector DOFs | `S_on_A - kk * P^T * T * P` on combined `[V, A]` DoFs |
| Projector | none | `P = [G, D]`: discrete gradient `G` (nodal→edge) + diagonal `D` (`-1` on PEC-marked edges, `k0` elsewhere) |

The two share the same per-tet kernels `S` and `T` from `element_matrices_3d` (`fes/core/element_matrix.py`), so the underlying stiffness and mass are identical; `em_av_fd` wraps them in the AV projector to gauge-fix the curl-curl nullspace.

---

## 2. Port eigenproblem (per WavePort / LumpedPort boundary)

Both assemblers build the *same* face operators — `St`, `Tt`, `Tt2`, `Sz`, `Tz`, `G` — from `element_matrices_face` on each port face, then assemble the port pencil:

```
tmpA[:numt, :numt] = St - kk*Tt          (vector/tangential block)
tmpB[:numt, :numt] = Tt2
if numz > 0:   # scalar (face-interior/nodal) DoFs present
    tmpB[numt:, numt:] = Sz - kk*Tz
    tmpB[:numt, numt:] = G
    tmpB[numt:, :numt] = G.T
```

where `numt` = port vector DoFs and `numz` = port scalar DoFs. They diverge in how that pencil is solved:

### em_e_fd — reduced pencil + ARPACK or dense

`_port_modes` (em_e_fd.py:372) eliminates the scalar DoFs through the Zhu-Cangellaris Schur complement (`_port_reduced_pencil`) and then solves:

* default `solver="auto"` → shift-invert ARPACK on `S/shift - T`, shift `-kk*maxepsr*maxmur`
* `solver="dense"` → full dense generalized eigensolve (`scipy.linalg.eig`), bit-comparable with the reference C++ binary

Modes are post-processed by `postprocess_modes` (port_pencil.py): propagation constant, `kc`, cutoff, ordered **TE10-first**. `mode_lambda = kc^2 - kk` (the pencil eigenvalue) is stored separately. **`mode_beta` now uses the gamma convention** (`gamma = alpha + j*beta_phys`): propagating modes have purely imaginary `mode_beta` (e.g. `0 + 158.33j` for TE10 at 10 GHz on WR90), evanescent modes have purely real `mode_beta` (e.g. `175.51 + 0j`). This matches `em_av_fd` and the reference C++ `Eigen.cpp` `ModeBeta = sqrt(lambda)`.

### em_av_fd — dense generalized eig, no Schur complement

`_port_modes_av` (em_av_fd.py:522) solves the full pencil directly with `_port_eigenpairs` (dense `scipy.linalg.eig`), no Schur-complement elimination. Shift is `-kk*maxepsr*maxmur`.

**ARPACK support** (`solver="arpack"` / `"auto"`): a shift-invert ARPACK path (`_port_eigenpairs_arpack`) factorises `tmpA/shift - tmpB` once with SuperLU and asks ARPACK for the Ritz values nearest `shift`. There is **no dense fallback**: if ARPACK does not converge or yields too few modes with a vector part, a `RuntimeError` is raised. Verified: ARPACK matches dense to ~1e-12 on the WR90 waveguide (dense results were used only for the earlier verification). Modes are ordered **TE10-first** (ascending cutoff wavenumber `kc = sqrt(kk + lambda)`, matching `em_e_fd`), and normalized via the `tmpB` Gram matrix:

```
gram = vectors.T @ tmpB @ vectors
scale = inv(sqrt(gram))
mode_vec = vectors[:numt, :] @ scale
```

The scalar DoFs on the port face are **not** eliminated; they remain regular global DoFs in `em_av_fd`.

| | `em_e_fd` | `em_av_fd` |
|---|---|---|
| Pencil solver | Schur-complement reduction → ARPACK only | ARPACK only on the full pencil; no dense fallback |
| Shift | `-kk*maxepsr*maxmur` | same |
| Static-mode filter | removes eigenpairs with no vector part | `_GAMMA_TOL = 1e-9` on beta real/imag parts |
| Mode ordering | TE10-first | TE10-first |
| Normalization | `postprocess_modes` | `tmpB`-Gram normalization |
| **`mode_beta` convention** | **gamma: `alpha + j*beta_phys` (propagating = imaginary)** | **gamma: `alpha + j*beta_phys` (propagating = imaginary)** |
| Scalar DoFs on port | eliminated via Schur complement | remain global DoFs |

---

## 3. TFE modal reduction (port DoFs → modal DoFs)

Both assemblers replace the port's vector DoFs with `num_modes` modal DoFs and leave the complement (nonwave DoFs) untouched. The reduction machinery (`meig`, `macoeff`, `b_exc`, `attred`, `atired`, `top_left`) is structurally identical, but two details differ:

### meig weight

* **`em_e_fd`**: `sqrt_beta = sqrt(j*k0*Z/power / reference_mode_beta(mode_lambda[m]))` — uses `mode_lambda = kc^2 - kk` (the pencil eigenvalue), **not** the physical `beta`. This matches the reference C++ (`AssLin.cpp` uses `ModeBeta = sqrt(lambda)` from Eigen.cpp).
* **`em_av_fd`**: `sqrt_beta = sqrt(j*k0*impedance*power / mode_beta[m])` — uses the physical propagation constant `mode_beta`.

### macoeff / b_exc

Identical in both:

```
macoeff[idx, idx] = j*k0*impedance*power
b_exc[idx, idx]   = j*2*k0*impedance*power
```

where `impedance = Z0` for WavePort, `bc.impedance` (default 50) for LumpedPort/TerminalPort.

### Port scalar DoFs

* `em_e_fd`: port vector DoFs are cleared from `doftoLeave`; scalar DoFs were already eliminated in the port pencil (they don't exist as separate unknowns — the formulation has only vector DoFs anyway).
* `em_av_fd`: port **vector** (A) DoFs are cleared from `doftoLeave` and replaced by modal DoFs; port **scalar** (V) DoFs remain regular global DoFs.

---

## 4. Reduced system and S-parameters

Both build the reduced system of size `wave_ports_num + n_nonwave`, solve with SuperLU on `_full_symmetric(reduced)`, and compute:

```
Sp = solution[:wpn, :]
S  = (Sp - I) * sqrt(power)
```

so `S` is the scattering matrix in both cases. The solution is expanded back to global DoFs via `_extract_solution_full`, rebuilding free port DoFs from modal amplitudes with the `sqrt(j*k0*Z/beta)` weight (em_e_fd uses `reference_mode_beta(mode_lambda)`; em_av_fd uses `mode_beta` directly).

| | `em_e_fd` | `em_av_fd` |
|---|---|---|
| Reduced system size | `wave_ports_num + n_nonwave` (vector only) | same, but `n_nonwave` includes scalar V DoFs |
| Solver | SuperLU on `_full_symmetric(reduced)` | same |
| `S` output | `(Sp - I)*sqrt(power)` | same |
| Port fields rebuilt from | modal amplitudes × `sqrt(j*k0*Z/ref_mode_beta)` | modal amplitudes × `sqrt(j*k0*Z/mode_beta)` |

---

## 5. Boundary types supported

| Boundary | `em_e_fd` | `em_av_fd` |
|---|---|---|
| PerfectE | ✓ (Dirichlet on vector + scalar DOFs) | ✓ (Dirichlet on V + A; edges marked D=-1) |
| PerfectH | ✓ | ✓ (treated like Radiation) |
| Radiation | ✓ (first-order ABC `i*k0*Tt*sqrt(epsr/mur)`) | ✓ (same) |
| WavePort | ✓ | ✓ |
| TerminalPort | ✓ | ✗ |
| LumpedPort | ✓ | ✓ |
| ConstE | ✗ | ✓ |
| ConstH | ✗ | ✓ |

`em_e_fd` rejects unknown boundary types with `ValueError("Wrong boundary type: ...")`; `em_av_fd` silently ignores types it doesn't handle (e.g. TerminalPort, ConstE/ConstH are simply not in its accepted set).

---

## 6. Incident-wave branch

Both run the incident-plane-wave branch **only when the model has no waveports**:

* `em_e_fd`: `_incident_solve` builds `B` from `Radiation` faces (`i*k0` × tangential incident field), zeroes Dirichlet rows/columns, diagonal = 1, solves full `dofnum` system.
* `em_av_fd`: `_incident_solve` builds `B` from `Radiation` faces plus ConstH Neumann loads on A DoFs, same full-system solve.

With neither waveports nor an incident wave, both raise `NullRightHandSideError("Null Right Hand Side")`.

---

## 7. Summary: which to use for waveport work

* Use **`em_e_fd`** when you want the reference C++ behavior: port modes computed via the Schur-complement-reduced pencil with ARPACK (or dense for bit-comparability), TE10-first ordering, and the `mode_lambda = kc^2 - kk` weighting in the TFE reduction. `mode_beta` uses the gamma convention (propagating = imaginary). This is the verified, working formulation (the full test suite passes, including C++ matrix-market comparison).
* Use **`em_av_fd`** when you need the mixed A-V system (e.g. models with ConstE/ConstH excitation, or when the scalar potential matters). Its port path uses shift-invert ARPACK only (~1e-12 agreement with `em_e_fd` verified on WR90), orders modes **TE10-first** (same as `em_e_fd`), keeps scalar port DoFs as global unknowns, and uses the same gamma convention for `mode_beta`.

Both produce an `S` matrix via the same `(Sp - I)*sqrt(power)` definition, so S-parameter extraction is consistent across them.

---

## Files referenced

* `fes/core/assemblers/em_e_fd.py` — `assemble_em_e_fd`, `_port_modes`, `_reduce_and_solve`, `_extract_solution_full`, `FDSystem`, `FDPort`
* `fes/core/assemblers/em_av_fd.py` — `assemble_em_av_fd`, `_port_modes_av`, `_reduce_and_solve`, `_extract_solution_full`, `AVSystem`, `AVPort`
* `fes/core/assemblers/port_pencil.py` — `_port_reduced_pencil`, `solve_reduced_pencil`, `postprocess_modes`, `reference_mode_beta` (used by `em_e_fd` only)
* `fes/core/element_matrix.py` — `element_matrices_3d`, `element_matrices_face` (shared S/T kernels and face operators)
* `fes/drivers.py` — `run_em_e_fd` (~537), `run_em_av_fd` (~453), `install()` registers both
* `tests/test_em_e_fd.py`, `tests/test_em_av_fd.py` — per-formulation test suites