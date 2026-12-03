"""Two-stage run of foamMultiRun and its status.

Stage A: loose pressure / energy tolerances until the flow has settled.  Stage B: tight tolerances, 3 energy passes per
iteration, until the outlet temperatures stand still AND the balance closes.  The wrapper stops early when stage A is
steady, extends stage B up to 3 times when it is not, and writes run_state.json.  Run it in the background.
"""
import json
import os
import re
import shutil
import subprocess
import time

import foam


def put_state(case, **k):
    p = os.path.join(case, "run_state.json")
    d = json.load(open(p)) if os.path.exists(p) else {}
    d.update(k)
    json.dump(d, open(p, "w"), indent=1)
    return d


def balance(spec, case):
    """(Q from each stream W, drift of every outlet temperature over the last 25 iterations K, last iteration)"""
    Q, drift, last = {}, {}, 0
    for r, q in streams(spec).items():
        m = foam.monitor(case, r, "T_out_" + r)
        if len(m) < 3:
            return {}, {}, 0
        ks = list(m)
        last = int(ks[-1])
        v = m[ks[-1]] - 273.15
        Q[r] = q.m * q.cp * (q.Tin - v)
        old = [m[k] for k in ks if k <= last - 25]
        drift[r] = m[ks[-1]] - old[-1] if old else 99.0
    return Q, drift, last


def streams(spec):
    if spec.type != "shell_tube":
        import cad_engine
        from spec import D
        return {r: D(q) for r, q in cad_engine.streams(spec).items()}
    return {r: spec.streams[r] for r in (("shell", "tubes") if spec.single_phase() else ("tubes",))}


def steady(spec, case, tol_T):
    Q, drift, last = balance(spec, case)
    if not Q:
        return False, "no monitor data"
    dT = max(abs(v) for v in drift.values())
    txt = "iter %d drift25 %.3f K" % (last, dT)
    ok = dT < tol_T
    if len(Q) == 2 and spec.type == "shell_tube":
        a, b = Q["shell"], Q["tubes"]
        im = abs(a + b) / max(abs(a), abs(b), 1.0)
        txt += " imbalance %.2f %%" % (100 * im)
        ok = ok and im < 0.02
    return ok, txt


def kill(p):
    """mpiexec and its children"""
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)


def wait(p, spec, case, until, tol_T, min_iter):
    """wait for the solver; ask it to stop (writeNow) once steady after min_iter; returns the reason"""
    asked = False
    while p.poll() is None:
        time.sleep(10)
        log = os.path.join(case, "log.run")
        try:
            tail = open(log, "rb").read()[-6000:].decode("utf-8", "replace")
        except OSError:
            continue
        if "FOAM FATAL" in tail or "job aborted" in tail:
            kill(p)
            return "fatal"
        fr = re.findall(r"Final residual = ([-\w.+]+)", tail)
        if any(x in ("nan", "inf", "-nan") or float(x) > 5 for x in fr):
            kill(p)
            return "diverged"
        ok, txt = steady(spec, case, tol_T)
        put_state(case, info=txt)
        _, _, last = balance(spec, case)
        if ok and not asked and last >= min_iter:
            q = os.path.join(case, "system", "controlDict")
            s = open(q).read()
            open(q, "w", newline="\n").write(s.replace("stopAt endTime;", "stopAt writeNow;"))
            asked = True
    return "stopped early" if asked else "end"


def scale(spec):
    """largest temperature difference of the case (K): the steadiness limits follow it"""
    if spec.type == "shell_tube":
        s = spec.streams
        return abs((s.shell.Tin if spec.single_phase() else s.shell["T"]) - s.tubes.Tin)
    T = [p.bc.get(k) for p in spec.d.get("patches") or [] for k in ("T", "Ta") if p.bc.get(k) is not None]
    return max(T) - min(T) if len(T) > 1 else 50.0


