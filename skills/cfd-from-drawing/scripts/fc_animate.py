"""Moving flow inside the FreeCAD 3D view (GUI): comets run along the CFD pathlines with the true travel time.

FreeCAD MCP:  exec(compile(open(r"...fc_animate.py", encoding="utf-8").read(), "fm", "exec"), {"__name__": "__main__", "CFD_SPEC": r"...spec.json"})
or run output/anim/<name>_flow.FCMacro.  Needs output/anim/lines.npz + lines.json (cfd.py animate).
Uses the assembly document when it exists (the comets follow Control.Explode), else the active document.
The comets live in the scene graph only: nothing is written into the document.  Stop: close the panel, or run the macro again.
FreeCAD itself has no flow trajectories (checked 1.1.4: FEM post = fields, glyphs, plots; Assembly Simulation = joints).
"""
import json
import os
import time

import FreeCAD as App
import FreeCADGui as Gui
import numpy as np
from pivy import coin
from PySide import QtCore, QtGui

try:
    from PySide import QtWidgets
except ImportError:
    QtWidgets = QtGui

SPEC = globals().get("CFD_SPEC") or os.environ.get("CFD_SPEC")
ROOT = os.path.dirname(os.path.abspath(SPEC))
OUT = os.path.join(ROOT, "output")
SRC = globals().get("CFD_SOURCE") or ""                       # "" = two-stream CHT in the assembly, "cfdof" = the CfdOF field in <name>_CfdOF
TAG = "_" + SRC if SRC else ""
X = np.linspace(0, 1, 256)
POW = np.stack([np.ones_like(X), X, X ** 2, X ** 3, X ** 4, X ** 5])
TURBO = np.clip(np.stack([np.dot(c, POW) for c in ((0.13572138, 4.61539260, -42.66032258, 132.13108234, -152.94239396, 59.28637943),
                                                   (0.09140261, 2.19418839, 4.84296658, -14.18503333, 4.27729857, 2.82956604),
                                                   (0.10667330, 12.64194608, -60.58204836, 110.36276771, -89.90310912, 27.34824973))], 1), 0, 1)


K = 4                                                          # points per comet: the tail follows the curved path instead of cutting corners


class Stream:
    """particles of one stream: positions come from np.interp on one long (line offset + time) axis"""

    def __init__(self, z, s, T, n_target):
        k = s["name"]
        self.s, self.P, t, self.T, n = s, z[k + "_p"].astype(float), z[k + "_t"].astype(float), z[k + "_T"].astype(float), z[k + "_n"]
        self.rng = T
        start = np.concatenate([[0], np.cumsum(n)[:-1]])
        dur = t[start + n - 1]
        base = np.concatenate([[0], np.cumsum(dur + 1.0)[:-1]])
        line = np.repeat(np.arange(len(n)), n)
        self.key = base[line] + t
        seg = np.linalg.norm(np.diff(self.P, axis=0), axis=1)
        seg[start[1:] - 1] = 0
        length = np.add.reduceat(np.concatenate([seg, [0]]), start)
        m = np.maximum(1, np.round(length / length.sum() * n_target)).astype(int)
        rng = np.random.default_rng(5)
        self.dur = np.repeat(dur, m)
        self.base = np.repeat(base, m)
        ph = np.repeat(rng.random(len(n)), m)
        j = np.concatenate([np.arange(q) for q in m])
        self.off = np.mod(ph + j / np.repeat(m, m), 1.0) * self.dur
        self.N = len(self.off)
        self.tail = 0.30 * s["period"]
        self.sep = coin.SoSeparator()
        self.sw = coin.SoSwitch()
        self.sw.whichChild = coin.SO_SWITCH_ALL
        self.tr = coin.SoTranslation()
        lm = coin.SoLightModel(); lm.model = coin.SoLightModel.BASE_COLOR
        pk = coin.SoPickStyle(); pk.style = coin.SoPickStyle.UNPICKABLE
        self.ds = coin.SoDrawStyle(); self.ds.lineWidth = 2.5; self.ds.pointSize = 3
        mb = coin.SoMaterialBinding(); mb.value = coin.SoMaterialBinding.PER_VERTEX
        self.col = coin.SoBaseColor()
        self.co = coin.SoCoordinate3()
        self.ls = coin.SoLineSet(); self.ls.numVertices.setValues(0, self.N, [K] * self.N)
        self.mb2 = coin.SoMaterialBinding(); self.mb2.value = coin.SoMaterialBinding.PER_VERTEX
        self.col2 = coin.SoBaseColor()
        self.co2 = coin.SoCoordinate3()
        self.ps = coin.SoPointSet()
        for q in (self.tr, lm, pk, self.ds, mb, self.col, self.co, self.ls, self.mb2, self.col2, self.co2, self.ps):
            self.sep.addChild(q)
        self.sw.addChild(self.sep)

    def at(self, tau):
        k = self.base + tau
        return np.stack([np.interp(k, self.key, self.P[:, i]) for i in range(3)], 1), np.interp(k, self.key, self.T)

    def update(self, tm):
        tau = np.mod(self.off + tm, self.dur)
        lo, hi = self.rng
        q = np.empty((K * self.N, 3))
        c = np.empty((K * self.N, 3))
        for m in range(K):                                     # m = 0 tail end ... K - 1 head
            b, Tb = self.at(np.maximum(tau - self.tail * (1 - m / (K - 1)), 0))
            ci = TURBO[np.clip((Tb - lo) / (hi - lo) * 255, 0, 255).astype(int)]
            w = 0.45 * (1 - m / (K - 1))
            q[m::K], c[m::K] = b, ci * (1 - w) + w             # pale tail, full colour head
        self.co.point.setValues(0, K * self.N, q.tolist())
        self.col.rgb.setValues(0, K * self.N, c.tolist())
        self.co2.point.setValues(0, self.N, b.tolist())
        self.col2.rgb.setValues(0, self.N, ci.tolist())


