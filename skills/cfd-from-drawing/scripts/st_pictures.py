"""Shell-and-tube: VTP sets (FreeCAD + pictures) and 3D renders."""
import os

import numpy as np
import vtk
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

import vtkio as V
from st_mesh import DIR, ZONES as Z


def ugrid(g, region):
    """hex / wedge grid of one region, point data, zero velocity on wall points (streamlines would run into the tubes)"""
    k, c = g.M[region + "_k"].astype(int), g.M[region + "_c"].astype(int)
    NN = len(g.pts)
    h = g.n4[c] == 4
    con = np.zeros((len(k), 8), np.int64)
    con[:, :4], con[:, 4:] = g.CN[c] + (k * NN)[:, None], g.CN[c] + ((k + 1) * NN)[:, None]
    ids = np.unique(np.concatenate([con[h].ravel(), con[~h][:, [0, 1, 2, 4, 5, 6]].ravel()]))
    mp = -np.ones(g.X.shape[0] * NN, np.int64)
    mp[ids] = np.arange(len(ids))
    ug = vtk.vtkUnstructuredGrid()
    p = vtk.vtkPoints(); p.SetData(numpy_to_vtk(np.column_stack([g.X.reshape(-1)[ids], g.pts[ids % NN]]).astype(np.float32), deep=1)); ug.SetPoints(p)
    od = np.concatenate([np.where(h)[0], np.where(~h)[0]])
    flat = np.concatenate([np.column_stack([np.full(h.sum(), 8), mp[con[h]]]).ravel(),
                           np.column_stack([np.full((~h).sum(), 6), mp[con[~h][:, [0, 2, 1, 4, 6, 5]]]]).ravel()]).astype(np.int64)
    ca = vtk.vtkCellArray(); ca.ImportLegacyFormat(numpy_to_vtk(flat, deep=1, array_type=vtk.VTK_ID_TYPE))
    ug.SetCells(numpy_to_vtk(np.concatenate([np.full(h.sum(), 12), np.full((~h).sum(), 13)]).astype(np.uint8), deep=1, array_type=vtk.VTK_UNSIGNED_CHAR), ca)
    ug.GetCellData().AddArray(V.arr(g.T[k, c][od], "Temperature_C"))
    ug.GetCellData().AddArray(V.arr(g.U[k, c][od], "U"))
    f = vtk.vtkCellDataToPointData(); f.SetInputData(ug); f.Update()
    o = f.GetOutput()
    allc = np.zeros(g.X.shape[0] * NN, np.int32)
    mine = np.zeros_like(allc)
    base = np.bincount(g.CN[g.CN >= 0], minlength=NN)
    for q in range(g.NL):
        allc[q * NN:(q + 1) * NN] += base
        allc[(q + 1) * NN:(q + 2) * NN] += base
    for j in range(4):
        q = g.CN[c, j]
        m = q >= 0
        mine += np.bincount(q[m] + k[m] * NN, minlength=len(mine)).astype(np.int32)
        mine += np.bincount(q[m] + (k[m] + 1) * NN, minlength=len(mine)).astype(np.int32)
    vtk_to_numpy(o.GetPointData().GetArray("U"))[(mine < allc)[ids]] = 0
    return o


