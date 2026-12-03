"""Vietnamese CFD report: HTML -> PDF with headless Edge.  Sections follow the three requirements of the skill:
software used, drawing -> 3D, principle -> CFD; then results, findings, QA, limits, decisions."""
import base64
import datetime
import io
import json
import os
import subprocess

CSS = """
@page { size: A4 landscape; margin: 11mm 13mm 12mm 13mm; }
body { font-family: Arial, sans-serif; font-size: 10.5pt; color: #1c2430; margin: 0; line-height: 1.38; }
section { page-break-after: always; } section:last-child { page-break-after: auto; }
h1 { font-size: 23pt; margin: 0 0 2mm; color: #16324f; } h2 { font-size: 15pt; margin: 0 0 3mm; color: #16324f; border-bottom: 1.2pt solid #16324f; padding-bottom: 1mm; }
h3 { font-size: 11.5pt; margin: 3mm 0 1mm; color: #16324f; }
figure { margin: 0 0 2mm; text-align: center; } figure img { max-width: 100%; max-height: 156mm; } figure.mid img { max-height: 116mm; } figure.wide img { max-height: 73mm; } figure.half img { max-height: 78mm; }
figcaption { font-size: 9.2pt; color: #47525f; margin-top: 1mm; }
table { border-collapse: collapse; width: 100%; font-size: 9.4pt; margin: 1mm 0 3mm; } th { background: #16324f; color: #fff; text-align: left; padding: 1.2mm 2mm; font-weight: 600; }
td { border-bottom: .5pt solid #c9d1da; padding: 1mm 2mm; vertical-align: top; } tr { page-break-inside: avoid; }
.qa td { padding: .5mm 2mm; } .qa td:nth-child(n+2) { white-space: nowrap; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 7mm; } .kpi { display: grid; grid-template-columns: repeat(5, 1fr); gap: 3mm; margin: 3mm 0; }
.kpi div { background: #eef2f6; padding: 2.5mm 3mm; border-radius: 1.5mm; } .kpi b { display: block; font-size: 14.5pt; color: #16324f; } .kpi span { font-size: 8.8pt; color: #47525f; }
.PASS { color: #1a7a3c; font-weight: 600; } .FAIL { color: #b3261e; font-weight: 700; } .WARN { color: #a35a00; font-weight: 600; }
.note { background: #fff4e0; border-left: 3pt solid #d98a00; padding: 2mm 3mm; margin: 2mm 0; } p { margin: 0 0 2mm; } ul { margin: 0 0 2mm; padding-left: 5mm; }
"""


