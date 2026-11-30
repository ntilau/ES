# EPCOS Port Status — ElectroSoft (Python `fes` package)

## Status summary

**Branch:** `main` — up to date with `origin/main` (5 local commits pushed)
**Test suite:** 536 passed, 0 failed
**Ruff:** clean on all new files

## Completed phases

| Phase | Feature | Files | Tests | Commit |
|-------|---------|-------|-------|--------|
| A | 3D electrostatics (`em_e_qs`) | `fes/core/assemblers/em_e_qs.py`, `fes/drivers.py` | 14 | `6e1b1fc` |
| B | 3D domain eigenmodes (`em_e_fd_eig`) | `fes/core/assemblers/em_e_fd_eig.py`, `fes/drivers.py` | 15 | `1be4c66` |
| C | Model-order reduction (`fes/core/mor.py`) | `fes/core/mor.py` | 7 | `2fc6c2c` |
| E | TestSVD utility (`fes/core/svd.py`) | `fes/core/svd.py` | 5 | `8e7d065` |
| E | AnalyticMesher (`fes/mesh/analytic.py`) | `fes/mesh/analytic.py` | 13 | `e8d4052` |

## Skipped (per user decision)

The following EPCOS utilities are **skipped** — all depend on the missing `source/fem/lib/` C++ infrastructure (Mat/Solver/AlgSystem/Mesh handlers) or are Windows/GUI-specific, and cannot be ported as standalone Python modules:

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

## Blocked

**Phase D — Mesh readers (ANST .hfss/.ansys, CST .tet):**
- No `.tet` or `.ansys` sample files exist anywhere in the EPCOS checkout.
- `.hfss` files exist under `EPCOS/examples/` but are complex ACIS CAD geometry data (not raw mesh nodes/elements); parsing them would require reimplementing the HFSS_Parser and geometry kernel from the missing `source/fem/lib/`.
- **Needed:** user-provided `.tet` (CST) or `.ansys` (ANSYS) sample files to validate a parser against.

## New: pCELL import

**Done** — pCELL project imported as `data/pCELL/`:
- `stacked_transformer.py` — KLayout PCell / standalone generator (RapidPassives stacked-transformer port)
- `stacked_transformer.json` — parameters, layers, port definitions, polygon counts
- `stacked_transformer.gds` — GDSII layout output (sky130 4-metal defaults)
- `README.md` — documentation

Source: `/home/nxf84797/Downloads/Code/pCELL/`

## Memory files

- `memory/epcos-staged-port-plan.md` — ordered backlog; Phases A–C and TestSVD/AnalyticMesher marked DONE; remaining Phase E utilities marked skipped.
- `memory/epcos-port-gap.md` — gap analysis; MOR, TestSVD, AnalyticMesher removed from not-ported list.

## Next steps (when samples available)

1. Phase D: CST `.tet` mesh reader → `fes/mesh/` (parser producing `Mesh3D` arrays)
2. Phase D: ANSYS `.ansys`/`.hfss` reader → `fes/mesh/` (parser producing `Mesh3D` arrays)
3. Push to `origin/main` is done — no pending commits