def run(spec, env, case, solvers, fresh=True):
    np_ = int(min(spec.run.np, env.get("np", 8)))
    foam.decompose_dict(case, solvers, np_)
    if fresh:
        for d in os.listdir(case):
            if d.startswith("processor") or d == "postProcessing":
                shutil.rmtree(os.path.join(case, d), ignore_errors=True)
        for t in foam.times(case):
            shutil.rmtree(os.path.join(case, t), ignore_errors=True)
        foam.of(env, case, "decomposePar -allRegions -force", "log.decompose")
        put_state(case, stage="A", t0=time.time(), info="", reason="", done=False, np=np_)
    a, b = int(spec.run.iter_a), int(spec.run.iter_b)
    t0 = time.time()
    dT = scale(spec)
    tol_a, tol_b = max(0.05, 1.5e-3 * dT), max(0.03, 8e-4 * dT)      # channel flow is never quite steady: 0.1 K of 150 K is noise

    def go(tight, end, tol, mn):
        end = -(-int(end) // 20) * 20                   # the end must fall on a write (every 20 iterations, 2 kept)
        foam.set_stage(case, solvers, tight, end, 20, spec.type != "shell_tube")
        q = os.path.join(case, "system", "controlDict")
        s = open(q).read()
        open(q, "w", newline="\n").write(s.replace("stopAt writeNow;", "stopAt endTime;"))
        p = foam.mpi(env, case, np_)
        put_state(case, pid=p.pid, end=end)
        r = wait(p, spec, case, end, tol, mn)
        if os.path.exists(os.path.join(case, "log.run")):
            shutil.copy(os.path.join(case, "log.run"), os.path.join(case, "log.stage%s%d" % ("B" if tight else "A", end)))
        return r

    # stage A must also write its last time: end on a write
    ts = foam.times(case, True)
    r = go(False, a, tol_a, int(a * 0.45)) if fresh or not ts or float(ts[-1]) < a else "resumed"
    if r in ("fatal", "diverged"):
        return put_state(case, done=True, reason="stage A " + r)
    for k in range(4):
        put_state(case, stage="B%d" % (k + 1))
        last = int(float(foam.times(case, True)[-1]))
        r = go(True, last + b, tol_b, last + max(12, b // 3))
        if r in ("fatal", "diverged"):
            return put_state(case, done=True, reason="stage B " + r)
        ok, txt = steady(spec, case, tol_a)
        if ok:
            break
    return put_state(case, done=True, reason="converged" if ok else "not converged", info=txt, seconds=time.time() - t0,
                     time=foam.times(case, True)[-1])


def status(spec, case):
    d = json.load(open(os.path.join(case, "run_state.json"))) if os.path.exists(os.path.join(case, "run_state.json")) else {}
    Q, drift, last = balance(spec, case)
    print("stage %s | iter %s / %s | %s | %s" % (d.get("stage"), last, d.get("end"), d.get("info"), ("DONE: " + str(d.get("reason"))) if d.get("done") else "running"))
    for r in Q:
        m = foam.monitor(case, r, "T_out_" + r)
        ks = list(m)
        st = max(1, len(ks) // 6)
        print("  %s T_out: %s" % (r, " ".join("%d:%.2f" % (k, m[k] - 273.15) for k in ks[::-1][::st][::-1])), "| Q %.1f kW" % (Q[r] / 1e3))
    log = os.path.join(case, "log.run")
    if os.path.exists(log):
        L = open(log, errors="replace").read()[-9000:]
        e = [float(x) for x in re.findall(r"ExecutionTime = ([\d.]+)", L)]
        res = {}
        for r, v, x in re.findall(r"^(\w+) +\w+: +Solving for (\w+), Initial residual = ([-\d.e+]+)", L, re.M):
            res[r + "." + v] = float(x)
        print("  s/iter %.1f | %s" % ((e[-1] - e[0]) / (len(e) - 1) if len(e) > 1 else 0, " ".join("%s %.0e" % kv for kv in res.items() if kv[0].split(".")[1] in ("p_rgh", "h", "e", "k"))))
