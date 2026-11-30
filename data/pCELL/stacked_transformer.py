#!/usr/bin/env python3
"""
stacked_transformer.py
======================

KLayout PCell that synthesises a **stacked transformer** using the *exact*
RapidPassives generator model:

    https://rapidpassives.org/generator/stacked-transformer
    https://github.com/milanofthe/rapidpassives/blob/main/web/src/lib/geometry/stacked_transformer.ts

This is a faithful Python port of the TypeScript `buildStackedTransformer` /
`buildWindingPolygons` / `routingGeometric45` / `viaGrid` algorithms.  It
produces the identical polygon geometry for the same inputs.

Model (from the RapidPassives TS source)
----------------------------------------
A symmetric (differential) stacked transformer on two metal layers:

  * Primary  winding on the upper metal  (LayerName ``windings_m4``)
    crossings on the metal below          (``windings``)
    vias between them                     (``vias3``)
  * Secondary winding on the metal below  (``windings_m2``)
    crossings on the metal below that     (``crossings_m1``)
    vias between them                     (``vias2``)
  * Both windings are symmetric/differential (P+, P- and S+, S- terminals),
    share one outer diameter ``Dout``, and have optional center taps
    (CT_P / CT_S — rejected by the validator because CT routing conflicts
    with winding metal on intermediate layers).
  * Ports are placed at the bottom side by default; ``portSide='top'``
    mirrors every Y coordinate.

No PGS or guard ring exists in this model (they are not part of the
RapidPassives stacked-transformer generator).

All dimensions are in micrometres (µm).  Angles in radians.

Layer map (defaults = sky130 4-metal mapping from pdk.ts)
---------------------------------------------------------
These are *parameters* — remap them to your PDK before tapeout.

    primary_winding   (windings_m4)  : 72/0  (sky130 met5)
    primary_crossing  (windings)     : 71/0  (sky130 met4)
    primary_via       (vias3)        : 71/44 (sky130 via4)
    secondary_winding (windings_m2)  : 70/0  (sky130 met3)
    secondary_crossing(crossings_m1) : 68/0  (sky130 met2)
    secondary_via     (vias2)        : 69/44 (sky130 via2)
    centertap         (centertap)    : 68/0  (sky130 met2)

Default parameters (RapidPassives web app, stacked-transformer page)
--------------------------------------------------------------------
    Dout               250   µm   outer diameter
    N1                  3      turns (primary)
    N2                  3      turns (secondary)
    sides               8      (polygon tessellation)
    width               12   µm   trace width
    spacing              2   µm   trace-to-trace spacing
    center_tap_primary  False
    center_tap_secondary False
    via_extent           8   µm
    via_spacing          0.8 µm
    via_width            1   µm
    via_in_metal         0.45 µm
    portSpacing          auto (= spacing)

Usage
-----
As a KLayout pcell: place this file in your KLayout pcell/technology path,
restart KLayout, and instantiate "StackedTransformer".

Standalone (generates a GDS + JSON without opening the KLayout GUI):

    PYTHONPATH=/usr/lib/klayout/pymod LD_LIBRARY_PATH=/usr/lib/klayout \
        python3 stacked_transformer.py [out.gds] [out.json]

Writes stacked_transformer.gds and stacked_transformer.json by default.
"""

import json
import math
import sys

import pya
from pya import DPoint, DSimplePolygon, DText, DTrans, DVector


# --------------------------------------------------------------------------- #
# Geometry primitives (mirror of web/src/lib/geometry/utils.ts)
# --------------------------------------------------------------------------- #
def via_grid(x0, y0, width_x, width_y, via_spacing, via_width, via_merge=False):
    """Grid of square vias centred on (x0, y0).  Mirrors TS viaGrid exactly."""
    if via_merge:
        return [rect_polygon(x0, y0, width_x, width_y)]

    polys = []
    nx = math.floor((width_x + via_spacing) / (via_width + via_spacing))
    ny = math.floor((width_y + via_spacing) / (via_width + via_spacing))
    if nx <= 0 or ny <= 0:
        return polys
    diff_x = width_x - nx * via_width - (nx - 1) * via_spacing
    diff_y = width_y - ny * via_width - (ny - 1) * via_spacing
    for i in range(nx):
        x = i * (via_width + via_spacing) - width_x / 2.0 + diff_x / 2.0 + x0
        for j in range(ny):
            y = j * (via_width + via_spacing) - width_y / 2.0 + diff_y / 2.0 + y0
            polys.append(rect_polygon(x, y, via_width, via_width))
    return polys


