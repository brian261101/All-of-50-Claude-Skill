"""General engine (spec type "cad"): any equipment drawn in FreeCAD as touching solids, one STEP per region.

regions: {name: {kind: fluid|solid, step: "model/x.step", size: mm, rho, cp, mu, k, T0}}
patches: [{name, region, box: [x0, y0, z0, x1, y1, z1] mm (tight box around the faces),
           bc: {type: inlet, m, T} | {type: outlet} | {type: wall, T} | {type: wall, q} | {type: wall, h, Ta}}]
Faces shared by two regions are coupled automatically; every other face is an adiabatic no-slip wall.
gmsh (OCC fragments, tets) -> gmshToFoam -> splitMeshRegions -> foamMultiRun.  No boundary layers: h is indicative only.
"""
import json
import math
import os
import re
import shutil
import subprocess

import numpy as np

import foam

K0 = 273.15


def mesh(s, env, case):
    shutil.rmtree(case, ignore_errors=True)
    os.makedirs(case)
    regs = list(s.d.regions.items())
    g = ['SetFactory("OpenCASCADE");', 'Geometry.OCCTargetUnit="MM";']
    for i, (n, r) in enumerate(regs):
        g.append('v%d() = ShapeFromFile("%s");' % (i, os.path.join(s.root, r.step).replace("\\", "/")))
    if len(regs) > 1:
        g.append("f() = BooleanFragments{ Volume{v0()}; Delete; }{ Volume{%s}; Delete; };" % ",".join("v%d()" % i for i in range(1, len(regs))))
    for i, (n, r) in enumerate(regs):
        g.append('Physical Volume("%s") = {v%d()};' % (n, i))
        g.append("MeshSize{ PointsOf{ Volume{v%d()}; } } = %g;" % (i, r.size))
    e = 0.05
    for j, p in enumerate(s.d.get("patches") or []):
        b = p.box
        g.append("s%d() = Surface In BoundingBox{%s};" % (j, ",".join("%g" % x for x in (b[0] - e, b[1] - e, b[2] - e, b[3] + e, b[4] + e, b[5] + e))))
        i = [n for n, _ in regs].index(p.region)                    # keep only faces of that region (boxes also catch its neighbours)
        g.append("b%d() = Abs(Boundary{ Volume{v%d()}; }); q%d() = {};" % (j, i, j))
        g.append("For a In {0:#s%d()-1}\n For c In {0:#b%d()-1}\n  If (b%d(c) == s%d(a)) q%d() += s%d(a); EndIf\n EndFor\nEndFor\ns%d() = q%d();" % ((j,) * 8))
        g.append('Printf("PATCH %s %%g", #s%d());' % (p.name, j))
        g.append('Physical Surface("%s") = {s%d()};' % (p.name, j))
    mx = max(r.size for _, r in regs)
    g += ["Mesh.MeshSizeMax=%g;" % mx, "Mesh.MeshSizeMin=%g;" % (min(r.size for _, r in regs) * 0.3), "Mesh.MeshSizeFromCurvature=%d;" % int(s.mesh.get("curv") or 20),
          "Mesh.Algorithm3D=1;", "Mesh.Optimize=1;", "Mesh.OptimizeNetgen=0;", "Mesh.MshFileVersion=2.2;", "General.NumThreads=%d;" % env.get("np", 4)]
    gp = os.path.join(case, "geo.geo")
    open(gp, "w").write("\n".join(g))
    r = subprocess.run([env["gmsh"], gp, "-3", "-o", os.path.join(case, "mesh.msh"), "-v", "3"], capture_output=True, text=True, errors="replace", timeout=3000)
    txt = r.stdout + r.stderr
    for n, k in re.findall(r"PATCH (\w+) (\d+)", txt):
        if float(k) < 1:
            raise SystemExit("patch %s: no CAD face inside its box" % n)
    if "Error" in txt or not os.path.exists(os.path.join(case, "mesh.msh")):
        raise SystemExit("gmsh failed: " + "; ".join(x for x in txt.splitlines() if "Error" in x)[:400])
    foam.bare_system(case, [n for n, _ in regs])
    foam.put(os.path.join(case, "system", "fvSchemes"), "dictionary", "fvSchemes", foam.FV_SCHEMES_FLUID)
    foam.put(os.path.join(case, "system", "fvSolution"), "dictionary", "fvSolution", "solvers {}")
    foam.of(env, case, "gmshToFoam mesh.msh", "log.gmshToFoam")
    foam.of(env, case, ["transformPoints", "scale=(0.001 0.001 0.001)"], "log.transform")
    if len(regs) > 1:
        foam.of(env, case, "splitMeshRegions -cellZones -overwrite", "log.split")
    else:
        os.makedirs(os.path.join(case, "constant", regs[0][0]), exist_ok=True)
        shutil.move(os.path.join(case, "constant", "polyMesh"), os.path.join(case, "constant", regs[0][0], "polyMesh"))
    flow = {p.name for p in s.d.get("patches") or [] if p.bc.type in ("inlet", "outlet")}
    for n, _ in regs:                                   # gmshToFoam calls everything "patch": wall functions need "wall"
        bp = os.path.join(case, "constant", n, "polyMesh", "boundary")
        t = open(bp, errors="replace").read()
        for nm in re.findall(r"\n\s+(\w+)\s*\n\s*\{\s*type\s+patch;", t):
            if nm not in flow:
                t = re.sub(r"(\n\s+%s\s*\n\s*\{\s*type\s+)patch;" % nm, r"\1wall;", t)
        open(bp, "w", newline="\n").write(t)
    out = {}
    for n, q in regs:
        t = foam.of(env, case, "checkMesh -region %s -constant" % n)
        vol = float(re.search(r"Total volume = ([\d.eE+-]+)", t).group(1).rstrip("."))
        nc = int(re.search(r"cells:\s+(\d+)", t).group(1))
        out[n] = dict(cells=nc, volume_m3=vol, patches=patches(case, n))
        print("%s: cells %d volume %.6f m3 patches %s" % (n, nc, vol, out[n]["patches"]))
    return out


