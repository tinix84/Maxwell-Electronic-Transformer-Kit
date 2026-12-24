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
"""Assemble core, winding, bobbin and air in the symmetry sector and mesh it."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import gmsh

from ..library import mesh_length, region_padding
from ..model import Design
from ..rules import Turn, window
from . import cores, windings
from .cores import MIRRORS, SYMMETRY


@dataclass
class MeshOptions:
    """Element sizes in mm.  None takes the rule in CommonSettings.tab."""

    core_size: float | None = None
    conductor_size: float | None = None
    air_size: float | None = None  # None: largest core dimension / 4
    strip: float | None = None  # width of the surface strips in the conductors (skin effect)
    strip_ratio: float = 3.0
    sheets: int = 1  # split flat conductors into this many layers of elements across the thin side
    scale: float = 1.0  # multiplies all sizes (used by the convergence loop)
    fillets: bool = True
    equal_area_wire: bool = False


@dataclass
class TurnRegion:
    turn: Turn
    body: int
    start: int
    end: int
    surface: int  # faces towards air
    start_edge: int  # outline of the start and end faces
    end_edge: int


@dataclass
class MeshInfo:
    msh: Path
    symmetry: str
    core: int
    air: int
    bobbin: int | None
    turns: list[TurnRegion]
    outer: int
    nodes: int = 0
    tetrahedra: int = 0
    worst_quality: float = 0.0  # smallest inscribed/circumscribed radius ratio
    volume_mm3: dict[int, float] = field(default_factory=dict)  # of the sector, by body id

    @property
    def sectors(self) -> int:
        return len(MIRRORS[self.symmetry])


def _bounds(entities):
    boxes = [gmsh.model.getBoundingBox(*e) for e in entities]
    return [min(b[i] for b in boxes) for i in range(3)], [max(b[i] for b in boxes) for i in range(3, 6)]


def _sector_box(symmetry, lo, hi):
    lo, hi = list(lo), list(hi)
    if symmetry in ("quarter", "half_x"):
        lo[0] = 0.0
    if symmetry in ("quarter", "half_y"):
        lo[1] = 0.0
    return (3, gmsh.model.occ.addBox(*lo, *(b - a for a, b in zip(lo, hi))))


def _on_plane(surface, axis, tol):
    b = gmsh.model.getBoundingBox(2, surface)
    return abs(b[axis]) < tol and abs(b[axis + 3]) < tol


def _electrodes(volumes, symmetry, y0, tol):
    faces = [t for _, t in gmsh.model.getBoundary([(3, v) for v in volumes], oriented=False)]
    if symmetry == "quarter":
        start = [f for f in faces if _on_plane(f, 1, tol)]
        end = [f for f in faces if _on_plane(f, 0, tol)]
    else:
        axis, other, origin = (0, 1, y0) if symmetry == "half_x" else (1, 0, 0.0)
        cut = [f for f in faces if _on_plane(f, axis, tol)]
        positive = [f for f in cut if gmsh.model.occ.getCenterOfMass(2, f)[other] > origin]
        negative = [f for f in cut if f not in positive]
        start, end = (negative, positive) if symmetry == "half_x" else (positive, negative)
    if not start or not end:
        raise RuntimeError(f"no electrode face found on conductor volume {volumes}")
    return start, end


def build(design: Design, folder, options: MeshOptions | None = None, gui: bool = False) -> MeshInfo:
    """Create ``folder``/case.msh and return what the solver setup needs to know."""
    o = options or MeshOptions()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    symmetry = SYMMETRY[design.core_type]
    size = max(abs(x) for x in design.dims)
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("transformer")
    try:
        occ = gmsh.model.occ
        core = cores.build(design, o.fillets)
        occ.synchronize()
        lo, hi = _bounds(core)

        built = windings.build_turns(design, o.equal_area_wire, o.strip, o.strip_ratio, o.sheets)
        bobbin = windings.build_bobbin(design)
        occ.synchronize()
        solids = [v for _, vols in built for v in vols] + ([bobbin] if bobbin else [])
        if solids:
            slo, shi = _bounds(solids)
            y0 = window(design).y0
            # Mirror the sector's extent back to the complete winding.
            slo[0], shi[0] = min(slo[0], -shi[0]), max(shi[0], -slo[0])
            slo[1], shi[1] = min(slo[1], 2 * y0 - shi[1]), max(shi[1], 2 * y0 - slo[1])
            lo, hi = [min(a, b) for a, b in zip(lo, slo)], [max(a, b) for a, b in zip(hi, shi)]
        pad = [region_padding() * (b - a) for a, b in zip(lo, hi)]
        rlo, rhi = [a - p for a, p in zip(lo, pad)], [b + p for b, p in zip(hi, pad)]

        core = occ.intersect(core, [_sector_box(symmetry, rlo, rhi)])[0]
        region = _sector_box(symmetry, rlo, rhi)
        objects = core + solids
        _, children = occ.fragment([region], objects)
        occ.synchronize()

        core_v = sorted({t for c in children[1:1 + len(core)] for _, t in c})
        pieces = iter(sorted({t for _, t in c}) for c in children[1 + len(core):])
        turn_v = []
        for turn, vols in built:
            tags = [next(pieces) for _ in vols]
            if any(len(t) != 1 or t[0] in core_v for t in tags):
                raise ValueError(f"{turn.name} overlaps the core or another conductor; check the winding data")
            turn_v.append([t[0] for t in tags])
        owner_turn = {v: i for i, vols in enumerate(turn_v) for v in vols}
        if len(owner_turn) != sum(map(len, turn_v)):
            raise ValueError("two conductors overlap; check the winding data")
        bobbin_v = [t for t in next(pieces) if t not in owner_turn and t not in core_v] if bobbin else []
        taken = set(core_v) | set(owner_turn) | set(bobbin_v)
        air_v = sorted({t for _, t in gmsh.model.getEntities(3)} - taken)

        owners: dict[int, list[int]] = {}
        for _, v in gmsh.model.getEntities(3):
            for _, f in gmsh.model.getBoundary([(3, v)], oriented=False):
                owners.setdefault(f, []).append(v)
        for f, vols in owners.items():
            if len({owner_turn[v] for v in vols if v in owner_turn}) == 2:
                raise ValueError("two conductors touch and would be short-circuited; give the layers some insulation")

        tol = 1e-5 * size
        ids = iter(range(1, 10**6))
        body_core, body_air = next(ids), next(ids)
        gmsh.model.addPhysicalGroup(3, core_v, body_core, "core")
        gmsh.model.addPhysicalGroup(3, air_v, body_air, "air")
        body_bobbin = next(ids) if bobbin_v else None
        if bobbin_v:
            gmsh.model.addPhysicalGroup(3, bobbin_v, body_bobbin, "bobbin")
        exterior = {f for f, vols in owners.items() if len(vols) == 1}
        regions, used, faces = [], set(), iter(range(2, 10**6))
        for (turn, _), vols in zip(built, turn_v):
            start, end = _electrodes(vols, symmetry, window(design).y0, tol)
            r = TurnRegion(turn, next(ids), *(next(faces) for _ in range(5)))
            gmsh.model.addPhysicalGroup(3, vols, r.body, turn.name)
            gmsh.model.addPhysicalGroup(2, start, r.start, turn.name + "_start")
            gmsh.model.addPhysicalGroup(2, end, r.end, turn.name + "_end")
            inside = set(vols)
            skin = [f for f, sides in owners.items() if len(inside & set(sides)) == 1 and f not in start + end]
            gmsh.model.addPhysicalGroup(2, skin, r.surface, turn.name + "_surface")
            for number, cut, name in ((r.start_edge, start, "_start_edge"), (r.end_edge, end, "_end_edge")):
                outline = gmsh.model.getBoundary([(2, f) for f in cut], combined=True, oriented=False)
                gmsh.model.addPhysicalGroup(1, [c for _, c in outline], number, turn.name + name)
            used |= set(start) | set(end)
            regions.append(r)
        gmsh.model.addPhysicalGroup(2, sorted(exterior - used), 1, "outer")

        volumes = {body_core: sum(occ.getMass(3, v) for v in core_v), body_air: sum(occ.getMass(3, v) for v in air_v)}
        for r, vols in zip(regions, turn_v):
            volumes[r.body] = sum(occ.getMass(3, v) for v in vols)

        _set_sizes(design, o, size, core_v, sorted(owner_turn), bobbin_v)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 1)
        gmsh.option.setNumber("Mesh.MshFileVersion", 2.2)
        if gui:
            gmsh.fltk.run()
        quality = _generate()
        path = folder / "case.msh"
        gmsh.write(str(path))
        n_tet = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
        n_node = len(gmsh.model.mesh.getNodes()[0])
        return MeshInfo(path, symmetry, body_core, body_air, body_bobbin, regions, 1, n_node, n_tet, quality, volumes)
    finally:
        gmsh.model.remove()
        if started:
            gmsh.finalize()


def _generate() -> float:
    """Mesh the model; retry until no tetrahedron is degenerate.

    Thin stacked conductors have many aligned edges, where the Delaunay mesher
    sometimes leaves a flat tetrahedron.  Elmer cannot integrate over those.
    """
    limit = gmsh.option.getNumber("Mesh.MeshSizeFactor")
    try:
        for factor in (1.0, 0.97, 0.94, 0.91):
            for surface_algorithm in (6, 5):  # frontal-Delaunay, Delaunay
                gmsh.model.mesh.clear()
                gmsh.option.setNumber("Mesh.MeshSizeFactor", limit * factor)
                gmsh.option.setNumber("Mesh.Algorithm", surface_algorithm)
                gmsh.option.setNumber("Mesh.Algorithm3D", 1)
                gmsh.model.mesh.generate(3)
                tags = gmsh.model.mesh.getElements(3)[1][0]
                worst = float(min(gmsh.model.mesh.getElementQualities(tags, "gamma")))
                if worst > 1e-7:
                    return worst
    finally:
        gmsh.option.setNumber("Mesh.MeshSizeFactor", limit)
    raise RuntimeError("the mesh has degenerate elements; choose other element sizes")


def _set_sizes(design, o, size, core_v, turn_v, bobbin_v):
    h_core = (o.core_size or mesh_length(design)) * o.scale
    h_coil = (o.conductor_size or mesh_length(design)) * o.scale
    h_air = (o.air_size or size / 4) * o.scale
    gmsh.option.setNumber("Mesh.MeshSizeMax", h_air)

    def points(vols):
        return gmsh.model.getBoundary([(3, v) for v in vols], combined=False, oriented=False, recursive=True)

    gmsh.model.mesh.setSize(gmsh.model.getEntities(0), h_air)
    gmsh.model.mesh.setSize(points(core_v), h_core)
    if design.gap_location:
        # Finer mesh where the flux fringes around the air gap.
        h_gap = min(max(design.gap, h_core / 4), h_core)
        shift = {"EI": design.d(5) / 2, "UI": design.d(4) / 2}.get(design.core_type, 0.0)
        near = [p for p in points(core_v) if abs(gmsh.model.getBoundingBox(*p)[2] - shift) < 1.01 * design.gap]
        if near:
            gmsh.model.mesh.setSize(near, h_gap)
    if bobbin_v:
        gmsh.model.mesh.setSize(points(bobbin_v), h_coil)
    if turn_v:
        gmsh.model.mesh.setSize(points(turn_v), h_coil)
