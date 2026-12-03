"""Fluid streams as assembly components (shell-and-tube).

Every piece of fluid becomes a coloured mesh component: hot side per baffle bay, cold side per pass and per channel chamber,
plus the hot / cold streamlines and the tube metal.  Colour = CFD temperature, one scale for the whole assembly.
Writes output/assembly/*.ply + assembly.json (read by fc_assembly.py in FreeCAD) and two pictures (assembled, exploded).
"""
import json
import math
import os

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from st_mesh import DIR, ZONES as Z, eq_r


def edges(CN, NN):
    """(ea, eb, el, er): section edges, er = -1 on the outer boundary; a -> b keeps cell el on its left"""
    n4 = (CN >= 0).sum(1)
    I, J, C = [], [], []
    for q in range(4):
        ok = np.where(n4 > q)[0]
        nxt = np.where(q + 1 < n4[ok], q + 1, 0)
        I.append(CN[ok, q]); J.append(CN[ok, nxt]); C.append(ok)
    I, J, C = map(np.concatenate, (I, J, C))
    key = np.minimum(I, J) * NN + np.maximum(I, J)
    od = np.argsort(key, kind="stable")
    key, I, J, C = key[od], I[od], J[od], C[od]
    first = np.concatenate([[True], key[1:] != key[:-1]])
    f = np.where(first)[0]
    cnt = np.diff(np.concatenate([f, [len(key)]]))
    er = np.where(cnt > 1, C[np.minimum(f + 1, len(C) - 1)], -1)
    return I[f], J[f], C[f], er


def partition_edges(spec, g, ea, eb, side):
    """mask of section edges that lie on a pass partition of one channel"""
    rs = eq_r(spec.geo.shell.id / 2, int(spec.mesh.ns))
    P = g.pts
    out = np.zeros(len(ea), bool)
    for sd, ax, at, a, b in spec.geo.get("partitions") or []:
        if sd != side:
            continue
        c = P[:, 0 if ax == "y" else 1]
        on = np.abs(c - at) < 1e-3
        ang = np.arctan2(P[:, 1], P[:, 0])
        out_r = np.hypot(*P.T) > rs * 1.0005                         # ring nodes sit on the snapped radius line
        t = math.acos(at / rs) if ax == "y" else math.asin(at / rs)
        for q in ((t, -t) if ax == "y" else (t, math.pi - t, -math.pi - t)):
            on |= out_r & (np.abs(np.angle(np.exp(1j * (ang - q)))) < 1e-6)
        mid = 0.5 * (P[ea] + P[eb])[:, 1 if ax == "y" else 0]
        out |= on[ea] & on[eb] & (mid > a - 1e-6) & (mid < b + 1e-6)
    return out


class Soup:
    """triangles with global ids plane * NN + node and one temperature per triangle -> vertices, triangles, T per vertex"""

    def __init__(self, g):
        self.g, self.NN, self.t, self.T = g, len(g.pts), [], []

    def quads(self, q, T):
        self.t += [q[:, [0, 1, 2]], q[:, [0, 2, 3]]]
        self.T += [T, T]

    def polys(self, cells, plane, T, flip=False):
        nd = self.g.CN[cells]
        tri = nd[:, 3] < 0
        base = plane * self.NN
        for m, k in ((~tri, 4), (tri, 3)):
            if m.any():
                q = nd[m][:, :k] + base
                if flip:
                    q = q[:, ::-1]
                if k == 4:
                    self.quads(q, T[m])
                else:
                    self.t.append(q); self.T.append(T[m])

    def done(self):
        t, T = np.concatenate(self.t), np.concatenate(self.T)
        ids, inv = np.unique(t, return_inverse=True)
        inv = inv.reshape(-1, 3)
        w = np.bincount(inv.ravel())
        Tv = np.bincount(inv.ravel(), weights=np.repeat(T, 3)) / w
        p = np.column_stack([self.g.X.reshape(-1)[ids], self.g.pts[ids % self.NN]])
        return p.astype(np.float32), inv.astype(np.int32), Tv.astype(np.float32)


