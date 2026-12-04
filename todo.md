# Port Status — ElectroSoft (Python `fes` package)

## Status summary

**Branch:** `main`
**Test suite:** 598 passed, 0 failed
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

### 1. H(div)-conforming function space (RT0 and RT1 done)

**Goal:** add Raviart–Thomas H(div) elements alongside the existing H(curl) (Nedelec) and
H(grad) (Lagrange) kernels, so flux-conservative and mixed formulations can be assembled.

**Status:** both RT0 and RT1 are implemented. `fes/core/shape_hdiv.py` evaluates the
reference bases and their affine Piola push-forward on triangles and tetrahedra:
RT0 has 3 (triangle) / 4 (tetrahedron) entity-normal DOFs, and RT1 has 8 / 15 DOFs —
two moments per edge or three per face plus interior vector moments. The RT1 reference
basis is the dual basis of the integral moments, obtained by inverting the reference
moment matrix; `fes/core/dof.py` adds `hdiv_dof_count` and `hdiv_dof_map`, which return
`HDivDOF(ids, signs, transform)`.
For RT0 the transform is exactly the per-entity orientation sign that gives adjacent
elements one shared normal-flux DOF. For RT1 the orientation is a generally full local
matrix (global moments expressed on the local basis); the caller applies `transform`
before assembling, `Bᵀ K_loc B` for the element matrix and `(D_loc B)ᵀ` for the
divergence coupling. `fes/core/element_matrix.py` adds `mass_hdiv` (`∫ N_i·N_j`) and
`div_hdiv_p0` (`∫ div N_i dx`, one row per element — the stable companion), both
order-generic over `order=1,2`; the P1 coupling in `div_hdiv` remains documented as not
LBB-stable. The mixed H(div)×H(grad) system is assembled by
`fes/core/assemblers/hdiv.py` (`assemble_mixed_poisson`, `MixedPoissonSystem`,
`hdiv_boundary_dofs`), validated on constant and linear manufactured fluxes.
RT0×P0 is the lowest-order stable mixed pair. Remaining: CLI driver registration
(deferred: there is no `.poly` formulation/CLI data model for the mixed Poisson
problem yet) and an RT1×P1 mixed-Poisson variant.

**Implementation steps:**

- **Shape functions** — done in `fes/core/shape_hdiv.py` (mirroring `shape3d.py`):
  - 3D tets: RT0 (4 face-normal DOFs) and RT1 (15 DOFs: 3 moments per face plus 3
    interior moments); 2D triangles: RT0 (3 edge-normal DOFs) and RT1 (8 DOFs: 2
    moments per edge plus 2 interior moments). Includes the affine Piola push-forward
    (signed determinant) from the reference element.
  - RT1 reference bases are the dual bases of the integral moments, computed once by
    inverting the reference moment matrix; `quadrature.py` supplies the integration
    points (orders 3–5 are exact through degree 6, sufficient for the RT1 mass matrix).
- **DoF numbering** — `fes/core/dof.py` provides `hdiv_dof_count(mesh, order)` (RT0:
  one DOF per edge/face; RT1: `2*edges + 2*triangles` in 2D, `3*faces + 3*tets` in 3D)
  and `hdiv_dof_map`. `HDivDOF` carries `ids`, `signs` (RT0) and `transform` (RT1,
  local coefficients `d = transform @ c`); operations on the local basis are expressed
  in the global orientation as `Bᵀ K_loc B` and `(D_loc B)ᵀ`.
- **Element matrices** — `mass_hdiv` (∫ N_i·N_j) and `div_hdiv_p0` (∫ div N_i dx,
  one row per element, the stable companion to mass) are order-generic in
  `fes/core/element_matrix.py`. `div_hdiv` (RT×P1) remains for stabilized schemes
  but is documented as not LBB-stable.
- **Assembler** — `fes/core/assemblers/hdiv.py` provides the mixed RT0×P0 Poisson
  system (`assemble_mixed_poisson`, `MixedPoissonSystem`, `hdiv_boundary_dofs`):
  prescribe normal flux on boundary entities, solve the symmetric saddle-point
  system with the constant pressure mode pinned. Registered as a general utility,
  not yet wired into the `.poly` CLI (no formulation/CLI data model for mixed
  Poisson exists yet). An RT1×P1 variant is not yet implemented.
- **Tests** — (a) `tests/test_hdiv.py`: 18 tests — RT0 flux identities, SPD mass,
  patch tests, signs; (b) `tests/test_hdiv_mixed.py`: 12 tests reproducing constant
  and linear manufactured fluxes exactly (2D and 3D); (c) `tests/test_hdiv_rt1.py`:
  16 tests — DOF counts, reference moment identities, SPD mass and divergence
  integrals on skewed/inverted elements, shared-moment continuity, and exact linear
  field reconstruction on 2D/3D meshes.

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

The RT0 and RT1 kernels and the mixed H(div)×H(grad) assembler are in place
(`fes/core/shape_hdiv.py`, `fes/core/dof.py`, `fes/core/assemblers/hdiv.py`;
`tests/test_hdiv.py`, `tests/test_hdiv_mixed.py`, `tests/test_hdiv_rt1.py`).
Next: driver registration once a CLI data model for mixed Poisson is decided
(then an optional RT1×P1 mixed variant), followed by item (2), the multigrid
preconditioner, and then the lower-priority table above.
