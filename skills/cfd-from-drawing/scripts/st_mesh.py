"""Shell-and-tube mesh: one conformal section mesh (Y, Z) extruded along X and split into regions
shell (hot), tubes (cold: bores + both channels) and wall (tubes), written as OpenFOAM polyMesh + mesh_meta.npz.

Why not snappyHexMesh / tets: the gaps between tubes are ~6 mm on a 2.5 m bundle; an extruded section gives 1:1 faces
through the tube wall (exact CHT coupling), long cells along the tubes and a (layer, cell) grid for post-processing.
Simplifications: tubesheets, baffles, rods, shell adiabatic; no clearances; nozzles are patches; partitions zero-thickness.
"""
import math
import os
import subprocess
import time

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

ZONES = {n: i for i, n in enumerate("bore wall inter rod ring".split())}
DIR = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}


def eq_r(r, n):
    """circumradius of the n-gon with the area of the circle"""
    a = 2 * math.pi / n
    return r * math.sqrt(a / math.sin(a))


class Sec:
    def __init__(self):
        self.pts, self.key, self.cells, self.zone, self.tag = [], {}, [], [], []

    def node(self, y, z):
        k = (round(y * 2e3), round(z * 2e3))
        for a in (0, 1, -1):
            for b in (0, 1, -1):
                i = self.key.get((k[0] + a, k[1] + b))
                if i is not None:
                    return i
        self.key[k] = len(self.pts)
        self.pts.append((y, z))
        return len(self.pts) - 1

    def cell(self, nodes, zone, tag=-1):
        nodes = [a for i, a in enumerate(nodes) if a != nodes[i - 1]]
        p = np.array([self.pts[i] for i in nodes])
        a = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
        self.cells.append(list(nodes) if a > 0 else list(nodes)[::-1])
        self.zone.append(ZONES[zone])
        self.tag.append(tag)


def poly(cy, cz, r, n):
    R = eq_r(r, n)
    return [(cy + R * math.cos(2 * math.pi * k / n), cz + R * math.sin(2 * math.pi * k / n)) for k in range(n)]


