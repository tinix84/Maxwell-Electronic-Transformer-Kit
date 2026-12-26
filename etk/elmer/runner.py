# --------------------------------------------------------------------------
# Derived from the "Electronic Transformer Kit" (ANSYS Maxwell R16.1-2015.1).
# Copyright (c) 2015 by ANSYS Inc.  All rights reserved.
#
# This source file may be used and distributed without restriction
# provided that this copyright statement is not removed from the file
# and that any derivative work contains this copyright notice.
#
# ANSYS Incorporation makes no warranty of any kind with regard to the
# use of this Software, either expressed or implied, including, but not
# limited to the fitness for a particular purpose.
#
# This derivative work is not made, reviewed or endorsed by ANSYS.
# --------------------------------------------------------------------------
"""Find and run ElmerGrid and ElmerSolver through pyelmer, and check the outcome."""

from __future__ import annotations

import glob
import os
import re
import shutil
from pathlib import Path

from pyelmer import execute


class ElmerError(RuntimeError):
    pass


def find(program: str, elmer_dir=None) -> str:
    """Path of an Elmer executable.

    ``elmer_dir`` is binding if given; otherwise $ELMER_HOME, PATH and the usual
    Windows folder are searched.
    """
    exe = program + (".exe" if os.name == "nt" else "")
    root = elmer_dir or os.environ.get("ELMER_HOME")
    if root:
        for candidate in (Path(root) / "bin" / exe, Path(root) / exe):
            if candidate.is_file():
                return str(candidate)
    if elmer_dir:
        raise ElmerError(f"{program} not found in {elmer_dir}")
    found = shutil.which(program)
    if found:
        return found
    installed = sorted(glob.glob(f"C:/Program Files/Elmer*/bin/{exe}"))
    if installed:
        return installed[-1]
    raise ElmerError(f"{program} not found. Install Elmer, then set ELMER_HOME or pass --elmer <folder>.")


def _tail(log: Path, n=15) -> str:
    return "\n".join(log.read_text(errors="replace").splitlines()[-n:]) if log.exists() else "(no log)"


def convert_mesh(msh: Path, elmer_dir=None) -> None:
    """case.msh -> folder case/ with mesh.header, mesh.nodes, ..."""
    out = msh.parent / msh.stem
    shutil.rmtree(out, ignore_errors=True)
    execute.run_elmer_grid(str(msh.parent), msh.name, find("ElmerGrid", elmer_dir), keep_mesh_dir=True)
    if not (out / "mesh.header").is_file():
        raise ElmerError(f"ElmerGrid failed:\n{_tail(msh.parent / 'elmergrid.log')}")


def solve(folder: Path, elmer_dir=None) -> list[Path]:
    """Run case.sif in ``folder`` and return the field files, one per excitation."""
    from .case import FIELD_FILE

    folder = Path(folder)
    for old in folder.glob(f"**/{FIELD_FILE}_t*.vtu"):
        old.unlink()
    execute.run_elmer_solver(str(folder), find("ElmerSolver", elmer_dir))
    log = folder / "elmersolver.log"
    text = log.read_text(errors="replace")
    # Elmer only prints MUMPS errors, continues with a zero field and "finishes".
    mumps = re.search(r"ERROR RETURN \*\* FROM \w*MUMPS\s+INFO\(1\)=\s*(-?\d+)", text)
    if mumps:
        reason = {"-13": "out of memory", "-9": "work space too small", "-8": "work space too small"}.get(mumps[1], "")
        raise ElmerError(f"the MUMPS solver failed in {folder} (code {mumps[1]} {reason}). "
                         "Use larger element sizes or a computer with more memory.")
    if "ERROR::" in text:
        raise ElmerError(f"ElmerSolver failed in {folder}:\n{_tail(log)}")
    if "ELMER SOLVER FINISHED" not in text:
        raise ElmerError(f"ElmerSolver was stopped in {folder}, probably for lack of memory. Last output:\n{_tail(log, 5)}")
    return sorted(folder.glob(f"**/{FIELD_FILE}_t*.vtu"))
