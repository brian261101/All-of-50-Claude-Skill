"""finish: reconstruct -> wall heat flux -> numbers + QA -> VTP -> 3D pictures -> PDF (about 2-3 min for 2.6 M cells)"""
import json
import os
import pickle
import shutil

import foam


def main(spec, only=None):
    env = foam.load_env(spec.root)
    case, out = os.path.join(spec.root, "case"), os.path.join(spec.root, "output")
    os.makedirs(out, exist_ok=True)
    solvers = json.load(open(os.path.join(case, "solvers.json")))
    ts = foam.times(case, True) or foam.times(case)
    time = ts[-1]
    if not only or only == "post":
        for t in foam.times(case):
            if t != time:
                shutil.rmtree(os.path.join(case, t), ignore_errors=True)
        if os.path.isdir(os.path.join(case, "processor0")):
            foam.of(env, case, "reconstructPar -allRegions -time " + time, "log.reconstruct")
        for r, k in solvers.items():
            foam.of(env, case, "foamPostProcess -solver %s -region %s -func wallHeatFlux -time %s" % (k, r, time), "log.whf." + r)
    if spec.type != "shell_tube":
        import cad_engine
        return cad_engine.finish(spec, env, case, out, time, solvers, only)
    import st_pictures
    import st_post
    pk = os.path.join(out, "_figs.pkl")
    g, res, curves = st_post.analyse(spec, case, time)
    json.dump(res, open(os.path.join(out, "results.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("Q %.1f kW | T out: tubes %.2f%s | U %.0f | dp tube %.2f kPa%s | h_i %.0f%s" % (
        res["Q"] / 1e3, res["Tc_out"], " shell %.2f" % res["Th_out"] if res["single"] else "", res["U"], res["dp_tube"] / 1e3,
        " shell %.2f" % (res["dp_shell"] / 1e3) if res["single"] else "", res["h_i_mean"], " h_o %.0f" % res["h_o_mean"] if res["single"] else ""))
    for q in res["qa"]:
        print("  %-4s %s: %s (%s)" % (q[3], q[0], q[1], q[2]))
    for q in res["findings"]:
        print("  >> " + q)
    if only == "post":
        return 0
    if only in ("animate", "video"):
        import st_animate
        st_animate.main(spec, g, res, out, only == "video")
        return 0
    if only == "assembly":
        import st_assembly
        st_assembly.main(spec, g, res, out)
        return 0
    plans = st_post.figures(spec, g, res, curves, out)
    sets = st_pictures.export(spec, g, res, out)
    json.dump(sets, open(os.path.join(out, "vtp", "sets.json"), "w"))
    figs = st_pictures.render(spec, res, out, os.path.join(spec.root, "model", "stl"))
    import st_assembly
    figs[1:1] = st_assembly.main(spec, g, res, out)          # right after the cover picture
    import st_animate
    st_animate.main(spec, g, res, out)                       # moving flow (html); the video is cfd.py animate --video
    pickle.dump((figs, plans), open(pk, "wb"))
    import report
    report.shell_tube(spec, res, figs, plans, env)
    os.remove(pk)
    fails = [q for q in res["qa"] if q[3] == "FAIL"]
    import cfd
    cfd.gates(spec.root, qa="PASS" if not fails else "FAIL: " + "; ".join(q[0] for q in fails))
    print("QA:", "PASS" if not fails else "FAIL %d" % len(fails))
    return 0 if not fails else 1
