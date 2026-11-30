# pCELL — Stacked Transformer (RapidPassives exact model)

KLayout PCell that synthesises a **stacked transformer** using the **exact**
RapidPassives generator model:

- Web app: https://rapidpassives.org/generator/stacked-transformer
- Canonical TypeScript source:
  https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/geometry/stacked_transformer.ts

This is a faithful Python port of the TypeScript `buildStackedTransformer` /
`buildWindingPolygons` / `routingGeometric45` / `viaGrid` algorithms. For the
same inputs it produces the identical polygon geometry.

## Model (from RapidPassives `stacked_transformer.ts`)

A **symmetric (differential)** stacked transformer on two metal layers:

| Element | Metal | LayerName (TS) | Default sky130 GDS:datatype |
|---------|-------|----------------|-----------------------------|
| Primary winding | top metal | `windings_m4` | 72/0 (met5) |
| Primary crossings | below | `windings` | 71/0 (met4) |
| Primary vias | between | `vias3` | 71/44 (via4) |
| Secondary winding | lower metal | `windings_m2` | 70/0 (met3) |
| Secondary crossings | below | `crossings_m1` | 68/0 (met2) |
| Secondary vias | between | `vias2` | 69/44 (via2) |
| Center tap | — | `centertap` | 68/0 (met2) |

- Both windings are symmetric/differential and share one outer diameter `Dout`.
- Terminals: `P+`/`P-` (primary) and `S+`/`S-` (secondary), plus optional `CT_P`/`CT_S`.
- Ports sit at the bottom side by default (`port_side='bottom'` for primary, mirrored
  to top for secondary).
- **No PGS or guard ring** — those are not part of this generator.

Center taps are rejected by the RapidPassives validator
("Center taps not supported — CT routing conflicts with winding metal on intermediate
layers") and default to OFF.

## Parameters (RapidPassives web-app defaults)

| Parameter | Default | Unit | Meaning |
|-----------|---------|------|---------|
| `dout` | 250 | µm | Outer diameter |
| `n1` | 3 | turns | Primary turns |
| `n2` | 3 | turns | Secondary turns |
| `sides` | 8 | — | Polygon tessellation |
| `width` | 12 | µm | Trace width |
| `spacing` | 2 | µm | Trace-to-trace spacing |
| `center_tap_primary` | false | — | Primary center tap (rejected by validator) |
| `center_tap_secondary` | false | — | Secondary center tap (rejected by validator) |
| `via_extent` | 8 | µm | Via extent |
| `via_spacing` | 0.8 | µm | Via spacing |
| `via_width` | 1 | µm | Via width |
| `via_in_metal` | 0.45 | µm | Via-in-metal margin |
| `port_spacing` | auto (= spacing) | µm | Port spacing (0 = auto) |

Layer-map parameters are exposed so you can remap them to your PDK before tapeout.

## Usage

### As a KLayout PCell
Place `stacked_transformer.py` in your KLayout pcell/technology path, restart
KLayout, and instantiate "StackedTransformer". Remap the layer parameters to
your PDK.

### Standalone (GDS + JSON, no GUI)
KLayout 0.28+ with Python bindings required (tested with KLayout 0.28.16).

```bash
PYTHONPATH=/usr/lib/klayout/pymod LD_LIBRARY_PATH=/usr/lib/klayout \
    python3 stacked_transformer.py [out.gds] [out.json]
```

Writes `stacked_transformer.gds` and `stacked_transformer.json` by default.

## Verification (default parameters)

Generated GDS read back from `stacked_transformer.gds` (1 nm dbu, cell `TOP`):

| Layer | GDS shapes | TS LayerName | Note |
|-------|------------|--------------|------|
| 72/0 | 12 | windings_m4 | 10 polygons + 2 port text labels |
| 71/0 | 2 | windings | primary crossings |
| 71/44 | 96 | vias3 | primary via array |
| 70/0 | 12 | windings_m2 | 10 polygons + 2 port text labels |
| 68/0 | 2 | crossings_m1 | secondary crossings |
| 69/44 | 96 | vias2 | secondary via array |

Ports: `P+` (-7, -137), `P-` (7, -137) on primary; `S+` (-7, 137), `S-` (7, 137) on secondary.
Bounding box: −125 × −137 µm → 125 × 137 µm (250 × 274 µm).

Polygon counts match the TypeScript reference implementation exactly
(10 winding polygons per side = 2×N arcs + crossings + ports, plus 2 port text labels;
96 vias per side).

## Assumptions / notes

- Exact port of the RapidPassives TypeScript model — geometry is identical for
  the same inputs; no independent spiral/PGS/guard-ring logic was added.
- Center taps default OFF because the RapidPassives validator rejects them.
- Layer numbers are sky130 4-metal defaults — remap to your PDK before tapeout.
- Electrical netlisting and DRC cleanliness are PDK-dependent.

## Sources

- https://rapidpassives.org/generator/stacked-transformer (web app / parameter defaults)
- https://github.com/milanofthe/rapidpassives (repository)
- https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/geometry/stacked_transformer.ts (canonical generator algorithm)
- https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/geometry/utils.ts (`viaGrid`, `routingGeometric45`)
- https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/geometry/types.ts (LayerName, Port, GeometryResult types)
- https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/stack/pdk.ts (sky130 layer map)
