"""Shell-and-tube: OpenFOAM case (fields, properties, numerics) on the mesh of st_mesh.py, and hand calculation."""
import math
import os

import numpy as np

import foam
from st_mesh import DIR

K0 = 273.15
SHELL_WALLS = ("baffles", "jointWall", "rods", "shellWall", "tubesheets")
TUBE_WALLS = ("channelWall", "heads", "partitions", "tubesheetBores", "tubesheetFaces")


def temperatures(spec):
    """supply temperatures of both sides (deg C)"""
    st = spec.streams
    return [st.tubes.Tin, st.shell.Tin if spec.single_phase() else st.shell["T"]]


def write(spec, case):
    m = np.load(os.path.join(case, "mesh_meta.npz"))
    st, g = spec.streams, spec.geo
    single = spec.single_phase()
    regs = [("tubes", st.tubes, "tubeInner")] + ([("shell", st.shell, "tubeOuter")] if single else [])
    Tref = {"tubes": st.tubes.Tin, "shell": st.shell.Tin if single else st.shell.T}
    dT = Tref["shell"] - Tref["tubes"]
    for r, q, cpl in regs:
        inl, out = q.inlet, q.outlet
        nz = g.nozzles[inl]
        S = m["S_%s_%s" % (r, inl)]
        dv = -np.array(DIR[nz.dir], float)                       # flow goes against the outward nozzle direction
        U = q.m / q.rho / -(S @ dv)
        D = nz.id / 1e3
        TI = q.get("TI") or 0.05
        k = 1.5 * (TI * abs(U)) ** 2
        om = math.sqrt(k) / (0.09 ** 0.25 * 0.07 * D)
        T, T0 = q.Tin + K0, q.Tin + K0 + (-1 if r == "shell" else 1) * dT / 6
        z = os.path.join(case, "0", r, "")
        walls = [p.split("_patch_")[1] for p in m.files if p.startswith(r + "_patch_")]
        walls = [p for p in walls if p not in (inl, out, cpl)]

        def bc(i, o, w, cp=None):
            b = {inl: i, out: o}
            b.update({x: w for x in walls})
            b[cpl] = cp or w
            return b

        I = "value $internalField"
        foam.put(z + "U", "volVectorField", "U", foam.field("0 1 -1 0 0 0 0", "(0 0 0)", bc(
            ["type fixedValue", "value uniform (%.6g %.6g %.6g)" % tuple(U * dv)], ["type pressureInletOutletVelocity", "value uniform (0 0 0)"], ["type noSlip"])))
        foam.put(z + "p", "volScalarField", "p", foam.field("1 -1 -2 0 0 0 0", "1e5", bc(*[["type calculated", I]] * 3)))
        foam.put(z + "p_rgh", "volScalarField", "p_rgh", foam.field("1 -1 -2 0 0 0 0", "1e5", bc(
            ["type fixedFluxPressure", I], ["type fixedValue", I], ["type fixedFluxPressure", I])))
        foam.put(z + "T", "volScalarField", "T", foam.field("0 0 0 1 0 0 0", "%.6g" % T0, bc(
            ["type fixedValue", "value uniform %.6g" % T], ["type inletOutlet", "inletValue uniform %.6g" % T, I], ["type zeroGradient"],
            ["type coupledTemperature", "Tnbr T", I])))
        for nm, v, wf in (("k", k, "kqRWallFunction"), ("omega", om, "omegaWallFunction")):
            foam.put(z + nm, "volScalarField", nm, foam.field("0 2 -2 0 0 0 0" if nm == "k" else "0 0 -1 0 0 0 0", "%.4g" % v, bc(
                ["type fixedValue", "value uniform %.4g" % v], ["type inletOutlet", "inletValue uniform %.4g" % v, I], ["type " + wf, I])))
        foam.put(z + "nut", "volScalarField", "nut", foam.field("0 2 -1 0 0 0 0", "0", bc(
            *[["type calculated", "value uniform 0"]] * 2, ["type nutkWallFunction", "value uniform 0"])))
        foam.put(z + "alphat", "volScalarField", "alphat", foam.field("1 -1 -1 0 0 0 0", "0", bc(
            *[["type calculated", "value uniform 0"]] * 2, ["type compressible::alphatJayatillekeWallFunction", "Prt 0.85", "value uniform 0"])))
        foam.write_fluid_dicts(case, r, q)
        foam.limiter(case, r, temperatures(spec))
        print("%s: inlet %s U %.3f m/s, patch area %.5f m2 (bore %.5f)" % (r, inl, U, -(S @ dv), math.pi / 4 * D ** 2))
    cp_ = ["type coupledTemperature", "Tnbr T", "value $internalField"]
    bc = {"tubeInner": cp_, "tubeOuter": cp_ if single else ["type externalTemperature", "Ta constant %.6g" % (st.shell.T + K0), "h uniform %g" % st.shell.h,
                                                            "value $internalField"],
          "baffleContact": ["type zeroGradient"], "ends": ["type zeroGradient"]}
    have = [p.split("_patch_")[1] for p in m.files if p.startswith("wall_patch_")]
    foam.put(os.path.join(case, "0", "wall", "T"), "volScalarField", "T", foam.field("0 0 0 1 0 0 0", "%.6g" % ((Tref["shell"] + Tref["tubes"]) / 2 + K0),
                                                                                  {k: v for k, v in bc.items() if k in have}))
    foam.write_solid_dicts(case, "wall", spec.d.wall)
    solvers = dict([(r, "fluid") for r, _, _ in regs] + [("wall", "solid")])
    fun = []
    for r, q, _ in regs:
        fun += [("T_out_" + r, r, q.outlet, "average", "weightField phi;", "T"), ("p_in_" + r, r, q.inlet, "areaAverage", "", "p_rgh")]
    foam.write_control(case, solvers, spec.run.iter_a, 100, fun)
    foam.decompose_dict(case, solvers, spec.run.np)
    return solvers


