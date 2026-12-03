# Principle to physics (gate 3)
| Service | Model | Left out |
|---|---|---|
| liquid / gas both sides, shell and tube | engine shell_tube, CHT, k-omega SST | buoyancy, variable properties, leakage gaps |
| condensing steam on the shell | streams.shell.model convective (T sat, Nusselt h) | film, drainage; counter / parallel / cross give the same duty |
| jacketed vessel, double pipe, manifold, other | engine cad (tets) | no boundary layers: double pipe was 16 % below Gnielinski |
| shell flow only, user wants CfdOF | cfd.py cfdof (porous bundle) | heat transfer |
Refuse or ask: boiling, two-phase shell flow, film details, natural convection as the driver (density is constant in both engines), tube Re < 4000 with wall functions.
Hand check always: Gnielinski, Kern, effectiveness-NTU. CFD below Kern by half is possible and real when the shell flow bypasses (baffle inside an expansion joint); without bypass it agreed within 10 %.