def rect_polygon(cx, cy, w, h):
    """Rectangle centred on (cx, cy)."""
    return Poly([cx - w / 2.0, cx + w / 2.0, cx + w / 2.0, cx - w / 2.0],
                [cy - h / 2.0, cy - h / 2.0, cy + h / 2.0, cy + h / 2.0])


def routing_geometric45(w, s, x0, y0, extend=0.0):
    """45-degree geometric routing for symmetric crossings.

    Mirrors TS routingGeometric45 exactly.  Returns a list of DPoint.
    """
    sqrt2 = math.sqrt(2.0)
    g = (sqrt2 - 1.0) * s
    d = (sqrt2 - 1.0) * w
    h = w + s + (sqrt2 - 1.0) * (2.0 * s + w)

    x_upper = [-h / 2.0, -h / 2.0 + g, h / 2.0 - g - d, h / 2.0]
    y_upper = [-s / 2.0, -s / 2.0, s / 2.0 + w, s / 2.0 + w]
    x_lower = [-h / 2.0, -h / 2.0 + g + d, h / 2.0 - g, h / 2.0]
    y_lower = [-s / 2.0 - w, -s / 2.0 - w, s / 2.0, s / 2.0]

    if extend > 0:
        x_upper = [-h / 2.0 - extend] + x_upper + [h / 2.0 + extend]
        y_upper = [-s / 2.0] + y_upper + [s / 2.0 + w]
        x_lower = [-h / 2.0 - extend] + x_lower + [h / 2.0 + extend]
        y_lower = [-s / 2.0 - w] + y_lower + [s / 2.0]

    pts_x = [vx + x0 for vx in x_upper] + [x_lower[k] + x0 for k in range(len(x_lower) - 1, -1, -1)]
    pts_y = []
    # y_upper in order, then y_lower reversed
    for k in range(len(y_upper)):
        pts_y.append(y_upper[k] + y0)
    for k in range(len(y_lower) - 1, -1, -1):
        pts_y.append(y_lower[k] + y0)
    return Poly(pts_x, pts_y)


def math_sign(x):
    return 1 if x > 0 else (-1 if x < 0 else 0)


# --------------------------------------------------------------------------- #
# Polygon container (mirror of TS {x:[], y:[]})
# --------------------------------------------------------------------------- #
class Poly:
    __slots__ = ("x", "y")

    def __init__(self, x, y):
        self.x = list(x)
        self.y = list(y)

    def mirror_y(self):
        self.y = [-v for v in self.y]


def poly_to_dpoints(p):
    return [DPoint(p.x[i], p.y[i]) for i in range(len(p.x))]


