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
"""Run LaunchDraw and RunSetup of the kit's dialog script against the stand-in.

Usage: ipy record_dialog.py <ElectronicTransformerModel.py> <values.json> <log.json>
Only these two functions are taken from the script; the values that a user
would type into the dialog come from values.json.
"""
import os
import sys
import tempfile

import __builtin__

import stand_in

script, values, output = sys.argv[1:4]
v = stand_in.load(values)
native_open = open


def windows_open(path, *mode):
    return native_open(path if os.sep == "\\" else path.replace("\\", "/"), *mode)


class Control(object):
    Enabled = IsChecked = False
    Text = ""
    SelectedIndex = 0


class Dialog(object):
    def __getattr__(self, name):  # controls appear when they are first used
        if not name.startswith("_") or name.startswith("__"):
            raise AttributeError(name)
        control = Control()
        for key, value in v["controls"].get(name, {}).items():
            setattr(control, key, value)
        setattr(self, name, control)
        return control

    def GetSlotDim(self, dims):
        pass

    def CheckWdgParams(self):
        return 1

    def CheckInfTopDown(self):
        return 0

    CheckInfConcen = CheckInfTopDown

    def WriteText(self, *args):
        pass

    def Close(self):
        pass


class Lists(object):
    pass


def numbers(line):
    return [float(x) for x in line.split("\t")[1:6]]


f = native_open(script, "r")
text = f.read().replace("\r", "")
f.close()
code = "class Original(Dialog):\n"
for name in ("LaunchDraw", "RunSetup"):
    start = text.index("    def %s(" % name)
    code += text[start:text.index("\n    def ", start + 10)] + "\n"

log = []
WdgSet, ConnSet, FrSweepSet = Lists(), Lists(), Lists()
WdgSet.FinalWdgList = []
WdgSet.FinalPrimList, WdgSet.FinalSecList = v["primary"], v["secondary"]
ConnSet.FinalGroupDict = v["groups"]
FrSweepSet.FormChange = v["sweep"]
scope = {
    "Dialog": Dialog, "os": os, "tempfile": tempfile, "open": windows_open,
    "oDesktop": stand_in.Maxwell(log, v["answers"]), "MyPath": v["library"], "Lib": "syslib",
    "ProjValid": False, "DesValid": False, "WdgSet": WdgSet, "ConnSet": ConnSet, "FrSweepSet": FrSweepSet,
}
exec(code, scope)
dialog = scope["Original"]()
dialog.CoreDim = v["dims"]
dialog.TableValDict = dict((int(k), row) for k, row in v["layers"].items())
dialog.MatDict = v["materials"]
dialog.ReadSetup = False
dialog.LaunchDraw(None, None)
f = native_open(os.path.join(tempfile.gettempdir(), "CoreUDM_defprops.txt"))
parameters = f.read()
f.close()
dialog.RunSetup(None, None)
stand_in.save(output, {"log": log, "parameters": parameters})
