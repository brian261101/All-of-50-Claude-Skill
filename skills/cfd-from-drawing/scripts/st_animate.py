"""Shell-and-tube: pathlines, body meshes and labels for animate.flow"""
import os

import numpy as np

import animate as A
import st_assembly
import st_pictures
import vtkio as V
from st_mesh import DIR, ZONES as Z


def traces(spec, g, out):
    """pathline files for the animation (volume + speed weighted seeds, limited length so that the density stays even)"""
    vt = os.path.join(out, "vtp")
    os.makedirs(vt, exist_ok=True)
    rng = np.random.default_rng(11)
    L = spec.xs()[3]

    def pick(region, n, mask=None, mix=0.5):
        k, c = g.M[region + "_k"].astype(int), g.M[region + "_c"].astype(int)
        w = g.A2[c] * (g.X[k + 1, 0] - g.X[k, 0])
        if mask is not None:
            w = w * mask(k, c)
        u = w * np.nan_to_num(g.SP[k, c])
        q = mix * w / w.sum() + (1 - mix) * u / u.sum()
        i = rng.choice(len(k), min(n, int((q > 0).sum())), replace=False, p=q)
        return [(g.xm[k[j]], *g.cen[c[j]]) for j in i]

    if g.single:
        um = float(np.nanmean(np.where(g.reg == 1, g.SP, np.nan)))
        V.trace(os.path.join(vt, "anim_hot.vtp"), st_pictures.ugrid(g, "shell"), pick("shell", 620, None, 0.35), um * 0.02, 0.55 * L)
    r = (spec.geo.tube.od / 2 - spec.geo.tube.t) * 0.45
    a = rng.random(len(g.tubes)) * 6.28
    xm = 0.5 * L
    sd = [(xm, y + r * np.cos(q + o), z + r * np.sin(q + o)) for o in (0,) for (y, z, _), q in zip(g.tubes, a)]
    chan = lambda k, c: ((k < g.nL) | (k >= g.NL - g.nR)).astype(float)  # noqa: E731
    sd += pick("tubes", 110, chan, 0.4)
    V.trace(os.path.join(vt, "anim_cold.vtp"), st_pictures.ugrid(g, "tubes"), sd, 1e-2, 0.75 * L)


def meshes(spec, g):
    sd = os.path.join(spec.root, "model", "stl")
    have = {f[:-4] for f in os.listdir(sd)}
    xa, x0, x1, xr = spec.xs()
    M = []

    def add(name, group, part, opacity, x=None, target=9000, vis=True, color=None):
        if name in have:
            q = A.stl_mesh(os.path.join(sd, name + ".stl"), *(x or (None, None)), target=target)
            if q:
                M.append(dict(name=name, group=group, part=part, color=list(color or V.GREY.get(name, (.65, .65, .68))), opacity=opacity, p=q[0], t=q[1], vis=vis))

    glass = (.55, .62, .72)
    add("saddles", "support", "shell", 1.0)
    add("baffles", "inner", "bundle", .45, target=22000)
    add("rods", "inner", "bundle", .35)
    add("tubesheets", "inner", "bundle", .30, target=16000)
    add("partitions", "inner", "left", .45, (-1e5, xa + 1))
    add("partitions", "inner", "right", .45, (xr - 1, 1e5))
    for n in ("shell", "joint"):
        add(n, "shell", "shell", .16, color=glass)
    add("nozzles", "shell", "shell", .18, (xa + 1e-3, xr), color=glass)
    add("nozzles", "shell", "left", .18, (-1e5, xa), color=glass)
    add("nozzles", "shell", "right", .18, (xr, 1e5), color=glass)
    add("heads", "shell", "left", .16, (-1e5, xa + 1), color=glass)
    add("heads", "shell", "right", .16, (xr - 1, 1e5), color=glass)
    p, t, T = st_assembly.tube_metal(spec, g, 8, 26)
    M.append(dict(name="tubes", group="tubes", part="bundle", color=[.7, .7, .7], opacity=1.0, p=p, t=t.astype(np.uint32), T=T, vis=False))
    return M


def labels(spec, r):
    st, geo = spec.streams, spec.geo
    q = [(st.tubes.inlet, "#1a5bb0", "%s dầu/lạnh vào %.0f °C" % (st.tubes.inlet, st.tubes.Tin)), (st.tubes.outlet, "#1a5bb0", "%s ra %.0f °C" % (st.tubes.outlet, r["Tc_out"]))]
    if r["single"]:
        q += [(st.shell.inlet, "#b92d0a", "%s nóng vào %.0f °C" % (st.shell.inlet, st.shell.Tin)), (st.shell.outlet, "#b92d0a", "%s ra %.0f °C" % (st.shell.outlet, r["Th_out"]))]
    out = []
    for k, col, txt in q:
        n = geo.nozzles[k]
        d = np.array(DIR[n.dir], float)
        if n.dir[1] == "x":
            b = np.array([-(spec.channel("L").length + spec.channel("L").head_depth) if n.on == "left" else spec.xs()[3] + spec.channel("R").length + spec.channel("R").head_depth, n.get("off_y") or 0, n.get("off_z") or 0], float)
            f = 80
        else:
            b = np.array([n.x, n.get("off") or 0, 0] if n.dir[1] == "z" else [n.x, 0, n.get("off") or 0], float)
            f = (n.get("face") or {"shell": geo.shell.od, "left": geo.channel_l.id, "right": geo.channel_r.id}[n.on] / 2 + 1.2 * (n.get("od") or n.id * 1.15) + 60) + 0.10 * geo.shell.od
        out.append(dict(text=txt.replace("dầu/lạnh ", "lạnh "), color=col, part={"shell": "shell", "left": "left", "right": "right"}[n.on], p=[float(v) for v in b + d * f]))
    return out


def main(spec, g, r, out, video=False):
    traces(spec, g, out)
    step = 0.0042 * spec.xs()[3]
    ln = lambda n: A.load_lines(os.path.join(out, "vtp", n), step, 0.04 * spec.xs()[3]) if os.path.exists(os.path.join(out, "vtp", n)) else []  # noqa: E731
    st = spec.streams
    Th = st.shell.Tin if g.single else st.shell["T"]
    f = lambda x: ("%.0f" % x)  # noqa: E731
    sub = "%s kW · ống %s → %s °C" % (f(r["Q"] / 1e3), f(st.tubes.Tin), f(r["Tc_out"])) + (" · vỏ %s → %s °C" % (f(st.shell.Tin), f(r["Th_out"])) if g.single else "") + " · sơ bộ, số liệu vận hành giả định"
    streams = ([dict(name="nóng", label="Dòng nóng (vỏ)", w=1.5, part="hot_lines", lines=ln("anim_hot.vtp"))] if g.single else []) + [dict(name="lạnh", label="Dòng lạnh (ống, %d pass)" % spec.npass(), w=.85, a=.75, part="cold_lines", lines=ln("anim_cold.vtp"))]
    meta = dict(name=spec.d.name, title=spec.d.get("title") or spec.d.name, subtitle=sub, T=[min(Th, st.tubes.Tin), max(Th, st.tubes.Tin)], parts={a: o for a, _, o in st_assembly.parts(spec)}, labels=labels(spec, r),
                groups=[["shell", "Vỏ, buồng đầu, nozzle"], ["inner", "Baffle, vỉ ống, vách chia pass"], ["tubes", "Ống (màu nhiệt độ thành)"], ["support", "Chân đỡ"]])
    A.flow(out, meta, meshes(spec, g), streams, video)
