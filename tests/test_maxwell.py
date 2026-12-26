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
"""The Maxwell backend, without Maxwell.

The job script runs in IronPython against a stand-in for oDesktop.  Its calls
are compared with those of the kit's own dialog script, and the results go
through the reader.  Nothing here shows how a real Maxwell reacts.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from etk import RunOptions, circuit, library, rules, run, tabfile
from etk.maxwell import solve as maxwell
from etk.report import Result, compare, terminal_table

sys.path.insert(0, str(Path(__file__).parent / "original"))
import ironpython  # noqa: E402

ROOT = library.data_dir().parent
DEMOS = ["Demo_Planar", "Demo_WireWound"]
FREQUENCIES = [1e3, 1e5]


def demo(name):
    return tabfile.load(library.data_dir() / f"{name}.tab")


def turn_matrices(d):
    """Arbitrary but physically consistent R and L of all turns, in ohm and henry."""
    n = len(rules.layout(d))
    rng = np.random.default_rng(1)
    out = []
    for k, f in enumerate(FREQUENCIES):
        a, b = rng.random((2, n, n))
        out.append(circuit.TurnMatrix(f, 1e-3 * (a @ a.T / n + k * np.eye(n)), 1e-6 * (5 + b @ b.T / n)))
    return out


def answers(d, category="EddyCurrent", prefix="Matrix1.", groups_only=False):
    """What the stand-in returns: Maxwell's sign convention and units."""
    turns, a = rules.layout(d), d.analysis
    names = [maxwell._source(t, d) for t in turns]
    sign = [1 if t.layer in a.primary else -1 for t in turns]
    matrices = turn_matrices(d)
    values = {}
    if groups_only:
        parts = circuit.branches(d, turns, a.all_groups())
        names = [g.name for g in a.all_groups()]
        sign = [1 if g.layers[0] in a.primary else -1 for g in a.all_groups()]
        data = [(circuit.equal_sharing(m.r, parts), circuit.equal_sharing(m.l, parts)) for m in matrices]
    else:
        data = [(m.r, m.l) for m in matrices]
    for i, p in enumerate(names):
        for k, q in enumerate(names[: i + 1]):
            values[f"R({p},{q})"] = [float(r[i, k]) * sign[i] * sign[k] * 1e3 for r, _ in data]
            values[f"L({p},{q})"] = [float(l[i, k]) * sign[i] * sign[k] * 1e9 for _, l in data]
    solids = [t.name for t in turns] + [f"{d.core_type}_Core_Bottom", f"{d.core_type}_Core_Top"]
    if d.winding.draw_bobbin:
        solids.append("Bobbin")
    return {"GetObjectsInGroup": solids, "GetVersion": "2023.1.0",
            "matrix": {"category": category, "prefix": prefix, "values": values, "unit": {"R": "mOhm", "L": "nH"},
                       "frequency": [f / 1e3 for f in FREQUENCIES], "frequency_unit": "kHz"}}


@pytest.fixture
def library_folder(tmp_path):
    """A Maxwell library with the kit installed."""
    target = tmp_path / "syslib" / "UserDefinedModels" / "Lib" / "CoreUDM"
    shutil.copytree(library.data_dir(), target, ignore=shutil.ignore_patterns("Images", "Help"))
    return tmp_path / "syslib"


def run_job(d, folder, library_path, given, common=RunOptions()):
    given = dict(given, GetSysLibDirectory=str(library_path), GetUserLibDirectory=str(library_path))
    folder.mkdir(exist_ok=True)
    script = maxwell.write_job(maxwell.job(d, common), folder)
    (folder / "values.json").write_text(json.dumps({"answers": given}))
    ironpython.run("record_job.py", script, folder / "values.json", folder / "log.json", temporary=folder)
    return json.loads((folder / "log.json").read_text())