def o_grid(s, cy, cz, ri, ro, n, tag):
    """core m x m + 2 rings (bore) + 1 ring (wall); n = 4 m, m even"""
    m = n // 4
    idx = {}
    q = 0.56 * eq_r(ri, n)
    for i in range(m + 1):
        for j in range(m + 1):
            a, b = 2 * i / m - 1, 2 * j / m - 1
            idx[i, j] = (cy + q * a * math.sqrt(1 - 0.3 * b * b), cz + q * b * math.sqrt(1 - 0.3 * a * a))
    for i in range(m):
        for j in range(m):
            s.cell([s.node(*idx[t]) for t in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))], "bore", tag)
    per = [(m, j) for j in range(m)] + [(i, m) for i in range(m, 0, -1)] + [(0, j) for j in range(m, 0, -1)] + [(i, 0) for i in range(m)]
    h = per.index((m, m // 2))
    core = [idx[p] for p in per[h:] + per[:h]]
    pi_, po_ = poly(cy, cz, ri, n), poly(cy, cz, ro, n)
    rings = [core, [(c[0] + 0.55 * (p[0] - c[0]), c[1] + 0.55 * (p[1] - c[1])) for c, p in zip(core, pi_)], pi_, po_]
    for k in range(3):
        for e in range(n):
            a, b, w = rings[k], rings[k + 1], (e + 1) % n
            s.cell([s.node(*a[e]), s.node(*b[e]), s.node(*b[w]), s.node(*a[w])], "wall" if k == 2 else "bore", tag)
    return po_


def fan(s, cy, cz, r, n, tag):
    p = poly(cy, cz, r, n)
    for k in range(0, n, 2):
        s.cell([s.node(cy, cz), s.node(*p[k]), s.node(*p[k + 1]), s.node(*p[(k + 2) % n])], "rod", tag)
    return p


class Model:
    """section + planes + region array of one spec"""

    def __init__(self, spec, gmsh, work):
        g = spec.geo
        self.s, self.g = spec, g
        self.nc, self.ns = int(spec.mesh.nc), int(spec.mesh.ns)
        self.size = float(spec.mesh.size or (min_gap(spec) / 2.0))
        self.Rsh = g.shell.id / 2
        self.X = spec.xs()
        self.RL, self.RR = spec.channel("L").id / 2, spec.channel("R").id / 2
        self.tubes = spec.tubes()
        self.rods = g.get("rods") or []
        self.parts = g.get("partitions") or []
        self.jp = spec.joint_profile()
        self.section(gmsh, work)
        self.planes()
        self.regions()

    # ---------------------------------------------------------------- section mesh
    def section(self, gmsh, work):
        s, size = Sec(), self.size
        do, di = self.g.tube.od, self.g.tube.od - 2 * self.g.tube.t
        holes, round_ = [], []                     # round_: (y, z, circumradius) objects a partition line may run through
        for k, (y, z, _) in enumerate(self.tubes):
            holes.append(o_grid(s, y, z, di / 2, do / 2, self.nc, k))
            round_.append((y, z, eq_r(do / 2, self.nc)))
        for k, (y, z, d, _, _) in enumerate(self.rods):
            n = 8 if d < 15 else 16
            holes.append(fan(s, y, z, d / 2, n, k))
            round_.append((y, z, eq_r(d / 2, n)))
        ns, rs = self.ns, eq_r(self.Rsh, self.ns)
        ang = np.arange(ns) * 2 * math.pi / ns
        lines = sorted({(p[1], float(p[2])) for p in self.parts})          # ("y" | "z", at)
        snap = {}
        for ax, at in lines:
            c = math.acos(at / rs) if ax == "y" else math.asin(at / rs)
            for a in ((c, 2 * math.pi - c) if ax == "y" else (c % (2 * math.pi), math.pi - c)):
                i = int(np.argmin(np.minimum(abs(ang - a), 2 * math.pi - abs(ang - a))))
                ang[i] = a
                snap.setdefault((ax, at), []).append(i)
        shell = [(rs * math.cos(a), rs * math.sin(a)) for a in ang]
        geo, npt, nln, allp = [], [0], [0], {}

        def pt(y, z):
            npt[0] += 1
            geo.append("Point(%d)={%.9f,%.9f,0,%g};" % (npt[0], y, z, size))
            return npt[0]

        def ln(a, b, n=1):
            nln[0] += 1
            geo.append("Line(%d)={%d,%d};\nTransfinite Curve{%d}=%d;" % (nln[0], a, b, nln[0], n + 1))
            return nln[0]

        def loop(ps):
            ids = [pt(*p) for p in ps]
            for p, i in zip(ps, ids):
                allp[round(p[0], 4), round(p[1], 4)] = i
            ls = [ln(ids[k], ids[(k + 1) % len(ids)]) for k in range(len(ids))]
            geo.append("Curve Loop(%d)={%s};" % (nln[0] + 100000, ",".join(map(str, ls))))
            return nln[0] + 100000

        ol = loop(shell)
        hl = [loop(h) for h in holes]
        geo.append("Plane Surface(1)={%s};" % ",".join(map(str, [ol] + hl)))
        emb = []

        def seg(p, q):
            ids = []
            for c in (p, q):
                kk = (round(c[0], 4), round(c[1], 4))
                if kk not in allp:
                    allp[kk] = pt(*c)
                    geo.append("Point{%d} In Surface{1};" % allp[kk])
                ids.append(allp[kk])
            emb.append(ln(ids[0], ids[1], max(1, round(math.dist(p, q) / size))))

        for ax, at in lines:
            half = math.sqrt(rs ** 2 - at ** 2)
            stops = [(-half, -half), (half, half)]
            for y, z, r in round_:
                c, al = (y, z) if ax == "y" else (z, y)
                if abs(c - at) < 1e-6:
                    stops.append((al - r, al + r))
                elif abs(c - at) < r + 0.3:
                    raise SystemExit("partition line %s = %.2f runs off-centre through a tube / rod at (%.1f, %.1f)" % (ax, at, y, z))
            for ax2, at2 in lines:
                if ax2 != ax and abs(at2) < half:
                    stops.append((at2, at2))
            stops.sort()
            P = (lambda v: (at, v)) if ax == "y" else (lambda v: (v, at))
            for a, b in zip(stops[:-1], stops[1:]):
                if b[0] - a[1] > 0.05:
                    seg(P(a[1]), P(b[0]))
        if emb:
            geo.append("Line{%s} In Surface{1};" % ",".join(map(str, emb)))
        geo += ["Mesh.MeshSizeExtendFromBoundary=0;", "Mesh.MeshSizeMax=%g;" % size, "Mesh.MeshSizeMin=%g;" % (size * 0.4), "Mesh.Algorithm=6;",
                "Mesh.RecombinationAlgorithm=1;", "Recombine Surface{1};", "Mesh.SaveAll=1;", "Mesh.MshFileVersion=2.2;"]
        gp = os.path.join(work, "section.geo")
        open(gp, "w").write("\n".join(geo))
        r = subprocess.run([gmsh, gp, "-2", "-o", gp[:-3] + "msh", "-v", "2"], capture_output=True, text=True)
        bad = [x for x in (r.stdout + r.stderr).splitlines() if "Error" in x]
        if bad:
            raise SystemExit("gmsh: " + "; ".join(bad[:3]))
        L = open(gp[:-3] + "msh").read().split("\n")
        i = L.index("$Nodes")
        nid = {int(t[0]): (float(t[1]), float(t[2])) for t in (x.split() for x in L[i + 2:i + 2 + int(L[i + 1])])}
        i = L.index("$Elements")
        for x in L[i + 2:i + 2 + int(L[i + 1])]:
            t = list(map(int, x.split()))
            if t[1] in (2, 3):
                s.cell([s.node(*nid[a]) for a in t[3 + t[2]:]], "inter")
        # rings outside the shell bore: channels, then the joint
        rr = [self.Rsh]
        for R in sorted({self.RL, self.RR}):
            if R > rr[-1] + 0.5:
                n = max(1, round((R - rr[-1]) / 9))
                rr += list(np.linspace(rr[-1], R, n + 1)[1:])
        if self.jp:
            R = max(r_ for _, r_ in self.jp)
            if R > rr[-1]:
                n = max(2, round((R - rr[-1]) / 17))
                rr += list(np.linspace(rr[-1], R, n + 1)[1:])
        f = rs / self.Rsh
        for k in range(len(rr) - 1):
            for q in range(ns):
                a0, a1 = ang[q], ang[(q + 1) % ns]
                s.cell([s.node(f * r_ * math.cos(a), f * r_ * math.sin(a)) for r_, a in ((rr[k], a0), (rr[k + 1], a0), (rr[k + 1], a1), (rr[k], a1))], "ring", k)
        self.pts, self.cells = np.array(s.pts), s.cells
        self.zone, self.tag, self.f = np.array(s.zone), np.array(s.tag), f
        self.on = {}
        for ax, at in lines:
            m = np.abs(self.pts[:, 0 if ax == "y" else 1] - at) < 1e-3
            for i in snap[ax, at]:
                for r_ in rr[1:]:
                    m[s.node(f * r_ * math.cos(ang[i]), f * r_ * math.sin(ang[i]))] = True
            self.on[ax, at] = m
        self.cen = np.array([self.pts[c].mean(0) for c in self.cells])
        self.rad = np.hypot(*self.cen.T)

    # ---------------------------------------------------------------- X planes
    def planes(self):
        g, (xa, x0, x1, xr) = self.g, self.X
        dx = float(self.s.mesh.dx)
        noz = [n for n in g.nozzles.values() if n.on == "shell"]
        used = [g.nozzles[k] for k in (self.s.streams.shell.get("inlet"), self.s.streams.shell.get("outlet")) if k in g.nozzles] or noz
        baf = [(b.x, b.x + b.t) for b in g.baffles]
        marks = {x0, x1} | {q for b in baf for q in b}
        ej = (self.jp[0][0], self.jp[-1][0]) if self.jp else None
        if ej:
            marks |= set(ej)

        def h(x):
            v = dx
            for n in used:
                v = min(v, max(4.0, n.id / 9) + max(0, abs(x - n.x) - n.id * 0.6) * 0.15)
            if ej and ej[0] - 10 < x < ej[1] + 10:
                v = min(v, (ej[1] - ej[0]) / 24)
            for a, b in baf:
                v = min(v, max(4.0, 0.25 * dx) + 0.35 * min(abs(x - a), abs(x - b)))
            return v

        m = sorted(marks)
        xs = [m[0]]
        for a, b in zip(m[:-1], m[1:]):
            if any(abs(a - q[0]) < 1e-6 for q in baf):
                xs.append(b)
                continue
            t = np.linspace(a, b, 400)
            c = np.concatenate([[0], np.cumsum(np.diff(t) / np.array([h(x) for x in (t[:-1] + t[1:]) / 2]))])
            n = max(1, round(c[-1]))
            xs += list(np.interp(np.arange(1, n + 1) * c[-1] / n, c, t))
            xs[-1] = b
        nt = max(2, round(g.tubesheet.t / 17))
        core = list(np.linspace(xa, x0, nt + 1))[:-1] + xs + list(np.linspace(x1, xr, nt + 1))[1:]
        one = np.ones(len(self.pts))
        rn0 = np.hypot(*self.pts.T) / self.f

        def side(tag, R):
            c = self.s.channel(tag)
            nz = [n for n in g.nozzles.values() if n.on == ("left" if tag == "L" else "right") and n.dir[1] != "x"]
            far = max([abs(n.x - (xa if tag == "L" else xr)) + n.id / 2 for n in nz], default=0) + 10
            if c.head_depth <= 0:
                ge = c.length
            else:
                ge = min(max(far, 0.55 * c.length), 0.97 * c.length)
            first = [x for x in (8, 24, 45) if x < 0.3 * ge]
            n = max(4, round((ge - (first[-1] if first else 0)) / max(14.0, dx * 0.55)))
            pl = [x * one for x in first + list(np.linspace(first[-1] if first else 0, ge, n + 1)[1:])]
            if c.head_depth > 0:
                H = c.length + c.head_depth * np.sqrt(np.maximum(0, 1 - (np.minimum(rn0, R) / R) ** 2))
                nm = max(4, round((c.length + c.head_depth - ge) / max(18.0, dx * 0.8)))
                pl += [ge + (H - ge) * t for t in np.linspace(0, 1, nm + 1)[1:]]
            return pl

        oL, oR = side("L", self.RL), side("R", self.RR)
        self.XP = np.array([xa - o for o in oL[::-1]] + [x * one for x in core] + [xr + o for o in oR])
        self.nL, self.nR = len(oL), len(oR)
        self.NL = len(self.XP) - 1
        self.xm = 0.5 * (self.XP[:-1, 0] + self.XP[1:, 0])
        k = np.arange(self.NL)
        self.lay_l, self.lay_r = k < self.nL, k >= self.NL - self.nR
        self.mid = ~(self.lay_l | self.lay_r)
        self.lay_sh = self.mid & (self.xm > x0) & (self.xm < x1)
        self.baf_layer = {}

    # ---------------------------------------------------------------- region of every (layer, cell)
    def regions(self):
        Z, g = ZONES, self.g
        reg = np.zeros((self.NL, len(self.cells)), np.int8)
        for lay, R in ((self.lay_l, self.RL), (self.lay_r, self.RR)):
            reg[np.ix_(lay, np.where(self.rad < R * self.f * 0.9999)[0])] = 2
        reg[np.ix_(self.mid, np.where(self.zone == Z["bore"])[0])] = 2
        reg[np.ix_(self.lay_sh, np.where(self.zone == Z["wall"])[0])] = 3
        if self.s.single_phase():
            reg[np.ix_(self.lay_sh, np.where(self.zone == Z["inter"])[0])] = 1
            for k, (_, _, _, a, b) in enumerate(self.rods):
                reg[np.ix_(self.lay_sh & ((self.xm < a) | (self.xm > b)), np.where((self.zone == Z["rod"]) & (self.tag == k))[0])] = 1
            for i, b in enumerate(g.baffles):
                k = np.where((self.xm > b.x) & (self.xm < b.x + b.t))[0]
                assert len(k) == 1
                self.baf_layer[i] = int(k[0])
                c = self.cen[:, 0 if b.get("axis") == "y" else 1]
                inside = self.rad < self.Rsh * self.f
                if b.get("axis") in ("y", "z"):
                    plate = inside & (c > b["from"]) & (c < b["to"])
                else:                                                  # disc / doughnut: rmin, rmax
                    plate = inside & (self.rad > (b.get("rmin") or 0)) & (self.rad < (b.get("rmax") or 1e9))
                reg[k[0], plate & np.isin(self.zone, [Z["inter"], Z["rod"]])] = 0
            if self.jp:
                xj, rj = np.array(self.jp).T
                ring = np.where(self.zone == Z["ring"])[0]
                for k in np.where((self.xm > xj[0]) & (self.xm < xj[-1]))[0]:
                    reg[k, ring[self.rad[ring] / self.f < np.interp(self.xm[k], xj, rj)]] = 1
        self.reg = reg


def min_gap(spec):
    tb = spec.tubes()
    return min(math.dist(a[:2], b[:2]) for i, a in enumerate(tb) for b in tb[i + 1:]) - spec.geo.tube.od


def wlist(path, cls, obj, rows):
    with open(path, "w", newline="\n") as fh:
        fh.write("FoamFile\n{\n    format ascii;\n    class %s;\n    object %s;\n}\n%d\n(\n" % (cls, obj, len(rows)))
        fh.write("\n".join(rows))
        fh.write("\n)\n")


def build(spec, env, case):
    t0 = time.time()
    os.makedirs(case, exist_ok=True)
    m = Model(spec, env["gmsh"], case)
    g, Z, pts, reg, NL = spec.geo, ZONES, m.pts, m.reg, m.NL
    NN, NP, nc2, X = len(pts), NL + 1, len(m.cells), m.XP
    n4 = np.array([len(c) for c in m.cells])
    CN = -np.ones((nc2, 4), np.int64)
    for c, nd in enumerate(m.cells):
        CN[c, :len(nd)] = nd
    ed = {}
    for c, nd in enumerate(m.cells):
        for q in range(len(nd)):
            i, j = nd[q], nd[(q + 1) % len(nd)]
            e = ed.setdefault((min(i, j), max(i, j)), [i, j, c, -1])
            if e[2] != c:
                assert e[3] == -1, "non-manifold edge"
                e[3] = c
    ea, eb, el, er = np.array(list(ed.values())).T
    emid = 0.5 * (pts[ea] + pts[eb])
    part = {"L": np.zeros(len(ea), bool), "R": np.zeros(len(ea), bool)}
    for side, ax, at, a, b in m.parts:
        on = m.on[ax, float(at)]
        along = emid[:, 1 if ax == "y" else 0]
        part[side] |= on[ea] & on[eb] & (along > a - 1e-6) & (along < b + 1e-6)
    py, pz = pts[np.where(CN >= 0, CN, CN[:, :1])].transpose(2, 0, 1)
    A2 = 0.5 * np.abs(sum(py[:, i] * pz[:, (i + 1) % 4] - py[:, (i + 1) % 4] * pz[:, i] for i in range(4))) * 1e-6
    tubes = np.array(m.tubes)
    meta = dict(tubes=tubes, X=X, pts=pts, zone=m.zone, tag=m.tag, CN=CN, nL=m.nL, nR=m.nR, lay_sh=m.lay_sh, xm=m.xm, cen=m.cen, rad=m.rad, A2=A2, f=m.f,
                baf_layer=np.array([m.baf_layer.get(i, -1) for i in range(len(g.baffles))]))
    print("section: cells %d (%s), size %.2f mm; layers %d (shell %d, channels %d + %d)" % (
        nc2, " ".join("%s %d" % (n, (m.zone == i).sum()) for n, i in Z.items()), m.size, NL, m.lay_sh.sum(), m.nL, m.nR))
    names = {1: "shell", 2: "tubes", 3: "wall"}
    rlist = [1, 2, 3] if spec.single_phase() else [2, 3]
    summary = {}
    for r in rlist:
        ids = -np.ones((NL, nc2), np.int64)
        kk, cc = np.where(reg == r)
        ids[kk, cc] = np.arange(len(kk))
        I, J = [], []
        both = (reg[:-1] == r) & (reg[1:] == r)
        I.append(ids[:-1][both]); J.append(ids[1:][both])
        ok = er >= 0
        for k in range(NL):
            l, q = ids[k, el[ok]], ids[k, er[ok]]
            s_ = (l >= 0) & (q >= 0)
            I.append(l[s_]); J.append(q[s_])
        I, J = np.concatenate(I), np.concatenate(J)
        nco, lab = connected_components(coo_matrix((np.ones(len(I)), (I, J)), shape=(len(kk), len(kk))), directed=False)
        if r != 3 and nco > 1:
            bad = lab != np.bincount(lab).argmax()
            print("  %s: %d isolated pocket(s) dropped, %d cells" % (names[r], nco - 1, bad.sum()))
            reg[kk[bad], cc[bad]] = 0
            kk, cc = np.where(reg == r)
            ids[:] = -1
            ids[kk, cc] = np.arange(len(kk))
        io, inn, ind, bnd = [], [], [], {}

        def add(patch, o, nodes, key):
            bnd.setdefault(patch, []).append((o, nodes, key))

        def lat(k, e):
            return np.stack([k * NN + ea[e], k * NN + eb[e], (k + 1) * NN + eb[e], (k + 1) * NN + ea[e]], 1)

        # ---- faces normal to X
        none = -np.ones(nc2, np.int64)
        for k in range(NP):
            lo, hi = (ids[k - 1] if k > 0 else none), (ids[k] if k < NL else none)
            b = np.where((lo >= 0) & (hi >= 0))[0]
            io.append(lo[b]); inn.append(hi[b]); ind.append(np.where(CN[b] >= 0, CN[b] + k * NN, -1))
            for sel, o, flip in ((np.where((lo >= 0) & (hi < 0))[0], lo, False), (np.where((lo < 0) & (hi >= 0))[0], hi, True)):
                if not len(sel):
                    continue
                nd = np.where(CN[sel] >= 0, CN[sel] + k * NN, -1)
                if flip:
                    q = nd.copy()
                    f4 = n4[sel] == 4
                    q[f4] = nd[f4][:, ::-1]
                    q[~f4, :3] = nd[~f4][:, 2::-1]
                    nd = q
                nm = np.full(len(sel), "x", dtype=object)
                if r == 1:
                    ts = abs(X[k][0] - m.X[1]) < 1e-6 or abs(X[k][0] - m.X[2]) < 1e-6
                    nm[:] = "tubesheets" if ts else "baffles"
                    nm[m.zone[sel] == Z["ring"]] = "jointWall"
                elif r == 2:
                    nm[:] = "heads" if k in (0, NP - 1) else "tubesheetFaces"
                    if k in (0, NP - 1):
                        for q_, nz in g.nozzles.items():
                            if q_ in (spec.streams.tubes.inlet, spec.streams.tubes.outlet) and nz.on == ("left" if k == 0 else "right") and nz.dir[1] == "x":
                                nm[np.hypot(m.cen[sel, 0] - (nz.get("off_y") or 0), m.cen[sel, 1] - (nz.get("off_z") or 0)) < nz.id / 2] = q_
                else:
                    nm[:] = "ends"
                for u in np.unique(nm.astype(str)):
                    s_ = nm == u
                    add(u, o[sel][s_], nd[s_], sel[s_] + k * nc2)
        # ---- faces around the section edges
        for k in range(NL):
            l, q = ids[k, el], np.where(er >= 0, ids[k, np.maximum(er, 0)], -1)
            pk = part["L"] if (r == 2 and m.lay_l[k]) else part["R"] if (r == 2 and m.lay_r[k]) else np.zeros(len(el), bool)
            b = np.where((l >= 0) & (q >= 0) & ~pk)[0]
            nd = lat(k, b)
            sw = l[b] > q[b]
            nd[sw] = nd[sw][:, ::-1]
            io.append(np.where(sw, q[b], l[b])); inn.append(np.where(sw, l[b], q[b])); ind.append(nd)
            pb = np.where((l >= 0) & (q >= 0) & pk)[0]
            if len(pb):
                add("partitions", l[pb], lat(k, pb), pb + k * len(el))
                add("partitions", q[pb], lat(k, pb)[:, ::-1], pb + k * len(el))
            for sel, o, flip in ((np.where((l >= 0) & (q < 0))[0], l, False), (np.where((l < 0) & (q >= 0))[0], q, True)):
                if not len(sel):
                    continue
                nd = lat(k, sel)
                if flip:
                    nd = nd[:, ::-1]
                oth, me = (el[sel], er[sel]) if flip else (er[sel], el[sel])
                zo = np.where(oth >= 0, m.zone[np.maximum(oth, 0)], -1)
                ro = np.where(oth >= 0, reg[k, np.maximum(oth, 0)], 0)
                y, z = emid[sel].T
                xc = 0.5 * (X[k][ea[sel]] + X[k + 1][ea[sel]])
                nm = np.full(len(sel), "x", dtype=object)
                if r == 1:
                    nm[:] = "shellWall"
                    nm[zo == Z["wall"]] = "tubeOuter"
                    nm[zo == Z["rod"]] = "rods"
                    nm[m.zone[me] == Z["ring"]] = "jointWall"
                    if k in m.baf_layer.values():
                        nm[np.isin(zo, [Z["inter"], Z["rod"]])] = "baffles"
                    where, side = "shell", ("shellWall",)
                    use = (spec.streams.shell.inlet, spec.streams.shell.outlet)
                elif r == 2:
                    nm[:] = "tubeInner" if m.lay_sh[k] else ("tubesheetBores" if m.mid[k] else "channelWall")
                    where, side = ("left" if m.lay_l[k] else "right" if m.lay_r[k] else ""), ("channelWall",)
                    use = (spec.streams.tubes.inlet, spec.streams.tubes.outlet)
                else:
                    nm[:] = "baffleContact"
                    nm[ro == 2] = "tubeInner"
                    nm[ro == 1] = "tubeOuter"
                    if not spec.single_phase():
                        nm[ro != 2] = "tubeOuter"
                    where, use = "", ()
                for q_ in use:
                    nz = g.nozzles[q_]
                    if nz.on != where or nz.dir[1] == "x":
                        continue
                    d_, a_, off = (z, y, nz.get("off") or 0) if nz.dir[1] == "z" else (y, z, nz.get("off") or 0)
                    hit = np.isin(nm.astype(str), side) & ((d_ > 0) == (nz.dir[0] == "+")) & (np.hypot(xc - nz.x, a_ - off) < nz.id / 2)
                    nm[hit] = q_
                for u in np.unique(nm.astype(str)):
                    s_ = nm == u
                    add(u, o[sel][s_], nd[s_], sel[s_] + k * len(el))
        io, inn, nd = np.concatenate(io), np.concatenate(inn), np.concatenate(ind)
        od = np.lexsort((inn, io))
        io, inn, nd = io[od], inn[od], nd[od]
        st = spec.streams
        head = {1: ([st.shell.get("inlet"), st.shell.get("outlet"), "tubeOuter"] if r == 1 else []), 2: [st.tubes.inlet, st.tubes.outlet, "tubeInner"], 3: ["tubeInner", "tubeOuter"]}[r]
        for q_ in head:
            if q_ not in bnd:
                raise SystemExit("region %s has no faces on patch %s: check the nozzle position / bore" % (names[r], q_))
        order = head + sorted(set(bnd) - set(head))
        allo, alln, start, patches = [io], [nd], len(io), []
        for pn in order:
            o, q, key = (np.concatenate([b_[i] for b_ in bnd[pn]]) for i in range(3))
            s_ = np.argsort(key, kind="stable")
            allo.append(o[s_]); alln.append(q[s_])
            patches.append((pn, len(o), start))
            meta["%s_patch_%s" % (names[r], pn)] = key[s_]
            start += len(o)
        O, N = np.concatenate(allo), np.concatenate(alln)
        used = np.unique(N[N >= 0])
        rm = -np.ones(NP * NN, np.int64)
        rm[used] = np.arange(len(used))
        P3 = np.column_stack([X.reshape(-1)[used], pts[used % NN]]) / 1000.0
        Nr = np.where(N >= 0, rm[np.maximum(N, 0)], -1)
        pm = os.path.join(case, "constant", names[r], "polyMesh")
        os.makedirs(pm, exist_ok=True)
        wlist(os.path.join(pm, "points"), "vectorField", "points", ["(%.9g %.9g %.9g)" % tuple(p) for p in P3])
        wlist(os.path.join(pm, "faces"), "faceList", "faces", ["3(%d %d %d)" % tuple(q[:3]) if q[3] < 0 else "4(%d %d %d %d)" % tuple(q) for q in Nr.tolist()])
        wlist(os.path.join(pm, "owner"), "labelList", "owner", [str(x) for x in O.tolist()])
        wlist(os.path.join(pm, "neighbour"), "labelList", "neighbour", [str(x) for x in inn.tolist()])
        nbr = {(2, "tubeInner"): "wall", (3, "tubeInner"): "tubes"}
        if spec.single_phase():
            nbr.update({(1, "tubeOuter"): "wall", (3, "tubeOuter"): "shell"})
        rows, line = [], []
        for pn, n, s0 in patches:
            q = Nr[s0:s0 + n]
            a_, b_, c_ = P3[q[:, 0]], P3[q[:, 1]], P3[q[:, 2]]
            S = 0.5 * np.cross(b_ - a_, c_ - a_)
            f4 = q[:, 3] >= 0
            S[f4] += 0.5 * np.cross(c_ - a_, P3[np.maximum(q[:, 3], 0)] - a_)[f4]
            meta["S_%s_%s" % (names[r], pn)] = S.sum(0)
            line.append("%s %d (%.4f m2)" % (pn, n, np.linalg.norm(S, axis=1).sum()))
            isp = pn in g.nozzles
            if (r, pn) in nbr:
                rows.append("    %s\n    {\n        type mappedWall;\n        nFaces %d;\n        startFace %d;\n        neighbourRegion %s;\n        neighbourPatch %s;\n"
                            "        inGroups (wall);\n    }" % (pn, n, s0, nbr[r, pn], pn))
            else:
                rows.append("    %s\n    {\n        type %s;\n        nFaces %d;\n        startFace %d;\n    }" % (pn, "patch" if isp else "wall", n, s0))
        wlist(os.path.join(pm, "boundary"), "polyBoundaryMesh", "boundary", rows)
        meta[names[r] + "_k"], meta[names[r] + "_c"] = kk.astype(np.int16), cc.astype(np.int32)
        nx = np.where(CN[cc] >= 0, CN[cc], CN[cc][:, :1])
        dxm = np.abs(X[kk + 1][np.arange(len(kk))[:, None], nx] - X[kk][np.arange(len(kk))[:, None], nx]).mean(1) if len(kk) < 4e5 else \
            np.concatenate([np.abs(X[k + 1][nx[kk == k]] - X[k][nx[kk == k]]).mean(1) for k in np.unique(kk)])
        vol = float((A2[cc] * dxm * 1e-3).sum())
        summary[names[r]] = dict(cells=len(kk), volume_m3=vol, patches={pn: n for pn, n, _ in patches})
        print("%s: cells %d volume %.5f m3 | %s" % (names[r], len(kk), vol, "  ".join(line)))
    meta["reg"] = reg
    np.savez_compressed(os.path.join(case, "mesh_meta.npz"), **meta)
    print("mesh %.0f s, %.2f M cells" % (time.time() - t0, sum(q["cells"] for q in summary.values()) / 1e6))
    return summary
