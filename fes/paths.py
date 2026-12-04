"""Filesystem locations for models, and optional native tools.

The package is normally used from a source checkout, where ``data/`` sits one
level above this file.  Installed copies can point at a model directory with
``FES_DATA``; native mesh generators can be overridden with ``FES_TRIANGLE`` and
``FES_TETGEN_LIB``.
"""

from __future__ import annotations

import os
from pathlib import Path

_THIS = Path(__file__).resolve()


def repo_root() -> Path:
    """Return the repository root, or the current directory if installed."""
    override = os.environ.get("FES_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    for parent in _THIS.parents:
        if (parent / "data").is_dir() and (parent / "fes").is_dir():
            return parent
    return Path.cwd().resolve()


def data_dir() -> Path:
    """Return the directory containing the shared ``.poly`` models.

    Resolution order: ``FES_DATA``, ``<repo>/data``, ``<cwd>/data``, ``<cwd>``.
    """
    override = os.environ.get("FES_DATA")
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"FES_DATA does not name a directory: {path}")
        return path

    candidates = [repo_root() / "data", Path.cwd() / "data", Path.cwd()]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    return repo_root() / "data"


_MESH_SUFFIXES = (".poly", ".tet", ".hfss")
#: ``.hfss`` projects are directories whose ``<name>.hfss`` file (plus the
#: ``current.pnt/.fac/.hyd`` mesh beside it) is read by :mod:`fes.mesh.io_hfss`.


def model_path(name: str, data: Path | str | None = None) -> Path:
    """Resolve a model name (with or without ``.poly``/``.tet``) to an existing file.

    Absolute and existing relative paths are accepted unchanged; bare names are
    looked up in the data directory.  A name that matches a *directory* in the
    data directory resolves to a mesh file inside it (``.tet`` preferred over
    ``.poly``), which is how CST projects ship: ``<project>/<project>.tet``
    alongside ``bc<project>.tet``.
    """
    raw = Path(name).expanduser()
    if raw.is_file():
        return raw.resolve()

    if raw.suffix in _MESH_SUFFIXES:
        candidates = [raw]
    elif raw.is_dir():
        return _mesh_in_dir(raw)
    else:
        candidates = [raw.with_suffix(suffix) for suffix in _MESH_SUFFIXES]

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    base = Path(data) if data is not None else data_dir()
    stem = raw.stem if raw.suffix in _MESH_SUFFIXES else raw.name
    for suffix in _MESH_SUFFIXES:
        candidate = base / (stem + suffix)
        if candidate.is_file():
            return candidate.resolve()

    dir_candidate = base / raw.name
    if dir_candidate.is_dir():
        return _mesh_in_dir(dir_candidate)

    raise FileNotFoundError(
        f"Model {name!r} not found; looked for {dir_candidate}[.poly/.tet]. "
        "Use `fes models` to list available models or set FES_DATA."
    )


def _mesh_in_dir(directory: Path) -> Path:
    """Return a mesh file inside *directory* (``.tet`` preferred over ``.poly``)."""
    for suffix in _MESH_SUFFIXES:
        matches = sorted(
            child for child in directory.glob(f"*{suffix}") if child.is_file()
        )
        if matches:
            return matches[0].resolve()
    raise FileNotFoundError(
        f"Directory {directory} contains no {_MESH_SUFFIXES} mesh file"
    )


def list_models(data: Path | str | None = None) -> list[str]:
    """Return model stems in *data*, sorted.

    Includes top-level ``.poly``/``.tet`` files and directories that contain a
    mesh file (e.g. CST project directories).
    """
    base = Path(data) if data is not None else data_dir()
    names = {p.stem for p in base.glob("*.poly")} | {
        p.stem for p in base.glob("*.tet")
    }
    for child in sorted(base.iterdir()):
        if child.is_dir() and any(
            matched.is_file()
            for suffix in _MESH_SUFFIXES
            for matched in child.glob(f"*{suffix}")
        ):
            names.add(child.name)
    return sorted(names)
