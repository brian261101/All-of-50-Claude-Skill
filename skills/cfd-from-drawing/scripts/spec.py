"""Project spec: one JSON file holds the geometry read from the drawing, the principle and the streams.

Every number that came from somewhere is a leaf  [value, TAG, "reference"]  with TAG in TAGS; lists of tube
positions, baffles ... are one leaf (the list is the value).  Spec(path) strips the tags into plain values and
keeps the register.  check(spec) returns (level, text) rows; FAIL rows close gate 2 or 3.
Units: mm, kg/s, deg C, SI properties.  Axes: X along the equipment, X = 0 on the channel face of the LEFT tubesheet,
Z up, -Y = front; equipment axis at Y = Z = 0.  No numpy here: FreeCAD imports this file too.
"""
import json
import math
import os

TAGS = ("EXACT_DRAWING", "INFERRED", "USER", "ASSUMPTION", "TBD", "CONFLICT")


def is_leaf(x):
    return isinstance(x, list) and len(x) in (2, 3) and isinstance(x[1], str) and x[1] in TAGS


class D(dict):
    """dict with attribute access"""
    __getattr__ = dict.get


class Spec:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.root = os.path.dirname(self.path)
        self.raw = json.load(open(path, encoding="utf-8"))
        self.register = []
        self.d = self._strip(self.raw, "")
        self.geo, self.streams = self.d.get("geometry", D()), self.d.get("streams", D())
        self.type = self.d.get("type", "shell_tube")
        self.mesh, self.run = self.d.get("mesh", D()), self.d.get("run", D())
        for k, v in (("nc", 16), ("size", None), ("ns", 160), ("dx", 30.0)):
            self.mesh.setdefault(k, v)
        for k, v in (("np", 8), ("iter_a", 260), ("iter_b", 40)):
            self.run.setdefault(k, v)

    def _strip(self, x, key):
        if is_leaf(x):
            self.register.append((key, x[0], x[1], x[2] if len(x) > 2 else ""))
            return self._plain(x[0])
        if isinstance(x, dict):
            return D((k, self._strip(v, key + "." + k if key else k)) for k, v in x.items() if not k.startswith("_"))
        if isinstance(x, list):
            return [self._strip(v, "%s[%d]" % (key, i)) for i, v in enumerate(x)]
        return x

    def _plain(self, x):
        if isinstance(x, dict):
            return D((k, self._plain(v)) for k, v in x.items())
        return [self._plain(v) for v in x] if isinstance(x, list) else x

    def p(self, *a):
        q = os.path.join(self.root, *a)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        return q

    # ---- shell and tube helpers -------------------------------------------------------------------------
    def tubes(self):
        """[(y, z, pass)] mm; positions moved inward when the drawn tube would touch the shell (returned count)"""
        g = self.geo
        ly = g.layout
        pos = [tuple(p) for p in ly.positions] if ly.get("positions") else pattern(ly, g)
        lim = g.shell.id / 2 - g.tube.od / 2 * 1.015 - 1.5
        out, moved = [], 0
        for y, z, p in pos:
            r = math.hypot(y, z)
            if r > lim:
                y, z, moved = y * lim / r, z * lim / r, moved + 1
            out.append((y, z, int(p)))
        self.moved = moved
        return out

    def xs(self):
        """X planes: left tubesheet faces, shell ends, right tubesheet outer face"""
        t, L = self.geo.tubesheet.t, self.geo.shell.length
        return 0.0, t, t + L, 2 * t + L

    def channel(self, side):
        """D(id, length, head_depth) of the L / R channel; length = tubesheet face to head tangent line or cover"""
        c = self.geo["channel_" + side.lower()]
        return D(id=max(c.id, self.geo.shell.id), length=c.length, head_depth=c.get("head_depth") or 0.0, real_id=c.id)

    def joint_profile(self):
        """[(x, r)] of the inner joint surface in global X, or None"""
        j = self.geo.get("joint")
        if not j:
            return None
        if j.get("profile"):
            return [(j.x0 + x, r) for x, r in j.profile]
        e, r0 = j, self.geo.shell.id / 2
        rk = r0 + e.t + e.Rk
        Ri, rc, Rc = e.Rk + e.t, e.od / 2 - e.Rc, e.Rc - e.t
        q = [(0, r0), (e.lip, r0)] + [(e.lip + Ri * math.sin(a), rk - Ri * math.cos(a)) for a in [i * math.pi / 24 for i in range(1, 13)]]
        q += [(e.half - Rc * math.cos(a), rc + Rc * math.sin(a)) for a in [i * math.pi / 24 for i in range(13)]]
        q += [(2 * e.half - x, r) for x, r in q[-2::-1]]
        return [(j.x0 + x, r) for x, r in q]

    def joint_outer(self):
        j = self.geo.get("joint")
        if not j:
            return None
        if j.get("profile"):
            return [(x, r + j.t) for x, r in self.joint_profile()]
        e, r0 = j, self.geo.shell.id / 2 + j.t
        rk = r0 + e.Rk
        rc, Rc = e.od / 2 - e.Rc, e.Rc
        q = [(0, r0), (e.lip, r0)] + [(e.lip + e.Rk * math.sin(a), rk - e.Rk * math.cos(a)) for a in [i * math.pi / 24 for i in range(1, 13)]]
        q += [(e.half - Rc * math.cos(a), rc + Rc * math.sin(a)) for a in [i * math.pi / 24 for i in range(13)]]
        q += [(2 * e.half - x, r) for x, r in q[-2::-1]]
        return [(j.x0 + x, r) for x, r in q]

    def npass(self):
        return max(p for _, _, p in self.tubes())

    def single_phase(self):
        return (self.streams.shell.get("model") or "single_phase") == "single_phase"


