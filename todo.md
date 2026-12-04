# Port Status — ElectroSoft (Python `fes` package)

## Status summary

**Branch:** `main` — up to date with `origin/main` (5 local commits pushed)
**Test suite:** 551 passed, 0 failed
**Ruff:** clean on all new files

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

## Skipped (per user decision)

The following utilities are **skipped** — they depend on missing C++ infrastructure (Mat/Solver/AlgSystem/Mesh handlers) or are Windows/GUI-specific, and cannot be ported as standalone Python modules:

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

None — all porting work is complete.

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

None — all porting work is complete.
