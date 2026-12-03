"""OpenFOAM (blueCFD) runner and shared dictionary text.

of(env, case, "checkMesh -region shell -constant", log) runs one utility; mpi(...) starts foamMultiRun in parallel.
The environment is read once from setvars_OF*.bat; the real MS-MPI folder is put first in PATH because the vendor
file names MS-MPI-10.1 while the folder is MS-MPI-10.1.2 (parallel runs then load the dummy Pstream and abort).
"""
import json
import os
import re
import shutil
import subprocess

_ENV = {}


def load_env(root):
    for p in (os.path.join(root, "env.json"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "env.json")):
        if os.path.exists(p):
            return json.load(open(p, encoding="utf-8"))
    raise SystemExit("env.json not found: run  cfd.py doctor PROJECT  first (gate 1)")


def osenv(env):
    if not _ENV:
        bat = env["setvars"]
        r = subprocess.run('cmd /c call "%s" >nul 2>&1 & set' % bat, capture_output=True, text=True, errors="replace")
        for row in r.stdout.splitlines():
            if "=" in row:
                k, v = row.split("=", 1)
                _ENV[k.upper() if k.lower() == "path" else k] = v
        extra = [x for x in (env.get("pstream"), os.path.dirname(env.get("mpiexec") or "")) if x]
        tp = os.path.join(env["of_root"], "ThirdParty-" + _ENV.get("WM_PROJECT_VERSION", "12"), "platforms")
        for dp, dn, fn in os.walk(tp):
            if os.path.basename(dp).startswith("MS-MPI") and os.path.isdir(os.path.join(dp, "bin")):
                extra.append(os.path.join(dp, "bin"))
                break
        _ENV["PATH"] = ";".join(extra + [_ENV["PATH"]])
    return _ENV


def of(env, case, cmd, log=None, timeout=3600):
    e = osenv(env)
    a = cmd.split() if isinstance(cmd, str) else list(cmd)
    exe = shutil.which(a[0], path=e["PATH"]) or a[0]
    r = subprocess.run([exe] + a[1:], cwd=case, env=e, capture_output=True, text=True, errors="replace", timeout=timeout)
    txt = r.stdout + r.stderr
    if log:
        open(os.path.join(case, log), "w", encoding="utf-8", errors="replace").write(txt)
    if "FOAM FATAL" in txt:
        i = txt.index("FOAM FATAL")
        raise RuntimeError("%s: %s" % (a[0], re.sub(r"\s+", " ", txt[i:i + 500])))
    return txt