# --------------------------------------------------------------------------- #
# Core algorithm: buildWindingPolygons (exact port of TS)
# --------------------------------------------------------------------------- #
def build_winding_polygons(cfg):
    """Build one symmetric winding (half of the stacked transformer).

    ``cfg`` must provide: N, sides, width, spacing, Dout, R1_start,
    center_tap, via_extent, via_spacing, via_width, via_in_metal,
    portSide ('top'|'bottom'), portSpacing (optional).

    Returns (polys_by_layer: dict[str, list[Poly]], ports: list[dict]).
    """
    N = cfg["N"]
    sides = cfg["sides"]
    width = cfg["width"]
    spacing = cfg["spacing"]
    dout = cfg["Dout"]
    r1_start = cfg["R1_start"]
    center_tap = bool(cfg["center_tap"])
    via_extent = cfg["via_extent"]
    via_spacing = cfg["via_spacing"]
    via_width = cfg["via_width"]
    via_in_metal = cfg["via_in_metal"]
    port_side = cfg["port_side"]
    port_spacing = cfg.get("port_spacing", None)

    pi = math.pi
    sqrt2 = math.sqrt(2.0)
    v = width / math.cos(pi / sides)
    s = (spacing + width) / math.cos(pi / sides)
    extend = via_extent
    sep_total = width + spacing + (sqrt2 - 1.0) * (2.0 * spacing + width)

    n_half = sides / 2
    left_angles = []
    right_angles = []
    for i in range(int(n_half)):
        t = (i + 0.5) * 2.0 / sides
        left_angles.append(pi * (0.5 + t))
        right_angles.append(pi * (-0.5 + t))

    polys_winding = []
    polys_crossing = []
    polys_center_tap = []
    polys_via = []
    polys_via2 = []

    r1 = r1_start
    r2 = r1 - v

    # ---- winding arcs (symmetric left / right sections) ----
    # Mirror TS: for (let winding = 0; winding < N; winding++)
    winding = 0
    while winding < N:
        # --- left section ---
        x_out_l, y_out_l, x_in_l, y_in_l = [], [], [], []
        for phi in left_angles:
            x_out_l.append(r1 * math.cos(phi))
            y_out_l.append(r1 * math.sin(phi))
            x_in_l.append(r2 * math.cos(phi))
            y_in_l.append(r2 * math.sin(phi))
        if winding == N - 1:
            if N % 2 == 0:
                x_out_l = [-sep_total / 2.0] + x_out_l + [0.0]
                x_in_l = [-sep_total / 2.0] + x_in_l + [0.0]
            else:
                x_out_l = [0.0] + x_out_l + [-sep_total / 2.0]
                x_in_l = [0.0] + x_in_l + [-sep_total / 2.0]
        else:
            x_out_l = [-sep_total / 2.0] + x_out_l + [-sep_total / 2.0]
            x_in_l = [-sep_total / 2.0] + x_in_l + [-sep_total / 2.0]
        y_out_l = [y_out_l[0]] + y_out_l + [y_out_l[-1]]
        y_in_l = [y_in_l[0]] + y_in_l + [y_in_l[-1]]
        polys_winding.append(Poly(x_out_l + list(reversed(x_in_l)),
                                  y_out_l + list(reversed(y_in_l))))

        # --- right section ---
        x_out_r, y_out_r, x_in_r, y_in_r = [], [], [], []
        for phi in right_angles:
            x_out_r.append(r1 * math.cos(phi))
            y_out_r.append(r1 * math.sin(phi))
            x_in_r.append(r2 * math.cos(phi))
            y_in_r.append(r2 * math.sin(phi))
        if winding == N - 1:
            if N % 2 == 0:
                x_out_r = [0.0] + x_out_r + [sep_total / 2.0]
                x_in_r = [0.0] + x_in_r + [sep_total / 2.0]
            else:
                x_out_r = [sep_total / 2.0] + x_out_r + [0.0]
                x_in_r = [sep_total / 2.0] + x_in_r + [0.0]
        else:
            x_out_r = [sep_total / 2.0] + x_out_r + [sep_total / 2.0]
            x_in_r = [sep_total / 2.0] + x_in_r + [sep_total / 2.0]
        y_out_r = [y_out_r[0]] + y_out_r + [y_out_r[-1]]
        y_in_r = [y_in_r[0]] + y_in_r + [y_in_r[-1]]
        polys_winding.append(Poly(x_out_r + list(reversed(x_in_r)),
                                  y_out_r + list(reversed(y_in_r))))

        # --- crossings + via stitching (every turn except the last) ----
        if winding != N - 1:
            if winding % 2 == 0:
                h = r1 * math.sin(pi * (0.5 - 1.0 / sides))
            else:
                h = (-r2 + s) * math.sin(pi * (0.5 - 1.0 / sides))
            cross_bottom = routing_geometric45(
                width, spacing, 0.0, h - width - spacing / 2.0, extend)
            polys_crossing.append(cross_bottom)
            cross_top = routing_geometric45(
                width, spacing, 0.0, h - width - spacing / 2.0, 0.0)
            polys_winding.append(Poly([-v for v in cross_top.x], cross_top.y))

            via_ctb = [
                (-sep_total / 2.0 - width / 2.0, h - 3.0 * width / 2.0 - spacing),
                (sep_total / 2.0 + width / 2.0, h - width / 2.0),
            ]
            for (cx, cy) in via_ctb:
                dx = math_sign(cx) * (extend - width) / 2.0
                polys_via.extend(
                    via_grid(cx + dx, cy,
                             extend - 2.0 * via_in_metal,
                             width - 2.0 * via_in_metal,
                             via_spacing, via_width)
                )

        r1 -= s
        r2 -= s
        winding += 1

    # ---- center tap ----
    if center_tap:
        r1 = r1_start
        r2 = r1 - v
        x_ct = [-width / 2.0, -width / 2.0, width / 2.0, width / 2.0]
        if N % 2 != 0:
            if N <= 2:
                y_ct = [-dout / 2.0,
                        dout / 2.0 - spacing * (N - 1) - width * (N - 1),
                        dout / 2.0 - spacing * (N - 1) - width * (N - 1),
                        -dout / 2.0]
            else:
                y_ct = [-dout / 2.0 + width - extend,
                        dout / 2.0 - spacing * (N - 1) - width * (N - 1) - extend,
                        dout / 2.0 - spacing * (N - 1) - width * (N - 1) - extend,
                        -dout / 2.0 + width - extend]
        else:
            if N <= 2:
                y_ct = [-dout / 2.0,
                        -dout / 2.0 + spacing * (N - 1) + width * (N - 1),
                        -dout / 2.0 + spacing * (N - 1) + width * (N - 1),
                        -dout / 2.0]
            else:
                y_ct = [-dout / 2.0 + width - extend,
                        -dout / 2.0 + spacing * (N - 1) + width * (N - 1),
                        -dout / 2.0 + spacing * (N - 1) + width * (N - 1),
                        -dout / 2.0 + width - extend]

        if N <= 2:
            polys_winding.append(Poly(x_ct, y_ct))
        else:
            polys_center_tap.append(Poly(x_ct, y_ct))
            if N % 2 != 0:
                x_ct1 = 0.0
                y_ct1 = dout / 2.0 - spacing * (N - 1) - width * (N - 1) - extend / 2.0
                x_ct2 = 0.0
                y_ct2 = -dout / 2.0 + width / 2.0 + (width - extend) / 2.0
            else:
                x_ct1 = 0.0
                y_ct1 = -dout / 2.0 + spacing * (N - 1) + width * N - width + extend / 2.0
                x_ct2 = 0.0
                y_ct2 = -dout / 2.0 + width - extend / 2.0

            x_vp1 = [x_ct1 - width / 2.0, x_ct1 - width / 2.0,
                     x_ct1 + width / 2.0, x_ct1 + width / 2.0]
            y_vp1 = [y_ct1 - extend / 2.0, y_ct1 + extend / 2.0,
                     y_ct1 + extend / 2.0, y_ct1 - extend / 2.0]
            x_vp2 = [x_ct2 - width / 2.0, x_ct2 - width / 2.0,
                     x_ct2 + width / 2.0, x_ct2 + width / 2.0]
            y_vp2 = [y_ct2 - extend / 2.0, y_ct2 + extend / 2.0,
                     y_ct2 + extend / 2.0, y_ct2 - extend / 2.0]

            polys_winding.append(Poly(x_vp1, y_vp1))
            polys_crossing.append(Poly(x_vp1, y_vp1))
            polys_center_tap.append(Poly(x_vp1, y_vp1))
            polys_crossing.append(Poly(x_vp2, y_vp2))
            polys_center_tap.append(Poly(x_vp2, y_vp2))

            for (cx, cy) in [(x_ct1, y_ct1), (x_ct2, y_ct2)]:
                vp = via_grid(cx, cy,
                              width - 2.0 * via_in_metal,
                              extend - 2.0 * via_in_metal,
                              via_spacing, via_width)
                polys_via2.extend(vp)
                polys_via.extend(vp)

    # ---- ports (always built at the bottom) ----
    ps = port_spacing if port_spacing is not None else spacing
    pxo = (ps + width) if center_tap else (ps + width) / 2.0
    if center_tap:
        x_port = [-sep_total / 2.0, -pxo + width / 2.0, -pxo + width / 2.0,
                  -pxo - width / 2.0, -pxo - width / 2.0, -sep_total / 2.0]
        y_port = [-dout / 2.0 + width, -dout / 2.0 + width,
                  -dout / 2.0 - width, -dout / 2.0 - width,
                  -dout / 2.0, -dout / 2.0]
        polys_winding.append(Poly([-width / 2.0, -width / 2.0,
                                   width / 2.0, width / 2.0],
                                  [-dout / 2.0 - width, -dout / 2.0 + width,
                                   -dout / 2.0 + width, -dout / 2.0 - width]))
    else:
        x_port = [-sep_total / 2.0, -pxo + width / 2.0, -pxo + width / 2.0,
                  -pxo - width / 2.0, -pxo - width / 2.0, -sep_total / 2.0]
        y_port = [-dout / 2.0 + width, -dout / 2.0 + width,
                  -dout / 2.0 - width, -dout / 2.0 - width,
                  -dout / 2.0, -dout / 2.0]
    polys_winding.append(Poly(x_port, y_port))
    polys_winding.append(Poly([-v for v in x_port], y_port))

    # ---- mirror all Y if ports at top ----
    if port_side == "top":
        for arr in (polys_winding, polys_crossing, polys_center_tap,
                    polys_via, polys_via2):
            for p in arr:
                p.mirror_y()

    # ---- layers map ----
    layers = {}
    if polys_winding:
        layers[cfg["winding_layer"]] = polys_winding
    if polys_crossing:
        layers[cfg["crossing_layer"]] = polys_crossing
    if polys_center_tap:
        layers["centertap"] = polys_center_tap
    if polys_via:
        layers[cfg["via_layer"]] = polys_via
    if polys_via2:
        via2_layer = "vias2" if cfg["via_layer"] == "vias1" else "vias1"
        layers[via2_layer] = polys_via2

    # ---- ports ----
    port_x_offset = pxo
    port_marker_y = (-dout / 2.0 - width) if port_side == "bottom" \
        else (dout / 2.0 + width)
    ports = [
        {"name": "P1", "x": -port_x_offset, "y": port_marker_y,
         "layer": cfg["winding_layer"], "role": "signal"},
        {"name": "P2", "x": port_x_offset, "y": port_marker_y,
         "layer": cfg["winding_layer"], "role": "signal"},
    ]
    if center_tap:
        ports.append({"name": "CT", "x": 0.0, "y": port_marker_y,
                      "layer": cfg["winding_layer"], "role": "centertap"})

    return layers, ports


