"""Saved sets on disk: find them, correct their details, discard and restore them.

The tracker saves each set to ``<sets_dir>/<lift>/<start time>.csv``. After a
set the lifter may fix a typo in the weight or reps, add how hard the set
felt, or throw the set away (a false start). Those all happen here.

Discarding doesn't delete anything: the file is renamed to ``.csv.discarded``,
so it drops out of every list but an Undo can bring it straight back.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from rpecalc.recording import (
    MAX_REPS,
    MAX_WEIGHT_KG,
    is_valid_rpe,
    load_recording,
    read_set_details,
    save_recording,
)

DISCARDED_SUFFIX = ".discarded"

# "2026-12-12_16-48-33.csv", or "...-2.csv" when two sets start in the same second.
SET_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:-(\d+))?\.csv$")


class SetNotFound(LookupError):
    """No saved set with that lift and name."""


def set_path(sets_dir: Path, lift: str, name: str) -> Path:
    """The file for a saved set. Raises SetNotFound for a malformed name.

    Checking the name against SET_NAME also stops a request reaching any
    file outside the sets folder (no "../" tricks).
    """
    if not SET_NAME.match(name) or not lift.isalpha():
        raise SetNotFound(name)
    return sets_dir / lift / name


def _sort_key(path: Path) -> tuple[str, int]:
    match = SET_NAME.match(path.name)
    return (match.group(1), int(match.group(2) or 1)) if match else ("", 0)


def list_sets(sets_dir: Path, lift: str) -> list[Path]:
    """Saved (not discarded) sets for one lift, oldest first."""
    folder = sets_dir / lift
    if not folder.is_dir():
        return []
    paths = [p for p in folder.glob("*.csv") if SET_NAME.match(p.name)]
    return sorted(paths, key=_sort_key)


def latest_set(sets_dir: Path, lift: str) -> Path | None:
    sets = list_sets(sets_dir, lift)
    return sets[-1] if sets else None


def update_set(
    path: Path,
    *,
    weight_kg: float | None = None,
    reps: int | None = None,
    reported_rpe: float | None = None,
    clear_rpe: bool = False,
) -> dict:
    """Change a saved set's details and return them. Only given values change.

    Raises SetNotFound if the set doesn't exist, ValueError for a bad value.
    """
    if not path.is_file():
        raise SetNotFound(path.name)
    if weight_kg is not None and not 0 < weight_kg <= MAX_WEIGHT_KG:
        raise ValueError(f"Weight must be between 0 and {MAX_WEIGHT_KG:g} kg.")
    if reps is not None and not 1 <= reps <= MAX_REPS:
        raise ValueError(f"Reps must be between 1 and {MAX_REPS}.")
    if reported_rpe is not None and not is_valid_rpe(reported_rpe):
        raise ValueError("RPE must be between 1 and 10, in half points.")

    recording = load_recording(path)
    changes = {}
    if weight_kg is not None:
        changes["weight_kg"] = weight_kg
    if reps is not None:
        changes["reps"] = reps
    if reported_rpe is not None:
        changes["reported_rpe"] = reported_rpe
    if clear_rpe:
        changes["reported_rpe"] = None
    if changes:
        # Write to a temporary file, then swap it in, so a power cut halfway
        # through can't leave a half-written set behind.
        temp = path.with_name(path.name + ".tmp")
        save_recording(replace(recording, **changes), temp)
        temp.replace(path)
    return read_set_details(path)


def discard_set(path: Path) -> None:
    """Hide a set from everything (it can be restored)."""
    if not path.is_file():
        raise SetNotFound(path.name)
    path.replace(path.with_name(path.name + DISCARDED_SUFFIX))


def restore_set(path: Path) -> None:
    """Undo discard_set."""
    discarded = path.with_name(path.name + DISCARDED_SUFFIX)
    if not discarded.is_file():
        raise SetNotFound(path.name)
    if path.exists():
        raise FileExistsError(path.name)
    discarded.replace(path)