def cylinders(cy, r, n, xs, T):
    """closed cylinders at centres cy (m, 2): T (m, len(xs)) -> vertices, triangles, T"""
    m, L = len(cy), len(xs)
    R = eq_r(r, n)
    a = 2 * np.pi * np.arange(n) / n
    yz = cy[:, None, :] + R * np.stack([np.cos(a), np.sin(a)], 1)[None]                  # m, n, 2
    p = np.zeros((m, L, n, 3))
    p[..., 0] = np.asarray(xs)[None, :, None]
    p[..., 1:] = yz[:, None]
    idx = np.arange(m * L * n).reshape(m, L, n)
    a0, a1 = idx[:, :-1], idx[:, 1:]
    q = np.stack([a0, np.roll(a0, -1, 2), np.roll(a1, -1, 2), a1], -1).reshape(-1, 4)
    tr = [q[:, [0, 1, 2]], q[:, [0, 2, 3]]]
    for k in range(1, n - 1):                                                          # end caps
        tr.append(np.stack([idx[:, 0, 0], idx[:, 0, k + 1], idx[:, 0, k]], 1))
        tr.append(np.stack([idx[:, -1, 0], idx[:, -1, k], idx[:, -1, k + 1]], 1))
    return p.reshape(-1, 3).astype(np.float32), np.concatenate(tr).astype(np.int32), np.repeat(T.reshape(m, L, 1), n, 2).reshape(-1).astype(np.float32)


def tube_metal(spec, g, n, m):
    """tube outer surfaces with the wall temperature: n sides, m stations"""
    xa, x0, x1, xr = spec.xs()
    xs = np.linspace(xa, xr, m)
    wc = np.where(g.zone == Z["wall"])[0]
    wc = wc[np.argsort(g.tag[wc], kind="stable")].reshape(len(g.tubes), -1)
    Lk = np.where(g.lay_sh)[0]
    T = np.stack([np.interp(xs, g.xm[Lk], np.nanmean(g.T[np.ix_(Lk, w)], axis=1)) for w in wc])
    return cylinders(g.tubes[:, :2], spec.geo.tube.od / 2, n, xs, T)