# --------------------------------------------------------------------------- #
# Top-level: buildStackedTransformer (exact port of TS)
# --------------------------------------------------------------------------- #
def build_stacked_transformer(params):
    """Build the full stacked transformer geometry.

    Returns (layers: dict[str, list[Poly]], ports: list[dict]).
    """
    dout = params["dout"]
    n1 = params["n1"]
    n2 = params["n2"]
    sides = params["sides"]
    width = params["width"]
    spacing = params["spacing"]
    center_tap_primary = params["center_tap_primary"]
    center_tap_secondary = params["center_tap_secondary"]
    via_extent = params["via_extent"]
    via_spacing = params["via_spacing"]
    via_width = params["via_width"]
    via_in_metal = params["via_in_metal"]
    port_spacing = params.get("port_spacing", None)

    pi = math.pi
    sqrt2 = math.sqrt(2.0)
    v = width / math.cos(pi / sides)
    s = (spacing + width) / math.cos(pi / sides)
    r1_init = dout / 2.0 / math.cos(pi / sides)
    sep_total = width + spacing + (sqrt2 - 1.0) * (2.0 * spacing + width)

    # Primary (upper metal): winding on "windings_m4", crossings on "windings",
    # vias on "vias3".  Ports at bottom.
    primary_layers, primary_ports = build_winding_polygons({
        "N": n1, "sides": sides, "width": width, "spacing": spacing,
        "Dout": dout, "R1_start": r1_init,
        "center_tap": center_tap_primary,
        "via_extent": via_extent, "via_spacing": via_spacing,
        "via_width": via_width, "via_in_metal": via_in_metal,
        "winding_layer": "windings_m4",
        "crossing_layer": "windings",
        "via_layer": "vias3",
        "port_side": "bottom", "port_spacing": port_spacing,
    })

    # Secondary (lower metal): ports at top (mirrored).
    secondary_layers, secondary_ports = build_winding_polygons({
        "N": n2, "sides": sides, "width": width, "spacing": spacing,
        "Dout": dout, "R1_start": r1_init,
        "center_tap": center_tap_secondary,
        "via_extent": via_extent, "via_spacing": via_spacing,
        "via_width": via_width, "via_in_metal": via_in_metal,
        "winding_layer": "windings_m2",
        "crossing_layer": "crossings_m1",
        "via_layer": "vias2",
        "port_side": "top", "port_spacing": port_spacing,
    })

    # Merge layers
    layers = {}
    for key, polys in primary_layers.items():
        layers.setdefault(key, []).extend(polys)
    for key, polys in secondary_layers.items():
        layers.setdefault(key, []).extend(polys)

    # Merge ports, renaming to primary (P) / secondary (S) terminals.
    ports = []
    for p in primary_ports:
        name = p["name"]
        if name == "P1":
            name = "P+"
        elif name == "P2":
            name = "P-"
        elif name == "CT":
            name = "CT_P"
        ports.append({**p, "name": name})
    for p in secondary_ports:
        name = p["name"]
        if name == "P1":
            name = "S+"
        elif name == "P2":
            name = "S-"
        elif name == "CT":
            name = "CT_S"
        ports.append({**p, "name": name})

    return layers, ports


