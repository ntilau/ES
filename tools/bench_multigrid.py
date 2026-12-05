#!/usr/bin/env python3
"""Benchmark the direct and p-multigrid iterative solves on a 3D model.

The mesh and the TFE-reduced system are assembled once per polynomial order
with ``solve=False``; both solvers are then applied to the same operator so
the timing columns differ only by the solver.

Example::

    python tools/bench_multigrid.py --model data/WR90.poly --freq 1e10 \\
        --orders 2 3 4 --tol 1e-8
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fes.core.assemblers import assemble_em_e_fd  # noqa: E402
from fes.core.assemblers.em_e_fd import _full_symmetric  # noqa: E402
from fes.core.multigrid import (  # noqa: E402
    SolverOptions,
    nested_level_indices,
    solve_linear_system,
)
from fes.mesh.mesh3d import mesh3d_from_poly  # noqa: E402


def _sparams(solution, wpn: int, power: float) -> np.ndarray:
    block = solution[:wpn, :]
    return (block - np.eye(wpn)) * np.sqrt(power)


def bench_order(mesh, model: str, freq: float, order: int, args) -> dict:
    started = time.perf_counter()
    system = assemble_em_e_fd(mesh, freq, order, solve=False)
    assembly = time.perf_counter() - started
    matrix = _full_symmetric(system.A)
    wpn = int(system.wave_ports_num)
    levels = nested_level_indices(
        mesh, order, system.nonwave_ids, kind="vector", port_count=wpn
    )

    row = {
        "order": int(order),
        "model": model,
        "size": int(matrix.shape[0]),
        "levels": [int(level.size) for level in levels],
        "assembly_seconds": round(assembly, 3),
        "direct_seconds": None,
        "mg_seconds": None,
        "speedup": None,
        "iterations": None,
        "residual": None,
        "converged": None,
        "used_direct": None,
        "max_delta_s": None,
    }

    direct_solution = None
    if not args.no_direct:
        started = time.perf_counter()
        direct_solution, _ = solve_linear_system(matrix, system.B, opts=None)
        row["direct_seconds"] = round(time.perf_counter() - started, 3)

    options = SolverOptions(
        method="gmres",
        preconditioner="mg",
        tol=args.tol,
        restart=args.restart,
        min_dof=args.mg_min_dof,
        damping=args.damping,
        pre_sweeps=args.sweeps,
        post_sweeps=args.sweeps,
    )
    started = time.perf_counter()
    solution, stats = solve_linear_system(
        matrix, system.B, levels=levels, opts=options
    )
    row["mg_seconds"] = round(time.perf_counter() - started, 3)
    for key in ("iterations", "residual", "converged", "used_direct"):
        row[key] = stats[key]
    if row["direct_seconds"] and row["mg_seconds"]:
        row["speedup"] = round(row["direct_seconds"] / row["mg_seconds"], 2)
    if direct_solution is not None:
        difference = _sparams(solution, wpn, system.power) - _sparams(
            direct_solution, wpn, system.power
        )
        row["max_delta_s"] = float(np.max(np.abs(difference)))
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=str(ROOT / "data" / "WR90.poly"))
    parser.add_argument("--freq", type=float, default=1e10)
    parser.add_argument("--orders", type=int, nargs="+", default=[2, 3, 4])
    parser.add_argument("--tol", type=float, default=1e-8)
    parser.add_argument("--restart", type=int, default=100)
    parser.add_argument("--damping", type=float, default=0.4)
    parser.add_argument("--sweeps", type=int, default=2)
    parser.add_argument("--mg-min-dof", type=int, default=0)
    parser.add_argument("--no-direct", action="store_true")
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)

    mesh = mesh3d_from_poly(args.model)
    mesh.build_topology()
    rows = [
        bench_order(mesh, Path(args.model).name, args.freq, order, args)
        for order in args.orders
    ]

    header = (
        f"{'p':>2} {'size':>8} {'levels':>22} {'assembly':>9} "
        f"{'direct':>9} {'mg':>9} {'speedup':>8} {'iters':>6} "
        f"{'residual':>10} {'max|dS|':>10} {'used_direct':>11}"
    )
    print(header)
    print("-" * len(header))
    for row in rows:
        print(
            f"{row['order']:>2} {row['size']:>8} "
            f"{str(row['levels']):>22} {row['assembly_seconds']:>9.2f} "
            f"{_fmt(row['direct_seconds']):>9} {_fmt(row['mg_seconds']):>9} "
            f"{_fmt(row['speedup']):>8} {_fmt(row['iterations']):>6} "
            f"{_fmt(row['residual'], 2):>10} "
            f"{_fmt(row['max_delta_s'], 2):>10} "
            f"{str(row['used_direct']):>11}"
        )

    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2) + "\n")
        print(f"wrote {args.json}")
    return 0


def _fmt(value, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
