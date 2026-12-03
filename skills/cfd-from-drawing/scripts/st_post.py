"""Shell-and-tube post-processing: balances, pass temperatures, baffle-plane flows, film coefficients, QA table, figures.
Fields are read from the reconstructed OpenFOAM files and put on the (layer, section cell) grid of the mesher."""
import json
import math
import os
import re

import numpy as np

import foam
import st_case
from st_mesh import ZONES as Z

K0 = 273.15


class Grid:
    def __init__(self, spec, case, time):
        self.s, self.case, self.time = spec, case, time
        M = self.M = np.load(os.path.join(case, "mesh_meta.npz"))
        for k in "X pts CN zone tag reg xm lay_sh tubes cen rad A2".split():
            setattr(self, k, M[k])
        self.nL, self.nR, self.f = int(M["nL"]), int(M["nR"]), float(M["f"])
        self.NL, self.NC = self.reg.shape
        self.n4 = (self.CN >= 0).sum(1)
        self.nx = np.where(self.CN >= 0, self.CN, self.CN[:, :1])
        self.dx = (self.X[1:, 0] - self.X[:-1, 0]) / 1e3
        self.single = spec.single_phase()

    def read(self, region, name, comp=1):
        k, c = self.M[region + "_k"].astype(int), self.M[region + "_c"].astype(int)
        b = open(os.path.join(self.case, self.time, region, name), "rb").read()
        i = b.index(b"internalField")
        if b[i:i + 60].split()[1] == b"uniform":
            v = np.array([float(x) for x in re.findall(rb"[-+0-9.eE]+", b[i:i + 200].split(b";")[0][24:])])
            v = np.tile(v, (len(k), 1)) if comp > 1 else np.full(len(k), v[0])
        else:
            j = b.index(b"(", i)
            v = np.frombuffer(b, "<f8", len(k) * comp, j + 1)
            v = v.reshape(-1, comp) if comp > 1 else v
        g = np.full((self.NL, self.NC) + ((comp,) if comp > 1 else ()), np.nan)
        g[k, c] = v
        return g

    def load(self):
        self.T = np.full((self.NL, self.NC), np.nan)
        self.U = np.full((self.NL, self.NC, 3), np.nan)
        for r in (("shell",) if self.single else ()) + ("tubes", "wall"):
            g = self.read(r, "T")
            self.T = np.where(np.isnan(g), self.T, g - K0)
            if r != "wall":
                u = self.read(r, "U", 3)
                self.U = np.where(np.isnan(u), self.U, u)
        self.SP = np.linalg.norm(self.U, axis=2)
        return self

    def tube_flux(self):
        """heat into the cold fluid per (shell layer, tube) in W"""
        n = len(self.M["tubes_patch_tubeInner"])
        b = open(os.path.join(self.case, self.time, "tubes", "wallHeatFlux"), "rb").read()
        i = b.index(b"\n    tubeInner\n")
        j = b.index(b"(", b.index(b"nonuniform", i))
        q = np.frombuffer(b, "<f8", n, j + 1)
        L, nt = int(self.lay_sh.sum()), len(self.tubes)
        nc = n // L // nt
        ri = (self.s.geo.tube.od / 2 - self.s.geo.tube.t) / 1e3
        a = 2 * math.pi / nc
        side = 2 * ri * math.sqrt(a / math.sin(a)) * math.sin(a / 2)
        return q.reshape(L, nt, nc).sum(2) * side * self.dx[self.lay_sh][:, None]

    def plane_flux(self, kb):
        """mass flux (kg/s, + towards +X) of the shell faces between layers kb - 1 and kb and the section cell of each face.
        Face fluxes are conservative; cell-centre velocities were 1 - 3 % off (16 % in coarse joint cells of the CfdOF check)"""
        if not hasattr(self, "_own"):
            pm = os.path.join(self.case, "constant", "shell", "polyMesh")

            def lab(n):
                b = open(os.path.join(pm, n), "rb").read()
                m = re.search(rb"\n(\d+)\s*\n?\(", b)
                j = m.end()
                if re.search(rb"format\s+binary", b[:m.start()]):
                    return np.frombuffer(b, "<i4", int(m.group(1)), j)
                return np.array(b[j:b.rindex(b")")].split(), int)

            self._nei = lab("neighbour")
            self._own = lab("owner")[:len(self._nei)]
            b = open(os.path.join(self.case, self.time, "shell", "phi"), "rb").read()
            i = b.index(b"internalField")
            j = b.index(b"(", i)
            self._phi = np.frombuffer(b, "<f8", len(self._nei), j + 1)
            self._kl = self.M["shell_k"].astype(int)
        ko, kn = self._kl[self._own], self._kl[self._nei]
        f = np.where((np.minimum(ko, kn) == kb - 1) & (np.maximum(ko, kn) == kb))[0]
        return np.where(ko[f] < kn[f], 1, -1) * self._phi[f], self.M["shell_c"].astype(int)[self._own[f]]

    # ------------------------------------------------------------------ longitudinal slices
    def slice_quads(self, axis, at):
        """quads (n, 4, 2) in (x, other) and (layer, cell) of the plane axis = at"""
        c_, o_ = (2, 1) if axis == "z" else (1, 2)
        P = self.pts
        v = P[self.nx, c_ - 1]
        Q, I = [], []
        for c in np.where((v.min(1) < at) & (v.max(1) > at))[0]:
            nd = [i for i in self.CN[c] if i >= 0]
            w = []
            for a, b in zip(nd, nd[1:] + nd[:1]):
                va, vb = P[a, c_ - 1], P[b, c_ - 1]
                if (va - at) * (vb - at) < 0:
                    w.append(P[a, o_ - 1] + (P[b, o_ - 1] - P[a, o_ - 1]) * (at - va) / (vb - va))
            if len(w) == 2:
                x = self.X[:, nd[0]]
                for k in np.where(self.reg[:, c] > 0)[0]:
                    Q.append([(x[k], min(w)), (x[k + 1], min(w)), (x[k + 1], max(w)), (x[k], max(w))])
                    I.append((k, c))
        return np.array(Q), np.array(I)

    def planes(self):
        """(axis normal to the shell plane, [positions through tube rows])"""
        bf = self.s.geo.baffles
        normal = "z" if not bf or (bf[0].get("axis") or "y") == "y" else "y"
        c = self.tubes[:, 1] if normal == "z" else self.tubes[:, 0]
        r = self.s.geo.tube.od / 2
        out = []
        for sgn in ((-1, 1) if self.s.npass() > 1 else (1,)):
            cand = sorted(set(np.round(c[c * sgn >= 0], 2)), key=lambda q: -np.sum(abs(c - q) < r * 0.5) + abs(q) / 1e4)
            out.append(float(cand[0]) + 0.31)
        return normal, out


