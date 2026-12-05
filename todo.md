# Port Status — ElectroSoft (Python `fes` package)

## Status summary

**Branch:** `main`
**Test suite:** 653 passed, 0 failed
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
Both stable lowest pairs are assembled: RT0×P0 (order 1, piecewise-constant
pressure) and RT1×P1 (order 2, nodal pressure with `div RT1 = P1`). The RT1
path applies the full local-to-global `transform` as `Bᵀ K_loc B` for the mass
and `(D_locᵀ B)` for the divergence rows, prescribes every boundary moment,
and pins the first pressure node. Remaining: CLI driver registration
(deferred: there is no `.poly` formulation/CLI data model for the mixed Poisson
problem yet).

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
- **Assembler** — `fes/core/assemblers/hdiv.py` provides the mixed Poisson
  system for both stable pairs (`assemble_mixed_poisson`,
  `MixedPoissonSystem`, `hdiv_boundary_dofs`): prescribe the boundary flux
  moments, solve the symmetric saddle-point system with the constant pressure
  mode pinned. `order=1` is RT0×P0 (pressure dof per cell); `order=2` is
  RT1×P1, which applies each element's `HDivDOF.transform` as `Bᵀ M_loc B` for
  the mass and `D_locᵀ B` for the divergence rows (`D_loc = div_hdiv(2, …)`),
  expands the boundary set to every moment of the boundary entities, and
  scatters the source into the nodal P1 right-hand side as `∫ f λ_a dx`.
  `n_pressure` on the result records `n_cells` or `n_nodes` accordingly.
  Registered as a general utility, not yet wired into the `.poly` CLI (no
  formulation/CLI data model for mixed Poisson exists yet).
- **Tests** — (a) `tests/test_hdiv.py`: 18 tests — RT0 flux identities, SPD mass,
  patch tests, signs; (b) `tests/test_hdiv_mixed.py`: 17 tests reproducing
  constant and linear manufactured fluxes exactly for both RT0×P0 and RT1×P1
  (2D and 3D), plus block shapes, symmetry, and callable-source equivalence;
  (c) `tests/test_hdiv_rt1.py`: 16 tests — DOF counts, reference moment
  identities, SPD mass and divergence integrals on skewed/inverted elements,
  shared-moment continuity, and exact linear field reconstruction on 2D/3D
  meshes.

**Effort:** hard — new function space, orientation bookkeeping, and a driver.

### 2. p-multigrid preconditioner (implemented)

**Goal:** replace/augment the direct SuperLU solve for large systems with a
multigrid-preconditioned iterative solve, to close the factor+solve gap documented in
`docs/performance_python_vs_cpp.md` (≈97× slower than the reference implementation at
p=4, 35% of the Python runtime).

**Status:** implemented in `fes/core/multigrid.py` and integrated into the H(curl)
(`em_e_fd`), 2D scalar (`em_ez_fd`), electrostatic (`em_e_qs`) and mixed A-V
(`em_av_fd`, scalar/vector pairs) solves. Direct SuperLU remains the default;
the iterative path is opt-in with `+mg`.

**Design — nested p-levels, no geometric hierarchy.** The bases are hierarchical and
the global numbering keeps the lower-order functions in the leading DOFs, so
`V_p ⊂ V_p'` appears as a leading block: `A_c = A[I_c, I_c]` is exactly the Galerkin
coarse operator for the injection transfer `P = I` and restriction `R = Pᵀ`. No mesh
refinement, node/edge/face maps or prolongation matrix are needed. The DOF counts
whose prefixes the levels use are:

- H(curl): `n_1 = n_edges`, `n_2 = 2(n_edges + n_faces)`,
  `n_3 = 3(n_edges + n_tetras) + 6 n_faces`,
  `n_4 = 4 n_edges + 12 n_faces + 12 n_tetras`.
- H1: `n_1 = n_nodes`, `n_2 = n_nodes + n_edges`,
  `n_3 = n_nodes + 2 n_edges + n_faces`,
  `n_4 = n_nodes + 3 n_edges + 3 n_faces + n_tetras`.

**Level-order constraint (verified numerically by leading-block equality).**

- H(curl) order 1 ⊂ 2 ⊂ 3, and order 4 contains orders 2 and 1, but **not** order 3:
  the cubic edge/face block is renumbered in the order-4 basis. The vector level
  chains are therefore `[1]`, `[2,1]`, `[3,2,1]`, `[4,2,1]`.
- H1 nests for orders 1 ⊂ 2 ⊂ 3; order 4 is the cardinal Lagrange basis, not a
  hierarchical one, so scalar p=4 gets no p-levels and degrades to
  Jacobi-preconditioned GMRES.
- Reduced TFE systems are ordered `[port modal amplitudes; ascending non-wave DOFs]`.
  A coarse interior set is therefore a prefix, and the port rows/columns are carried
  identically at every level (`port_count` in `nested_level_indices`).