def dialog_values(d, library_path, given):
    """The entries of a user who types this design into the dialog."""
    w, a, s = d.winding, d.analysis, d.analysis.sweep

    def text(x):
        return {"Text": f"{x:g}"}

    def split(f):
        return f"{f / 1e3:g}", "kHz"

    primary = [f"Layer{n}" for n in a.primary]
    m = library.load_core_material(a.core_material)
    controls = {
        "_checkBox_Winding": {"IsChecked": True}, "_textBox_SegAngle": text(d.segment_angle),
        "_comboBox_ModelUnits": {"Text": "mm"}, "_comboBox_CoreType": {"Text": d.core_type},
        "_checkBox_AirGap": {"IsChecked": bool(d.gap_location)}, "_textBox_AirgapVal": text(d.gap),
        "_comboBox_Airgap": {"SelectedIndex": d.gap_location - 1}, "_textBox_LSpacing": text(w.layer_spacing),
        "_textBox_TopMargin": text(w.top_margin), "_textBox_SideMargin": text(w.side_margin),
        "_textBox_Bobbin": text(w.bobbin_thickness), "_checkBox_DrawBobbin": {"IsChecked": w.draw_bobbin},
        "_comboBox_WdgType": {"Text": "TopDown" if w.arrangement == "topdown" else "Concentric"},
        "_comboBox_CondType": {"Text": "Circular" if w.layers[0].is_round else "Rectangular"},
        "_textBox_NumLayers": text(len(w.layers)), "_textBox_WorkingDir": {"Text": str(library_path)},
        "_comboBox_CoreMat": {"Text": a.core_material}, "_comboBox_CoilMat": {"Text": a.coil_material},
        "_textBox_AdaptiveFr": {"Text": split(a.frequency)[0]}, "_comboBox_AdFrUnit": {"Text": "kHz"},
        "_checkBox_FrSweep": {"IsChecked": s is not None},
        "_textBox_MxPass": text(a.max_passes), "_textBox_PerErr": text(a.percent_error),
    }
    layers = {n: [f"{v:g}" for v in ((l.width, l.turns, l.insulation, l.segments) if l.is_round else
                                     (l.width, l.height, l.turns, l.insulation))] for n, l in enumerate(w.layers, 1)}
    groups = {g.name: [str(g.branches), [("Primary" if f"Layer{n}" in primary else "Secondary") + str(n) for n in g.layers]]
              for g in a.groups}
    return {
        "controls": controls, "layers": layers, "dims": [f"{x:g}" for x in d.dims], "library": str(library_path),
        "primary": primary, "secondary": [f"Layer{n}" for n in a.secondary], "groups": groups,
        "materials": {m.name: [m.conductivity, m.cm, m.x, m.y, m.density]}, "answers": given,
        "sweep": s and [split(s.start)[0], split(s.stop)[0], str(s.count), int(s.scale != "linear"), "kHz", "kHz"],
    }


def normal(x):
    """Same value, same form: "0.1MHz" and "100kHz", "50" and 50, True and True."""
    if isinstance(x, list):
        x = [normal(v) for v in x]
        if x and x[0] in ("NAME:MatrixEntry", "NAME:MatrixGroup") and isinstance(x[-1], list):
            x = x[:1] + sorted(x[1:], key=str)  # the original takes them from a dictionary, in any order
        return x
    if isinstance(x, bool):
        return str(x)
    m = re.fullmatch(r"([-+.\deE]+)(Hz|kHz|MHz|mm)?", str(x))
    if m:
        scale = {"kHz": 1e3, "MHz": 1e6}.get(m[2], 1)
        return f"{float(m[1]) * scale:.9g}{m[2] or ''}".replace("kHz", "Hz").replace("MHz", "Hz")
    return x


def actions(log):
    """Calls that build the model, in their order."""
    skip = {"GetModule", "SetActiveEditor", "FitAll", "Save", "SaveAs", "GetDefinitionManager", "GetVersion", "Analyze",
            "GetSysLibDirectory", "GetUserLibDirectory", "GetName", "SetActiveDesign"}
    return [(path, name, normal(args)) for path, name, args in log if name not in skip and path != "ReportSetup"]


@ironpython.needed
@pytest.mark.parametrize("name", DEMOS)
def test_the_job_makes_the_same_calls_as_the_dialog(name, tmp_path, library_folder):
    d = demo(name)
    given = answers(d)
    job = run_job(d, tmp_path / "job", library_folder, given)
    folder = tmp_path / "dialog"
    folder.mkdir()
    (folder / "values.json").write_text(json.dumps(dialog_values(d, library_folder, given)))
    ironpython.run("record_dialog.py", ROOT / "ElectronicTransformerModel.py", folder / "values.json", folder / "log.json",
                   temporary=folder)
    dialog = json.loads((folder / "log.json").read_text())
    ours, theirs = actions(job["log"]), actions(dialog["log"])
    assert [a[:2] for a in ours] == [a[:2] for a in theirs]
    for a, b in zip(ours, theirs):
        assert a == b
    assert sorted(job["parameters"].split("\n")) == sorted(dialog["parameters"].split("\n"))


