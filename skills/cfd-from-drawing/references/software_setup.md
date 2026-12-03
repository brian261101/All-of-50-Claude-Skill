# Software and MCP (gate 1)

Windows 10 / 11, 16 GB RAM (about 1.6 GB per million cells), 8 GB free disk per case. Ask before every download or install (file, source, size).

| What | Where | Note |
|---|---|---|
| FreeCAD 1.1 | freecad.org | brings freecadcmd and gmsh |
| FreeCADMCP addon | github.com/neka-nat/freecad-mcp, folder `addon/FreeCADMCP` -> `%APPDATA%\FreeCAD\v1-1\Mod\` | `%APPDATA%\FreeCAD\v1-1\freecad_mcp_settings.json` with `"auto_start_rpc": true` opens port 9875 at start |
| freecad MCP server | `uvx freecad-mcp` (needs uv): `claude mcp add freecad -- uvx freecad-mcp`, or the same command / args in the Claude Desktop config | restart Claude, then `mcp__freecad__get_rpc_status` |
| blueCFD-Core 2024-1 (OpenFOAM 12 + MS-MPI) | github.com/blueCFD/Core, 1.23 GB, SHA1 87a16cd49ba891c9a5ff24d6c24b832e44f6cee7, unsigned | path without spaces, `C:\blueCFD-Core\2024`; the user clicks UAC, GPL, MS-MPI |
| Python 3.11+ | `python -m pip install numpy scipy vtk matplotlib pillow pymupdf av` | av only for mp4 |
| CfdOF (optional) | FreeCAD addon manager | only for `cfd.py cfdof` |
| Edge or another Chromium | HTML to PDF | other browser: set `edge` in env.json |

First use: `cfd.py doctor P`, `mcp__freecad__get_rpc_status`, then `cfd.py selftest DIR` (about 4 min, both engines, must end with SELFTEST: PASS).

## Traps
- Project path: plain ASCII. Accents break gmsh, OpenFOAM and the STEP export (cfd.py refuses them); spaces are fine.
- `setvars_OF12.bat` names MS-MPI-10.1, the folder is MS-MPI-10.1.2: foam.py puts the real one first (else "dummy Pstream").
- CfdOF looks for C:\blueCFD-Core-*: fc_cfdof.py fills an empty InstallationPath and says so. CfdOF's own .bat files fix the MPI path.
- Start .bat files by full path (NoDefaultCurrentDirectoryInExePath). Do not chain OpenFOAM through Git Bash.
- MCP: the FreeCAD GUI must run; port 9875 opens after 20-30 s. "Request timed out" = a modal dialog or a busy event loop.
  Never kill FreeCAD with unsaved documents: the next start shows the recovery dialog and blocks MCP. If it happened, check that the
  recovery folders in %TEMP%\FreeCAD\v1-1\Cache belong to your own test files before removing them. Driving that dialog by UIA crashed FreeCAD.
- `get_rpc_status` may say that the addon does not match the server (uvx always takes the newest server). 0.1.25 with 0.1.33 still worked;
  to clear it, copy `addon/FreeCADMCP` of the same release into Mod and restart FreeCAD - ask first.
- Mesh.Mesh((points, facets)) crashed FreeCAD 1.1.4: write PLY and Mesh.insert. An expression on a Mesh object drops its vertex colours: put it on an App::Part.
- Two copies of the skill on one machine: the FreeCAD scripts use the copy they belong to (until 2026-12 the installed one won silently).