def pattern(ly, g):
    """tube positions from {pattern, pitch, otl, lanes: [{axis, at, w}], zones: [{pass, y: [a, b], z: [a, b]}]}"""
    p, R = ly.pitch, ly.otl / 2 - g.tube.od / 2
    a, b, stag = {"tri30": (p, p * math.sqrt(3) / 2, p / 2), "tri60": (p * math.sqrt(3) / 2, p, p / 2),
                  "sq": (p, p, 0.0), "sq45": (p * math.sqrt(2), p / math.sqrt(2), p / math.sqrt(2))}[ly.pattern]
    out = []
    n = int(2 * R / min(a, b)) + 3
    for j in range(-n, n + 1):
        for i in range(-n, n + 1):
            z, y = j * b, i * a + (stag if j % 2 else 0.0)
            if ly.pattern == "tri60":
                y, z = j * a, i * b + (stag if j % 2 else 0.0)
            if math.hypot(y, z) > R + 1e-6:
                continue
            if any(abs((y if l.axis == "y" else z) - l.at) < l.w / 2 + g.tube.od / 2 for l in ly.get("lanes") or []):
                continue
            for q in ly.zones:
                if q.y[0] <= y <= q.y[1] and q.z[0] <= z <= q.z[1]:
                    out.append((y, z, q["pass"]))
                    break
    return out