def export(spec, g, r, out):
    vt = os.path.join(out, "vtp")
    os.makedirs(vt, exist_ok=True)
    normal, pos = g.planes()
    sets = []

    def plane(name, lab, at, regs):
        Q, I = g.slice_quads(normal, at)
        m = np.isin(g.reg[I[:, 0], I[:, 1]], regs)
        x, o = Q[m][..., 0], Q[m][..., 1]
        q = np.stack([x, o, np.full_like(x, at)] if normal == "z" else [x, np.full_like(x, at), o], axis=2)
        V.quads(os.path.join(vt, name + ".vtp"), q, {"Temperature_C": g.T[I[m, 0], I[m, 1]], "Speed_m_s": g.SP[I[m, 0], I[m, 1]]})
        sets.append((name, lab))

    if g.single:
        plane("plane_shell", "Hot side, mid plane", 0.47, (1,))
    for i, p in enumerate(pos):
        plane("plane_row%d" % (i + 1), "Tube row %s = %.0f" % (normal, p), p, (1, 2, 3))
    qs, tt, ss = [], [], []
    sh = np.where(g.lay_sh)[0]
    for f in (0.08, 0.25, 0.42, 0.58, 0.75, 0.92):
        k = int(np.argmin(abs(np.where(g.lay_sh, g.xm, 1e9) - (g.xm[sh[0]] + f * (g.xm[sh[-1]] - g.xm[sh[0]])))))
        c = np.where((g.reg[k] > 0) & (g.rad < spec.geo.shell.id / 2 * g.f * 1.001))[0]
        p = g.pts[g.nx[c]]
        qs.append(np.concatenate([np.full(p.shape[:2] + (1,), g.xm[k]), p], axis=2))
        tt.append(g.T[k, c]); ss.append(g.SP[k, c])
    V.quads(os.path.join(vt, "cross_sections.vtp"), np.concatenate(qs), {"Temperature_C": np.concatenate(tt), "Speed_m_s": np.concatenate(ss)})
    sets.append(("cross_sections", "Cross sections"))
    wall = np.where(g.zone == Z["wall"])[0]
    nd = g.CN[wall]
    ct = g.tubes[g.tag[wall], :2]
    rr = np.hypot(g.pts[nd, 0] - ct[:, None, 0], g.pts[nd, 1] - ct[:, None, 1])
    ab = np.take_along_axis(nd, np.argsort(rr, axis=1)[:, 2:], axis=1)
    pa, pb = g.pts[ab[:, 0]], g.pts[ab[:, 1]]
    x = g.X[:, 0]
    n = len(wall)
    blk = [np.stack([np.column_stack([np.full(n, x[k]), pa]), np.column_stack([np.full(n, x[k + 1]), pa]), np.column_stack([np.full(n, x[k + 1]), pb]),
                     np.column_stack([np.full(n, x[k]), pb])], axis=1) for k in sh]
    V.quads(os.path.join(vt, "tubes_wall_T.vtp"), np.concatenate(blk), {"Temperature_C": np.concatenate([g.T[k, wall] for k in sh])})
    sets.append(("tubes_wall_T", "Tube wall temperature"))
    rng = np.random.default_rng(7)
    if g.single:
        k, c = g.M["shell_k"].astype(int), g.M["shell_c"].astype(int)
        w = np.nan_to_num(g.SP[k, c]) * g.A2[c] * (g.X[k + 1, 0] - g.X[k, 0])
        pick = rng.choice(len(k), min(260, len(k)), replace=False, p=w / w.sum())
        um = float(np.nanmean(g.SP[k, c]))
        V.streamlines(os.path.join(vt, "streamlines_hot.vtp"), ugrid(g, "shell"), [(g.xm[k[i]], *g.cen[c[i]]) for i in pick], spec.geo.shell.id / 240, 9.0, um * 0.02)
        sets.append(("streamlines_hot", "Streamlines, shell side"))
    xm = 0.5 * (g.X.min() + g.X.max())
    sd = [(xm, y + 0.7, z + 0.7) for y, z, _ in g.tubes]
    n1 = spec.geo.nozzles[spec.streams.tubes.inlet]
    d = np.array(DIR[n1.dir], float)
    if n1.dir[1] != "x":
        b = np.array([n1.x, n1.get("off") or 0, 0] if n1.dir[1] == "z" else [n1.x, 0, n1.get("off") or 0], float) + d * spec.channel("L" if n1.on == "left" else "R").id / 2 * 0.82
        for a in np.linspace(0, 2 * np.pi, 13)[:-1]:
            e1 = np.array([1.0, 0, 0]); e2 = np.cross(d, e1)
            sd.append(tuple(b + n1.id * 0.3 * (np.cos(a) * e1 + np.sin(a) * e2)))
    V.streamlines(os.path.join(vt, "streamlines_cold.vtp"), ugrid(g, "tubes"), sd, spec.geo.shell.id / 240, 12.0)
    sets.append(("streamlines_cold", "Streamlines, tube side"))
    return sets


def ports(spec, r, sc):
    st, geo = spec.streams, spec.geo
    L = 0.32 * sc

    def f(ren):
        q = [(st.tubes.inlet, True, V.COLDC, "%s vào %.0f °C" % (st.tubes.inlet, st.tubes.Tin)), (st.tubes.outlet, False, V.COLDC, "%s ra %.0f °C" % (st.tubes.outlet, r["Tc_out"]))]
        if r["single"]:
            q += [(st.shell.inlet, True, V.HOTC, "%s vào %.0f °C" % (st.shell.inlet, st.shell.Tin)), (st.shell.outlet, False, V.HOTC, "%s ra %.0f °C" % (st.shell.outlet, r["Th_out"]))]
        for k, inflow, col, txt in q:
            n = geo.nozzles[k]
            d = np.array(DIR[n.dir], float)
            if n.dir[1] == "x":
                b = np.array([0, n.get("off_y") or 0, n.get("off_z") or 0], float)
                b[0] = -(spec.channel("L").length + spec.channel("L").head_depth) if n.on == "left" else spec.xs()[3] + spec.channel("R").length + spec.channel("R").head_depth
                a = b + d * 20
            else:
                b = np.array([n.x, n.get("off") or 0, 0] if n.dir[1] == "z" else [n.x, 0, n.get("off") or 0], float)
                face = n.get("face") or {"shell": geo.shell.od, "left": geo.channel_l.id, "right": geo.channel_r.id}[n.on] / 2 + 1.2 * (n.get("od") or n.id * 1.15) + 60
                a = b + d * (face + 0.02 * sc)
            e = a + d * L
            V.arrow(ren, e if inflow else a, a if inflow else e, col, 0.016 * sc)
            V.label(ren, tuple(e + d * 0.08 * sc + np.array([0, 0, 0.02 * sc if d[2] >= 0 else -0.02 * sc])), txt, col)
    return f


