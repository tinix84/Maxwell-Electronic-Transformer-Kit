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
"""Electronic transformer analysis with Elmer FEM and/or ANSYS Maxwell."""

from .model import Analysis, Design, Group, Layer, Sweep, Winding
from .options import RunOptions
from .run import run

__version__ = "0.2.0"
__all__ = ["Analysis", "Design", "Group", "Layer", "RunOptions", "Sweep", "Winding", "run"]
