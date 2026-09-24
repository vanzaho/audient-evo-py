"""Qt GUI for Audient EVO devices"""

import argparse
import sys
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QIcon, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from evo import config as cfg
from evo.controller import EVOController, _MIXER_DB_MIN
from evo.devices import DEVICES, detect_devices
from evotui import (
    C_BLUE,
    C_CYAN,
    C_GREEN,
    C_YELLOW,
    DemoController,
    _build_element_groups,
    _build_mixer_sections,
    _build_ranges,
    _clamp,
)

APP_ID = "audient-evo"
ICON_FILE = Path(__file__).parent / "desktop" / f"{APP_ID}.svg"
POLL_MS = 500
COLORS = {C_GREEN: "#4caf50", C_BLUE: "#42a5f5", C_CYAN: "#26c6da", C_YELLOW: "#ffca28"}
MUTED = "#e53935"


def _fmt_db(v):
    return "off" if v <= _MIXER_DB_MIN else f"{v:+.1f} dB"


def _fmt_pan(v):
    return "C" if v == 0 else f"{'L' if v < 0 else 'R'}{abs(round(v))}"


def _slider(lo, hi, step, color):
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(round(lo), round(hi))
    s.setSingleStep(round(step))
    s.setPageStep(round(step) * 5)
    s.setMinimumWidth(220)
    _tint(s, color)
    return s


def _tint(widget, color):
    pal = widget.palette()
    pal.setColor(QPalette.ColorRole.Highlight, QColor(color))
    widget.setPalette(pal)


def _toggle(text, slot):
    b = QPushButton(text)
    b.setCheckable(True)
    b.setFixedWidth(64)
    b.clicked.connect(slot)
    return b


def _value_label():
    lbl = QLabel()
    lbl.setFixedWidth(72)
    lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return lbl


class ControlRow(QGroupBox):
    """Volume/gain/monitor slider with optional mute and 48V toggles."""

    def __init__(self, win, key, sub, label, color):
        super().__init__(label + (" (input ↔ playback)" if key == "monitor" else ""))
        self.win, self.key, self.sub, self.color = win, key, sub, COLORS[color]
        lo, hi, step = win.ranges[key]
        self.slider = _slider(lo, hi, step, self.color)
        self.slider.valueChanged.connect(lambda v: win.set_control(key, v))
        self.value = _value_label()

        row = QHBoxLayout(self)
        row.addWidget(self.slider, 1)
        row.addWidget(self.value)
        self.mute = self.phantom = None
        if key != "monitor":
            self.mute = _toggle("Mute", lambda on: win.set_mute(key, on))
            row.addWidget(self.mute)
        if key.startswith("input"):
            self.phantom = _toggle("48V", lambda on: win.set_phantom(key, on))
            row.addWidget(self.phantom)

    def refresh(self, state):
        v = state[self.key] if self.sub is None else state[self.key][self.sub]
        if not self.slider.isSliderDown():
            with QSignalBlocker(self.slider):
                self.slider.setValue(round(v))
        self.value.setText(f"{round(v)} %" if self.sub is None else _fmt_db(v))
        if self.mute:
            muted = state[self.key]["mute"]
            self.mute.setChecked(muted)
            _tint(self.slider, MUTED if muted else self.color)
        if self.phantom:
            self.phantom.setChecked(state[self.key]["phantom"])


class MixerSection(QGroupBox):
    """Pan and volume sliders for one mixer source."""

    def __init__(self, win, key, label, color, sliders):
        super().__init__(label)
        self.win, self.key = win, key
        self.rows = {}
        grid = QGridLayout(self)
        for r, (param, name, lo, hi, step) in enumerate(sliders):
            slider = _slider(lo, hi, step, COLORS[color])
            slider.valueChanged.connect(lambda v, p=param: win.set_mixer(key, p, v))
            value = _value_label()
            grid.addWidget(QLabel(name), r, 0)
            grid.addWidget(slider, r, 1)
            grid.addWidget(value, r, 2)
            self.rows[param] = (slider, value)

    def refresh(self, state):
        for param, (slider, value) in self.rows.items():
            v = state[self.key][param]
            with QSignalBlocker(slider):
                slider.setValue(round(v))
            value.setText(_fmt_db(v) if param == "volume" else _fmt_pan(v))