def check(s):
    """validation rows [(FAIL | WARN | OK, text)] - geometry (gate 2) and physics (gate 3)"""
    rows = []
    F, W, K = (lambda t: rows.append(("FAIL", t))), (lambda t: rows.append(("WARN", t))), (lambda t: rows.append(("OK", t)))
    cnt = {t: sum(r[2] == t for r in s.register) for t in TAGS}
    K("register: " + ", ".join("%s %d" % kv for kv in cnt.items() if kv[1]))
    for k, v, t, r in s.register:
        if t == "TBD" or v is None:
            F("TBD value: %s (%s)" % (k, r))
        if t == "CONFLICT":
            W("drawing conflict: %s = %s (%s)" % (k, str(v)[:40], r))
    if s.type != "shell_tube":
        return rows + check_cad(s)
    g = s.geo
    for path in ("shell.id", "shell.od", "shell.length", "tubesheet.t", "tube.od", "tube.t", "layout", "channel_l", "channel_r", "nozzles", "baffles"):
        x = g
        for q in path.split("."):
            x = x.get(q) if isinstance(x, dict) else None
        if x is None:
            F("geometry.%s is missing" % path)
    if any(r[0] == "FAIL" and "missing" in r[1] for r in rows):
        return rows
    tb = s.tubes()
    do = g.tube.od
    if s.moved:
        W("%d tube(s) touch or cross the shell bore as drawn: moved inward for the mesh" % s.moved)
    near = min((math.dist(a[:2], b[:2]) for i, a in enumerate(tb) for b in tb[i + 1:]), default=1e9)
    (F if near < do * 1.05 else K)("tubes %d, smallest centre distance %.2f mm (OD %.2f)" % (len(tb), near, do))
    n = s.npass()
    per = [sum(p == k for _, _, p in tb) for k in range(1, n + 1)]
    K("passes %d: tubes per pass %s" % (n, per))
    if 0 in per:
        F("a pass has no tubes")
    X = s.xs()
    for i, b in enumerate(g.baffles):
        if not X[1] < b.x < X[2] - b.t:
            F("baffle %d at X %.0f is outside the shell" % (i + 1, b.x))
    rods = g.get("rods") or []
    for y, z, d_, x0, x1 in rods:
        c = min(math.hypot(y - a, z - b) for a, b, _ in tb)
        if c < (do + d_) / 2 + 0.8:
            F("rod at (%.1f, %.1f) overlaps a tube (gap %.2f mm)" % (y, z, c - (do + d_) / 2))
    for side, ax, at, a, b in g.get("partitions") or []:
        hit = [t for t in tb if abs((t[0] if ax == "y" else t[1]) - at) < do / 2 + 0.5
               and a - do / 2 < (t[1] if ax == "y" else t[0]) < b + do / 2]
        if hit:
            F("partition %s %s = %.1f cuts %d tube(s): wrong lane or wrong layout" % (side, ax, at, len(hit)))
    for nm, nz in g.nozzles.items():
        if nz.on not in ("shell", "left", "right") or nz.dir not in ("+y", "-y", "+z", "-z", "+x", "-x"):
            F("nozzle %s: on / dir" % nm)
        if nz.on == "shell":
            for i, b in enumerate(g.baffles):
                if abs(nz.x - b.x) < nz.id / 2 and any(nm in (s.streams.shell.get("inlet"), s.streams.shell.get("outlet")) for _ in (0,)):
                    W("nozzle %s overlaps baffle %d" % (nm, i + 1))
    for side in "LR":
        c = s.channel(side)
        if c.real_id < g.shell.id - 1:
            W("channel %s ID %.1f is smaller than the shell ID: meshed at the shell ID" % (side, c.real_id))
    jp = s.joint_profile()
    if jp:
        for i, b in enumerate(g.baffles):
            if jp[0][0] < b.x < jp[-1][0]:
                W("baffle %d lies inside the expansion joint: ask whether the joint has a liner (bypass path)" % (i + 1))
    # ---- physics
    st = s.streams
    for side in ("shell", "tubes"):
        q = st.get(side)
        if not q:
            F("streams.%s is missing" % side)
            continue
        need = ("inlet", "outlet", "rho", "cp", "mu", "k", "Tin", "m") if side == "tubes" or s.single_phase() else ("T", "h")
        for k in need:
            if q.get(k) is None:
                F("streams.%s.%s is missing" % (side, k))
        for k in ("inlet", "outlet"):
            if q.get(k) and q.get(k) not in g.nozzles:
                F("streams.%s.%s = %s is not a nozzle" % (side, k, q.get(k)))
    if not (s.d.get("principle") or {}).get("arrangement"):
        F("principle.arrangement is missing (which diagram, which inlet / outlet ends)")
    return rows


def check_cad(s):
    rows = []
    for r, q in (s.d.get("regions") or {}).items():
        if not os.path.exists(os.path.join(s.root, q.get("step", ""))):
            rows.append(("FAIL", "region %s: STEP file %s not found" % (r, q.get("step"))))
        need = ("rho", "cp", "mu", "k") if q.get("kind") == "fluid" else ("rho", "cp", "k")
        for k in need:
            if q.get(k) is None:
                rows.append(("FAIL", "region %s: %s is missing" % (r, k)))
    if not s.d.get("regions"):
        rows.append(("FAIL", "regions is missing"))
    if s.d.get("buoyancy"):
        rows.append(("WARN", "buoyancy: density is constant in this version, gravity does not move the fluid (no natural convection)"))
    for p in s.d.get("patches") or []:
        if p.region not in s.d.regions:
            rows.append(("FAIL", "patch %s: region %s" % (p.name, p.region)))
    if not (s.d.get("principle") or {}).get("arrangement"):
        rows.append(("FAIL", "principle.arrangement is missing"))
    return rows


def write_register(s, path):
    rows = ["# Source register - %s" % s.d.get("name", ""), "", "PRELIMINARY - not for fabrication. Units mm, kg/s, deg C, SI.", "",
            "| key | value | class | source |", "|---|---|---|---|"]
    for k, v, t, r in s.register:
        rows.append("| %s | %s | %s | %s |" % (k, str(v)[:70].replace("|", "/"), t, r))
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(rows) + "\n")
