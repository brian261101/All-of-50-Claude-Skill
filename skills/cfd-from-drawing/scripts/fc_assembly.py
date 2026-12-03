"""FreeCAD GUI (through the MCP): <name>_CFD_assembly.FCStd = the equipment and its fluid streams as assembly components.

exec(compile(open(r"...fc_assembly.py", encoding="utf-8").read(), "fa", "exec"), {"__name__": "__main__", "CFD_SPEC": r"...spec.json"})
Needs model/<name>_3D.FCStd and output/assembly/ (cfd.py finish).  Every stream is a Mesh component coloured by the CFD temperature.
VarSet "Control": Explode 0..1 takes the assembly apart, SplitPass 0..1 separates the passes and chambers, SplitBay 0..1 the bays.
"""
import json
import os

import FreeCAD as App
import FreeCADGui as Gui
import Mesh

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
ROOT = os.path.dirname(os.path.abspath(SPEC))
OUT = os.path.join(ROOT, "output")
meta = json.load(open(os.path.join(OUT, "assembly", "assembly.json"), encoding="utf-8"))
name = meta["name"]
V = App.Vector
dn = name.replace("-", "_").replace(" ", "_") + "_CFD_assembly"
for d in list(App.listDocuments().values()):
    if d.Name == dn:
        App.closeDocument(d.Name)
doc = App.newDocument(dn)
doc.UnitSystem = "Metric small parts & CNC (mm, mm/min)"
ctl = doc.addObject("App::VarSet", "Control")
for k in meta["controls"]:
    ctl.addProperty("App::PropertyFloatConstraint", k, "Assembly", "0 = assembled, 1 = apart")
    setattr(ctl, k, (0.0, 0.0, 1.0, 0.05))
asm = doc.addObject("Assembly::AssemblyObject", name.replace("-", "_") + "_Assembly")
asm.Label = "%s assembly: thiet bi va cac dong luu chat" % name
part = {}
for p in meta["parts"]:
    q = doc.addObject("App::Part", "Part_" + p["id"])
    q.Label = p["label"]
    asm.addObject(q)
    for ax, o in zip("xyz", p["offset"]):
        if abs(o) > 1e-9:
            q.setExpression("Placement.Base.%s" % ax, "Control.Explode * %.3f mm" % o)
    part[p["id"]] = q

lo, hi = meta["T"]


def mesh_feature(f, nm, label, parent):
    """coloured PLY -> Mesh::Feature with the vertex colours shown"""
    old = {o.Name for o in doc.Objects}
    Mesh.insert(os.path.join(OUT, "assembly", f + ".ply"), doc.Name)
    o = [q for q in doc.Objects if q.Name not in old][0]
    o.Label = label
    parent.addObject(o)
    o.ViewObject.DisplayMode = "Shaded"
    o.ViewObject.Coloring = True
    return o


# ---- metal parts
src_path = os.path.join(ROOT, "model", name + "_3D.FCStd")
opened = [d for d in App.listDocuments().values() if os.path.normcase(d.FileName or "") == os.path.normcase(src_path)]
src = opened[0] if opened else App.openDocument(src_path, True)
on = meta.get("nozzles", {})


def where(L):
    if L.startswith("Nozzle"):
        return {"shell": "shell", "left": "left", "right": "right"}[on.get(L.split()[-1], "shell")]
    for k, w in (("shell", ("Shell course", "Expansion joint", "Saddle")), ("bundle", ("Left tubesheet", "Right tubesheet", "Baffle", "Rods")), ("left", ("Left channel", "Partition L")),
                 ("right", ("Right channel", "Partition R"))):
        if L.startswith(w):
            return k
    return None


nbody = 0
for o in src.Objects:
    if not o.isDerivedFrom("Part::Feature") or o.Shape.isNull():
        continue
    k = where(o.Label) or (list(part)[0] if meta.get("engine") == "cad" and "fluid" not in o.Label.lower() and o.Label in meta.get("bodies", []) else None)
    if k is None or k not in part:
        continue
    n = doc.addObject("Part::Feature", "Body")
    n.Label = o.Label
    n.Shape = o.Shape.copy()
    part[k].addObject(n)
    v = n.ViewObject
    v.DisplayMode = "Shaded"
    solid = o.Label.startswith(("Saddle", "Baffle", "Partition"))
    v.ShapeColor = (0.42, 0.45, 0.50) if solid else (0.74, 0.77, 0.81)
    v.Transparency = 0 if solid else (60 if "tubesheet" in o.Label else 86)
    nbody += 1
if not opened:
    App.closeDocument(src.Name)

# ---- fluid streams
made, stream = [], {}
for c in meta["components"]:
    if c["part"] not in part:
        continue
    host = part[c["part"]]
    if c.get("split"):                                        # the expression sits on a Part of its own: a Mesh that is recomputed loses its vertex colours
        var, d = c["split"]
        host = doc.addObject("App::Part", "S_" + c["id"])
        host.Label = c["label"]
        part[c["part"]].addObject(host)
        for ax, x in zip("xyz", d):
            if abs(x) > 1e-9:
                host.setExpression("Placement.Base.%s" % ax, "Control.%s * %.3f mm" % (var, x))
    o = mesh_feature(c["id"], c["id"], c["label"], host)
    o.Visibility = bool(c["visible"])
    made.append((c["id"], o.Mesh.CountFacets))
    stream[c["id"]] = o.Name

