# Maxwell Electronic Transformer Kit

Transformer models from one design file, solved with **ANSYS Maxwell**, with the
open-source **Elmer FEM** in 3-D or 2-D, or with several of them to compare.

![3-D view of the planar demo in Elmer](docs/view3d.png)

| Path | Description |
|:-----|:------------|
| `etk/` | command line and Python package: one run for Maxwell, Elmer 3-D and Elmer 2-D |
| `ElectronicTransformerModel.py` | the original dialog, for use inside Maxwell |
| `CoreUDM/` | core shapes for Maxwell, and the tables that both solvers read |
| `ReadMe.txt` | original notes |

## Use

```bash
python -m etk run CoreUDM/Demo_Planar.tab                          # Elmer, 3-D
python -m etk run CoreUDM/Demo_Planar.tab --solver maxwell
python -m etk run CoreUDM/Demo_Planar.tab --solver both -f 10kHz 100kHz        # Elmer 3-D and Maxwell
python -m etk run CoreUDM/Demo_Planar.tab --solver elmer2d,elmer -f 1kHz 100kHz 10MHz
```

`-f`, `--passes` and `--error` apply to all solvers (the 2-D model needs no passes); without them the values of
the `.tab` file are used. `python -m etk run --help` lists the settings of each
solver, `python -m etk cores ETD` the core library. In Python:

```python
from etk import RunOptions, run, tabfile

results = run(tabfile.load("CoreUDM/Demo_Planar.tab"), "out", solvers=["elmer", "maxwell"],
              options=RunOptions(frequencies=[10e3, 100e3]))
```

`examples/etd44_interleaved_foils.py` defines a transformer without a `.tab` file.

| Output | Content |
|:--|:--|
| `comparison.csv`, `.png` | the solvers side by side, with the difference in percent |
| `<solver>/impedance.csv`, `.png` | per winding group and frequency: L, R, M, k, leakage, short-circuit R |
| `<solver>/turns_L_*.csv`, `turns_R_*.csv` | full turn-by-turn matrices |
| `<solver>/results.json` | everything above, plus warnings |
| `elmer/view3d.html` | 3-D fields in the browser: B on the core, J on the turns, flux arrows on a cut |
| `elmer/fields_*.vtu` | the same fields of the complete transformer, for ParaView |
| `elmer2d/current_*.png` | current density and flux lines in the two cross-sections |
| `maxwell/TransformerDesign.aedt` | the solved Maxwell project |
| `design_parameters.tab` | the input; the dialog can load it too |

Mutual inductances are positive when both currents flow in the same sense around
the leg. The Maxwell model reverses the secondary reference direction; the reader
converts this.

## Shared configuration

All solvers take these from the same place, so a difference between their results
comes from the solver and not from the input:

| Data | File |
|:--|:--|
| design, frequencies, passes, percent error | the `.tab` file |
| core sizes, core materials | `CoreUDM/CoreData.tab`, `CoreUDM/MaterialData/` |
| coil conductivity, air region, element size limit, dimensions per core type | `CoreUDM/CommonSettings.tab` |

The element size limit is a starting point: Maxwell and Elmer refine the mesh in
their own way. The original dialog keeps its own copy of region and element size; a
test checks that the copies agree.

## Install

Python 3.10 or later. `pip install -e .` is enough for Maxwell,
`pip install -e ".[elmer]"` adds gmsh, pyelmer and meshio. Keep `CoreUDM` beside
`etk` (hence `-e`), or set `ETK_DATA_DIR` to it.

**Maxwell.** Copy the folder `CoreUDM` into
`<installation>\syslib\UserDefinedModels\Lib` or into the same path under `userlib`,
and copy it again after each update of this repository. The program is found through
`ANSYSEM_ROOTxxx`; otherwise pass `--maxwell <ansysedt.exe>`. `--non-graphical` needs
2019 R1 or later. If Maxwell is on another computer: `--prepare` writes
`maxwell_job.py`, *Tools > Run Script* runs it there, and `--read` reads the
`maxwell_result.json` that it leaves.

