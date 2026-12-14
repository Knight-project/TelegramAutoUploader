"""
app.py -- AutoTelegram Uploader (PyQt6 UI)
Run:  python src/app.py
"""
import sys, pathlib, threading, time, os
from datetime import datetime
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QScrollArea, QFrame,
    QFileDialog, QMessageBox, QDialog, QComboBox, QCheckBox, QRadioButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMenu,
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QUrl
from PyQt6.QtGui import QFont, QPalette, QColor, QDesktopServices, QIcon, QPixmap, QPainter, QPolygonF
from PyQt6.QtCore import QPointF

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import config as cfg_mod
import db
from telegram_client import TGClient
from watcher import FolderWatcher
from uploader import UploadWorker

# ── Palette ───────────────────────────────────────────────────────────────────
BG       = "#0b0d14"
PANEL    = "#111420"
CARD     = "#171b2b"
CARD_HOV = "#1d2236"
BORD     = "#262b42"
ACC      = "#7c5cfc"
ACC2     = "#9378ff"
TEXT     = "#e6e9f8"
MUTE     = "#7b829e"
OK       = "#2ecc71"
WARN     = "#f5a623"
ERR      = "#ef4757"

ST_COL   = {"done": OK, "uploading": ACC2, "error": ERR, "pending": MUTE}
ST_RANK  = {"uploading": 0, "error": 1, "pending": 2, "done": 3}
ROW_BG   = {"uploading": "#1b1836", "done": "", "error": "#29161b", "pending": ""}

SORT_ROLE = Qt.ItemDataRole.UserRole + 1


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fmt_size(num_bytes: int | None) -> str:
    if num_bytes is None or num_bytes < 0:
        return "—"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def _fmt_speed(bps: float | None) -> str:
    if not bps or bps <= 0:
        return ""
    return f"{_fmt_size(int(bps))}/s"