def is_stacked_transformer_valid(params):
    """Validator mirroring TS isStackedTransformerValid."""
    dout = params["dout"]
    n1 = params["n1"]
    n2 = params["n2"]
    sides = params["sides"]
    width = params["width"]
    spacing = params["spacing"]
    via_extent = params["via_extent"]
    center_tap_primary = params["center_tap_primary"]
    center_tap_secondary = params["center_tap_secondary"]

    tan_a = math.tan(math.pi / sides)
    h = width + spacing + (math.sqrt(2.0) - 1.0) * (2.0 * spacing + width)

    # Center taps not supported — CT routing conflicts with winding metal
    # on intermediate layers.
    if center_tap_primary or center_tap_secondary:
        return False

    for n in (n1, n2):
        if n < 1:
            return False
        q = 2.0 * width + spacing
        d2 = dout / 2.0 - (n - 1) * (spacing + width)
        d1 = dout / 2.0 - (n - 1) * spacing - n * width
        if d1 <= 0:
            return False
        if h / 2.0 + via_extent > d2 * tan_a:
            return False
        if h / 2.0 > d1 * tan_a:
            return False
        if q / 2.0 > dout / 2.0 * tan_a:
            return False
    return True


# --------------------------------------------------------------------------- #
# Drawing into a KLayout cell
# --------------------------------------------------------------------------- #
def draw_stacked_transformer(cell, layout, params):
    """Draw the stacked transformer into ``cell`` (DPoint / µm coordinates)."""
    def _lid(info):
        return layout.layer(info)

    lay_pri_w = _lid(params["layer_primary_winding"])
    lay_pri_c = _lid(params["layer_primary_crossing"])
    lay_pri_v = _lid(params["layer_primary_via"])
    lay_sec_w = _lid(params["layer_secondary_winding"])
    lay_sec_c = _lid(params["layer_secondary_crossing"])
    lay_sec_v = _lid(params["layer_secondary_via"])
    lay_ct = _lid(params["layer_centertap"])

    layers, ports = build_stacked_transformer(params)

    layer_to_index = {
        "windings_m4": lay_pri_w,
        "windings": lay_pri_c,
        "vias3": lay_pri_v,
        "windings_m2": lay_sec_w,
        "crossings_m1": lay_sec_c,
        "vias2": lay_sec_v,
        "vias1": lay_sec_v,   # polysVia2 (center-tap vias) -> 'vias1'
        "centertap": lay_ct,
    }

    for layer_name, polys in layers.items():
        idx = layer_to_index.get(layer_name)
        if idx is None:
            continue
        for p in polys:
            cell.shapes(idx).insert(DSimplePolygon(poly_to_dpoints(p)))

    # Port labels (port layer is a string LayerName -> resolve to index)
    for p in ports:
        idx = layer_to_index.get(p["layer"])
        if idx is None:
            continue
        cell.shapes(idx).insert(
            DText(p["name"], DTrans(DVector(p["x"], p["y"]))))


