"""
gui/settings_tab.py
====================
Everything that used to be terminal prompts in data_loading.py, as
widgets: header-row preview/selection, column mapping (phi/size/
weight), size-unit convention, phi bin width confirmation, which
model to fit, and where to save results. One "Confirm" button builds
the clean arrays and signals main_window to open the Plot tab.
"""

import os

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QLabel, QListWidget, QComboBox, QSpinBox, QPushButton,
    QLineEdit, QFileDialog, QMessageBox, QDoubleSpinBox,
    QCheckBox, QAbstractItemView, QTableWidget,QTableWidgetItem, QScrollArea, QSizePolicy,
)
from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import QAbstractItemView

from gsdfit.gui.data_prep import (
    preview_csv_lines, load_raw_table, build_arrays,
    detect_phi_bin_width, suggest_bin_width,
)
from gsdfit.code.results_store import RESULTS_PATH

import numpy as np

MODEL_CHOICES = [
    ("Bi-Gaussian", "bi_gaussian"),
    ("Bi-Length Biased Weibull", "bi_lb_weibull"),
    ("Bi-power-law", "bi_power_law"),
    ("Bi-Rosin-Rammler (PDF)", "bi_rr_pdf"),
    ("Bi-Rosin-Rammler (Cumulative)", "bi_rr_cdf"),
]

NONE_OPTION = "(none)"