def patches(case, r):
    t = open(os.path.join(case, "constant", r, "polyMesh", "boundary"), errors="replace").read()
    return {n: (ty, int(nf)) for n, ty, nf in re.findall(r"\n\s+(\w+)\s*\n\s*\{\s*type\s+(\w+);.*?nFaces\s+(\d+);", t, re.S) if int(nf) > 0}


def area_vec(case, r, patch):
    """sum of face area vectors (m2) from the ascii / binary polyMesh through foam text"""
    pm = os.path.join(case, "constant", r, "polyMesh")
    t = open(os.path.join(pm, "boundary"), errors="replace").read()
    m = re.search(r"\n\s+%s\s*\n\s*\{.*?nFaces\s+(\d+);.*?startFace\s+(\d+);" % patch, t, re.S)
    nf, sf = int(m.group(1)), int(m.group(2))
    P = read_points(os.path.join(pm, "points"))
    F = read_faces(os.path.join(pm, "faces"), sf, nf)
    S = np.zeros(3)
    for f in F:
        a = P[f]
        for i in range(1, len(f) - 1):
            S += 0.5 * np.cross(a[i] - a[0], a[i + 1] - a[0])
    return S


def read_points(p):
    b = open(p, "rb").read()
    h = b[:1200]
    i = re.search(rb"\n(\d+)\s*\(", b)
    n, j = int(i.group(1)), i.end()
    if re.search(rb"format\s+binary", h):
        return np.frombuffer(b, "<f8", 3 * n, j).reshape(n, 3)
    return np.array(re.sub(rb"[()]", b" ", b[j:]).split()[:3 * n], float).reshape(n, 3)


def read_faces(p, start, n):
    b = open(p, "rb").read()
    if re.search(rb"format\s+binary", b[:1200]):
        i = re.search(rb"\n(\d+)\s*\(", b)                         # compact list: offsets then labels
        k, j = int(i.group(1)), i.end()
        off = np.frombuffer(b, "<i4", k, j)
        i2 = re.search(rb"(\d+)\s*\(", b[j + 4 * k + 1:])
        lab = np.frombuffer(b, "<i4", int(i2.group(1)), j + 4 * k + 1 + i2.end())
        return [lab[off[q]:off[q + 1]] for q in range(start, start + n)]
    rows = re.findall(rb"\n\d+\(([\d ]+)\)", b)
    return [np.array(x.split(), int) for x in rows[start:start + n]]


