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
"""Run one of the kit's core scripts and record its CAD calls (IronPython 2.7).

Usage: ipy record_udm.py <CoreUDM folder> <script name> <output.json>
The parameter file CoreUDM_defprops.txt must be in the temporary folder.
"""
import json
import os
import sys
import types

import __builtin__


class Names(object):
    """Stand-in for an enumeration: every attribute is its own name."""
    def __getattr__(self, name):
        return name


class Position(object):
    def __init__(self, x, y, z):
        self.X, self.Y, self.Z = x, y, z


class Plain(object):
    """Stand-in for a definition object: keeps its arguments."""
    def __init__(self, *args, **kwargs):
        self.args = args


class Parameter(object):
    def __init__(self, name, unit, value, kind, flag):
        self.ParamName, self.ParamValue = name, value


class Value(object):
    def __init__(self, kind, data):
        self.DataType, self.Data = kind, data


def plain(x):
    if isinstance(x, Position):
        return [float(x.X), float(x.Y), float(x.Z)]
    if isinstance(x, Plain):
        return [plain(a) for a in x.args] + [plain(getattr(x, "ListOfEdges", []))]
    if isinstance(x, (list, tuple)):
        return [plain(a) for a in x]
    return x


class Recorder(object):
    def __init__(self):
        self.calls, self.last = [], 0

    def __getattr__(self, name):
        def call(*args):
            if name.startswith("GetAll"):
                return []
            if name == "AddMessage":
                raise RuntimeError(args[1])
            result = None
            if name.startswith(("Create", "Duplicate", "GetEdge")):
                self.last += 1
                result = self.last
            self.calls.append([name, result, plain(args)])
            return result
        return call


class Sink(object):
    def Add(self, item):
        pass


for name in ("ParamDataType", "UnitType", "MessageSeverity", "CoordinateSystemPlane", "CoordinateSystemAxis",
             "SweepDraftType", "PolylineSegmentType", "BLNDFilletRadiusLaw", "BLNDFilletType"):
    setattr(__builtin__, name, Names())
constants = Names()
constants.ParamPropType, constants.ParamPropFlag = Names(), Names()
__builtin__.UDMConstants = constants
__builtin__.IUDMExtension = object
__builtin__.UDPPosition = __builtin__.UDPVector = Position
for name in ("UDMInfo", "UDPPolylineSegmentDefinition", "UDPPolylineDefinition", "UDPSweepOptions",
             "UDPBLNDElements", "UDPBLNDFilletOptions"):
    setattr(__builtin__, name, Plain)
__builtin__.UDMParameter, __builtin__.UDPParam = Parameter, Value
sys.modules["SimpleParameterDialog"] = types.ModuleType("SimpleParameterDialog")

folder, script, output = sys.argv[1:4]
sys.path.insert(0, os.path.join(folder, "CoreTypes"))
module = __import__(script)
recorder = Recorder()
ok = module.UDMExtension().Refresh(recorder, None, Sink(), False, [])
f = open(output, "w")
f.write(json.dumps({"ok": ok, "calls": recorder.calls}))
f.close()
