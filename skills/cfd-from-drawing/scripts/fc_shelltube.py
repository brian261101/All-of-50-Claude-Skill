"""FreeCAD builder of a shell-and-tube exchanger from spec.json: 3D body + fluid domains (mm).

FreeCAD MCP:  exec(compile(open(r"...fc_shelltube.py", encoding="utf-8").read(), "fc", "exec"), {"__name__": "__main__", "CFD_SPEC": r"...spec.json"})
headless:     set CFD_SPEC=...spec.json  and run freecadcmd fc_shelltube.py
Writes model/<name>_3D.FCStd, <name>_3D.step, model/stl/*.stl (pictures) and model/model_check.json (volumes, validity, interferences).
CFD-grade body: shell, joint, tubesheets, tubes, baffles, rods, channels, heads, partitions, nozzles with flange discs, saddles.
Bolting, gaskets, welds and repads are left out; a fabrication-detail model needs its own script.
"""
import json
import math
import os
import sys

import FreeCAD as App
import Mesh
import MeshPart
import Part

SPEC = globals().get("CFD_SPEC") or os.environ["CFD_SPEC"]
HERE = os.path.dirname(os.path.abspath(globals().get("__file__") or "."))
# the copy this file belongs to wins; a FreeCAD window that ran another copy of the skill before still has that one in sys.path
HERE = next(q for q in (HERE, os.path.expanduser(r"~\.claude\skills\cfd-from-drawing\scripts")) if os.path.exists(os.path.join(q, "spec.py")))
sys.path[:] = [HERE] + [q for q in sys.path if not os.path.exists(os.path.join(q, "fc_shelltube.py"))]
import importlib  # noqa: E402

import spec as spec_mod  # noqa: E402

importlib.reload(spec_mod)
V = App.Vector
DIR = {"+x": V(1, 0, 0), "-x": V(-1, 0, 0), "+y": V(0, 1, 0), "-y": V(0, -1, 0), "+z": V(0, 0, 1), "-z": V(0, 0, -1)}
COL = dict(shell=(.62, .66, .70), joint=(.62, .66, .70), heads=(.70, .72, .76), nozzles=(.55, .58, .62), tubesheets=(.50, .50, .54),
           baffles=(.36, .38, .42), saddles=(.45, .50, .58), rods=(.5, .5, .5), partitions=(.80, .70, .45), tubes=(.72, .45, .20),
           hot=(.95, .55, .30), cold=(.35, .60, .95))


def cx(r, x0, x1, y=0, z=0):
    return Part.makeCylinder(r, x1 - x0, V(x0, y, z), V(1, 0, 0))


def revolve(pts):
    return Part.Face(Part.makePolygon([V(x, 0, r) for x, r in pts] + [V(pts[0][0], 0, pts[0][1])])).revolve(V(0, 0, 0), V(1, 0, 0), 360)


