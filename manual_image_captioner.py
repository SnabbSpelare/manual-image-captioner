import os
import sys
import json
import time
import hashlib
import zipfile
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import (
    Qt,
    QSize,
    QTimer,
    QRunnable,
    QThreadPool,
    pyqtSignal,
    QObject,
    QEvent,
)
from PyQt5.QtGui import QPixmap, QImageReader, QIcon, QImage
from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QFileDialog,
    QHBoxLayout,
    QVBoxLayout,
    QSplitter,
    QMessageBox,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QSpinBox,
    QCheckBox,
    QStyle,
    QProgressBar,
    QFrame,
    QSizePolicy,
)

APP_NAME = "Manual Image Captioner (Python)"
ORG_NAME = "local"
APP_DIR_NAME = "manual_image_captioner_py"
SESSION_DIR_NAME = "sessions"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}


def windows_appdata_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def sessions_root() -> str:
    root = os.path.join(windows_appdata_dir(), SESSION_DIR_NAME)
    os.makedirs(root, exist_ok=True)
    return root


def stable_folder_id(folder_path: str) -> str:
    p = os.path.abspath(folder_path).replace("/", "\\").lower()
    return hashlib.sha256(p.encode("utf-8")).hexdigest()[:16]


def session_path_for(folder_path: str) -> str:
    sid = stable_folder_id(folder_path)
    return os.path.join(sessions_root(), f"{sid}.json")


def safe_read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        try:
            with open(path, "r", encoding="latin-1") as f:
                return f.read()
        except Exception:
            return ""


def caption_path_for_image(image_path: str) -> str:
    base, _ = os.path.splitext(image_path)
    return base + ".txt"


def short_folder_label(folder: str) -> str:
    folder = os.path.abspath(folder).rstrip("\\/")
    leaf = os.path.basename(folder)
    parent = os.path.basename(os.path.dirname(folder))
    if parent and leaf:
        return f"{parent}\\{leaf}"
    return leaf or folder


def get_image_size_fast(path: str) -> Optional[QSize]:
    """
    Reads the image header size without decoding full pixels (fast).
    Returns None if size cannot be determined.
    """
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        sz = reader.size()
        if not sz.isValid():
            # Some formats may require a bit more nudging; try reading minimal scaled
            reader.setScaledSize(QSize(1, 1))
            img = reader.read()
            if img.isNull():
                return None
            return img.size()
        return sz
    except Exception:
        return None


def list_square_images(folder: str) -> Tuple[List[str], List[Tuple[str, Optional[int], Optional[int]]]]:
    """
    Returns (square_images, skipped_non_square)
    skipped_non_square entries: (filename, w, h) where w/h may be None if unknown.
    """
    images = []
    skipped = []

    try:
        names = os.listdir(folder)
    except Exception:
        return [], []

    # Sort by filename (stable)
    names.sort(key=lambda x: x.lower())

    for name in names:
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext not in IMAGE_EXTS:
            continue

        sz = get_image_size_fast(p)
        if sz is None:
            skipped.append((name, None, None))
            continue

        w, h = int(sz.width()), int(sz.height())
        if w <= 0 or h <= 0 or w != h:
            skipped.append((name, w, h))
            continue

        images.append(p)

    return images, skipped


def strip_metadata_in_memory(img: QImage) -> QImage:
    """
    Converting to RGB/ARGB typically drops embedded ICC/profile metadata in-memory (no disk changes).
    Also helps quiet some libpng iCCP noise in practice.
    """
    try:
        if img.isNull():
            return img
        if img.format() not in (QImage.Format_RGB32, QImage.Format_ARGB32, QImage.Format_ARGB32_Premultiplied):
            img = img.convertToFormat(QImage.Format_RGB32)
        return img
    except Exception:
        return img


def make_center_square(img: QImage) -> QImage:
    """
    Center-crops an image to a square (safety even though we only accept square images).
    """
    if img.isNull():
        return img
    w, h = img.width(), img.height()
    if w == h:
        return img
    side = min(w, h)
    x = (w - side) // 2
    y = (h - side) // 2
    return img.copy(x, y, side, side)