class SettingsTab(QWidget):
    # emits (dataset_label:str, arrays:dict, model_keys:list[str], output_path:str)
    settings_confirmed = pyqtSignal(str, dict, list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.csv_path = None
        self.raw_df = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        self.file_label = QLabel("No file loaded yet.")
        self.file_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.file_label)

        # --- options layout -----------------------------------------------
        #Groups all options blocks together allowing scrolling in small windows
        options_scroll = QScrollArea()
        options_scroll.setObjectName("options_scroll")

        options_scroll.setStyleSheet("""
            QScrollArea#options_scroll,
            QScrollArea#options_scroll > QWidget {
                background: transparent;
            }
        """)
        options_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        options_scroll.setWidgetResizable(True)

        options_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )
        options_scroll.setMinimumHeight(400)

        options_container = QWidget()
        options_container.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred
        )
        options_container.setObjectName("options_container")
        options_container.setStyleSheet("""
            QWidget#options_container {
                background: transparent;
                border: none;
            }
        """)

        options_layout = QVBoxLayout(options_container)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(14)


        # --- header row selection -------------------------------------
        header_box = QGroupBox("1. Confirm header row")
        header_layout = QVBoxLayout(header_box)
        header_label = QLabel(
            "The row containing the column headers is detected automatically. "
            "Review the selection, then click \"Confirm\". To choose a different "
            "header row, change the header-row index and click \"Confirm\"."
        )
        header_label.setWordWrap(True)
        header_layout.addWidget(header_label)

        self.preview_list = QTableWidget()
        self.preview_list.setMaximumWidth(1100)
        self.preview_list.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        #self.preview_list.setMaximumHeight(160)
        self.preview_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.preview_list.cellDoubleClicked.connect(self._on_preview_row_clicked)
        header_layout.addWidget(self.preview_list)

        header_row_row = QHBoxLayout()
        header_row_row.addWidget(QLabel("Header-row index in the selected CSV file:"))
        self.header_row_spin = QSpinBox()
        self.header_row_spin.setRange(0, 19)
        header_row_row.addWidget(self.header_row_spin)
        self.load_columns_button = QPushButton("Confirm")
        self.load_columns_button.clicked.connect(self._on_load_columns)
        header_row_row.addWidget(self.load_columns_button)
        header_row_row.addStretch()
        header_layout.addLayout(header_row_row)
        options_layout.addWidget(header_box)

        # --- column mapping ---------------------------------------------
        mapping_box = QGroupBox("2. Map columns")
        mapping_box.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        mapping_form = QFormLayout(mapping_box)
        mapping_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )

        self.size_combo = QComboBox()
        self.weight_combo = QComboBox()
        self.density_combo = QComboBox()
        self.size_type_combo = QComboBox()

        for combo in (self.size_combo, self.weight_combo, self.density_combo, self.size_type_combo):
            combo.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Fixed,
            )

        self.density_combo.addItems(["Constant"])
        self.size_combo.currentIndexChanged.connect(self._try_suggest_bin_width)
        mapping_form.addRow("Particle size column:", self.size_combo)

        self.size_type_combo.addItems(["\u03a6 (phi)", "mm", "\u00b5m"])
        self.size_type_combo.currentIndexChanged.connect(self._try_suggest_bin_width)

        mapping_form.addRow("Particle size column is in:", self.size_type_combo)

        mapping_form.addRow("Weight / mass column:", self.weight_combo)

        mapping_form.addRow("Density (kg m⁻³; constant or column)", self.density_combo)

        options_layout.addWidget(mapping_box)


        # --- bin width ---------------------------------------------------
        bin_box = QGroupBox("3. Particle diameter bin width (phi)")
        bin_layout = QHBoxLayout(bin_box)
        bin_layout.addWidget(QLabel(
            "Required to make entropy comparable across datasets."
        ))
        self.bin_width_spin = QDoubleSpinBox()
        self.bin_width_spin.setRange(0.05, 5.0)
        self.bin_width_spin.setSingleStep(0.05)
        self.bin_width_spin.setValue(1.0)
        bin_layout.addWidget(self.bin_width_spin)
        self.bin_width_note = QLabel("")
        self.bin_width_note.setStyleSheet("color: grey;")
        bin_layout.addWidget(self.bin_width_note)
        bin_layout.addStretch()
        options_layout.addWidget(bin_box)

        # --- model + output ------------------------------------------------
        model_box = QGroupBox("4. Model(s) to fit and results file")
        model_box_layout = QVBoxLayout(model_box)
        model_instruction = QLabel(
            "Select one or more models. All selected models are fit from "
            "the same two peak selections on the next tab."
        )
        model_instruction.setWordWrap(True)
        model_box_layout.addWidget(model_instruction)

        self.model_checkboxes = {}

        CDF_MODEL_KEYS = {"bi_power_law", "bi_rr_cdf"}

        pdf_header = QLabel("<b>PDF models</b>")
        model_box_layout.addWidget(pdf_header)
        for label, key in MODEL_CHOICES:
            if key in CDF_MODEL_KEYS:
                continue
            cb = QCheckBox(label)
            if key == "bi_gaussian":
                cb.setChecked(True)
            self.model_checkboxes[key] = cb
            model_box_layout.addWidget(cb)

        cdf_header = QLabel("<b>CDF models</b>")
        model_box_layout.addWidget(cdf_header)
        for label, key in MODEL_CHOICES:
            if key not in CDF_MODEL_KEYS:
                continue
            cb = QCheckBox(label)
            self.model_checkboxes[key] = cb
            model_box_layout.addWidget(cb)

        self.power_law_note = QLabel(
            "Bi-power-law needs a physical size column (mm/\u00b5m) — "
            "select one above, or deselect Bi-power-law."
        )
        self.power_law_note.setStyleSheet("color: #a06000;")
        self.power_law_note.setWordWrap(True)
        self.power_law_note.setVisible(False)
        model_box_layout.addWidget(self.power_law_note)

        model_form = QFormLayout()
        output_row = QHBoxLayout()
        self.output_path_edit = QLineEdit()

        self._output_path_native_palette = self.output_path_edit.palette()

        output_path_default_palette = self.output_path_edit.palette()
        output_path_default_palette.setColor(
            output_path_default_palette.ColorRole.Base,
            self.palette().color(self.palette().ColorRole.Window),
        )
        self.output_path_edit.setPalette(output_path_default_palette)
        output_row.addWidget(self.output_path_edit)
        browse_button = QPushButton("Browse...")
        browse_button.clicked.connect(self._on_browse_output)
        output_row.addWidget(browse_button)
        output_container = QWidget()
        output_container.setLayout(output_row)
        output_label = QLabel("Automatically append results to a new or existing output file.")
        output_label.setMaximumWidth(400)
        output_label.setWordWrap(True)
        model_form.addRow(output_label, output_container)
        model_box_layout.addLayout(model_form)
        options_layout.addWidget(model_box)

        #--- add options layout to main layout --------------------------------
        options_scroll.setWidget(options_container)
        layout.addWidget(options_scroll)

        # --- confirm -----------------------------------------------------
        self.confirm_button = QPushButton("Confirm and Continue to Plot \u2192")
        self.confirm_button.setMinimumHeight(40)
        self.confirm_button.clicked.connect(self._on_confirm)
        layout.addWidget(self.confirm_button)

        #layout.addStretch()
        self._set_columns_enabled(False)

    # ---------------------------------------------------------------
    def _set_columns_enabled(self, enabled):
        for w in (self.size_combo, self.size_type_combo, self.weight_combo,
                   self.bin_width_spin, self.confirm_button):
            w.setEnabled(enabled)
        for cb in self.model_checkboxes.values():
            cb.setEnabled(enabled)

    def populate_table(self,lines):
        self.header_row_spin.setValue(self.header_row)
        header_row_array = lines[self.header_row].split(',')
        self.ncols = len(header_row_array)
        self.preview_list.setColumnCount(len(header_row_array))
        self.preview_list.setHorizontalHeaderLabels(header_row_array)

        datalines = lines[self.header_row+1:]
        self.preview_list.setRowCount(len(datalines))

        for r, line in enumerate(datalines):
            cells = line.split(',')
            for c,value in enumerate(cells):
                self.preview_list.setItem(r,c,QTableWidgetItem(str(value)))
        return

    def load_file(self, path):
        """Called by main_window when a file is selected on the Home tab."""
        self.csv_path = path
        self.raw_df = None
        self.file_label.setText(f"File: {os.path.basename(path)}  ({path})")
        self.preview_list.clear()
        try:
            lines = preview_csv_lines(path, n_preview_rows=50)
        except Exception as e:
            QMessageBox.warning(self, "Could Not Read File", str(e))
            return
        self._guess_header_row(lines)
        self.populate_table(lines)

        self._set_columns_enabled(False)

    def _guess_header_row(self,lines):
        for i,line in enumerate(lines):
            nonEmptyMask = np.array(line.split(',')) != ''
            nrows = nonEmptyMask.shape[0]
            if nonEmptyMask.all() == True:
                break
        self.header_row = i
        self.nrows=nrows

    def _on_preview_row_clicked(self, idx):
        self.header_row_spin.setValue(idx+self.header_row+1)

    def _on_load_columns(self):
        if not self.csv_path:
            QMessageBox.warning(self, "No File Selected", "Select a CSV file first.")
            return
        if self.header_row != self.header_row_spin.value():
            self.header_row = self.header_row_spin.value()
            self.populate_table(preview_csv_lines(self.csv_path, n_preview_rows=50))
        header_row=self.header_row
        try:
            self.raw_df = load_raw_table(self.csv_path, header_row)
        except Exception as e:
            QMessageBox.warning(self, "Could Not Parse File",
                                 f"Could not read the table using header row "
                                 f"{header_row}:\n{e}")
            return

        cols = list(self.raw_df.columns)

        if not cols:
            QMessageBox.warning(self, "No Columns Found",
                                 "The selected header row produced no columns. "
                                 "Try a different row.")
            return

        if len(cols)<self.ncols:
            for i in range(self.ncols-len(cols)):
                cols.append("")

        self.preview_list.setHorizontalHeaderLabels(cols)
        for combo in (self.size_combo, self.weight_combo,self.density_combo):
            combo.clear()
        self.size_combo.addItems(cols)
        self.weight_combo.addItems([NONE_OPTION] + cols)
        self.density_combo.addItems(["Constant"] + cols)

        # best-effort guesses
        guessed_phi_idx = None
        guessed_size_idx = None
        for i, c in enumerate(cols):
            lc = c.lower()
            if "weight" in lc or "wt" in lc or "mass" in lc:
                self.weight_combo.setCurrentText(c)
            if guessed_phi_idx is None and ("phi" in lc or "\u03a6" in lc):
                guessed_phi_idx = i
            if guessed_size_idx is None and (any(tok in lc for tok in ("size", "diameter", "d_mm")) or lc.strip() == "mm"):
                guessed_size_idx = i

        if guessed_phi_idx is not None:
            self.size_combo.setCurrentIndex(guessed_phi_idx)
            self.size_type_combo.setCurrentText("\u03a6 (phi)")
        elif guessed_size_idx is not None:
            self.size_combo.setCurrentIndex(guessed_size_idx)
            self.size_type_combo.setCurrentText("mm")

        self._set_columns_enabled(True)
        self._try_suggest_bin_width()


    def _try_suggest_bin_width(self):
        """Best-effort bin-width suggestion straight from the raw phi
        column, so the user gets a sensible default without needing to
        confirm first."""
        try:
            import numpy as np
            import pandas as pd
            size_col = self.size_combo.currentText()
            size_raw = pd.to_numeric(self.raw_df[size_col], errors="coerce").dropna().to_numpy()
            size_type = self._current_size_type()
            if size_type == "mm":
                with np.errstate(divide="ignore", invalid="ignore"):
                    phi_raw = -np.log2(size_raw)
            elif size_type == "\u00b5m":
                with np.errstate(divide="ignore", invalid="ignore"):
                    phi_raw = -np.log2(size_raw / 1000.0)
            else:
                phi_raw = size_raw
            phi_raw = phi_raw[np.isfinite(phi_raw)]
            self.suggest_bin_width_from_phi(phi_raw)
        except Exception:
            pass

    def _current_size_type(self):
        """Map the size-type combo's display text to the internal key
        used by data_prep.build_arrays."""
        text = self.size_type_combo.currentText()
        if text.startswith("\u03a6"):
            return "phi"
        return text  # "mm" or "\u00b5m"


    def _on_browse_output(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Choose or create a results CSV",
            self.output_path_edit.text(),
            "CSV files (*.csv)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if path:
            if not path.lower().endswith(".csv"):
                path += ".csv"
            self.output_path_edit.setText(path)
            self.output_path_edit.setPalette(self._output_path_native_palette)

    def _selected_model_keys(self):
        return [key for key in self.model_checkboxes if self.model_checkboxes[key].isChecked()]

    def _on_confirm(self):
        if self.raw_df is None:
            QMessageBox.warning(self, "Not Ready", "Load the columns before confirming.")
            return

        size_col = self.size_combo.currentText()
        weight_col = self.weight_combo.currentText()
        weight_col = None if weight_col == NONE_OPTION else weight_col
        density_col = self.density_combo.currentText()

        model_keys = self._selected_model_keys()
        if not model_keys:
            QMessageBox.warning(self, "No Model Selected",
                                 "Select at least one model to fit.")
            return
        if not size_col:
            QMessageBox.warning(self, "Grain-Size Column Required",
                                 "All models require a grain-size column (\u03a6, mm, or \u00b5m).")
            return
        if weight_col is None:
            QMessageBox.warning(self, "Weight Column Required",
                                 "All models require a weight/mass column.")
            return

        mapping = {"size": size_col, "size_type": self._current_size_type(), "weight": weight_col,"density":density_col}

        try:
            arrays = build_arrays(self.raw_df, mapping,
                      phi_bin_width=self.bin_width_spin.value())  # phi is bin centres
        except ValueError as e:
            QMessageBox.warning(self, "Could Not Build Data", str(e))
            return

        if arrays["n_points"] == 0:
            QMessageBox.warning(self, "No Valid Rows",
                                 "No valid rows were found. Check your column mapping.")
            return

        arrays["phi_bin_width"] = self.bin_width_spin.value()

        dataset_label = os.path.basename(self.csv_path).rsplit(".", 1)[0]
        output_path = self.output_path_edit.text().strip() or RESULTS_PATH
        self.settings_confirmed.emit(dataset_label, arrays, model_keys, output_path)

    # called after load_columns, once we know phi values, to suggest a bin width
    def suggest_bin_width_from_phi(self, phi):
        detected = detect_phi_bin_width(phi)
        suggested = suggest_bin_width(detected)
        self.bin_width_spin.setValue(suggested)
        if detected is not None:
            self.bin_width_note.setText(f"(detected ~{detected:.3f})")
        else:
            self.bin_width_note.setText("(could not auto-detect)")
