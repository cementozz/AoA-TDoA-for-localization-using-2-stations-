"""
Main GUI window.

Layout
------
  left   : controls (receiver, phone link, calibration, radio, processing, simulator, event log)
  middle : big angle read-out, direction display, numeric signal information
  right  : four live plots
             1. spectrum of both channels (detected signal marked)
             2. spatial spectrum (MUSIC and Bartlett) vs. angle
             3. angle history (averaged + single packets)
             4. packet phasor diagram (calibrated phase differences on the unit circle)

Keyboard: Space = start/stop, C = calibrate, Esc = cancel calibration.

The same engine is also served to a phone (doa_app/remote.py): commands from the phone are
queued and executed here in the Qt thread, so the window and the phone always agree.
"""

from __future__ import annotations

import time
import traceback

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from .. import remote
from ..config import Config
from ..engine import DoAEngine
from ..guide import TestGuide, guide_handlers
from . import theme as T
from .compass import CompassWidget

GUI_FIELDS = ("source", "tx_freq_hz", "tone_offset_hz", "gain_reduction_db", "lna_state",
              "antenna_spacing_m", "invert_angle", "signal_bw_hz", "avg_packets",
              "min_snr_db", "min_coherence")

COL_OK, COL_WARN, COL_BAD, COL_BUSY = T.GOOD, T.FAIR, T.BAD, T.ACCENT


def _dspin(lo, hi, val, dec=3, step=0.1, suffix=""):
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    if suffix:
        s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


def _ispin(lo, hi, val, suffix=""):
    s = QtWidgets.QSpinBox()
    s.setRange(lo, hi)
    s.setValue(val)
    if suffix:
        s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


def _muted(text, size=None):
    lab = QtWidgets.QLabel(text)
    lab.setObjectName("muted")
    lab.setWordWrap(True)
    if size:
        lab.setStyleSheet(f"font-size: {size}pt;")
    return lab