def temperatures(s):
    """(prescribed temperatures of the patches, is a heat flux prescribed somewhere)"""
    bc = [p.bc for p in s.d.get("patches") or []]
    return [b.get(k) for b in bc for k in ("T", "Ta") if b.get(k) is not None], any(b.get("q") is not None for b in bc)


def write_case(s, case):
    regs = s.d.regions
    P = {p.name: p for p in s.d.get("patches") or []}
    Ts, flux = temperatures(s)
    solvers, fun = {}, []
    summ = json.load(open(os.path.join(case, "mesh_summary.json")))
    I = "value $internalField"
    for r, q in regs.items():
        pt = summ[r]["patches"]
        T0 = (q.get("T0") if q.get("T0") is not None else (sum(Ts) / len(Ts) if Ts else 20.0)) + K0
        fluid = q.kind == "fluid"
        solvers[r] = "fluid" if fluid else "solid"
        inl = [P[n] for n in pt if n in P and P[n].bc.type == "inlet"]
        lam = (s.d.get("turbulence") or "kOmegaSST") == "laminar"
        U0, k, om = 0.1, 1e-4, 10.0
        if fluid and inl:
            S = area_vec(case, r, inl[0].name)
            A = np.linalg.norm(S)
            U0 = inl[0].bc.m / q.rho / A
            D = math.sqrt(4 * A / math.pi)
            k = 1.5 * (0.05 * U0) ** 2
            om = math.sqrt(k) / (0.09 ** 0.25 * 0.07 * D)
        F = {n: {} for n in ("U", "p", "p_rgh", "T", "k", "omega", "nut", "alphat")}
        for n, (ty, nf) in pt.items():
            bc = P[n].bc if n in P else None
            cp = ty == "mappedWall"
            t = bc.type if bc else "wall"
            if t == "inlet":
                S = area_vec(case, r, n)
                A = np.linalg.norm(S)
                v = -S / A * (bc.m / q.rho / A)
                F["U"][n] = ["type fixedValue", "value uniform (%.6g %.6g %.6g)" % tuple(v)]
                F["p_rgh"][n] = ["type fixedFluxPressure", I]
                F["T"][n] = ["type fixedValue", "value uniform %.6g" % (bc.T + K0)]
                F["k"][n], F["omega"][n] = ["type fixedValue", "value uniform %.4g" % k], ["type fixedValue", "value uniform %.4g" % om]
                F["nut"][n] = F["alphat"][n] = ["type calculated", "value uniform 0"]
                print("%s inlet %s: area %.6f m2 U %.3f m/s" % (r, n, A, np.linalg.norm(v)))
            elif t == "outlet":
                F["U"][n] = ["type pressureInletOutletVelocity", "value uniform (0 0 0)"]
                F["p_rgh"][n] = ["type fixedValue", I]
                F["T"][n] = ["type inletOutlet", "inletValue uniform %.6g" % T0, I]
                F["k"][n], F["omega"][n] = ["type inletOutlet", "inletValue uniform %.4g" % k, I], ["type inletOutlet", "inletValue uniform %.4g" % om, I]
                F["nut"][n] = F["alphat"][n] = ["type calculated", "value uniform 0"]
            else:
                F["U"][n] = ["type noSlip"]
                F["p_rgh"][n] = ["type fixedFluxPressure", I]
                if cp:
                    F["T"][n] = ["type coupledTemperature", "Tnbr T", I]
                elif bc and bc.get("T") is not None:
                    F["T"][n] = ["type fixedValue", "value uniform %.6g" % (bc.T + K0)]
                elif bc and bc.get("q") is not None:
                    F["T"][n] = ["type externalTemperature", "q uniform %g" % bc.q, I]
                elif bc and bc.get("h") is not None:
                    F["T"][n] = ["type externalTemperature", "Ta constant %.6g" % (bc.Ta + K0), "h uniform %g" % bc.h, I]
                else:
                    F["T"][n] = ["type zeroGradient"]
                F["k"][n], F["omega"][n] = ["type kqRWallFunction", I], ["type omegaWallFunction", I]
                F["nut"][n] = ["type nutkWallFunction", "value uniform 0"]
                F["alphat"][n] = ["type compressible::alphatJayatillekeWallFunction", "Prt 0.85", "value uniform 0"]
            F["p"][n] = ["type calculated", I]
        z = os.path.join(case, "0", r, "")
        if not fluid:
            foam.put(z + "T", "volScalarField", "T", foam.field("0 0 0 1 0 0 0", "%.6g" % T0, F["T"]))
            foam.write_solid_dicts(case, r, q)
            continue
        for n, d, v, c in (("U", "0 1 -1 0 0 0 0", "(0 0 0)", "volVectorField"), ("p", "1 -1 -2 0 0 0 0", "1e5", ""), ("p_rgh", "1 -1 -2 0 0 0 0", "1e5", ""), ("T", "0 0 0 1 0 0 0", "%.6g" % T0, ""),
                           ("k", "0 2 -2 0 0 0 0", "%.4g" % k, ""), ("omega", "0 0 -1 0 0 0 0", "%.4g" % om, ""), ("nut", "0 2 -1 0 0 0 0", "0", ""), ("alphat", "1 -1 -1 0 0 0 0", "0", "")):
            if lam and n in ("k", "omega", "nut", "alphat"):
                continue
            foam.put(z + n, c or "volScalarField", n, foam.field(d, v, F[n]))
        foam.write_fluid_dicts(case, r, q, "laminar" if lam else "kOmegaSST", "(0 0 -9.81)" if s.d.get("buoyancy") else "(0 0 0)")
        foam.limiter(case, r, Ts, flux)
        for p in inl:
            fun.append(("p_in_%s" % r, r, p.name, "areaAverage", "", "p_rgh"))
        for n in pt:
            if n in P and P[n].bc.type == "outlet":
                fun.append(("T_out_%s" % r, r, n, "average", "weightField phi;", "T"))
    foam.write_control(case, solvers, s.run.iter_a, 20, fun)
    foam.decompose_dict(case, solvers, s.run.np)
    return solvers


