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
import numpy as np
import pytest

from etk import circuit
from etk.model import Analysis, Design, Group, Layer, Winding

L = np.array([[10.0, 9.0, 8.0], [9.0, 12.0, 9.5], [8.0, 9.5, 11.0]])


def test_series_turns_add_up():
    assert circuit.equal_sharing(L, [[[0, 1, 2]]])[0, 0] == pytest.approx(L.sum())
    assert circuit.connected(L, [[[0, 1, 2]]])[0, 0] == pytest.approx(L.sum())


def test_equal_sharing_divides_by_branches_squared():
    assert circuit.equal_sharing(L, [[[0], [2]]])[0, 0] == pytest.approx((10 + 11 + 16) / 4)


def test_connected_branches_minimise_the_energy():
    """Two coupled inductors in parallel: (L1 L2 - M^2) / (L1 + L2 - 2 M)."""
    exact = (10 * 11 - 8**2) / (10 + 11 - 16)
    assert circuit.connected(L, [[[0], [2]]])[0, 0] == pytest.approx(exact)
    assert exact < circuit.equal_sharing(L, [[[0], [2]]])[0, 0]


def test_leakage_equals_short_circuit_inductance():
    p = circuit.pairs(["a", "b"], L[:2, :2])[0]
    assert p.leakage == pytest.approx(circuit.short_circuit(1j * L, 0, 1).imag)
    assert p.magnetizing + p.leakage == pytest.approx(L[0, 0])


def test_uneven_branches_are_rejected():
    layers = [Layer(1, 1, 3), Layer(1, 1, 2)]
    d = Design("E", [], winding=Winding("concentric", layers), analysis=Analysis("3C90", "copper", [1, 2], []))

    class T:
        def __init__(self, layer):
            self.layer = layer

    turns = [T(1)] * 3 + [T(2)] * 2
    with pytest.raises(ValueError, match="equal branches"):
        circuit.branches(d, turns, [Group("g", [1, 2], 2)])
