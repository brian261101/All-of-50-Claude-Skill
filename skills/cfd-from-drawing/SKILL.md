---
name: cfd-from-drawing
description: Turn a 2D fabrication drawing of process equipment plus a principle / flow diagram into a 3D FreeCAD model (through the FreeCAD MCP) and a checked CFD simulation (OpenFOAM conjugate heat transfer, native CfdOF cross-check), with a Vietnamese PDF report, a FreeCAD assembly whose parts are the fluid streams, and moving flow (HTML, MP4, live in FreeCAD). Use it whenever the user wants CFD, mô phỏng dòng chảy, mô phỏng nhiệt, heater, heat exchanger, bộ trao đổi nhiệt, shell and tube, counterflow, đường dòng, dòng chảy chuyển động, conjugate heat transfer, OpenFOAM, CfdOF, "áp dụng CFD", "mô phỏng trên FreeCAD", or hands over a fabrication drawing with a working-principle sketch and asks how fluid or temperature behaves - even if they do not say CFD. Shell-and-tube exchangers run fully automatically; other equipment uses a STEP-based engine. Not for FEA / stress, not for pressure-vessel thickness (tank_design), not for drawing only.
compatibility: Local Windows 10/11 machine with FreeCAD 1.1 and the FreeCADMCP addon (freecad MCP server connected), blueCFD-Core 2024-1 (OpenFOAM 12 + MS-MPI), Python 3.11+ with numpy scipy vtk matplotlib pillow pymupdf (av for MP4), Edge; CfdOF optional. Not for cloud sandboxes.
---

# CFD from a drawing

Three things must be true before any solver starts. They are the three gates of this skill; each closes a way of getting
a confident wrong answer.

| Gate | Question | Passes when |
|---|---|---|
| 1 Software + MCP | Can this machine build 3D and solve CFD, and is FreeCAD reachable through MCP? | `cfd.py doctor` PASS and `mcp__freecad__get_rpc_status` answers healthy |
| 2 Drawing -> 3D | Is the geometry the drawing's, not a guess? | every value in `spec.json` tagged, no TBD, 3D built through MCP, interferences and conflicts told to the user |
| 3 Principle -> physics | Which stream goes where, with which data, and which physics is being left out? | arrangement mapped to nozzles, stream data given or accepted as ASSUMPTION, hand calculation plausible |

Everything else the user asks on the way (more pictures, assembly, moving flow, CfdOF, other cases) is handled inside the
project and recorded with `cfd.py note`, so that it reaches the report and, when general, `references/lessons.md`.

All work goes through one command line. `S` = this skill's `scripts` folder, `P` = project folder.

```
python -X utf8 S/cfd.py init P --type shell_tube     # or cad
python -X utf8 S/cfd.py doctor P                     # gate 1
python -X utf8 S/cfd.py check P                      # gates 2 and 3, source_register.md, hand calculation
python -X utf8 S/cfd.py model P                      # prints the line to run through the FreeCAD MCP; then  verify P
python -X utf8 S/cfd.py scale P --cells 0.8          # coarse mesh first
python -X utf8 S/cfd.py mesh P ; case P ; run P      # run = background job; status P = three lines
python -X utf8 S/cfd.py finish P                     # numbers, QA, pictures, html, PDF
python -X utf8 S/cfd.py results P | assembly P | animate P [--video] | encode P
python -X utf8 S/cfd.py cfdof P ; cfdof P --run      # native CfdOF shell-flow check: MCP line, then mesh + solve + compare
python -X utf8 S/cfd.py selftest DIR                 # both worked examples through the whole chain, about 4 min, SELFTEST: PASS
```

The scripts print summaries only. Do not dump meshes, logs or JSON into the conversation.

## Workflow

### Start: one grouped question round
Read what the user gave, then ask everything missing in ONE round (AskUserQuestion, up to four questions). Usually missing:
permission to install OpenFOAM (file, source, size: `references/software_setup.md`), which equipment / which diagram, single
phase or condensing, operating data. Offer "use assumptions" with the numbers spelled out; a drawing almost never carries
flows and temperatures. If the user says "choose for me", choose, say why in one sentence, and record it as USER.

### Gate 1 - software and MCP
`cfd.py doctor P`, then call `mcp__freecad__get_rpc_status`. If FreeCAD is closed, start it and wait 20-30 s. If something is
missing, read `references/software_setup.md`; installing anything needs the user's yes first. On a machine where this skill never
ran, do `cfd.py selftest DIR` before the first project: it proves the solver chain on known answers while nothing depends on it.
Choose a plain ASCII project path (accents break gmsh and OpenFOAM; the drawing may stay where it is).

### Gate 2 - drawing to 3D
1. Read the drawing yourself before touching the spec: PDF text plus enlarged page crops (PyMuPDF; through the user's document
   library when there is one), images enlarged, DWG through accoreconsole -> DXF -> ezdxf. `references/drawing_to_3d.md` lists what
   to look for, sheet by sheet, and the misreadings that happened.