def mpi(env, case, np, log="log.run"):
    e = osenv(env)
    exe = shutil.which("foamMultiRun", path=e["PATH"])
    cmd = [env["mpiexec"], "-n", str(np), exe, "-parallel"] if np > 1 else [exe]
    return subprocess.Popen(cmd, cwd=case, env=e, stdout=open(os.path.join(case, log), "w"), stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def put(path, cls, obj, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="\n") as fh:
        fh.write("FoamFile\n{\n    format ascii;\n    class %s;\n    object %s;\n}\n" % (cls, obj) + body.strip("\n") + "\n")


def field(dim, internal, bcs):
    rows = ["    %s\n    {\n%s\n    }" % (('"%s"' % k if re.search(r"[.*()|]", k) else k), "\n".join("        %s;" % x for x in v)) for k, v in bcs.items()]
    return "dimensions [%s];\ninternalField uniform %s;\nboundaryField\n{\n%s\n}\n" % (dim, internal, "\n".join(rows))


# p_rgh: GAMG alone stalled at 500 iterations on long thin channels; PCG + GAMG preconditioner needs 4-20.
# stage A loose, stage B absolute 4e-7: a loose solve leaves a local mass error that heats / cools the streams falsely.
def p_solver(tight):
    tol = "tolerance 4e-7; relTol 0; maxIter 60;" if tight else "tolerance 1e-7; relTol 0.01; maxIter 40;"
    return ("p_rgh\n    {\n        solver PCG; %s\n        preconditioner { preconditioner GAMG; smoother DICGaussSeidel; tolerance 1e-8; "
            "relTol 0; nVcycles 2; nPreSweeps 1; nPostSweeps 2; nCellsInCoarsestLevel 500; }\n    }" % tol)


# tet meshes: in the first iterations PBiCGStab stops at maxIter with a residual far above its start -> negative temperatures, fatal.
# Gauss-Seidel stays bounded on the upwind matrix.  limiter() is the seat belt for both engines; QA shows it is idle at the end.
def e_solver(tight, tet=False):
    if tet and not tight:
        return "solver smoothSolver; smoother symGaussSeidel; nSweeps 2; tolerance 1e-9; relTol 0.001; maxIter 100;"
    return "solver PBiCGStab; preconditioner DILU; %s" % ("tolerance 1e-9; relTol 0; maxIter 120;" if tight else "tolerance 1e-9; relTol 0.001; maxIter 100;")


def limits(T, flux=False):
    """(low, high, margin) deg C: nothing can be colder or hotter than the prescribed temperatures T (unless a heat flux is prescribed)"""
    lo, hi = (min(T), max(T)) if T else (20.0, 20.0)
    m = max(0.5, 0.03 * (hi - lo)) if T and not flux else 400.0
    return lo, hi, m


def limiter(case, r, T, flux=False):
    lo, hi, m = limits(T, flux)
    put(os.path.join(case, "system", r, "fvConstraints"), "dictionary", "fvConstraints",
        "limitT { type limitTemperature; select all; min %.6g; max %.6g; }" % (max(lo - m + 273.15, 20.0), hi + m + 273.15))


def range_row(case, time, r, T, flux=False):
    """QA row: temperatures of region r against the prescribed range (half the limiter margin: an active limiter fails the row)"""
    import numpy as np
    b = open(os.path.join(case, time, r, "T"), "rb").read()
    i = b.index(b"internalField")
    q = re.compile(rb"internalField\s+nonuniform\s+List<scalar>\s*\n(\d+)\s*\n\(").match(b, i)
    v = (np.frombuffer(b, "<f8", int(q.group(1)), q.end()) if q else np.array([float(re.compile(rb"internalField\s+uniform\s+([-\d.eE+]+)").match(b, i).group(1))])) - 273.15
    lo, hi, m = limits(T, flux)
    ok = v.min() > lo - m / 2 and v.max() < hi + m / 2
    return ("Nhiệt độ trong khoảng cấp vào, " + r, "%.1f … %.1f °C" % (v.min(), v.max()), "%.0f … %.0f °C" % (lo, hi) if m < 400 else "bộ chặn không chạm", "PASS" if ok else "FAIL")


def fv_solution_fluid(tight, tet=False):
    return """
solvers
{
    %s
    "(U|k|omega)" { solver PBiCGStab; preconditioner DILU; tolerance 1e-9; relTol 0.1; }
    "(h|e)" { %s }
}
PIMPLE { nNonOrthogonalCorrectors 0; consistent yes; pRefCell 0; pRefValue 1e5; }
relaxationFactors
{
    fields { p_rgh 0.8; rho 1; }
    equations { U 0.85; "(k|omega)" 0.75; "(h|e)" 1; }
}
""" % (p_solver(tight), e_solver(tight, tet))


FV_SCHEMES_FLUID = """
ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; grad(U) cellLimited Gauss linear 1; grad(k) cellLimited Gauss linear 1; grad(omega) cellLimited Gauss linear 1; }
divSchemes
{
    default none;
    div(phi,U) bounded Gauss linearUpwindV grad(U);
    div(phi,K) bounded Gauss linear;
    div(phi,h) bounded Gauss upwind;
    div(phi,e) bounded Gauss upwind;
    div(phi,k) bounded Gauss upwind;
    div(phi,omega) bounded Gauss upwind;
    div(phiv,p) Gauss linear;
    div(phi,(p|rho)) Gauss linear;
    div(((rho*nuEff)*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited 0.5; }
wallDist { method meshWave; }
"""

FV_SCHEMES_SOLID = """
ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; }
divSchemes { default none; }
laplacianSchemes { default Gauss linear limited 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited 0.5; }
"""


def fv_solution_solid(tight):
    return ("solvers { e { solver PCG; preconditioner DIC; %s } }\nPIMPLE { nNonOrthogonalCorrectors 0; }\n"
            "relaxationFactors { equations { e 1; } }\n" % ("tolerance 2e-10; relTol 0; maxIter 300;" if tight else "tolerance 1e-9; relTol 0.001; maxIter 150;"))


def fluid_properties(q):
    return """
thermoType { type heRhoThermo; mixture pureMixture; transport const; thermo hConst; equationOfState rhoConst; specie specie; energy sensibleEnthalpy; }
mixture
{
    specie { molWeight 18; }
    equationOfState { rho %g; }
    thermodynamics { Cp %g; hf 0; }
    transport { mu %g; Pr %.6g; }
}
""" % (q["rho"], q["cp"], q["mu"], q["mu"] * q["cp"] / q["k"])


def solid_properties(q):
    return """
thermoType { type heSolidThermo; mixture pureMixture; transport constIsoSolid; thermo eConst; equationOfState rhoConst; specie specie; energy sensibleInternalEnergy; }
mixture
{
    specie { molWeight 56; }
    equationOfState { rho %g; }
    thermodynamics { hf 0; Cv %g; }
    transport { kappa %g; }
}
""" % (q["rho"], q["cp"], q["k"])


def write_fluid_dicts(case, r, q, turb="kOmegaSST", g="(0 0 0)"):
    k = os.path.join(case, "constant", r, "")
    put(k + "physicalProperties", "dictionary", "physicalProperties", fluid_properties(q))
    put(k + "momentumTransport", "dictionary", "momentumTransport",
        "simulationType laminar;" if turb == "laminar" else "simulationType RAS;\nRAS { model %s; turbulence on; printCoeffs off; }" % turb)
    put(k + "thermophysicalTransport", "dictionary", "thermophysicalTransport",
        "laminar { model Fourier; }" if turb == "laminar" else "RAS { model eddyDiffusivity; Prt 0.85; }")
    put(k + "g", "uniformDimensionedVectorField", "g", "dimensions [0 1 -2 0 0 0 0];\nvalue %s;\n" % g)
    put(os.path.join(case, "system", r, "fvSchemes"), "dictionary", "fvSchemes", FV_SCHEMES_FLUID)
    put(os.path.join(case, "system", r, "fvSolution"), "dictionary", "fvSolution", fv_solution_fluid(False))


def write_solid_dicts(case, r, q):
    put(os.path.join(case, "constant", r, "physicalProperties"), "dictionary", "physicalProperties", solid_properties(q))
    put(os.path.join(case, "system", r, "fvSchemes"), "dictionary", "fvSchemes", FV_SCHEMES_SOLID)
    put(os.path.join(case, "system", r, "fvSolution"), "dictionary", "fvSolution", fv_solution_solid(False))


def write_control(case, solvers, end, interval, funcs):
    """solvers {region: fluid|solid}; funcs [(name, region, patch, operation, extra, fields)]"""
    f = "\n".join("""    %s { type surfaceFieldValue; libs ("libfieldFunctionObjects.so"); region %s; writeFields no; select patch; patch %s;
        operation %s; %s fields (%s); writeControl timeStep; writeInterval 5; log no; }""" % t for t in funcs)
    put(os.path.join(case, "system", "controlDict"), "dictionary", "controlDict", """
application foamMultiRun;
regionSolvers { %s }
startFrom latestTime; startTime 0; stopAt endTime; endTime %d; deltaT 1;
writeControl timeStep; writeInterval %d; purgeWrite 2; writeFormat binary; writePrecision 8; writeCompression off;
timeFormat general; timePrecision 8; runTimeModifiable true;
functions
{
%s
}
""" % (" ".join("%s %s;" % kv for kv in solvers.items()), end, interval, f))
    put(os.path.join(case, "system", "fvSolution"), "dictionary", "fvSolution", "PIMPLE { nOuterCorrectors 1; nEnergyCorrectors 1; }\n")
    put(os.path.join(case, "system", "fvSchemes"), "dictionary", "fvSchemes", "")


def bare_system(case, regions):
    """the least a utility needs before the real case is written (does not overwrite)"""
    if not os.path.exists(os.path.join(case, "system", "controlDict")):
        write_control(case, {}, 1, 1, [])
    for r in regions:
        for n, t in (("fvSchemes", FV_SCHEMES_FLUID), ("fvSolution", "solvers {}")):
            p = os.path.join(case, "system", r, n)
            if not os.path.exists(p):
                put(p, "dictionary", n, t)


def decompose_dict(case, regions, n):
    for r in list(regions) + ["."]:
        put(os.path.join(case, "system", r, "decomposeParDict"), "dictionary", "decomposeParDict", "numberOfSubdomains %d;\nmethod scotch;\n" % n)


def set_stage(case, solvers, tight, end, interval, tet=False):
    """switch the numerics between stage A (loose) and stage B (tight) without touching the fields"""
    for r, kind in solvers.items():
        put(os.path.join(case, "system", r, "fvSolution"), "dictionary", "fvSolution", fv_solution_fluid(tight, tet) if kind == "fluid" else fv_solution_solid(tight))
    put(os.path.join(case, "system", "fvSolution"), "dictionary", "fvSolution", "PIMPLE { nOuterCorrectors 1; nEnergyCorrectors %d; }\n" % (2 if tight else 1))
    p = os.path.join(case, "system", "controlDict")
    s = open(p).read()
    s = re.sub(r"endTime \d+;", "endTime %d;" % end, s)
    s = re.sub(r"writeInterval \d+; purge", "writeInterval %d; purge" % interval, s)
    open(p, "w", newline="\n").write(s)


def times(case, proc=False):
    d = os.path.join(case, "processor0") if proc else case
    return sorted((x for x in (os.listdir(d) if os.path.isdir(d) else []) if re.fullmatch(r"\d+(\.\d+)?", x) and float(x) > 0), key=float)


def monitor(case, region, name):
    """{iteration: value}; a restart folder replaces the rows of the earlier run from its start time on"""
    base = os.path.join(case, "postProcessing", region, name)
    out = {}
    for d in sorted(os.listdir(base), key=float) if os.path.isdir(base) else []:
        out = {k: v for k, v in out.items() if k <= float(d)}
        for f in os.listdir(os.path.join(base, d)):
            for r in open(os.path.join(base, d, f)):
                t = r.split()
                if len(t) > 1 and not r.startswith("#") and float(t[0]) > float(d):
                    out[float(t[0])] = float(t[1])
    return dict(sorted(out.items()))


def study(spec, cells, values):
    """mesh study: one row per mesh in output/study.json; returns the QA row"""
    p = os.path.join(spec.root, "output", "study.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    d = json.load(open(p)) if os.path.exists(p) else []
    d = sorted([x for x in d if abs(x["cells"] / cells - 1) > 0.02] + [dict(cells=cells, **values)], key=lambda x: x["cells"])
    json.dump(d, open(p, "w"), indent=1)
    if len(d) < 2:
        return ("Khảo sát độc lập lưới", "mới có 1 lưới", "2 lưới, lệch < 3 %", "WARN")
    a, b = d[-2], d[-1]
    e = 100 * (a["Q"] / b["Q"] - 1)
    return ("Khảo sát lưới: %.2f và %.2f M ô" % (a["cells"] / 1e6, b["cells"] / 1e6), "Q lệch %.1f %%" % e, "3 %", "PASS" if abs(e) < 3 else "WARN")


def patch_q(case, region, patch, time):
    """integrated wall heat flux Q [W] written by foamPostProcess -func wallHeatFlux"""
    p = os.path.join(case, "postProcessing", region, "wallHeatFlux", time, "wallHeatFlux.dat")
    for r in open(p):
        t = r.split()
        if len(t) > 4 and t[1] == patch:
            return float(t[4])