class Rep:
    def __init__(self, out):
        self.out, self.n, self.S = os.path.abspath(out), 0, []

    def img(self, name, w=1900):
        from PIL import Image
        im = Image.open(os.path.join(self.out, name)).convert("RGB")
        if im.width > w:
            im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        b = io.BytesIO()
        im.save(b, "JPEG", quality=86)
        return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()

    def fig(self, name, cap, cls=""):
        if not os.path.exists(os.path.join(self.out, name)):
            return ""
        self.n += 1
        return '<figure class="%s"><img src="%s"><figcaption>Hình %d. %s</figcaption></figure>' % (cls, self.img(name), self.n, cap)

    @staticmethod
    def table(rows, head):
        return '<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % ("".join("<th>%s</th>" % c for c in head),
                                                                              "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows))

    def add(self, title, body):
        self.S.append("<section><h2>%s</h2>%s</section>" % (title, body))

    def pdf(self, edge, name, title):
        html = "<!doctype html><html lang=vi><head><meta charset=utf-8><title>%s</title><style>%s</style></head><body>%s</body></html>" % (title, CSS, "".join(self.S))
        hp, pp = os.path.join(self.out, "_r.html"), os.path.join(self.out, name)
        open(hp, "w", encoding="utf8").write(html)
        if os.path.exists(pp):
            try:
                os.remove(pp)
            except PermissionError:                       # the user has it open
                pp = pp[:-4] + datetime.datetime.now().strftime("_%H%M") + ".pdf"
        subprocess.run([edge, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--print-to-pdf=" + pp, "file:///" + hp.replace("\\", "/")], capture_output=True, timeout=180)
        os.remove(hp)
        print("report:", pp, os.path.getsize(pp) // 1024, "kB")
        return pp


def f(x, n=1):
    return "–" if x is None else f"{x:,.{n}f}".replace(",", " ").replace(".", ",")


def qa_table(rows):
    return "<div class=qa>%s</div>" % Rep.table([[a, b, c, '<span class="%s">%s</span>' % (d, d)] for a, b, c, d in rows], ["Kiểm tra", "Kết quả", "Giới hạn", ""])


def register_rows(spec, keys):
    out = []
    for k, v, t, r in spec.register:
        if any(k.startswith(q) for q in keys) and not isinstance(v, (list, dict)):
            out.append([k, f(v, 4).rstrip("0").rstrip(",") if isinstance(v, (int, float)) else str(v)[:60], t, r])
    return out


def decisions(spec):
    p = os.path.join(spec.root, "decisions.md")
    rows = [x.strip().strip("|").split("|") for x in open(p, encoding="utf-8") if x.startswith("|")] if os.path.exists(p) else []
    return [[c.strip() for c in r] for r in rows[2:] if len(r) >= 3]


def study_text(spec):
    p = os.path.join(spec.root, "output", "study.json")
    d = json.load(open(p)) if os.path.exists(p) else []
    return ("chưa làm (một lưới)." if len(d) < 2 else "; ".join("%s M ô: Q %s kW, U %s" % (f(x["cells"] / 1e6, 2), f(x["Q"] / 1e3), f(x.get("U"), 0)) for x in d) + ".")


def shell_tube(spec, r, figs3d, plans, env):
    R = Rep(os.path.join(spec.root, "output"))
    s, st, H = spec, spec.streams, r["hand"]
    t, h = st.tubes, st.shell
    bad = [q for q in r["qa"] if q[3] == "FAIL"]
    kp = [("%s MW" % f(r["Q"] / 1e6, 2), "công suất"), ("%s → %s" % (f(t.Tin, 0), f(r["Tc_out"])), "°C trong ống, %s → %s" % (t.inlet, t.outlet)), ("%s W/m²K" % f(r["U"], 0), "U theo mặt ngoài ống")]
    if r["single"]:
        kp.insert(1, ("%s → %s" % (f(h.Tin, 0), f(r["Th_out"])), "°C phía vỏ, %s → %s" % (h.inlet, h.outlet)))
        kp.append(("%s / %s kPa" % (f(r["dp_shell"] / 1e3), f(r["dp_tube"] / 1e3)), "tổn áp vỏ / ống"))
    R.S.append("<section><h1>%s – Báo cáo mô phỏng CFD</h1><p>OpenFOAM %s, hình học và kết quả trong FreeCAD · %s · <b>SƠ BỘ, không dùng để chế tạo.</b> Giả định gắn nhãn ASSUMPTION.%s</p><div class=kpi>%s</div>%s</section>" % (
        s.d.get("title") or s.d.name, os.path.basename(env.get("setvars", "")).replace("setvars_OF", "").replace(".bat", ""), datetime.date.today().strftime("%d/%m/%Y"),
        ' <span class="FAIL">%d kiểm tra KHÔNG ĐẠT – xem mục Kiểm tra.</span>' % len(bad) if bad else "", "".join("<div><b>%s</b><span>%s</span></div>" % q for q in kp),
        R.fig("3D_cutaway_tubewall.png", "Model 3D dựng từ bản vẽ, cắt 1/4, ống tô theo nhiệt độ thành tính từ CFD.", "mid")))
    pr = s.d.get("principle") or {}
    arr = r["arrangements"]
    nm = {"counter": "Counterflow thuần", "parallel": "Parallel", "1-2n": "1 pass vỏ, %d pass ống (thiết bị này)" % s.npass(), "isothermal": "Vỏ đẳng nhiệt"}
    R.add("1. Nguyên lý và bố trí dòng", "<div class=cols><div><p><b>Bố trí:</b> %s</p>%s<h3>So sánh bố trí với cùng UA của CFD (%s kW/K)</h3>%s</div><div><h3>Số liệu vận hành</h3>%s</div></div>" % (
        pr.get("arrangement", ""), "".join("<p>%s</p>" % q for q in pr.get("notes") or []), f(r["UA"] / 1e3), R.table([[nm.get(k, k), f(v["eff"], 3), f(v["Q"] / 1e6, 3)] for k, v in arr.items()], ["Bố trí", "ε", "Q (MW)"]),
        R.table(register_rows(s, ("streams", "wall")), ["Đại lượng", "Giá trị", "Phân loại", "Nguồn"])))
    mc = os.path.join(s.root, "model", "model_check.json")
    mc = json.load(open(mc, encoding="utf-8")) if os.path.exists(mc) else {}
    geo = [x for x in register_rows(s, ("geometry.shell", "geometry.tube", "geometry.tubesheet", "geometry.joint", "geometry.channel_l"))]
    conf = [[k, str(v)[:40], r_] for k, v, t_, r_ in s.register if t_ in ("CONFLICT", "TBD")]
    R.add("2. Bản vẽ và mô hình 3D", "<div class=cols><div><h3>Kích thước chính (mm)</h3>%s</div><div><h3>Mô hình FreeCAD</h3>%s<h3>Mâu thuẫn trên bản vẽ</h3>%s%s</div></div>" % (
        R.table(geo, ["Đại lượng", "Giá trị", "Phân loại", "Nguồn"]),
        R.table([["Số chi tiết", mc.get("parts", "–")], ["Chiều dài tổng (mm)", f(mc.get("overall_length_mm"), 0)], ["Khối lượng thép mô hình (kg)", f(mc.get("mass_steel_kg"), 0)], ["Chi tiết lỗi hình học", ", ".join(mc.get("invalid_parts") or []) or "không"],
                 ["Giao cắt", "; ".join(mc.get("interferences") or []) or "không"], ["Ống phải dời vào trong", mc.get("tubes_moved_inward", "–")]], ["", ""]),
        R.table(conf, ["Đại lượng", "Giá trị dùng", "Mâu thuẫn"]) if conf else "<p>Không ghi nhận.</p>",
        "<p>Toàn bộ số liệu và nguồn: <b>source_register.md</b>.</p>"))
    tot = sum(r["cells"].values())
    R.add("3. Mô hình số", R.fig("mesh.png", "Lưới: cam = phía vỏ, xanh = trong ống, xám = thành ống; ô lưới khớp 1-1 qua thành.", "half") + "<div class=cols><div>%s</div><div><ul>%s</ul></div></div>" % (
        R.table([[{"shell": "Phía vỏ", "tubes": "Trong ống + hai buồng đầu", "wall": "Thành ống"}[k], f(v, 0), f(r["mesh"][k]["volume_m3"], 4), "OK" if r["mesh"][k]["checkMesh"] else "lỗi"] for k, v in r["cells"].items()] + [["<b>Tổng</b>", "<b>%s</b>" % f(tot, 0), "", ""]], ["Vùng", "Số ô", "V (m³)", "checkMesh"]),
        "".join("<li>%s</li>" % q for q in (
            "Truyền nhiệt liên hợp (foamMultiRun), dừng, rối k-ω SST với hàm tường.", "Vận tốc bậc 2; năng lượng upwind bậc 1. Tính chất lưu chất không đổi, không có đối lưu tự nhiên.",
            "Vỉ ống, baffle, thanh, vỏ là tường đoạn nhiệt; bỏ khe hở lắp ghép; nozzle là mặt vào/ra đúng lưu lượng." if r["single"] else
            "Phía vỏ: điều kiện đối lưu h = %s W/m²K, T = %s °C (hơi ngưng hoặc môi trường đẳng nhiệt), không giải dòng vỏ." % (f(h.get("h"), 0), f(h.get("T"), 0))))))
    for n, title in figs3d[1:]:
        R.add("4. Kết quả 3D", R.fig(n, title))
    sh = [p for p in plans if "shell" in p]
    if sh:
        R.add("4. Kết quả: phía vỏ", "".join(R.fig(p, "Vận tốc và hướng dòng." if "_U_" in p else "Nhiệt độ.", "wide") for p in sh))
    rw = [p for p in plans if "row" in p]
    R.add("4. Kết quả: qua hàng ống", "".join(R.fig(p, "Nhiệt độ vỏ, thành ống và trong ống.", "wide") for p in rw))
    body = "<div class=cols><div>%s</div><div>%s" % (R.fig("T_profiles.png", "Nhiệt độ trung bình theo X.", "mid"), R.table(
        [["%d %s" % (p["p"], p["dir"]), p["tubes"], f(p["v"], 2), f(p["T_in"]), f(p["T_out"]), f(p["Q"] / 1e3, 0), f(p["h_i"], 0), "%s – %s %%" % (f(100 * p["flow_min"] - 100, 0), f(100 * p["flow_max"] - 100, 0))] for p in r["passes"]],
        ["Pass", "Ống", "v (m/s)", "T vào", "T ra", "Q (kW)", "h trong ống", "Lệch lưu lượng"]))
    if r["single"]:
        body += "<h3>Theo khoang baffle, từ trái sang phải</h3>" + R.table([["T (°C)"] + [f(x, 0) for x in r["bay_T"]], ["Q (kW)"] + [f(x / 1e3, 0) for x in r["bay_Q"]]], ["Khoang"] + [str(i + 1) for i in range(len(r["bay_T"]))])
        body += "<h3>Lưu lượng qua mặt phẳng baffle (kg/s)</h3>" + R.table([[i + 1, f(abs(b["net"]), 2), f(abs(b["window"]), 2), f(abs(b["leak"]), 2), f(abs(b["joint"]), 2)] for i, b in enumerate(r["baffles"])],
                                                                          ["Baffle", "Tổng", "Cửa", "Phía đối diện", "Qua khớp"])
    R.add("5. Theo pass và theo khoang", body + "</div></div>")
    fd = r["findings"]
    R.add("6. Phát hiện và so với tính tay", "<div class=cols><div><h3>Phát hiện</h3>%s</div><div>%s<p>Tính tay: Gnielinski (ống), Kern (vỏ), ε-NTU – để kiểm tra bậc độ lớn, không phải thiết kế.</p></div></div>" % (
        "<ul>%s</ul>" % "".join("<li>%s</li>" % q for q in fd) if fd else "<p>Không có phát hiện bất thường theo các luật tự động.</p>",
        R.table([["Công suất (MW)", f(r["Q"] / 1e6, 3), f(H["arr"][r["kind"]]["Q"] / 1e6, 3)]] + ([["T vỏ ra (°C)", f(r["Th_out"]), f(H["arr"][r["kind"]]["Th_out"])]] if r["single"] else []) +
                [["T ống ra (°C)", f(r["Tc_out"]), f(H["arr"][r["kind"]]["Tc_out"])], ["U (W/m²K)", f(r["U"], 0), f(H["U"], 0)]] + ([["h phía vỏ", f(r["h_o_mean"], 0), f(H["ho"], 0)]] if r["single"] else []) +
                [["h trong ống", f(r["h_i_mean"], 0), f(H["hi"], 0)], ["Ma sát trong ống (kPa)", "–", f(sum(p["dp"] for p in H["passes"]) / 1e3)]], ["", "CFD", "Tính tay"])))
    cj = os.path.join(s.root, "output", "cfdof.json")
    if os.path.exists(cj):
        c = json.load(open(cj))
        pc = lambda x, n: "%s %%" % f(abs(round(100 * x / n)), 0) if n else "–"  # noqa: E731
        ps = c.get("pressure") or {}
        a, b = ps.get("cht_split"), ps.get("cfdof_split")
        tb = R.table([[i + 1, pc(q["window"], q["net"]), pc(w["window"], w["net"]), pc(q["leak"], q["net"]), pc(w["leak"], w["net"]), pc(q["joint"], q["net"]), pc(w["joint"], w["net"])]
                      for i, (q, w) in enumerate(zip(r["baffles"], c["baffles"]))], ["Baffle", "Cửa: CHT", "CfdOF", "Phía đối diện: CHT", "CfdOF", "Qua khớp: CHT", "CfdOF"])
        td = R.table([[n, f(a[k], 0), f(b[k], 0)] for n, k in (("Nozzle vào", "inlet"), ("Bó ống và baffle", "bundle"), ("Nozzle ra", "outlet"))] + [["<b>Tổng</b>", f(r["dp_shell"], 0), f(c["dp"], 0)]],
                     ["Tổn áp phía vỏ (Pa)", "CHT", "CfdOF"]) if a and b else ""
        note = ""
        if a and b and a["outlet"] / r["dp_shell"] > 0.6:
            note = "<p>Cả hai bài đều cho phần lớn tổn áp phía vỏ ở cửa nozzle %s (%s %% và %s %%): dòng phải chui qua hàng ống ngoài cùng ngay trước cửa nozzle.</p>" % (
                st.shell.outlet, f(100 * a["outlet"] / r["dp_shell"], 0), f(100 * b["outlet"] / c["dp"], 0))
        R.add("7. Kiểm chứng chéo bằng CfdOF của FreeCAD", "<div class=cols><div>%s%s</div><div><p>Bài thứ hai, độc lập: chỉ dòng phía vỏ, bó ống là vùng xốp (công thức Jakob của CfdOF), baffle và khớp giữ nguyên hình, có thêm đoạn ống nozzle; "
              "lưới snappyHexMesh %s ô, porousSimpleFoam, chạy bằng script của CfdOF. CfdOF giải một lưu chất mỗi bài nên không có truyền nhiệt.</p>%s%s</div></div>" % (
                  R.fig("3D_cfdof_streamlines.png", "CfdOF: đường dòng phía vỏ, màu theo vận tốc."), R.fig("3D_cfdof_plane.png", "CfdOF: vận tốc tại mặt cắt giữa."), f(c["cells"], 0), tb, td + note))
    R.add("8. Kiểm tra kết quả" if os.path.exists(cj) else "7. Kiểm tra kết quả", "<div class=cols><div>%s</div><div>%s<h3>Giới hạn</h3><ul><li>Số liệu gắn nhãn ASSUMPTION không dùng để kết luận năng lực thiết bị.</li><li>%s</li><li>Upwind cho năng lượng làm mờ chênh nhiệt độ phía vỏ; hàm tường cho h sai cỡ ±20 – 30 %% (phán đoán kỹ thuật).</li></ul></div></div>" % (
        qa_table(r["qa"]), R.fig("convergence.png", "Lịch sử hội tụ.", "half"),
        "Khảo sát lưới: " + study_text(s)))
    dc = decisions(s)
    if dc:
        R.add(("9" if os.path.exists(cj) else "8") + ". Quyết định và bài học trong project", R.table(dc, ["Ngày", "Vấn đề", "Quyết định / cách sửa", "Ai"][:len(dc[0])]))
    return R.pdf(env["edge"], "%s_CFD_report.pdf" % s.d.name, s.d.get("title") or s.d.name)