2. Fill `spec.json` (`references/spec_format.md`). Every number is `[value, TAG, source]`; TBD and CONFLICT stay visible.
3. `check P`: fix FAIL rows; carry WARN rows to the user (tubes crossing the shell, baffle inside the joint, ...).
4. `model P` prints a line: run it with `mcp__freecad__execute_code` (timeout 900, no screenshot), then `verify P`.
   For `type: cad` first write `model/build.py` for this equipment, one touching solid per region (pattern:
   `examples/double_pipe/model/build.py`); `model P` then prints its MCP line too. There the model comes before `check P`, which
   looks for the STEP files.
5. Show one picture and the list of conflicts. Geometry the user corrects now is free; after the run it costs an hour.

### Gate 3 - principle to physics
Read the principle diagram and write down, in `principle`, which nozzle is hot in / hot out / cold in / cold out, the number
of passes and what differs from the sketch (a 2-pass floating-head sketch is not a 4-pass fixed-tubesheet drawing).
`references/physics.md` maps equipment and service to a model, says what each model leaves out, and when to refuse
(boiling, two-phase shell flow, film details). The drawing wins over the sketch; say so when they disagree.

### Run
Coarse first (`scale --cells 0.8`, about 8 min), look at `finish --only post`, then the fine mesh (`--cells 2.6`): the two runs are
the mesh study. Start `run P` as a background command and use `status P`. The solver settings are fixed for a reason; when
something misbehaves read `references/solver_settings.md` before changing them.

### Finish
`finish P` must end with `QA: PASS`. A FAIL is a finding, not a formality: find the cause (header temperatures that do not
connect mean local mass error, a wall balance that does not close means an unconverged energy equation). Read the PDF pages
as images once. Then through MCP: the lines from `results P`, `assembly P` and, for motion, `animate P`.
Tell the user: the result, the QA verdict, what is ASSUMPTION, what was left out, and what the drawing question is.

## Outputs of a project

| File | What |
|---|---|
| `source_register.md`, `gates.json`, `decisions.md` | provenance, gate state, decisions and problems |
| `model/<name>_3D.FCStd`, `.step`, `model_check.json` | 3D from the drawing, volumes, interferences |
| `output/<name>_CFD_report.pdf`, `results.json`, `study.json` | report, numbers, mesh study |
| `output/<name>_CFD_results.FCStd` | result sets on the transparent body |
| `output/<name>_CFD_assembly.FCStd` | FreeCAD Assembly: equipment parts + every stream as a coloured component, Explode / SplitPass / SplitBay controls, grounded parts, native Exploded View |
| `output/anim/<name>_flow.html`, `.mp4` | moving flow: comets at the CFD travel time; orbit, speed and explode sliders, offline |
| `output/<name>_CfdOF.FCStd`, `cfdof/` | native CfdOF analysis of the shell flow (porous bundle), cross-check |

FreeCAD has an Assembly workbench (joints, exploded view, BOM, joint simulation) but no flow trajectories, and CfdOF solves one
fluid region per analysis. `animate` supplies the motion (HTML, MP4, and comets running live in the FreeCAD view with a
Play / speed / explode panel). `CFD_FLOW.record(folder, seconds, fps, size, explode)` in FreeCAD + `encode P` makes a video of the FreeCAD
window itself.

`cfdof` gives the user a genuine CfdOF analysis to keep working on and an independent check of the shell flow: run its line through MCP
(builds geometry, analysis, writes the cases), then `cfdof P --run` (about 4 min for 0.3 M cells, 20 min for 0.5 M), then the printed
`fc_cfdof_results.py` line; `fc_animate.py` with `"CFD_SOURCE": "cfdof"` moves that flow. Run it when no other solver is running.

## Rules that come from the user
Vietnamese replies and report, millimetres, FreeCAD first and through MCP, never overwrite a file that is open, outputs PRELIMINARY,
no invented dimensions, summaries only. No subagents unless asked. Keep the solver off the user's way: 8 processes at most.

## When a project closes
Add what was learned to `references/lessons.md` (symptom, cause, fix, cost) if it will happen again on other equipment, and turn a
repeated manual step into a flag of `cfd.py`. Run `cfd.py selftest DIR` after changing any script, even for a solver setting that only
one project needed: the two engines share the numerics.

## Reference files (read when needed)
- `references/software_setup.md` - installing and checking FreeCAD, blueCFD, MS-MPI, MCP, CfdOF; what hangs the MCP channel
- `references/drawing_to_3d.md` - reading a fabrication drawing, sheet checklist, coordinate frame, building `cad` models
- `references/spec_format.md` - every field of `spec.json` with an example, both engines
- `references/physics.md` - equipment / service -> model, hand checks, what is left out, when to refuse
- `references/solver_settings.md` - numerics, stages, symptom -> cause -> fix
- `references/lessons.md` - dated experience log, expected accuracy and run times
- `examples/two_pass/spec.json`, `examples/double_pipe/` - worked projects of both engines (test values), run by `tests/selftest.py`
