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
"""A stand-in for Maxwell's oDesktop that keeps a log of all calls (IronPython 2.7).

It draws nothing and solves nothing.  The matrix values that it returns are the
ones that the test gives it.
"""
import json
import os

import System

# Under Mono, IronPython's own version finds no folder at all.
os.path.isdir = lambda path: System.IO.Directory.Exists(path)


def flat(x):
    if isinstance(x, (list, tuple)):
        return [flat(a) for a in x]
    return x if isinstance(x, (bool, int, float)) or x is None else "".join([c if ord(c) < 128 else "?" for c in str(x)])


class Data(object):
    """One entry of GetSolutionDataPerVariation."""
    def __init__(self, matrix, names):
        self.matrix, self.names = matrix, names

    def GetSweepValues(self, name, si):
        return self.matrix["frequency"]

    def GetSweepUnits(self, name):
        return self.matrix["frequency_unit"]

    def GetDataUnits(self, name):
        return self.matrix["unit"][name.split(".")[-1][0]]

    def GetRealDataValues(self, name, si):
        return self.matrix["values"][name.split(".")[-1]]


class Maxwell(object):
    """Every object of the interface: remembers its path and logs its calls."""
    def __init__(self, log, answers, path="oDesktop"):
        self._log, self._answers, self._path = log, answers, path

    def child(self, name):
        return Maxwell(self._log, self._answers, name)

    def __getattr__(self, name):
        def call(*args):
            self._log.append([self._path, name, flat(args)])
            if name in ("NewProject", "GetActiveProject"):
                return self.child("oProject")
            if name == "InsertDesign":
                return self.child("oDesign")
            if name == "SetActiveEditor":
                return self.child("oEditor")
            if name == "GetDefinitionManager":
                return self.child("oDefinitionManager")
            if name == "GetModule":
                return self.child(args[0])
            if name == "DoesMaterialExist":
                return False
            if name == "GetAllQuantities":
                m = self._answers["matrix"]
                if args[0] != m["category"]:
                    raise RuntimeError("unknown report category")
                return [m["prefix"] + q for q in m["values"] if q[0] == args[4]]
            if name == "GetSolutionDataPerVariation":
                return [Data(self._answers["matrix"], args[4])]
            return self._answers.get(name)
        return call


def load(path):
    f = open(path)
    text = json.loads(f.read())
    f.close()
    return text


def save(path, data):
    f = open(path, "w")
    f.write(json.dumps(data))
    f.close()
