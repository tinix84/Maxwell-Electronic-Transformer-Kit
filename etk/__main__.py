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
"""Command line: python -m etk {run,mesh,cores,materials} ...

"run" analyses one design file with Elmer in 3-D or 2-D, with Maxwell, or with several of them.
"""

from __future__ import annotations

import argparse
import sys

from . import library, tabfile
from .options import RunOptions
from .run import SOLVERS, run


def _elmer_mesh_arguments(p):
    p.add_argument("--core-size", type=float, help="element size in the core, mm")
    p.add_argument("--conductor-size", type=float, help="element size on the conductors, mm")
    p.add_argument("--air-size", type=float, help="largest element size in air, mm")
    p.add_argument("--strip", type=float, help="width of the surface strips in the conductors, mm "
                   "(default: chosen by the skin depth; 0: none)")
    p.add_argument("--equal-area-wire", action="store_true", help="give polygonal wires the copper area of round ones")
    p.add_argument("--no-fillets", action="store_true", help="leave out the edge radii of E and EI cores")


def _solvers(text: str) -> tuple[str, ...]:
    names = ("elmer", "maxwell") if text == "both" else tuple(text.split(","))
    if set(names) - set(SOLVERS):
        raise argparse.ArgumentTypeError(f"choose from {', '.join(SOLVERS)} or both")
    return names


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="etk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="analyse a design: L and R matrices, leakage, frequency sweep, fields")
    p.add_argument("tab", help="the kit's .tab parameter file")
    p.add_argument("-s", "--solver", type=_solvers, default=("elmer",), metavar="NAME[,NAME]",
                   help=f"{', '.join(SOLVERS)}, several with commas, or both = elmer,maxwell (default: elmer)")
    p.add_argument("-o", "--output", default="etk_out", help="result folder (default: %(default)s)")
    g = p.add_argument_group("both solvers (default: from the .tab file)")
    g.add_argument("-f", "--frequencies", nargs="+", type=tabfile.parse_frequency, metavar="F",
                   help="replace the sweep of the file, for example 10kHz 100kHz")
    g.add_argument("--passes", type=int, help="largest number of mesh passes")
    g.add_argument("--error", type=float, help="tolerance of the mesh passes, percent")
    g = p.add_argument_group("Elmer")
    g.add_argument("--static", action="store_true", help="magnetostatics and DC resistance only")
    _elmer_mesh_arguments(g)
    g.add_argument("--max-tets", type=int, default=150_000, help="size limit of a refined mesh (default: %(default)s)")
    g.add_argument("--voltage", type=float, help="rms voltage on the first winding group, to compute the core loss")
    g.add_argument("--linear", choices=("mumps", "umfpack"), default="mumps",
                   help="direct solver of the equations (default: %(default)s)")
    g.add_argument("--no-fields", action="store_true", help="write neither the 3-D view nor the .vtu files")
    g.add_argument("--elmer", metavar="FOLDER", help="Elmer installation (default: $ELMER_HOME, then PATH)")
    g = p.add_argument_group("Maxwell")
    g.add_argument("--maxwell", metavar="EXE", help="ansysedt.exe (default: $ETK_ANSYSEDT, then $ANSYSEM_ROOTxxx)")
    g.add_argument("--non-graphical", action="store_true", help="run without a window (2019 R1 or later)")
    g.add_argument("--no-solve", action="store_true", help="build the Maxwell project, do not solve it")
    m = g.add_mutually_exclusive_group()
    m.add_argument("--prepare", action="store_true", help="write the job script only, to run it on another computer")
    m.add_argument("--read", action="store_true", help="read maxwell_result.json of an earlier run in the result folder")

    p = sub.add_parser("mesh", help="build the Elmer mesh only")
    p.add_argument("tab", help="the kit's .tab parameter file")
    p.add_argument("-o", "--output", default="etk_out", help="result folder (default: %(default)s)")
    _elmer_mesh_arguments(p)
    p.add_argument("--gui", action="store_true", help="show the geometry in the gmsh window first")
    p = sub.add_parser("cores", help="list the core library")
    p.add_argument("type", nargs="?", help="core type, for example ETD")
    sub.add_parser("materials", help="list the core materials")
    return parser


def _mesh_options(a):
    from .elmer.mesh import MeshOptions

    return MeshOptions(core_size=a.core_size, conductor_size=a.conductor_size, air_size=a.air_size, strip=a.strip,
                       equal_area_wire=a.equal_area_wire, fillets=not a.no_fillets)


def _run(a) -> None:
    solvers = a.solver
    elmer = maxwell = elmer2d = None
    if "elmer" in solvers:
        from .elmer.solve import ElmerOptions

        elmer = ElmerOptions(mesh=_mesh_options(a), max_tetrahedra=a.max_tets, primary_voltage=a.voltage,
                             save_fields=not a.no_fields, linear=a.linear, elmer=a.elmer)
    if "elmer2d" in solvers:
        from .elmer.planar import Elmer2DOptions

        elmer2d = Elmer2DOptions(pictures=not a.no_fields, elmer=a.elmer)
    if "maxwell" in solvers:
        from .maxwell.solve import MaxwellOptions

        maxwell = MaxwellOptions(executable=a.maxwell, non_graphical=a.non_graphical, prepare_only=a.prepare,
                                 read_only=a.read, solve=not a.no_solve)
    options = RunOptions(frequencies=[] if a.static else a.frequencies, max_passes=a.passes, percent_error=a.error)
    run(tabfile.load(a.tab), a.output, solvers, options, elmer, maxwell, elmer2d)
    print(f"results: {a.output}")


def _cores(kind) -> None:
    for supplier, kinds in library.load_cores().items():
        for name, models in kinds.items():
            if kind in (None, name):
                for model, dims in models.items():
                    print(f"{supplier:12}{name:5}{model:20}" + "  ".join(f"{d:g}" for d in dims))


def _materials() -> None:
    for name in library.core_materials():
        m = library.load_core_material(name)
        loss = f"cm={m.cm:g} x={m.x:g} y={m.y:g}" if m.cm is not None else "no loss data"
        print(f"{name:6} mu_r(0)={m.mu(0):7.0f}  mu_r(100 kHz)={m.mu(1e5):7.0f}  {loss}")


def _mesh(a) -> None:
    from .elmer import mesh

    info = mesh.build(tabfile.load(a.tab), a.output, _mesh_options(a), gui=a.gui)
    print(f"{info.msh}: {info.tetrahedra} tetrahedra, {len(info.turns)} turns, 1/{info.sectors} model")


def main(argv=None) -> int:
    a = _parser().parse_args(argv)
    try:
        if a.command == "run":
            _run(a)
        elif a.command == "mesh":
            _mesh(a)
        elif a.command == "cores":
            _cores(a.type)
        else:
            _materials()
    except (ValueError, OSError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