class B:
    def __init__(self):
        self.s = s = spec_mod.Spec(SPEC)
        self.g = s.geo
        self.X = s.xs()
        self.out = os.path.join(s.root, "model")
        os.makedirs(os.path.join(self.out, "stl"), exist_ok=True)
        self.parts = []                                     # (label, group, shape)

    def add(self, label, group, shape):
        self.parts.append((label, group, shape))

    def nozzle_hole(self, nz, r):
        """cylinder of radius r from the axis outwards"""
        d = DIR[nz.dir]
        if nz.dir[1] == "x":
            return None
        off = nz.get("off") or 0
        base = V(nz.x, off, 0) if nz.dir[1] == "z" else V(nz.x, 0, off)
        return Part.makeCylinder(r, (nz.get("face") or self.g.shell.od) + 1, base, d)

    def shell(self):
        g, (xa, x0, x1, xr) = self.g, self.X
        ro, ri = g.shell.od / 2, g.shell.id / 2
        jp = self.s.joint_profile()
        segs = [(x0, jp[0][0]), (jp[-1][0], x1)] if jp else [(x0, x1)]
        holes = [self.nozzle_hole(n, (n.get("od") or n.id * 1.15) / 2) for n in g.nozzles.values() if n.on == "shell"]
        for i, (a, b) in enumerate(segs):
            c = cx(ro, a, b).cut(cx(ri, a - 1, b + 1))
            for h in holes:
                c = c.cut(h)
            self.add("Shell course %d" % (i + 1), "shell", c)
        if jp:
            self.add("Expansion joint", "joint", revolve(self.s.joint_outer() + jp[::-1]))

    def bundle(self):
        g, (xa, x0, x1, xr) = self.g, self.X
        tb = self.s.tubes()
        do, di = g.tube.od, g.tube.od - 2 * g.tube.t
        holes = Part.makeCompound([cx(do / 2, xa - 1, xr + 1, y, z) for y, z, _ in tb])
        for a, b, n in ((xa, x0, "Left"), (x1, xr, "Right")):
            self.add(n + " tubesheet", "tubesheets", cx(g.tubesheet.od / 2, a, b).cut(holes))
        base = cx(do / 2, xa, xr).cut(cx(di / 2, xa - 1, xr + 1))
        tt = []
        for y, z, _ in tb:
            t = base.copy()
            t.translate(V(0, y, z))
            tt.append(t)
        self.add("Tubes (%d)" % len(tb), "tubes", Part.makeCompound(tt))
        rods = self.g.get("rods") or []
        if rods:
            self.add("Rods (%d)" % len(rods), "rods", Part.makeCompound([cx(d / 2, a, b, y, z) for y, z, d, a, b in rods]))
        for i, b in enumerate(g.baffles):
            p = self.plate(b)
            cut = [cx(do / 2 + 0.2, b.x - 1, b.x + b.t + 1, y, z) for y, z, _ in tb] + [cx(d / 2 + 0.1, b.x - 1, b.x + b.t + 1, y, z) for y, z, d, _, _ in rods]
            self.add("Baffle %d" % (i + 1), "baffles", p.cut(Part.makeCompound(cut)))

    def plate(self, b):
        ri = self.g.shell.id / 2
        if b.get("axis") in ("y", "z"):
            w = 4 * ri
            box = Part.makeBox(b.t, b["to"] - b["from"], w, V(b.x, b["from"], -w / 2)) if b.axis == "y" else Part.makeBox(b.t, w, b["to"] - b["from"], V(b.x, -w / 2, b["from"]))
            return cx(ri, b.x, b.x + b.t).common(box)
        p = cx(min(b.get("rmax") or ri, ri), b.x, b.x + b.t)
        return p.cut(cx(b.rmin, b.x - 1, b.x + b.t + 1)) if b.get("rmin") else p

    def channel_solid(self, side, r):
        xa, _, _, xr = self.X
        c = self.s.channel(side)
        x, s = (xa, -1) if side == "L" else (xr, 1)
        pts = [(x, 0), (x, r), (x + s * c.length, r)]
        if c.head_depth > 0:
            pts += [(x + s * (c.length + c.head_depth * math.sin(a) + 0), r * math.cos(a)) for a in [i * math.pi / 48 for i in range(1, 25)]]
        else:
            pts += [(x + s * c.length, 0)]
        return revolve(pts)

    def channels(self):
        xa, _, _, xr = self.X
        for side, name in (("L", "Left"), ("R", "Right")):
            c = self.g["channel_" + side.lower()]
            t = c.get("t") or 6.0
            ri = self.s.channel(side).id / 2
            inner = self.channel_solid(side, ri)
            x, s = (xa, -1) if side == "L" else (xr, 1)
            pts = [(x, 0), (x, ri + t), (x + s * c.length, ri + t)]
            hd = c.get("head_depth") or 0
            if hd > 0:
                pts += [(x + s * (c.length + (hd + t) * math.sin(a)), (ri + t) * math.cos(a)) for a in [i * math.pi / 48 for i in range(1, 25)]]
            else:
                pts += [(x + s * (c.length + max(t, 12.0)), ri + t), (x + s * (c.length + max(t, 12.0)), 0)]
            body = revolve(pts).cut(inner)
            fl = cx(self.g.tubesheet.od / 2, min(x, x + s * 35), max(x, x + s * 35)).cut(cx(ri, -1e4, 1e4))
            body = body.fuse(fl)
            for n in self.g.nozzles.values():
                if n.on == name.lower() and n.dir[1] != "x":
                    body = body.cut(self.nozzle_hole(n, (n.get("od") or n.id * 1.15) / 2))
            self.add(name + " channel and head", "heads", body)
            for q in self.g.get("partitions") or []:
                sd, ax, at, a, b = q
                if sd != side:
                    continue
                w = 3 * ri
                a, b = max(a, -w), min(b, w)
                x0 = x - w if s < 0 else x
                box = Part.makeBox(w, 6.0, b - a, V(x0, at - 3, a)) if ax == "y" else Part.makeBox(w, b - a, 6.0, V(x0, a, at - 3))
                self.add("Partition %s %s=%.0f" % (side, ax, at), "partitions", inner.common(box))

    def nozzles(self):
        g = self.g
        for k, n in g.nozzles.items():
            od = n.get("od") or n.id * 1.15
            if n.dir[1] == "x":
                continue
            c = {"shell": g.shell.od / 2, "left": (g.channel_l.id / 2 + (g.channel_l.get("t") or 6)), "right": (g.channel_r.id / 2 + (g.channel_r.get("t") or 6))}[n.on]
            face = n.get("face") or c + 1.2 * od + 60
            off = n.get("off") or 0
            d = DIR[n.dir]
            base = V(n.x, off, 0) if n.dir[1] == "z" else V(n.x, 0, off)
            neck = Part.makeCylinder(od / 2, face, base, d).cut(cx(c - 1, -1e4, 1e4))
            fo, ft = n.get("flange_od") or 1.9 * od, n.get("flange_t") or 0.25 * od
            f = Part.makeCylinder(fo / 2, ft, base + d * (face - ft), d)
            s = neck.fuse(f).cut(Part.makeCylinder(n.id / 2, face + 10, base, d))
            self.add("Nozzle %s" % k, "nozzles", s)

    def saddles(self):
        q = self.g.get("saddles")
        if not q:
            return
        ro = self.g.shell.od / 2
        w, t = q.get("w") or 2 * ro, q.get("t") or 120
        for i, x in enumerate(q.x):
            p = Part.makeBox(t, w, -q.z_base, V(x - t / 2, -w / 2, q.z_base)).cut(cx(ro, -1e4, 1e4))
            self.add("Saddle %d" % (i + 1), "saddles", p)

    def domains(self):
        g, (xa, x0, x1, xr) = self.g, self.X
        tb = self.s.tubes()
        do, di = g.tube.od, g.tube.od - 2 * g.tube.t
        hot = cx(g.shell.id / 2, x0, x1)
        jp = self.s.joint_profile()
        if jp:
            hot = hot.fuse(revolve([(jp[0][0], 0)] + jp + [(jp[-1][0], 0)]))
        cut = [cx(do / 2, x0 - 1, x1 + 1, y, z) for y, z, _ in tb] + [cx(d / 2, a, b, y, z) for y, z, d, a, b in g.get("rods") or []] + [self.plate(b) for b in g.baffles]
        hot = hot.cut(cut)
        bores = Part.makeCompound([cx(di / 2, xa, xr, y, z) for y, z, _ in tb])
        ch = [self.channel_solid(q, self.s.channel(q).id / 2) for q in "LR"]
        wall = [cx(do / 2, x0, x1, y, z).cut(cx(di / 2, x0 - 1, x1 + 1, y, z)) for y, z, _ in tb[:1]][0].Volume * len(tb)
        return hot, bores, ch, wall

    def build(self):
        for f in (self.shell, self.bundle, self.channels, self.nozzles, self.saddles):
            f()
        hot, bores, ch, wall = self.domains()
        name = self.s.d.name
        dn = name + "_3D"
        for d in list(App.listDocuments().values()):
            if d.Name == dn:
                App.closeDocument(d.Name)
        doc = App.newDocument(dn)
        doc.UnitSystem = "Metric small parts & CNC (mm, mm/min)"
        gui = App.GuiUp
        gb, gd = doc.addObject("App::DocumentObjectGroup", "Body"), doc.addObject("App::DocumentObjectGroup", "Fluid_domain")

        def put(label, group, shape, parent, vis=True):
            o = doc.addObject("Part::Feature", "P")
            o.Label = label
            o.Shape = shape
            parent.addObject(o)
            if gui:
                o.ViewObject.ShapeColor = COL.get(group, (.7, .7, .7))
                o.ViewObject.DisplayMode = "Shaded"
                o.Visibility = vis
            return o

        objs = [put(l, g_, s, gb) for l, g_, s in self.parts]
        put("Hot fluid (shell side)", "hot", hot, gd, False)
        put("Cold fluid: bores", "cold", bores, gd, False)
        for l, s in zip(("left", "right"), ch):
            put("Cold fluid: %s channel" % l, "cold", s, gd, False)
        doc.recompute()
        groups = {}
        for l, g_, s in self.parts:
            groups.setdefault(g_, []).append(s)
        for g_, sh in groups.items():
            m = Mesh.Mesh()
            for s in sh:
                m.addMesh(MeshPart.meshFromShape(Shape=s, LinearDeflection=0.8, AngularDeflection=0.25))
            m.write(os.path.join(self.out, "stl", g_ + ".stl"))
        Part.export(objs, os.path.join(self.out, dn + ".step"))
        doc.saveAs(os.path.join(self.out, dn + ".FCStd"))
        # ---- checks
        bb = App.BoundBox()
        for l, g_, s in self.parts:
            bb.add(s.BoundBox)
        tubes = [s for l, g_, s in self.parts if g_ == "tubes"][0]
        t1 = tubes.Solids[0]
        inter = []
        shells = [(l, s) for l, g_, s in self.parts if g_ in ("shell", "partitions")]
        for l, s in shells:
            v = sum(s.common(t).Volume for t in tubes.Solids if s.BoundBox.intersect(t.BoundBox))
            if v > 1.0:
                inter.append("%s x tubes: %.0f mm3" % (l, v))
        rod = [s for l, g_, s in self.parts if g_ == "rods"]
        if rod:
            v = rod[0].common(tubes).Volume
            if v > 1:
                inter.append("rods x tubes: %.0f mm3" % v)
        bad = [l for l, g_, s in self.parts if not s.isValid()]
        chk = dict(name=name, parts=len(self.parts), bbox_mm=[round(x, 1) for x in (bb.XMin, bb.XMax, bb.YMin, bb.YMax, bb.ZMin, bb.ZMax)],
                   overall_length_mm=round(bb.XLength, 1), mass_steel_kg=round(sum(s.Volume for _, _, s in self.parts) * 7.85e-6, 1),
                   volumes_m3=dict(shell=hot.Volume / 1e9, tubes=(bores.Volume + ch[0].Volume + ch[1].Volume) / 1e9, wall=wall / 1e9),
                   hot_solids=len(hot.Solids), invalid_parts=bad, interferences=inter, tubes_moved_inward=self.s.moved,
                   valid=bool(hot.isValid() and len(hot.Solids) >= 1 and not bad))
        json.dump(chk, open(os.path.join(self.out, "model_check.json"), "w"), indent=1)
        print(json.dumps(chk))
        return doc


if __name__ == "__main__" or not App.GuiUp:
    B().build()