@ironpython.needed
@pytest.mark.parametrize("variant", [{}, {"category": "AC Magnetic", "prefix": ""}, {"groups_only": True}])
def test_results_survive_the_way_through_maxwell(variant, tmp_path, library_folder):
    d = demo("Demo_WireWound")
    run_job(d, tmp_path / "maxwell", library_folder, answers(d, **variant))
    got = run(d, tmp_path, ["maxwell"], maxwell=maxwell.MaxwellOptions(read_only=True), log=lambda *_: None)["maxwell"]
    turns, groups = rules.layout(d), d.analysis.all_groups()
    parts = circuit.branches(d, turns, groups)
    want = Result("x", d, [t.name for t in turns], [g.name for g in groups], parts, turn_matrices(d), [], {})
    assert [m.frequency for m in got.matrices] == FREQUENCIES
    for a, b in zip(terminal_table(got), terminal_table(want)):
        for key in a:
            if "connected" not in key or not variant.get("groups_only"):
                assert a[key] == pytest.approx(b[key], rel=1e-6), key
    rows = compare([want, got], tmp_path)
    assert {r["frequency_Hz"] for r in rows} == set(FREQUENCIES)
    assert (tmp_path / "comparison.png").is_file()


@ironpython.needed
def test_a_failure_inside_maxwell_is_reported(tmp_path, library_folder):
    d = demo("Demo_Planar")
    given = answers(d)
    given["GetObjectsInGroup"] = []
    run_job(d, tmp_path / "maxwell", library_folder, given)
    with pytest.raises(maxwell.MaxwellError, match="did not draw Layer1_1"):
        maxwell.read(d, tmp_path / "maxwell")


@ironpython.needed
def test_an_outdated_library_is_reported(tmp_path, library_folder):
    d = demo("Demo_Planar")
    with open(library_folder / "UserDefinedModels/Lib/CoreUDM/CoreTypes/UDMEICore.py", "a") as f:
        f.write("# changed\n")
    run_job(d, tmp_path / "maxwell", library_folder, answers(d))
    assert "copy the folder CoreUDM again" in maxwell.read(d, tmp_path / "maxwell")[0].notes[0]


@ironpython.needed
def test_folder_names_with_accents_and_quotes(tmp_path, library_folder):
    folder = tmp_path / "Universit\u00e0 d'esempio"
    folder.mkdir()
    d = demo("Demo_Planar")
    run_job(d, folder, library_folder, answers(d))
    assert json.loads((folder / maxwell.RESULT_FILE).read_text())["status"] == "done"
    shutil.rmtree(library_folder)
    (library_folder.parent / "\u00e0").mkdir()
    run_job(d, folder, library_folder.parent / "\u00e0", answers(d))
    assert "Copy it from this repository" in json.loads((folder / maxwell.RESULT_FILE).read_text())["messages"][0]


def test_own_frequencies_become_one_setup_each():
    setups = maxwell.job(demo("Demo_Planar"), RunOptions(frequencies=[2e5, 1e4]))["setups"]
    assert [(s["name"], s["frequency"], s["sweep"]) for s in setups] == [("Setup1", "10kHz", None), ("Setup2", "200kHz", None)]


def test_statics_are_refused_before_anything_runs(tmp_path):
    with pytest.raises(ValueError, match="Elmer only"):
        run(demo("Demo_Planar"), tmp_path, ["maxwell"], RunOptions(frequencies=[]), log=lambda *_: None)


def test_maxwell_is_started_with_the_job_script(tmp_path, monkeypatch):
    folder = tmp_path / "v231" / "Win64"
    folder.mkdir(parents=True)
    (folder / "ansysedt.exe").touch()
    monkeypatch.delenv("ETK_ANSYSEDT", raising=False)
    monkeypatch.setenv("ANSYSEM_ROOT195", str(tmp_path / "missing"))
    monkeypatch.setenv("ANSYSEM_ROOT231", str(folder))
    started = []

    def fake(command, cwd):
        started.append(command)
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(maxwell.subprocess, "run", fake)
    with pytest.raises(maxwell.MaxwellError, match="without a result"):
        run(demo("Demo_Planar"), tmp_path / "out", ["maxwell"], maxwell=maxwell.MaxwellOptions(non_graphical=True),
            log=lambda *_: None)
    assert started == [[str(folder / "ansysedt.exe"), "-features=beta", "-ng", "-runscriptandexit",
                        str(tmp_path / "out/maxwell/maxwell_job.py")]]


def test_the_dialog_script_agrees_with_the_common_settings():
    """The dialog keeps its own copy of these numbers; they must not drift apart."""
    text = (ROOT / "ElectronicTransformerModel.py").read_text(encoding="latin-1")
    paddings = re.findall(r'"[+-][XYZ]Padding:="\s*, "([\d.]+)"', text)
    assert len(paddings) == 6 and {float(p) / 100 for p in paddings} == {library.region_padding()}
    assert float(re.search(r"MeshOpSz = max\(.*\)/([\d.]+)", text)[1]) == library.settings()["Model"]["MeshLengthDivisor"]