# --------------------------------------------------------------------------- #
# KLayout PCell declaration
# --------------------------------------------------------------------------- #
class StackedTransformer(pya.PCellDeclarationHelper):
    def __init__(self):
        super(StackedTransformer, self).__init__()

        # ---- Geometry ----
        self.param("dout", self.TypeDouble, "Outer diameter Dout (µm)", default=250.0)
        self.param("sides", self.TypeInt, "Sides (tessellation)", default=8)
        self.param("width", self.TypeDouble, "Trace width (µm)", default=12.0)
        self.param("spacing", self.TypeDouble, "Trace spacing (µm)", default=2.0)

        # ---- Windings ----
        self.param("n1", self.TypeDouble, "Primary turns N1", default=3.0)
        self.param("n2", self.TypeDouble, "Secondary turns N2", default=3.0)

        # ---- Center taps ----
        self.param("center_tap_primary", self.TypeBoolean,
                   "Center tap primary", default=False)
        self.param("center_tap_secondary", self.TypeBoolean,
                   "Center tap secondary", default=False)

        # ---- Vias ----
        self.param("via_extent", self.TypeDouble, "Via extent (µm)", default=8.0)
        self.param("via_spacing", self.TypeDouble, "Via spacing (µm)", default=0.8)
        self.param("via_width", self.TypeDouble, "Via width (µm)", default=1.0)
        self.param("via_in_metal", self.TypeDouble, "Via in metal margin (µm)",
                   default=0.45)

        # ---- Ports ----
        self.param("port_spacing", self.TypeDouble, "Port spacing (µm, 0=auto)",
                   default=0.0)

        # ---- Layer map (sky130 4-metal defaults) ----
        self.param("layer_primary_winding", self.TypeLayer,
                   "Primary winding (windings_m4)", default=pya.LayerInfo(72, 0))
        self.param("layer_primary_crossing", self.TypeLayer,
                   "Primary crossings (windings)", default=pya.LayerInfo(71, 0))
        self.param("layer_primary_via", self.TypeLayer,
                   "Primary vias (vias3)", default=pya.LayerInfo(71, 44))
        self.param("layer_secondary_winding", self.TypeLayer,
                   "Secondary winding (windings_m2)", default=pya.LayerInfo(70, 0))
        self.param("layer_secondary_crossing", self.TypeLayer,
                   "Secondary crossings (crossings_m1)", default=pya.LayerInfo(68, 0))
        self.param("layer_secondary_via", self.TypeLayer,
                   "Secondary vias (vias2)", default=pya.LayerInfo(69, 44))
        self.param("layer_centertap", self.TypeLayer,
                   "Center tap", default=pya.LayerInfo(68, 0))

    def produce_impl(self):
        params = self._params_dict()
        if not is_stacked_transformer_valid(params):
            return  # invalid geometry -> empty cell
        draw_stacked_transformer(self.cell, self.layout, params)

    def _params_dict(self):
        ps = self.port_spacing if self.port_spacing and self.port_spacing > 0 else None
        return {
            "dout": self.dout, "n1": self.n1, "n2": self.n2, "sides": self.sides,
            "width": self.width, "spacing": self.spacing,
            "center_tap_primary": bool(self.center_tap_primary),
            "center_tap_secondary": bool(self.center_tap_secondary),
            "via_extent": self.via_extent, "via_spacing": self.via_spacing,
            "via_width": self.via_width, "via_in_metal": self.via_in_metal,
            "port_spacing": ps,
            "layer_primary_winding": self.layer_primary_winding,
            "layer_primary_crossing": self.layer_primary_crossing,
            "layer_primary_via": self.layer_primary_via,
            "layer_secondary_winding": self.layer_secondary_winding,
            "layer_secondary_crossing": self.layer_secondary_crossing,
            "layer_secondary_via": self.layer_secondary_via,
            "layer_centertap": self.layer_centertap,
        }