- Mixed formulations (`em_av_fd`) number unknowns `[scalar V; vector A]`. The two
  chains are paired positionally with `mixed_level_orders`: `[(1,1)]`,
  `[(2,2),(1,1)]`, `[(3,3),(2,2),(1,1)]`, and `[(4,4),(4,2),(4,1)]` — the scalar
  block stays at order 4 because its cardinal basis has no p-levels, while the
  vector block descends through 2 and 1. A level keeps the scalar ids below
  `scalar_dof_count(p_s)` and the vector ids below
  `scalar_offset + vector_dof_count(p_v)`; `mixed_level_indices` converts those
  thresholds into positions in the `[port modals; system indices]` vector.

**V-cycle and solver policy.**

- `PMultigridPreconditioner` builds the recursive coarse operators
  `A_l = A_{l-1}[child][:, child]`, smooths with damped Jacobi (`pre_sweeps` before
  and `post_sweeps` after the coarse correction), factorises the coarsest operator
  with SuperLU, and exposes a linear `apply(rhs[, x0])` / `LinearOperator`.
- Damping is adaptive per level: the requested `mg_damping` is capped at
  `1/ρ(D⁻¹A_l)`, estimated with 15 power iterations. This is required in practice:
  `ρ ≈ 5.0` for p=2/p=3 but `≈ 9.0` for the p=4 hierarchical block, where a fixed
  factor of 0.4 exceeds the stability limit `2/ρ` and the cycle stagnates.
- Right-preconditioned GMRES for the indefinite H(curl) and TMz systems; CG for the
  SPD electrostatic system. SuperLU remains the default, is used below
  `mg_min_dof` (default 5000), and is the fallback when the iterative solve raises or
  misses tolerance.
- Multi-RHS systems are solved one column per SciPy call; any failed column drops the
  whole block to the direct path so the output stays internally consistent.

**Integration.** `fes/core/assemblers/em_e_fd.py` (reduced and incident paths),
`em_ez_fd.py`, `em_e_qs.py` and `em_av_fd.py` (reduced TFE and incident paths)
construct the level index arrays and call `solve_linear_system`;
`FDSystem`, `TMzSystem`, `QSSystem` and `AVSystem` carry `solver_stats`.
`em_av_fd` passes `solver=SolverOptions.from_options(options, spd=False)` from the
driver and builds its levels with `mixed_level_indices(mesh, order, nonwave_ids,
scalar_offset=dofnum_s, port_count=wave_ports_num)`; the incident path uses the
full `arange(dofnum)` system. As for `em_e_fd`, orders below 2 use the direct
path because they have no nested coarse level. `fes/drivers.py` maps `Options`
through `SolverOptions.from_options` (`spd=True` for electrostatics). CLI flags:
`+mg`, `+mg_damping D`, `+mg_sweeps N`, `+mg_min_dof N`, and the existing
`+gmres TOL [RESTART]` for tolerance/restart.

**Measured on WR90 (10 GHz, one frequency).**

| p | system DOF | levels | direct | multigrid | speedup | GMRES iterations | max abs dS |
|---:|---:|---|---:|---:|---:|---:|---:|
| 2 | 11,608 | 11,608 / 1,938 | 4.4 s | 2.3 s | 1.9× | 39 | 3.2e-9 |
| 3 | 35,389 | 35,389 / 11,608 / 1,938 | 61.9 s | 12.1 s | 5.1× | 48 | 1.3e-9 |
| 4 | 79,650 | 79,650 / 11,608 / 1,938 | 328.8 s | 170.2 s | 1.9× | 144 | 1.4e-8 |

The p=4 solve used four smoothing sweeps per level (`+mg_sweeps 4`); the default two
sweeps needs roughly 200 iterations at this order. The p=4 hierarchy loses the p=3
level, which is why its iteration count is much higher than p=2/p=3.

**Tests.** `tests/test_multigrid.py` (26 tests): level-order table; H(curl)/H1
leading-block nesting including the p=4→3 exception; prefix and port level indexes;
mixed scalar/vector level pairs (including p=4 scalar-kept-fine, nonwave subsets and
port prefixes) and their validation; coarse operator equals the principal
submatrix; V-cycle linearity, SPD symmetry and residual reduction; the adaptive
damping cap; GMRES/CG versus SuperLU; direct default, below-threshold and fallback
policy; MG→Jacobi degradation; `em_e_qs` 2D/3D; `em_ez_fd` on BilatFilter and WR90
p=2 multigrid-versus-direct. `tests/test_em_av_fd.py` adds an order-2 incident-wave
test on a PEC/radiation box: two mixed levels (`[106, 28]`), GMRES-MG converges and
reproduces the direct solution to round-off. Option and CLI parsing is covered in
`tests/test_options.py` and `tests/test_cli.py`. `tools/bench_multigrid.py`
reproduces the timing table (`--json`, `--no-direct`).