@dataclass
class SessionData:
    folder: str
    images: List[str]
    index: int
    captions: Dict[str, str]  # key: image basename, value: caption text
    updated_at: float


def load_session(folder: str, images: List[str]) -> SessionData:
    sp = session_path_for(folder)
    folder_abs = os.path.abspath(folder)

    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as f:
                raw = json.load(f)
            idx = int(raw.get("index", 0))
            caps = raw.get("captions", {}) or {}
            cleaned = {os.path.basename(k): str(v) for k, v in caps.items()}
            idx = max(0, min(idx, max(0, len(images) - 1)))
            return SessionData(
                folder=folder_abs,
                images=images,
                index=idx,
                captions=cleaned,
                updated_at=float(raw.get("updated_at", time.time())),
            )
        except Exception:
            pass

    return SessionData(folder=folder_abs, images=images, index=0, captions={}, updated_at=time.time())


def save_session(session: SessionData) -> None:
    sp = session_path_for(session.folder)
    payload = {
        "folder": session.folder,
        "index": session.index,
        "captions": session.captions,
        "updated_at": time.time(),
    }
    try:
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class ThumbSignals(QObject):
    done = pyqtSignal(int, QIcon)  # row_in_list, icon


class ThumbJob(QRunnable):
    def __init__(self, img_path: str, row_in_list: int, size: int, token: int):
        super().__init__()
        self.img_path = img_path
        self.row_in_list = row_in_list
        self.size = size
        self.token = token
        self.signals = ThumbSignals()

    def run(self):
        icon = QIcon()
        try:
            reader = QImageReader(self.img_path)
            reader.setAutoTransform(True)
            reader.setScaledSize(QSize(self.size, self.size))
            img = reader.read()
            img = strip_metadata_in_memory(img)
            img = make_center_square(img)
            if not img.isNull():
                pix = QPixmap.fromImage(img)
                icon = QIcon(pix)
        except Exception:
            pass
        self.signals.done.emit(self.row_in_list, icon)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1200, 700)

        # Thread pool: limit concurrency to avoid thrash
        self.thread_pool = QThreadPool.globalInstance()
        cpu = os.cpu_count() or 4
        self.thread_pool.setMaxThreadCount(max(2, min(6, cpu // 2)))

        self.thumb_cache: Dict[str, QIcon] = {}
        self.session: Optional[SessionData] = None
        self.current_folder: Optional[str] = None

        self.page_size = 80
        self.current_page = 1
        self.total_pages = 1
        self.autoload_existing_txt = True

        self.thumb_token = 0
        self.thumbs_paused = False

        # Keep current preview image in memory so resize is cheap
        self.current_preview_img: Optional[QImage] = None

        self._build_ui()
        self._apply_dark_theme()

        # Debounced save while typing
        self.save_timer = QTimer(self)
        self.save_timer.setInterval(200)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self._persist_current_caption)

        # Event filter to implement ALT+arrow navigation when caption box focused
        self.caption_edit.installEventFilter(self)

    # ---------------- UI ----------------

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)

        self.btn_open = QPushButton("Open Folder…")
        self.btn_open.clicked.connect(self.open_folder)

        self.btn_download = QPushButton("Download ZIP…")
        self.btn_download.clicked.connect(self.download_zip)

        self.btn_wipe_folder = QPushButton("Wipe This Folder Storage")
        self.btn_wipe_folder.clicked.connect(self.wipe_current_folder_storage)

        self.btn_wipe_all = QPushButton("Wipe ALL Storage")
        self.btn_wipe_all.clicked.connect(self.wipe_all_storage)

        self.chk_autoload = QCheckBox("Auto-load existing .txt captions")
        self.chk_autoload.setChecked(True)
        self.chk_autoload.stateChanged.connect(self._on_autoload_changed)

        self.btn_pause_thumbs = QPushButton("Pause Thumbs: OFF")
        self.btn_pause_thumbs.clicked.connect(self.toggle_pause_thumbs)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter thumbnails (filename contains…) — press Enter")
        self.search_box.returnPressed.connect(self._apply_filter)

        self.page_size_box = QSpinBox()
        self.page_size_box.setRange(20, 500)
        self.page_size_box.setValue(self.page_size)
        self.page_size_box.setSingleStep(10)
        self.page_size_box.valueChanged.connect(self._on_page_size_changed)

        top_row = QHBoxLayout()
        top_row.addWidget(self.btn_open)
        top_row.addWidget(self.btn_download)
        top_row.addStretch(1)
        top_row.addWidget(QLabel("Thumbs/page"))
        top_row.addWidget(self.page_size_box)
        top_row.addWidget(self.btn_pause_thumbs)
        top_row.addWidget(self.chk_autoload)
        top_row.addWidget(self.btn_wipe_folder)
        top_row.addWidget(self.btn_wipe_all)

        # Preview area: force square feel (frame + centered)
        self.image_label = QLabel("Open a folder to begin.")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setFrameShape(QFrame.StyledPanel)
        self.image_label.setMinimumHeight(320)
        self.image_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.caption_edit = QPlainTextEdit()
        self.caption_edit.setPlaceholderText("Type caption here… (auto-saved)  |  ALT+Left/Right = prev/next image")
        self.caption_edit.textChanged.connect(self._on_caption_changed)

        # Folder label (short) + (?) tooltip for full path
        self.folder_label = QLabel("Folder: -")
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.folder_hint = QLabel("(?)")
        self.folder_hint.setStyleSheet("QLabel { color: #9aa0a6; }")
        self.folder_hint.setToolTip("")

        self.lbl_status = QLabel("No folder loaded.")
        self.lbl_status.setTextInteractionFlags(Qt.TextSelectableByMouse)

        # Nav controls
        self.btn_prev = QPushButton("◀ Prev")
        self.btn_prev.clicked.connect(self.prev_image)
        self.btn_next = QPushButton("Next ▶")
        self.btn_next.clicked.connect(self.next_image)

        self.idx_box = QSpinBox()
        self.idx_box.setMinimum(1)
        self.idx_box.setMaximum(1)
        self.idx_box.setValue(1)
        self.idx_box.valueChanged.connect(self._jump_to_index_1based)

        self.lbl_total = QLabel("/ 0")

        nav_row = QHBoxLayout()
        nav_row.addWidget(self.btn_prev)
        nav_row.addWidget(self.btn_next)
        nav_row.addStretch(1)
        nav_row.addWidget(QLabel("Image #"))
        nav_row.addWidget(self.idx_box)
        nav_row.addWidget(self.lbl_total)

        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_label)
        folder_row.addWidget(self.folder_hint)
        folder_row.addStretch(1)

        right_col = QVBoxLayout()
        right_col.addLayout(folder_row)
        right_col.addWidget(QLabel("Caption"))
        right_col.addWidget(self.caption_edit, 1)
        right_col.addLayout(nav_row)
        right_col.addWidget(self.lbl_status)

        left_col = QVBoxLayout()
        left_col.addWidget(QLabel("Preview (square-only)"))
        left_col.addWidget(self.image_label, 1)

        left_widget = QWidget()
        left_widget.setLayout(left_col)

        right_widget = QWidget()
        right_widget.setLayout(right_col)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        # Thumbnails
        self.thumb_list = QListWidget()
        self.thumb_list.setViewMode(QListWidget.IconMode)
        self.thumb_list.setResizeMode(QListWidget.Adjust)
        self.thumb_list.setMovement(QListWidget.Static)
        self.thumb_list.setIconSize(QSize(128, 128))
        self.thumb_list.setSpacing(8)
        self.thumb_list.itemClicked.connect(self._on_thumb_clicked)

        # Important: don't let arrow keys get "stuck" navigating the list
        self.thumb_list.setFocusPolicy(Qt.ClickFocus)

        self.progress = QProgressBar()
        self.progress.setVisible(False)

        self.btn_page_prev = QPushButton("◀ Page")
        self.btn_page_prev.clicked.connect(self.page_prev)
        self.btn_page_next = QPushButton("Page ▶")
        self.btn_page_next.clicked.connect(self.page_next)
        self.page_label = QLabel("Page 1/1")

        thumbs_controls = QHBoxLayout()
        thumbs_controls.addWidget(QLabel("Thumbnails"))
        thumbs_controls.addStretch(1)
        thumbs_controls.addWidget(self.search_box)
        thumbs_controls.addWidget(self.btn_page_prev)
        thumbs_controls.addWidget(self.btn_page_next)
        thumbs_controls.addWidget(self.page_label)

        thumbs_box = QVBoxLayout()
        thumbs_box.addLayout(thumbs_controls)
        thumbs_box.addWidget(self.thumb_list, 1)
        thumbs_box.addWidget(self.progress)

        layout = QVBoxLayout()
        layout.addLayout(top_row)
        layout.addWidget(splitter, 1)
        layout.addLayout(thumbs_box, 1)

        root.setLayout(layout)
        self._set_enabled_loaded(False)

    def _apply_dark_theme(self):
        self.setStyleSheet(
            """
            QWidget { background-color: #121212; color: #eaeaea; font-size: 12pt; }
            QPushButton { background-color: #1f1f1f; border: 1px solid #2f2f2f; padding: 8px 12px; border-radius: 6px; }
            QPushButton:hover { background-color: #272727; }
            QPushButton:pressed { background-color: #2f2f2f; }
            QLineEdit, QPlainTextEdit, QSpinBox { background-color: #0f0f0f; border: 1px solid #2a2a2a; border-radius: 6px; padding: 8px; }
            QListWidget { background-color: #0f0f0f; border: 1px solid #2a2a2a; border-radius: 6px; }
            QProgressBar { border: 1px solid #2a2a2a; border-radius: 6px; text-align: center; background: #0f0f0f; }
            QProgressBar::chunk { background-color: #2e7d32; border-radius: 6px; }
            QCheckBox { padding: 4px; }
            QLabel { color: #eaeaea; }
            """
        )

    def _set_enabled_loaded(self, loaded: bool):
        self.btn_download.setEnabled(loaded)
        self.btn_prev.setEnabled(loaded)
        self.btn_next.setEnabled(loaded)
        self.caption_edit.setEnabled(loaded)
        self.thumb_list.setEnabled(loaded)
        self.idx_box.setEnabled(loaded)
        self.search_box.setEnabled(loaded)
        self.btn_page_prev.setEnabled(loaded)
        self.btn_page_next.setEnabled(loaded)
        self.btn_wipe_folder.setEnabled(loaded)
        self.page_size_box.setEnabled(loaded)
        self.btn_pause_thumbs.setEnabled(loaded)

    # ---------------- Input behavior ----------------

    def eventFilter(self, obj, event):
        # Caption box: ALT+Left/Right navigates images; plain Left/Right edits text normally.
        if obj is self.caption_edit and event.type() == QEvent.KeyPress and self.session:
            k = event.key()
            mods = event.modifiers()
            if (mods & Qt.AltModifier) and k == Qt.Key_Left:
                self.prev_image()
                return True
            if (mods & Qt.AltModifier) and k == Qt.Key_Right:
                self.next_image()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        # Global: Left/Right always navigate, unless caption box focused (handled by eventFilter).
        if not self.session:
            super().keyPressEvent(event)
            return

        if self.caption_edit.hasFocus():
            # Let caption box receive normal arrows. ALT+arrows handled by filter.
            super().keyPressEvent(event)
            return

        k = event.key()
        if k == Qt.Key_Right:
            self.next_image()
            return
        if k == Qt.Key_Left:
            self.prev_image()
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):
            self.next_image()
            return
        if k == Qt.Key_Escape:
            if self.search_box.hasFocus():
                self.search_box.clear()
                self._apply_filter()
                return

        super().keyPressEvent(event)

    # ---------------- Folder / Session ----------------

    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select images folder (square-only)")
        if not folder:
            return

        images, skipped = list_square_images(folder)
        if not images:
            msg = "No square (1:1) images found in that folder."
            if skipped:
                msg += f"\n\nFound {len(skipped)} non-square/invalid file(s) which were ignored."
            QMessageBox.warning(self, "No square images", msg)
            return

        # Warn about skipped
        if skipped:
            lines = []
            max_show = 20
            for i, (name, w, h) in enumerate(skipped[:max_show]):
                if w is None or h is None:
                    lines.append(f"- {name} (size unknown)")
                else:
                    lines.append(f"- {name} ({w}x{h})")
            more = ""
            if len(skipped) > max_show:
                more = f"\n… and {len(skipped) - max_show} more."
            QMessageBox.warning(
                self,
                "Non-square images ignored",
                f"Only 1:1 square images are loaded.\n\nIgnored {len(skipped)} file(s):\n"
                + "\n".join(lines)
                + more,
            )

        self.current_folder = folder
        self.session = load_session(folder, images)

        self.thumb_cache.clear()
        self.thumb_token += 1

        self._set_enabled_loaded(True)
        self.current_page = 1
        self._recompute_paging()

        # Update folder display (short + tooltip full path)
        full = os.path.abspath(folder)
        self.folder_label.setText(f"Folder: {short_folder_label(full)}")
        self.folder_hint.setToolTip(full)

        # Show image first, then thumbs
        self._load_current_image()
        self._refresh_thumbnails()

    def _on_autoload_changed(self):
        self.autoload_existing_txt = self.chk_autoload.isChecked()
        self._load_current_image()

    def wipe_current_folder_storage(self):
        if not self.session:
            return
        sp = session_path_for(self.session.folder)
        reply = QMessageBox.question(
            self,
            "Wipe this folder storage?",
            "Deletes saved progress/captions for THIS folder only.\n\nContinue?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            if os.path.exists(sp):
                os.remove(sp)
        except Exception:
            pass
        QMessageBox.information(self, "Done", "Folder storage wiped.")
        images = self.session.images
        self.session = load_session(self.session.folder, images)
        self.current_page = 1
        self._recompute_paging()
        self._load_current_image()
        self._refresh_thumbnails()

    def wipe_all_storage(self):
        reply = QMessageBox.warning(
            self,
            "Wipe ALL storage?",
            "Deletes saved progress/captions for ALL folders.\n\nContinue?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        root = sessions_root()
        removed = 0
        try:
            for name in os.listdir(root):
                if name.lower().endswith(".json"):
                    try:
                        os.remove(os.path.join(root, name))
                        removed += 1
                    except Exception:
                        pass
        except Exception:
            pass
        QMessageBox.information(self, "Done", f"Removed {removed} session file(s).")
        if self.session:
            images = self.session.images
            self.session = load_session(self.session.folder, images)
            self.current_page = 1
            self._recompute_paging()
            self._load_current_image()
            self._refresh_thumbnails()

    # ---------------- Thumbs / Paging ----------------

    def toggle_pause_thumbs(self):
        self.thumbs_paused = not self.thumbs_paused
        self.btn_pause_thumbs.setText(f"Pause Thumbs: {'ON' if self.thumbs_paused else 'OFF'}")
        if not self.thumbs_paused:
            self._refresh_thumbnails()
        else:
            self.progress.setVisible(False)

    def _on_page_size_changed(self, v: int):
        self.page_size = int(v)
        self.current_page = 1
        self._recompute_paging()
        self._refresh_thumbnails()

    def _filtered_indices(self) -> List[int]:
        if not self.session:
            return []
        needle = (self.search_box.text() or "").strip().lower()
        if not needle:
            return list(range(len(self.session.images)))
        out = []
        for i, p in enumerate(self.session.images):
            if needle in os.path.basename(p).lower():
                out.append(i)
        return out

    def _recompute_paging(self):
        if not self.session:
            self.current_page, self.total_pages = 1, 1
            self.page_label.setText("Page 1/1")
            return
        total = len(self._filtered_indices())
        self.total_pages = max(1, (total + self.page_size - 1) // self.page_size)
        self.current_page = max(1, min(self.current_page, self.total_pages))
        self.page_label.setText(f"Page {self.current_page}/{self.total_pages}")

    def _apply_filter(self):
        if not self.session:
            return
        self.current_page = 1
        self._recompute_paging()
        self._refresh_thumbnails()

    def page_prev(self):
        if self.session and self.current_page > 1:
            self.current_page -= 1
            self._recompute_paging()
            self._refresh_thumbnails()

    def page_next(self):
        if self.session and self.current_page < self.total_pages:
            self.current_page += 1
            self._recompute_paging()
            self._refresh_thumbnails()

    def _refresh_thumbnails(self):
        if not self.session or self.thumbs_paused:
            self.progress.setVisible(False)
            return

        self.thumb_token += 1
        token = self.thumb_token

        self.thumb_list.clear()

        filtered = self._filtered_indices()
        total = len(filtered)
        self._recompute_paging()

        start = (self.current_page - 1) * self.page_size
        end = min(total, start + self.page_size)
        page_indices = filtered[start:end]

        self.progress.setVisible(True)
        self.progress.setMinimum(0)
        self.progress.setMaximum(max(1, len(page_indices)))
        self.progress.setValue(0)

        for row, img_idx in enumerate(page_indices):
            img_path = self.session.images[img_idx]
            name = os.path.basename(img_path)

            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, img_idx)
            item.setIcon(self.style().standardIcon(QStyle.SP_FileIcon))
            self.thumb_list.addItem(item)

            if img_path in self.thumb_cache:
                item.setIcon(self.thumb_cache[img_path])
                self.progress.setValue(self.progress.value() + 1)
                continue

            job = ThumbJob(img_path, row, 128, token)
            job.signals.done.connect(lambda r, ic, t=token: self._on_thumb_ready(t, r, ic))
            self.thread_pool.start(job)

        if self.progress.value() >= self.progress.maximum():
            self.progress.setVisible(False)

    def _on_thumb_ready(self, token: int, row: int, icon: QIcon):
        if token != self.thumb_token:
            return
        item = self.thumb_list.item(row)
        if not item or not self.session:
            return

        img_idx = int(item.data(Qt.UserRole))
        img_path = self.session.images[img_idx]

        if not icon.isNull():
            self.thumb_cache[img_path] = icon
            item.setIcon(icon)

        if self.progress.isVisible():
            self.progress.setValue(min(self.progress.maximum(), self.progress.value() + 1))
            if self.progress.value() >= self.progress.maximum():
                self.progress.setVisible(False)

    def _on_thumb_clicked(self, item: QListWidgetItem):
        if not self.session:
            return
        img_idx = int(item.data(Qt.UserRole))
        self._go_to_index(img_idx)

    # ---------------- Image + Caption ----------------

    def _read_preview_image_scaled(self, img_path: str) -> Optional[QImage]:
        """
        Decode a preview image scaled to a square target based on the label size.
        Since we only accept square images, the preview will always be 1:1.
        """
        try:
            label_w = max(200, self.image_label.width())
            label_h = max(200, self.image_label.height())
            side = max(200, min(label_w, label_h))

            reader = QImageReader(img_path)
            reader.setAutoTransform(True)
            reader.setScaledSize(QSize(side, side))

            img = reader.read()
            if img.isNull():
                return None

            img = strip_metadata_in_memory(img)
            img = make_center_square(img)

            # Ensure it is truly square (sanity)
            if img.width() != img.height():
                return None

            return img
        except Exception:
            return None

    def _load_current_image(self):
        if not self.session:
            return
        i = max(0, min(self.session.index, len(self.session.images) - 1))
        self.session.index = i
        img_path = self.session.images[i]
        name = os.path.basename(img_path)

        self.idx_box.blockSignals(True)
        self.idx_box.setMaximum(len(self.session.images))
        self.idx_box.setValue(i + 1)
        self.idx_box.blockSignals(False)
        self.lbl_total.setText(f"/ {len(self.session.images)}")

        # Preview image (square)
        img = self._read_preview_image_scaled(img_path)
        self.current_preview_img = img

        if not img:
            self.image_label.setText(f"Failed to load:\n{name}")
            self.image_label.setPixmap(QPixmap())
        else:
            pix = QPixmap.fromImage(img)
            self._set_square_preview_pixmap(pix)

        # Caption
        current_text = self._get_caption_for(img_path)
        self.caption_edit.blockSignals(True)
        self.caption_edit.setPlainText(current_text)
        self.caption_edit.blockSignals(False)

        self._update_status_line()
        save_session(self.session)

    def _set_square_preview_pixmap(self, pix: QPixmap):
        """
        Forces preview into a square area (side = min(label_w, label_h)).
        """
        if pix.isNull():
            self.image_label.setPixmap(QPixmap())
            return

        label_w = max(10, self.image_label.width())
        label_h = max(10, self.image_label.height())
        side = max(10, min(label_w, label_h))

        # Scale to square (pix is already square, keep aspect)
        scaled = pix.scaled(QSize(side, side), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.image_label.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Re-apply square scaling on resize using stored preview image
        if self.current_preview_img and not self.current_preview_img.isNull():
            pix = QPixmap.fromImage(self.current_preview_img)
            self._set_square_preview_pixmap(pix)

    def _get_caption_for(self, img_path: str) -> str:
        if not self.session:
            return ""
        key = os.path.basename(img_path)
        if key in self.session.captions:
            return self.session.captions.get(key, "")

        if self.autoload_existing_txt:
            txt_path = caption_path_for_image(img_path)
            if os.path.exists(txt_path):
                txt = safe_read_text(txt_path).strip("\ufeff")
                self.session.captions[key] = txt
                save_session(self.session)
                return txt
        return ""

    def _on_caption_changed(self):
        self.save_timer.start()

    def _persist_current_caption(self):
        if not self.session:
            return
        img_path = self.session.images[self.session.index]
        key = os.path.basename(img_path)
        text = self.caption_edit.toPlainText().replace("\r\n", "\n").strip()
        self.session.captions[key] = text
        save_session(self.session)
        self._update_status_line()

    def _update_status_line(self):
        if not self.session:
            self.lbl_status.setText("No folder loaded.")
            return
        img_path = self.session.images[self.session.index]
        name = os.path.basename(img_path)
        key = os.path.basename(img_path)
        cap = (self.session.captions.get(key) or "").strip()
        self.lbl_status.setText(
            f"Image: {name} | Caption chars: {len(cap)} | "
            f"ALT+Left/Right in caption box to navigate"
        )

    # ---------------- Navigation ----------------

    def _go_to_index(self, new_index: int):
        if not self.session:
            return
        self._persist_current_caption()
        self.session.index = max(0, min(new_index, len(self.session.images) - 1))
        self._load_current_image()

    def next_image(self):
        if self.session and self.session.index < len(self.session.images) - 1:
            self._go_to_index(self.session.index + 1)

    def prev_image(self):
        if self.session and self.session.index > 0:
            self._go_to_index(self.session.index - 1)

    def _jump_to_index_1based(self, v: int):
        if self.session:
            self._go_to_index(v - 1)

    # ---------------- Download ZIP ----------------

    def download_zip(self):
        if not self.session:
            return

        self._persist_current_caption()

        default_name = os.path.basename(self.session.folder.rstrip("\\/")) or "captions"
        default_zip = f"{default_name}_captions.zip"

        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save captions ZIP", os.path.join(self.session.folder, default_zip), "ZIP files (*.zip)"
        )
        if not out_path:
            return
        if not out_path.lower().endswith(".zip"):
            out_path += ".zip"

        try:
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for img_path in self.session.images:
                    base = os.path.basename(img_path)
                    stem, _ = os.path.splitext(base)
                    txt_name = stem + ".txt"
                    cap = (self.session.captions.get(base) or "").replace("\r\n", "\n").strip()
                    z.writestr(txt_name, cap + ("\n" if cap else ""))
            QMessageBox.information(self, "Export complete", f"Saved:\n{out_path}")
        except Exception as e:
            QMessageBox.critical(self, "Export failed", f"Could not write zip:\n{e}")

    # ---------------- Close handling ----------------

    def closeEvent(self, event):
        try:
            self._persist_current_caption()
        except Exception:
            pass
        event.accept()


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)

    w = MainWindow()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
