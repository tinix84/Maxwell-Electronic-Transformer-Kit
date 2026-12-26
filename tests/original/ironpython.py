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
"""Find IronPython 2.7, the interpreter inside Maxwell, and run a script with it."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def command() -> list[str] | None:
    """$ETK_IRONPYTHON (for example "mono /opt/ipy/net45/ipy.exe"), else ipy on the PATH."""
    text = os.environ.get("ETK_IRONPYTHON")
    if text:
        return shlex.split(text, posix=os.name != "nt")
    found = shutil.which("ipy")
    return [found] if found else None


needed = pytest.mark.skipif(command() is None, reason="IronPython is not installed (set ETK_IRONPYTHON)")


def run(script: str, *arguments, temporary: Path) -> None:
    environment = dict(os.environ, TMPDIR=str(temporary), TEMP=str(temporary), TMP=str(temporary))
    done = subprocess.run([*command(), str(HERE / script), *map(str, arguments)], env=environment,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
