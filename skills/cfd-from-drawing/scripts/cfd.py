"""One command line for the whole project.   python -X utf8 cfd.py COMMAND PROJECT [options]

  init PROJECT --type shell_tube|cad   folder + spec template + questions
  doctor PROJECT                       gate 1: software, MCP, RAM / disk -> env.json
  check PROJECT                        gate 2 + 3: spec complete and consistent, register, hand calculation
  model PROJECT                        prints the line to run through the FreeCAD MCP (3D model + fluid domain); --headless runs freecadcmd
  mesh PROJECT                         mesh, checkMesh, volume against the CAD domain
  case PROJECT                         OpenFOAM fields and dictionaries
  run PROJECT                          two-stage solve (start it in the background), status PROJECT = short state
  finish PROJECT                       reconstruct, QA table, VTP, 3D pictures, PDF
  results PROJECT                      prints the line for the FreeCAD MCP (interactive result document)
  assembly PROJECT                     fluid streams as assembly components: prints the line for the FreeCAD MCP
  scale PROJECT --cells 0.5            coarser mesh settings for a first try (two meshes = mesh study, kept in output/study.json)
  animate PROJECT [--video]            moving flow: html, mp4, and the line for the live view in FreeCAD
  cfdof PROJECT [--run] [--post]       native CfdOF analysis of the shell flow (cross-check, one fluid)
  encode PROJECT                       frames recorded in FreeCAD -> mp4
  note PROJECT --what .. --fix .. --who ..   one row in decisions.md (goes into the report)
  selftest DIR                         both worked examples through the whole chain (about 4 min): run it once on a new machine

The gates are not decoration: a wrong geometry or an unasked operating value costs an hour of solver time and gives a
confident wrong answer.  --force skips them and is recorded in gates.json.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def gates(root, **k):
    p = os.path.join(root, "gates.json")
    d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
    if k:
        d.update(k)
        d["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
        json.dump(d, open(p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return d


def need(root, force, *names):
    g = gates(root)
    miss = [n for n in names if not str(g.get(n, "")).startswith("PASS")]
    if miss and not force:
        raise SystemExit("closed gate(s): %s. Run doctor / check / model first, or --force (recorded)." % ", ".join(miss))
    if miss:
        gates(root, forced=gates(root).get("forced", []) + miss)


def cmd_init(a):
    os.makedirs(a.project, exist_ok=True)
    for d in ("drawing", "model", "output"):
        os.makedirs(os.path.join(a.project, d), exist_ok=True)
    t = os.path.join(HERE, "..", "templates", "spec_%s.json" % a.type)
    dst = os.path.join(a.project, "spec.json")
    if os.path.exists(dst):
        raise SystemExit("spec.json exists already")
    shutil.copy(t, dst)
    open(os.path.join(a.project, "decisions.md"), "w", encoding="utf-8").write(
        "# Decisions and lessons of this project\n\n| date | question / problem | decision / fix | who |\n|---|---|---|---|\n")
    print("project folder ready:", os.path.abspath(a.project))
    print("1. put the drawing in drawing/ and the principle diagram next to it   2. fill spec.json   3. doctor, check")


def load(a):
    import spec
    return spec.Spec(os.path.join(a.project, "spec.json"))


def cmd_doctor(a):
    import doctor
    r = doctor.main(a.project)
    gates(a.project, gate1_software="PASS" if r == 0 else "FAIL")
    return r


def cmd_check(a):
    import spec
    s = load(a)
    rows = spec.check(s)
    for r in rows:
        print("%-4s %s" % r)
    spec.write_register(s, os.path.join(a.project, "source_register.md"))
    fails = [t for lv, t in rows if lv == "FAIL"]
    import re
    ph = [t for t in fails if re.match(r"(TBD value: )?(streams|principle|wall|patch|region\b)", t)]
    ge = [t for t in fails if t not in ph]
    skipped = any("is missing" in t for t in ge)             # physics is not evaluated on an incomplete geometry
    gates(a.project, gate2_spec="PASS" if not ge else "FAIL %d" % len(ge),
          gate3_physics="FAIL %d" % len(ph) if ph else ("FAIL not evaluated" if skipped else "PASS"), warnings=[t for lv, t in rows if lv == "WARN"])
    if not fails and s.type == "shell_tube":
        import st_case
        h = st_case.hand(s)
        k = h["arr"][h["kind"]]
        print("hand: %s Q %.1f kW, hot out %s, cold out %.1f C, U %.0f, NTU %.2f | hi %.0f ho %.0f" % (
            h["kind"], k["Q"] / 1e3, "%.1f C" % k["Th_out"] if s.single_phase() else "isothermal", k["Tc_out"], h["U"], h["NTU"], h["hi"], h["ho"]))
        print("nozzle velocities m/s:", {n: round(v, 2) for n, v in h["nozzle_v"].items()}, "| tube Re", [round(p["Re"]) for p in h["passes"]])
        for n, v in h["nozzle_v"].items():
            if v > 6:
                print("WARN nozzle %s: %.1f m/s is high for a liquid: check the flow or the bore" % (n, v))
        if min(p["Re"] for p in h["passes"]) < 4000:
            print("WARN tube Re below 4000: transitional / laminar, k-omega with wall functions is not valid there")
    print("GATE 2 (drawing -> spec):", gates(a.project)["gate2_spec"], "| GATE 3 (physics):", gates(a.project)["gate3_physics"])
    return 1 if fails else 0


def cmd_model(a):
    s = load(a)
    sp = os.path.abspath(s.path)
    script = os.path.join(HERE, "fc_shelltube.py")
    if s.type != "shell_tube":
        script = os.path.join(os.path.abspath(s.root), "model", "build.py")
        if not os.path.exists(script):
            print("type cad: write model/build.py for this equipment first (references/drawing_to_3d.md, pattern examples/double_pipe/model/build.py)")
            return 1
    if a.headless:
        import foam
        env = foam.load_env(s.root)
        e = dict(os.environ, CFD_SPEC=sp)
        r = subprocess.run([env["freecadcmd"], script], env=e, capture_output=True, text=True, errors="replace", timeout=1500)
        print((r.stdout + r.stderr)[-1500:].strip())
    else:
        print("Run through the FreeCAD MCP (mcp__freecad__execute_code, timeout 900, GUI open):")
        print('exec(compile(open(r"%s", encoding="utf-8").read(), "fc", "exec"), {"__name__": "__main__", "__file__": r"%s", "CFD_SPEC": r"%s"})' % (script, script, sp))
        print("then: cfd.py verify PROJECT")
        return 0
    return verify_model(a)


def verify_model(a):
    p = os.path.join(a.project, "model", "model_check.json")
    if not os.path.exists(p):
        print("model_check.json not written: the build failed")
        return 1
    c = json.load(open(p, encoding="utf-8"))
    for k, v in c.items():
        print("  %s: %s" % (k, v))
    ok = c.get("valid", False)
    gates(a.project, gate2_model="PASS" if ok else "FAIL")
    return 0 if ok else 1


def cmd_scale(a):
    """coarser (or finer) settings: cells ~ 1 / (size^2 dx)"""
    p = os.path.join(a.project, "spec.json")
    d = json.load(open(p, encoding="utf-8"))
    m = d.setdefault("mesh", {})
    import spec
    import st_mesh
    s = spec.Spec(p)
    size, dx = float(m.get("size") or st_mesh.min_gap(s) / 2), float(m.get("dx") or 30)
    f = (2.6 / a.cells) ** (1 / 3) if a.cells else 1
    if a.cells and a.cells < 1.2:
        m["nc"], m["ns"] = 8, 96
    m["size"], m["dx"] = round(size * f, 2), round(dx * f, 1)
    json.dump(d, open(p, "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=1)
    print("mesh settings:", m)


def cmd_mesh(a):
    import foam
    s = load(a)
    need(s.root, a.force, "gate1_software", "gate2_spec")
    env = foam.load_env(s.root)
    case = os.path.join(s.root, "case")
    if s.type == "shell_tube":
        import st_mesh
        summ = st_mesh.build(s, env, case)
    else:
        import cad_engine
        summ = cad_engine.mesh(s, env, case)
    n = sum(q["cells"] for q in summ.values())
    print("cells %.2f M, machine limit about %.1f M%s" % (n / 1e6, env["max_cells"] / 1e6, "  <-- too big" if n > env["max_cells"] else ""))
    foam.bare_system(case, summ)
    ok = True
    cad = os.path.join(s.root, "model", "model_check.json")
    vol = json.load(open(cad, encoding="utf-8")).get("volumes_m3", {}) if os.path.exists(cad) else {}
    for r, q in summ.items():
        t = foam.of(env, case, "checkMesh -region %s -constant" % r, "log.checkMesh." + r)
        good = "Mesh OK" in t
        line = [x.strip() for x in t.splitlines() if "non-orthogonality Max" in x or "Max skewness" in x]
        d = 100 * (q["volume_m3"] / vol[r] - 1) if vol.get(r) else None
        q.update(checkMesh=good, dV_percent=d, quality=line)
        ok = ok and good and (d is None or abs(d) < 2.0)
        print("  %s: checkMesh %s | %s | volume vs CAD %s" % (r, "OK" if good else "FAIL", "; ".join(line), "%.2f %%" % d if d is not None else "no CAD model yet"))
    json.dump(summ, open(os.path.join(case, "mesh_summary.json"), "w"), indent=1)
    gates(s.root, mesh="PASS" if ok else "FAIL")
    return 0 if ok else 1


def cmd_case(a):
    s = load(a)
    need(s.root, a.force, "gate3_physics", "mesh")
    case = os.path.join(s.root, "case")
    if s.type == "shell_tube":
        import st_case
        sv = st_case.write(s, case)
    else:
        import cad_engine
        sv = cad_engine.write_case(s, case)
    json.dump(sv, open(os.path.join(case, "solvers.json"), "w"))
    print("case written:", sv)


def cmd_run(a):
    import foam
    import runner
    s = load(a)
    need(s.root, a.force, "gate1_software", "gate2_spec", "gate3_physics", "mesh")
    case = os.path.join(s.root, "case")
    d = runner.run(s, foam.load_env(s.root), case, json.load(open(os.path.join(case, "solvers.json"))), fresh=not a.resume)
    print("RUN", d.get("reason"), d.get("info"), "%.0f s" % d.get("seconds", 0))
    gates(s.root, run="PASS" if d.get("reason") == "converged" else "FAIL " + str(d.get("reason")))
    return 0 if d.get("reason") == "converged" else 1


def cmd_assembly(a):
    """fluid streams as assembly components: data (finish --only assembly) + the line for the FreeCAD MCP"""
    s = load(a)
    if not os.path.exists(os.path.join(s.root, "output", "assembly", "assembly.json")):
        import finish
        finish.main(s, "assembly")
    print("Run through the FreeCAD MCP (mcp__freecad__execute_code, timeout 900, GUI open):")
    print('exec(compile(open(r"%s", encoding="utf-8").read(), "fa", "exec"), {"__name__": "__main__", "CFD_SPEC": r"%s"})' % (
        os.path.join(HERE, "fc_assembly.py"), os.path.abspath(s.path)))


def cmd_animate(a):
    """moving flow: html (always) and mp4 (--video) + the line that runs it live in FreeCAD"""
    s = load(a)
    import finish
    finish.main(s, "video" if a.video else "animate")
    print("html:", os.path.join(os.path.abspath(s.root), "output", "anim", s.d.name + "_flow.html"))
    print("Live in FreeCAD (mcp__freecad__execute_code, GUI open, the assembly or 3D document active):")
    print('exec(compile(open(r"%s", encoding="utf-8").read(), "fm", "exec"), {"__name__": "__main__", "CFD_SPEC": r"%s"})' % (
        os.path.join(HERE, "fc_animate.py"), os.path.abspath(s.path)))


def cmd_encode(a):
    """frames recorded in FreeCAD (output/anim/frames) -> <name>_freecad.mp4"""
    s = load(a)
    import animate
    d = os.path.join(s.root, "output", "anim")
    animate.encode(os.path.join(d, a.frames), os.path.join(d, s.d.name + a.frames.replace("frames", "") + "_freecad.mp4"), 20)
    shutil.rmtree(os.path.join(d, a.frames), ignore_errors=True)


def cmd_cfdof(a):
    """native CfdOF analysis of the shell flow: prints the MCP line; --run solves it, --post compares it with the CHT result"""
    s = load(a)
    import cfdof_post
    import foam
    env = foam.load_env(s.root)
    if a.run:
        cfdof_post.run(s, env)
    if a.post or a.run:
        cfdof_post.post(s, env)
    for n in (["fc_cfdof.py"] if not (a.run or a.post) else ["fc_cfdof_results.py"]):
        p = os.path.join(HERE, n)
        print("Run through the FreeCAD MCP (GUI open):")
        print('exec(compile(open(r"%s", encoding="utf-8").read(), "fo", "exec"), {"__name__": "__main__", "__file__": r"%s", "CFD_SPEC": r"%s"})' % (p, p, os.path.abspath(s.path)))


def cmd_note(a):
    """append one row to decisions.md: what happened, what was decided"""
    p = os.path.join(a.project, "decisions.md")
    if not os.path.exists(p):
        open(p, "w", encoding="utf-8").write("# Decisions and lessons of this project\n\n| date | question / problem | decision / fix | who |\n|---|---|---|---|\n")
    with open(p, "a", encoding="utf-8") as fh:
        fh.write("| %s | %s | %s | %s |\n" % (datetime.date.today().isoformat(), a.what, a.fix, a.who))
    print("noted")


def cmd_selftest(a):
    return subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "..", "tests", "selftest.py"), a.project]).returncode


def cmd_status(a):
    import runner
    runner.status(load(a), os.path.join(a.project, "case"))


def cmd_finish(a):
    s = load(a)
    import finish
    return finish.main(s, a.only)


def cmd_results(a):
    s = load(a)
    print("Run through the FreeCAD MCP (mcp__freecad__execute_code, timeout 900, GUI open):")
    print('exec(compile(open(r"%s", encoding="utf-8").read(), "fr", "exec"), {"__name__": "__main__", "CFD_SPEC": r"%s"})' % (
        os.path.join(HERE, "fc_results.py"), os.path.abspath(s.path)))


def plain_path(p):
    p = os.path.abspath(p)
    if not p.isascii():
        raise SystemExit("FAIL project path has accented letters: %s - gmsh, OpenFOAM and the STEP export cannot open it, use a plain one such as C:/cfd/NAME "
                         "(spaces are fine, the drawing itself may stay where it is)" % p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["init", "doctor", "check", "model", "verify", "scale", "mesh", "case", "run", "status", "finish", "results", "assembly", "animate", "encode", "cfdof", "note", "selftest"])
    ap.add_argument("project")
    ap.add_argument("--type", default="shell_tube", choices=["shell_tube", "cad"])
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--cells", type=float)
    ap.add_argument("--frames", default="frames", help="encode: folder in output/anim (frames | frames_cfdof)")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--post", action="store_true")
    ap.add_argument("--video", action="store_true")
    ap.add_argument("--what", default="")
    ap.add_argument("--fix", default="")
    ap.add_argument("--who", default="Claude")
    ap.add_argument("--only", help="finish: post | assembly | animate | video")
    a = ap.parse_args()
    plain_path(a.project)
    f = verify_model if a.command == "verify" else globals()["cmd_" + a.command]
    return f(a) or 0


if __name__ == "__main__":
    sys.exit(main())
