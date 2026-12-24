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
"""Run a job script of the Maxwell backend against the stand-in.

Usage: ipy record_job.py <maxwell_job.py> <values.json> <log.json>
"""
import os
import sys
import tempfile

import stand_in

script, values, output = sys.argv[1:4]
log = []
desktop = stand_in.Maxwell(log, stand_in.load(values)["answers"])
f = open(script)
exec(f.read(), {"oDesktop": desktop, "__file__": script})
f.close()
f = open(os.path.join(tempfile.gettempdir(), "CoreUDM_defprops.txt"))
parameters = f.read()
f.close()
stand_in.save(output, {"log": log, "parameters": parameters})
