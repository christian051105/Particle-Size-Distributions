"""
gui/home_tab.py
================
Landing tab: brief instructions + a button that opens a native file
dialog to pick the TGSD CSV. Emits file_selected(path) when a file 
is chosen; main_window.py listens for this and opens the Settings tab.
"""

import os

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFileDialog, QFrame, QSizePolicy, QDialog
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap

# Logos live alongside this file in gui/app/logos/. Any of the three
# missing/unreadable is tolerated -- the footer just shows whatever
# logos are actually present rather than failing the whole tab.

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logos")
LOGO_FILES = [
    ("Lancaster University", "LancasterUniversitylogo.png"),
    ("UKRI NERC", "UKRI_NERC_RGB.png"),
    ("ExaGeo", "exageo-logo-main.png"),
]
LOGO_MAX_HEIGHT = 56

INSTRUCTIONS = """
<h2>GSDFit: A Toolkit for Fitting Bimodal Grain-Size Distributions</h2>
<p>This tool fits bimodal statistical models (Bi-Gaussian, Bi-Weibull,
Bi-power-law, and Bi-Rosin-Rammler) to particle size distribution data.</p>
<p><b>Getting Started</b></p>
<ol>
<li>Click <b>Open CSV File</b> below and select a particle size dataset.</li>
<li>On the next tab, confirm how the file should be read, map the phi, size,
and weight columns, and select one or more models to fit.</li>
<li>Click each mode's peak on the plot to provide a starting estimate,
then review the fitted curves and export the results.</li>
</ol>
"""


class HomeTab(QWidget):
    file_selected = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 30, 40, 30)
        layout.setSpacing(20)

        text_label = QLabel(INSTRUCTIONS)
        text_label.setWordWrap(True)
        text_label.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(text_label)

        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(divider)

        self.open_button = QPushButton("Open CSV File...")
        self.open_button.setMinimumHeight(40)
        self.open_button.clicked.connect(self._on_open_clicked)
        layout.addWidget(self.open_button)

        self.status_label = QLabel("No file selected.")
        self.status_label.setStyleSheet("color: grey;")
        layout.addWidget(self.status_label)

        # -- footer: funder / partner logos -----------------------------
        # Built BEFORE the stretch below, and given stretch=0 when added,
        # so it always sits pinned near the bottom of the visible tab
        # instead of being pushed off-window by the stretch consuming
        # all remaining vertical space first.
        footer_divider = QFrame()
        footer_divider.setFrameShape(QFrame.Shape.HLine)
        footer_divider.setFrameShadow(QFrame.Shadow.Sunken)

        logo_row = QHBoxLayout()
        logo_row.setSpacing(30)
        logo_row.addStretch()
        any_logo_loaded = False
        for alt_text, filename in LOGO_FILES:
            logo_label = self._make_logo_label(filename, alt_text)
            if logo_label is None:
                # visible placeholder instead of silently vanishing --
                # makes a missing/unreadable file obvious rather than
                # looking identical to "everything's fine"
                logo_label = QLabel(f"[{alt_text} ({ASSETS_DIR}) logo not found]")
                logo_label.setStyleSheet("color: #b00020; font-size: 10px;")
            else:
                any_logo_loaded = True
            logo_row.addWidget(logo_label)
        logo_row.addStretch()
        # -- Citation Information ---------------------------------------------
        doi_url = "https://DOI.Placeholder" #"https://github.com/christian051105/Particle-Size-Distributions" # 
        citation_text_html = (
            "If you use this toolkit in a publication, please cite: "
            "McKay et al. (Year), {Placeholder Title/Journal}, doi: "
            f"<a href=\"{doi_url}\">{doi_url}</a>"
        )
        cite_label = QLabel(citation_text_html)
        cite_label.setWordWrap(True)
        cite_label.setTextFormat(Qt.TextFormat.RichText)
        cite_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        cite_label.setOpenExternalLinks(True)
               



        layout.addStretch()
        layout.addWidget(cite_label) 
        layout.addWidget(footer_divider)
        layout.addLayout(logo_row)

    def _make_logo_label(self, filename, alt_text):
        path = os.path.join(ASSETS_DIR, filename)
        if not os.path.exists(path):
            return None
        pixmap = QPixmap(path)
        if pixmap.isNull():
            return None
        pixmap = pixmap.scaledToHeight(
            LOGO_MAX_HEIGHT, Qt.TransformationMode.SmoothTransformation
        )
        label = QLabel()
        label.setPixmap(pixmap)
        label.setToolTip(alt_text)
        label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return label

    def _on_open_clicked(self):
        file_dialog = QFileDialog(self)
        file_dialog.setFileMode(QFileDialog.FileMode.ExistingFiles)
        file_dialog.setViewMode(QFileDialog.ViewMode.Detail)
        file_dialog.setNameFilter("*.csv *.txt;;All files (*)")
        file_dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)

        if file_dialog.exec() != QDialog.DialogCode.Accepted:
            return

        selected_files = file_dialog.selectedFiles()

        if not selected_files:
            print("No file selected.")
            return
    

        selected_names = ", ".join(selected_files)
        self.status_label.setText(f"Selected: {selected_names}")
        self.file_selected.emit(selected_files)
