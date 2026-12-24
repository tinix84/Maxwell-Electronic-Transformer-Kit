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
# Runs inside Maxwell / Electronics Desktop (IronPython 2.7; also valid Python 3).
# solve.py puts "JOB = ..." in front of this text and writes the whole as
# maxwell_job.py, so that file alone is enough to run on another computer
# (Tools > Run Script).  The Maxwell calls follow LaunchDraw and RunSetup of
# ElectronicTransformerModel.py; only the dialogs are gone.

import json
import os
import tempfile
import traceback

MATRIX = "Matrix1"


def result_folder():
    if os.path.isdir(JOB["folder"]):
        return JOB["folder"]
    try:
        return os.path.dirname(os.path.abspath(__file__))
    except NameError:
        return oDesktop.GetProjectDirectory()


def find_library(desktop):
    """The kit's rule: system library first, then user library."""
    for name, folder in (("syslib", desktop.GetSysLibDirectory()), ("userlib", desktop.GetUserLibDirectory())):
        path = os.path.join(folder, "UserDefinedModels", "Lib", "CoreUDM")
        if os.path.isdir(path):
            return name, path
    raise RuntimeError("The folder CoreUDM is not in the Maxwell library. Copy it from this repository to "
                       + os.path.join(desktop.GetUserLibDirectory(), "UserDefinedModels", "Lib"))


def plain(text):
    """ASCII only: the json module of IronPython 2.7 fails on other characters."""
    return "".join([c if ord(c) < 128 else "?" for c in str(text)])


def read_text(path):
    f = open(path, "r")
    try:
        return f.read().replace("\r", "")
    finally:
        f.close()


def check_library(path, job):
    """Tell the user if the installed core script is not the one of the repository."""
    installed = read_text(os.path.join(path, "CoreTypes", job["udm"]))
    if sum(map(ord, installed)) != job["udm_checksum"]:
        return [job["udm"] + " in the Maxwell library differs from the repository; copy the folder CoreUDM again"]
    return []


def draw(desktop, project, job, library):
    # The core script reads its parameters from this file, then deletes it.
    f = open(os.path.join(tempfile.gettempdir(), "CoreUDM_defprops.txt"), "w")
    f.write(job["defprops"])
    f.close()
    design = project.InsertDesign("Maxwell 3D", "TransformerDesign_1", "EddyCurrent", "")
    editor = design.SetActiveEditor("3D Modeler")
    editor.SetModelUnits(["NAME:Units Parameter", "Units:=", "mm", "Rescale:=", False])
    editor.CreateUserDefinedModel([
        "NAME:UserDefinedModelParameters",
        "DllName:=", "Lib\\CoreUDM\\CoreTypes\\" + job["udm"],
        "Version:=", "1.0",
        "ConnectionID:=", "",
        "Library:=", library,
        ["NAME:Definition"], ["NAME:Options"], ["NAME:Params"]])
    solids = [str(s) for s in editor.GetObjectsInGroup("Solids")]
    missing = [t["object"] for t in job["turns"] if t["object"] not in solids]
    if missing or not [s for s in solids if "Core" in s]:
        raise RuntimeError("the core script did not draw " + (", ".join(missing[:5]) or "the core"))
    return design, editor, solids


def assign_material(editor, objects, material):
    editor.AssignMaterial(
        ["NAME:Selections", "Selections:=", ",".join(objects)],
        ["NAME:Attributes", "MaterialValue:=", "\"" + material + "\"", "SolveInside:=", True])


def add_materials(project, job):
    manager = project.GetDefinitionManager()
    core = job["core_material"]
    if not manager.DoesMaterialExist(core["name"]):
        dataset = core["name"].replace("Material_", "$Mu_")
        project.AddDataset(["NAME:" + dataset, ["NAME:Coordinates"] + [
            ["NAME:Coordinate", "X:=", f, "Y:=", mu] for f, mu in core["permeability"]]])
        data = [
            "NAME:" + core["name"],
            "CoordinateSystemType:=", "Cartesian",
            ["NAME:AttachedData"], ["NAME:ModifierData"],
            "permeability:=", "pwl(" + dataset + ",Freq)"]
        if core["loss"]:
            data += [
                "conductivity:=", core["conductivity"],
                ["NAME:core_loss_type", "property_type:=", "ChoiceProperty", "Choice:=", "Power Ferrite"],
                "core_loss_cm:=", core["loss"][0], "core_loss_x:=", core["loss"][1], "core_loss_y:=", core["loss"][2],
                "core_loss_kdc:=", "0",
                "mass_density:=", core["density"]]
        manager.AddMaterial(data)
    coil = job["coil_material"]
    if coil["conductivity"] is not None and not manager.DoesMaterialExist(coil["name"]):
        manager.AddMaterial(["NAME:" + coil["name"], "CoordinateSystemType:=", "Cartesian",
                             ["NAME:AttachedData"], ["NAME:ModifierData"],
                             "conductivity:=", coil["conductivity"]])


