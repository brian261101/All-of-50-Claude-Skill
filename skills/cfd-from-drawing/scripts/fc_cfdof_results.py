"""FreeCAD GUI (MCP): load the CfdOF result sets (output/vtp_cfdof) into <name>_CfdOF.FCStd as FEM post pipelines.

exec(compile(open(r"...fc_cfdof_results.py", encoding="utf-8").read(), "fp", "exec"), {"__name__": "__main__", "CFD_SPEC": r"...spec.json"})
"""
import json
import os

import FreeCAD as App
import FreeCADGui as Gui

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
ROOT = os.path.dirname(os.path.abspath(SPEC))
name = json.load(open(SPEC, encoding="utf-8"))["name"].replace("-", "_").replace(" ", "_")
OUT, VT = os.path.join(ROOT, "output"), os.path.join(ROOT, "output", "vtp_cfdof")
dn = name + "_CfdOF"
doc = App.getDocument(dn) if dn in App.listDocuments() else App.openDocument(os.path.join(OUT, dn + ".FCStd"))
App.setActiveDocument(dn)
for o in list(doc.Objects):
    if o.TypeId == "Fem::FemPostPipeline":
        doc.removeObject(o.Name)
g = doc.getObject("CfdOF_results") or doc.addObject("App::DocumentObjectGroup", "CfdOF_results")
made = []
for f, lab in json.load(open(os.path.join(VT, "sets.json"))):
    o = doc.addObject("Fem::FemPostPipeline", "R_" + f)
    o.Label = lab
    o.read(os.path.join(VT, f + ".vtp"))
    g.addObject(o)
    doc.recompute()
    o.ViewObject.DisplayMode = "Surface"
    fl = o.ViewObject.getEnumerationsOfProperty("Field")
    o.ViewObject.Field = "Speed_capped" if "Speed_capped" in fl else "Speed_m_s"
    o.Visibility = f == "streamlines"
    made.append(o.Name)
d = json.load(open(os.path.join(OUT, "cfdof.json")))
s = doc.getObject("CfdOF_summary") or doc.addObject("App::FeaturePython", "CfdOF_summary")
vals = dict(dp_shell_kPa=d["dp"] / 1e3, cells=d["cells"])
for i, b in enumerate(d["baffles"]):
    if abs(b["joint"]) > 1e-9:
        vals["baffle%d_joint_bypass_pct" % (i + 1)] = 100 * b["joint"] / b["net"]
for k, v in vals.items():
    if k not in s.PropertiesList:
        s.addProperty("App::PropertyFloat", k, "CfdOF (PRELIMINARY)")
    setattr(s, k, float(v))
for o in doc.Objects:                                         # the CfdOF helpers paint their faces over the model
    if o.Name.startswith(("CfdFluidBoundary", "MeshRefinement", "PorousZone")):
        o.Visibility = False
for n, t in (("HotDomain", 85), ("BundleZone", 92)):
    o = doc.getObject(n)
    if o:
        o.ViewObject.Transparency = t
        o.ViewObject.DisplayMode = "Shaded"
        o.ViewObject.ShapeColor = (0.70, 0.75, 0.82)
        o.Visibility = n == "HotDomain"
doc.recompute()
v = Gui.getDocument(dn).activeView()
v.setCameraType("Orthographic")
v.viewIsometric()
v.fitAll()
Gui.updateGui()
v.saveImage(os.path.join(OUT, "FreeCAD_CfdOF.png"), 2000, 1200, "White")
doc.save()
print(json.dumps(dict(file=doc.FileName, sets=made, values={k: round(x, 3) for k, x in vals.items()})))