def build(spec, g, r, out):
    """components [dict(id, part, label, p, t, T, split, visible)]"""
    comps = []
    geo, s = spec.geo, spec
    NN = len(g.pts)
    ea, eb, el, er = edges(g.CN, NN)
    xa, x0, x1, xr = s.xs()
    D = geo.tubesheet.od
    mid = np.array([k for k in range(g.NL) if g.nL <= k < g.NL - g.nR])
    planes = np.arange(mid[0], mid[-1] + 2)
    xs_all = g.X[planes, 0]
    sel = np.unique(np.round(np.linspace(0, len(planes) - 1, 48)).astype(int))
    xs = xs_all[sel]
    # ---- cold stream: passes (bulk temperature of every tube) and tube metal
    nt = len(g.tubes)
    order = np.argsort(g.tag[(g.zone == Z["bore"])], kind="stable")
    bc = np.where(g.zone == Z["bore"])[0][order].reshape(nt, -1)
    u = g.U[np.ix_(mid, bc.ravel())][..., 0].reshape(len(mid), nt, -1) * g.A2[bc][None]
    t = g.T[np.ix_(mid, bc.ravel())].reshape(len(mid), nt, -1)
    Tb = (u * t).sum(2) / u.sum(2)                                                    # (layer, tube)
    Lk = np.where(g.lay_sh)[0]
    nc = int(s.mesh.nc)
    for p in range(1, s.npass() + 1):
        ids = np.where(g.tubes[:, 2] == p)[0]
        T = np.stack([np.interp(xs, g.xm[mid], Tb[:, i]) for i in ids])
        v = cylinders(g.tubes[ids, :2], geo.tube.od / 2 - geo.tube.t, min(nc, 12), xs, T)
        c = g.tubes[ids, :2].mean(0)
        q = r["passes"][p - 1]
        d = np.array([0, c[0], c[1]]) / (np.hypot(*c) + 1e-9) * 0.22 * D if s.npass() > 1 else np.zeros(3)
        comps.append(dict(id="cold_pass%d" % p, part="cold", label="Dong lanh, pass %d %s: %d ong, %.1f -> %.1f C" % (p, "->" if q["dir"] == "→" else "<-", len(ids), q["T_in"], q["T_out"]),
                          v=v, split=("SplitPass", [0.0, float(d[1]), float(d[2])]), visible=True))
    comps.append(dict(id="tube_metal", part="bundle", label="Thanh ong theo nhiet do (%d ong)" % nt, v=tube_metal(s, g, min(nc, 12), 48), split=None, visible=True))
    # ---- cold stream: channel chambers
    st = s.streams
    for side in "LR":
        lay = np.arange(0, g.nL) if side == "L" else np.arange(g.NL - g.nR, g.NL)
        R = s.channel(side).id / 2
        cells = g.rad < R * g.f * 0.9999
        bar = partition_edges(s, g, ea, eb, side)
        ok = (er >= 0) & cells[el] & cells[np.maximum(er, 0)] & ~bar
        _, lab = connected_components(coo_matrix((np.ones(ok.sum()), (el[ok], er[ok])), shape=(g.NC, g.NC)), directed=False)
        names = sorted(set(lab[cells]))
        for i, l in enumerate(names):
            ins = cells & (lab == l)
            if ins.sum() < 5:
                continue
            S = Soup(g)
            a_in, b_in = ins[el], np.where(er >= 0, ins[np.maximum(er, 0)], False)
            for e, c, fl in ((np.where(a_in & ~b_in)[0], el, False), (np.where(b_in & ~a_in)[0], er, True)):
                for k in lay:
                    q = np.stack([k * NN + ea[e], k * NN + eb[e], (k + 1) * NN + eb[e], (k + 1) * NN + ea[e]], 1)
                    S.quads(q[:, ::-1] if fl else q, g.T[k, c[e]])
            cc = np.where(ins)[0]
            S.polys(cc, int(lay[0]), g.T[lay[0], cc], True)
            S.polys(cc, int(lay[-1]) + 1, g.T[lay[-1], cc])
            ps = sorted({int(p_) for (y, z, p_) in g.tubes if ins[np.argmin(np.hypot(g.cen[:, 0] - y, g.cen[:, 1] - z))]})
            feeds = [p_ for p_ in ps if (r["passes"][p_ - 1]["dir"] == "→") == (side == "L")]
            takes = [p_ for p_ in ps if p_ not in feeds]
            src, dst = "+".join("pass %d" % q for q in takes), "+".join("pass %d" % q for q in feeds)
            for nm in (st.tubes.inlet, st.tubes.outlet):
                n = geo.nozzles[nm]
                if n.on != ("left" if side == "L" else "right"):
                    continue
                d = np.array(DIR[n.dir], float)
                at = (np.array([n.get("off") or 0, 0]) if n.dir[1] == "z" else np.array([0, n.get("off") or 0])) + d[1:] * R * 0.85
                if n.dir[1] == "x":
                    at = np.array([n.get("off_y") or 0, n.get("off_z") or 0])
                if ins[np.argmin(np.hypot(*(g.cen - at).T) + 1e6 * ~cells)]:
                    if nm == st.tubes.inlet:
                        src = nm
                    else:
                        dst = nm
            vol = float(np.nansum(np.where(ins[None], g.T[lay], np.nan) * g.A2[None] * g.dx[lay][:, None]) / np.nansum(ins[None] * g.A2[None] * g.dx[lay][:, None]))
            c = g.cen[cc].mean(0)
            d = np.array([0, c[0], c[1]]) * (0.22 * D / (R * 0.5)) if len(names) > 1 else np.zeros(3)
            comps.append(dict(id="cold_%s%d" % (side.lower(), i + 1), part="cold", label="Dong lanh, buong %s: %s -> %s, %.1f C" % ({"L": "trai", "R": "phai"}[side], src, dst, vol),
                              v=S.done(), split=("SplitPass", [0.0, float(d[1]), float(d[2])]), visible=True))
    # ---- hot stream: bays
    if g.single:
        bl = sorted(int(k) for k in g.M["baf_layer"] if k >= 0)
        cuts = [int(Lk[0])] + [k + 1 for k in bl] + [int(Lk[-1]) + 1]
        nb = len(cuts) - 1
        for j, (k0, k1) in enumerate(zip(cuts[:-1], cuts[1:])):
            S = Soup(g)
            m = g.reg[k0:k1] == 1
            groups, a = [], 0                                                         # consecutive layers with the same cells
            span = (g.X[k1, 0] - g.X[k0, 0]) / 3.0
            for k in range(1, k1 - k0 + 1):
                if k == k1 - k0 or (m[k] != m[a]).any() or g.X[k0 + k, 0] - g.X[k0 + a, 0] > span:
                    groups.append((a, k))
                    a = k
            prev = np.zeros(g.NC, bool)
            for (p0, p1) in groups:
                ins = m[p0]
                w = g.dx[k0 + p0:k0 + p1]
                Tc = np.where(ins, (np.nan_to_num(g.T[k0 + p0:k0 + p1]) * w[:, None]).sum(0) / w.sum(), 0.0)
                a_in, b_in = ins[el], np.where(er >= 0, ins[np.maximum(er, 0)], False)
                for e, c, fl in ((np.where(a_in & ~b_in)[0], el, False), (np.where(b_in & ~a_in)[0], er, True)):
                    q = np.stack([(k0 + p0) * NN + ea[e], (k0 + p0) * NN + eb[e], (k0 + p1) * NN + eb[e], (k0 + p1) * NN + ea[e]], 1)
                    S.quads(q[:, ::-1] if fl else q, Tc[c[e]])
                new, old = np.where(ins & ~prev)[0], np.where(prev & ~ins)[0]
                if len(new):
                    S.polys(new, k0 + p0, Tc[new], True)
                if len(old):
                    S.polys(old, k0 + p0, Tp[old])
                prev, Tp = ins, Tc
            last = np.where(prev)[0]
            S.polys(last, k1, Tp[last])
            comps.append(dict(id="hot_bay%d" % (j + 1), part="hot", label="Dong nong, khoang %d: %.1f C, truyen %.0f kW" % (j + 1, r["bay_T"][j], r["bay_Q"][j] / 1e3), v=S.done(),
                              split=("SplitBay", [(j - (nb - 1) / 2) * 0.11 * (x1 - x0), 0.0, 0.0]), visible=True))
    # ---- streamlines (light tubes from the saved polylines)
    for f, part, lab in (("streamlines_hot", "hot_lines", "Duong dong nong"), ("streamlines_cold", "cold_lines", "Duong dong lanh")):
        p = os.path.join(out, "vtp", f + "_lines.vtp")
        if os.path.exists(p):
            comps.append(dict(id=f, part=part, label=lab, v=lines_mesh(p, geo.shell.id / 190, 16.0), split=None, visible=False))
    return comps


