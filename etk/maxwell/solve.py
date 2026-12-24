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
"""Maxwell backend: writes a job script, runs it in Electronics Desktop, reads the matrix.

The geometry comes from the kit's own core scripts (CoreUDM/CoreTypes), which must
be in the Maxwell library.  All other data come from the same design file and the
same tables that the Elmer backend uses.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import circuit, library, rules
from ..model import Design
from ..options import RunOptions
from ..report import Result
from ..rules import Turn
from ..tabfile import format_frequency

JOB_FILE, RESULT_FILE = "maxwell_job.py", "maxwell_result.json"
MAXWELL_METALS = {"copper": 5.8e7, "aluminum": 3.8e7}  # Maxwell's own material library


class MaxwellError(RuntimeError):
    pass


@dataclass
class MaxwellOptions:
    executable: str | None = None  # ansysedt.exe; None: search
    non_graphical: bool = False  # needs 2019 R1 or later
    prepare_only: bool = False  # write the job script, do not start Maxwell
    read_only: bool = False  # read the result of an earlier or remote run
    solve: bool = True  # False: build the project without solving it


def find(executable=None) -> str:
    """ansysedt: argument, $ETK_ANSYSEDT, then the newest $ANSYSEM_ROOT<version>."""
    explicit = executable or os.environ.get("ETK_ANSYSEDT")
    if explicit:
        if not Path(explicit).is_file():
            raise MaxwellError(f"Maxwell executable not found: {explicit}")
        return str(explicit)
    roots = {int(m[1]): Path(v) for k, v in os.environ.items() if (m := re.fullmatch(r"ANSYSEM_ROOT(\d+)", k))}
    for version in sorted(roots, reverse=True):
        for name in ("ansysedt.exe", "ansysedt", "Maxwell/maxwell.exe", "maxwell.exe"):
            if (roots[version] / name).is_file():
                return str(roots[version] / name)
    raise MaxwellError("Maxwell not found. Pass --maxwell <ansysedt.exe>, or use --prepare to write the job script "
                       "and run it on a computer with Maxwell.")


def _number(v: float) -> str:
    return f"{v:.10g}"


def parameters(design: Design) -> str:
    """CoreUDM_defprops.txt, the input of the kit's core scripts, in mm."""
    if design.segment_angle != int(design.segment_angle):
        raise ValueError("Maxwell's core scripts need a whole number of degrees as segmentation angle")
    w = design.winding
    lines = [str(int(design.segment_angle)), "mm", "\t".join(_number(d) for d in design.dims)]
    if design.gap_location:
        lines += ["AgStatus\t1", str(design.gap_location), _number(design.gap)]
    else:
        lines.append("AgStatus\t0")
    lines += ["WdgStatus\t1", str(len(w.layers)), _number(w.layer_spacing), _number(w.top_margin),
              _number(w.side_margin), _number(w.bobbin_thickness), f"DrawBobbin\t{int(w.draw_bobbin)}",
              f"WdgType\t{1 if w.arrangement == 'topdown' else 2}", f"CondType\t{2 if w.layers[0].is_round else 1}"]
    for n, l in enumerate(w.layers, 1):
        values = ([_number(l.width), str(l.turns), _number(l.insulation), str(l.segments)] if l.is_round else
                  [_number(l.width), _number(l.height), str(l.turns), _number(l.insulation)])
        lines.append("\t".join([f"Layer_{n}", *values]))
    return "\n".join(lines) + "\n"


def _source(turn: Turn, design: Design) -> str:
    side = "Primary" if turn.layer in design.analysis.primary else "Secondary"
    return turn.name.replace("Layer", side) + "_Section1"


