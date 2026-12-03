"""CfdOF cross-check of the shell flow: run the cases written by fc_cfdof.py (same scripts as the CfdOF buttons) and compare.

run(spec)  Allmesh.bat + Allrun.bat with the MS-MPI folder in PATH; post(spec)  pressure drop, baffle-plane flows, pictures, cfdof.json
"""
import json
import os
import re
import subprocess

import numpy as np

import foam


def bat(folder, name, env, log):
    """the .bat files need their full path: cmd refuses to look in the current folder when NoDefaultCurrentDirectoryInExePath is set"""
    e = dict(os.environ)
    e["PATH"] = os.path.dirname(env["mpiexec"]) + ";" + e["PATH"]
    with open(os.path.join(folder, log), "w") as fh:
        return subprocess.run(["cmd", "/c", os.path.join(folder, name)], cwd=folder, env=e, stdout=fh, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def run(spec, env):
    d = os.path.join(spec.root, "cfdof")
    m, c = os.path.join(d, "meshCase"), os.path.join(d, "case")
    if not os.path.exists(os.path.join(m, "constant", "polyMesh", "faces")):
        bat(m, "Allmesh.bat", env, "log.Allmesh")
        t = open(os.path.join(m, "log.snappyHexMesh"), errors="replace").read()
        print("mesh:", re.findall(r"Snapped mesh : (cells:\d+)", t)[-1:] or "failed, see cfdof/meshCase/log.*")
    bat(c, "Allrun.bat", env, "log.Allrun")
    print("solver finished, times:", foam.times(c))


def nums(path, key, dtype=float):
    """flat numbers of the first ascii list after key (points, owner, neighbour, internalField ...)"""
    b = open(path, "rb").read()
    i = b.index(key) if key else 0
    m = re.compile(rb"\n(\d+)\s*\n\(").search(b, i)
    j = m.end()
    e = b.index(b"\n)", j)
    return np.array(re.sub(rb"[()]", b" ", b[j:e]).split(), dtype)


class Mesh:
    """ascii polyMesh + phi of a CfdOF case: conservative flow through a staircase plane between cells"""

    def __init__(self, case, time):
        pm = os.path.join(case, "constant", "polyMesh")
        P = nums(os.path.join(pm, "points"), b"", float).reshape(-1, 3)
        F = nums(os.path.join(pm, "faces"), b"", int)
        self.own, self.nei = nums(os.path.join(pm, "owner"), b"", int), nums(os.path.join(pm, "neighbour"), b"", int)
        nf = len(self.own)
        st, k = np.empty(nf, int), 0
        L = F.tolist()
        for i in range(nf):
            st[i] = k
            k += L[k] + 1
        n = F[st]
        keep = np.ones(len(F), bool)
        keep[st] = False
        ids, lab = F[keep], np.repeat(np.arange(nf), n)
        self.fc = np.column_stack([np.bincount(lab, weights=P[ids, j], minlength=nf) for j in range(3)]) / n[:, None]
        ni = len(self.nei)
        c = np.concatenate([self.own, self.nei])
        fi = np.concatenate([np.arange(nf), np.arange(ni)])
        cnt = np.bincount(c)
        self.cc = np.column_stack([np.bincount(c, weights=self.fc[fi, j]) for j in range(3)]) / cnt[:, None]
        t = os.path.join(case, time, "phi")
        self.phi = nums(t, b"internalField", float)
        b = open(t, "rb").read()
        self.bnd = {}
        for m in re.finditer(rb"\n\s+(\w+)\s*\n\s*\{[^}]*?nonuniform List<scalar>\s*\n(\d+)\s*\n\(([^)]*)\)", b[b.index(b"boundaryField"):]):
            self.bnd[m.group(1).decode()] = float(np.array(m.group(3).split(), float).sum())

    def cut(self, x0):
        """faces between cells left and right of x0: (signed phi m3/s towards +X, face centres m)"""
        ni = len(self.nei)
        a, b = self.cc[self.own[:ni], 0] < x0, self.cc[self.nei, 0] < x0
        f = a != b
        return np.where(a[f], self.phi[f], -self.phi[f]), self.fc[:ni][f]


def solver_log(case):
    for f in ("log.porousSimpleFoam", "log.simpleFoam", "log.foamRun"):
        if os.path.exists(os.path.join(case, f)):
            return open(os.path.join(case, f), errors="replace").read()
    return ""


def bays(spec):
    xs = spec.xs()
    e = [xs[1]] + sorted(b.x for b in spec.geo.baffles) + [xs[2]]
    return list(zip(e[:-1], e[1:]))


def pressures(spec, vol, rho):
    """mean shell pressure per baffle bay (Pa above the outlet): CfdOF and, when its case is there, the CHT result"""
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy
    cs = vtk.vtkCellSizeFilter(); cs.SetInputData(vol); cs.Update()
    w = vtk_to_numpy(cs.GetOutput().GetCellData().GetArray("Volume"))
    cc = vtk.vtkCellCenters(); cc.SetInputData(vol); cc.Update()
    c = vtk_to_numpy(cc.GetOutput().GetPoints().GetData()) * 1000
    p = vtk_to_numpy(vol.GetCellData().GetArray("p")) * rho
    r = np.hypot(c[:, 1], c[:, 2])
    out = dict(cfdof=[], cht=[])
    for a, b in bays(spec):
        m = (c[:, 0] > a + 8) & (c[:, 0] < b) & (r < spec.geo.shell.id / 2)
        out["cfdof"].append(float((p[m] * w[m]).sum() / w[m].sum()))
    case = os.path.join(spec.root, "case")
    if foam.times(case) and spec.single_phase():
        import st_post
        g = st_post.Grid(spec, case, foam.times(case)[-1])
        q = g.read("shell", "p_rgh") - 1e5
        ring = g.zone == st_post.Z["ring"]
        for a, b in bays(spec):
            lay = [k for k in range(g.NL) if a + 8 < g.xm[k] < b and g.lay_sh[k]]
            v = np.where((g.reg[lay] == 1) & ~ring[None], g.A2[None] * g.dx[lay][:, None], 0)
            out["cht"].append(float(np.nansum(np.where(g.reg[lay] == 1, q[lay], 0) * v) / v.sum()))
    return out


def capped(path, cap):
    """second speed array limited to cap: FreeCAD scales to the maximum, and one small nozzle turns everything else blue"""
    import vtk
    import vtkio as V
    from vtk.util.numpy_support import vtk_to_numpy
    r = vtk.vtkXMLPolyDataReader(); r.SetFileName(path); r.Update()
    o = r.GetOutput()
    if o.GetPointData().GetArray("Temperature_C"):
        o.GetPointData().RemoveArray("Temperature_C")
    o.GetPointData().AddArray(V.arr(np.minimum(vtk_to_numpy(o.GetPointData().GetArray("Speed_m_s")), cap), "Speed_capped"))
    w = vtk.vtkXMLPolyDataWriter(); w.SetFileName(path); w.SetInputData(o); w.SetDataModeToBinary(); w.Write()


def post(spec, env):
    import vtk
    import vtkio as V
    from vtk.util.numpy_support import vtk_to_numpy
    case, out = os.path.join(spec.root, "cfdof", "case"), os.path.join(spec.root, "output")
    if not foam.times(case):
        foam.of(env, case, "reconstructPar -latestTime", "log.reconstructPar")
    time = foam.times(case)[-1]
    foam.of(env, case, "foamToVTK -latestTime", "log.foamToVTK")
    vd = os.path.join(case, "VTK")
    st, geo = spec.streams.shell, spec.geo

    def read(p, poly=False):
        r = vtk.vtkPolyDataReader() if poly else vtk.vtkUnstructuredGridReader()
        r.SetFileName(p); r.ReadAllScalarsOn(); r.ReadAllVectorsOn(); r.Update()
        return r.GetOutput()

    vol = read(os.path.join(vd, sorted((f for f in os.listdir(vd) if f.endswith(".vtk")), key=len)[-1]))
    pin = read([os.path.join(vd, st.inlet, f) for f in sorted(os.listdir(os.path.join(vd, st.inlet)))][-1], True)
    cs = vtk.vtkCellSizeFilter(); cs.SetInputData(pin); cs.Update()
    a = vtk_to_numpy(cs.GetOutput().GetCellData().GetArray("Area"))
    dp = float((vtk_to_numpy(pin.GetCellData().GetArray("p")) * a).sum() / a.sum() * st.rho)
    rows = []
    R = geo.shell.id / 2e3
    M = Mesh(case, time)
    for b in sorted(geo.baffles, key=lambda q: q.x):
        phi, q = M.cut((b.x + b.t / 2) / 1e3)                      # conservative: sampling cell-centre velocities lost 16 % in the coarse joint cells
        f = st.rho * phi
        r = np.hypot(q[:, 1], q[:, 2])
        v = q[:, 1] if b.get("axis") == "y" else q[:, 2]
        wt = b["to"] if geo.shell.id / 2 - b["to"] > geo.shell.id / 2 + b["from"] else b["from"]
        win = (v > b["to"] / 1e3) if wt == b["to"] else (v < b["from"] / 1e3)
        rows.append(dict(x=b.x, net=float(f.sum()), joint=float(f[r > R * 1.001].sum()), window=float(f[(r <= R * 1.001) & win].sum()), leak=float(f[(r <= R * 1.001) & ~win].sum())))
    inflow = -st.rho * M.bnd.get(st.inlet, 0.0)
    outflow = st.rho * M.bnd.get(st.outlet, 0.0)
    L = solver_log(case)
    res = {k: float(v) for k, v in re.findall(r"Solving for (\w+), Initial residual = ([-\d.e+]+)", L)[-8:]}
    cells = int(re.search(r"cells:\s*(\d+)", foam.of(env, case, "checkMesh -constant", "log.checkMesh")).group(1))
    d = dict(time=time, cells=cells, dp=dp, inflow=inflow, outflow=outflow, baffles=rows, residuals=res, mesh_ok="Mesh OK" in open(os.path.join(case, "log.checkMesh"), errors="replace").read())
    d["pressure"] = pressures(spec, vol, st.rho)
    ref = os.path.join(out, "results.json")
    if os.path.exists(ref):
        q = json.load(open(ref, encoding="utf-8"))
        d["cht"] = dict(dp=q.get("dp_shell"), baffles=q.get("baffles"))
    json.dump(d, open(os.path.join(out, "cfdof.json"), "w"), indent=1)
    print("CfdOF: %d cells, iteration %s, dp shell %.2f kPa%s" % (cells, time, dp / 1e3, " (resolved tubes %.2f)" % (d["cht"]["dp"] / 1e3) if d.get("cht") else ""))
    print("  mass: in %.3f out %.3f kg/s, through the baffle planes %s" % (inflow, outflow, " ".join("%.3f" % r["net"] for r in rows)))
    for i, r in enumerate(rows):
        c = (d.get("cht") or {}).get("baffles")
        print("  baffle %d: net %.2f window %.0f %% leak %.0f %% joint %.0f %%%s" % (i + 1, r["net"], 100 * r["window"] / r["net"], 100 * r["leak"] / r["net"], 100 * r["joint"] / r["net"],
                                                                                " | resolved tubes: joint %.0f %%" % (100 * c[i]["joint"] / c[i]["net"]) if c else ""))
    for k, tot in (("cfdof", dp), ("cht", (d.get("cht") or {}).get("dp"))):
        q = d["pressure"][k]
        if q and tot is not None:
            hi, lo = max(q[0], q[-1]), min(q[0], q[-1])
            d["pressure"][k + "_split"] = dict(inlet=tot - hi, bundle=hi - lo, outlet=lo)
            print("  %-5s dp %.0f Pa = inlet nozzle %.0f + bundle and baffles %.0f + outlet nozzle %.0f" % (k, tot, tot - hi, hi - lo, lo))
    json.dump(d, open(os.path.join(out, "cfdof.json"), "w"), indent=1)
    # ---- sets for FreeCAD + one picture
    vt = os.path.join(out, "vtp_cfdof")
    os.makedirs(vt, exist_ok=True)
    tr = vtk.vtkTransform(); tr.Scale(1000, 1000, 1000)
    tf = vtk.vtkTransformFilter(); tf.SetInputData(vol); tf.SetTransform(tr)
    cp = vtk.vtkCellDataToPointData(); cp.SetInputConnection(tf.GetOutputPort()); cp.Update()
    g = cp.GetOutput()
    sp = np.linalg.norm(vtk_to_numpy(g.GetPointData().GetArray("U")), axis=1)
    g.GetPointData().AddArray(V.arr(sp, "Speed_m_s"))
    g.GetPointData().AddArray(V.arr(np.zeros(len(sp)), "Temperature_C"))
    nrm = (0, 0, 1) if (geo.baffles[0].get("axis") or "y") == "y" else (0, 1, 0)
    pl = vtk.vtkPlane(); pl.SetOrigin(*(0.4 * np.array(nrm))); pl.SetNormal(*nrm)
    c = vtk.vtkCutter(); c.SetInputData(g); c.SetCutFunction(pl); c.Update()
    o = c.GetOutput()
    for nm in [o.GetPointData().GetArrayName(i) for i in range(o.GetPointData().GetNumberOfArrays())]:
        if nm != "Speed_m_s":
            o.GetPointData().RemoveArray(nm)
    for nm in [o.GetCellData().GetArrayName(i) for i in range(o.GetCellData().GetNumberOfArrays())]:
        o.GetCellData().RemoveArray(nm)
    V.write(os.path.join(vt, "plane.vtp"), o)
    rng = np.random.default_rng(4)
    pick = rng.choice(g.GetNumberOfPoints(), 320, replace=False, p=(sp + 1e-6) / (sp + 1e-6).sum())
    V.streamlines(os.path.join(vt, "streamlines.vtp"), g, [g.GetPoint(int(i)) for i in pick], geo.shell.id / 240, 10.0, float(sp.mean()) * 0.02, 0.5 * spec.xs()[3])
    # ---- moving flow of the CfdOF field (fc_animate.py with CFD_SOURCE = "cfdof"): comets coloured by speed
    import animate as A
    pk2 = rng.choice(g.GetNumberOfPoints(), 420, replace=False, p=(sp + 0.5 * sp.mean()) / (sp + 0.5 * sp.mean()).sum())
    V.trace(os.path.join(vt, "anim.vtp"), g, [g.GetPoint(int(i)) for i in pk2], float(sp.mean()) * 0.02, 0.55 * spec.xs()[3])
    LN = A.load_lines(os.path.join(vt, "anim.vtp"), 0.0042 * spec.xs()[3], 0.04 * spec.xs()[3])
    cap = float(np.percentile(sp, 97))
    ad = os.path.join(out, "anim")
    os.makedirs(ad, exist_ok=True)
    med = float(np.median(np.concatenate([x[3] for x in LN])))
    np.savez_compressed(os.path.join(ad, "lines_cfdof.npz"), cfdof_p=np.concatenate([x[0] for x in LN]).astype(np.float32), cfdof_t=np.concatenate([x[1] - x[1][0] for x in LN]).astype(np.float32),
                        cfdof_T=np.concatenate([x[3] for x in LN]).astype(np.float32), cfdof_n=np.array([len(x[0]) for x in LN], np.int32))
    json.dump(dict(name=spec.d.name, T=[0.0, cap], parts={}, streams=[dict(name="cfdof", label="Dòng vỏ CfdOF (màu: vận tốc)", part="", period=0.055 * spec.xs()[3] / 1000 / max(med, 1e-6), vmax=cap)]),
              open(os.path.join(ad, "lines_cfdof.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for n in ("plane", "streamlines"):
        capped(os.path.join(vt, n + ".vtp"), cap)
    json.dump([["plane", "CfdOF: speed, mid plane"], ["streamlines", "CfdOF: streamlines"]], open(os.path.join(vt, "sets.json"), "w"))
    xs = spec.xs()
    act = V.result(os.path.join(vt, "plane.vtp"), "Speed_m_s", 0, float(np.percentile(sp, 97)), light=False)
    V.scene(os.path.join(out, "3D_cfdof_plane.png"), [act], "CfdOF (bó ống = vùng xốp): vận tốc phía vỏ, mặt cắt giữa", (act, "Vận tốc (m/s)"), view=(0, -1e-3, 1) if nrm[2] else (0, -1, 1e-3),
            focus=((xs[1] + xs[2]) / 2, 0, 0), scale=0.30 * geo.shell.length, size=(2200, 1000))
    sl = V.result(os.path.join(vt, "streamlines.vtp"), "Speed_m_s", 0, float(np.percentile(sp, 97)))
    sd = os.path.join(spec.root, "model", "stl")
    body = [V.stl(os.path.join(sd, n + ".stl"), o_) for n, o_ in (("shell", .12), ("joint", .12), ("baffles", .5), ("nozzles", .12)) if os.path.exists(os.path.join(sd, n + ".stl"))]
    V.scene(os.path.join(out, "3D_cfdof_streamlines.png"), body + [sl], "CfdOF: đường dòng phía vỏ, màu theo vận tốc", (sl, "Vận tốc (m/s)"), focus=((xs[1] + xs[2]) / 2, 0, -0.1 * geo.shell.length), scale=0.33 * geo.shell.length)
    return d