class EvoWindow(QMainWindow):
    def __init__(self, evo):
        super().__init__()
        self.evo, self.spec = evo, evo.spec
        self.ranges = _build_ranges(self.spec)
        self.config_dir = cfg._device_dir(self.spec.name)
        self.mix_output = 0
        self.mixer_state = cfg.default_mixer_state(self.spec)
        self.state = self.tray = None
        self.setWindowTitle(f"Audient {self.spec.display_name}")

        tabs = QTabWidget()
        tabs.addTab(self._controls_tab(), "Controls")
        tabs.addTab(self._mixer_tab(), "Loopback Mixer")

        save = QPushButton("Save…")
        save.clicked.connect(self.save_config)
        load = QPushButton("Load…")
        load.clicked.connect(self.load_config)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(save)
        buttons.addWidget(load)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.addWidget(tabs)
        layout.addLayout(buttons)
        self.setCentralWidget(root)

        self._load_mixer_state()
        self.sync()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(POLL_MS)
        self.quitting = False
        self.tray = self._tray() if QSystemTrayIcon.isSystemTrayAvailable() else None
        self._refresh_tray()

    # -- tray --

    def _tray(self):
        self.out_key = _build_element_groups(self.spec)[-1][1][0][0]
        menu = QMenu(self)
        menu.addAction("Show / Hide", self.toggle_visible)
        self.tray_mute = QAction("Mute output", self, checkable=True)
        self.tray_mute.triggered.connect(lambda on: self.set_mute(self.out_key, on))
        menu.addAction(self.tray_mute)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)

        tray = QSystemTrayIcon(self.windowIcon(), self)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
            and self.toggle_visible()
        )
        tray.show()
        return tray

    def _refresh_tray(self):
        if not self.tray or not self.state:
            return
        out = self.state[self.out_key]
        self.tray_mute.setChecked(out["mute"])
        vol = "muted" if out["mute"] else _fmt_db(out["volume"])
        self.tray.setToolTip(f"{self.spec.display_name} \u00b7 OUT {vol}")

    def toggle_visible(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def quit(self):
        self.quitting = True
        QApplication.quit()

    def closeEvent(self, event):
        # Closing the window keeps the app running in the tray.
        if self.tray and not self.quitting:
            event.ignore()
            self.hide()
        else:
            QApplication.quit()

    # -- layout --

    def _controls_tab(self):
        page = QWidget()
        grid = QGridLayout(page)
        self.controls = []
        groups = _build_element_groups(self.spec)
        for col, (title, elements) in enumerate(groups):
            box = QVBoxLayout()
            if len(groups) > 1:
                box.addWidget(QLabel(f"<b>{title}</b>"))
            for key, sub, label, color in elements:
                row = ControlRow(self, key, sub, label, color)
                self.controls.append(row)
                box.addWidget(row)
            box.addStretch(1)
            grid.addLayout(box, 0, col)
        return page

    def _mixer_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        top.addWidget(QLabel("Mix bus:"))
        if self.spec.num_output_pairs > 1:
            bus = QComboBox()
            for i in range(self.spec.num_output_pairs):
                bus.addItem(f"MIX {cfg.mix_output_label(self.spec, i)}")
            bus.currentIndexChanged.connect(self.set_mix_output)
            top.addWidget(bus)
        else:
            top.addWidget(QLabel(f"<b>MIX {cfg.mix_output_label(self.spec, 0)}</b> (loopback)"))
        top.addStretch(1)
        layout.addLayout(top)

        self.mixer_sections = []
        for row_sections in _build_mixer_sections(self.spec):
            row = QHBoxLayout()
            for key, label, color, sliders in row_sections:
                sec = MixerSection(self, key, label, color, sliders)
                self.mixer_sections.append(sec)
                row.addWidget(sec)
            layout.addLayout(row)
        layout.addStretch(1)
        return page

    # -- device state --

    def status(self, msg, err=False):
        self.statusBar().setStyleSheet(f"color: {MUTED}" if err else "")
        self.statusBar().showMessage(msg, 0 if err else 5000)

    def sync(self):
        try:
            self.state = self.evo.decode_status(self.evo.get_status_raw())
        except OSError as e:
            self.status(f"USB error: {e}", err=True)
            self._reopen()
            return
        if self.statusBar().styleSheet():
            self.status("Reconnected")
        for row in self.controls:
            row.refresh(self.state)
        self._refresh_tray()

    def _reopen(self):
        # After unplug/replug the old fd is stale; retry on the next poll.
        try:
            self.evo.__exit__(None, None, None)
            self.evo.__enter__()
        except OSError:
            pass

    def _write(self, fn, *args, **kw):
        try:
            fn(*args, **kw)
            return True
        except OSError as e:
            self.status(f"Error: {e}", err=True)
            return False

    def set_control(self, key, val):
        lo, hi, _ = self.ranges[key]
        val = _clamp(val, lo, hi)
        if key == "monitor":
            ok = self._write(self.evo.set_monitor, round(val))
        elif key == "output":
            ok = self._write(self.evo.set_volume, val)
        elif key.startswith("output"):
            ok = self._write(self.evo.set_volume, val, output_pair=int(key[-1]) - 1)
        else:
            ok = self._write(self.evo.set_gain, key, val)
        if ok and self.state:
            if key == "monitor":
                self.state[key] = val
            else:
                self.state[key]["volume" if key.startswith("output") else "gain"] = val
            for row in self.controls:
                if row.key == key:
                    row.refresh(self.state)
            self._refresh_tray()

    def set_mute(self, key, on):
        self._write(self.evo.set_mute, key, on)
        self.sync()

    def set_phantom(self, key, on):
        if on:
            answer = QMessageBox.question(
                self,
                "48V phantom power",
                f"Enable 48V on {key.replace('input', 'IN ')}?\n"
                "Ribbon and some dynamic mics can be damaged by phantom power.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.sync()
                return
        self._write(self.evo.set_phantom, key, on)
        self.sync()

    # -- mixer --

    def _mixer_view(self):
        return cfg.flat_mixer_output_state(self.mixer_state, self.spec, self.mix_output)

    def _refresh_mixer(self):
        view = self._mixer_view()
        for sec in self.mixer_sections:
            sec.refresh(view)

    def _load_mixer_state(self):
        try:
            self.mixer_state = cfg.load_or_default_mixer_state(self.spec)
        except ValueError as e:
            self.status(f"Mixer state error: {e}", err=True)
        self._refresh_mixer()

    def set_mix_output(self, idx):
        self.mix_output = idx
        self._refresh_mixer()

    def set_mixer(self, key, param, val):
        s = self._mixer_view()[key]
        s[param] = val
        if key.startswith("input"):
            ok = self._write(
                self.evo.set_mixer_input,
                int(key[5:]),
                s["volume"],
                s["pan"],
                mix_output=self.mix_output,
            )
        else:
            ok = self._write(
                self.evo.set_mixer_output,
                s["volume"],
                s["pan_l"],
                s["pan_r"],
                output_pair=cfg.output_pair_index(key),
                mix_output=self.mix_output,
            )
        if ok:
            cfg.save_mixer_state(self.spec.name, self.mixer_state)
        self._refresh_mixer()

    # -- config files --

    def _config_files(self):
        d = self.config_dir
        return sorted(f for f in d.glob("*.json") if not f.name.startswith(".")) if d.exists() else []

    def save_config(self):
        name, ok = QInputDialog.getText(self, "Save config", "Name:", text="config")
        name = name.strip().removesuffix(".json")
        if not ok or not name:
            return
        try:
            path = cfg.save(self.evo, self.config_dir / f"{name}.json")
            self.status(f"Saved → {path.name}")
        except Exception as e:
            self.status(f"Save error: {e}", err=True)

    def load_config(self):
        files = self._config_files()
        if not files:
            self.status(f"No configs in {self.config_dir}", err=True)
            return
        name, ok = QInputDialog.getItem(
            self, "Load config", "Config:", [f.name for f in files], editable=False
        )
        if not ok:
            return
        try:
            cfg.load_and_apply(self.evo, self.config_dir / name)
            self._load_mixer_state()
            self.sync()
            self.status(f"Loaded ← {name}")
        except Exception as e:
            self.status(f"Load error: {e}", err=True)


def _pick_spec(device):
    devices = detect_devices()
    if device:
        if DEVICES[device] not in devices:
            raise RuntimeError(f"{device} not found (check /dev/{device})")
        return DEVICES[device]
    if not devices:
        raise RuntimeError(
            "No EVO device found (/dev/evo* missing).\n"
            "Check that the device is plugged in and the evo_raw module is loaded."
        )
    if len(devices) > 1:
        raise RuntimeError("Multiple devices found. Start with --device evo4 or --device evo8.")
    return devices[0]


def main():
    parser = argparse.ArgumentParser(description="EVO GUI")
    parser.add_argument("--device", choices=list(DEVICES.keys()), help="Select device (evo4, evo8)")
    parser.add_argument(
        "--demo", action="store_true", help="Run without hardware (mock controller)"
    )
    parser.add_argument("--hidden", action="store_true", help="Start minimized to the tray")
    args, qt_args = parser.parse_known_args()

    app = QApplication([sys.argv[0], *qt_args])
    app.setStyle("Fusion")
    app.setApplicationName("Audient EVO")
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon.fromTheme(APP_ID, QIcon(str(ICON_FILE))))
    app.setQuitOnLastWindowClosed(False)

    try:
        if args.demo:
            evo = DemoController(DEVICES[args.device or "evo8"])
        else:
            evo = EVOController(_pick_spec(args.device))
        with evo:
            win = EvoWindow(evo)
            if not (args.hidden and win.tray):
                win.show()
            sys.exit(app.exec())
    except PermissionError as e:
        QMessageBox.critical(
            None,
            "Audient EVO",
            f"{e}\n\nAdd your user to the 'dialout' group and log out/in:\n"
            "sudo usermod -a -G dialout $USER",
        )
    except (OSError, RuntimeError) as e:
        QMessageBox.critical(None, "Audient EVO", str(e))
    sys.exit(1)


if __name__ == "__main__":
    main()