class Flow(QtCore.QObject):
    def __init__(self):
        super().__init__()
        self.meta = json.load(open(os.path.join(OUT, "anim", "lines%s.json" % TAG), encoding="utf-8"))
        z = np.load(os.path.join(OUT, "anim", "lines%s.npz" % TAG))
        dn = self.meta["name"].replace("-", "_").replace(" ", "_") + ("_CfdOF" if SRC == "cfdof" else "_CFD_assembly")
        fn = os.path.join(OUT, dn + ".FCStd")
        if dn in App.listDocuments():
            self.doc = App.getDocument(dn)
        elif os.path.exists(fn):
            self.doc = App.openDocument(fn)
        else:
            self.doc = App.ActiveDocument
        App.setActiveDocument(self.doc.Name)
        Gui.setActiveDocument(self.doc.Name)
        self.view = Gui.getDocument(self.doc.Name).activeView()
        self.ctl = self.doc.getObject("Control")
        # the solid-looking stream pieces would hide the comets
        self.hidden = []
        for o in self.doc.Objects:
            if (o.isDerivedFrom("Mesh::Feature") and not o.Label.startswith("Thang")) or o.TypeId == "Fem::FemPostPipeline" or o.Name.startswith("GroundedJoint"):
                if o.Visibility:
                    self.hidden.append(o.Name)
                    o.Visibility = False
        n = {0: 1200, 1: 1700}
        self.st = [Stream(z, s, self.meta["T"], n.get(i, 1500)) for i, s in enumerate(self.meta["streams"])]
        self.root = coin.SoSeparator()
        for s in self.st:
            self.root.addChild(s.sw)
        self.view.getSceneGraph().addChild(self.root)
        self.tm, self.speed, self.run, self.last = 0.0, 1.0, True, time.perf_counter()
        self.panel()
        # single-shot and adaptive: a fixed 40 ms timer was shorter than one redraw (56 ms), which starved the event loop and the MCP channel
        self.cost = 0.05
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        if not globals().get("CFD_NO_TIMER"):
            self.timer.start(40)

    def panel(self):
        W = QtWidgets
        self.dock = W.QDockWidget("Dòng chảy CFD - " + self.meta["name"], Gui.getMainWindow())
        self.dock.setObjectName("CFDFlowPanel")
        w = W.QWidget()
        L = W.QVBoxLayout(w)
        self.bt = W.QPushButton("Dừng")
        self.bt.clicked.connect(self.toggle)
        L.addWidget(self.bt)
        self.lb = W.QLabel("Tốc độ: 1,00× thời gian thực")
        L.addWidget(self.lb)
        sl = W.QSlider(QtCore.Qt.Horizontal); sl.setRange(0, 300); sl.setValue(100); sl.valueChanged.connect(self.set_speed)
        L.addWidget(sl)
        for s in self.st:
            c = W.QCheckBox(s.s["label"]); c.setChecked(True)
            c.toggled.connect(lambda v, q=s: setattr(q.sw, "whichChild", coin.SO_SWITCH_ALL if v else coin.SO_SWITCH_NONE))
            L.addWidget(c)
        if self.ctl:
            for k, t in (("Explode", "Tách rời assembly"),):
                L.addWidget(W.QLabel(t))
                e = W.QSlider(QtCore.Qt.Horizontal); e.setRange(0, 100); e.setValue(int(100 * getattr(self.ctl, k)))
                e.valueChanged.connect(lambda v, q=k: self.set_ctl(q, v / 100.0))
                L.addWidget(e)
        b = W.QPushButton("Đóng hoạt cảnh")
        b.clicked.connect(self.stop)
        L.addWidget(b)
        L.addStretch(1)
        self.dock.setWidget(w)
        Gui.getMainWindow().addDockWidget(QtCore.Qt.RightDockWidgetArea, self.dock)
        self.dock.show()

    def toggle(self):
        self.run = not self.run
        self.bt.setText("Dừng" if self.run else "Chạy")

    def set_speed(self, v):
        self.speed = v / 100.0
        self.lb.setText(("Tốc độ: %.2f× thời gian thực" % self.speed).replace(".", ","))

    def set_ctl(self, k, v):
        setattr(self.ctl, k, v)
        self.doc.recompute()
        self.place()

    def place(self):
        e = self.ctl.Explode if self.ctl else 0.0
        for s in self.st:
            o = self.meta["parts"].get(s.s["part"], [0, 0, 0])
            s.tr.translation.setValue(*[float(x) * e for x in o])

    def step(self, dt):
        self.tm += dt
        for s in self.st:
            if s.sw.whichChild.getValue() != coin.SO_SWITCH_NONE:
                s.update(self.tm)

    def tick(self):
        now = time.perf_counter()
        gap = now - self.last
        dt, self.last = min(0.25, gap), now
        try:
            if self.run:
                self.step(dt * self.speed)
        except Exception as ex:                                # the view was closed
            App.Console.PrintWarning("CFD flow stopped: %s\n" % ex)
            self.stop()
            return
        self.cost = 0.8 * self.cost + 0.2 * (time.perf_counter() - now)
        self.timer.start(int(1000 * max(0.035, 1.5 * self.cost)))          # idle time for redraw, mouse and MCP

    def record(self, folder, seconds=6.0, fps=20, size=(1600, 1000), explode=False):
        """PNG frames of this FreeCAD view (cfd.py encode turns them into <name>_freecad.mp4)"""
        os.makedirs(folder, exist_ok=True)
        for q in os.listdir(folder):
            os.remove(os.path.join(folder, q))
        was, self.run = self.run, False
        N = int(seconds * fps)
        self.view.setCameraType("Orthographic")
        self.view.viewIsometric()
        if explode and self.ctl:
            self.set_ctl("Explode", 1.0)
            self.view.fitAll()
            self.set_ctl("Explode", 0.0)
        else:
            self.view.fitAll()
        for i in range(N):
            u = i / N
            if explode and self.ctl and 0.35 < u < 0.75 and i % 2 == 0:
                x = min(1.0, (u - 0.35) / 0.3)
                self.set_ctl("Explode", x * x * (3 - 2 * x))
            self.step(self.speed / fps)
            Gui.updateGui()
            self.view.saveImage(os.path.join(folder, "f%04d.png" % i), size[0], size[1], "White")
        if explode and self.ctl:
            self.set_ctl("Explode", 0.0)
        self.run = was
        return N

    def stop(self):
        try:
            self.timer.stop()
            self.view.getSceneGraph().removeChild(self.root)
            for n in self.hidden:
                o = self.doc.getObject(n)
                if o:
                    o.Visibility = True
        except Exception:
            pass
        self.dock.close()
        Gui.getMainWindow().removeDockWidget(self.dock)
        if getattr(App, "CFD_FLOW", None) is self:
            App.CFD_FLOW = None


old = getattr(App, "CFD_FLOW", None)
if old:
    old.stop()
App.CFD_FLOW = Flow()
App.CFD_FLOW.place()
App.CFD_FLOW.step(0.01)
print(json.dumps(dict(document=App.CFD_FLOW.doc.Name, streams=[(s.s["name"], s.N) for s in App.CFD_FLOW.st])))
