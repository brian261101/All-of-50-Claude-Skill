"""Native CfdOF analysis of the shell side (FreeCAD GUI through the MCP): flow only, tube bundle = CfdOF porous zone (Jakob).

exec(compile(open(r"...fc_cfdof.py", encoding="utf-8").read(), "fo", "exec"), {"__name__": "__main__", "__file__": r"...fc_cfdof.py", "CFD_SPEC": r"...spec.json"})
Writes output/<name>_CfdOF.FCStd (open it in the CfdOF workbench) and the runnable cases cfdof/meshCase, cfdof/case.
CfdOF 1.37 solves ONE fluid region per analysis (no conjugate heat transfer), so this is a cross-check of the shell flow
(pressure drop, baffle / joint bypass) and a way to keep working in the CfdOF GUI; the two-stream heat transfer stays in foamMultiRun.
"""
import importlib
import json
import math
import os
import sys

import FreeCAD as App
import FreeCADGui as Gui
import Part

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
os.environ["CFD_SPEC"] = SPEC
HERE = os.path.dirname(os.path.abspath(globals().get("__file__") or "."))
# the copy this file belongs to wins; a FreeCAD window that ran another copy of the skill before still has that one in sys.path
HERE = next(q for q in (HERE, os.path.expanduser(r"~\.claude\skills\cfd-from-drawing\scripts")) if os.path.exists(os.path.join(q, "spec.py")))
sys.path[:] = [HERE] + [q for q in sys.path if not os.path.exists(os.path.join(q, "fc_shelltube.py"))]
import fc_shelltube as F  # noqa: E402

importlib.reload(F)
from CfdOF import CfdAnalysis, CfdTools  # noqa: E402
from CfdOF.Mesh import CfdMesh, CfdMeshRefinement, CfdMeshTools  # noqa: E402
from CfdOF.Solve import CfdCaseWriterFoam, CfdFluidBoundary, CfdFluidMaterial, CfdInitialiseFlowField, CfdPhysicsSelection, CfdSolverFoam, CfdZone  # noqa: E402

V = App.Vector
b = F.B()
s, g = b.s, b.g
st = s.streams.shell
ROOT = s.root
env = json.load(open(os.path.join(ROOT, "env.json"), encoding="utf-8"))
cfg = s.d.get("cfdof") or {}
base = float(cfg.get("base_mm") or 14.0)

# CfdOF only finds C:\blueCFD-Core-*; an empty preference gets the OpenFOAM that doctor found, a filled one is left alone
pref = App.ParamGet(CfdTools.getPreferencesLocation())
if not pref.GetString("InstallationPath", ""):
    pref.SetString("InstallationPath", env["of_root"])
    print("CfdOF preference InstallationPath was empty, set to", env["of_root"])

name = s.d.name.replace("-", "_").replace(" ", "_")
dn = name + "_CfdOF"
for d in list(App.listDocuments().values()):
    if d.Name == dn:
        App.closeDocument(d.Name)
doc = App.newDocument(dn)
doc.UnitSystem = "Metric small parts & CNC (mm, mm/min)"
fn = os.path.join(ROOT, "output", dn + ".FCStd")
doc.saveAs(fn)

# ---- fluid envelope (no tubes): shell + joint + nozzle stubs - baffles
xa, x0, x1, xr = s.xs()
hot = F.cx(g.shell.id / 2, x0, x1)
jp = s.joint_profile()
if jp:
    hot = hot.fuse(F.revolve([(jp[0][0], 0)] + jp + [(jp[-1][0], 0)]))
ends = {}
for k in (st.inlet, st.outlet):
    n = g.nozzles[k]
    d_ = F.DIR[n.dir]
    off = n.get("off") or 0
    p0 = V(n.x, off, 0) if n.dir[1] == "z" else V(n.x, 0, off)
    L = n.get("face") or g.shell.od
    r0 = 0.6 * g.shell.id / 2
    hot = hot.fuse(Part.makeCylinder(n.id / 2, L - r0, p0 + d_ * r0, d_))
    ends[k] = (p0 + d_ * L, d_)
hot = hot.cut([b.plate(q) for q in g.baffles])
hot = hot.removeSplitter()
dom = doc.addObject("Part::Feature", "HotDomain")
dom.Shape = hot
dom.ViewObject.Transparency = 75

