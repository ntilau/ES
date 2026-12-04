# Port Status — ElectroSoft (Python `fes` package)

## Status summary

**Branch:** `main`
**Test suite:** 570 passed, 0 failed
**Ruff:** clean on all files

## Completed phases

| Phase | Feature | Files | Tests | Commit |
|-------|---------|-------|-------|--------|
| A | 3D electrostatics (`em_e_qs`) | `fes/core/assemblers/em_e_qs.py`, `fes/drivers.py` | 14 | `6e1b1fc` |
| B | 3D domain eigenmodes (`em_e_fd_eig`) | `fes/core/assemblers/em_e_fd_eig.py`, `fes/drivers.py` | 15 | `1be4c66` |
| C | Model-order reduction (`fes/core/mor.py`) | `fes/core/mor.py` | 7 | `2fc6c2c` |
| D | CST `.tet` mesh reader (`io_cst`) | `fes/mesh/io_cst.py`, `tests/test_io_cst.py` | 8 | `850fc13` |
| D | HFSS `.hfss` mesh reader (`io_hfss`) | `fes/mesh/io_hfss.py`, `tests/test_io_hfss.py` | 7 | `6914ff6` |
| E | TestSVD utility (`fes/core/svd.py`) | `fes/core/svd.py` | 5 | `8e7d065` |
| E | mesher (fes/mesh/mesher.py) | `fes/mesh/mesher.py` | 13 | `e8d4052` |

The table above is a subset of the full port: the core formulations
(`em_ez_fd`, `em_e_fd`, `em_e_fd_eig`, `em_e_tl_eig`, `em_e_fd_dd`, `em_e_fd_nl`,
`em_e_qs`, `em_av_fd`) and the `.poly`/CST/HFSS mesh readers are also complete and
registered in `fes/drivers.py`.

## Backlog — planned features

### 1. H(div)-conforming function space (RT0 done)

**Goal:** add Raviart–Thomas H(div) elements alongside the existing H(curl) (Nedelec) and
H(grad) (Lagrange) kernels, so flux-conservative and mixed formulations can be assembled.

**Status:** the lowest-order space (RT0) is implemented and covered by 18 tests in
`tests/test_hdiv.py`. `fes/core/shape_hdiv.py` evaluates the reference basis and its
affine Piola push-forward on triangles and tetrahedra; `fes/core/dof.py` adds
`hdiv_dof_count` and `hdiv_dof_map`, which returns `HDivDOF(ids, signs)` with the
per-entity orientation that gives adjacent elements one shared normal-flux DOF; and
`fes/core/element_matrix.py` adds `mass_hdiv` (`∫ N_i·N_j`) and `div_hdiv`
(`∫ (∇·N_i) q_j`). Remaining: RT1, the mixed assembler, and driver registration.

**Implementation steps:**

- **Shape functions** — add RT basis evaluation to the reference kernels:
  - 3D tets: RT0 (4 face-normal DOFs) and RT1 in a new `fes/core/shape_hdiv.py`
    (mirroring the layout of `shape3d.py`); 2D triangles: RT0 (3 edge-normal DOFs)
    alongside `shape.py`. Include the Jacobian/Piola push-forward from the reference
    element.
  - Reuse `quadrature.py` and `quadrature_tables3d.py` unchanged for the integration
    points.
- **DoF numbering** — extend `fes/core/dof.py` with `hdiv_dof_count(mesh, order)` and
  face/edge-based DOF maps. Track per-face orientation signs so a shared face gets one
  global DOF with a consistent normal direction (analogous to the existing edge-orientation
  logic for H(curl)).
- **Element matrices** — extend `fes/core/element_matrix.py` with `mass_hdiv`
  (∫ N_i·N_j), `div_hdiv` (∫ (∇·N_i) q_j) for mixed H(div)×H(grad), and the H(div)×H(div)
  mass used by the mixed mass term.
- **Assembler + registration** — add `fes/core/assemblers/em_h_fd.py` (or a generic
  `hdiv.py` first) demonstrating a mixed H(div)×H(grad) system; register a phase in
  `fes/api.py` `FORMULATION_PHASE` and a driver in `fes/drivers.py` once the kernel is
  validated. Until then expose the kernels as utilities.
- **Tests** — (a) single-tet unit tests: the RT basis divergence is constant, the mass
  matrix is symmetric positive-definite, and the basis is consistent; (b) a 2D patch test
  on a small triangle mesh; (c) a small mixed problem checked against an analytic
  solution.

