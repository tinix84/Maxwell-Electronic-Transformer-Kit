# Maxwell Electronic Transformer Kit

Transformer models from one design file, solved with **ANSYS Maxwell**, with the
open-source **Elmer FEM**, or with both to compare them.

![3-D view of the planar demo in Elmer](docs/view3d.png)

| Path | Description |
|:-----|:------------|
| `etk/` | command line and Python package: one run for Maxwell and/or Elmer |
| `ElectronicTransformerModel.py` | the original dialog, for use inside Maxwell |
| `CoreUDM/` | core shapes for Maxwell, and the tables that both solvers read |
| `ReadMe.txt` | original notes |

## Use

```bash
python -m etk run CoreUDM/Demo_Planar.tab                          # Elmer
python -m etk run CoreUDM/Demo_Planar.tab --solver maxwell
python -m etk run CoreUDM/Demo_Planar.tab --solver both -f 10kHz 100kHz
```

`-f`, `--passes` and `--error` apply to both solvers; without them the values of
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
| `comparison.csv`, `.png` | both solvers side by side, with the difference in percent |
| `<solver>/impedance.csv`, `.png` | per winding group and frequency: L, R, M, k, leakage, short-circuit R |
| `<solver>/turns_L_*.csv`, `turns_R_*.csv` | full turn-by-turn matrices |
| `<solver>/results.json` | everything above, plus warnings |
| `elmer/view3d.html` | 3-D fields in the browser: B on the core, J on the turns, flux arrows on a cut |
| `elmer/fields_*.vtu` | the same fields of the complete transformer, for ParaView |
| `maxwell/TransformerDesign.aedt` | the solved Maxwell project |
| `design_parameters.tab` | the input; the dialog can load it too |

Mutual inductances are positive when both currents flow in the same sense around
the leg. The Maxwell model reverses the secondary reference direction; the reader
converts this.

## Shared configuration

Both solvers take these from the same place, so a difference between their results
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

**Elmer against theory.** Foils in a closed round window
(`validation/foil_in_closed_window.py`) and the one-dimensional solution (Dowell),
0.3 mm copper, 4 + 4 layers:

| Frequency | R model | R theory | diff. | leakage model | leakage theory | diff. |
|--:|--:|--:|--:|--:|--:|--:|
| DC | 1.328 mΩ | 1.331 mΩ | −0.2 % | 107.3 nH | 108.9 nH | −1.5 % |
| 20 kHz | 1.716 mΩ | 1.699 mΩ | +1.0 % | 107.0 nH | 108.6 nH | −1.5 % |
| 100 kHz | 9.787 mΩ | 9.656 mΩ | +1.4 % | 102.7 nH | 103.5 nH | −0.7 % |
| 300 kHz | 43.60 mΩ | 36.44 mΩ | +19.7 % | 84.97 nH | 86.43 nH | −1.7 % |

At 300 kHz the foil is 2.5 skin depths thick with one element across it. With
surface strips of 0.6 skin depths (`--strip`) the error in R falls to 2.6 %.

**Elmer against a data sheet.** The planar demo is E64/10/50 with PLT64/50/5:
le = 69.7 mm and Ae = 519 mm²
([Ferroxcube](https://en.eeworld.com.cn/datasheet/view/3312952.html)) give
µ0 µr N² Ae / le = 1.08 mH for 8 turns and µr = 1800. The model gives 1.12 mH; it
includes the flux outside the core.

**Self-check.** Elmer evaluates each AC solution in two independent ways (power
theorem and direct current integral). A run stops if they differ by more than 1e-6.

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

## Limits of the Elmer model

- **High frequency.** One element resolves about 1.5 skin depths. The tool adds
  strips if the adaptive frequency needs them and prints a warning from the frequency
  at which the mesh becomes too coarse. Very thin strips on wide PCB tracks can fail
  to mesh; then reduce `--conductor-size`.
- **Kit geometry.** Round wires are polygons as in the kit. With 8 sides they have
  10 % less copper, so R is about 10 % high; `--equal-area-wire` corrects this, but
  then the geometry differs from Maxwell.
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

## Tests

`pip install -e ".[elmer,test]"`, then `python -m pytest`. Tests that need Elmer or
IronPython are skipped if they are missing. IronPython 2.7 is found on the `PATH` or
through `ETK_IRONPYTHON`, for example `mono /opt/ipy/net45/ipy.exe`.

## Licence

Derivative work of ANSYS code that permits this if its notice is kept: see
[NOTICE](NOTICE). gmsh 5.0 is under AGPLv3+ and pyelmer under GPLv3+; this
matters if you distribute a product or offer a service that includes them.
