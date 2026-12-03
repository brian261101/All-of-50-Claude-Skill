"""FreeCAD GUI (through the MCP): <name>_CFD_results.FCStd = transparent body + CFD result sets (FEM post pipelines).

exec(compile(open(r"...fc_results.py", encoding="utf-8").read(), "fr", "exec"), {"__name__": "__main__", "CFD_SPEC": r"...spec.json"})
Needs the GUI: colours and fields live in the view objects.  Show one result set at a time, each has its own scale.
"""
import json
import os

import FreeCAD as App
import FreeCADGui as Gui

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
ROOT = os.path.dirname(os.path.abspath(SPEC))
raw = json.load(open(SPEC, encoding="utf-8"))
name = raw["name"]
OUT, VT = os.path.join(ROOT, "output"), os.path.join(ROOT, "output", "vtp")
dn = name.replace("-", "_").replace(" ", "_") + "_CFD_results"
was = [d.Name for d in App.listDocuments().values()]
for n in was:
    if n == dn:
        App.closeDocument(n)
doc = App.newDocument(dn)
doc.UnitSystem = "Metric small parts & CNC (mm, mm/min)"
src_path = os.path.join(ROOT, "model", name + "_3D.FCStd")
gb, gr = doc.addObject("App::DocumentObjectGroup", "Body"), doc.addObject("App::DocumentObjectGroup", "CFD_results")
if os.path.exists(src_path):
    opened = [d for d in App.listDocuments().values() if os.path.normcase(d.FileName or "") == os.path.normcase(src_path)]
    src = opened[0] if opened else App.openDocument(src_path, True)
    for o in src.Objects:
        if not o.isDerivedFrom("Part::Feature") or o.Shape.isNull() or "fluid" in o.Label.lower() or o.Label.startswith("Tubes"):
            continue
        n = doc.addObject("Part::Feature", "Body")
        n.Label = o.Label
        n.Shape = o.Shape.copy()
        v = n.ViewObject
        solid = o.Label.startswith(("Saddle", "Baffle"))
        v.DisplayMode = "Shaded"
        v.ShapeColor = (0.42, 0.45, 0.50) if solid else (0.75, 0.78, 0.82)
        v.Transparency = 0 if solid else 88
        n.Visibility = not o.Label.startswith("Rods")
        gb.addObject(n)
    if not opened:
        App.closeDocument(src.Name)
sets = json.load(open(os.path.join(VT, "sets.json")))
made = []
for i, (f, lab) in enumerate(sets):
    p = os.path.join(VT, f + ".vtp")
    if not os.path.exists(p):
        continue
    o = doc.addObject("Fem::FemPostPipeline", f)
    o.Label = lab
    o.read(p)
    gr.addObject(o)
    doc.recompute()
    o.ViewObject.DisplayMode = "Surface"
    if "Temperature_C" in o.ViewObject.getEnumerationsOfProperty("Field"):
        o.ViewObject.Field = "Temperature_C"
    made.append(f)
show = "streamlines_hot" if "streamlines_hot" in made else made[-1]
for f in made:
    doc.getObject(f).Visibility = f == show
r = json.load(open(os.path.join(OUT, "results.json"), encoding="utf-8"))
s = doc.addObject("App::FeaturePython", "CFD_summary")
for k in ("Q", "Th_out", "Tc_out", "U", "dp_shell", "dp_tube"):
    if isinstance(r.get(k), (int, float)):
        s.addProperty("App::PropertyFloat", k, "CFD (PRELIMINARY)")
        setattr(s, k, float(r[k]))
doc.recompute()
v = Gui.getDocument(doc.Name).activeView()
v.setCameraType("Orthographic")
v.viewIsometric()
v.fitAll()
fn = os.path.join(OUT, dn + ".FCStd")
doc.saveAs(fn)
# re-open check: fields and colours must survive the round trip
App.closeDocument(doc.Name)
doc = App.openDocument(fn)
ok = [(o.Name, o.ViewObject.Field) for o in doc.Objects if o.TypeId == "Fem::FemPostPipeline"]
v = Gui.getDocument(doc.Name).activeView()
v.setCameraType("Orthographic")
v.viewIsometric()
v.fitAll()
v.saveImage(os.path.join(OUT, "FreeCAD_view.png"), 1800, 1050, "White")
print(json.dumps(dict(file=fn, sets=ok, shown=show)))