`em_e_fd_dd` and `em_e_fd_nl` share the same solver policy as `em_e_fd`. Both are
pure H(curl) vector systems, so their levels come from
`nested_level_indices(kind="vector")`; `mixed_level_indices` remains specific to
the combined A-V space. The DD incident fallback now applies the Dirichlet
row/column zeroing + identity diagonal before solving the full vector system and
stores `Sol` directly (it previously solved the raw singular matrix and then
discarded the solution through `_extract_solution_full`). The reduced waveport
fallback (`n_dd <= 1` or no nonwave DOFs) and the `n_dd > 1` final solve both run
through `solve_linear_system` with `nonwave_ids` and `port_count=wpn`; the
per-subdomain `A_ii` LU in `_jacobi_schur_step` stays direct. The Kerr
fixed-point wrapper forwards `solver` to its fallback and to every reassembly, so
`result.solver_stats` describe the final iteration. `tests/test_em_e_fd_dd.py`
covers the incident fallback (direct and GMRES-MG), the WR90 order-1 reduced and
final-solve paths, the order-2 `[11608, 1938]` reduced levels, and the slow
`n_dd=2` GMRES-MG run; `tests/test_em_e_fd_nl.py` covers the `kerr == 0`
fallback and a `kerr = 1e-3` fixed point; `tests/test_drivers.py` checks that
`+mg` reaches `solver_stats` through both drivers.

**Remaining follow-ups.**

- Chebyshev or symmetric Gauss-Seidel smoothing (the natural fix for the p=4
  iteration count).
- Optional permutation of the cubic block so order 4 can use the order-3 coarse level.
- h-multigrid as a complement, and preconditioner reuse across a frequency sweep.

**Effort:** hard (implemented).

### 3. 3D→2D mesh extraction (implemented)

**Goal:** reuse one boundary patch of a 3D model — a port plane, a symmetry
plane or a cross-section — as a stand-alone 2D problem without remeshing.

**Status:** implemented in `fes/mesh/extract.py` as
`mesh2d_from_mesh3d(mesh3d, label, *, project=True, edge_label=0,
materials=None, boundaries=None, name=None)`. It returns a new
`Mesh2D` built from `mesh3d.faces_with_label(label)`:

- **Renumbering.** Only the nodes used by the selected faces are kept, sorted
  by ascending source id, so the mapping is deterministic and independent of
  the face order. The 3D `tet_faces` table is built if missing.
- **Face attributes.** Each 2D face inherits the regional label of its
  lowest-id adjacent tetrahedron (`tet_labels`), so `material_for_face`
  resolves through a copy of the 3D material table exactly as it did in 3D.
- **Connectivity.** The outline of the group — edges used by exactly one
  selected face — becomes the PLC segment set (`n_boundary_edges`), sorted
  and tagged with `edge_label`; edges shared by two selected faces are
  interior and are derived by `Mesh2D.build_2d_edge_connectivity`, which also
  fills `face_edges`. Face node indices are sorted as `normalize_order`
  requires.
- **Geometry.** A best-fit plane is computed by SVD and the group is checked
  for coplanarity (relative tolerance `1e-9`). Groups in a `z = const` plane
  keep their `x`/`y` coordinates verbatim; other planar orientations are
  rotated into the `xy` plane with a deterministically signed orthonormal
  frame. A non-planar group raises `ValueError`; `project=False` keeps the
  raw 3D coordinates for callers that project themselves.
- **Metadata.** Materials are copied by default (or replaced through
  `materials`), `boundaries` defaults to empty because the 3D
  `#Boundaries` entries label face groups rather than their outlines, and
  the name defaults to `"<mesh name>[<label>]"`.

**Tests:** `tests/test_mesh_extract.py` (10 tests): counts, face labels and
outline/interior edge markers of a labelled square base; the `face_edges`
columns resolve to the geometric edges; ascending renumbering in the
presence of unreferenced nodes; missing-label and non-planar errors; a
rotated plane is projected with pairwise distances and areas preserved;
`project=False` preserves the source coordinates; `edge_label` validation;
name/material/boundary overrides; and the extracted mesh feeds the mixed
Poisson assembler (mass/divergence blocks, four boundary DOFs).

**Effort:** medium (implemented).

### 4. Lower-priority backlog

| Feature | Target area in `fes/` | Effort |
|---|---|---|
| `em_et_fd` — in-plane (transverse) E, 2D vector edge-element solver | new 2D assembler + port BCs | Medium |
| 2D eigenmode solver with multilevel mode projection (extends the single-level `em_e_tl_eig`) | `fes/core/assemblers/em_e_tl_eig.py` + projection operators | Medium–Hard |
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

The RT0 and RT1 kernels and both mixed H(div)×H(grad) assembler variants
(RT0×P0 and RT1×P1) are in place (`fes/core/shape_hdiv.py`,
`fes/core/dof.py`, `fes/core/assemblers/hdiv.py`; `tests/test_hdiv.py`,
`tests/test_hdiv_mixed.py`, `tests/test_hdiv_rt1.py`).
Next: driver registration once a CLI data model for mixed Poisson is decided.
Item (2), the p-multigrid preconditioner, is implemented and covers the mixed
A-V formulation (`em_av_fd`) through the scalar/vector level pairs and the
`em_e_fd_dd`/`em_e_fd_nl` vector paths; its remaining follow-ups (smoother and
hierarchy extensions) are listed in that section. Item (3), the 3D→2D face-group
extraction, is implemented in `fes/mesh/extract.py`. The remaining
lower-priority table above lists the next candidates.
