"""Gate 1: software, MCP and machine check.   python -X utf8 doctor.py [PROJECT]   (also: cfd.py doctor PROJECT)

Finds FreeCAD, gmsh, OpenFOAM (blueCFD), MS-MPI, Python packages, the FreeCAD MCP server and its addon, Edge, RAM, disk.
Writes env.json (used by every other script).  Prints one line per item: PASS / FAIL / WARN and what to do.
It never installs or changes anything: installing needs the user's permission (references/software_setup.md).
"""
import ctypes
import glob
import importlib.util
import json
import os
import re
import shutil
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def first(paths):
    for p in paths:
        g = sorted(glob.glob(os.path.expandvars(p)))
        if g:
            return g[-1]
    return None


def ram_gb():
    class M(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in
                                                                        ("total", "avail", "tp", "ap", "tv", "av", "ave")]
    m = M()
    m.l = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.total / 2 ** 30, m.avail / 2 ** 30


def mcp_servers():
    """names of MCP servers configured for Claude Code / Claude Desktop that concern CAD"""
    out = {}
    files = [os.path.expanduser("~/.claude.json"), os.path.expanduser("~/.claude/settings.json"), os.path.join(os.getcwd(), ".mcp.json"),
             os.path.expandvars(r"%APPDATA%\Claude\claude_desktop_config.json")]
    files += glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Claude-Data\*\claude_desktop_config.json"))
    for f in files:
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        stack = [d]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                for k, v in x.items():
                    if k == "mcpServers" and isinstance(v, dict):
                        for n in v:
                            if re.search(r"freecad|solidcraft|cadcraft|inventor|openfoam|cfd", n, re.I):
                                out.setdefault(n, os.path.basename(f))
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(x, list):
                stack += [y for y in x if isinstance(y, (dict, list))]
    return out


def port_open(port):
    s = socket.socket()
    s.settimeout(0.6)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def check():
    env, rows = {}, []

    def add(name, value, need, fix, warn_only=False):
        ok = bool(value)
        rows.append(("PASS" if ok else ("WARN" if warn_only else "FAIL"), name, value if ok else fix, need))
        return value

    env["freecad"] = add("FreeCAD GUI", first([r"C:\Program Files\FreeCAD*\bin\freecad.exe", r"%LOCALAPPDATA%\Programs\FreeCAD*\bin\freecad.exe"]),
                         "3D", "install FreeCAD 1.1 (freecad.org) - ask the user first")
    env["freecadcmd"] = add("FreeCAD headless", first([r"C:\Program Files\FreeCAD*\bin\freecadcmd.exe", r"%LOCALAPPDATA%\Programs\FreeCAD*\bin\freecadcmd.exe"]),
                            "3D", "comes with FreeCAD")
    env["gmsh"] = add("gmsh", first([r"C:\Program Files\FreeCAD*\bin\gmsh.exe"]) or shutil.which("gmsh"), "mesh", "comes with FreeCAD")
    sv = first([r"C:\blueCFD-Core\*\setvars_OF*.bat", r"C:\blueCFD-Core-*\setvars_OF*.bat", r"C:\Program Files\blueCFD-Core-*\setvars_OF*.bat"])
    env["setvars"] = add("OpenFOAM (blueCFD-Core)", sv, "CFD", "install blueCFD-Core 2024-1, see references/software_setup.md - ask the user first")
    if sv:
        root = os.path.dirname(sv)
        fm = first([root + r"\OpenFOAM-*\platforms\*\bin\foamMultiRun.exe"])
        env["of_bin"] = add("foamMultiRun", fm and os.path.dirname(fm), "CFD", "the install is older than OpenFOAM 11; foamMultiRun is required")
        ps = first([root + r"\OpenFOAM-*\platforms\*\lib\MS-MPI*\libPstream.dll"])
        env["pstream"] = add("MPI Pstream library", ps and os.path.dirname(ps), "parallel", "reinstall blueCFD with MS-MPI")
        env["of_root"] = root
    env["mpiexec"] = add("mpiexec (MS-MPI)", first([r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe", r"C:\blueCFD-Core\*\ThirdParty-*\platforms\*\MS-MPI*\bin\mpiexec.exe"]),
                         "parallel", "run blueCFD AddOns\\MSMPI*_MSMpiSetup.exe - ask the user first")
    for m, need in (("numpy", "mesh, post"), ("scipy", "mesh"), ("vtk", "3D pictures"), ("matplotlib", "figures"), ("PIL", "report"), ("pymupdf", "read PDF, check report")):
        add("Python " + m, importlib.util.find_spec(m) and "ok", need, "pip install %s - ask the user first" % {"PIL": "pillow"}.get(m, m))
    add("Python av", importlib.util.find_spec("av") and "ok", "mp4 video", "pip install av - only for animate --video and encode", True)
    env["edge"] = add("Edge (HTML to PDF)", first([r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]),
                      "report", "any Chromium works: set env.json edge", True)
    mc = mcp_servers()
    env["mcp"] = mc
    add("MCP server 'freecad' configured", ", ".join("%s (%s)" % kv for kv in mc.items()) if any("freecad" in n.lower() for n in mc) else None,
        "3D via MCP", "not in the known config files: if mcp__freecad__* tools are missing too, see references/software_setup.md", True)
    env["rpc"] = port_open(9875)
    ad = first([r"%APPDATA%\FreeCAD\v*\Mod\FreeCADMCP", r"%APPDATA%\FreeCAD\Mod\FreeCADMCP"]) or (env["rpc"] and "port 9875 answers")
    add("FreeCADMCP addon", ad, "3D via MCP", "copy addon/FreeCADMCP into FreeCAD Mod, see references/software_setup.md - ask the user first")
    add("FreeCAD RPC port 9875", env["rpc"] and "open", "3D via MCP", "start the FreeCAD GUI (the addon opens the port after 20-30 s)", True)
    tot, av = ram_gb()
    disk = shutil.disk_usage(HERE[:3]).free / 2 ** 30
    cores = os.cpu_count()
    env.update(ram_gb=round(tot, 1), ram_free_gb=round(av, 1), disk_free_gb=round(disk, 1), cores=cores)
    env["np"] = max(2, min(8, cores // 2))                                  # the run is always parallel (decomposed)
    env["max_cells"] = int(max(0.3, min(3.0, (av - 1.0) / 1.6)) * 1e6)      # measured: 2.6 M cells, 3 regions ~ 3.5 GB
    add("RAM %.0f GB (%.1f free)" % (tot, av), av > 3 and "mesh limit about %.1f M cells" % (env["max_cells"] / 1e6), "run", "close programs: under 3 GB free", True)
    add("Disk free", disk > 8 and "%.0f GB" % disk, "run", "need 8 GB free for a case", True)
    return env, rows


def main(project=None):
    env, rows = check()
    for st, name, val, need in rows:
        print("%-4s %-34s %-16s %s" % (st, name, need, val))
    fails = [r for r in rows if r[0] == "FAIL"]
    out = os.path.join(project or HERE, "env.json")
    env["gate1"] = not fails
    json.dump(env, open(out, "w", encoding="utf-8"), indent=1)
    print("GATE 1:", "PASS" if not fails else "FAIL (%d)" % len(fails), "->", out)
    print("Still to confirm inside the session: the MCP tool mcp__freecad__get_rpc_status answers (the script cannot call MCP tools).")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
