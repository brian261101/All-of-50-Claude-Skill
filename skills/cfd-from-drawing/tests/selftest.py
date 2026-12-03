"""Self test of the skill:  python -X utf8 selftest.py DIR [two_pass] [double_pipe]      (same as  cfd.py selftest DIR)

Copies the worked examples to DIR and runs the whole chain on each: doctor, 3D model (headless FreeCAD), check, mesh, case, run, finish.
About 4 min on 8 cores.  The FreeCAD window is not touched, so the MCP channel itself is still to be checked with mcp__freecad__get_rpc_status.
One line per step; everything the steps print is in DIR/<name>/selftest.log.
REF = this skill with OpenFOAM 12.  More than 3 % away means another OpenFOAM version, a changed script or a bad mesh.
"""
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CFD = os.path.join(HERE, "..", "scripts", "cfd.py")
REF = dict(two_pass={"Q_W": 141400.0, "T_out_tubes": 31.28, "T_out_shell": 66.49}, double_pipe={"Q_W": 4057.0, "T_out_inner": 76.77, "T_out_outer": 21.94})
STEPS = (("doctor",), ("model", "--headless"), ("check",), ("mesh",), ("case",), ("run",), ("finish",))


def values(root):
    """(numbers to compare, QA rows that FAIL, number of QA rows)"""
    r = json.load(open(os.path.join(root, "output", "results.json"), encoding="utf-8"))
    if "streams" in r:
        v = {"T_out_" + n: x["T_out"] for n, x in r["streams"].items()}
        v["Q_W"] = max(abs(x["Q"]) for x in r["streams"].values())
    else:
        v = {"Q_W": r["Q"], "T_out_tubes": r["Tc_out"], "T_out_shell": r["Th_out"]}
    return v, [q[0] for q in r["qa"] if q[3] == "FAIL"], len(r["qa"])


def project(name, out):
    root = os.path.join(out, name)
    log = os.path.join(root, "selftest.log")
    if os.path.exists(root):
        if not os.path.exists(log):
            print("FAIL %s: %s exists and is not a self-test folder" % (name, root))
            return False
        shutil.rmtree(root)
    shutil.copytree(os.path.join(HERE, "..", "examples", name), root, ignore=shutil.ignore_patterns("__pycache__"))
    open(log, "w").close()
    t0 = time.time()
    for st in STEPS:
        t = time.time()
        r = subprocess.run([sys.executable, "-X", "utf8", CFD, st[0], root] + list(st[1:]), capture_output=True, text=True, encoding="utf-8", errors="replace")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("======== %s (exit %s)\n%s%s\n" % (" ".join(st), r.returncode, r.stdout, r.stderr))
        rows = [x for x in (r.stdout + r.stderr).strip().splitlines() if x.strip()]
        print("%-4s %-11s %-7s %5.0f s  %s" % ("PASS" if r.returncode == 0 else "FAIL", name, st[0], time.time() - t, rows[-1][:110] if rows else ""), flush=True)
        if r.returncode:
            print("\n".join("       " + x[:150] for x in rows if x.startswith("FAIL") or "Error" in x or "failed" in x) or "       see " + log)
            return False
    ok = True
    v, bad, n = values(root)
    for k, ref in REF[name].items():
        d = 100 * (v[k] / ref - 1)
        ok = ok and abs(d) < 3
        print("%-4s %-11s %-12s %.2f, reference %.2f (%+.2f %%)" % ("PASS" if abs(d) < 3 else "FAIL", name, k, v[k], ref, d))
    print("%-4s %-11s QA rows %d, failed: %s" % ("PASS" if not bad else "FAIL", name, n, ", ".join(bad) or "none"))
    nm = json.load(open(os.path.join(root, "spec.json"), encoding="utf-8"))["name"]
    need = ["model/%s_3D.FCStd" % nm, "model/%s_3D.step" % nm, "output/%s_CFD_report.pdf" % nm, "output/anim/%s_flow.html" % nm]
    miss = [f for f in need if not os.path.exists(os.path.join(root, f)) or os.path.getsize(os.path.join(root, f)) < 3000]
    print("%-4s %-11s files %d / %d %s" % ("PASS" if not miss else "FAIL", name, len(need) - len(miss), len(need), "missing: " + ", ".join(miss) if miss else ""))
    print("     %-11s total %.0f s" % (name, time.time() - t0), flush=True)
    return ok and not bad and not miss


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    res = {n: project(n, out) for n in (sys.argv[2:] or list(REF))}
    print("SELFTEST:", "PASS" if all(res.values()) else "FAIL " + ", ".join(n for n, k in res.items() if not k), "->", out)
    return 0 if all(res.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