def _make_app_icon() -> QIcon:
    """Create a clean vector-rendered app icon for window, taskbar, and dialogs."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Rounded square background
        p.setBrush(QColor(ACC))
        p.setPen(Qt.PenStyle.NoPen)
        r = size * 0.22
        p.drawRoundedRect(0, 0, size, size, r, r)
        # Upward upload arrow / paper-plane motif
        p.setBrush(QColor("white"))
        s = size / 64.0
        arrow = QPolygonF([
            QPointF(32 * s, 12 * s),
            QPointF(16 * s, 31 * s),
            QPointF(26 * s, 31 * s),
            QPointF(26 * s, 44 * s),
            QPointF(38 * s, 44 * s),
            QPointF(38 * s, 31 * s),
            QPointF(48 * s, 31 * s),
        ])
        p.drawPolygon(arrow)
        p.drawRoundedRect(int(18 * s), int(48 * s), int(28 * s), max(2, int(4 * s)), 2 * s, 2 * s)
        p.end()
        icon.addPixmap(pm)
    return icon


def _btn(text, bg=ACC, fg="white", w=None, h=30, radius=7, border=None, hover_bg=None):
    b = QPushButton(text)
    if w is not None:
        b.setFixedSize(w, h)
    else:
        b.setFixedHeight(h)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    hov = hover_bg or (ACC2 if bg == ACC else BORD)
    bdr = f"1px solid {border}" if border else "none"
    b.setStyleSheet(
        f"QPushButton{{background:{bg};color:{fg};border-radius:{radius}px;"
        f"border:{bdr};font-weight:600;font-size:12px;padding:2px 12px 3px 12px;}}"
        f"QPushButton:hover{{background:{hov};}}"
        f"QPushButton:disabled{{background:{CARD};color:{MUTE};border:1px solid {BORD};}}"
    )
    return b


class _SortItem(QTableWidgetItem):
    """QTableWidgetItem that sorts by SORT_ROLE when set, else case-insensitive text."""

    def __lt__(self, other):
        if isinstance(other, QTableWidgetItem):
            a = self.data(SORT_ROLE)
            b = other.data(SORT_ROLE)
            if a is not None and b is not None:
                try:
                    return a < b
                except TypeError:
                    pass
            return self.text().lower() < other.text().lower()
        return super().__lt__(other)


# ── Ask Dialog ────────────────────────────────────────────────────────────────

class AskDialog(QDialog):
    def __init__(self, parent, title, prompt, password=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setFixedSize(420, 165)
        self.setStyleSheet(f"QDialog{{background:{BG};color:{TEXT};}}")
        self.result_text = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        lbl = QLabel(prompt)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color:{TEXT};background:transparent;font-size:12px;")
        lay.addWidget(lbl)
        self._entry = QLineEdit()
        if password:
            self._entry.setEchoMode(QLineEdit.EchoMode.Password)
        self._entry.setFixedHeight(34)
        self._entry.setStyleSheet(
            f"QLineEdit{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
            f"border-radius:7px;padding:4px 10px;font-size:12px;}}"
            f"QLineEdit:focus{{border:1px solid {ACC};}}"
        )
        lay.addWidget(self._entry)
        bf = QHBoxLayout()
        bf.setSpacing(8)
        bf.addStretch()
        cancel = _btn("Cancel", bg=CARD, fg=TEXT, w=90, border=BORD)
        cancel.clicked.connect(self.reject)
        ok = _btn("OK", w=90)
        ok.clicked.connect(self._ok)
        self._entry.returnPressed.connect(self._ok)
        bf.addWidget(cancel)
        bf.addWidget(ok)
        lay.addLayout(bf)

    def _ok(self):
        self.result_text = self._entry.text()
        self.accept()


# ── Channel Dialog ───────────────────────────────────────────────────────────

class ChannelDialog(QDialog):
    _sig_channels = pyqtSignal(object, object)  # channels list or None, error or None

    def __init__(self, parent, tg_client=None, allow_skip: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Link Telegram Channel")
        self.setFixedSize(440, 245)
        self.setStyleSheet(f"QDialog{{background:{BG};color:{TEXT};}}")
        self._tg = tg_client
        self._channels: list[tuple[int, str]] = []
        self.choice = None  # ("create", title) | ("existing", (cid, title))
        self._sig_channels.connect(self._on_channels_loaded)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)

        self._rb_new = QRadioButton("Create a new private channel")
        self._rb_new.setChecked(True)
        self._rb_new.setStyleSheet(f"color:{TEXT};font-size:12px;font-weight:600;")
        lay.addWidget(self._rb_new)

        self._new_entry = QLineEdit()
        self._new_entry.setPlaceholderText("Enter new channel title...")
        self._new_entry.setFixedHeight(34)
        self._new_entry.setStyleSheet(
            f"QLineEdit{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
            f"border-radius:7px;padding:4px 10px;font-size:12px;}}"
            f"QLineEdit:focus{{border:1px solid {ACC};}}"
        )
        lay.addWidget(self._new_entry)

        self._rb_exist = QRadioButton("Use an existing channel")
        self._rb_exist.setStyleSheet(f"color:{TEXT};font-size:12px;font-weight:600;")
        lay.addWidget(self._rb_exist)

        self._combo = QComboBox()
        self._combo.setFixedHeight(34)
        self._combo.setEnabled(False)
        self._combo.addItem("Loading channels..." if tg_client else "Connect to Telegram first")
        self._combo.setStyleSheet(
            f"QComboBox{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
            f"border-radius:7px;padding:4px 10px;font-size:12px;}}"
            f"QComboBox::drop-down{{border:none;}}"
            f"QComboBox QAbstractItemView{{background:{CARD};color:{TEXT};border:1px solid {BORD};selection-background-color:{BORD};}}"
        )
        lay.addWidget(self._combo)

        self._rb_new.toggled.connect(self._sync_mode)
        self._rb_exist.toggled.connect(self._sync_mode)

        bf = QHBoxLayout()
        bf.setSpacing(8)
        bf.addStretch()
        cancel = _btn("Skip" if allow_skip else "Cancel", bg=CARD, fg=TEXT, w=90, border=BORD)
        cancel.clicked.connect(self.reject)
        ok = _btn("Link", w=90)
        ok.clicked.connect(self._ok)
        self._new_entry.returnPressed.connect(self._ok)
        bf.addWidget(cancel)
        bf.addWidget(ok)
        lay.addLayout(bf)

        if self._tg:
            threading.Thread(target=self._load_channels, daemon=True).start()

    def _sync_mode(self):
        use_new = self._rb_new.isChecked()
        self._new_entry.setEnabled(use_new)
        self._combo.setEnabled((not use_new) and bool(self._channels))

    def _load_channels(self):
        try:
            if not self._tg.is_connected():
                self._sig_channels.emit([], "Not connected to Telegram")
                return
            chans = self._tg.list_channels()
            self._sig_channels.emit(chans, None)
        except Exception as exc:
            self._sig_channels.emit([], str(exc).strip() or type(exc).__name__)

    def _on_channels_loaded(self, chans, err):
        self._combo.clear()
        self._channels = chans or []
        if err:
            self._combo.addItem(f"Unavailable: {err[:45]}")
        elif not self._channels:
            self._combo.addItem("No channels found")
        else:
            for cid, title in self._channels:
                self._combo.addItem(title, cid)
        self._sync_mode()

    def _ok(self):
        if self._rb_new.isChecked():
            title = self._new_entry.text().strip()
            if not title:
                self.reject()
                return
            self.choice = ("create", title)
            self.accept()
        else:
            idx = self._combo.currentIndex()
            if 0 <= idx < len(self._channels):
                self.choice = ("existing", self._channels[idx])
                self.accept()
            else:
                self.reject()


# ── Folder Row ───────────────────────────────────────────────────────────────

class FolderRow(QFrame):
    clicked = pyqtSignal(int)

    def __init__(self, row, parent=None):
        super().__init__(parent)
        self._id = row["id"]
        linked = bool(row["channel_id"])
        name = pathlib.Path(row["local_path"]).name or row["local_path"]
        ch_title = row["channel_title"] or ("Linked" if linked else "No channel")
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(row["local_path"])

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        dot = QLabel("●")
        dot.setStyleSheet(f"color:{OK if linked else WARN};font-size:9px;background:transparent;")
        dot.setFixedWidth(12)
        lay.addWidget(dot)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        lbl = QLabel(name)
        lbl.setStyleSheet(f"color:{TEXT};font-size:12px;font-weight:600;background:transparent;")
        sub = QLabel(ch_title)
        sub.setStyleSheet(f"color:{MUTE};font-size:10px;background:transparent;")
        text_col.addWidget(lbl)
        text_col.addWidget(sub)
        lay.addLayout(text_col, 1)
        self.set_selected(False)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._id)

    def set_selected(self, yes):
        self._selected = yes
        if yes:
            self.setStyleSheet(
                f"FolderRow{{background:{CARD};border:1px solid {BORD};"
                f"border-left:3px solid {ACC};border-radius:8px;}}"
            )
        else:
            self.setStyleSheet(
                f"FolderRow{{background:transparent;border:1px solid transparent;border-radius:8px;}}"
                f"FolderRow:hover{{background:{CARD_HOV};}}"
            )


# ── Main Window ───────────────────────────────────────────────────────────────

class App(QMainWindow):
    # uid, status, pct, speed, error
    _sig_status = pyqtSignal(int, str, object, object, object)
    # title, prompt, password, threading.Event, result_list
    _sig_ask = pyqtSignal(str, str, bool, object, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AutoTelegram Uploader")
        self.resize(1060, 680)
        self.setMinimumSize(820, 520)
        self.setStyleSheet(f"QMainWindow{{background:{BG};}}")
        self._tray_icon = None
        self._cfg = cfg_mod.load()
        self._tg = self._watcher = self._worker = None
        self._running = False
        self._connect_lock = threading.Lock()
        self._sel_fid = None
        self._frows: dict[int, FolderRow] = {}
        self._upload_times: dict[int, tuple[float, float]] = {}
        self._last_ui_ts: dict[int, float] = {}
        self._sig_status.connect(self._on_status_ui)
        self._sig_ask.connect(self._on_ask_dialog)
        self._build_ui()
        self._build_settings()
        self._setup_tray()
        self._refresh_folders()
        self._try_auto_connect()

    def _build_ui(self):
        root = QWidget()
        root.setStyleSheet(f"background:{BG};")
        self.setCentralWidget(root)
        vlay = QVBoxLayout(root)
        vlay.setContentsMargins(0, 0, 0, 0)
        vlay.setSpacing(0)

        # ── Top Titlebar ──
        tb = QWidget()
        tb.setObjectName("titlebar")
        tb.setFixedHeight(52)
        tb.setStyleSheet(f"QWidget#titlebar{{background:{PANEL};border-bottom:1px solid {BORD};}}")
        tblay = QHBoxLayout(tb)
        tblay.setContentsMargins(16, 0, 14, 0)
        tblay.setSpacing(10)

        title_lbl = QLabel("AutoTelegram Uploader")
        title_lbl.setStyleSheet(f"color:{TEXT};font-weight:bold;font-size:13px;background:transparent;border:none;")
        tblay.addWidget(title_lbl)

        self._stlbl = QLabel("Not connected")
        self._stlbl.setFixedHeight(24)
        self._stlbl.setMaximumWidth(420)
        self._stlbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._set_status_pill("Not connected", ERR)
        tblay.addWidget(self._stlbl)
        tblay.addStretch()

        settings_btn = _btn("⚙ Settings", bg=CARD, fg=TEXT, w=102, h=32, border=BORD)
        settings_btn.clicked.connect(self._open_settings)
        tblay.addWidget(settings_btn)

        self._tbtn = _btn("▶ Start", bg=ACC, fg="white", w=98, h=32)
        self._tbtn.clicked.connect(self._toggle)
        tblay.addWidget(self._tbtn)
        vlay.addWidget(tb)

        # ── Body: Sidebar + Main ──
        body = QWidget()
        body.setStyleSheet(f"background:{BG};")
        blay = QHBoxLayout(body)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.setSpacing(0)

        # Sidebar
        sb = QWidget()
        sb.setObjectName("sidebar")
        sb.setFixedWidth(256)
        sb.setStyleSheet(f"QWidget#sidebar{{background:{PANEL};border-right:1px solid {BORD};}}")
        slay = QVBoxLayout(sb)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(0)

        shdr = QWidget()
        shdr.setStyleSheet("background:transparent;")
        shdrlay = QHBoxLayout(shdr)
        shdrlay.setContentsMargins(14, 14, 12, 8)
        folders_lbl = QLabel("WATCHED FOLDERS")
        folders_lbl.setStyleSheet(f"color:{MUTE};font-size:10px;font-weight:bold;letter-spacing:0.6px;")
        shdrlay.addWidget(folders_lbl)
        shdrlay.addStretch()
        add_btn = _btn("+ Add", bg=ACC, fg="white", w=64, h=26, radius=6)
        add_btn.clicked.connect(self._add_folder)
        shdrlay.addWidget(add_btn)
        slay.addWidget(shdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(
            f"QScrollArea{{background:transparent;border:none;}}"
            f"QScrollBar:vertical{{background:{PANEL};width:5px;}}"
            f"QScrollBar::handle:vertical{{background:{BORD};border-radius:2px;}}"
        )
        self._folder_container = QWidget()
        self._folder_container.setStyleSheet("background:transparent;")
        self._folder_vlay = QVBoxLayout(self._folder_container)
        self._folder_vlay.setContentsMargins(8, 2, 8, 8)
        self._folder_vlay.setSpacing(4)
        self._folder_vlay.addStretch()
        scroll.setWidget(self._folder_container)
        slay.addWidget(scroll, 1)

        self._rm_btn = QPushButton("Remove selected")
        self._rm_btn.setFixedHeight(34)
        self._rm_btn.setEnabled(False)
        self._rm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rm_btn.setStyleSheet(
            f"QPushButton{{background:{PANEL};color:{ERR};border:none;border-top:1px solid {BORD};"
            f"font-size:11px;font-weight:600;}}"
            f"QPushButton:hover{{background:{CARD};}}"
            f"QPushButton:disabled{{color:{MUTE};background:{PANEL};}}"
        )
        self._rm_btn.clicked.connect(self._remove_folder)
        slay.addWidget(self._rm_btn)
        blay.addWidget(sb)

        # Main Area
        main = QWidget()
        main.setStyleSheet(f"background:{BG};")
        mlay = QVBoxLayout(main)
        mlay.setContentsMargins(20, 18, 20, 14)
        mlay.setSpacing(12)

        # Detail Card
        dc = QFrame()
        dc.setStyleSheet(f"QFrame{{background:{CARD};border-radius:12px;border:1px solid {BORD};}}")
        dclay = QVBoxLayout(dc)
        dclay.setContentsMargins(18, 14, 18, 14)
        dclay.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self._dname = QLabel("Select a folder")
        self._dname.setStyleSheet(f"color:{TEXT};font-size:16px;font-weight:bold;border:none;background:transparent;")
        top_row.addWidget(self._dname, 1)
        self._open_dir_btn = _btn("Open folder", bg=PANEL, fg=TEXT, w=106, h=30, border=BORD)
        self._open_dir_btn.setEnabled(False)
        self._open_dir_btn.clicked.connect(self._open_selected_folder)
        top_row.addWidget(self._open_dir_btn)
        dclay.addLayout(top_row)

        self._dpath = QLabel("Choose a folder from the left sidebar or click + Add")
        self._dpath.setStyleSheet(f"color:{MUTE};font-size:11px;border:none;background:transparent;")
        dclay.addWidget(self._dpath)

        chan_row = QHBoxLayout()
        chan_row.setContentsMargins(0, 4, 0, 0)
        chan_row.setSpacing(8)
        self._dchan = QLabel("")
        self._dchan.setStyleSheet(f"color:{MUTE};font-size:12px;border:none;background:transparent;")
        chan_row.addWidget(self._dchan, 1)
        self._rec_chk = QCheckBox("Include subfolders")
        self._rec_chk.setEnabled(False)
        self._rec_chk.setStyleSheet(f"QCheckBox{{color:{MUTE};font-size:11px;background:transparent;}}")
        self._rec_chk.toggled.connect(self._toggle_recursive)
        chan_row.addWidget(self._rec_chk)
        self._chanbtn = _btn("Link channel", bg=PANEL, fg=TEXT, w=120, h=30, border=BORD)
        self._chanbtn.setEnabled(False)
        self._chanbtn.clicked.connect(self._change_channel)
        chan_row.addWidget(self._chanbtn)
        self._upbtn = _btn("Upload existing", bg=ACC, fg="white", w=135, h=30)
        self._upbtn.setEnabled(False)
        self._upbtn.clicked.connect(self._upload_existing)
        chan_row.addWidget(self._upbtn)
        dclay.addLayout(chan_row)
        mlay.addWidget(dc)

        # File Table Toolbar
        lhdr = QHBoxLayout()
        lhdr.setContentsMargins(0, 2, 0, 0)
        lhdr.setSpacing(8)
        log_lbl = QLabel("FILES")
        log_lbl.setStyleSheet(f"color:{MUTE};font-size:10px;font-weight:bold;letter-spacing:0.6px;")
        lhdr.addWidget(log_lbl)

        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Filter files...")
        self._search_box.setFixedHeight(28)
        self._search_box.setMaximumWidth(230)
        self._search_box.setStyleSheet(
            f"QLineEdit{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
            f"border-radius:6px;padding:2px 10px;font-size:11px;}}"
            f"QLineEdit:focus{{border:1px solid {ACC};}}"
        )
        self._search_box.textChanged.connect(self._apply_table_filter)
        lhdr.addWidget(self._search_box)

        self._status_filter = QComboBox()
        self._status_filter.addItems(["All", "Uploaded", "Pending", "Failed"])
        self._status_filter.setFixedHeight(28)
        self._status_filter.setStyleSheet(
            f"QComboBox{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
            f"border-radius:6px;padding:2px 10px;font-size:11px;}}"
            f"QComboBox::drop-down{{border:none;}}"
            f"QComboBox QAbstractItemView{{background:{CARD};color:{TEXT};border:1px solid {BORD};selection-background-color:{BORD};}}"
        )
        self._status_filter.currentTextChanged.connect(self._apply_table_filter)
        lhdr.addWidget(self._status_filter)

        lhdr.addStretch()
        retry_btn = _btn("Retry failed", bg="transparent", fg=WARN, w=104, h=28, border=WARN, hover_bg=CARD)
        retry_btn.clicked.connect(self._retry)
        lhdr.addWidget(retry_btn)

        clear_btn = _btn("Clear ▾", bg=CARD, fg=MUTE, w=82, h=28, border=BORD)
        clear_menu = QMenu(clear_btn)
        clear_menu.setStyleSheet(
            f"QMenu{{background:{CARD};color:{TEXT};border:1px solid {BORD};border-radius:6px;}}"
            f"QMenu::item{{padding:6px 14px;}}"
            f"QMenu::item:selected{{background:{BORD};}}"
        )
        act_clear_done = clear_menu.addAction("Clear uploaded")
        act_clear_all = clear_menu.addAction("Clear all history")
        act_clear_done.triggered.connect(lambda: self._clear_history(only_done=True))
        act_clear_all.triggered.connect(lambda: self._clear_history(only_done=False))
        clear_btn.setMenu(clear_menu)
        lhdr.addWidget(clear_btn)
        mlay.addLayout(lhdr)

        # File Table
        self._tbl = QTableWidget()
        self._tbl.setColumnCount(5)
        self._tbl.setHorizontalHeaderLabels(["File", "Size", "Status", "Uploaded", ""])
        hdr = self._tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self._tbl.setColumnWidth(1, 86)
        self._tbl.setColumnWidth(2, 168)
        self._tbl.setColumnWidth(3, 128)
        self._tbl.setColumnWidth(4, 42)
        self._tbl.verticalHeader().setVisible(False)
        self._tbl.verticalHeader().setDefaultSectionSize(36)
        self._tbl.setShowGrid(False)
        self._tbl.setWordWrap(False)
        self._tbl.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self._tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tbl.setAlternatingRowColors(False)
        self._tbl.setSortingEnabled(True)
        hdr.setSortIndicatorShown(True)
        hdr.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._header_ctx_menu)
        self._tbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tbl.customContextMenuRequested.connect(self._table_ctx_menu)
        self._tbl.setStyleSheet(
            f"QTableWidget{{background:{CARD};border:1px solid {BORD};border-radius:10px;"
            f"color:{TEXT};font-size:12px;outline:none;}}"
            f"QTableWidget::item{{padding:4px 10px;border:none;border-bottom:1px solid {PANEL};}}"
            f"QTableWidget::item:selected{{background:{CARD_HOV};color:{TEXT};}}"
            f"QHeaderView::section{{background:{PANEL};color:{MUTE};font-size:10px;"
            f"font-weight:bold;border:none;border-bottom:1px solid {BORD};padding:7px 10px;}}"
            f"QHeaderView::section:hover{{background:{BORD};color:{TEXT};}}"
            f"QScrollBar:vertical{{background:{CARD};width:6px;}}"
            f"QScrollBar::handle:vertical{{background:{BORD};border-radius:3px;}}"
        )
        self._tbl.setRowCount(0)
        mlay.addWidget(self._tbl, 1)

        self._slbl = QLabel("")
        self._slbl.setStyleSheet(f"color:{MUTE};font-size:11px;")
        mlay.addWidget(self._slbl)
        blay.addWidget(main, 1)
        vlay.addWidget(body, 1)

    def _set_status_pill(self, text: str, color: str, full_detail: str | None = None):
        short = text if len(text) <= 55 else text[:52] + "..."
        self._stlbl.setText(f"● {short}")
        self._stlbl.setToolTip(full_detail or text)
        self._stlbl.setStyleSheet(
            f"QLabel{{color:{color};background:{CARD};border:1px solid {BORD};"
            f"border-radius:12px;padding:2px 10px 3px 10px;font-size:11px;font-weight:600;}}"
        )

    def _find_row_by_uid(self, uid: int) -> int | None:
        for r in range(self._tbl.rowCount()):
            item0 = self._tbl.item(r, 0)
            if item0 and item0.data(Qt.ItemDataRole.UserRole) == uid:
                return r
        return None

    def _header_ctx_menu(self, pos):
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu{{background:{CARD};color:{TEXT};border:1px solid {BORD};border-radius:6px;}}"
            f"QMenu::item{{padding:6px 16px;}}"
            f"QMenu::item:selected{{background:{BORD};}}"
        )
        reset_act = menu.addAction("Reset sort")
        act = menu.exec(self._tbl.horizontalHeader().mapToGlobal(pos))
        if act == reset_act:
            self._tbl.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            if self._sel_fid:
                self._refresh_log(self._sel_fid)

    def _table_ctx_menu(self, pos):
        idx = self._tbl.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.row()
        item0 = self._tbl.item(row, 0)
        if not item0:
            return
        uid = item0.data(Qt.ItemDataRole.UserRole)
        urow = db.get_upload(uid)
        if not urow:
            return

        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu{{background:{CARD};color:{TEXT};border:1px solid {BORD};border-radius:6px;}}"
            f"QMenu::item{{padding:6px 16px;}}"
            f"QMenu::item:selected{{background:{BORD};}}"
        )
        err_act = menu.addAction("View error details") if urow["error"] else None
        retry_act = menu.addAction("Retry upload") if urow["status"] == "error" else None
        open_act = menu.addAction("Open containing folder")
        menu.addSeparator()
        del_act = menu.addAction("Remove from list")

        act = menu.exec(self._tbl.viewport().mapToGlobal(pos))
        if act is None:
            return
        if act == err_act:
            QMessageBox.warning(self, "Upload Error", f"{urow['filename']}\n\n{urow['error']}")
        elif act == retry_act:
            db.set_upload_status(uid, "pending")
            if self._worker:
                self._worker.process_pending()
            self._refresh_log(self._sel_fid)
        elif act == open_act:
            parent_dir = str(pathlib.Path(urow["filepath"]).parent)
            if os.path.isdir(parent_dir):
                QDesktopServices.openUrl(QUrl.fromLocalFile(parent_dir))
            else:
                QMessageBox.information(self, "Folder Missing", f"Folder not found:\n{parent_dir}")
        elif act == del_act:
            self._delete_upload(uid)

    def _apply_table_filter(self):
        query = self._search_box.text().strip().lower()
        filt = self._status_filter.currentText()
        for r in range(self._tbl.rowCount()):
            item0 = self._tbl.item(r, 0)
            st_item = self._tbl.item(r, 2)
            if not item0 or not st_item:
                continue
            fname = item0.text().lower()
            st_key = st_item.data(Qt.ItemDataRole.UserRole) or ""
            match_q = (not query) or (query in fname)
            if filt == "All":
                match_f = True
            elif filt == "Uploaded":
                match_f = st_key == "done"
            elif filt == "Pending":
                match_f = st_key in ("pending", "uploading")
            elif filt == "Failed":
                match_f = st_key == "error"
            else:
                match_f = True
            self._tbl.setRowHidden(r, not (match_q and match_f))

    def _setup_tray(self):
        try:
            from PIL import Image, ImageDraw
            import pystray
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rectangle([0, 0, 63, 63], fill=(124, 92, 252, 255))
            d.polygon([(32, 10), (20, 28), (27, 28), (27, 54), (37, 54), (37, 28), (44, 28)], fill="white")
            menu = pystray.Menu(
                pystray.MenuItem("Show",
                    lambda icon, item: self._sig_status.emit(-1, "show", None, None, None),
                    default=True),
                pystray.MenuItem("Exit",
                    lambda icon, item: self._sig_status.emit(-1, "quit", None, None, None)),
            )
            self._tray_icon = pystray.Icon("AutoTelegram", img, "AutoTelegram Uploader", menu)
            threading.Thread(target=self._tray_icon.run, daemon=True).start()
        except ImportError:
            self._tray_icon = None

    def _format_status_text(self, status: str, pct: float | None = None,
                            speed: float | None = None, error: str | None = None) -> str:
        if status == "done":
            return "Uploaded"
        if status == "pending":
            return "Pending"
        if status == "uploading":
            pct_i = int((pct or 0.0) * 100)
            spd = _fmt_speed(speed)
            return f"Uploading {pct_i}% • {spd}" if spd else f"Uploading {pct_i}%"
        if status == "error":
            if error:
                short_err = error.splitlines()[0]
                if len(short_err) > 22:
                    short_err = short_err[:19] + "..."
                return f"Failed: {short_err}"
            return "Failed"
        return status

    def _on_status_ui(self, uid, status, pct, speed, error):
        if uid < 0:
            if uid == -1:
                if status == "show":
                    self.showNormal(); self.raise_(); self.activateWindow()
                elif status == "quit":
                    self._on_close()
            elif uid in (-2, -8):
                msg = status[4:] if status.startswith("err:") else status
                self._set_status_pill(msg, ERR, full_detail=error or msg)
            elif uid == -3 and status == "refresh":
                self._refresh_folders()
                if self._sel_fid:
                    self._sel_folder(self._sel_fid)
            elif uid == -4 and status.startswith("st:"):
                self._set_status_pill(status[3:], OK)
            elif uid == -6:
                self._set_status_pill("Connected", OK)
                if self._cfg.get("auto_start") and not self._running and db.list_folders():
                    QTimer.singleShot(100, self._start)
            elif uid == -7:
                self._set_status_pill("Auth failed — check Settings", ERR)
            return

        row_i = self._find_row_by_uid(uid)
        if row_i is None:
            if self._sel_fid:
                urow = db.get_upload(uid)
                if urow and urow["folder_id"] == self._sel_fid:
                    self._refresh_log(self._sel_fid)
            return

        # Capture item references before any setText() so sorting cannot shift targets mid-update
        file_item = self._tbl.item(row_i, 0)
        size_item = self._tbl.item(row_i, 1)
        st_item = self._tbl.item(row_i, 2)
        ts_item = self._tbl.item(row_i, 3)

        if st_item:
            label = self._format_status_text(status, pct, speed, error)
            st_item.setText(label)
            st_item.setData(Qt.ItemDataRole.UserRole, status)
            st_item.setData(SORT_ROLE, (ST_RANK.get(status, 9), int((pct or 0) * 100)))
            st_item.setForeground(QColor(ST_COL.get(status, MUTE)))
            if status == "error" and error:
                st_item.setToolTip(error)
                if file_item:
                    urow = db.get_upload(uid)
                    fpath = urow["filepath"] if urow else file_item.text()
                    file_item.setToolTip(f"{fpath}\n\nError: {error}")
            elif status == "done":
                st_item.setToolTip("Uploaded to Telegram")

        if status in ("done", "error") and ts_item:
            ts_item.setText(datetime.now().strftime("%Y-%m-%d %H:%M"))

        bg = ROW_BG.get(status, "")
        for cell in (file_item, size_item, st_item, ts_item):
            if cell:
                cell.setBackground(QColor(bg) if bg else QColor(0, 0, 0, 0))

        self._apply_table_filter()
        self._refresh_summary()

    def _refresh_folders(self):
        while self._folder_vlay.count() > 1:
            item = self._folder_vlay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._frows.clear()
        for row in db.list_folders():
            fr = FolderRow(row)
            fr.clicked.connect(self._sel_folder)
            self._folder_vlay.insertWidget(self._folder_vlay.count() - 1, fr)
            self._frows[row["id"]] = fr
        if self._sel_fid in self._frows:
            self._frows[self._sel_fid].set_selected(True)
        self._rm_btn.setEnabled(self._sel_fid in self._frows)

    def _sel_folder(self, fid):
        self._sel_fid = fid
        for k, fr in self._frows.items():
            fr.set_selected(k == fid)
        row = next((r for r in db.list_folders() if r["id"] == fid), None)
        if not row:
            self._rm_btn.setEnabled(False)
            return
        self._rm_btn.setEnabled(True)
        self._open_dir_btn.setEnabled(os.path.isdir(row["local_path"]))
        self._rec_chk.blockSignals(True)
        self._rec_chk.setChecked(bool(row["recursive"]))
        self._rec_chk.setEnabled(True)
        self._rec_chk.blockSignals(False)
        self._dname.setText(pathlib.Path(row["local_path"]).name or row["local_path"])
        self._dpath.setText(row["local_path"])
        if row["channel_id"]:
            self._dchan.setStyleSheet(f"color:{OK};font-size:12px;border:none;background:transparent;")
            self._dchan.setText("Channel: " + (row["channel_title"] or str(row["channel_id"])))
            self._upbtn.setEnabled(True)
            self._chanbtn.setText("Change channel")
            self._chanbtn.setEnabled(True)
        else:
            self._dchan.setStyleSheet(f"color:{WARN};font-size:12px;border:none;background:transparent;")
            self._dchan.setText("No channel linked yet")
            self._upbtn.setEnabled(False)
            self._chanbtn.setText("Link channel")
            self._chanbtn.setEnabled(True)
        self._refresh_log(fid)

    def _open_selected_folder(self):
        if not self._sel_fid:
            return
        row = next((r for r in db.list_folders() if r["id"] == self._sel_fid), None)
        if row and os.path.isdir(row["local_path"]):
            QDesktopServices.openUrl(QUrl.fromLocalFile(row["local_path"]))
        else:
            QMessageBox.warning(self, "Folder Not Found", "This folder no longer exists on disk.")

    def _toggle_recursive(self, checked: bool):
        if not self._sel_fid:
            return
        db.update_folder_recursive(self._sel_fid, checked)
        row = next((r for r in db.list_folders() if r["id"] == self._sel_fid), None)
        if row and self._watcher and self._running:
            self._watcher.update_folder(row["local_path"], recursive=checked)

    def _clear_history(self, only_done: bool = True):
        if not self._sel_fid:
            return
        if not only_done:
            reply = QMessageBox.question(
                self, "Clear History",
                "Clear all non-uploading file history for this folder?"
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        db.clear_uploads(self._sel_fid, only_done=only_done)
        self._refresh_log(self._sel_fid)

    def _add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose folder to watch")
        if not path:
            return
        path = str(pathlib.Path(path))
        if db.get_folder_by_path(path):
            self._set_status_pill("Already watching that folder", WARN, path)
            return

        d = ChannelDialog(self, self._tg, allow_skip=True)
        d.exec()
        fid = db.add_folder(path)
        if d.choice:
            kind, val = d.choice
            if kind == "create":
                self._make_channel(fid, val)
            elif kind == "existing":
                cid, ctitle = val
                db.update_folder_channel(fid, cid, ctitle)
        self._refresh_folders()
        self._sel_folder(fid)
        if self._watcher and self._running:
            if not self._watcher.add_folder(path, recursive=False):
                self._set_status_pill("Could not watch folder", ERR, path)

    def _remove_folder(self):
        fid = self._sel_fid
        if not fid:
            return
        row = next((r for r in db.list_folders() if r["id"] == fid), None)
        if not row:
            return
        reply = QMessageBox.question(
            self, "Remove Folder",
            f"Stop watching and clear upload history for:\n{row['local_path']}?"
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self._watcher:
            self._watcher.remove_folder(row["local_path"])
        db.remove_folder(fid)
        self._sel_fid = None
        self._dname.setText("Select a folder")
        self._dpath.setText("Choose a folder from the left sidebar or click + Add")
        self._dchan.setText("")
        self._open_dir_btn.setEnabled(False)
        self._rec_chk.setEnabled(False)
        self._rec_chk.setChecked(False)
        self._chanbtn.setEnabled(False)
        self._upbtn.setEnabled(False)
        self._refresh_folders()
        self._clear_log()

    def _make_channel(self, fid, title):
        def _t():
            if not self._tg or not self._tg.is_connected():
                self._sig_status.emit(-2, "err:Connect to Telegram first (Settings)", None, None, None)
                return
            try:
                cid, ctitle = self._tg.create_channel(title)
                db.update_folder_channel(fid, cid, ctitle)
                self._sig_status.emit(-3, "refresh", None, None, None)
                self._sig_status.emit(-4, "st:Created: " + ctitle, None, None, None)
            except Exception as exc:
                msg = str(exc).strip() or type(exc).__name__
                self._sig_status.emit(-2, "err:" + msg, None, None, msg)
        threading.Thread(target=_t, daemon=True).start()

    def _upload_existing(self):
        fid = self._sel_fid
        if not fid:
            return
        row = next((r for r in db.list_folders() if r["id"] == fid), None)
        if not row or not row["channel_id"]:
            self._set_status_pill("Link a channel first", WARN)
            return

        folder = pathlib.Path(row["local_path"])
        if not folder.is_dir():
            QMessageBox.warning(self, "Folder Missing", f"Folder not found:\n{folder}")
            return
        try:
            it = folder.rglob("*") if row["recursive"] else folder.iterdir()
            files = [f for f in it if f.is_file() and not cfg_mod.should_skip_file(str(f), self._cfg)]
        except OSError as exc:
            QMessageBox.warning(self, "Read Error", f"Could not read folder:\n{exc}")
            return

        if not files:
            self._set_status_pill("No files in this folder", MUTE)
            return

        queued = sum(1 for f in files if db.add_upload(fid, str(f)) is not None)
        if self._worker:
            self._worker.process_pending()
        self._refresh_log(fid)
        if queued:
            self._set_status_pill(f"Queued {queued} file(s)", OK)
        else:
            self._set_status_pill("All existing files already tracked", MUTE)

    def _refresh_log(self, fid=None):
        rows = db.get_uploads_for_folder(fid) if fid else []
        was_sorting = self._tbl.isSortingEnabled()
        self._tbl.setSortingEnabled(False)
        self._tbl.setUpdatesEnabled(False)
        self._tbl.clearContents()
        self._tbl.setRowCount(0)
        self._tbl.setRowCount(len(rows))

        for i, row in enumerate(rows):
            st = row["status"]
            uid = row["id"]
            err_msg = row["error"] or ""
            fpath = row["filepath"]

            fname_item = _SortItem(row["filename"])
            fname_item.setData(Qt.ItemDataRole.UserRole, uid)
            fname_item.setData(SORT_ROLE, row["filename"].lower())
            tip = fpath + (f"\n\nError: {err_msg}" if err_msg else "")
            fname_item.setToolTip(tip)

            try:
                fsize = os.path.getsize(fpath) if os.path.exists(fpath) else -1
            except OSError:
                fsize = -1
            size_item = _SortItem(_fmt_size(fsize))
            size_item.setData(SORT_ROLE, fsize)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            size_item.setForeground(QColor(MUTE))

            st_item = _SortItem(self._format_status_text(st, error=err_msg))
            st_item.setData(Qt.ItemDataRole.UserRole, st)
            st_item.setData(SORT_ROLE, (ST_RANK.get(st, 9), 0))
            st_item.setForeground(QColor(ST_COL.get(st, MUTE)))
            st_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if err_msg:
                st_item.setToolTip(err_msg)

            ts = (row["uploaded_at"] or "")[:16]
            ts_item = _SortItem(ts)
            ts_item.setData(SORT_ROLE, ts)
            ts_item.setForeground(QColor(MUTE))
            ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self._tbl.setItem(i, 0, fname_item)
            self._tbl.setItem(i, 1, size_item)
            self._tbl.setItem(i, 2, st_item)
            self._tbl.setItem(i, 3, ts_item)

            btn_wrap = QWidget()
            btn_wrap.setStyleSheet("background:transparent;")
            bw_lay = QHBoxLayout(btn_wrap)
            bw_lay.setContentsMargins(0, 0, 0, 0)
            bw_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            del_btn = QPushButton("×")
            del_btn.setFixedSize(24, 24)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip("Remove from list (and delete from Telegram if uploaded)")
            del_btn.setStyleSheet(
                f"QPushButton{{background:transparent;color:{MUTE};border:none;"
                f"font-size:15px;font-weight:bold;border-radius:5px;}}"
                f"QPushButton:hover{{background:{ERR};color:white;}}"
            )
            del_btn.clicked.connect(lambda _, _uid=uid: self._delete_upload(_uid))
            bw_lay.addWidget(del_btn)
            self._tbl.setCellWidget(i, 4, btn_wrap)

            bg = ROW_BG.get(st, "")
            if bg:
                for col in range(4):
                    cell = self._tbl.item(i, col)
                    if cell:
                        cell.setBackground(QColor(bg))

        self._tbl.setSortingEnabled(was_sorting)
        self._tbl.setUpdatesEnabled(True)
        self._apply_table_filter()
        self._update_summary(rows)

    def _clear_log(self):
        self._tbl.clearContents()
        self._tbl.setRowCount(0)
        self._slbl.setText("")

    def _update_summary(self, rows):
        done = sum(1 for r in rows if r["status"] == "done")
        pend = sum(1 for r in rows if r["status"] in ("pending", "uploading"))
        err = sum(1 for r in rows if r["status"] == "error")
        total = len(rows)
        parts = []
        if done:
            parts.append(f"{done} uploaded")
        if pend:
            parts.append(f"{pend} pending")
        if err:
            parts.append(f"{err} failed")
        txt = "  •  ".join(parts) if parts else ""
        if total:
            txt += f"  ({total} total)"
        self._slbl.setText(txt)

    def _refresh_summary(self):
        if self._sel_fid:
            rows = db.get_uploads_for_folder(self._sel_fid)
            self._update_summary(rows)

    def _change_channel(self):
        fid = self._sel_fid
        if not fid:
            return
        d = ChannelDialog(self, self._tg, allow_skip=False)
        if d.exec() != QDialog.DialogCode.Accepted or not d.choice:
            return
        kind, val = d.choice
        if kind == "create":
            self._make_channel(fid, val)
        elif kind == "existing":
            cid, ctitle = val
            db.update_folder_channel(fid, cid, ctitle)
            self._refresh_folders()
            self._sel_folder(fid)
            self._set_status_pill(f"Linked: {ctitle}", OK)

    def _delete_upload(self, uid):
        urow = db.get_upload(uid)
        if urow and urow["tg_message_id"] and self._tg:
            frow = next((f for f in db.list_folders() if f["id"] == urow["folder_id"]), None)
            if frow and frow["channel_id"]:
                def _tg_del(ch=frow["channel_id"], mid=urow["tg_message_id"]):
                    try:
                        if self._tg and self._tg.is_connected():
                            self._tg.delete_message(ch, mid)
                    except Exception:
                        pass
                threading.Thread(target=_tg_del, daemon=True).start()

        db.remove_upload(uid)
        row_i = self._find_row_by_uid(uid)
        if row_i is not None:
            self._tbl.removeRow(row_i)
        self._refresh_summary()

    def _on_status(self, uid, status, pct=None, error=None, **_kw):
        now = time.monotonic()
        speed = None
        if status == "uploading" and pct is not None:
            prev = self._upload_times.get(uid)
            urow = db.get_upload(uid)
            total = 0
            if urow:
                try:
                    total = os.path.getsize(urow["filepath"])
                except OSError:
                    pass
            sent = pct * total
            if prev and (now - prev[0]) > 0.4:
                delta = sent - prev[1]
                if delta >= 0:
                    speed = delta / (now - prev[0])
                self._upload_times[uid] = (now, sent)
            elif not prev:
                self._upload_times[uid] = (now, sent)
        elif status in ("done", "error"):
            self._upload_times.pop(uid, None)
        last = self._last_ui_ts.get(uid, 0)
        if status not in ("done", "error", "pending") and (now - last) < 0.12:
            return
        self._last_ui_ts[uid] = now
        self._sig_status.emit(uid, status, pct or 0.0, speed or 0.0, error)

    def _retry(self):
        fid = self._sel_fid
        if not fid:
            return
        retried = 0
        for r in db.get_uploads_for_folder(fid):
            if r["status"] == "error":
                db.set_upload_status(r["id"], "pending")
                retried += 1
        if retried and self._worker:
            self._worker.process_pending()
        self._refresh_log(fid)
        if retried:
            self._set_status_pill(f"Retrying {retried} failed file(s)", WARN)

    def _try_auto_connect(self):
        self._cfg = cfg_mod.load()
        if all(self._cfg.get(k) for k in ("api_id", "api_hash", "phone")):
            threading.Thread(target=self._do_connect, daemon=True).start()

    def _on_ask_dialog(self, title: str, prompt: str, password: bool, ev, result_list):
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            d = AskDialog(self, title, prompt, password=password)
            if d.exec() == QDialog.DialogCode.Accepted:
                result_list[0] = d.result_text
            else:
                result_list[0] = None
        finally:
            ev.set()

    def _do_connect(self):
        if not self._connect_lock.acquire(blocking=False):
            return
        try:
            cfg = cfg_mod.load()
            api_id = str(cfg.get("api_id", "")).strip()
            api_hash = str(cfg.get("api_hash", "")).strip()
            phone = str(cfg.get("phone", "")).strip()
            saved_pw = str(cfg.get("password", "")).strip()
            if not (api_id and api_hash and phone):
                return
            try:
                api_id_int = int(api_id)
                if api_id_int <= 0:
                    raise ValueError("API ID must be a positive number")
            except ValueError:
                self._sig_status.emit(-8, "err:Invalid API ID in Settings", None, None, "API ID must be a positive integer.")
                return

            if self._tg:
                try:
                    self._tg.disconnect()
                except Exception:
                    pass
                self._tg = None

            self._sig_status.emit(-4, "st:Connecting...", None, None, None)
            try:
                self._tg = TGClient(api_id_int, api_hash, session_name=cfg.get("session_name", "autotelegram"))
                self._tg.start_loop()

                def _code_cb(ph):
                    self._sig_status.emit(-4, "st:Enter login code...", None, None, None)
                    ev, result = threading.Event(), [None]
                    self._sig_ask.emit("Telegram Login", f"Enter the code sent to {ph}:", False, ev, result)
                    ev.wait(120)
                    return result[0]

                used_saved_pw = [False]

                def _pw_cb():
                    if saved_pw and not used_saved_pw[0]:
                        used_saved_pw[0] = True
                        return saved_pw
                    self._sig_status.emit(-4, "st:Enter 2FA password...", None, None, None)
                    ev, result = threading.Event(), [None]
                    self._sig_ask.emit("2FA Password", "Enter your Telegram 2FA password:", True, ev, result)
                    ev.wait(120)
                    return result[0]

                ok = self._tg.connect(phone, _code_cb, _pw_cb)
                if ok:
                    self._sig_status.emit(-6, "connected", None, None, None)
                else:
                    self._sig_status.emit(-7, "authfail", None, None, None)
            except Exception as exc:
                msg = str(exc).strip() or type(exc).__name__
                self._sig_status.emit(-8, "err:" + msg, None, None, msg)
        finally:
            self._connect_lock.release()

    def _toggle(self):
        self._stop() if self._running else self._start()

    def _start(self):
        if not self._tg or not self._tg.is_connected():
            self._set_status_pill("Connect via Settings first", ERR)
            return

        folders = db.list_folders()
        if not folders:
            self._set_status_pill("Add a folder first", WARN)
            return

        self._worker = UploadWorker(self._tg, on_status_change=self._on_status)
        self._worker.start()
        self._watcher = FolderWatcher(
            on_new_file=lambda fp, fpath: self._worker.enqueue(fpath, fp)
        )
        missing = []
        for r in folders:
            if not self._watcher.add_folder(r["local_path"], recursive=bool(r["recursive"])):
                missing.append(r["local_path"])
        self._watcher.start()
        self._running = True
        self._tbtn.setText("■ Stop")
        self._tbtn.setStyleSheet(
            f"QPushButton{{background:{ERR};color:white;border-radius:7px;border:none;font-weight:600;font-size:12px;}}"
            f"QPushButton:hover{{background:#d43746;}}"
        )
        if missing:
            self._set_status_pill(f"Running ({len(missing)} missing folder(s))", WARN, "\n".join(missing))
        else:
            self._set_status_pill("Running", OK)
        self._worker.process_pending()

    def _stop(self):
        if self._watcher:
            self._watcher.stop()
            self._watcher = None
        if self._worker:
            self._worker.stop()
            self._worker = None
        self._running = False
        self._tbtn.setText("▶ Start")
        self._tbtn.setStyleSheet(
            f"QPushButton{{background:{ACC};color:white;border-radius:7px;border:none;font-weight:600;font-size:12px;}}"
            f"QPushButton:hover{{background:{ACC2};}}"
        )
        self._set_status_pill("Stopped", WARN)

    def _build_settings(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Settings")
        dlg.setFixedSize(470, 560)
        dlg.setStyleSheet(f"QDialog{{background:{BG};}}")
        self._settings_win = dlg
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(6)
        fields = [
            ("Telegram API ID",                                        "api_id",             False),
            ("Telegram API Hash",                                      "api_hash",           False),
            ("Phone number  (e.g. +1234567890)",                       "phone",              False),
            ("2FA password  (leave blank if none)",                    "password",           True),
            ("Ignore patterns  (comma-separated, e.g. .tmp,.part)",    "ignore_patterns",    False),
            ("Only allow extensions  (optional, e.g. .png,.jpg,.mp4)", "allowed_extensions", False),
        ]
        self._settings_entries = {}
        for label, key, secret in fields:
            lbl = QLabel(label)
            lbl.setStyleSheet(f"color:{MUTE};font-size:12px;")
            lay.addWidget(lbl)
            e = QLineEdit()
            if secret:
                e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setStyleSheet(
                f"QLineEdit{{background:{CARD};color:{TEXT};border:1px solid {BORD};"
                f"border-radius:7px;padding:4px 10px;font-size:12px;}}"
                f"QLineEdit:focus{{border:1px solid {ACC};}}"
            )
            e.setFixedHeight(32)
            lay.addWidget(e)
            lay.addSpacing(4)
            self._settings_entries[key] = e

        self._chk_autostart = QCheckBox("Auto-start watching on launch")
        self._chk_autostart.setStyleSheet(f"color:{TEXT};font-size:12px;")
        lay.addWidget(self._chk_autostart)

        self._chk_tray = QCheckBox("Minimize to system tray on close")
        self._chk_tray.setStyleSheet(f"color:{TEXT};font-size:12px;")
        lay.addWidget(self._chk_tray)

        self._settings_err = QLabel("")
        self._settings_err.setWordWrap(True)
        self._settings_err.setStyleSheet(f"color:{ERR};font-size:11px;")
        lay.addWidget(self._settings_err)
        lay.addStretch()

        bf = QHBoxLayout()
        bf.setContentsMargins(0, 8, 0, 0)
        bf.setSpacing(8)
        bf.addStretch()
        cancel = _btn("Cancel", bg=CARD, fg=TEXT, w=90, border=BORD)
        cancel.clicked.connect(dlg.reject)
        save = _btn("Save", w=90)
        save.clicked.connect(lambda: self._settings_save(False))
        login = _btn("Login now", bg=OK, fg="white", w=110, hover_bg="#25b562")
        login.clicked.connect(lambda: self._settings_save(True))
        bf.addWidget(cancel)
        bf.addWidget(save)
        bf.addWidget(login)
        lay.addLayout(bf)

    def _open_settings(self):
        cfg = cfg_mod.load()
        for key, e in self._settings_entries.items():
            e.setText(str(cfg.get(key, "")))
        self._chk_autostart.setChecked(bool(cfg.get("auto_start", False)))
        self._chk_tray.setChecked(bool(cfg.get("minimize_to_tray", True)))
        self._settings_err.setText("")
        self._settings_win.exec()

    def _settings_save(self, and_connect=False):
        api_id = self._settings_entries["api_id"].text().strip()
        api_hash = self._settings_entries["api_hash"].text().strip()
        phone = self._settings_entries["phone"].text().strip()
        if api_id and (not api_id.isdigit() or int(api_id) <= 0):
            self._settings_err.setText("API ID must be a positive number.")
            return
        if and_connect and not (api_id and api_hash and phone):
            self._settings_err.setText("API ID, API Hash, and Phone number are required to log in.")
            return

        cfg = cfg_mod.load()
        for key, e in self._settings_entries.items():
            val = e.text().strip()
            if val:
                cfg[key] = val
            elif key in ("password", "ignore_patterns", "allowed_extensions"):
                cfg[key] = "" if key != "password" else cfg.pop("password", "")
                if key == "password":
                    cfg.pop("password", None)
        cfg["auto_start"] = self._chk_autostart.isChecked()
        cfg["minimize_to_tray"] = self._chk_tray.isChecked()
        try:
            cfg_mod.save(cfg)
        except OSError as exc:
            self._settings_err.setText(f"Could not save settings: {exc}")
            return
        self._cfg = cfg
        self._settings_win.accept()
        if and_connect:
            QTimer.singleShot(50, lambda: threading.Thread(
                target=self._do_connect, daemon=True).start())
        else:
            QTimer.singleShot(50, self._try_auto_connect)

    def _on_close(self):
        self._stop()
        if self._tg:
            try:
                self._tg.disconnect()
            except Exception:
                pass
        if self._tray_icon:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.close()

    def closeEvent(self, e):
        if self._tray_icon and self._cfg.get("minimize_to_tray", True):
            self.hide()
            e.ignore()
        else:
            self._on_close()
            e.accept()


def main():
    db.init()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(_make_app_icon())
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window,          QColor(BG))
    pal.setColor(QPalette.ColorRole.WindowText,      QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Base,            QColor(CARD))
    pal.setColor(QPalette.ColorRole.AlternateBase,   QColor(PANEL))
    pal.setColor(QPalette.ColorRole.ToolTipBase,     QColor(CARD))
    pal.setColor(QPalette.ColorRole.ToolTipText,     QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Text,            QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Button,          QColor(CARD))
    pal.setColor(QPalette.ColorRole.ButtonText,      QColor(TEXT))
    pal.setColor(QPalette.ColorRole.BrightText,      QColor(ACC))
    pal.setColor(QPalette.ColorRole.Link,            QColor(ACC))
    pal.setColor(QPalette.ColorRole.Highlight,       QColor(ACC))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(TEXT))
    app.setPalette(pal)
    win = App()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
