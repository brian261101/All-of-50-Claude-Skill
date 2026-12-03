# Numerics: symptom -> cause -> fix
Stage A loose, stage B tight (pressure absolute 4e-7, 2 energy passes; tet meshes: energy by symGaussSeidel in stage A). Energy: bounded Gauss upwind, relaxation 1. SIMPLEC, U 0.85, p_rgh 0.8, k/omega 0.75.
- Outlet temperatures creep for hundreds of iterations -> limitedLinear energy (diagonal dominance relaxation) -> upwind converges in ~20.
- Pass n out differs from pass n+1 in, wall heat differs from enthalpy rise -> local mass error from a loose pressure solve -> absolute tolerance.
- p_rgh GAMG stalls at 500 iterations on long tubes -> PCG with GAMG preconditioner (4-20).
- Removing the h relaxation entry diverged; relaxation 1 (dominance kept) did not.
- "Negative initial temperature T0" in iteration 2-3 on a tet mesh -> PBiCGStab stopped at maxIter with its residual 100 times above the start -> symGaussSeidel
  in stage A (bounded on the upwind matrix) + limitTemperature (idle at the end: QA row "Nhiệt độ trong khoảng cấp vào"). Solving the flow alone first did not help.
- Channel flow is never quite steady: accept drift 0.15 % of the temperature difference.
- surfaceFieldValue: operation average + weightField phi. gmsh HXT hung on thin annuli: Algorithm3D 1. Box selection also catches neighbours: intersect with Boundary{Volume}.
- Two solvers at once starve each other (memory bandwidth): run one at a time.
