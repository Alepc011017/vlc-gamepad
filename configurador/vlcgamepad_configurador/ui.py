"""UI principal del configurador (PySide6, en español).

Ventana:
  - Izquierda: lista de perfiles (default.json + uno por GUID) + botones de
    gestión (Nuevo, Duplicar, Eliminar, Guardar, Recargar, Importar, Exportar).
  - Centro: panel de edición del perfil seleccionado (campos + tabla de
    bindings con validación en vivo; Guardar se deshabilita si hay errores).
  - Abajo: previsualización en vivo del mando (pysdl2) + "Usar como input".
  - Barra de estado: ruta del config dir resuelto.

Mientras la ventana está abierta, un QTimer escribe ``runtime/pause`` cada 2 s
(configurador = escritor de la pausa); al cerrar borra el fichero.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QListWidget, QPushButton, QFormLayout, QLineEdit, QCheckBox, QPlainTextEdit,
    QDoubleSpinBox, QSpinBox, QTableWidget, QComboBox,
    QLabel, QHeaderView, QMessageBox, QGroupBox, QFileDialog,
)

from . import configdir, model, pause, sdlpreview

# --- opciones de combo ------------------------------------------------------
_REPEAT_CHOICES = [("heredar", None), ("sí", True), ("no", False)]
_EMPTY = "(vacío)"


def _repeat_from_text(t: str):
    for label, val in _REPEAT_CHOICES:
        if label == t:
            return val
    return None


def _repeat_to_text(v) -> str:
    for label, val in _REPEAT_CHOICES:
        if val is v:
            return label
    return "heredar"


class MainWindow(QMainWindow):
    def __init__(self, config_dir: Path | None = None):
        super().__init__()
        self.setWindowTitle("Configurador de gamepad — VLC vlcgamepad")
        self.config_dir = configdir.ensure_config_dir(config_dir)

        self.preview = sdlpreview.ControllerPreview()
        self.heartbeat = pause.PauseHeartbeat(self.config_dir)
        self._current: model.Profile | None = None
        self._dirty_errors: list[model.Issue] = []

        self._build_ui()
        self._refresh_profile_list()
        self._start_heartbeat()
        self._start_preview()

        self.statusBar().showMessage(f"Config dir: {self.config_dir}")

    # --- construcción de la UI --------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        splitter = QSplitter(Qt.Horizontal)

        # --- panel izquierdo: lista + botones ---
        left = QWidget()
        lv = QVBoxLayout(left)
        self.profile_list = QListWidget()
        self.profile_list.currentRowChanged.connect(self._on_profile_selected)
        lv.addWidget(self.profile_list)

        btn_row1 = QHBoxLayout()
        self.btn_new = QPushButton("Nuevo")
        self.btn_dup = QPushButton("Duplicar")
        self.btn_del = QPushButton("Eliminar")
        for b in (self.btn_new, self.btn_dup, self.btn_del):
            btn_row1.addWidget(b)
        lv.addLayout(btn_row1)
        btn_row2 = QHBoxLayout()
        self.btn_save = QPushButton("Guardar")
        self.btn_reload = QPushButton("Recargar desde disco")
        for b in (self.btn_save, self.btn_reload):
            btn_row2.addWidget(b)
        lv.addLayout(btn_row2)
        btn_row3 = QHBoxLayout()
        self.btn_import = QPushButton("Importar JSON")
        self.btn_export = QPushButton("Exportar JSON")
        for b in (self.btn_import, self.btn_export):
            btn_row3.addWidget(b)
        lv.addLayout(btn_row3)

        self.btn_new.clicked.connect(self._on_new)
        self.btn_dup.clicked.connect(self._on_duplicate)
        self.btn_del.clicked.connect(self._on_delete)
        self.btn_save.clicked.connect(self._on_save)
        self.btn_reload.clicked.connect(self._refresh_profile_list)
        self.btn_import.clicked.connect(self._on_import)
        self.btn_export.clicked.connect(self._on_export)

        splitter.addWidget(left)

        # --- panel centro: editor ---
        editor = QWidget()
        ev = QVBoxLayout(editor)

        fields = QGroupBox("Perfil")
        ff = QFormLayout(fields)
        self.f_name = QLineEdit()
        self.f_guid = QLineEdit()
        self.f_guid.setEnabled(False)  # lo fija el nombre de fichero
        self.f_enabled = QCheckBox("Habilitado")
        self.f_sdl = QPlainTextEdit()
        self.f_sdl.setMaximumHeight(60)
        self.btn_sdl_reset = QPushButton("Restablecer sdl_mapping")
        self.f_deadzone = QDoubleSpinBox()
        self.f_deadzone.setRange(0.0, 1.0); self.f_deadzone.setDecimals(3)
        self.f_dz_left = QDoubleSpinBox()
        self.f_dz_left.setRange(0.0, 1.0); self.f_dz_left.setDecimals(3)
        self.f_dz_right = QDoubleSpinBox()
        self.f_dz_right.setRange(0.0, 1.0); self.f_dz_right.setDecimals(3)
        self.f_trigger = QDoubleSpinBox()
        self.f_trigger.setRange(0.0, 1.0); self.f_trigger.setDecimals(3)
        self.f_rep_delay = QSpinBox()
        self.f_rep_delay.setRange(0, 100000)
        self.f_rep_interval = QSpinBox()
        self.f_rep_interval.setRange(0, 100000)
        ff.addRow("name", self.f_name)
        ff.addRow("guid (fijado por fichero)", self.f_guid)
        ff.addRow("", self.f_enabled)
        ff.addRow("sdl_mapping", self.f_sdl)
        ff.addRow("", self.btn_sdl_reset)
        ff.addRow("deadzone", self.f_deadzone)
        ff.addRow("deadzone_left (0=global)", self.f_dz_left)
        ff.addRow("deadzone_right (0=global)", self.f_dz_right)
        ff.addRow("trigger_threshold", self.f_trigger)
        ff.addRow("repeat_delay_ms", self.f_rep_delay)
        ff.addRow("repeat_interval_ms", self.f_rep_interval)
        ev.addWidget(fields)

        # tabla de bindings
        bg = QGroupBox("Bindings")
        bv = QVBoxLayout(bg)
        self.bindings = QTableWidget(0, 7)
        self.bindings.setHorizontalHeaderLabels(
            ["input", "modifier", "action", "params", "repeat",
             "repeat_delay_ms", "repeat_interval_ms"])
        self.bindings.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch)
        bv.addWidget(self.bindings)
        bbtn = QHBoxLayout()
        self.btn_add_binding = QPushButton("+ Añadir binding")
        self.btn_del_binding = QPushButton("− Quitar binding")
        bbtn.addWidget(self.btn_add_binding)
        bbtn.addWidget(self.btn_del_binding)
        bbtn.addStretch()
        bv.addLayout(bbtn)
        ev.addWidget(bg)

        self.lbl_errors = QLabel("")
        self.lbl_errors.setWordWrap(True)
        self.lbl_errors.setStyleSheet("color: #b00020;")
        ev.addWidget(self.lbl_errors)

        splitter.addWidget(editor)
        splitter.setSizes([280, 620])
        root.addWidget(splitter)

        # --- panel inferior: preview en vivo ---
        pv = QGroupBox("Mando en vivo")
        ph = QHBoxLayout(pv)
        self.lbl_controller = QLabel("Mando: (ninguno)")
        self.lbl_last_input = QLabel("Última entrada: —")
        self.btn_use_input = QPushButton("Usar como input del binding seleccionado")
        ph.addWidget(self.lbl_controller)
        ph.addWidget(self.lbl_last_input)
        ph.addStretch()
        ph.addWidget(self.btn_use_input)
        root.addWidget(pv)

        self.btn_use_input.clicked.connect(self._on_use_as_input)
        self.btn_add_binding.clicked.connect(self._add_binding_row)
        self.btn_del_binding.clicked.connect(self._del_binding_row)
        self.btn_sdl_reset.clicked.connect(lambda: self.f_sdl.setPlainText(""))

        self.setCentralWidget(central)
        self.resize(980, 720)

    # --- latido de pausa ---------------------------------------------------
    def _start_heartbeat(self) -> None:
        self._hb_timer = QTimer(self)
        self._hb_timer.timeout.connect(self.heartbeat.beat)
        self._hb_timer.start(self.heartbeat.interval_ms)
        self.heartbeat.start()  # primer latido inmediato

    def _start_preview(self) -> None:
        self.preview.init()
        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._poll_preview)
        self._preview_timer.start(50)
        self._refresh_controller_list()

    def _refresh_controller_list(self) -> None:
        ctrls = self.preview.list_controllers()
        if ctrls and self.preview._gc is None:
            # abrir el primero por defecto
            self.preview.open(ctrls[0][0])
        if self.preview._gc is not None:
            self.lbl_controller.setText(
                f"Mando: {self.preview._guid[:12]}… (instance {self.preview.instance_id})")
        elif ctrls:
            self.lbl_controller.setText(f"Mando: {ctrls[0][1]} ({ctrls[0][2][:12]}…)")
        else:
            self.lbl_controller.setText("Mando: (ninguno conectado)")

    def _poll_preview(self) -> None:
        evs = self.preview.poll()
        if evs:
            last = evs[-1]
            self.lbl_last_input.setText(f"Última entrada: {last.name}")

    def _on_use_as_input(self) -> None:
        inp = self.preview.last_input
        if not inp:
            QMessageBox.information(self, "Usar como input",
                                    "No hay entrada detectada recientemente.")
            return
        row = self.bindings.currentRow()
        if row < 0:
            row = 0
        if self.bindings.rowCount() == 0:
            self._add_binding_row()
            row = 0
        combo = self.bindings.cellWidget(row, 0)
        if isinstance(combo, QComboBox):
            idx = combo.findText(inp)
            if idx >= 0:
                combo.setCurrentIndex(idx)
                self._on_binding_edited()

    # --- lista de perfiles -------------------------------------------------
    def _refresh_profile_list(self) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        self._profiles = model.list_profiles(self.config_dir)
        for p in self._profiles:
            kind = "default" if p.is_default else (p.guid[:12] + "…" if p.guid else "sin guid")
            label = f"{p.name or '(sin nombre)'}  [{kind}]  {len(p.bindings)} bindings"
            if not p.enabled:
                label += "  (deshabilitado)"
            self.profile_list.addItem(label)
        self.profile_list.blockSignals(False)
        if self._profiles:
            self.profile_list.setCurrentRow(0)
        else:
            self._current = None
            self._clear_editor()

    def _on_profile_selected(self, row: int) -> None:
        if 0 <= row < len(getattr(self, "_profiles", [])):
            self._load_into_editor(self._profiles[row])

    def _clear_editor(self) -> None:
        self.bindings.setRowCount(0)
        for w in (self.f_name, self.f_guid, self.f_sdl):
            w.clear() if hasattr(w, "clear") else None
        self.f_enabled.setChecked(True)

    def _load_into_editor(self, p: model.Profile) -> None:
        self._current = p
        self.f_name.setText(p.name)
        self.f_guid.setText(p.guid)
        self.f_enabled.setChecked(p.enabled)
        self.f_sdl.setPlainText(p.sdl_mapping)
        self.f_deadzone.setValue(p.deadzone)
        self.f_dz_left.setValue(p.deadzone_left)
        self.f_dz_right.setValue(p.deadzone_right)
        self.f_trigger.setValue(p.trigger_threshold)
        self.f_rep_delay.setValue(p.repeat_delay_ms)
        self.f_rep_interval.setValue(p.repeat_interval_ms)
        self.bindings.setRowCount(0)
        for b in p.bindings:
            self._add_binding_row(b)
        self._on_binding_edited()

    # --- tabla de bindings -------------------------------------------------
    def _add_binding_row(self, b: model.Binding | None = None) -> None:
        r = self.bindings.rowCount()
        self.bindings.insertRow(r)
        b = b or model.Binding()

        cb_in = QComboBox(); cb_in.addItems(list(model.VALID_INPUTS))
        if b.input: cb_in.setCurrentText(b.input)
        self.bindings.setCellWidget(r, 0, cb_in)

        cb_mod = QComboBox(); cb_mod.addItem(_EMPTY); cb_mod.addItems(list(model.MODIFIER_BUTTONS))
        if b.modifier: cb_mod.setCurrentText(b.modifier)
        self.bindings.setCellWidget(r, 1, cb_mod)

        cb_act = QComboBox(); cb_act.addItem(_EMPTY); cb_act.addItems(list(model.ACTIONS))
        if b.action: cb_act.setCurrentText(b.action)
        self.bindings.setCellWidget(r, 2, cb_act)

        # params: spinbox seconds/percent
        sp = QSpinBox(); sp.setRange(-600, 600)
        if b.seconds is not None: sp.setValue(b.seconds)
        elif b.percent is not None: sp.setValue(b.percent)
        self.bindings.setCellWidget(r, 3, sp)

        cb_rep = QComboBox()
        for label, _ in _REPEAT_CHOICES:
            cb_rep.addItem(label)
        cb_rep.setCurrentText(_repeat_to_text(b.repeat))
        self.bindings.setCellWidget(r, 4, cb_rep)

        sp_d = QSpinBox(); sp_d.setRange(0, 100000)
        if b.repeat_delay_ms: sp_d.setValue(b.repeat_delay_ms)
        self.bindings.setCellWidget(r, 5, sp_d)
        sp_i = QSpinBox(); sp_i.setRange(0, 100000)
        if b.repeat_interval_ms: sp_i.setValue(b.repeat_interval_ms)
        self.bindings.setCellWidget(r, 6, sp_i)

        # conectar señales para validación en vivo
        for c in (cb_in, cb_mod, cb_act, cb_rep):
            c.currentTextChanged.connect(lambda *_: self._on_binding_edited())
        for c in (sp, sp_d, sp_i):
            c.valueChanged.connect(lambda *_: self._on_binding_edited())
        cb_act.currentTextChanged.connect(lambda *_: self._update_param_widget(r))
        self._update_param_widget(r)

    def _update_param_widget(self, r: int) -> None:
        cb_act = self.bindings.cellWidget(r, 2)
        sp = self.bindings.cellWidget(r, 3)
        if isinstance(cb_act, QComboBox) and isinstance(sp, QSpinBox):
            act = cb_act.currentText()
            if act == "seek_relative":
                sp.setRange(-600, 600); sp.setPrefix("s "); sp.setEnabled(True)
            elif act == "volume_relative":
                sp.setRange(-100, 100); sp.setPrefix("% "); sp.setEnabled(True)
            else:
                sp.setEnabled(False)

    def _del_binding_row(self) -> None:
        r = self.bindings.currentRow()
        if r >= 0:
            self.bindings.removeRow(r)
            self._on_binding_edited()

    def _collect_binding(self, r: int) -> model.Binding:
        cb_in = self.bindings.cellWidget(r, 0)
        cb_mod = self.bindings.cellWidget(r, 1)
        cb_act = self.bindings.cellWidget(r, 2)
        sp = self.bindings.cellWidget(r, 3)
        cb_rep = self.bindings.cellWidget(r, 4)
        sp_d = self.bindings.cellWidget(r, 5)
        sp_i = self.bindings.cellWidget(r, 6)
        b = model.Binding()
        b.input = cb_in.currentText() if isinstance(cb_in, QComboBox) else ""
        m = cb_mod.currentText() if isinstance(cb_mod, QComboBox) else _EMPTY
        b.modifier = "" if m == _EMPTY else m
        b.action = cb_act.currentText() if isinstance(cb_act, QComboBox) else ""
        if b.action == "seek_relative" and isinstance(sp, QSpinBox):
            b.seconds = sp.value()
        elif b.action == "volume_relative" and isinstance(sp, QSpinBox):
            b.percent = sp.value()
        b.repeat = _repeat_from_text(cb_rep.currentText()) if isinstance(cb_rep, QComboBox) else None
        if isinstance(sp_d, QSpinBox) and sp_d.value() > 0:
            b.repeat_delay_ms = sp_d.value()
        if isinstance(sp_i, QSpinBox) and sp_i.value() > 0:
            b.repeat_interval_ms = sp_i.value()
        return b

    def _collect_profile(self) -> model.Profile:
        p = self._current if self._current else model.Profile()
        p.name = self.f_name.text()
        p.enabled = self.f_enabled.isChecked()
        p.sdl_mapping = self.f_sdl.toPlainText()
        p.deadzone = self.f_deadzone.value()
        p.deadzone_left = self.f_dz_left.value()
        p.deadzone_right = self.f_dz_right.value()
        p.trigger_threshold = self.f_trigger.value()
        p.repeat_delay_ms = self.f_rep_delay.value() or 400
        p.repeat_interval_ms = self.f_rep_interval.value() or 150
        p.bindings = [self._collect_binding(r) for r in range(self.bindings.rowCount())]
        return p

    def _on_binding_edited(self, *_) -> None:
        """Validación en vivo: errores en rojo, Guardar deshabilitado."""
        p = self._collect_profile()
        expect_guid = None
        if self._current and not self._current.is_default and self._current.path:
            expect_guid = Path(self._current.path).stem
        issues = model.validate_profile(p, expect_guid)
        # also validate each binding's structural rules via profile_from_dict round-trip
        errors = [i for i in issues if i.level == "error"]
        self._dirty_errors = errors
        if errors:
            self.lbl_errors.setText("Errores:\n" + "\n".join(str(e) for e in errors))
            self.btn_save.setEnabled(False)
        else:
            warns = [i for i in issues if i.level == "warning"]
            self.lbl_errors.setText(
                ("Avisos:\n" + "\n".join(str(w) for w in warns)) if warns else "")
            self.btn_save.setEnabled(True)

    # --- acciones de perfil ------------------------------------------------
    def _on_save(self) -> None:
        if self._dirty_errors:
            return
        p = self._collect_profile()
        path = p.path
        if path is None:
            # nuevo perfil: pedir GUID/nombre de fichero
            guid, ok = self._prompt_guid()
            if not ok:
                return
            path = configdir.profile_path_for_guid(self.config_dir, guid)
            p.guid = guid
        try:
            model.save_profile(p, path)
        except OSError as e:
            QMessageBox.critical(self, "Guardar", f"No se pudo guardar: {e}")
            return
        self._current = p
        self._refresh_profile_list()
        self.statusBar().showMessage(f"Guardado: {path}", 5000)

    def _prompt_guid(self) -> tuple[str, bool]:
        from PySide6.QtWidgets import QInputDialog
        guid, ok = QInputDialog.getText(self, "Nuevo perfil",
                                        "GUID (32 hex minúsculas):")
        if not ok or not guid:
            return "", False
        guid = guid.strip().lower()
        if len(guid) != 32 or any(c not in "0123456789abcdef" for c in guid):
            QMessageBox.warning(self, "Nuevo perfil",
                                "GUID inválido: debe ser 32 hex minúsculas.")
            return "", False
        return guid, True

    def _on_new(self) -> None:
        self._current = model.Profile(name="Nuevo perfil", enabled=True)
        self._current.path = None
        self._load_into_editor(self._current)

    def _on_duplicate(self) -> None:
        p = self._collect_profile()
        p.name = (p.name or "perfil") + " (copia)"
        p.path = None
        if not p.is_default:
            p.guid = ""  # se pedirá GUID nuevo
        self._current = p
        self._load_into_editor(p)

    def _on_delete(self) -> None:
        if not self._current or self._current.path is None:
            return
        if self._current.is_default:
            QMessageBox.warning(self, "Eliminar",
                                "No se puede eliminar default.json.")
            return
        ret = QMessageBox.question(self, "Eliminar",
                                   f"¿Eliminar {self._current.path.name}?")
        if ret == QMessageBox.StandardButton.Yes:
            try:
                self._current.path.unlink()
            except OSError as e:
                QMessageBox.critical(self, "Eliminar", str(e))
                return
            self._current = None
            self._refresh_profile_list()

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar JSON",
                                              filter="JSON (*.json)")
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            QMessageBox.critical(self, "Importar", str(e))
            return
        p, issues = model.profile_from_dict(raw)
        errs = [i for i in issues if i.level == "error"]
        if errs:
            QMessageBox.warning(self, "Importar",
                                "El JSON importado tiene errores:\n" +
                                "\n".join(str(e) for e in errs))
        self._current = p
        self._current.path = None
        self._load_into_editor(p)

    def _on_export(self) -> None:
        p = self._collect_profile()
        path, _ = QFileDialog.getSaveFileName(self, "Exportar JSON",
                                              filter="JSON (*.json)")
        if not path:
            return
        try:
            Path(path).write_text(model.dumps_strict(p), encoding="utf-8")
        except OSError as e:
            QMessageBox.critical(self, "Exportar", str(e))

    # --- cierre ------------------------------------------------------------
    def closeEvent(self, event) -> None:
        try:
            self._hb_timer.stop()
            self._preview_timer.stop()
        except Exception:
            pass
        self.heartbeat.stop()  # borra runtime/pause (salida limpia)
        self.preview.quit()
        super().closeEvent(event)


def run(argv: list[str] | None = None) -> int:
    app = QApplication(argv or sys.argv)
    win = MainWindow()
    win.show()
    return app.exec()