def _setups(design: Design, common: RunOptions) -> list[dict]:
    """One setup with the sweep of the file, or one per frequency chosen by the user."""
    a = design.analysis
    if common.frequencies is not None:
        if not common.frequencies:
            raise ValueError("--static is available for Elmer only; the kit's Maxwell model is an eddy current model")
        return [{"name": f"Setup{k}", "frequency": format_frequency(f), "sweep": None}
                for k, f in enumerate(common.resolve_frequencies(design), 1)]
    s = a.sweep
    sweep = s and {"scale": s.scale, "start": format_frequency(s.start), "stop": format_frequency(s.stop), "count": s.count}
    return [{"name": "Setup1", "frequency": format_frequency(a.frequency), "sweep": sweep}]


def job(design: Design, common: RunOptions, solve_it: bool = True) -> dict:
    """Everything the script inside Maxwell needs."""
    a = design.analysis
    material = library.load_core_material(a.core_material)
    sigma = library.coil_conductivity(a.coil_material)
    changed = sigma != MAXWELL_METALS.get(a.coil_material)
    turns = rules.layout(design)
    udm = f"UDM{design.core_type}Core.py"
    text = (library.data_dir() / "CoreTypes" / udm).read_bytes().replace(b"\r", b"")
    return {
        "udm": udm,
        "udm_checksum": sum(text),
        "defprops": parameters(design),
        "turns": [{"object": t.name, "source": _source(t, design), "primary": t.layer in a.primary} for t in turns],
        "groups": [{"name": g.name, "branches": g.branches,
                    "sources": [_source(t, design) for n in g.layers for t in turns if t.layer == n]} for g in a.groups],
        "core_material": {
            "name": f"Material_{material.name}",
            "permeability": [[float(f), float(mu)] for f, mu in zip(material.frequency, material.mu_r)],
            "conductivity": material.conductivity,
            "loss": None if material.cm is None else [material.cm, material.x, material.y],
            "density": material.density,
        },
        # Maxwell's own metal, unless CommonSettings.tab asks for another conductivity.
        "coil_material": {"name": f"Coil_{a.coil_material}" if changed else a.coil_material,
                          "conductivity": sigma if changed else None},
        "padding_percent": _number(100 * library.region_padding()),
        "mesh_length": f"{_number(library.mesh_length(design))}mm",
        "max_passes": common.passes(design),
        "percent_error": 100 * common.tolerance(design),
        "setups": _setups(design, common),
        "solve": solve_it,
    }


def write_job(data: dict, folder: Path) -> Path:
    script = (Path(__file__).parent / "aedt_script.py").read_text(encoding="utf-8")
    # JSON text inside the script: Python 2 and 3 read it the same way.
    text = json.dumps({**data, "folder": str(folder.resolve())}).replace("\\", "\\\\").replace("'", "\\'")
    path = folder / JOB_FILE
    path.write_text(f"import json\n\nJOB = json.loads('{text}')\n\n" + script, encoding="ascii")
    return path


_PREFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "meg": 1e6, "M": 1e6, "G": 1e9}


def _scale(unit: str, base: str) -> float:
    m = re.fullmatch(rf"(meg|[fpnumkMG]?)(?:{base})", unit, re.IGNORECASE if base == "ohm" else 0)
    if not m:
        raise MaxwellError(f"unexpected unit '{unit}' in the Maxwell result")
    return _PREFIX[m[1]]