def analyse(spec, case, time):
    g = Grid(spec, case, time).load()
    s, geo, st = spec, spec.geo, spec.streams
    t, h = st.tubes, st.shell
    H = st_case.hand(spec)
    res = dict(time=time, name=spec.d.name, hand=H, single=g.single)
    mt = foam.monitor(case, "tubes", "T_out_tubes")
    TcO = list(mt.values())[-1] - K0
    Qc = t.m * t.cp * (TcO - t.Tin)
    Cc = t.m * t.cp
    res.update(Tc_out=TcO, Q_cold=Qc, dp_tube=list(foam.monitor(case, "tubes", "p_in_tubes").values())[-1] - 1e5)
    hist = {"T_out_tubes": [(k, v - K0) for k, v in mt.items()], "dp_tube": [(k, v - 1e5) for k, v in foam.monitor(case, "tubes", "p_in_tubes").items()]}
    if g.single:
        ms = foam.monitor(case, "shell", "T_out_shell")
        ThO = list(ms.values())[-1] - K0
        Qh = h.m * h.cp * (h.Tin - ThO)
        Thi = h.Tin
        res.update(Th_out=ThO, Q_hot=Qh, dp_shell=list(foam.monitor(case, "shell", "p_in_shell").values())[-1] - 1e5)
        hist.update({"T_out_shell": [(k, v - K0) for k, v in ms.items()], "dp_shell": [(k, v - 1e5) for k, v in foam.monitor(case, "shell", "p_in_shell").items()]})
    else:
        Qh, Thi = Qc, h["T"]
    res["hist"] = hist
    Q = 0.5 * (Qh + Qc)
    Cm, cr, kind = H["Cmin"], H["Cr"], H["kind"]
    e = Q / (Cm * (Thi - t.Tin))
    lo, hi = 1e-3, 8.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if st_case.eff(mid, cr, kind) < e else (lo, mid)
    UA = lo * Cm
    res.update(Q=Q, eff=e, UA=UA, U=UA / H["Ao"], NTU=lo, kind=kind,
               arrangements={k: dict(eff=st_case.eff(lo, cr, k), Q=st_case.eff(lo, cr, k) * Cm * (Thi - t.Tin)) for k in H["arr"]})
    # ---- passes
    kk = [k for k in range(g.NL) if g.nL <= k < g.NL - g.nR]
    xs = g.xm[kk]
    QF = g.tube_flux()
    inside = [i for i, k in enumerate(kk) if g.lay_sh[k]]
    ki = [kk[i] for i in inside]
    wx = g.dx[ki]
    do, di = geo.tube.od / 1e3, (geo.tube.od - 2 * geo.tube.t) / 1e3
    prof, passes = {}, []
    for p in range(1, s.npass() + 1):
        ids = np.where(g.tubes[:, 2] == p)[0]
        c = np.where((g.zone == Z["bore"]) & np.isin(g.tag, ids))[0]
        f = g.U[np.ix_(kk, c)][..., 0] * g.A2[c]
        prof[p] = (f * g.T[np.ix_(kk, c)]).sum(1) / f.sum(1)
        fwd = f.sum() > 0
        km = kk[len(kk) // 2]
        per = np.array([abs((g.U[km][(g.zone == Z["bore"]) & (g.tag == i)][:, 0] * g.A2[(g.zone == Z["bore"]) & (g.tag == i)]).sum()) for i in ids])
        w = np.where((g.zone == Z["wall"]) & np.isin(g.tag, ids))[0]
        tw = (np.nanmean(g.T[np.ix_(ki, w)], axis=1) * wx).sum() / wx.sum()
        tb = (prof[p][inside] * wx).sum() / wx.sum()
        q = float(QF[:, ids].sum())
        Ai = len(ids) * math.pi * di * geo.shell.length / 1e3
        ti = tw - q / Ai * (geo.tube.t / 2e3) / s.d.wall.k
        a, b = (prof[p][0], prof[p][-1]) if fwd else (prof[p][-1], prof[p][0])
        passes.append(dict(p=p, tubes=len(ids), dir="→" if fwd else "←", T_in=float(a), T_out=float(b), Q=q, Tw=float(tw), Tb=float(tb), h_i=float(q / (Ai * (ti - tb))),
                           flow_min=float(per.min() / per.mean()), flow_max=float(per.max() / per.mean()), mdot=float(t.rho * abs(f.sum(1)).mean()),
                           v=float(t.rho * abs(f.sum(1)).mean() / t.rho / (len(ids) * math.pi * di ** 2 / 4))))
    res["passes"] = passes
    res["header_jump"] = [abs(a["T_out"] - b["T_in"]) for a, b in zip(passes[:-1], passes[1:])]
    Tw = np.where(g.reg == 3, g.T, np.nan)
    res["tube_wall_T"] = [float(np.nanmin(Tw)), float(np.nanmax(Tw))]
    wl = np.array([np.nanmean(Tw[k]) if (g.reg[k] == 3).any() else np.nan for k in kk])
    regions = [("wall", "tubeInner"), ("tubes", "tubeInner")] + ([("shell", "tubeOuter"), ("wall", "tubeOuter")] if g.single else [])
    res["interface_Q"] = {"%s.%s" % q: foam.patch_q(case, q[0], q[1], time) for q in regions}
    sh = None
    if g.single:
        sh = np.array([np.nanmean(np.where(g.reg[k] == 1, g.T[k], np.nan)) if (g.reg[k] == 1).any() else np.nan for k in kk])
        bf = list(geo.baffles)
        order = np.argsort([b.x for b in bf])
        edges = [s.xs()[1]] + [bf[i].x for i in order] + [s.xs()[2]]
        res["bay_T"], res["bay_Q"] = [], []
        for a, b in zip(edges[:-1], edges[1:]):
            lay = [k for k in ki if a + 7 < g.xm[k] < b or (b - a < 30 and a < g.xm[k] < b)]
            num = sum(np.nansum(np.where(g.reg[k] == 1, g.T[k] * g.A2, 0)) * g.dx[k] for k in lay)
            den = sum(np.sum(np.where(g.reg[k] == 1, g.A2, 0)) * g.dx[k] for k in lay)
            res["bay_T"].append(float(num / den) if den else None)
            res["bay_Q"].append(float(QF[(g.xm[ki] > a) & (g.xm[ki] < b)].sum()))
        ring = g.zone == Z["ring"]
        res["baffles"] = []
        for i in order:
            b, k = bf[i], int(g.M["baf_layer"][i])
            f, fc = g.plane_flux(k)
            c = g.cen[fc, 0 if b.get("axis") == "y" else 1]
            rg = ring[fc]
            R_ = geo.shell.id / 2
            row = dict(x=b.x, net=float(f.sum()), joint=float(f[rg].sum()))
            if b.get("axis") in ("y", "z"):
                wt = b["to"] if R_ - b["to"] > R_ + b["from"] else b["from"]       # the larger cut is the window
                win = (c > b["to"]) if wt == b["to"] else (c < b["from"])
                row["window"] = float(f[~rg & win].sum())
                row["leak"] = float(f[~rg & ~win].sum())
            else:
                row["window"], row["leak"] = float(f[~rg].sum()), 0.0
            res["baffles"].append(row)
        ts = np.array([np.nansum(np.where(g.reg[k] == 1, g.T[k] * g.A2, 0)) / np.sum(np.where(g.reg[k] == 1, g.A2, 0)) for k in ki])
        tw = np.array([np.nanmean(Tw[k]) for k in ki])
        res["h_o_mean"] = float(Q / (H["Ao"] * ((ts - tw) * wx).sum() / wx.sum()))
    res["h_i_mean"] = sum(p["h_i"] * p["tubes"] for p in passes) / len(g.tubes)
    res["U_max"] = {n: float(np.nanmax(np.where(g.reg == r, g.SP, np.nan))) for n, r in (("shell", 1), ("tubes", 2)) if (g.reg == r).any()}
    res["cells"] = {k: v["cells"] for k, v in json.load(open(os.path.join(case, "mesh_summary.json"))).items()}
    res["mesh"] = json.load(open(os.path.join(case, "mesh_summary.json")))
    res["qa"] = qa(spec, case, res)
    res["findings"] = findings(spec, res)
    return g, res, dict(xs=xs, prof=prof, sh=sh, wl=wl)


def continuity(case):
    """last 'sum local' per fluid region"""
    L = open(os.path.join(case, "log.run"), errors="replace").read()
    return {r: float(v) for r, v in re.findall(r"^(\w+) time step continuity errors : sum local = ([-\d.e+]+)", L, re.M)}


def qa(spec, case, r):
    """rows (check, value, limit, PASS | FAIL | WARN)"""
    rows = []

    def add(n, v, lim, ok, warn=False):
        rows.append((n, v, lim, "PASS" if ok else ("WARN" if warn else "FAIL")))

    if r["single"]:
        im = abs(r["Q_hot"] - r["Q_cold"]) / r["Q_hot"]
        add("Cân bằng nhiệt hai dòng", "%.2f %%" % (100 * im), "1 %", im < 0.01)
    iq = [abs(v) for v in r["interface_Q"].values()]
    if r.get("baffles"):
        e = max(abs(abs(b["net"]) / spec.streams.shell.m - 1) for b in r["baffles"])
        add("Lưu lượng qua từng mặt baffle = lưu lượng vào", "%.2f %%" % (100 * e), "1 %", e < 0.01)
    sp = (max(iq) - min(iq)) / max(iq)
    add("Nhiệt qua thành, các vùng khớp nhau", "%.2f %%" % (100 * sp), "0.5 %", sp < 0.005)
    d = abs(np.mean(iq) - r["Q"]) / r["Q"]
    add("Nhiệt qua thành so với enthalpy dòng", "%.2f %%" % (100 * d), "1 %", d < 0.01)
    if r["header_jump"]:
        j = max(r["header_jump"])
        add("Nhiệt độ nối tiếp giữa các pass", "%.2f K" % j, "0.5 K", j < 0.5)
    tot = sum(p["Q"] for p in r["passes"])
    e2 = max(abs(p["Q"] - spec.streams.tubes.m * spec.streams.tubes.cp * (p["T_out"] - p["T_in"])) / max(p["Q"], 1) for p in r["passes"])
    add("Từng pass: nhiệt thành = tăng enthalpy", "%.1f %%" % (100 * e2), "4 %", e2 < 0.04)
    for k in ("T_out_tubes", "T_out_shell"):
        if k in r["hist"]:
            H = r["hist"][k]
            old = [v for i, v in H if i <= H[-1][0] - 25]
            dr = abs(H[-1][1] - old[-1]) if old else 99
            lim = max(0.1, 1.5e-3 * r["hand"]["dT"])
            add("Trôi 25 vòng cuối, " + k, "%.3f K" % dr, "%.2f K" % lim, dr < lim)
    for reg, c in continuity(case).items():
        add("Sai số khối lượng cục bộ, " + reg, "%.1e" % c, "0.05", c < 0.05)
    import st_case
    rows += [foam.range_row(case, foam.times(case)[-1], reg, st_case.temperatures(spec)) for reg in r["mesh"] if reg != "wall"]
    for reg, m in r["mesh"].items():
        add("checkMesh, " + reg, "OK" if m.get("checkMesh") else "lỗi", "OK", bool(m.get("checkMesh")))
        if m.get("dV_percent") is not None:
            add("Thể tích lưới so với CAD, " + reg, "%.2f %%" % m["dV_percent"], "2 %", abs(m["dV_percent"]) < 2)
    q = r["Q"] / r["hand"]["arr"][r["kind"]]["Q"]
    add("Công suất CFD / tính tay", "%.2f" % q, "0.6 - 1.4", 0.6 < q < 1.4, True)
    q = r["h_i_mean"] / r["hand"]["hi"]
    add("h trong ống CFD / Gnielinski", "%.2f" % q, "0.75 - 1.25", 0.75 < q < 1.25, True)
    add("Chênh lưu lượng giữa các ống", "%.0f %%" % (100 * max(max(p["flow_max"] - 1, 1 - p["flow_min"]) for p in r["passes"])), "15 %",
        max(max(p["flow_max"] - 1, 1 - p["flow_min"]) for p in r["passes"]) < 0.15, True)
    rows.append(foam.study(spec, sum(r["cells"].values()), dict(Q=r["Q"], Tc_out=r["Tc_out"], Th_out=r.get("Th_out"), U=r["U"], dp_tube=r["dp_tube"], dp_shell=r.get("dp_shell"))))
    return rows


def findings(spec, r):
    out = []
    for i, b in enumerate(r.get("baffles") or []):
        if abs(b["net"]) > 0 and abs(b["joint"] / b["net"]) > 0.1:
            out.append("Baffle %d: %.0f %% dòng vỏ (%.2f / %.2f kg/s) đi vòng qua khoang khớp giãn nở. Cần xác nhận khớp có ống lót trong (liner) hay không." % (
                i + 1, 100 * b["joint"] / b["net"], abs(b["joint"]), abs(b["net"])))
        if abs(b["net"]) > 0 and b["leak"] / b["net"] > 0.05:
            out.append("Baffle %d: %.0f %% lưu lượng lọt qua phía đối diện cửa baffle." % (i + 1, 100 * b["leak"] / b["net"]))
        if abs(b["net"]) > 0 and b["leak"] / b["net"] < -0.05:
            out.append("Baffle %d: có dòng ngược qua mép đối diện cửa (%.0f %%)." % (i + 1, 100 * b["leak"] / b["net"]))
    ok = [p for p in r["passes"] if p["T_out"] <= p["T_in"]]
    for p in ok:
        out.append("Pass %d không tăng nhiệt (%.1f → %.1f °C): kiểm tra hội tụ hoặc bố trí dòng." % (p["p"], p["T_in"], p["T_out"]))
    if r["single"]:
        q = r["h_o_mean"] / r["hand"]["ho"]
        if not 0.7 < q < 1.4:
            out.append("h phía vỏ CFD %.0f W/m²K bằng %.2f lần Kern: xem đường dòng để biết dòng tắt hoặc vùng chết (h tính theo nhiệt độ trung bình thể tích)." % (r["h_o_mean"], q))
    return out


# ------------------------------------------------------------------------------------------------------- figures
def figures(spec, g, r, c, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    plt.rcParams.update({"font.size": 11, "font.family": "Arial"})
    st = spec.streams
    Th = st.shell.Tin if g.single else st.shell["T"]
    lim = (min(st.tubes.Tin, Th), max(st.tubes.Tin, Th))
    xa, xb = g.X.min(), g.X.max()
    rmax = max(np.abs(g.pts[g.nx[np.where((g.reg > 0).any(0))[0]]]).max(), 1)
    normal, pos = g.planes()
    other = "Y" if normal == "z" else "Z"

    def plan(at, name, what, regs, title, vmax=None, quiver=False, tl=None, xl=None):
        Q, I = g.slice_quads(normal, at)
        rr = g.reg[I[:, 0], I[:, 1]]
        m = np.isin(rr, regs)
        v = (g.T if what == "T" else g.SP)[I[m, 0], I[m, 1]]
        xl = xl or (xa - 20, xb + 20)
        asp = 2 * rmax / (xl[1] - xl[0])
        fig, ax = plt.subplots(figsize=(17, min(9, max(3.4, 15 * asp + 1.1))))
        pc = PolyCollection(Q[m], array=v, cmap="turbo" if what == "T" else "viridis", edgecolors="none", antialiased=False)
        pc.set_clim(*((tl or lim) if what == "T" else (0, vmax)))
        ax.add_collection(pc)
        if quiver:
            q_ = np.where(rr == 1)[0]
            bins = {}
            bx, by = (xl[1] - xl[0]) / 55, 2 * rmax / 22
            for j in q_:
                x, y = Q[j].mean(0)
                bins.setdefault((int(x // bx), int(y // by)), []).append(j)
            ci = 1 if normal == "z" else 2
            A = np.array([(Q[js].mean((0, 1))[0], Q[js].mean((0, 1))[1], np.nanmean(g.U[I[js, 0], I[js, 1], 0]), np.nanmean(g.U[I[js, 0], I[js, 1], ci])) for js in bins.values()])
            n_ = np.hypot(A[:, 2], A[:, 3]) + 1e-12
            s_ = np.minimum(1, n_ / (0.3 * vmax))
            ax.quiver(A[:, 0], A[:, 1], A[:, 2] / n_ * s_, A[:, 3] / n_ * s_, color="k", scale=62, width=0.0011, headwidth=4)
        ax.set_xlim(*xl); ax.set_ylim(-rmax * 1.03, rmax * 1.03); ax.set_aspect("equal")
        ax.set_xlabel("X (mm)"); ax.set_ylabel(other + " (mm)"); ax.set_title(title)
        fig.colorbar(pc, ax=ax, label="T (°C)" if what == "T" else "|U| (m/s)", pad=0.01, shrink=0.8)
        plt.tight_layout(); plt.savefig(os.path.join(out, name), dpi=125); plt.close()

    figs = []
    xs = spec.xs()
    if g.single:
        sp = np.where(g.reg == 1, g.SP, np.nan)
        vm = float(np.nanpercentile(sp, 97))
        tl = (float(np.nanpercentile(np.where(g.reg == 1, g.T, np.nan), 1)), lim[1])
        xl = (xs[1] - 30, xs[2] + 30)
        plan(0.47, "plan_U_shell.png", "U", (1,), "Vận tốc phía vỏ, mặt cắt %s = 0" % normal.upper(), vm, True, xl=xl)
        plan(0.47, "plan_T_shell.png", "T", (1,), "Nhiệt độ phía vỏ, mặt cắt %s = 0" % normal.upper(), tl=tl, xl=xl)
        figs += ["plan_U_shell.png", "plan_T_shell.png"]
    for i, p in enumerate(pos):
        n = "plan_T_row%d.png" % (i + 1)
        plan(p, n, "T", (1, 2, 3), "Nhiệt độ qua hàng ống %s = %.0f mm" % (normal.upper(), p))
        figs.append(n)
    sh = np.where(g.lay_sh)[0]
    ks = [int(np.argmin(abs(np.where(g.lay_sh, g.xm, 1e9) - (g.xm[sh[0]] + f * (g.xm[sh[-1]] - g.xm[sh[0]]))))) for f in (0.08, 0.25, 0.42, 0.58, 0.75, 0.92)]
    fig, ax = plt.subplots(2, 3, figsize=(16, 10.4))
    for a, k in zip(ax.flat, ks):
        m = (g.reg[k] > 0) & (g.rad < spec.geo.shell.id / 2 * g.f * 1.001)
        pc = PolyCollection([g.pts[q[q >= 0]] for q in g.CN[m]], array=g.T[k][m], cmap="turbo", edgecolors="none", antialiased=False)
        pc.set_clim(*lim)
        a.add_collection(pc)
        R = spec.geo.shell.id / 2 * 1.06
        a.set_xlim(R, -R); a.set_ylim(-R, R); a.set_aspect("equal"); a.set_title("X = %.0f mm" % g.xm[k])
    fig.colorbar(pc, ax=ax, label="T (°C)", shrink=0.8)
    plt.savefig(os.path.join(out, "T_sections.png"), dpi=100, bbox_inches="tight"); plt.close()
    fig, ax = plt.subplots(figsize=(11, 5.6))
    if g.single:
        ax.plot(c["xs"], c["sh"], color="#d1410c", lw=2.2, label="Vỏ (trung bình tiết diện)")
    cols = plt.get_cmap("Blues")(np.linspace(0.45, 0.95, len(c["prof"])))
    for (p, v), cl in zip(c["prof"].items(), cols[::-1]):
        ax.plot(c["xs"], v, color=cl, lw=2, label="Pass %d %s" % (p, r["passes"][p - 1]["dir"]))
    ax.plot(c["xs"], c["wl"], color="#555", lw=1.2, ls="--", label="Thành ống (trung bình)")
    ax.set_xlabel("X (mm)"); ax.set_ylabel("T (°C)"); ax.grid(alpha=.3); ax.legend(ncol=2, fontsize=9); ax.set_title("Phân bố nhiệt độ dọc thiết bị")
    plt.tight_layout(); plt.savefig(os.path.join(out, "T_profiles.png"), dpi=125); plt.close()
    convergence(r["hist"], out, plt)
    fig, ax = plt.subplots(1, 2, figsize=(13, 6.2))
    col = np.array([[1, 1, 1], [.98, .66, .48], [.50, .68, .95], [.40, .40, .40]])
    k = ks[2]
    R = spec.geo.shell.id / 2 * 1.05
    y0, z0 = g.tubes[len(g.tubes) // 3, :2]
    w = spec.geo.tube.od * 2.2
    for a, L in ((ax[0], (-R, R, -R, R)), (ax[1], (y0 - w, y0 + w, z0 - w, z0 + w))):
        m = (g.reg[k] > 0) & (g.rad < R)
        a.add_collection(PolyCollection([g.pts[q[q >= 0]] for q in g.CN[m]], facecolors=col[g.reg[k][m]], edgecolors="k", linewidths=.15 if L[0] == -R else .4))
        a.set_xlim(L[0], L[1]); a.set_ylim(L[2], L[3]); a.set_aspect("equal")
    ax[0].set_title("Lưới mặt cắt X = %.0f mm" % g.xm[k]); ax[1].set_title("Phóng lớn quanh ống")
    plt.tight_layout(); plt.savefig(os.path.join(out, "mesh.png"), dpi=105); plt.close()
    return figs


def convergence(hist, out, plt):
    fig, ax = plt.subplots(1, 2, figsize=(13, 4.4))
    cl = {"tubes": "#1f5fbf", "shell": "#d1410c"}
    for k, v in hist.items():
        n = k.split("_")[-1]
        v = np.array([q for q in v if q[0] > 4])
        if k.startswith("T_out"):
            ax[0].plot(v[:, 0], v[:, 1], color=cl.get(n), label="T ra, " + n)
        else:
            ax[1].semilogy(v[:, 0], np.abs(v[:, 1]) / 1e3 + 1e-6, color=cl.get({"tube": "tubes"}.get(n, n)), label="Δp, " + n)
    for a, l in zip(ax, ("T (°C)", "Δp (kPa)")):
        a.set_xlabel("vòng lặp"); a.set_ylabel(l); a.grid(alpha=.3); a.legend()
    plt.tight_layout(); plt.savefig(os.path.join(out, "convergence.png"), dpi=115); plt.close()