def streams(s):
    """{region: D(m, cp, Tin)} of fluid regions with one inlet (for the balance)"""
    out = {}
    for r, q in s.d.regions.items():
        inl = [p for p in s.d.get("patches") or [] if p.region == r and p.bc.type == "inlet"]
        if q.kind == "fluid" and inl:
            m = sum(p.bc.m for p in inl)
            out[r] = dict(m=m, cp=q.cp, Tin=sum(p.bc.m * p.bc.T for p in inl) / m)
    return out


def finish(s, env, case, out, time, solvers, only=None):
    import vtk
    import vtkio as V
    import st_post
    from vtk.util.numpy_support import vtk_to_numpy
    res = dict(name=s.d.name, time=time, hist={}, streams={}, single=False)
    for r, q in streams(s).items():
        T = foam.monitor(case, r, "T_out_" + r)
        p = foam.monitor(case, r, "p_in_" + r)
        To = list(T.values())[-1] - K0
        res["streams"][r] = dict(q, T_out=To, Q=q["m"] * q["cp"] * (To - q["Tin"]), dp=list(p.values())[-1] - 1e5)
        res["hist"]["T_out_" + r] = [(k, v - K0) for k, v in T.items()]
        res["hist"]["dp_" + r] = [(k, v - 1e5) for k, v in p.items()]
    summ = json.load(open(os.path.join(case, "mesh_summary.json")))
    res["wall_Q"] = {}
    for r in solvers:
        tot = {}
        pth = os.path.join(case, "postProcessing", r, "wallHeatFlux", time, "wallHeatFlux.dat")
        for x in open(pth) if os.path.exists(pth) else []:
            t = x.split()
            if len(t) > 4 and not x.startswith("#") and abs(float(t[4])) > 1e-9:
                tot[t[1]] = float(t[4])
        res["wall_Q"][r] = tot
    rows = []

    def add(n, v, lim, ok, warn=False):
        rows.append((n, v, lim, "PASS" if ok else ("WARN" if warn else "FAIL")))

    Qs = [x["Q"] for x in res["streams"].values()]
    ext = sum(q for r, t in res["wall_Q"].items() for n, q in t.items() if not n.endswith(tuple("_to_" + x for x in solvers)))
    if Qs:
        big = max(abs(x) for x in Qs) or 1.0
        add("Cân bằng nhiệt toàn hệ", "%.2f %%" % (100 * abs(sum(Qs) - ext) / big), "1.5 %", abs(sum(Qs) - ext) / big < 0.015)
    pairs = {}
    for r, t in res["wall_Q"].items():
        for n, q in t.items():
            m = re.match(r"(\w+)_to_(\w+)$", n)
            if m:
                pairs.setdefault(tuple(sorted(m.groups())), []).append(abs(q))
    for k, v in pairs.items():
        if len(v) == 2:
            d = abs(v[0] - v[1]) / max(v)
            add("Nhiệt qua mặt chung " + " - ".join(k), "%.2f %%" % (100 * d), "0.5 %", d < 0.005)
    for k, Hh in res["hist"].items():
        if k.startswith("T_out"):
            old = [v for i, v in Hh if i <= Hh[-1][0] - 25]
            dr = abs(Hh[-1][1] - old[-1]) if old else 99
            add("Trôi 25 vòng cuối, " + k, "%.3f K" % dr, "0.1 K", dr < 0.1)
    for reg, c in st_post.continuity(case).items():
        add("Sai số khối lượng cục bộ, " + reg, "%.1e" % c, "0.05", c < 0.05)
    rows += [foam.range_row(case, time, r, *temperatures(s)) for r, k in solvers.items() if k == "fluid"]
    for r, q in summ.items():
        add("checkMesh, " + r, "OK" if q.get("checkMesh") else "lỗi", "OK", bool(q.get("checkMesh")))
        if q.get("dV_percent") is not None:
            add("Thể tích lưới so với CAD, " + r, "%.2f %%" % q["dV_percent"], "2 %", abs(q["dV_percent"]) < 2)
    if Qs:
        rows.append(foam.study(s, sum(q["cells"] for q in summ.values()), dict(Q=max(Qs, key=abs))))
    res["qa"], res["mesh"] = rows, summ
    json.dump(res, open(os.path.join(out, "results.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for r, x in res["streams"].items():
        print("%s: T %.2f -> %.2f C, Q %.2f kW, dp %.3f kPa" % (r, x["Tin"], x["T_out"], x["Q"] / 1e3, x["dp"] / 1e3))
    for q in rows:
        print("  %-4s %s: %s (%s)" % (q[3], q[0], q[1], q[2]))
    fails = [q for q in rows if q[3] == "FAIL"]
    import cfd
    cfd.gates(s.root, qa="PASS" if not fails else "FAIL: " + "; ".join(q[0] for q in fails))
    if only == "post":
        return 0
    # ---- fields -> slices, surfaces, streamlines
    vt = os.path.join(out, "vtp")
    os.makedirs(vt, exist_ok=True)
    grids, sets = {}, []
    for r in solvers:
        foam.of(env, case, "foamToVTK -region %s -time %s -noFaceZones" % (r, time), "log.vtk." + r)
        base = os.path.join(case, "VTK", r)
        fs = [f for f in os.listdir(base) if f.endswith(".vtk")] if os.path.isdir(base) else []
        if not fs:
            base = os.path.join(case, "VTK")
            fs = [f for f in os.listdir(base) if f.endswith(".vtk") and r in f]
        rd = vtk.vtkUnstructuredGridReader(); rd.SetFileName(os.path.join(base, sorted(fs)[-1])); rd.ReadAllScalarsOn(); rd.ReadAllVectorsOn(); rd.Update()
        tr = vtk.vtkTransform(); tr.Scale(1000, 1000, 1000)
        tf = vtk.vtkTransformFilter(); tf.SetInputData(rd.GetOutput()); tf.SetTransform(tr); tf.Update()
        g = tf.GetOutput()
        cp = vtk.vtkCellDataToPointData(); cp.SetInputData(g); cp.Update()
        o = cp.GetOutput()
        o.GetPointData().AddArray(V.arr(vtk_to_numpy(g.GetPointData().GetArray("T") if g.GetPointData().GetArray("T") else o.GetPointData().GetArray("T")) - K0, "Temperature_C"))
        if o.GetPointData().GetArray("U"):
            o.GetPointData().AddArray(V.arr(np.linalg.norm(vtk_to_numpy(o.GetPointData().GetArray("U")), axis=1), "Speed_m_s"))
        grids[r] = o
    bb = np.array([g.GetBounds() for g in grids.values()])
    lo, hi = bb[:, ::2].min(0), bb[:, 1::2].max(0)
    mid, ext_ = (lo + hi) / 2, hi - lo
    ax = int(np.argmin(ext_)) if ext_.min() < 0.8 * ext_.max() else 1
    views = {"y": 1, "z": 2, "x": 0}
    for nm, a in sorted(views.items(), key=lambda q: 0 if q[1] == 1 else 1)[:2 if ext_.min() > 0 else 1]:
        app = vtk.vtkAppendPolyData()
        for r, g in grids.items():
            pl = vtk.vtkPlane(); o_ = mid.copy(); o_[a] += 1e-3 * ext_[a]; pl.SetOrigin(*o_); n_ = [0, 0, 0]; n_[a] = 1; pl.SetNormal(*n_)
            c = vtk.vtkCutter(); c.SetInputData(g); c.SetCutFunction(pl); c.Update()
            app.AddInputData(clean(c.GetOutput(), V))
        app.Update()
        V.write(os.path.join(vt, "plane_%s.vtp" % nm), app.GetOutput())
        sets.append(("plane_" + nm, "Plane %s = mid" % nm))
    for r, g in grids.items():
        if solvers[r] == "solid":
            sf = vtk.vtkGeometryFilter(); sf.SetInputData(g); sf.Update()
            V.write(os.path.join(vt, "solid_%s.vtp" % r), clean(sf.GetOutput(), V))
            sets.append(("solid_" + r, "Solid " + r))
        else:
            gg = vtk.vtkUnstructuredGrid(); gg.DeepCopy(g)
            n = gg.GetNumberOfPoints()
            sp = vtk_to_numpy(gg.GetPointData().GetArray("Speed_m_s"))
            rng = np.random.default_rng(3)
            pick = rng.choice(n, min(150, n), replace=False, p=(sp + 1e-9) / (sp + 1e-9).sum())
            k = V.streamlines(os.path.join(vt, "streamlines_%s.vtp" % r), gg, [gg.GetPoint(int(i)) for i in pick], float(ext_.max()) / 500, float(ext_.max()) / 250, float(sp.mean()) * 0.01, float(ext_.max()) * 8)
            if k:
                sets.append(("streamlines_" + r, "Streamlines " + r))
    json.dump(sets, open(os.path.join(vt, "sets.json"), "w"))
    sd = os.path.join(s.root, "model", "stl")
    body = [os.path.join(sd, f) for f in os.listdir(sd)] if os.path.isdir(sd) else []
    figs = []
    sc = 0.30 * float(np.linalg.norm(ext_)) + 0.12 * float(ext_.max())
    foc = tuple(mid - np.array([0, 0, 0.16 * sc]))
    for f, lab in sets:
        a = V.result(os.path.join(vt, f + ".vtp"), "Temperature_C", *V.vrange(os.path.join(vt, f + ".vtp"), "Temperature_C"), light="plane" not in f)
        ttl = {"plane": "Trường nhiệt độ, mặt cắt " + f[-1].upper(), "solid": "Nhiệt độ phần rắn: " + f[6:], "streamlines": "Đường dòng: " + f[12:]}[f.split("_")[0]]
        vw = {"plane_z": (-.3, -.6, 1.2), "plane_x": (-1, -.6, .4)}.get(f, (-.55, -1, .62))
        V.scene(os.path.join(out, "3D_%s.png" % f), [V.stl(b, .12, color=(.6, .64, .7)) for b in body] + [a], ttl, (a, "Nhiệt độ (°C)"), view=vw, focus=foc, scale=sc)
        figs.append(("3D_%s.png" % f, ttl))
    moving(s, res, grids, solvers, out, only == "video")
    if only in ("animate", "video"):
        return 0
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    st_post.convergence(res["hist"], out, plt)
    report(s, res, figs, env, out)
    print("QA:", "PASS" if not fails else "FAIL %d" % len(fails))
    return 0 if not fails else 1


def moving(s, res, grids, solvers, out, with_video):
    """moving flow (animate.flow): one stream per fluid region, the body STL as glass, solid regions coloured by temperature"""
    import vtk
    import animate as A
    import vtkio as V
    from vtk.util.numpy_support import vtk_to_numpy
    vt, sd = os.path.join(out, "vtp"), os.path.join(s.root, "model", "stl")
    bb = np.array([g.GetBounds() for g in grids.values()])
    lo, hi = bb[:, ::2].min(0), bb[:, 1::2].max(0)
    L, H = float((hi - lo).max()), float(np.sort(hi - lo)[1])
    fl = [r for r in grids if solvers[r] == "fluid"]
    parts = {"body": [0, 0, 1.3 * H]}
    parts.update({"s_" + r: [0, 0, 0] for r in grids if solvers[r] == "solid"})
    parts.update({"f_" + r: [0, 0, -1.3 * H * (i + 1)] for i, r in enumerate(fl)})
    streams, meshes = [], []
    rng = np.random.default_rng(9)
    for r in fl:
        g = vtk.vtkUnstructuredGrid(); g.DeepCopy(grids[r])
        sp = vtk_to_numpy(g.GetPointData().GetArray("Speed_m_s"))
        w = sp + 0.4 * sp.mean()
        ids = rng.choice(g.GetNumberOfPoints(), min(320, g.GetNumberOfPoints()), replace=False, p=w / w.sum())
        p = os.path.join(vt, "anim_%s.vtp" % r)
        o = V.trace(p, g, [g.GetPoint(int(i)) for i in ids], float(sp.mean()) * 0.02, 0.6 * L)
        ln = A.load_lines(p, 0.006 * L, 0.04 * L) if o is not None else []
        if ln:
            streams.append(dict(name=r, label="Dòng " + r, part="f_" + r, lines=ln))
    if not streams:
        return
    for f in sorted(os.listdir(sd)) if os.path.isdir(sd) else []:
        m = A.stl_mesh(os.path.join(sd, f), target=12000)
        if m:
            meshes.append(dict(name=f[:-4], group="shell", part="body", color=[.55, .62, .72], opacity=.16, p=m[0], t=m[1]))
    for r in grids:
        if solvers[r] == "solid":
            gf = vtk.vtkGeometryFilter(); gf.SetInputData(grids[r]); tf = vtk.vtkTriangleFilter(); tf.SetInputConnection(gf.GetOutputPort()); tf.Update()
            o = tf.GetOutput()
            if o.GetNumberOfPolys():
                meshes.append(dict(name=r, group="solid", part="s_" + r, color=[.7, .7, .7], opacity=1.0, p=vtk_to_numpy(o.GetPoints().GetData()).astype(np.float32),
                                   t=vtk_to_numpy(o.GetPolys().GetData()).reshape(-1, 4)[:, 1:].astype(np.uint32), T=vtk_to_numpy(o.GetPointData().GetArray("Temperature_C")).astype(float), vis=False))
    Ts = [float(vtk_to_numpy(g.GetPointData().GetArray("Temperature_C")).min()) for g in grids.values()] + [float(vtk_to_numpy(g.GetPointData().GetArray("Temperature_C")).max()) for g in grids.values()]
    T = [min(Ts), max(Ts) if max(Ts) - min(Ts) > 0.5 else min(Ts) + 1.0]
    labels = []
    for q in s.d.get("patches") or []:
        if q.bc.type in ("inlet", "outlet"):
            b = q.box
            c = [(b[i] + b[i + 3]) / 2 for i in range(3)]
            x = res["streams"].get(q.region, {})
            hot = x.get("Q", 0) < 0
            labels.append(dict(text="%s %.0f °C" % (q.name, q.bc.T if q.bc.type == "inlet" else x.get("T_out", 0)), color="#b92d0a" if hot else "#1a5bb0", part="f_" + q.region, p=c))
    sub = " · ".join("%s %.0f → %.1f °C" % (n, x["Tin"], x["T_out"]) for n, x in res["streams"].items()) + " · sơ bộ"
    A.flow(out, dict(name=s.d.name, title=s.d.get("title") or s.d.name, subtitle=sub, T=T, parts=parts, labels=labels, groups=[["shell", "Thân thiết bị"], ["solid", "Phần rắn (màu nhiệt độ)"]]), meshes, streams, with_video)


def clean(pd, V):
    for D, keep in ((pd.GetPointData(), ("Temperature_C", "Speed_m_s")), (pd.GetCellData(), ())):
        for nm in [D.GetArrayName(i) for i in range(D.GetNumberOfArrays())]:
            if nm not in keep:
                D.RemoveArray(nm)
    if not pd.GetPointData().GetArray("Speed_m_s"):
        pd.GetPointData().AddArray(V.arr(np.zeros(pd.GetNumberOfPoints()), "Speed_m_s"))
    return pd


def report(s, r, figs, env, out):
    import datetime

    import report as Rm
    R = Rm.Rep(out)
    f = Rm.f
    bad = [q for q in r["qa"] if q[3] == "FAIL"]
    pr = s.d.get("principle") or {}
    kp = [("%s → %s °C" % (f(x["Tin"], 0), f(x["T_out"])), "%s, %s kW" % (n, f(x["Q"] / 1e3))) for n, x in r["streams"].items()][:5]
    R.S.append("<section><h1>%s – Báo cáo mô phỏng CFD</h1><p>%s · <b>SƠ BỘ, không dùng để chế tạo.</b>%s</p><div class=kpi>%s</div>%s</section>" % (
        s.d.get("title") or s.d.name, datetime.date.today().strftime("%d/%m/%Y"), ' <span class="FAIL">%d kiểm tra KHÔNG ĐẠT</span>' % len(bad) if bad else "",
        "".join("<div><b>%s</b><span>%s</span></div>" % q for q in kp), R.fig(figs[0][0], figs[0][1], "mid") if figs else ""))
    R.add("1. Nguyên lý và số liệu", "<div class=cols><div><p><b>Bố trí:</b> %s</p>%s</div><div>%s</div></div>" % (
        pr.get("arrangement", ""), "".join("<p>%s</p>" % q for q in pr.get("notes") or []), R.table(Rm.register_rows(s, ("regions", "patches", "geometry")), ["Đại lượng", "Giá trị", "Phân loại", "Nguồn"])))
    R.add("2. Mô hình số", R.table([[n, s.d.regions[n].kind, f(q["cells"], 0), f(q["volume_m3"], 6), "OK" if q.get("checkMesh") else "lỗi"] for n, q in r["mesh"].items()], ["Vùng", "Loại", "Số ô", "V (m³)", "checkMesh"]) +
          "<p>Lưới tứ diện không có lớp biên: hệ số truyền nhiệt chỉ mang tính tham khảo, cân bằng nhiệt và phân bố dòng dùng được.</p>")
    for n, t in figs[1:]:
        R.add("3. Kết quả 3D", R.fig(n, t))
    R.add("4. Kiểm tra", "<div class=cols><div>%s</div><div>%s%s</div></div>" % (Rm.qa_table(r["qa"]), R.fig("convergence.png", "Lịch sử hội tụ.", "half"), R.table(
        [[n, f(x["Tin"]), f(x["T_out"]), f(x["Q"] / 1e3, 2), f(x["dp"] / 1e3, 3)] for n, x in r["streams"].items()], ["Dòng", "T vào", "T ra", "Q (kW)", "Δp (kPa)"])))
    dc = Rm.decisions(s)
    if dc:
        R.add("5. Quyết định và bài học", R.table(dc, ["Ngày", "Vấn đề", "Quyết định / cách sửa", "Ai"][:len(dc[0])]))
    return R.pdf(env["edge"], "%s_CFD_report.pdf" % s.d.name, s.d.get("title") or s.d.name)