def lines_mesh(path, radius, step):
    import vtk
    from vtk.util.numpy_support import vtk_to_numpy
    rd = vtk.vtkXMLPolyDataReader(); rd.SetFileName(path)
    sf = vtk.vtkSplineFilter(); sf.SetInputConnection(rd.GetOutputPort()); sf.SetSubdivideToLength(); sf.SetLength(step); sf.SetMaximumNumberOfSubdivisions(800)
    tb = vtk.vtkTubeFilter(); tb.SetInputConnection(sf.GetOutputPort()); tb.SetRadius(radius); tb.SetNumberOfSides(4)
    tf = vtk.vtkTriangleFilter(); tf.SetInputConnection(tb.GetOutputPort()); tf.Update()
    o = tf.GetOutput()
    p = vtk_to_numpy(o.GetPoints().GetData()).astype(np.float32)
    t = vtk_to_numpy(o.GetPolys().GetData()).reshape(-1, 4)[:, 1:].astype(np.int32)
    return p, t, vtk_to_numpy(o.GetPointData().GetArray("Temperature_C")).astype(np.float32)


def parts(spec):
    """assembly parts in stacking order: (id, label, explode offset in mm)"""
    xa, x0, x1, xr = spec.xs()
    j = spec.joint_outer()
    S = 1.25 * max(spec.geo.tubesheet.od, 2 * max(r for _, r in j) if j else 0)
    Lx = xr - xa
    return [("shell", "01 Vo, khop gian no, nozzle S, chan do", [0, 0, 2 * S]), ("hot", "02 Dong nong (thep khoang baffle)", [0, 0, S]), ("hot_lines", "03 Duong dong nong", [0, 0, S]),
            ("bundle", "04 Bo ong, baffle, vi ong", [0, 0, 0]), ("left", "05 Buong dau trai", [-0.30 * Lx, 0, 0]), ("right", "06 Buong dau phai", [0.30 * Lx, 0, 0]),
            ("cold", "07 Dong lanh (pass va buong dau)", [0, 0, -S]), ("cold_lines", "08 Duong dong lanh", [0, 0, -S])]