def excite(design, editor, job):
    layers = [t["object"] for t in job["turns"]]
    sections = [name + "_Section1" for name in layers]
    editor.Section(
        ["NAME:Selections", "Selections:=", ",".join(layers), "NewPartsModelFlag:=", "Model"],
        ["NAME:SectionToParameters", "CreateNewObjects:=", True, "SectionPlane:=", "ZX", "SectionCrossObject:=", False])
    editor.SeparateBody(["NAME:Selections", "Selections:=", ",".join(sections), "NewPartsModelFlag:=", "Model"])
    editor.Delete(["NAME:Selections", "Selections:=", ",".join([s + "_Separate1" for s in sections])])
    boundary = design.GetModule("BoundarySetup")
    for turn, section in zip(job["turns"], sections):
        boundary.AssignCurrent([
            "NAME:" + turn["source"], "Objects:=", [section], "Phase:=", "0deg", "Current:=", "1A",
            "IsSolid:=", True, "Point out of terminal:=", not turn["primary"]])
    return layers, boundary


def set_up(design, editor, job, cores, layers, boundary):
    boundary.SetCoreLoss(cores, False)
    entries, groups = ["NAME:MatrixEntry"], ["NAME:MatrixGroup"]
    for turn in job["turns"]:
        entries.append(["NAME:MatrixEntry", "Source:=", turn["source"], "NumberOfTurns:=", "1"])
    for g in job["groups"]:
        groups.append(["NAME:MatrixGroup", "GroupName:=", g["name"], "NumberOfBranches:=", str(g["branches"]),
                       "Sources:=", ",".join(g["sources"])])
    design.GetModule("MaxwellParameterSetup").AssignMatrix(["NAME:" + MATRIX, entries, groups])

    region = ["NAME:RegionParameters"]
    for side in ("+X", "-X", "+Y", "-Y", "+Z", "-Z"):
        region += [side + "PaddingType:=", "Percentage Offset", side + "Padding:=", job["padding_percent"]]
    editor.CreateRegion(region, [
        "NAME:Attributes", "Name:=", "Region", "Flags:=", "Wireframe#", "Color:=", "(255 0 0)", "Transparency:=", 0,
        "PartCoordinateSystem:=", "Global", "UDMId:=", "", "MaterialValue:=", "\"vacuum\"", "SolveInside:=", True])

    analysis = design.GetModule("AnalysisSetup")
    for s in job["setups"]:
        data = [
            "NAME:" + s["name"], "Enabled:=", True,
            "MaximumPasses:=", job["max_passes"], "MinimumPasses:=", min(2, job["max_passes"]),
            "MinimumConvergedPasses:=", 1, "PercentRefinement:=", 10, "SolveFieldOnly:=", False,
            "PercentError:=", job["percent_error"], "SolveMatrixAtLast:=", True, "PercentError:=", job["percent_error"],
            "UseIterativeSolver:=", False, "RelativeResidual:=", 0.0001,
            "ComputeForceDensity:=", False, "ComputePowerLoss:=", False, "Frequency:=", s["frequency"],
            "HasSweepSetup:=", bool(s["sweep"])]
        if s["sweep"]:
            w = s["sweep"]
            data += ["SweepSetupType:=", "LinearCount" if w["scale"] == "linear" else "LogScale",
                     "StartValue:=", w["start"], "StopValue:=", w["stop"],
                     "Count:=" if w["scale"] == "linear" else "Samples:=", w["count"], "SaveAllFields:=", True]
        analysis.InsertSetup("EddyCurrent", data + ["UseHighOrderShapeFunc:=", False])

    effects = ["NAME:EddyEffectVector"]
    for name in layers:
        effects.append(["NAME:Data", "Object Name:=", name, "Eddy Effect:=", True, "Displacement Current:=", True])
    boundary.SetEddyEffect(["NAME:Eddy Effect Setting", effects])
    mesh = design.GetModule("MeshSetup")
    for name, objects in (("Length_Coil", layers), ("Length_Core", cores)):
        mesh.AssignLengthOp([
            "NAME:" + name, "RefineInside:=", False, "Enabled:=", True, "Objects:=", objects, "RestrictElem:=", False,
            "NumMaxElem:=", "1000", "RestrictLength:=", True, "MaxLength:=", job["mesh_length"]])