def render(spec, r, out, stl_dir):
    vt = os.path.join(out, "vtp")
    P = lambda n: os.path.join(vt, n + ".vtp")  # noqa: E731
    have = {n[:-4] for n in os.listdir(stl_dir)}
    S = lambda n, o=1.0, c=None: V.stl(os.path.join(stl_dir, n + ".stl"), o, c)  # noqa: E731
    xa, xb = -(spec.channel("L").length + spec.channel("L").head_depth), spec.xs()[3] + spec.channel("R").length + spec.channel("R").head_depth
    Lx = xb - xa
    sc = max(0.31 * Lx, 1.2 * spec.geo.tubesheet.od)
    foc = ((xa + xb) / 2 - 0.01 * Lx, 0, -0.17 * sc)
    kw = dict(focus=foc, scale=sc, extra=ports(spec, r, sc))
    body = [n for n in ("shell", "joint", "heads", "nozzles") if n in have]
    clear = lambda o: [S(n, o) for n in body] + ([S("saddles")] if "saddles" in have else []) + [S("tubesheets", .35)]  # noqa: E731
    figs = []

    def sc_(name, acts, title, bar=None, **k):
        V.scene(os.path.join(out, name), acts, title, bar, **{**kw, **k})
        figs.append((name, title))

    cut = V.box(-1e5, 1e5, -1e5, 0, 0, 1e5)
    lo, hi = V.vrange(P("tubes_wall_T"), "Temperature_C")
    t = V.result(P("tubes_wall_T"), "Temperature_C", lo, hi)
    solid = [S(n, 1, cut) for n in body + ["tubesheets", "rods", "baffles"] if n in have] + [S(n) for n in ("saddles", "partitions") if n in have]
    sc_("3D_cutaway_tubewall.png", solid + [t], "Nhiệt độ thành %d ống (vỏ cắt 1/4)" % len(spec.tubes()), (t, "Nhiệt độ thành ống (°C)"))
    if r["single"]:
        lo, hi = V.vrange(P("streamlines_hot"), "Temperature_C")
        h = V.result(P("streamlines_hot"), "Temperature_C", lo, hi)
        sc_("3D_hot_streamlines.png", clear(.13) + [S("baffles", .55), h], "Đường dòng phía vỏ: %s → %s" % (spec.streams.shell.inlet, spec.streams.shell.outlet), (h, "Nhiệt độ phía vỏ (°C)"))
    lo, hi = V.vrange(P("streamlines_cold"), "Temperature_C")
    c = V.result(P("streamlines_cold"), "Temperature_C", lo, hi)
    sc_("3D_cold_streamlines.png", clear(.13) + ([S("partitions", .5)] if "partitions" in have else []) + [c],
        "Đường dòng trong ống: %d pass, %s → %s" % (spec.npass(), spec.streams.tubes.inlet, spec.streams.tubes.outlet), (c, "Nhiệt độ trong ống (°C)"))
    Th = spec.streams.shell.Tin if r["single"] else spec.streams.shell["T"]
    a, b = min(Th, spec.streams.tubes.Tin), max(Th, spec.streams.tubes.Tin)
    i = 1 if os.path.exists(P("plane_row1")) else 0
    p = V.result(P("plane_row%d" % i), "Temperature_C", a, b, light=False)
    sc_("3D_plane_row1.png", clear(.10) + [S("baffles", .18), p], "Trường nhiệt độ qua hàng ống", (p, "Nhiệt độ (°C)"), view=(-.35, -1, 1.0))
    x = V.result(P("cross_sections"), "Temperature_C", a, b, light=False)
    sc_("3D_cross_sections.png", clear(.10) + [x], "Trường nhiệt độ 6 mặt cắt ngang", (x, "Nhiệt độ (°C)"), view=(-.85, -1, .5))
    if r["single"] and spec.joint_profile():
        jp = spec.joint_profile()
        half = V.box(-1e5, 1e5, -1e5, 1e5, 2.5, 1e5)
        u = V.result(P("plane_shell"), "Speed_m_s", 0, V.vrange(P("plane_shell"), "Speed_m_s")[1], light=False)
        V.scene(os.path.join(out, "3D_joint.png"), [S(n, 1, half) for n in ("shell", "joint", "baffles") if n in have] + [u], "Vận tốc quanh khớp giãn nở", (u, "Vận tốc (m/s)"),
                view=(-.12, -.85, 1.3), focus=((jp[0][0] + jp[-1][0]) / 2, 0, -60), scale=1.0 * spec.geo.shell.id)
        figs.append(("3D_joint.png", "Vận tốc quanh khớp giãn nở"))
    return figs
