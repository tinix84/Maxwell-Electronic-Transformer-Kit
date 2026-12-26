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
import math

import pytest

from etk import library
from etk.elmer import mesh
from etk.elmer.windings import conductor_area, mean_turn_length
from etk.model import Design, Layer, Winding
from etk.rules import layout, window

CORES = library.load_cores()["Ferroxcube"]


def wound(kind, gap_location=0, rect=True, arrangement="topdown", insulation=0.1):
    models = list(CORES[kind].values())
    d = Design(kind, models[len(models) // 2], gap_location=gap_location)
    d.gap = 0.02 * max(d.dims) if gap_location else 0.0
    w = window(d)
    s = min(w.slot_width, w.slot_height) / 6
    layer = Layer(s, s, 2, insulation * s, None if rect else 8)
    d.winding = Winding(arrangement, [layer, layer], 0.02 * s, 0.02 * s, 0.05 * s, 0.2 * s, True)
    return d


@pytest.mark.parametrize("kind", sorted(library.core_dim_count()))
def test_every_shape_builds_with_rectangular_and_round_conductors(kind, tmp_path):
    for i, (gap, rect) in enumerate([(1, True), (3, False)]):
        d = wound(kind, gap, rect, "topdown" if rect else "concentric")
        m = mesh.build(d, tmp_path / str(i))
        assert m.worst_quality > 1e-7
        for r in m.turns:  # volume = cross-section x length, up to the corner facets
            expected = conductor_area(r.turn) * mean_turn_length(d, r.turn) / m.sectors
            assert m.volume_mm3[r.body] == pytest.approx(expected, rel=0.02)


def core_volume(d, tmp_path):
    d.winding = None
    m = mesh.build(d, tmp_path)
    return m.volume_mm3[m.core] * m.sectors


def test_e_core_volume(tmp_path):
    d = Design("E", [42, 29.5, 12.2, 21, 14.8, 15.2, 0, 0], gap_location=1, gap=0.5)
    exact = 2 * 15.2 * (42 * 21 - (29.5 - 12.2) * 14.8) - 12.2 * 15.2 * 0.5
    assert core_volume(d, tmp_path) == pytest.approx(exact, rel=1e-6)


def test_full_opening_keeps_the_core_volume(tmp_path):
    d = Design("ETD", CORES["ETD"]["ETD44/22/15"])
    closed = core_volume(d, tmp_path)
    d.gap_location, d.gap = 3, 1.0
    assert core_volume(d, tmp_path) == pytest.approx(closed, rel=1e-6)


def test_ei_gap_is_cut_from_one_side_only(tmp_path):
    dims = [64, 53.8, 10.2, 10.2, 5.1, 50.8, 0, 5.08]
    closed = core_volume(Design("EI", dims), tmp_path)
    gapped = core_volume(Design("EI", dims, gap_location=1, gap=0.4), tmp_path)
    assert closed - gapped == pytest.approx(10.2 * 50.8 * 0.4, rel=1e-6)


def test_centre_hole_of_pot_core(tmp_path):
    dims = [22, 17.9, 9.4, 13.4, 9.2, 4.4, 3.8, 15]
    solid = core_volume(Design("P", dims[:5] + [0] + dims[6:]), tmp_path)
    hollow = core_volume(Design("P", dims), tmp_path)
    polygon = 24 / 2 * math.sin(2 * math.pi / 24) * 2.2**2
    assert solid - hollow == pytest.approx(polygon * 13.4, rel=1e-6)


def test_overlapping_conductors_are_reported(tmp_path):
    d = wound("ETD")
    d.winding.layer_spacing = -0.5 * d.winding.layers[0].height
    with pytest.raises(ValueError, match="overlap"):
        mesh.build(d, tmp_path)


def test_touching_conductors_are_reported(tmp_path):
    with pytest.raises(ValueError, match="short-circuited"):
        mesh.build(wound("ETD", insulation=0.0), tmp_path)


def test_strips_keep_the_conductor_volume(tmp_path):
    d = wound("ETD", rect=False)
    plain = mesh.build(d, tmp_path)
    strips = mesh.build(d, tmp_path, mesh.MeshOptions(strip=d.winding.layers[0].width / 6))
    for a, b in zip(plain.turns, strips.turns):
        assert strips.volume_mm3[b.body] == pytest.approx(plain.volume_mm3[a.body], rel=1e-6)
    assert len(layout(d)) == len(strips.turns)