# ---- porous bundle
tb = s.tubes()
do = g.tube.od
ys, zs = [t[0] for t in tb], [t[1] for t in tb]
R = min(g.shell.id / 2 - 2, max(math.hypot(y, z) for y, z, _ in tb) + do / 2 + 1)
bz = Part.makeBox(x1 - x0, max(ys) - min(ys) + do + 4, max(zs) - min(zs) + do + 4, V(x0, min(ys) - do / 2 - 2, min(zs) - do / 2 - 2))
zone = doc.addObject("Part::Feature", "BundleZone")
zone.Shape = F.cx(R, x0, x1).common(bz)
zone.ViewObject.Transparency = 85
ax = 0 if (g.baffles[0].get("axis") or "y") == "y" else 1                  # flow across the bundle: Y or Z
fl = sorted({round(t[ax], 1) for t in tb})
lay = min((q for q in (b_ - a for a, b_ in zip(fl, fl[1:])) if q > 0.3 * do), default=do * 1.1)
same = [abs(t[1 - ax] - u[1 - ax]) for i, t in enumerate(tb) for u in tb[i + 1:] if abs(t[ax] - u[ax]) < 0.3]
trans = min(q for q in same if q > do)

# ---- analysis
an = CfdAnalysis.makeCfdAnalysis("CfdAnalysis")
CfdTools.setActiveAnalysis(an)
an.OutputPath = os.path.join(ROOT, "cfdof")
ph = CfdPhysicsSelection.makeCfdPhysicsSelection()
an.addObject(ph)
ph.Time, ph.Flow, ph.Turbulence, ph.TurbulenceModel = "Steady", "Isothermal", "RANS", "kOmegaSST"
mat = CfdFluidMaterial.makeCfdFluidMaterial("FluidProperties")
an.addObject(mat)
m = dict(mat.Material)
m.update({"Name": "ShellFluid", "Density": "%g kg/m^3" % st.rho, "DynamicViscosity": "%g kg/m/s" % st.mu})
mat.Material = m
ini = CfdInitialiseFlowField.makeCfdInitialFlowField()
an.addObject(ini)
ini.PotentialFlow = False
for k in ("PotentialFlowP", "UseOutletPValue", "UseInletUValues", "UseInletTemperatureValue"):
    if k in ini.PropertiesList:
        setattr(ini, k, False)
so = CfdSolverFoam.makeCfdSolverFoam()
an.addObject(so)
so.MaxIterations = int(cfg.get("iterations") or 400)
so.SteadyWriteInterval = 100
so.Parallel, so.ParallelCores = True, int(cfg.get("cores") or max(2, env.get("np", 6) - 2))

mesh = CfdMesh.makeCfdMesh("HotDomain_Mesh")
mesh.Part = dom
an.addObject(mesh)
mesh.MeshUtility = "snappyHexMesh"
mesh.CharacteristicLengthMax = "%g mm" % base
mesh.CellsBetweenLevels = 2
mesh.EdgeRefinement = 1.0
mesh.NumberOfProcesses, mesh.NumberOfThreads = 1, 1
pin = V(x0 + 23.7, 0.31 * g.shell.id / 2, 0.23 * g.shell.id / 2)
mesh.PointInMesh = {"x": "%g mm" % pin.x, "y": "%g mm" % pin.y, "z": "%g mm" % pin.z}
faces = hot.Faces
bx = [(q.x, q.x + q.t) for q in g.baffles]
baf_f = ["Face%d" % (i + 1) for i, f in enumerate(faces) if any(a - 0.1 < f.BoundBox.XMin and f.BoundBox.XMax < c + 0.1 for a, c in bx)]
ref = CfdMeshRefinement.makeCfdMeshRefinement(mesh)
ref.Label = "RefBaffles"
ref.ShapeRefs = [(dom, tuple(baf_f))]
ref.RelativeLength = 0.25
ref.RefinementThickness = "%g mm" % (0.5 * base)


def face_at(p, n):
    for i, f in enumerate(faces):
        if f.CenterOfMass.distanceToPoint(p) < 2.0 and abs(abs(f.normalAt(0, 0).dot(n)) - 1) < 0.01:
            return "Face%d" % (i + 1)
    raise RuntimeError("nozzle face not found")