def quantities(report, solution, letter):
    """[(category, context, name, a, b)] of the matrix entries that this version offers.

    Report category, context and names changed between versions, so ask for them.
    """
    best = []
    for category in ("EddyCurrent", "AC Magnetic"):
        for context in (["Context:=", MATRIX], ["Context:=", "Original"], []):
            try:
                names = [str(n) for n in report.GetAllQuantities(category, "Data Table", solution, context, letter)]
            except Exception:
                continue
            found = []
            for name in names:
                head, _, tail = name.partition("(")
                pair = [p.strip() for p in tail.rstrip(")").split(",")]
                if head.split(".")[-1] == letter and len(pair) == 2 and tail.endswith(")"):
                    found.append((category, context, name, pair[0], pair[1]))
            if len(found) > len(best):
                best = found
    return best


def read_matrix(design, job, setup):
    report = design.GetModule("ReportSetup")
    solution = setup + " : LastAdaptive"
    wanted = [t["source"] for t in job["turns"]]
    if not wanted:
        raise RuntimeError("there are no turns")
    groups = [g["name"] for g in job["groups"]]
    out = []
    for letter in ("L", "R"):
        found = quantities(report, solution, letter)
        of_turns = [q for q in found if q[3] in wanted and q[4] in wanted]
        of_groups = [q for q in found if q[3] in groups and q[4] in groups]
        use = of_turns or of_groups
        if not use:  # no list from this version: assume the usual names
            use = [("EddyCurrent", ["Context:=", MATRIX], MATRIX + "." + letter + "(" + a + "," + b + ")", a, b)
                   for i, a in enumerate(wanted) for b in wanted[i:]]
        data = list(report.GetSolutionDataPerVariation(
            use[0][0], solution, use[0][1], ["Freq:=", ["All"]], [q[2] for q in use]))
        if not data:
            raise RuntimeError("Maxwell returned no matrix data for " + solution)
        d = data[0]
        frequency = [float(v) for v in d.GetSweepValues("Freq", False)]
        unit = str(d.GetSweepUnits("Freq"))
        for q in use:
            out.append({"quantity": letter, "a": q[3], "b": q[4], "unit": str(d.GetDataUnits(q[2])),
                        "values": [float(v) for v in d.GetRealDataValues(q[2], False)],
                        "frequency": frequency, "frequency_unit": unit})
    return out


def run(desktop, job, folder):
    result = {"status": "failed", "messages": [], "matrix": []}
    try:
        library, path = find_library(desktop)
        result["messages"] += check_library(path, job)
        version = str(desktop.GetVersion())
        result["version"] = version
        project = desktop.NewProject()
        design, editor, solids = draw(desktop, project, job, library)
        name = "TransformerDesign" + (".mxwl" if version[:4].isdigit() and int(version[:4]) < 2016 else ".aedt")
        project.SaveAs(os.path.join(folder, name), True)
        add_materials(project, job)
        cores = [s for s in solids if "Core" in s]
        assign_material(editor, cores, job["core_material"]["name"])
        assign_material(editor, [t["object"] for t in job["turns"]], job["coil_material"]["name"])
        if "Bobbin" in solids:
            assign_material(editor, ["Bobbin"], "polyamide")
        layers, boundary = excite(design, editor, job)
        set_up(design, editor, job, cores, layers, boundary)
        editor.FitAll()
        project.Save()
        result["status"] = "prepared"
        if job["solve"]:
            for s in job["setups"]:
                design.Analyze(s["name"])
            project.Save()
            result["status"] = "solved"
            for s in job["setups"]:
                result["matrix"] += read_matrix(design, job, s["name"])
            result["status"] = "done"
    except Exception as e:
        result["messages"].append(plain(e))
        result["traceback"] = plain(traceback.format_exc())
    f = open(os.path.join(folder, "maxwell_result.json"), "w")
    f.write(json.dumps(result))
    f.close()
    return result


if "oDesktop" in globals():
    run(oDesktop, JOB, result_folder())
