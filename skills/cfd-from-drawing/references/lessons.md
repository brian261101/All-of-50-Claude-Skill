# Experience log
REF = the 4-pass fixed-tubesheet liquid heater (104 tubes, 2.5 m, baffle inside an expansion joint) on which the skill was built. TP2, DP = examples/.
2026-11-30 REF by hand: 500 iterations, wrong until mass conservation and the energy scheme were fixed; 1.103 MW.
2026-12-01 skill on REF: 0.81 M cells 8 min 1.090 MW; 2.63 M cells 1.107 MW (mesh study 1.5 %), all QA PASS, tube h 7 % below Gnielinski, 86 % bypass at baffle 3.
2026-12-01 tests: 2-pass exchanger 0.31 M cells 2.5 min, CFD / hand 0.95; condensing mode 1.02; double pipe (cad) 0.84.
Check outlet balance is not enough: check every pass, every interface and the local mass error (the QA table does).
CfdOF 1.37.3: one fluid region; Jakob porous zone crashes (entered as Darcy-Forchheimer); mass-flow inlet cannot seed turbulence; snappyHexMesh 0.49 M cells took 8.5 min.
FreeCAD animation: adaptive single-shot timer, a fixed 40 ms timer froze MCP. Comets need IntegrationTime (mm / (m/s) = ms).
Ask for liner, operating data and phase before the first run; say ASSUMPTION in every headline number.
2026-12-01 CfdOF cross-check of REF (porous bundle, 0.49 M cells, 400 iterations, flow steady to 0.3 Pa from 300 to 400): bypass at baffle 3 87 % against 87 % in the
CHT; shell dp 6.92 against 5.69 kPa, of which 91 % / 96 % sits at the S2 nozzle mouth under the outer tubes; bundle + baffles 0.51 against 0.31 kPa. Two-pass test: dp 3.63 against 4.28 kPa, 4 min.
Flow through a plane: use face fluxes (exact), not cell-centre velocities (1-3 % off in the CHT, 16 % in coarse CfdOF cells). An implausible total is the hint: always print the net flow beside a share.
One solver at a time: CHT (8) + CfdOF (6) together made both 5-10 times slower.
Comets: 4 points per tail (2 points cut corners). Hide GroundedJoint icons before recording. FreeCAD scales colours to the maximum: give it a capped array.
2026-12-01 self test while packaging: shortening the energy solver (maxIter 150 -> 100) for REF had broken DP (negative temperature in iteration 3); nobody saw it because
only REF and TP2 were rerun. Run `cfd.py selftest DIR` after ANY script change; reference TP2 141.4 kW (0.31 M cells), DP 4.057 kW. Two meshes of TP2 differ by 3.5 %.
