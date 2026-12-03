# Drawing to 3D (gate 2)
Frame: X along the axis, X = 0 on the channel face of the LEFT tubesheet, Z up, -Y front. Read in this order: GA (overall, nozzles, services,
design data), tubesheet (holes, pitch, lanes), baffles (cuts, positions, flats), partitions + gaskets (passes), joint, channels / heads, schedules.
- Enlarge small details and close every dimension chain: a small decimal beside a flued joint was the lip LENGTH, not the thickness; the chain of the joint told.
- Pass partition + gasket ribs give the passes: count tubes per pass and compare with the BOM total.
- Typical conflicts: overall length against the part stack, nozzle position GA against shell detail, outer tubes crossing the shell ID.
- A baffle inside an expansion joint: ask for a liner (reference exchanger: 83-87 % of the shell flow went around that baffle).
- type cad: model/build.py draws one touching solid per region, exports STEP, writes model_check.json {valid, volumes_m3} and model/stl/*.stl
  (pattern: examples/double_pipe/model/build.py; `cfd.py model P` prints its MCP line, `--headless` runs it without the window).