**Elmer.** Install it with the MUMPS solver: the ElmerSolver log must say "MUMPS
library linked in". On Windows take one of the `mpi`
[installers](https://www.nic.funet.fi/pub/sci/physics/elmer/bin/windows/) and check
this line. Set `ELMER_HOME`, or have `ElmerSolver` on the `PATH`. Tested with a source
build of release 26.2.1 on Linux only, with Python 3.13, gmsh 5.0.0 and pyelmer 1.2.1.

## What was tested

**The Maxwell run was never executed in a real Maxwell**, because none was available.
Instead, in IronPython 2.7:

- The job script makes the same calls with the same values as the functions
  `LaunchDraw` and `RunSetup` of the original dialog, for both demo files.
- Start, matrix names, units and signs were tested against a stand-in for `oDesktop`.
  The names of reports and matrix entries differ between versions; the script asks
  Maxwell for them, but this is the part most likely to need a correction.

**Geometry.** The original core scripts were run in IronPython and their CAD calls
repeated in gmsh. For all 15 core types, with three gap and winding variants each,
the Elmer core has the same volume, centre and moments of inertia, and all turns have
the same name, size and position.

**Elmer 3-D against theory.** Foils in a closed round window
(`validation/foil_in_closed_window.py`) and the one-dimensional solution (Dowell),
0.3 mm copper, 4 + 4 layers:

| Frequency | R model | R theory | diff. | leakage model | leakage theory | diff. |
|--:|--:|--:|--:|--:|--:|--:|
| DC | 1.329 mΩ | 1.331 mΩ | −0.1 % | 107.6 nH | 108.9 nH | −1.2 % |
| 20 kHz | 1.715 mΩ | 1.699 mΩ | +0.9 % | 107.4 nH | 108.6 nH | −1.2 % |
| 100 kHz | 9.542 mΩ | 9.656 mΩ | −1.2 % | 102.7 nH | 103.5 nH | −0.7 % |
| 300 kHz | 38.72 mΩ | 36.44 mΩ | +6.3 % | 85.83 nH | 86.43 nH | −0.7 % |
| 1 MHz | 67.18 mΩ | 66.91 mΩ | +0.4 % | 72.58 nH | 73.30 nH | −1.0 % |
| 3 MHz | 118.8 mΩ | 113.3 mΩ | +4.9 % | 67.82 nH | 69.07 nH | −1.8 % |
| 10 MHz | 210.1 mΩ | 207.0 mΩ | +1.5 % | 62.80 nH | 66.34 nH | −5.3 % |

The tool chooses the model of the conductors by the skin depth:

| Conductor thickness | Model | Error of R against theory |
|:--|:--|--:|
| up to 1.5 skin depths | one element across | up to 1.4 % |
| 1.5 to 3 | two or three elements across | up to 10 % |
| above 3 (round wires: 8) | impedance of the surface | up to 6 % |

**Elmer 2-D against theory.** Layers from wall to wall of an ideal core
(`tests/test_planar.py`): R within 0.4 % and leakage within 0.1 % from 100 kHz to 10 MHz. Foils around a round leg
in a closed core: within 1.2 % at 1 and 10 MHz.

**Elmer 2-D against 3-D.** See the next section.

**Elmer against a data sheet.** The planar demo is E64/10/50 with PLT64/50/5:
le = 69.7 mm and Ae = 519 mm²
([Ferroxcube](https://en.eeworld.com.cn/datasheet/view/3312952.html)) give
µ0 µr N² Ae / le = 1.08 mH for 8 turns and µr = 1800. The 2-D model gives
1.15 mH and the 3-D model 1.10 to 1.13 mH, depending on the mesh; both include the flux
outside the core.

**Self-check.** Elmer evaluates each AC solution in two independent ways (power
theorem and direct current integral). A run stops if they differ by more than 1e-6
(1e-4 with the surface impedance).

## How the two models differ

| Maxwell | Elmer |
|:--|:--|
| `UDM*Core.py` draws the geometry | the same shapes in `etk/elmer/cores.py` and `windings.py`, with gmsh |
| full model, closed turns, 1 A per turn | 1/4 or 1/2 model; each turn is cut at a mirror plane and gets two electrodes |
| Eddy Current solver | `WhitneyAVHarmonicSolver`, plus `WhitneyAVSolver` for statics (`--static`) |
| matrix with groups and parallel branches | the same reduction in `etk/circuit.py`; also the result for really connected branches |
| adaptive passes until the energy error is below the percent error | refinement until L and leakage change less than the percent error |
| core loss at the solved field | core loss at a given primary voltage (`--voltage`) |

Not covered: the state-space model for Simplorer. Use `impedance.csv`.

## The 2-D model

`--solver elmer2d` solves two cross-sections and adds their impedances, each for its
share of the turn: one inside the core and one outside it. It handles

- E and EI cores with rectangular conductors: the core window as a plane section, and a
  ring of equal circumference for the end turns in front of the core;
- RM, PQ, P, PH, ETD, EC, EQ and ER cores with any conductor: a ring with the outer legs
  all around, and a ring without them.

It resolves the skin layer at 10 MHz, which a 3-D mesh cannot. It ignores what happens
where the turns leave the core. With a round leg, the inductance at open circuit is too
high once the permeability is low (wire-wound demo: +19 % at 3 MHz, +41 % at 10 MHz against
3-D). A likely cause is the ideal return path of the ring without outer legs. Of the round
cores, only the RM demo was compared with 3-D; the others were only meshed.

## 2-D against 3-D

![Winding inside and outside the core, seen along the axis](docs/comparison/top_view.png)

About half of the winding has no core around it. The 2-D result agrees with 3-D only
because the outside part has its own section. In the planar demo that part carries about
40 % of the leakage and of the resistance, in both models:

![Resistance and leakage inside and outside the core](docs/comparison/planar_inside_outside.png)

If the window section stands for the complete turn, as in a single 2-D drawing, the
leakage comes out 15 to 19 % too high from 10 kHz to 10 MHz, and 20 to 24 % with a core
half as deep:

![Difference of the 2-D results from 3-D for five cases](docs/comparison/difference.png)

| Case (difference from 3-D, 10 kHz to 10 MHz) | Leakage, two sections | Leakage, window only | R shorted, two sections | R shorted, window only |
|:--|--:|--:|--:|--:|
| Planar demo | 0 to +4 % | +15 to +19 % | −10 to +3 % | +1 to +21 % |
| Planar, core half as deep | −2 to +3 % | +20 to +24 % | −13 to 0 % | +2 to +26 % |
| Planar, layers interleaved | +2 to +6 % | +12 to +15 % | −12 to 0 % | −4 to +6 % |
| Wire-wound demo | +9 to +20 % | +9 to +20 % | −27 to +5 % | −27 to +5 % |
| Wire-wound, 18:9 turns, not interleaved | +4 to +18 % | +7 to +18 % | −28 to +3 % | −27 to +5 % |

In the wire-wound demo both sections give the same leakage and resistance: the field
between concentric layers does not reach the outer legs. Its difference from 3-D is mostly
the 3-D mesh. With 0.1 to 0.2 mm between the wires, finer elements move 3-D towards 2-D
(10 MHz, secondary shorted):

| Model | Elements | R | Leakage |
|:--|--:|--:|--:|
| Wire-wound demo, 3-D | 50 260 | 570 mΩ | 87 nH |
| 3-D, 0.7 mm elements at the wires | 80 194 | 476 mΩ | 92 nH |
| 2-D | | 416 mΩ | 104 nH |
| Same core, 3 turns per layer, 3-D | 18 864 | 165 mΩ | 26.2 nH |
| 3-D, 0.4 mm elements at the wires | 60 890 | 139 mΩ | 29.1 nH |
| 2-D | | 125 mΩ | 32.3 nH |

`validation/compare_2d_3d.py` runs the cases and makes all pictures.
[docs/comparison](docs/comparison) has the curves, the inside/outside split and the field
maps of every case, and `comparison.csv` with all numbers.

## Limits of the Elmer models

- **No capacitance.** At several hundred kHz and above, the capacitance between the
  layers shapes the impedance at the terminals. These results are its magnetic part.
- **Ferrite above its useful range.** The kit has the real permeability only, for 3C15
  up to 8.7 MHz, and no loss angle. The last value is used beyond the table.
- **High frequency in 3-D.** Resistance converges slowly near the edges of the
  conductors, and between round wires that almost touch: in the wire-wound demo it is
  about 35 % above 2-D at 10 MHz. Prefer the 2-D model there.
- **Kit geometry.** Round wires are polygons as in the kit. With 8 sides they have
  10 % less copper, so R is about 10 % high; `--equal-area-wire` corrects this, but
  then the geometry differs from Maxwell. The 2-D model always uses the kit's polygons.
- **Linear ferrite**, no saturation and no DC bias. No core eddy currents.
- **Resistance at 20 °C.** Rdc is up to 1 % low because of the mesh.
- **Memory and time** per frequency (2 cores): 1.9 GB and 1 min for 27 000
  tetrahedra, 3.5 GB and 2.7 min for 50 000. UMFPACK is far slower than MUMPS.

Touching or overlapping conductors stop the run instead of giving a short circuit.
Materials without loss data (3E*, 3B7, ...) can be used for everything but core loss.

## Notes on Elmer 26.2.1

These cost time and are handled in the code:

- The default lowest-order edge elements are **wrong in thin conductors** if the
  elements are longer than the skin depth. In the planar demo at 100 kHz the field
  between the layers was more than 10 times too small, with a plausible-looking
  impedance. `Second Kind Basis = True` solves it.
- The tree gauge (default with direct solvers) gave wrong inductances in the
  harmonic solver. It is switched off there.
- Tables are extrapolated beyond their last point, so pulses need flat ends.
- After a MUMPS out-of-memory error Elmer continues with a zero field and reports
  success. The runner reads the log for this.
- With the impedance condition (`Layer Electric Conductivity`) and
  `Linear System Refactorize = False`, only the first excitation is right. The current
  of the others is not even continuous. `Linear System Scaling = False` solves it.

## Tests

`pip install -e ".[elmer,test]"`, then `python -m pytest`. Tests that need Elmer or
IronPython are skipped if they are missing. IronPython 2.7 is found on the `PATH` or
through `ETK_IRONPYTHON`, for example `mono /opt/ipy/net45/ipy.exe`.

## Licence

Derivative work of ANSYS code that permits this if its notice is kept: see
[NOTICE](NOTICE). gmsh 5.0 is under AGPLv3+ and pyelmer under GPLv3+; this
matters if you distribute a product or offer a service that includes them.