# ------------------------------------------------------------------------------------------------ hand calculation
def eff(N, c, kind):
    if kind == "counter":
        return N / (1 + N) if abs(1 - c) < 1e-9 else (1 - math.exp(-N * (1 - c))) / (1 - c * math.exp(-N * (1 - c)))
    if kind == "parallel":
        return (1 - math.exp(-N * (1 + c))) / (1 + c)
    if kind == "isothermal":
        return 1 - math.exp(-N)
    g = math.sqrt(1 + c * c)
    e = math.exp(-N * g)
    return 2 / (1 + c + g * (1 + e) / (1 - e))


def kinds(spec):
    """(kind of this exchanger, all kinds to compare)"""
    if not spec.single_phase():
        return "isothermal", ("isothermal",)
    if spec.npass() > 1:
        return "1-2n", ("counter", "1-2n", "parallel")
    a = str((spec.d.principle or {}).get("arrangement", "")).lower()
    return ("parallel" if "parallel" in a or "cùng chiều" in a else "counter"), ("counter", "parallel")


def hand(spec):
    """Gnielinski in the tubes, Kern on the shell, effectiveness-NTU.  Order of magnitude, not a design."""
    g, st = spec.geo, spec.streams
    t, h = st.tubes, st.shell
    do, di, L = g.tube.od / 1e3, (g.tube.od - 2 * g.tube.t) / 1e3, g.shell.length / 1e3
    tb = spec.tubes()
    out = dict(passes=[])
    Pr = t.mu * t.cp / t.k
    for p in range(1, spec.npass() + 1):
        n = sum(q == p for _, _, q in tb)
        v = t.m / t.rho / (n * math.pi / 4 * di ** 2)
        Re = t.rho * v * di / t.mu
        if Re > 3000:
            f = (0.79 * math.log(Re) - 1.64) ** -2
            Nu = (f / 8) * (Re - 1000) * Pr / (1 + 12.7 * math.sqrt(f / 8) * (Pr ** (2 / 3) - 1))
        else:
            f, Nu = 64 / Re, 3.66 + 0.0668 * (di / L * Re * Pr) / (1 + 0.04 * (di / L * Re * Pr) ** (2 / 3))
        out["passes"].append(dict(tubes=n, v=v, Re=Re, Nu=Nu, h=Nu * t.k / di, dp=f * (L + 2 * g.tubesheet.t / 1e3) / di * 0.5 * t.rho * v * v))
    hi = sum(p["h"] * p["tubes"] for p in out["passes"]) / len(tb)
    if spec.single_phase():
        pt = float(np.median([min(math.dist(a[:2], b[:2]) for b in tb if b is not a) for a in tb])) / 1e3
        if g.layout.get("pitch"):
            pt = g.layout.pitch / 1e3
        sq = str(g.layout.get("pattern", "")).startswith("sq")
        De = 4 * (pt ** 2 - math.pi * do ** 2 / 4) / (math.pi * do) if sq else 4 * (math.sqrt(3) / 4 * pt ** 2 - math.pi * do ** 2 / 8) / (math.pi * do / 2)
        bx = sorted(b.x for b in g.baffles)
        B = (np.median(np.diff(bx)) if len(bx) > 1 else g.shell.length / (len(bx) + 1)) / 1e3
        As = g.shell.id / 1e3 * (pt - do) * B / pt
        Re = h.m / As * De / h.mu
        ho = 0.36 * h.k / De * Re ** 0.55 * (h.mu * h.cp / h.k) ** (1 / 3)
        out.update(Re_shell=Re, De=De, As=As, v_shell=h.m / h.rho / As)
    else:
        ho = h.h
    Ao = len(tb) * math.pi * do * L
    U = 1 / (1 / ho + do * math.log(do / di) / 2 / spec.d.wall.k + do / di / hi)
    Cc = t.m * t.cp
    Ch = h.m * h.cp if spec.single_phase() else 1e30
    Th = h.Tin if spec.single_phase() else h["T"]
    Cm, c = min(Ch, Cc), (min(Ch, Cc) / max(Ch, Cc) if spec.single_phase() else 0.0)
    N = U * Ao / Cm
    dT = Th - t.Tin
    kind, all_ = kinds(spec)
    out.update(hi=hi, ho=ho, U=U, Ao=Ao, UA=U * Ao, NTU=N, Cr=c, Cmin=Cm, dT=dT, kind=kind, Ch=Ch, Cc=Cc)
    out["arr"] = {k: dict(eff=eff(N, c, k), Q=eff(N, c, k) * Cm * dT, Th_out=Th - eff(N, c, k) * Cm * dT / Ch, Tc_out=t.Tin + eff(N, c, k) * Cm * dT / Cc) for k in all_}
    out["nozzle_v"] = {}
    for q in ((h, t) if spec.single_phase() else (t,)):
        for k in (q.inlet, q.outlet):
            out["nozzle_v"][k] = q.m / q.rho / (math.pi / 4 * (g.nozzles[k].id / 1e3) ** 2)
    return out