def _style_plot(p, title):
    p.setTitle(f"<span style='color:{T.MUTED}; font-size:9pt'>{title}</span>")
    p.showGrid(x=True, y=True, alpha=0.12)
    for ax in ("left", "bottom"):
        p.getAxis(ax).setPen(pg.mkPen(T.LINE))
        p.getAxis(ax).setTextPen(pg.mkPen(T.PLOT_FG))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.engine = DoAEngine(cfg)
        self.setWindowTitle("DoA - RSPduo two-antenna Angle-of-Arrival")
        self.resize(1640, 960)
        # antialias off: anti-aliased 4096-point curves are very slow to draw
        pg.setConfigOptions(antialias=False, background=T.PLOT_BG, foreground=T.PLOT_FG)

        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        split.setContentsMargins(8, 8, 8, 8)
        self.setCentralWidget(split)
        scroll = QtWidgets.QScrollArea()
        controls = self._build_controls()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        left_w = max(380, controls.minimumSizeHint().width() + 18)   # + vertical scroll bar
        scroll.setMinimumWidth(left_w)
        split.addWidget(scroll)
        mid = QtWidgets.QScrollArea()              # scrolls instead of overlapping on small screens
        mid.setWidget(self._build_readout())
        mid.setWidgetResizable(True)
        mid.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        mid.setMinimumWidth(400)
        split.addWidget(mid)
        split.addWidget(self._build_plots())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 0)
        split.setStretchFactor(2, 1)
        split.setSizes([left_w, 420, 1640 - left_w - 420])

        # ---- phone link ----------------------------------------------------
        self.cmdq = remote.CommandQueue()
        self.web = None
        # guided lab test (driven from the phone; calibration goes through the GUI path)
        self.guide = TestGuide(self.engine, cfg, calibrate_fn=self._remote_calibrate,
                               set_sim_fn=lambda a: self.sl_sim.setValue(int(round(a))))
        if cfg.web_enabled:
            self._start_web()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(int(1000 / max(1.0, cfg.update_rate_hz)))

        # Keyboard: Space = start/stop, C = calibrate, Esc = cancel calibration.
        # Implemented as an application-wide event filter (not QShortcut) because spin
        # boxes, combo boxes and buttons with keyboard focus swallow the Space key.
        self._hotkeys = {QtCore.Qt.Key_Space: self._toggle_run,
                         QtCore.Qt.Key_C: self._calibrate,
                         QtCore.Qt.Key_Escape: self._cancel_cal}
        QtWidgets.QApplication.instance().installEventFilter(self)
        self._update_lambda_label()
        self._set_run_button(False)
        self._log_events()
        self._refresh_cal_status()

    # ================================================================== #
    # UI construction
    # ================================================================== #
    def _build_controls(self):
        cfg = self.cfg
        panel = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(panel)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(4)

        # --- source / run --------------------------------------------------
        g = QtWidgets.QGroupBox("RECEIVER")
        f = QtWidgets.QFormLayout(g)
        self.cb_source = QtWidgets.QComboBox()
        self.cb_source.addItem("SDRplay RSPduo (Dual-Tuner)", "rspduo")
        self.cb_source.addItem("Simulator (no hardware)", "simulator")
        self.cb_source.setCurrentIndex(0 if cfg.source == "rspduo" else 1)
        f.addRow("Source", self.cb_source)
        self.btn_run = QtWidgets.QPushButton()
        self.btn_run.setObjectName("runBtn")
        self.btn_run.setMinimumHeight(44)
        self.btn_run.clicked.connect(lambda: self._toggle_run())
        f.addRow(self.btn_run)
        self.lbl_device = _muted("-")
        f.addRow("Device", self.lbl_device)
        v.addWidget(g)

        # --- simulator ----------------------------------------------------
        self.g_sim = QtWidgets.QGroupBox("SIMULATOR - TRUE TRANSMITTER ANGLE")
        f = QtWidgets.QFormLayout(self.g_sim)
        self.sl_sim = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sl_sim.setRange(-90, 90)
        self.sl_sim.setValue(int(cfg.sim_angle_deg))
        self.lbl_sim = QtWidgets.QLabel(f"{cfg.sim_angle_deg:+.0f}°")
        self.lbl_sim.setMinimumWidth(40)
        self.sl_sim.valueChanged.connect(self._on_sim_angle)
        f.addRow(self.lbl_sim, self.sl_sim)
        v.addWidget(self.g_sim)
        self.cb_source.currentIndexChanged.connect(self._on_source_changed)
        self._on_source_changed()

        # --- calibration --------------------------------------------------
        g = QtWidgets.QGroupBox("CALIBRATION (ZERO-DEGREE REFERENCE)")
        vv = QtWidgets.QVBoxLayout(g)
        self.lbl_cal = QtWidgets.QLabel()
        self.lbl_cal.setWordWrap(True)
        vv.addWidget(self.lbl_cal)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(QtWidgets.QLabel("Reference angle"))
        self.sp_ref = _dspin(-89, 89, 0.0, 1, 1, "°")
        self.sp_ref.setToolTip("Angle at which the transmitter is placed during calibration "
                               "(0° = broadside, equidistant from both antennas).")
        h.addWidget(self.sp_ref)
        vv.addLayout(h)
        self.btn_cal = QtWidgets.QPushButton("Calibrate  [C]")
        self.btn_cal.setObjectName("calBtn")
        self.btn_cal.setMinimumHeight(38)
        self.btn_cal.clicked.connect(lambda: self._calibrate())
        vv.addWidget(self.btn_cal)
        self.pb_cal = QtWidgets.QProgressBar()
        self.pb_cal.setRange(0, 100)
        self.pb_cal.setValue(0)
        vv.addWidget(self.pb_cal)
        h = QtWidgets.QHBoxLayout()
        b = QtWidgets.QPushButton("Keep saved")
        b.setToolTip("The transmitter is at 0° and the display reads ~0°: keep the saved calibration.")
        b.clicked.connect(lambda: (self.engine.confirm_calibration(), self._refresh_cal_status()))
        h.addWidget(b)
        b = QtWidgets.QPushButton("Clear")
        b.clicked.connect(lambda: (self.engine.clear_calibration(), self._refresh_cal_status()))
        h.addWidget(b)
        vv.addLayout(h)
        v.addWidget(g)

        # --- phone --------------------------------------------------------
        g = QtWidgets.QGroupBox("PHONE REMOTE")
        vv = QtWidgets.QVBoxLayout(g)
        h = QtWidgets.QHBoxLayout()
        self.lbl_qr = QtWidgets.QLabel()
        self.lbl_qr.setFixedSize(132, 132)
        self.lbl_qr.setAlignment(QtCore.Qt.AlignCenter)
        h.addWidget(self.lbl_qr)
        right = QtWidgets.QVBoxLayout()
        self.lbl_phone = _muted("Phone interface off (web_enabled = false in config.json)")
        right.addWidget(self.lbl_phone)
        self.lbl_phone_clients = _muted("")
        right.addWidget(self.lbl_phone_clients)
        right.addStretch(1)
        h.addLayout(right, 1)
        vv.addLayout(h)
        # URL(s) on their own lines below: a long URL cannot wrap and would widen the panel
        self.lbl_phone_url = QtWidgets.QLabel("")
        self.lbl_phone_url.setTextFormat(QtCore.Qt.RichText)
        self.lbl_phone_url.setOpenExternalLinks(True)
        self.lbl_phone_url.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
        self.lbl_phone_url.setStyleSheet("font-size: 8.5pt;")
        self.lbl_phone_url.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        vv.addWidget(self.lbl_phone_url)
        v.addWidget(g)

        # --- radio --------------------------------------------------------
        g = QtWidgets.QGroupBox("RADIO / ARRAY")
        f = QtWidgets.QFormLayout(g)
        self.sp_freq = _dspin(1, 2000, cfg.tx_freq_hz / 1e6, 4, 0.025, " MHz")
        self.sp_freq.valueChanged.connect(self._on_freq)
        f.addRow("TX frequency", self.sp_freq)
        self.sp_offset = _dspin(-500, 500, cfg.tone_offset_hz / 1e3, 1, 5, " kHz")
        self.sp_offset.setToolTip("The SDR is tuned this much below the TX carrier, so the signal "
                                  "appears at +offset in baseband (away from 0 Hz).")
        self.sp_offset.valueChanged.connect(self._on_freq)
        f.addRow("Tone offset", self.sp_offset)
        self.sp_grdb = _ispin(20, 59, cfg.gain_reduction_db, " dB")
        self.sp_lna = _ispin(0, 9, cfg.lna_state)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.sp_grdb)
        h.addWidget(QtWidgets.QLabel("LNA"))
        h.addWidget(self.sp_lna)
        f.addRow("IF gain red.", h)
        btn_gain = QtWidgets.QPushButton("Apply gain")
        btn_gain.clicked.connect(self._on_gain)
        f.addRow(btn_gain)
        self.sp_spacing = _dspin(10, 2000, cfg.spacing_m * 1000, 1, 0.5, " mm")
        self.sp_spacing.valueChanged.connect(self._on_spacing)
        f.addRow("Antenna spacing", self.sp_spacing)
        self.lbl_lambda = _muted("", 8.5)
        f.addRow("", self.lbl_lambda)
        btn_half = QtWidgets.QPushButton("Set spacing = λ/2")
        btn_half.clicked.connect(self._set_half_lambda)
        f.addRow(btn_half)
        self.chk_invert = QtWidgets.QCheckBox("Invert angle sign (swap ANT1/ANT2)")
        self.chk_invert.setChecked(cfg.invert_angle)
        self.chk_invert.toggled.connect(lambda b: setattr(self.cfg, "invert_angle", b))
        f.addRow(self.chk_invert)
        v.addWidget(g)

        # --- processing ---------------------------------------------------
        g = QtWidgets.QGroupBox("PROCESSING")
        f = QtWidgets.QFormLayout(g)
        self.cb_sig = QtWidgets.QComboBox()
        self.cb_sig.addItem("LoRa BW125 (150 kHz)", 150e3)
        self.cb_sig.addItem("CW carrier (2 kHz)", 2e3)
        self.cb_sig.setCurrentIndex(1 if cfg.signal_bw_hz < 50e3 else 0)
        self.cb_sig.currentIndexChanged.connect(
            lambda i: setattr(self.cfg, "signal_bw_hz", float(self.cb_sig.itemData(i))))
        f.addRow("Signal type", self.cb_sig)
        self.sp_avg = _ispin(1, 30, int(cfg.avg_packets), " packets")
        self.sp_avg.setToolTip("The angle is a robust average over this many recent packets.\n"
                               "Packets disturbed by people walking past are rejected as outliers.\n"
                               "More = steadier but slower to follow a moving transmitter.")
        self.sp_avg.valueChanged.connect(lambda x: setattr(self.cfg, "avg_packets", int(x)))
        f.addRow("Average over", self.sp_avg)
        self.sp_snr = _dspin(0, 60, cfg.min_snr_db, 1, 1, " dB")
        self.sp_snr.valueChanged.connect(lambda x: setattr(self.cfg, "min_snr_db", x))
        f.addRow("Min. SNR", self.sp_snr)
        self.sp_coh = _dspin(0, 1, cfg.min_coherence, 2, 0.05)
        self.sp_coh.valueChanged.connect(lambda x: setattr(self.cfg, "min_coherence", x))
        f.addRow("Min. coherence", self.sp_coh)
        v.addWidget(g)

        # --- log -----------------------------------------------------------
        g = QtWidgets.QGroupBox("EVENT LOG")
        vv = QtWidgets.QVBoxLayout(g)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setMinimumHeight(140)
        vv.addWidget(self.log)
        v.addWidget(g, 1)
        return panel

    def _build_readout(self):
        w = QtWidgets.QFrame()
        w.setObjectName("card")
        w.setMinimumWidth(380)
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(14, 12, 14, 12)
        t = _muted("ANGLE OF ARRIVAL")
        t.setAlignment(QtCore.Qt.AlignCenter)
        t.setStyleSheet("font-size: 9pt; font-weight: 600; letter-spacing: 2px;")
        v.addWidget(t)
        self.lbl_angle = QtWidgets.QLabel("---")
        self.lbl_angle.setAlignment(QtCore.Qt.AlignCenter)
        v.addWidget(self.lbl_angle)
        self._angle_style(T.MUTED)
        self.lbl_badge = QtWidgets.QLabel("IDLE")
        self.lbl_badge.setAlignment(QtCore.Qt.AlignCenter)
        hb = QtWidgets.QHBoxLayout()
        hb.addStretch(1)
        hb.addWidget(self.lbl_badge)
        hb.addStretch(1)
        v.addLayout(hb)
        self._badge("IDLE", T.MUTED)
        self.lbl_state = QtWidgets.QLabel("Stopped")
        self.lbl_state.setAlignment(QtCore.Qt.AlignCenter)
        self.lbl_state.setWordWrap(True)
        self.lbl_state.setMinimumHeight(40)
        self.lbl_state.setStyleSheet("font-size: 9pt;")
        v.addWidget(self.lbl_state)
        self.compass = CompassWidget()
        self.compass.setMinimumSize(260, 260)
        v.addWidget(self.compass, 1)
        legend = _muted("① solid = front · ② dashed = back (mirror) · red ring = MUSIC · + toward ANT 2", 8)
        legend.setAlignment(QtCore.Qt.AlignCenter)
        v.addWidget(legend)

        # candidate tiles
        h = QtWidgets.QHBoxLayout()
        self.tile_c1 = self._tile("① FRONT CANDIDATE")
        self.tile_c2 = self._tile("② BACK CANDIDATE")
        h.addWidget(self.tile_c1[0])
        h.addWidget(self.tile_c2[0])
        v.addLayout(h)

        grid = QtWidgets.QGridLayout()
        grid.setVerticalSpacing(3)
        grid.setContentsMargins(4, 8, 4, 0)
        self.info = {}
        rows = [("snr", "SNR"), ("coh", "Coherence |γ|"), ("dphi_raw", "Δφ raw (B−A)"),
                ("dphi_cal", "Δφ calibrated"), ("music", "MUSIC peak"), ("amp", "|B| / |A|"),
                ("tone", "TX frequency (measured)"), ("rate", "Sample rate"),
                ("sync", "A/B alignment"), ("ovl", "ADC overload")]
        for i, (k, name) in enumerate(rows):
            grid.addWidget(_muted(name), i, 0)
            lab = QtWidgets.QLabel("-")
            lab.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            lab.setStyleSheet("font-family: Consolas, monospace;")
            grid.addWidget(lab, i, 1)
            self.info[k] = lab
        v.addLayout(grid)
        return w

    def _tile(self, title):
        fr = QtWidgets.QFrame()
        fr.setStyleSheet(f"QFrame {{ background: {T.CARD2}; border-radius: 10px; }}")
        vv = QtWidgets.QVBoxLayout(fr)
        vv.setContentsMargins(8, 6, 8, 6)
        vv.setSpacing(0)
        a = _muted(title, 7.5)
        a.setAlignment(QtCore.Qt.AlignCenter)
        b = QtWidgets.QLabel("--")
        b.setAlignment(QtCore.Qt.AlignCenter)
        b.setStyleSheet("font-size: 17pt; font-weight: 700;")
        vv.addWidget(a)
        vv.addWidget(b)
        return fr, b

    def _angle_style(self, col):
        self.lbl_angle.setStyleSheet(f"font-size: 54pt; font-weight: 700; color: {col};")

    def _badge(self, text, col):
        self.lbl_badge.setText(text)
        self.lbl_badge.setStyleSheet(f"color: {col}; background: {T.CARD2}; border-radius: 9px; "
                                     "padding: 2px 12px; font-size: 8.5pt; font-weight: 700; "
                                     "letter-spacing: 1px;")

    def _build_plots(self):
        gl = pg.GraphicsLayoutWidget()
        gl.setMinimumWidth(500)
        # 1 spectrum
        self.p_spec = gl.addPlot()
        _style_plot(self.p_spec, "Spectrum (both channels)")
        self.p_spec.setLabel("bottom", "Frequency offset", "Hz")
        self.p_spec.setLabel("left", "Power", "dBFS")
        self.p_spec.addLegend(offset=(5, 5), labelTextColor=T.PLOT_FG)
        self.p_spec.setDownsampling(auto=True, mode="peak")   # draw ~1 point per pixel
        self.p_spec.setClipToView(True)
        self.c_spec_a = self.p_spec.plot(pen=pg.mkPen(T.COL_A, width=1), name="ANT 1 / Tuner A")
        self.c_spec_b = self.p_spec.plot(pen=pg.mkPen(T.COL_B, width=1), name="ANT 2 / Tuner B")
        self.l_peak = pg.InfiniteLine(angle=90, pen=pg.mkPen(T.GOOD, style=QtCore.Qt.DashLine))
        self.p_spec.addItem(self.l_peak)
        self.r_search = pg.LinearRegionItem(movable=False, brush=(63, 167, 255, 22))
        for ln in self.r_search.lines:
            ln.setPen(pg.mkPen((63, 167, 255, 60)))
        self.p_spec.addItem(self.r_search)
        # 2 spatial spectrum
        self.p_ss = gl.addPlot()
        _style_plot(self.p_ss, "Spatial spectrum")
        self.p_ss.setLabel("bottom", "Angle", "deg")
        self.p_ss.setLabel("left", "dB")
        self.p_ss.addLegend(offset=(5, 5), labelTextColor=T.PLOT_FG)
        self.c_music = self.p_ss.plot(pen=pg.mkPen(T.BAD, width=2), name="MUSIC")
        self.c_bart = self.p_ss.plot(pen=pg.mkPen(T.ACCENT, width=2), name="Bartlett")
        self.l_est = pg.InfiniteLine(angle=90, pen=pg.mkPen(T.GOOD, width=2))
        self.p_ss.addItem(self.l_est)
        self.p_ss.setXRange(-90, 90)
        self.p_ss.setYRange(-40, 2)
        gl.nextRow()
        # 3 history
        self.p_hist = gl.addPlot()
        _style_plot(self.p_hist, "History: averaged angle (green), single packets (grey)")
        self.p_hist.setLabel("bottom", "Time", "s")
        self.p_hist.setLabel("left", "deg")
        self.p_hist.setYRange(-90, 90)
        self.c_hist_phi = self.p_hist.plot(pen=None, symbol="o", symbolSize=6,
                                           symbolBrush=(139, 155, 171, 160), symbolPen=None)
        self.c_hist_ang = self.p_hist.plot(pen=pg.mkPen(T.GOOD, width=2), symbol="o", symbolSize=5,
                                           symbolBrush=T.GOOD, symbolPen=None)
        # 4 phasors
        self.p_ph = gl.addPlot()
        _style_plot(self.p_ph, "Packets Δφ (calibrated, up = 0°; × = outlier)")
        self.p_ph.setAspectLocked(True)
        self.p_ph.setXRange(-1.2, 1.2)
        self.p_ph.setYRange(-1.2, 1.2)
        th = np.linspace(0, 2 * np.pi, 200)
        self.p_ph.plot(np.cos(th), np.sin(th), pen=pg.mkPen(T.LINE, width=1))
        # the physically possible range (+/- k*d) is marked on the circle
        self.c_range = self.p_ph.plot(pen=pg.mkPen((46, 204, 113, 90), width=4))
        self.c_ph = self.p_ph.plot(pen=None, symbol="o", symbolSize=10,
                                   symbolBrush=(63, 167, 255, 210), symbolPen=None)
        self.c_ph_out = self.p_ph.plot(pen=None, symbol="x", symbolSize=10,
                                       symbolBrush=(139, 155, 171), symbolPen=pg.mkPen((139, 155, 171), width=2))
        self.c_ph_mean = self.p_ph.plot(pen=pg.mkPen(T.BAD, width=3))
        self.p_ph.setLabel("bottom", "sin Δφ  (+ = toward ANT 2)")
        return gl

    # ================================================================== #
    # Phone link
    # ================================================================== #
    def _start_web(self):
        handlers = {
            "start": lambda _: self._remote_run(True),
            "stop": lambda _: self._remote_run(False),
            "calibrate": self._remote_calibrate,
            "cancel": lambda _: (self._cancel_cal(), "calibration cancelled")[1],
            "confirm": lambda _: (self.engine.confirm_calibration(), self._refresh_cal_status(),
                                  "saved calibration confirmed")[2],
            "clear": lambda _: (self.engine.clear_calibration(), self._refresh_cal_status(),
                                "calibration cleared")[2],
            "source": self._remote_source,
            "sim_angle": lambda v: (self.sl_sim.setValue(int(round(float(v)))),
                                    f"simulator angle {self.cfg.sim_angle_deg:+.0f}°")[1],
            "avg": lambda v: (self.sp_avg.setValue(int(v)),
                              f"averaging over {self.cfg.avg_packets} packets")[1],
        }
        handlers.update(guide_handlers(self.guide))
        try:
            self.web = remote.RemoteServer(self.cfg, remote.state_with_guide(self.engine, self.guide), handlers,
                                           self.cmdq.dispatch).start()
        except OSError as e:
            self.web = None
            self.lbl_phone.setText(f"Phone interface could not start: {e}")
            return
        self._phone_urls = None
        self._next_url_check = 0.0
        self._refresh_phone_link()
        self._append_log(time.strftime("%H:%M:%S ") + f"Phone interface: {self._phone_urls[0]}")

    def _refresh_phone_link(self):
        """(Re)draw link + QR when the PC's address changes, e.g. after joining a phone hotspot."""
        urls = self.web.urls()
        if urls == self._phone_urls:
            return
        if self._phone_urls is not None:
            self._append_log(time.strftime("%H:%M:%S ") + f"Network changed - new phone link: {urls[0]}")
        self._phone_urls = urls
        self.lbl_phone.setText("Scan the QR code with the phone camera. The phone must be on the "
                               "same Wi-Fi as this PC.")
        self.lbl_phone_url.setText("<br>".join(f"<a style='color:{T.ACCENT}' href='{u}'>{u}</a>"
                                               for u in urls)
                                   + f"<br>Access key: <b style='font-size:11pt'>{self.web.token}</b>")
        self._show_qr(urls[0])

    def _show_qr(self, url):
        try:
            import io

            import segno
            buf = io.BytesIO()
            segno.make(url, error="m").save(buf, kind="png", scale=4, border=2,
                                            dark="#0f1419", light="#ffffff")
            pm = QtGui.QPixmap()
            pm.loadFromData(buf.getvalue(), "PNG")
            self.lbl_qr.setPixmap(pm.scaled(128, 128, QtCore.Qt.KeepAspectRatio,
                                            QtCore.Qt.FastTransformation))
        except Exception:
            self.lbl_qr.setText("(install 'segno'\nfor a QR code)")

    def _remote_run(self, want_running):
        if want_running == self.engine.running:
            return "already running" if want_running else "already stopped"
        self._toggle_run(remote_call=True)
        return "receiver started - calibrate now" if want_running else "stopped"

    def _remote_calibrate(self, ref):
        self.sp_ref.setValue(float(ref or 0.0))
        if self.engine.calibrator is not None:
            return "calibration already running"
        self.engine.start_calibration(self.sp_ref.value())   # raises -> error shown on the phone
        self._log_events()
        return f"calibrating at {self.sp_ref.value():+.0f}° - keep the transmitter still"

    def _remote_source(self, v):
        if self.engine.running:
            raise RuntimeError("stop the receiver before changing the source")
        i = self.cb_source.findData(v)
        if i < 0:
            raise ValueError("source must be 'rspduo' or 'simulator'")
        self.cb_source.setCurrentIndex(i)
        self.cfg.source = v
        return f"source = {self.cb_source.currentText()}"

    # ================================================================== #
    # Actions
    # ================================================================== #
    def _set_run_button(self, running):
        self.btn_run.setText(("■  Stop" if running else "▶  Start") + "   [Space]")
        self.btn_run.setProperty("running", "true" if running else "false")
        self.btn_run.style().unpolish(self.btn_run)
        self.btn_run.style().polish(self.btn_run)

    def _toggle_run(self, remote_call=False):
        if self.engine.running:
            self.engine.stop()
            self._set_run_button(False)
            self.cb_source.setEnabled(True)
            self.lbl_state.setText("Stopped")
            self._badge("IDLE", T.MUTED)
        else:
            self.cfg.source = self.cb_source.currentData()
            try:
                self.engine.start(threaded=True)   # DSP runs in a background thread
            except Exception as e:
                self._log_events()
                self._append_log(f"START FAILED: {e}")
                if remote_call:
                    raise
                QtWidgets.QMessageBox.critical(self, "Cannot start receiver", str(e))
                return
            self._set_run_button(True)
            self.cb_source.setEnabled(False)
            info = self.engine.source.info
            txt = f"{info.get('model', '?')}  S/N {info.get('serial', '?')}"
            if info.get("api_version"):
                txt += f"  (API {info['api_version']:.2f})"
            self.lbl_device.setText(txt)
            self._badge("LISTENING", T.ACCENT)
        self._log_events()
        self._refresh_cal_status()

    def _calibrate(self):
        if self.engine.calibrator is not None:
            return
        try:
            self.engine.start_calibration(self.sp_ref.value())
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Calibration", str(e))
        self._log_events()

    def _cancel_cal(self):
        if self.engine.calibrator is not None:
            self.engine.cancel_calibration()
            self.pb_cal.setValue(0)
            self._log_events()

    def _on_freq(self, *_):
        self.cfg.tx_freq_hz = self.sp_freq.value() * 1e6
        self.cfg.tone_offset_hz = self.sp_offset.value() * 1e3
        self._update_lambda_label()
        if self.engine.running:
            try:
                self.engine.source.set_frequency(self.cfg.center_freq_hz)
            except Exception as e:
                self._append_log(f"retune failed: {e}")
        self._log_events()

    def _on_gain(self):
        self.cfg.gain_reduction_db = self.sp_grdb.value()
        self.cfg.lna_state = self.sp_lna.value()
        if self.engine.running:
            try:
                self.engine.source.set_gain(self.cfg.gain_reduction_db, self.cfg.lna_state)
            except Exception as e:
                self._append_log(f"gain update failed: {e}")
        self._log_events()

    def _on_spacing(self, mm):
        self.cfg.antenna_spacing_m = mm / 1000.0
        self._update_lambda_label()

    def _set_half_lambda(self):
        self.sp_spacing.setValue(self.cfg.wavelength_m / 2 * 1000)

    def _update_lambda_label(self):
        lam = self.cfg.wavelength_m
        self.lbl_lambda.setText(f"λ = {lam*1000:.1f} mm,  λ/2 = {lam*500:.1f} mm,  "
                                f"d/λ = {self.cfg.spacing_m/lam:.3f}")

    def _on_source_changed(self, *_):
        sim = self.cb_source.currentData() == "simulator"
        self.g_sim.setVisible(sim)

    def _on_sim_angle(self, v):
        self.cfg.sim_angle_deg = float(v)
        self.lbl_sim.setText(f"{v:+d}°")

    # ================================================================== #
    # Periodic update
    # ================================================================== #
    def _tick(self):
        self.cmdq.drain()                      # commands from the phone
        self.guide.update()                    # test guide keeps going even if the phone sleeps
        if self.web is not None:
            if time.time() > self._next_url_check:          # cheap; no network traffic
                self._next_url_check = time.time() + 3.0
                self._refresh_phone_link()
            n = self.web.active_clients()
            self.lbl_phone_clients.setText(f"● {n} phone{'s' if n != 1 else ''} connected" if n
                                           else "no phone connected")
            self.lbl_phone_clients.setStyleSheet(f"color: {T.GOOD if n else T.MUTED};")
        try:
            res, est = self.engine.poll()      # results from the DSP thread (no work here)
        except Exception:
            self._append_log("processing error:\n" + traceback.format_exc())
            return
        self._log_events()
        self._refresh_cal_status()
        if not self.engine.running:
            return
        src = self.engine.source
        st = src.aligner.stats
        self.info["rate"].setText(f"{src.measured_rate/1e6:.3f} MS/s (nominal {src.sample_rate/1e6:.3f})")
        self.info["sync"].setText(f"offset {st['ab_offset']}  gaps {st['gaps']}  dropped {st['dropped']}")
        ovl = src.overload
        self.info["ovl"].setText(("A " + ("YES" if ovl[0] else "no")) + "   B " + ("YES" if ovl[1] else "no"))
        self.info["ovl"].setStyleSheet(f"color: {COL_BAD if any(ovl) else T.FG}; font-family: Consolas;")
        if res is None:
            return

        # spectrum
        f = res.freqs
        self.c_spec_a.setData(f, res.spec_a_db)
        self.c_spec_b.setData(f, res.spec_b_db)
        lo = float(np.percentile(res.spec_a_db, 5)) - 10
        hi = max(float(np.max(res.spec_a_db)), float(np.max(res.spec_b_db)), lo + 40) + 5
        self.p_spec.setYRange(lo, hi, padding=0)
        self.l_peak.setValue(res.peak_freq_hz)
        self.r_search.setRegion((self.cfg.tone_offset_hz - self.cfg.search_span_hz,
                                 self.cfg.tone_offset_hz + self.cfg.search_span_hz))
        self.info["tone"].setText(f"{(self.cfg.center_freq_hz + res.peak_freq_hz)/1e6:.5f} MHz "
                                  f"({(res.peak_freq_hz - self.cfg.tone_offset_hz)/1e3:+.2f} kHz)")
        self.info["snr"].setText(f"{res.snr_db:5.1f} dB  ({res.n_valid_segments}/{res.n_segments} seg)")
        self.info["coh"].setText(f"{res.coherence:.3f}")
        self.info["amp"].setText(f"{res.amp_ratio:.3f}")

        kd = 2 * np.pi * self.cfg.tx_freq_hz / 299_792_458.0 * self.cfg.spacing_m
        arc = np.linspace(-min(kd, np.pi), min(kd, np.pi), 100)
        self.c_range.setData(np.sin(arc) * 1.08, np.cos(arc) * 1.08)

        if est is None:
            # between packets: say what we are waiting for
            lv = self.engine.last_valid_time
            if res.valid:
                msg, col = "Receiving packet...", COL_OK
            elif lv is None:
                msg, col = f"Waiting for the first packet ({res.reason})", COL_WARN
            else:
                msg, col = (f"Waiting for next packet - last one {time.time() - lv:.0f} s ago, "
                            f"{self.engine.packet_count} received"), T.MUTED
            if self.engine.last_estimate:
                le = self.engine.last_estimate
                msg += f"\nshowing average of {le['n_used']}/{le['n_window']} packets, " \
                       f"±{le['spread_deg']:.0f}°"
            self.lbl_state.setText(msg)
            self.lbl_state.setStyleSheet(f"font-size: 9pt; color: {col};")
            return

        ang = est["angle_deg"]
        self.lbl_angle.setText(f"{ang:+.1f}°")
        cal_ok = self.engine.calibration_status()[0] == "ok"
        sp = est["spread_deg"]
        rejected = est["n_window"] - est["n_used"]
        msg = (f"±{sp:.0f}°   (average of {est['n_used']} packets"
               + (f", {rejected} rejected as outliers" if rejected else "")
               + f";  newest packet alone: {est['angle_inst_deg']:+.0f}°)")
        if est["n_window"] < self.cfg.avg_packets:
            msg += f"\ncollecting packets: {est['n_window']}/{self.cfg.avg_packets}"
        if est["clipped"]:
            msg += "\n(phase exceeds k·d - check spacing/calibration)"
        if abs(ang) > 70:
            msg += ("\nNear end-fire (±90°): low accuracy - a 2-antenna array cannot tell +90° from -90°. "
                    "Reliable range is about ±60°.")
        agree = est["n_used"] >= max(2, (est["n_window"] + 1) // 2)
        unreliable = not agree and est["n_window"] >= 3
        if unreliable:
            msg = ("UNRELIABLE - the packets disagree (only "
                   f"{est['n_used']} of {est['n_window']} within ±{self.cfg.outlier_deg:.0f}°).\n"
                   "Strong reflections: people moving / metal nearby. Raise antennas + LilyGO, clear the path.\n"
                   + msg)
        good = sp <= 10 and agree
        qcol = COL_OK if good else (COL_BAD if unreliable else COL_WARN)
        self._angle_style(qcol if cal_ok else COL_WARN)
        self._badge("STEADY" if good else ("UNRELIABLE" if unreliable else "NOISY"), qcol)
        self.lbl_state.setText(msg)
        self.lbl_state.setStyleSheet(f"font-size: 9pt; color: {qcol};")
        self.compass.set_angle(ang, est["music_peak_deg"], valid=True)
        self.info["dphi_raw"].setText(f"{est['dphi_raw_deg']:+7.2f}°  (newest packet)")
        self.info["dphi_cal"].setText(f"{est['dphi_cal_deg']:+7.2f}°  (spread {est['phase_std_deg']:.0f}°)")
        self.info["music"].setText(f"{est['music_peak_deg']:+6.1f}°")
        c1, c2 = est["candidates_deg"]
        self.tile_c1[1].setText(f"{c1:+.1f}°")
        self.tile_c2[1].setText(f"{c2:+.1f}°")
        self.info["coh"].setText(f"{est['coherence']:.3f} (packet)")
        self.info["amp"].setText(f"{est['amp_ratio']:.3f} (packet)")

        # phasor diagram: one dot per packet (calibrated), outliers in grey, average in red
        z = est["packet_phasors"]
        keep = est["packet_keep"]
        # rotate so that broadside (0 phase) points up (+y): display (Im, Re)
        self.c_ph.setData(z[keep].imag, z[keep].real)
        self.c_ph_out.setData(z[~keep].imag, z[~keep].real)
        m = np.exp(1j * np.radians(est["dphi_cal_deg"])) * est["smoothed_coherence"]
        self.c_ph_mean.setData([0, m.imag], [0, m.real])

        self.c_music.setData(est["thetas"], est["music_db"])
        self.c_bart.setData(est["thetas"], est["bartlett_db"])
        self.l_est.setValue(ang)

        h = np.array([(t, a, p) for t, a, p, _, _ in self.engine.history])
        if len(h):
            t = h[:, 0] - h[-1, 0]
            self.c_hist_ang.setData(t, h[:, 1])
            self.c_hist_phi.setData(t, h[:, 2])

    def _refresh_cal_status(self):
        level, text = self.engine.calibration_status()
        col = {"ok": COL_OK, "warn": COL_WARN, "none": COL_BAD, "busy": COL_BUSY}[level]
        if text != self.lbl_cal.text():
            self.lbl_cal.setText(text)
            self.lbl_cal.setStyleSheet(f"color: {col};")
        cal = self.engine.calibrator          # local copy: the DSP thread may clear it
        if level == "busy" and cal is not None:
            self.pb_cal.setValue(int(cal.progress * 100))
            self.btn_cal.setEnabled(False)
        else:
            self.btn_cal.setEnabled(True)
            if self.pb_cal.value() not in (0, 100):
                self.pb_cal.setValue(100 if level == "ok" else 0)

    def _log_events(self):
        for e in self.engine.pop_events():
            self._append_log(e)

    def _append_log(self, msg):
        self.log.appendPlainText(msg)

    def eventFilter(self, obj, ev):
        """Catch the hotkeys before any focused widget can consume them."""
        if ev.type() == QtCore.QEvent.KeyPress and not ev.isAutoRepeat() \
                and ev.modifiers() in (QtCore.Qt.NoModifier, QtCore.Qt.KeypadModifier) \
                and QtWidgets.QApplication.activeWindow() is self:
            action = self._hotkeys.get(ev.key())
            if action is not None:
                action()
                return True
        return super().eventFilter(obj, ev)

    def closeEvent(self, ev):
        QtWidgets.QApplication.instance().removeEventFilter(self)
        try:
            if self.web is not None:
                self.web.stop()
            if self.engine.running:
                self.engine.stop()
            # Save only the settings this window can change, so edits made to other
            # entries of config.json while the GUI was open are not overwritten.
            self.cfg.save_fields(GUI_FIELDS)
        finally:
            super().closeEvent(ev)