def ply(path, p, t, T, lohi):
    """binary PLY with the turbo colour of the temperature: FreeCAD's Mesh.insert keeps the vertex colours
    (building Mesh.Mesh((points, facets)) in Python crashed FreeCAD 1.1.4 with an access violation)"""
    import matplotlib
    c = (matplotlib.colormaps["turbo"](np.clip((np.asarray(T, float) - lohi[0]) / (lohi[1] - lohi[0]), 0, 1))[:, :3] * 255).astype(np.uint8)
    v = np.zeros(len(p), dtype=[("p", "<f4", 3), ("c", "u1", 3)])
    v["p"], v["c"] = p, c
    f = np.zeros(len(t), dtype=[("n", "u1"), ("a", "<i4", 3)])
    f["n"], f["a"] = 3, t
    with open(path, "wb") as fh:
        fh.write(("ply\nformat binary_little_endian 1.0\nelement vertex %d\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\n"
                  "property uchar blue\nelement face %d\nproperty list uchar int vertex_indices\nend_header\n" % (len(p), len(t))).encode())
        fh.write(v.tobytes())
        fh.write(f.tobytes())


def save(spec, comps, pts, out, lohi, extra=None):
    d = os.path.join(out, "assembly")
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        if f.endswith(".ply"):
            os.remove(os.path.join(d, f))
    meta = []
    for c in comps:
        p, t, T = c["v"]
        ply(os.path.join(d, c["id"] + ".ply"), p, t, T, lohi)
        meta.append(dict(id=c["id"], part=c["part"], label=c["label"], split=c["split"], visible=c["visible"], facets=len(t), Tmin=float(T.min()), Tmax=float(T.max())))
    N = 40
    q = np.array([[0.0, 0, k / N] for k in range(N + 1) for _ in (0, 1)], np.float32)
    q[1::2, 0] = 1.0
    f = np.array([[2 * k, 2 * k + 1, 2 * k + 3] for k in range(N)] + [[2 * k, 2 * k + 3, 2 * k + 2] for k in range(N)], np.int32)
    ply(os.path.join(d, "legend.ply"), q, f, np.repeat(lohi[0] + (lohi[1] - lohi[0]) * np.arange(N + 1) / N, 2), lohi)
    json.dump(dict(name=spec.d.name, T=lohi, parts=[dict(id=a, label=b, offset=o) for a, b, o in pts], components=meta, **(extra or {})),
              open(os.path.join(d, "assembly.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("assembly: %d components, %.0f k facets" % (len(meta), sum(m["facets"] for m in meta) / 1e3))
    return meta


# ------------------------------------------------------------------------------------------------------ pictures
def actor(v, lo, hi, off=(0, 0, 0), opacity=1.0):
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk

    import vtkio as V
    p, t, T = v
    pd = vtk.vtkPolyData()
    q = vtk.vtkPoints(); q.SetData(numpy_to_vtk(p, deep=1)); pd.SetPoints(q)
    ca = vtk.vtkCellArray()
    ca.ImportLegacyFormat(numpy_to_vtk(np.column_stack([np.full(len(t), 3), t]).astype(np.int64).ravel(), deep=1, array_type=vtk.VTK_ID_TYPE))
    pd.SetPolys(ca)
    pd.GetPointData().AddArray(V.arr(T, "Temperature_C"))
    n = vtk.vtkPolyDataNormals(); n.SetInputData(pd); n.SetFeatureAngle(35)
    m = vtk.vtkPolyDataMapper(); m.SetInputConnection(n.GetOutputPort()); m.SetScalarModeToUsePointFieldData(); m.SelectColorArray("Temperature_C")
    m.SetLookupTable(V.lut(lo, hi, "T")); m.SetScalarRange(lo, hi)
    a = vtk.vtkActor(); a.SetMapper(m); a.SetPosition(*off); a.GetProperty().SetOpacity(opacity); a.GetProperty().SetSpecular(.12)
    return a


def stl_part(path, x0, x1, off, opacity, color=None):
    """STL clipped to x0 < x < x1 and moved"""
    import vtk

    import vtkio as V
    r = vtk.vtkSTLReader(); r.SetFileName(path)
    c = vtk.vtkClipPolyData(); c.SetInputConnection(r.GetOutputPort()); c.SetClipFunction(V.box(x0, x1, -1e5, 1e5, -1e5, 1e5)); c.InsideOutOn()
    n = vtk.vtkPolyDataNormals(); n.SetInputConnection(c.GetOutputPort()); n.SetFeatureAngle(30)
    m = vtk.vtkPolyDataMapper(); m.SetInputConnection(n.GetOutputPort()); m.ScalarVisibilityOff()
    a = vtk.vtkActor(); a.SetMapper(m); a.SetPosition(*off)
    a.GetProperty().SetColor(*(color or V.GREY.get(os.path.basename(path)[:-4], (.65, .65, .68)))); a.GetProperty().SetOpacity(opacity); a.GetProperty().SetSpecular(.15)
    return a


def pictures(spec, comps, pts, out, lohi):
    import vtkio as V
    sd = os.path.join(spec.root, "model", "stl")
    have = {f[:-4] for f in os.listdir(sd)} if os.path.isdir(sd) else set()
    P = lambda n: os.path.join(sd, n + ".stl")  # noqa: E731
    xa, x0, x1, xr = spec.xs()
    off = {a: np.array(o, float) for a, _, o in pts}
    figs = []
    ends = {s: spec.channel(s).length + spec.channel(s).head_depth for s in "LR"}
    Lx = xr - xa + ends["L"] + ends["R"]
    xc = (xr - xa + ends["R"] - ends["L"]) / 2

    def body(e, o):
        A = []
        for n in ("shell", "joint", "saddles"):
            if n in have:
                A.append(stl_part(P(n), -1e5, 1e5, off["shell"] * e, 1.0 if n == "saddles" and e else o))
        if "nozzles" in have:
            A += [stl_part(P("nozzles"), xa + 1e-3, xr, off["shell"] * e, o), stl_part(P("nozzles"), -1e5, xa, off["left"] * e, o), stl_part(P("nozzles"), xr, 1e5, off["right"] * e, o)]
        if "heads" in have:
            A += [stl_part(P("heads"), -1e5, xa + 1, off["left"] * e, o), stl_part(P("heads"), xr - 1, 1e5, off["right"] * e, o)]
        if "partitions" in have:
            A += [stl_part(P("partitions"), -1e5, xa + 1, off["left"] * e, .9), stl_part(P("partitions"), xr - 1, 1e5, off["right"] * e, .9)]
        for n in ("tubesheets", "baffles", "rods"):
            if n in have:
                A.append(stl_part(P(n), -1e5, 1e5, off["bundle"] * e, 1.0 if e else (.25 if n == "tubesheets" else .5)))
        return A

    def one(name, title, e, o, ids, scale, focus, view):
        A = body(e, o)
        ref = None
        for c in comps:
            if c["id"] in ids or c["part"] in ids:
                a = actor(c["v"], *lohi, off=off[c["part"]] * e)
                A.append(a)
                ref = a
        V.scene(os.path.join(out, name), A, title, (ref, "Nhiệt độ (°C)"), view=view, focus=focus, scale=scale, size=(2200, 1250 if not e else 1500))
        figs.append((name, title))

    one("3D_assembly.png", "Assembly: các dòng lưu chất trong thiết bị", 0.0, .10, ("hot_lines", "cold"), 0.33 * Lx, (xc, 0, -0.06 * Lx), (-.55, -1, .62))
    H = off["shell"][2] - off["cold"][2]
    sc = max(0.60 * H + 0.10 * Lx, 0.42 * Lx)
    one("3D_assembly_exploded.png", "Assembly tách rời: vỏ – dòng nóng – bó ống và buồng đầu – dòng lạnh", 1.0, 1.0, ("hot", "bundle", "cold"), sc, (xc, 0, (off["shell"][2] + off["cold"][2]) / 2 - 0.02 * H), (-.42, -1, .42))
    return figs


def main(spec, g, r, out):
    comps = build(spec, g, r, out)
    st = spec.streams
    Th = st.shell.Tin if g.single else st.shell["T"]
    lohi = [min(Th, st.tubes.Tin), max(Th, st.tubes.Tin)]
    pts = parts(spec)
    if not g.single:
        pts = [q for q in pts if q[0] not in ("hot", "hot_lines")]
    nz = {k: n.on for k, n in spec.geo.nozzles.items()}
    save(spec, comps, pts, out, lohi, dict(nozzles=nz, controls=["Explode", "SplitPass", "SplitBay"]))
    return pictures(spec, comps, pts, out, lohi)