# --------------------------------------------------------------------------- #
# Standalone exporter (GDS + JSON)
# --------------------------------------------------------------------------- #
class _Params(object):
    pass


def build_params():
    P = _Params()
    P.dout = 250.0
    P.sides = 8
    P.width = 12.0
    P.spacing = 2.0
    P.n1 = 3.0
    P.n2 = 3.0
    P.center_tap_primary = False
    P.center_tap_secondary = False
    P.via_extent = 8.0
    P.via_spacing = 0.8
    P.via_width = 1.0
    P.via_in_metal = 0.45
    P.port_spacing = None  # auto (= spacing)
    P.layer_primary_winding = pya.LayerInfo(72, 0)
    P.layer_primary_crossing = pya.LayerInfo(71, 0)
    P.layer_primary_via = pya.LayerInfo(71, 44)
    P.layer_secondary_winding = pya.LayerInfo(70, 0)
    P.layer_secondary_crossing = pya.LayerInfo(68, 0)
    P.layer_secondary_via = pya.LayerInfo(69, 44)
    P.layer_centertap = pya.LayerInfo(68, 0)
    return P


def params_from_obj(P):
    return {
        "dout": P.dout, "n1": P.n1, "n2": P.n2, "sides": P.sides,
        "width": P.width, "spacing": P.spacing,
        "center_tap_primary": bool(P.center_tap_primary),
        "center_tap_secondary": bool(P.center_tap_secondary),
        "via_extent": P.via_extent, "via_spacing": P.via_spacing,
        "via_width": P.via_width, "via_in_metal": P.via_in_metal,
        "port_spacing": P.port_spacing,
        "layer_primary_winding": P.layer_primary_winding,
        "layer_primary_crossing": P.layer_primary_crossing,
        "layer_primary_via": P.layer_primary_via,
        "layer_secondary_winding": P.layer_secondary_winding,
        "layer_secondary_crossing": P.layer_secondary_crossing,
        "layer_secondary_via": P.layer_secondary_via,
        "layer_centertap": P.layer_centertap,
    }


