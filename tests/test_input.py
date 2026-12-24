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

from etk import library, tabfile
from etk.elmer.windings import conductor_area
from etk.model import Design
from etk.rules import check_dimensions, fit_problems, layout, window

DATA = library.data_dir()


@pytest.mark.parametrize("name", ["Demo_Planar", "Demo_WireWound"])
def test_demo_files_survive_a_round_trip(name):
    d = tabfile.load(DATA / f"{name}.tab")
    assert tabfile.loads(tabfile.dumps(d)) == d


def test_wirewound_demo_values():
    d = tabfile.load(DATA / "Demo_WireWound.tab")
    a = d.analysis
    assert (d.core_type, d.gap_location, d.gap) == ("RM", 1, 1.0)
    assert (a.primary, a.secondary) == ([2], [1, 3])
    assert [(g.name, g.layers, g.branches) for g in a.groups] == [("pri", [2], 1), ("sec", [1, 3], 2)]
    assert a.frequency == 100e3
    assert a.sweep.frequencies() == pytest.approx([1e3, 1e4, 1e5, 1e6])


def test_inches_are_converted():
    text = (DATA / "Demo_Planar.tab").read_text().replace("\r", "").replace("mm\t", "inches\t", 1)
    d = tabfile.loads(text)
    assert d.d(1) == pytest.approx(64 * 25.4)
    assert d.winding.layers[0].height == pytest.approx(0.25 * 25.4)


@pytest.mark.parametrize("text, hz", [("100kHz", 1e5), ("1.5MHz", 1.5e6), ("50 Hz", 50.0)])
def test_frequency_units(text, hz):
    assert tabfile.parse_frequency(text) == pytest.approx(hz)


@pytest.mark.parametrize("old, new, message", [
    ("15\t", "45\t", "segmentation angle"),
    ("EI\t", "XX\t", "unknown core type"),
    ("100kHz", "100", "needs a number and a unit"),
    ("21.2\t0.25\t1\t", "21.2\t0.25\t1.5\t", "positive integer"),
    ("5\t6\t7\t8\t\t\t%Layers", "5\t6\t7\t\t\t%Layers", "exactly once"),
])
def test_bad_input_is_explained(old, new, message):
    text = (DATA / "Demo_Planar.tab").read_text().replace("\r", "")
    assert old in text
    with pytest.raises(tabfile.TabError, match=message):
        tabfile.loads(text.replace(old, new, 1))


def test_every_library_core_passes_the_dimension_check():
    n = 0
    for kinds in library.load_cores().values():
        for kind, models in kinds.items():
            for dims in models.values():
                check_dimensions(Design(kind, dims))
                n += 1
    assert n == 323


def test_impossible_core_is_rejected():
    with pytest.raises(ValueError, match="D2 must exceed D3"):
        check_dimensions(Design("ETD", [44, 15, 32.5, 22.3, 16.1, 15.2]))


def test_material_tables():
    m = library.load_core_material("3C90")
    assert m.mu(0) == 2300
    assert m.cm == 0.823
    assert library.load_core_material("3E27").cm is None  # permeability only
    with pytest.raises(ValueError, match="not in the library"):
        library.load_core_material("N87")


def test_topdown_layout_matches_the_kit_formulas():
    """MRecSzX, ZPos of DrawWdg in UDMEICore.py, evaluated by hand."""
    d = tabfile.load(DATA / "Demo_Planar.tab")
    turns = layout(d)
    assert len(turns) == 16
    t = next(t for t in turns if t.layer == 3 and t.index == 2)
    path_x = 10.2 + 2 * 0.1 + 3 * 7 + 2 * 2 * 0.05 + 2 * 0.05
    assert t.offset == pytest.approx((path_x - 10.2) / 2)
    assert t.z == pytest.approx(5.1 / 2 - (0.2 + 2 * (0.2 + 0.25 + 0.1)) - 0.05 - 0.125)


def test_concentric_layout_matches_the_kit_formulas():
    d = tabfile.load(DATA / "Demo_WireWound.tab")
    t = next(t for t in layout(d) if t.layer == 2 and t.index == 3)
    radial = 0.1 + 1 + (0.1 + 1 + 0.1)
    assert t.offset == pytest.approx(radial + 0.5 + 0.05)
    assert t.z == pytest.approx(12.4 / 2 - 0.1 - 1 - 0.05 - 2 * 1.1 - 0.5)


def test_fit_check():
    d = tabfile.load(DATA / "Demo_Planar.tab")
    assert fit_problems(d) == []
    d.winding.layers[2].turns = 4
    assert "width" in fit_problems(d)[0]


def test_wire_polygon_area():
    d = tabfile.load(DATA / "Demo_WireWound.tab")
    t = layout(d)[0]
    assert conductor_area(t) == pytest.approx(4 * 0.25 * math.sin(math.pi / 4))
    assert conductor_area(t, equal_area=True) == pytest.approx(math.pi / 4)


def test_ph_core_uses_half_heights():
    """The kit doubles D4 and D5 for PH only."""
    dims = [9.4, 7.5, 3.9, 2.4, 1.8, 2.0, 2.0, 6.5]
    assert window(Design("PH", dims)).z_max == pytest.approx(1.8)
    assert window(Design("P", dims)).z_max == pytest.approx(0.9)
