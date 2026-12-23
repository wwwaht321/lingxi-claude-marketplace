"""Allocate recalculation scratch files for task-level cleanup by the caller."""

import tempfile
from pathlib import Path


def new_recalc_temp_file(workbook, *, prefix, suffix):
    directory = Path(workbook).resolve().parent / ".xlsx-recalc"
    # Inherit the task directory ACL instead of creating a private temp directory.
    directory.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=prefix, suffix=suffix, dir=directory, delete=False) as handle:
        return Path(handle.name)