**Effort:** hard — new function space, orientation bookkeeping, and a driver.

### 2. Multigrid preconditioner

**Goal:** replace/augment the direct SuperLU solve for large systems with a
multigrid-preconditioned iterative solve, to close the factor+solve gap documented in
`docs/performance_python_vs_cpp.md` (≈97× slower than the compiled reference at p=4,
35% of runtime).

**Implementation steps:**

- **Hierarchy** — build a geometric mesh hierarchy (coarse→fine) by uniform refinement of
  the TetGen/Triangle output, storing node→node, edge→edge, and face→face prolongation
  maps per level. If a mesh hierarchy proves impractical, fall back to an algebraic
  multigrid path behind the same interface.
- **Transfer operators** — assemble prolongation `P` and restriction `R = Pᵀ` for the
  H(curl) edge space, reusing the edge DOF maps in `fes/core/dof.py`.
- **Smoother + V-cycle** — implement damped-Jacobi/Gauss-Seidel smoothing and a V-cycle in
  a new `fes/core/multigrid.py`, with a direct solve on the coarsest level.
- **Solve integration** — in the reduced-system solve path (`fes/core/assemblers/*` and/or
  `fes/drivers.py`), select GMRES/CG with the multigrid preconditioner above a size
  threshold, keeping SuperLU as the default for small systems and as a fallback.
- **Tests** — (a) an MG-preconditioned solve reproduces the direct solution on WR90 at
  p=1..3 within tolerance; (b) iteration count stays bounded as DOF grow; (c) a timing
  comparison recorded in `docs/performance_python_vs_cpp.md`.

**Effort:** hard — transfer operators, smoothing, and solver wiring.

### 3. Lower-priority backlog

| Feature | Target area in `fes/` | Effort |
|---|---|---|
| `em_et_fd` — in-plane (transverse) E, 2D vector edge-element solver | new 2D assembler + port BCs | Medium |
| 2D eigenmode solver with multilevel mode projection (extends the single-level `em_e_tl_eig`) | `fes/core/assemblers/em_e_tl_eig.py` + projection operators | Medium–Hard |
| 3D→2D extraction — `mesh2d_from_mesh3d(mesh3d, label)` builds and returns a new `Mesh2D` from the 3D faces carrying the given `label` (isolate the labelled face group and emit its 2D mesh) | `fes/mesh/` (new extraction routine) | Medium |
| ANSYS `.ansys` mesh reader — **blocked**: no sample files to validate against | `fes/mesh/` | Medium |
| Modified electrostatic solver (two-pass run with a tensor-material property handler) | `fes/core/assemblers/em_e_qs.py` variant | Low |

The 2D wave solvers are split by polarization: `em_ez_fd` covers the out-of-plane
(E_z) case, while `em_et_fd` (in-plane) is the backlog item above. 2D electrostatics is
already handled by `em_e_qs` (nodal P1 triangles) and 2D Delaunay meshing is already
handled by the Triangle backend, so those are not backlog items.

## Skipped (per user decision)

The following utilities are **skipped** — they depend on infrastructure not available in
the Python package or are Windows/GUI-specific, and cannot be ported as standalone Python
modules:

- MeshDistorter
- DX_Converter
- mn_insertion
- ResolutionKoeff
- MaterialPropertyEstimator
- MeshGen
- MeshVersionConverter
- OrthoProj
- FarFieldVisualisationTest
- LineToolTest
- MfcGL

## New: pCELL import

**Done** — pCELL project imported as `data/pCELL/`:
- `stacked_transformer.py` — KLayout PCell / standalone generator (RapidPassives stacked-transformer port)
- `stacked_transformer.json` — parameters, layers, port definitions, polygon counts
- `stacked_transformer.gds` — GDSII layout output (sky130 4-metal defaults)
- `README.md` — documentation

Source: `/home/nxf84797/Downloads/Code/pCELL/`

## Memory files

- Staged port plan (memory file) — ordered backlog; Phases A–C and svd/mesher marked DONE; remaining Phase E utilities marked skipped.
- Gap analysis (memory file) — MOR, svd, mesher removed from not-ported list.

## Next steps

The RT0 kernels for item (1) are in place. Next: add the mixed H(div)×H(grad) assembler
and driver registration, then RT1 (face-interior moments). After that, work item (2), the
multigrid preconditioner, followed by the lower-priority table above.