# ---- native Assembly features: every component grounded, one Exploded View (double-click it in the tree)
native = {}
try:
    import CommandCreateView as CV
    import JointObject as JO
    import UtilsAssembly as UA
    jg = UA.getJointGroup(asm)
    for k, q in part.items():
        j = jg.newObject("App::FeaturePython", "GroundedJoint")
        JO.GroundedJoint(j, q)
        JO.ViewProviderGroundedJoint(j.ViewObject)
        j.Label = "Grounded: " + q.Label
        j.Visibility = False                                  # the red lock icons would sit on every picture
    vg = UA.getViewGroup(asm)
    ev = vg.newObject("App::FeaturePython", "ExplodedView")
    CV.ExplodedView(ev)
    CV.ViewProviderExplodedView(ev.ViewObject)
    ev.Label = "Exploded View"
    moves = []
    for p in meta["parts"]:
        if not any(abs(x) > 1e-9 for x in p["offset"]):
            continue
        mv = asm.newObject("App::FeaturePython", "Move")
        CV.ExplodedViewStep(mv, 0)
        CV.ViewProviderExplodedViewStep(mv.ViewObject)
        mv.MovementTransform = App.Placement(V(*p["offset"]), App.Rotation())
        mv.References = [asm, [part[p["id"]].Name + "."]]
        mv.Label = "Move " + p["label"]
        moves.append(mv)
    ev.Group = moves
    native = dict(grounded=len(part), moves=len(moves))
except Exception as ex:                                       # another FreeCAD version: the Explode slider still works
    native = dict(error=str(ex)[:160])

# ---- legend: coloured bar with temperatures, beside the equipment
bb = App.BoundBox()
for n in doc.Objects:
    if n.isDerivedFrom("Part::Feature"):
        bb.add(n.Shape.BoundBox)
    elif n.isDerivedFrom("Mesh::Feature"):
        bb.add(n.Mesh.BoundBox)
H, w = 0.9 * max(bb.ZLength, 0.25 * bb.XLength), 0.02 * bb.XLength
x0, z0 = bb.XMin - 0.12 * bb.XLength, bb.ZMin + 0.05 * bb.ZLength
g = doc.addObject("App::Part", "Legend")
g.Label = "Thang nhiet do (C)"
g.setExpression("Placement.Base.x", "-Control.Explode * %.1f mm" % (0.32 * bb.XLength))
lg = mesh_feature("legend", "LegendBar", "Thang nhiet do", g)
mx = App.Matrix()
mx.scale(w, 1.0, H)
mx.move(V(x0, bb.YMin, z0))
m_ = lg.Mesh.copy()
m_.transform(mx)
lg.Mesh = m_
for k in range(7):
    a = doc.addObject("App::Annotation", "L%d" % k)
    a.LabelText = ["%.0f C" % (lo + (hi - lo) * k / 6)]
    a.Position = V(x0 + 1.4 * w, bb.YMin, z0 + H * k / 6)
    a.ViewObject.TextColor = (0.1, 0.1, 0.1)
    a.ViewObject.FontSize = 18
    g.addObject(a)
doc.recompute()
fn = os.path.join(OUT, dn + ".FCStd")


def shot(nm, **k):
    for a, b in k.items():
        setattr(ctl_obj(), a, b)
    cur().recompute()
    Gui.updateGui()
    v = Gui.getDocument(cur().Name).activeView()
    v.setCameraType("Orthographic")
    v.viewIsometric()
    v.fitAll()
    Gui.updateGui()
    Gui.Selection.clearSelection()
    Gui.Selection.clearPreselection()
    v.saveImage(os.path.join(OUT, nm), 2400, 1500, "White")


def cur():
    return App.getDocument(dn)


def ctl_obj():
    return cur().getObject("Control")


doc.saveAs(fn)
App.closeDocument(doc.Name)
doc = App.openDocument(fn)                                   # re-open check: colours and expressions must survive
App.setActiveDocument(dn)
bad = [o.Name for o in doc.Objects if o.isDerivedFrom("Mesh::Feature") and (not o.ViewObject.Coloring or len(o.VertexColors) != o.Mesh.CountPoints)]
shot("FreeCAD_assembly.png", Explode=0.0)
shot("FreeCAD_assembly_exploded.png", Explode=1.0)
z = [round(doc.getObject("Part_" + p["id"]).Placement.Base.z, 1) for p in meta["parts"]]
shot("FreeCAD_assembly_split.png", Explode=1.0, SplitPass=1.0, SplitBay=1.0)
for k in meta["controls"]:
    setattr(ctl_obj(), k, 0.0)
doc.recompute()
doc.save()
print(json.dumps(dict(file=fn, bodies=nbody, streams=made, bad_colours=bad, exploded_z=z, native=native)))