def main(argv):
    out_gds = "stacked_transformer.gds"
    out_json = "stacked_transformer.json"
    if len(argv) > 1:
        out_gds = argv[1]
    if len(argv) > 2:
        out_json = argv[2]

    P = build_params()
    params = params_from_obj(P)

    if not is_stacked_transformer_valid(params):
        print("ERROR: default parameters fail the RapidPassives validator.")
        return 1

    layout = pya.Layout()
    layout.dbu = 0.001  # 1 nm
    top = layout.create_cell("TOP")
    draw_stacked_transformer(top, layout, params)

    layout.write(out_gds)

    layers, ports = build_stacked_transformer(params)
    layer_summary = {}
    for name, polys in layers.items():
        layer_summary[name] = len(polys)

    # Port layers are now string LayerNames -> fully JSON-serializable
    ports_json = ports

    summary = {
        "generator": "stacked-transformer",
        "source": "https://rapidpassives.org/generator/stacked-transformer",
        "reference": (
            "https://github.com/milanofthe/rapidpassives/blob/main/"
            "web/src/lib/geometry/stacked_transformer.ts"
        ),
        "units": "µm",
        "parameters": {
            "dout": P.dout,
            "n1_primary_turns": P.n1,
            "n2_secondary_turns": P.n2,
            "sides": P.sides,
            "width": P.width,
            "spacing": P.spacing,
            "center_tap_primary": P.center_tap_primary,
            "center_tap_secondary": P.center_tap_secondary,
            "via_extent": P.via_extent,
            "via_spacing": P.via_spacing,
            "via_width": P.via_width,
            "via_in_metal": P.via_in_metal,
            "port_spacing": "auto (= spacing)" if P.port_spacing is None else P.port_spacing,
        },
        "layers": {
            "primary_winding_windings_m4": [P.layer_primary_winding.layer, P.layer_primary_winding.datatype],
            "primary_crossing_windings": [P.layer_primary_crossing.layer, P.layer_primary_crossing.datatype],
            "primary_via_vias3": [P.layer_primary_via.layer, P.layer_primary_via.datatype],
            "secondary_winding_windings_m2": [P.layer_secondary_winding.layer, P.layer_secondary_winding.datatype],
            "secondary_crossing_crossings_m1": [P.layer_secondary_crossing.layer, P.layer_secondary_crossing.datatype],
            "secondary_via_vias2": [P.layer_secondary_via.layer, P.layer_secondary_via.datatype],
            "centertap": [P.layer_centertap.layer, P.layer_centertap.datatype],
        },
        "polygon_counts_per_layer": layer_summary,
        "ports": ports_json,
        "gds": out_gds,
        "notes": [
            "Exact port of the RapidPassives stacked-transformer TypeScript model "
            "(buildStackedTransformer / buildWindingPolygons / routingGeometric45 / viaGrid).",
            "Primary winding on primary_winding (sky130 met5), crossings below, vias between; "
            "secondary winding on secondary_winding (sky130 met3), crossings below, vias between.",
            "Symmetric differential terminals: P+, P- (primary), S+, S- (secondary), plus CT_P/CT_S.",
            "Center taps are rejected by the RapidPassives validator (CT routing conflicts with "
            "winding metal on intermediate layers) and default to OFF.",
            "Layer numbers are sky130 4-metal defaults — remap to your PDK before tapeout.",
        ],
    }
    with open(out_json, "w") as f:
        json.dump(summary, f, indent=2)

    print("Wrote %s" % out_gds)
    print("Wrote %s" % out_json)
    print("polygon counts per layer:", layer_summary)
    print("ports:", [p["name"] for p in ports])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
