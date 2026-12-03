# spec.json

Leaf = `[value, TAG, "source"]`, TAG = EXACT_DRAWING | INFERRED | USER | ASSUMPTION | TBD | CONFLICT. A list (tube positions, baffles, rods) is ONE leaf.
mm, kg/s, deg C; rho kg/m3, cp J/kgK, mu Pa s, k W/mK. X along the axis, X = 0 on the channel face of the LEFT tubesheet, Z up, -Y front.
Keys starting with `_` are ignored. `cfd.py init` copies an empty template (`templates/`). Worked: `examples/two_pass/spec.json` (shell_tube),
`examples/double_pipe/` (cad, with `model/build.py`). The project path must be plain ASCII (spaces are fine).

## Both engines
| key | meaning |
|---|---|
| name, title | prefix of the output files (letters, digits, `_`), title of the report |
| type | `shell_tube` or `cad` |
| drawing | {files, revision, read}: free text |
| principle | {diagram, arrangement (required: hot in / out, cold in / out, passes), notes [printed in the report]} |
| run | np 8 (capped by env.json), iter_a 260, iter_b 40 |

## shell_tube
| key | meaning |
|---|---|
| geometry.shell | id, od, length (between the inner tubesheet faces) |
| geometry.tubesheet, tube | t, od / od, t |
| geometry.layout | `positions` [[[y, z, pass], ...], TAG, source] OR pattern tri30 / tri60 / sq / sq45, pitch, otl, lanes [{axis, at, w}], zones [{pass, y: [a, b], z: [a, b]}] |
| geometry.rods | [[y, z, d, x0, x1], ...] dummy tubes, tie rods, sealing bars |
| geometry.partitions | [[side L or R, normal axis y or z, at, from, to], ...] |
| geometry.baffles | [{x (left face), t, axis, from, to}] = plate kept between from..to along the axis (`"z", -999..60` is open above z = 60); disc / doughnut: rmin, rmax |
| geometry.joint | flued: x0, od, t, lip, Rk, Rc, half; or x0, t, profile [[x, r], ...] of the inner surface; leave out when there is none |
| geometry.channel_l, channel_r | id, length (tubesheet face to head tangent line or cover), head_depth (0 = flat, id/4 = 2:1), t |
| geometry.nozzles | NAME: {on shell / left / right, dir +z -z +y -y (+x -x on a cover with off_y, off_z), x, off, id, od, face, flange_od, flange_t}; x is negative on the left channel |
| geometry.saddles | x [..], z_base (negative), w, t |
| streams.shell | name, inlet, outlet, rho, cp, mu, k, Tin, m; or model `convective` with T, h (condensing / isothermal shell) |
| streams.tubes | name, inlet, outlet, rho, cp, mu, k, Tin, m |
| wall | rho, cp, k |
| mesh | nc segments round a tube (8 coarse, 16 fine), ns round the shell, size between tubes (empty = half the smallest gap), dx axial. `cfd.py scale P --cells 0.8` sets them |
| cfdof | base_mm 14, iterations 400, cores |

## cad
| key | meaning |
|---|---|
| geometry | every drawing dimension used by `model/build.py`, as leaves |
| regions | NAME: {kind fluid / solid, step `model/NAME.step`, size (mesh, mm), rho, cp, mu, k, T0} - touching solids share whole faces |
| patches | [{name, region, box [x0, y0, z0, x1, y1, z1] tight round the CAD faces, bc}]; bc: {inlet, m, T}, {outlet}, {wall, T}, {wall, q W/m2}, {wall, h, Ta} as `type` + values |
| turbulence, buoyancy | kOmegaSST or laminar; leave buoyancy false: density is constant, gravity would not move the fluid |
| mesh | curv elements per full circle (14-20) |

Faces shared by two regions are coupled; every other face without a patch is an adiabatic no-slip wall.
