"""3D of the double pipe, pattern for every spec of type "cad": one touching solid per region.

FreeCAD MCP: the line printed by  cfd.py model PROJECT      headless: cfd.py model PROJECT --headless
Must write: model/<region>.step (path of regions.<name>.step), model/<name>_3D.FCStd, model/stl/*.stl (glass body in the pictures) and
model/model_check.json {valid, volumes_m3: {region: m3}} - the mesh volume is compared with it.  Dimensions come from the spec, never from here.
"""
import json
import os

import FreeCAD as App
import MeshPart
import Part

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
R = os.path.dirname(os.path.abspath(SPEC))
d = json.load(open(SPEC, encoding="utf-8"))
G = {k: v[0] for k, v in d["geometry"].items()}
L, r1, r2, r3 = G["L"], G["r1"], G["r2"], G["r3"]
V = App.Vector


def rod(r):
    return Part.makeCylinder(r, L, V(0, 0, 0), V(1, 0, 0))


P = dict(inner=rod(r1), pipe=rod(r2).cut(rod(r1)), outer=rod(r3).cut(rod(r2)))          # neighbours share their whole face
casing = rod(r3 + 3).cut(rod(r3))
os.makedirs(os.path.join(R, "model", "stl"), exist_ok=True)
for n, s in P.items():
    s.exportStep(os.path.join(R, d["regions"][n]["step"]))
MeshPart.meshFromShape(Shape=casing, LinearDeflection=0.3, AngularDeflection=0.3).write(os.path.join(R, "model", "stl", "body.stl"))
fn = d["name"] + "_3D"
if fn in App.listDocuments():
    App.closeDocument(fn)
doc = App.newDocument(fn)
doc.UnitSystem = "Metric small parts & CNC (mm, mm/min)"
for n, s in list(P.items()) + [("Casing", casing)]:
    doc.addObject("Part::Feature", n).Shape = s
doc.recompute()
doc.saveAs(os.path.join(R, "model", fn + ".FCStd"))
Part.export(doc.Objects, os.path.join(R, "model", fn + ".step"))
json.dump(dict(valid=all(s.isValid() for s in P.values()), volumes_m3={n: s.Volume / 1e9 for n, s in P.items()}),
          open(os.path.join(R, "model", "model_check.json"), "w"))
print("built", fn, {n: round(s.Volume / 1e3, 2) for n, s in P.items()}, "cm3")