def read(design: Design, folder: Path) -> tuple[Result, dict]:
    """Result of maxwell_result.json in the common form."""
    raw = json.loads((folder / RESULT_FILE).read_text(encoding="utf-8"))
    if raw["status"] != "done":
        raise MaxwellError(f"the Maxwell run ended with status '{raw['status']}': " + "; ".join(raw["messages"]))
    turns = rules.layout(design)
    a = design.analysis
    groups = a.all_groups()
    names = [_source(t, design) for t in turns]
    sign = np.array([1.0 if t.layer in a.primary else -1.0 for t in turns])  # the kit reverses the secondary
    parts = circuit.branches(design, turns, groups)
    notes = list(raw["messages"])
    labels = [t.name for t in turns]
    entries = {q["a"] for q in raw["matrix"]} | {q["b"] for q in raw["matrix"]}
    if not entries <= set(names):
        # This version lists the winding groups only; they take the place of the turns.
        by_name = {g.name: k for k, g in enumerate(groups)}
        if not entries <= set(by_name):
            raise MaxwellError(f"unknown matrix entries: {', '.join(sorted(entries - set(by_name))[:4])}")
        names = [g.name for g in groups]
        sign = np.array([1.0 if set(g.layers) <= set(a.primary) else -1.0 for g in groups])
        labels = names
        parts = [[[k]] for k in range(len(groups))]
        notes.append("Maxwell returned the matrix of the winding groups, not of the single turns")
    index = {n: k for k, n in enumerate(names)}
    tables: dict[float, dict] = {}
    for q in raw["matrix"]:
        f_scale, scale = _scale(q["frequency_unit"], "Hz"), _scale(q["unit"], "H" if q["quantity"] == "L" else "ohm")
        i, k = index[q["a"]], index[q["b"]]
        for f, v in zip(q["frequency"], q["values"]):
            m = tables.setdefault(float(f"{f * f_scale:.9g}"), {})
            m = m.setdefault(q["quantity"], np.full((len(names),) * 2, np.nan))
            m[i, k] = m[k, i] = v * scale * sign[i] * sign[k]
    matrices = []
    for f in sorted(tables):
        l, r = (tables[f].get(q, np.array([np.nan])) for q in "LR")
        if np.isnan(l).any() or np.isnan(r).any():
            raise MaxwellError(f"the matrix at {f:g} Hz is incomplete")
        if (l[0] * l[0, 0] < 0).any():  # turns around one leg always couple with the same sign
            raise MaxwellError("the mutual inductances have an unexpected sign; check the reference directions in Maxwell")
        matrices.append(circuit.TurnMatrix(f, r, l))
    details = {"maxwell": {"version": raw.get("version"), "project": str(folder / "TransformerDesign.aedt")}}
    return Result("maxwell", design, labels, [g.name for g in groups], parts, matrices, notes, details), raw


def check(design: Design, common: RunOptions, options: MaxwellOptions) -> None:
    """Raise what would stop the run later."""
    rules.check_dimensions(design)
    job(design, common)
    if not options.prepare_only and not options.read_only:
        find(options.executable)


def solve(design: Design, folder, common: RunOptions, options: MaxwellOptions, log=print) -> Result | None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if not options.read_only:
        for problem in rules.fit_problems(design):
            log(f"note: winding does not fit the core: {problem}")
        script = write_job(job(design, common, options.solve), folder)
        if options.prepare_only:
            log(f"job script written: {script}")
            log(f"run it in Maxwell with Tools > Run Script, put {RESULT_FILE} into {folder}, then use --read")
            return None
        (folder / RESULT_FILE).unlink(missing_ok=True)
        mode = ["-features=beta", "-ng"] if options.non_graphical else []
        command = [find(options.executable), *mode, "-runscriptandexit", str(script.resolve())]
        log("starting " + subprocess.list2cmdline(command))
        code = subprocess.run(command, cwd=folder).returncode
        if not (folder / RESULT_FILE).is_file():
            raise MaxwellError(f"Maxwell ended (code {code}) without a result; open {script} with Tools > Run Script to see why")
    elif not (folder / RESULT_FILE).is_file():
        raise MaxwellError(f"{folder / RESULT_FILE} not found")
    if not options.solve and not options.read_only:
        raw = json.loads((folder / RESULT_FILE).read_text(encoding="utf-8"))
        if raw["status"] != "prepared":
            raise MaxwellError("; ".join(raw["messages"]) or raw["status"])
        log(f"Maxwell project written to {folder}, not solved")
        return None
    result, _ = read(design, folder)
    for n in result.notes:
        log(f"note: {n}")
    for m in result.matrices:
        z = circuit.equal_sharing(m.l, result.parts), circuit.equal_sharing(m.r, result.parts)
        log(f"{m.frequency:g} Hz: " + ", ".join(f"L_{n} = {z[0][i, i]:.5g} H, R_{n} = {z[1][i, i]:.4g} ohm"
                                                for i, n in enumerate(result.groups)))
    return result