fi, fo = face_at(*ends[st.inlet]), face_at(*ends[st.outlet])
for nz, ff in ((st.inlet, fi), (st.outlet, fo)):
    r2 = CfdMeshRefinement.makeCfdMeshRefinement(mesh)
    r2.Label = "Ref" + nz
    r2.ShapeRefs = [(dom, (ff,))]
    r2.RelativeLength = 0.5 if g.nozzles[nz].id > 6 * base else 0.25
    r2.RefinementThickness = "%g mm" % (3 * base)


def bc(label, typ, sub, fs, **kw):
    o = CfdFluidBoundary.makeCfdFluidBoundary()
    an.addObject(o)
    o.BoundaryType = typ
    o.BoundarySubType = sub
    for k, v in kw.items():
        setattr(o, k, v)
    o.Label = label
    o.ShapeRefs = [(dom, tuple(fs))]
    return o


bc(st.inlet, "inlet", "massFlowRateInlet", [fi], MassFlowRate="%g kg/s" % st.m, TurbulenceInletSpecification="intensityAndLengthScale", TurbulenceIntensityPercentage="5",
   TurbulenceLengthScale="%g mm" % (0.07 * g.nozzles[st.inlet].id))
Di = g.nozzles[st.inlet].id / 1e3
Ui = st.m / st.rho / (math.pi / 4 * Di ** 2)
kt = 1.5 * (0.05 * Ui) ** 2
ini.k = "%g m^2/s^2" % kt                                      # CfdOF cannot copy turbulence from a mass-flow inlet
ini.omega = "%g 1/s" % (math.sqrt(kt) / (0.09 ** 0.25 * 0.07 * Di))
ini.Pressure = "0 kg/(m*s^2)"
bc(st.outlet, "outlet", "staticPressureOutlet", [fo], Pressure="0 kg/(m*s^2)")
bc("walls", "wall", "fixedWall", ["Face%d" % (i + 1) for i in range(len(faces)) if "Face%d" % (i + 1) not in (fi, fo)])
po = CfdZone.makeCfdPorousZone()
an.addObject(po)
po.Label = "TubeBundle"
po.ShapeRefs = [(zone, ("Solid1",))]
B_ = sorted(q.x for q in g.baffles)
Bm = (B_[-1] - B_[0]) / (len(B_) - 1) if len(B_) > 1 else g.shell.length / 2
ve = st.m / st.rho / (g.shell.id / 1e3 * (1 - do / trans) * Bm / 1e3)
# CfdOF 1.37.3 crashes on PorousCorrelation = "Jakob" (fluidProperties is a list, read as a dict): the same Jakob formula, entered as
# Darcy-Forchheimer; isotropic across the bundle (triangular pitch), no drag along the tubes as in CfdOF
d0, nu = do / 1e3, st.mu / st.rho
Sl, St = trans / 1e3, lay / 1e3
C_ = 1.0 / St * 0.5 * (1.0 + 0.47 / (Sl / d0 - 1) ** 1.06) * (1.0 / (1 - d0 / Sl)) ** (2.0 - 0.16)
Di_, Fi_ = C_ / d0 * 0.5 * (ve * d0 / nu) ** (1.0 - 0.16), C_ * (ve * d0 / nu) ** (-0.16)
po.PorousCorrelation = "DarcyForchheimer"
po.D1 = po.D2 = "%g 1/m^2" % Di_
po.F1 = po.F2 = "%g 1/m" % Fi_
po.D3, po.F3 = "0 1/m^2", "0 1/m"
po.e1, po.e2, po.e3 = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)
doc.recompute()
# ---- write the cases (the CfdOF buttons "Write mesh case" / "Write case" do the same)
ct = CfdMeshTools.CfdMeshTools(mesh)
ct.writeMesh()
wr = CfdCaseWriterFoam.CfdCaseWriterFoam(an)
wr.writeCase()
doc.recompute()
Gui.activateWorkbench("CfdOFWorkbench")
vw = Gui.getDocument(doc.Name).activeView()
vw.viewIsometric()
vw.fitAll()
doc.save()
print(json.dumps(dict(file=fn, foam=CfdTools.getFoamDir(), runtime=CfdTools.getFoamRuntime(), mesh_case=ct.mesh_case_dir, case=wr.case_folder, solids=len(hot.Solids), valid=hot.isValid(),
                      volume_m3=hot.Volume / 1e9, inlet=fi, outlet=fo, baffle_faces=len(baf_f), trans_mm=trans, layer_mm=lay, v_est=round(ve, 3), D=round(Di_), F=round(Fi_, 1))))
