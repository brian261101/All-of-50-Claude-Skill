"""VTP result sets and off-screen 3D pictures (VTK), shared by both engines."""
import os

import numpy as np
import vtk
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

FONT, FONTB = r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\arialbd.ttf"
HOTC, COLDC = (.80, .18, .06), (.10, .33, .70)
GREY = {"shell": (.62, .66, .70), "joint": (.62, .66, .70), "heads": (.70, .72, .76), "nozzles": (.55, .58, .62), "tubesheets": (.50, .50, .54),
        "baffles": (.36, .38, .42), "saddles": (.45, .50, .58), "rods": (.5, .5, .5), "partitions": (.80, .70, .45)}


def arr(v, name):
    a = numpy_to_vtk(np.nan_to_num(v).astype(np.float32), deep=1)
    a.SetName(name)
    return a


def write(path, pd):
    w = vtk.vtkXMLPolyDataWriter()
    w.SetFileName(path); w.SetInputData(pd); w.SetDataModeToBinary(); w.Write()
    print("  %s: %d cells, %d kB" % (os.path.basename(path), pd.GetNumberOfCells(), os.path.getsize(path) // 1024))


def quads(path, q, fields):
    """(n, 4, 3) mm quads with one value per quad -> smoothed point data -> vtp"""
    n = len(q)
    p = vtk.vtkPoints()
    p.SetData(numpy_to_vtk(q.reshape(-1, 3).astype(np.float32), deep=1))
    ca = vtk.vtkCellArray()
    ca.ImportLegacyFormat(numpy_to_vtk(np.column_stack([np.full(n, 4), np.arange(4 * n).reshape(n, 4)]).astype(np.int64).ravel(), deep=1, array_type=vtk.VTK_ID_TYPE))
    pd = vtk.vtkPolyData()
    pd.SetPoints(p); pd.SetPolys(ca)
    for k, v in fields.items():
        pd.GetCellData().AddArray(arr(v, k))
    cl = vtk.vtkCleanPolyData(); cl.SetInputData(pd); cl.SetToleranceIsAbsolute(True); cl.SetAbsoluteTolerance(0.01)
    cp = vtk.vtkCellDataToPointData(); cp.SetInputConnection(cl.GetOutputPort()); cp.Update()
    write(path, cp.GetOutput())


def trace(path, grid, seeds, terminal=2e-3, length=20000):
    """pathlines (both directions) -> vtp with Temperature_C, Speed_m_s, IntegrationTime (mm / (m/s) = ms) and cell SeedIds; returns the polydata
    grid: vtkUnstructuredGrid with point data U (m/s) and Temperature_C in mm coordinates"""
    grid.GetPointData().SetActiveVectors("U")
    sp = vtk.vtkPoints()
    for s in seeds:
        sp.InsertNextPoint(*s)
    sd = vtk.vtkPolyData(); sd.SetPoints(sp)
    st = vtk.vtkStreamTracer()
    st.SetInputData(grid); st.SetSourceData(sd); st.SetIntegratorTypeToRungeKutta45(); st.SetIntegrationDirectionToBoth()
    st.SetMaximumPropagation(length); st.SetMaximumNumberOfSteps(12000); st.SetInitialIntegrationStep(0.3); st.SetTerminalSpeed(terminal)
    cl = vtk.vtkCleanPolyData(); cl.SetInputConnection(st.GetOutputPort()); cl.PointMergingOff(); cl.Update()
    o = cl.GetOutput()
    if not o.GetNumberOfPoints():
        return None
    o.GetPointData().AddArray(arr(np.linalg.norm(vtk_to_numpy(o.GetPointData().GetArray("U")), axis=1), "Speed_m_s"))
    for D in (o.GetPointData(), o.GetCellData()):
        for nm in [D.GetArrayName(i) for i in range(D.GetNumberOfArrays())]:
            if nm not in ("Temperature_C", "Speed_m_s", "IntegrationTime", "SeedIds"):
                D.RemoveArray(nm)
    w = vtk.vtkXMLPolyDataWriter(); w.SetFileName(path); w.SetInputData(o); w.SetDataModeToBinary(); w.Write()
    return o


def streamlines(path, grid, seeds, radius, step, terminal=2e-3, length=20000):
    """still streamlines as coloured tubes (<path>) + the raw polylines (<path>_lines.vtp)"""
    o = trace(path[:-4] + "_lines.vtp", grid, seeds, terminal, length)
    if o is None:
        return 0
    sf = vtk.vtkSplineFilter(); sf.SetInputData(o); sf.SetSubdivideToLength(); sf.SetLength(step); sf.SetMaximumNumberOfSubdivisions(2000)
    tb = vtk.vtkTubeFilter(); tb.SetInputConnection(sf.GetOutputPort()); tb.SetRadius(radius); tb.SetNumberOfSides(5)
    tf = vtk.vtkTriangleFilter(); tf.SetInputConnection(tb.GetOutputPort()); tf.Update()
    pd = tf.GetOutput()
    for nm in ("TubeNormals", "TCoords", "IntegrationTime"):
        pd.GetPointData().RemoveArray(nm)
    write(path, pd)
    return o.GetNumberOfLines()


# ------------------------------------------------------------------------------------------------------ rendering
def font(tp, size, bold=False, color=(.1, .1, .1)):
    tp.SetFontFamily(vtk.VTK_FONT_FILE); tp.SetFontFile(FONTB if bold else FONT); tp.SetFontSize(size); tp.SetColor(*color)


def stl(path, opacity=1.0, clip=None, color=None):
    r = vtk.vtkSTLReader()
    r.SetFileName(path)
    src = r
    if clip is not None:
        c = vtk.vtkClipPolyData(); c.SetInputConnection(r.GetOutputPort()); c.SetClipFunction(clip); c.InsideOutOff()
        src = c
    n = vtk.vtkPolyDataNormals(); n.SetInputConnection(src.GetOutputPort()); n.SetFeatureAngle(30)
    m = vtk.vtkPolyDataMapper(); m.SetInputConnection(n.GetOutputPort()); m.ScalarVisibilityOff()
    a = vtk.vtkActor(); a.SetMapper(m)
    a.GetProperty().SetColor(*(color or GREY.get(os.path.basename(path)[:-4], (.65, .65, .68)))); a.GetProperty().SetOpacity(opacity); a.GetProperty().SetSpecular(.15)
    return a


def lut(lo, hi, kind):
    import matplotlib
    cm = matplotlib.colormaps["turbo" if kind == "T" else "viridis"]
    t = vtk.vtkLookupTable(); t.SetNumberOfTableValues(256); t.SetRange(lo, hi)
    for i in range(256):
        t.SetTableValue(i, *cm(i / 255))
    t.Build()
    return t


def result(path, fld, lo, hi, light=True):
    r = vtk.vtkXMLPolyDataReader(); r.SetFileName(path)
    m = vtk.vtkPolyDataMapper(); m.SetInputConnection(r.GetOutputPort()); m.SetScalarModeToUsePointFieldData(); m.SelectColorArray(fld)
    m.SetLookupTable(lut(lo, hi, "T" if fld[0] == "T" else "U")); m.SetScalarRange(lo, hi)
    a = vtk.vtkActor(); a.SetMapper(m)
    if not light:
        a.GetProperty().LightingOff()
    return a


def vrange(path, fld):
    r = vtk.vtkXMLPolyDataReader(); r.SetFileName(path); r.Update()
    v = vtk_to_numpy(r.GetOutput().GetPointData().GetArray(fld))
    return float(np.percentile(v, 1)), float(np.percentile(v, 99))


def arrow(ren, p0, p1, color, r):
    p0, d = np.array(p0, float), np.array(p1, float) - np.array(p0, float)
    L = np.linalg.norm(d)
    s = vtk.vtkArrowSource(); s.SetTipLength(.38); s.SetTipRadius(2 * r / L); s.SetShaftRadius(r / L); s.SetTipResolution(24); s.SetShaftResolution(24)
    d /= L
    b = np.cross(d, (0, 0, 1.0) if abs(d[2]) < .9 else (0, 1.0, 0)); b /= np.linalg.norm(b)
    m = vtk.vtkMatrix4x4()
    for i in range(3):
        for j, vec in enumerate((d * L, b * L, np.cross(b, d) * L, p0)):
            m.SetElement(i, j, vec[i])
    t = vtk.vtkTransform(); t.SetMatrix(m)
    f = vtk.vtkTransformPolyDataFilter(); f.SetTransform(t); f.SetInputConnection(s.GetOutputPort())
    mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(f.GetOutputPort())
    a = vtk.vtkActor(); a.SetMapper(mp); a.GetProperty().SetColor(*color)
    ren.AddActor(a)


def label(ren, xyz, text, color, size=30):
    t = vtk.vtkBillboardTextActor3D(); t.SetPosition(*xyz); t.SetInput(text)
    font(t.GetTextProperty(), size, True, color)
    t.GetTextProperty().SetJustificationToCentered(); t.GetTextProperty().SetBackgroundColor(1, 1, 1); t.GetTextProperty().SetBackgroundOpacity(.75)
    ren.AddActor(t)


def scene(path, actors, title, bar=None, view=(-.55, -1, .62), focus=(0, 0, 0), scale=1000, size=(2200, 1250), extra=None):
    ren = vtk.vtkRenderer(); ren.SetBackground(1, 1, 1)
    for a in actors:
        ren.AddActor(a)
    if extra:
        extra(ren)
    if bar:
        act, txt = bar
        b = vtk.vtkScalarBarActor(); b.SetLookupTable(act.GetMapper().GetLookupTable()); b.SetOrientationToHorizontal(); b.SetTitle(txt); b.SetNumberOfLabels(6)
        b.SetLabelFormat("%.0f" if "°C" in txt else "%.2f"); b.SetPosition(0.36, 0.03); b.SetWidth(0.5); b.SetHeight(0.09); b.UnconstrainedFontSizeOn()
        font(b.GetTitleTextProperty(), 30); font(b.GetLabelTextProperty(), 28)
        ren.AddViewProp(b)
    tx = vtk.vtkTextActor(); tx.SetInput(title); font(tx.GetTextProperty(), 40, True)
    tx.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport(); tx.SetPosition(0.02, 0.94)
    ren.AddViewProp(tx)
    w = vtk.vtkRenderWindow(); w.SetOffScreenRendering(1); w.SetMultiSamples(4); w.SetAlphaBitPlanes(1); w.SetSize(*size); w.AddRenderer(ren)
    ren.SetUseDepthPeeling(1); ren.SetMaximumNumberOfPeels(30); ren.SetOcclusionRatio(0.05)
    c = ren.GetActiveCamera()
    d = np.array(view, float) / np.linalg.norm(view)
    c.ParallelProjectionOn(); c.SetFocalPoint(*focus); c.SetPosition(*(np.array(focus) + d * 20 * scale)); c.SetViewUp(0, 0, 1); c.SetParallelScale(scale)
    ren.ResetCameraClippingRange()
    w.Render()
    g = vtk.vtkWindowToImageFilter(); g.SetInput(w); g.ReadFrontBufferOff()
    wr = vtk.vtkPNGWriter(); wr.SetFileName(path); wr.SetInputConnection(g.GetOutputPort()); wr.Write()


def box(x0, x1, y0, y1, z0, z1):
    b = vtk.vtkBox(); b.SetBounds(x0, x1, y0, y1, z0, z1)
    return b
