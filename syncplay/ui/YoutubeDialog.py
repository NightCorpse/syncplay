from html import escape
import json
import os
import re
import shutil
import sys
from urllib.parse import parse_qs, urlsplit

from syncplay import ytdlp
from syncplay.vendor.Qt import QtCore, QtGui, QtNetwork, QtWidgets


PAGE_SIZE = 12
MAX_PAGES = 20
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
STYLE = """
QDialog#youtube { background: #0f0f0f; }
QDialog#youtube QLabel { color: #f1f1f1; }
QDialog#youtube QLabel#heading { font-size: 24px; font-weight: bold; }
QDialog#youtube QLabel#details { color: #aaa; }
QDialog#youtube QListWidget { background: #0f0f0f; border: 0; outline: 0; }
QDialog#youtube QListWidget::item { background: #212121; border: 1px solid transparent; border-radius: 8px; }
QDialog#youtube QListWidget::item:hover { background: #303030; }
QDialog#youtube QListWidget::item:selected { background: #303030; border-color: #ff0033; }
QDialog#youtube QScrollBar:horizontal { background: #212121; height: 8px; }
QDialog#youtube QScrollBar::handle:horizontal { background: #666; border-radius: 4px; min-width: 26px; }
QDialog#youtube QScrollBar::add-line:horizontal, QDialog#youtube QScrollBar::sub-line:horizontal { width: 0; }
QDialog#youtube QLineEdit, QDialog#youtube QPushButton {
    background: #272727; color: #f1f1f1; border: 1px solid #3f3f3f; border-radius: 8px; padding: 7px;
}
QDialog#youtube QLineEdit:focus, QDialog#youtube QPushButton:hover:enabled { border-color: #ff0033; }
QDialog#youtube QPushButton#primary:enabled { background: #d6002b; color: white; }
QDialog#youtube QPushButton#currentPage { border-color: #ff0033; }
QDialog#youtube QPushButton:disabled { color: #888; }
QDialog#youtube QPushButton#currentPage[loading="true"] { border-color: #3f3f3f; }
"""


def youtubeIcon():
    pixmap = QtGui.QPixmap(96, 68)
    pixmap.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor("#ff0033"))
    painter.drawRoundedRect(pixmap.rect(), 19, 19)
    painter.setBrush(QtGui.QColor("white"))
    painter.drawPolygon(QtGui.QPolygon([QtCore.QPoint(39, 18), QtCore.QPoint(39, 50), QtCore.QPoint(65, 34)]))
    painter.end()
    return QtGui.QIcon(pixmap)


def videoId(query):
    try:
        url = urlsplit(query if "://" in query else "https://" + query)
        if url.scheme not in ("https", "http"):
            return None
        parts = url.path.strip("/").split("/")
        if url.hostname == "youtu.be":
            candidate = parts[0]
        elif url.hostname in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
            if parts == ["watch"]:
                candidate = parse_qs(url.query).get("v", [""])[0]
            elif len(parts) == 2 and parts[0] in ("shorts", "live", "embed"):
                candidate = parts[1]
            else:
                return None
        else:
            return None
        return candidate if VIDEO_ID.fullmatch(candidate) else None
    except ValueError:
        return None


class YoutubeDialog(QtWidgets.QDialog):
    def __init__(self, parent, client):
        super().__init__(parent)
        self.client = client
        self.query = ""
        self.page = 1
        self.lastPage = MAX_PAGES
        self.pages = {}
        self.thumbnails = {}
        self.pendingImages = {}
        self.visibleImages = {}
        self.timedOut = False
        self.network = QtNetwork.QNetworkAccessManager(self)
        self.network.finished.connect(self.thumbnailFinished)
        self.process = QtCore.QProcess(self)
        self.process.finished.connect(self.searchFinished)
        self.process.errorOccurred.connect(self.searchError)
        self.timeout = QtCore.QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.searchTimedOut)
        self.finished.connect(self.cancelSearch)

        self.setWindowTitle("YouTube")
        self.setObjectName("youtube")
        self.setStyleSheet(STYLE)
        self.resize(880, 340)
        icon = youtubeIcon()
        self.setWindowIcon(icon)
        logo = QtWidgets.QLabel()
        logo.setPixmap(icon.pixmap(30, 24))
        heading = QtWidgets.QLabel("YouTube")
        heading.setObjectName("heading")
        header = QtWidgets.QHBoxLayout()
        header.addWidget(logo)
        header.addWidget(heading, 1)

        self.input = QtWidgets.QLineEdit()
        self.input.setMaxLength(500)
        self.input.setPlaceholderText("Buscar vídeos ou colar um link do YouTube")
        self.searchButton = QtWidgets.QPushButton("Buscar")
        self.searchButton.setObjectName("primary")
        self.searchButton.setAutoDefault(False)
        search = QtWidgets.QHBoxLayout()
        search.addWidget(self.input)
        search.addWidget(self.searchButton)

        self.results = QtWidgets.QListWidget()
        self.results.setFlow(QtWidgets.QListView.LeftToRight)
        self.results.setMovement(QtWidgets.QListView.Static)
        self.results.setWrapping(False)
        self.results.setSpacing(6)
        self.results.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.results.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.results.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.results.setMinimumHeight(205)
        self.results.viewport().installEventFilter(self)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        self.pager = QtWidgets.QHBoxLayout()
        self.addButton = QtWidgets.QPushButton("Adicionar à playlist")
        self.addButton.setObjectName("primary")
        self.addButton.setAutoDefault(False)
        self.addButton.setEnabled(False)
        actions = QtWidgets.QHBoxLayout()
        actions.addLayout(self.pager)
        actions.addStretch()
        actions.addWidget(self.addButton)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(header)
        layout.addLayout(search)
        layout.addWidget(self.results, 1)
        layout.addWidget(self.status)
        layout.addLayout(actions)
        self.searchButton.clicked.connect(self.newSearch)
        self.input.returnPressed.connect(self.newSearch)
        self.results.currentItemChanged.connect(lambda item, previous: self.addButton.setEnabled(item is not None))
        self.results.itemDoubleClicked.connect(self.addSelection)
        self.addButton.clicked.connect(self.addSelection)

    def eventFilter(self, watched, event):
        if watched is self.results.viewport() and event.type() == QtCore.QEvent.Wheel:
            delta = event.angleDelta()
            if delta.y() and not delta.x():
                bar = self.results.horizontalScrollBar()
                bar.setValue(bar.value() - delta.y())
                return True
        return super().eventFilter(watched, event)

    def newSearch(self):
        query = " ".join(self.input.text().split())
        if not query or self.process.state() != QtCore.QProcess.NotRunning:
            return
        if query != self.query:
            self.query = query
            self.pages.clear()
            self.thumbnails.clear()
            self.lastPage = 1 if videoId(query) else MAX_PAGES
        self.loadPage(1)

    def loadPage(self, page):
        self.page = page
        if page in self.pages:
            self.showResults(self.pages[page])
            return
        self.showResults([], "Buscando…", loading=True)
        bundled = ytdlp.windowsExecutablePath() if sys.platform == "win32" else None
        executable = str(bundled) if bundled and bundled.is_file() else shutil.which("yt-dlp")
        if not executable:
            self.showResults([], "yt-dlp não encontrado.")
            return
        self.searchButton.setEnabled(False)
        self.timedOut = False
        args = ["--ignore-config", "--encoding", "utf-8", "--no-warnings", "--no-playlist", "--skip-download",
                "--dump-json", "--socket-timeout", "10"]
        vid = videoId(self.query)
        if vid:
            target = self.watchUrl(vid)
        else:
            first = (page - 1) * PAGE_SIZE + 1
            args += ["--flat-playlist", "--playlist-items", f"{first}:{first + PAGE_SIZE}"]
            target = f"ytsearch{MAX_PAGES * PAGE_SIZE}:{self.query}"
        if os.environ.get("APPIMAGE") or os.environ.get("APPDIR"):
            env = QtCore.QProcessEnvironment.systemEnvironment()
            for var in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
                env.remove(var)
            self.process.setProcessEnvironment(env)
        self.timeout.start(30000)
        self.process.start(executable, args + ["--", target])

    def searchTimedOut(self):
        self.timedOut = True
        self.process.kill()

    def cancelSearch(self):
        self.timeout.stop()
        if self.process.state() != QtCore.QProcess.NotRunning:
            self.process.kill()

    def searchError(self, error):
        if error == QtCore.QProcess.FailedToStart:
            self.timeout.stop()
            self.searchButton.setEnabled(True)
            self.showResults([], "Não foi possível iniciar o yt-dlp.")

    def searchFinished(self, code, exitStatus):
        self.timeout.stop()
        self.searchButton.setEnabled(True)
        output = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.process.readAllStandardError()
        if not self.isVisible():
            return
        if code or exitStatus != QtCore.QProcess.NormalExit:
            self.showResults([], "A busca demorou demais." if self.timedOut else "Falha na busca do YouTube.")
            return
        try:
            entries = [json.loads(line) for line in output.splitlines() if line.strip()]
        except ValueError:
            self.showResults([], "Resposta inválida do yt-dlp.")
            return
        entries = [entry for entry in entries if isinstance(entry, dict) and
                   isinstance(entry.get("id"), str) and VIDEO_ID.fullmatch(entry["id"])]
        if len(entries) <= PAGE_SIZE:
            last = self.page if entries else max(1, self.page - 1)
            self.lastPage = min(self.lastPage, last)
        self.pages[self.page] = entries[:PAGE_SIZE]
        self.showResults(self.pages[self.page])

    @staticmethod
    def watchUrl(vid):
        return f"https://www.youtube.com/watch?v={vid}"

    def showResults(self, entries, message=None, loading=False):
        self.visibleImages.clear()
        self.results.clear()
        for entry in entries:
            self.addCard(entry)
        self.results.horizontalScrollBar().setValue(0)
        self.status.setText(message if message is not None else ("" if entries else "Nenhum vídeo encontrado."))
        while self.pager.count():
            self.pager.takeAt(0).widget().deleteLater()
        if self.lastPage == 1 and self.page == 1:
            return
        first = max(1, self.page - 4)
        last = min(first + 4, self.lastPage)
        buttons = [("‹", min(self.page - 1, self.lastPage))]
        buttons += [(str(page), page) for page in range(first, last + 1)]
        buttons.append(("›", self.page + 1))
        for text, page in buttons:
            button = QtWidgets.QPushButton(text)
            button.setAutoDefault(False)
            if text == str(self.page):
                button.setObjectName("currentPage")
                button.setProperty("loading", loading)
            button.setEnabled(not loading and 1 <= page <= self.lastPage and page != self.page)
            button.clicked.connect(lambda checked=False, target=page: self.loadPage(target))
            self.pager.addWidget(button)

    def addCard(self, entry):
        vid = entry["id"]
        title = str(entry.get("title") or vid)
        item = QtWidgets.QListWidgetItem()
        item.setData(QtCore.Qt.UserRole, self.watchUrl(vid))
        item.setData(QtCore.Qt.UserRole + 1, bool(entry.get("live_status") == "is_live" or entry.get("is_live")))
        item.setData(QtCore.Qt.UserRole + 2, title)
        item.setToolTip(f"<qt>{escape(title)}</qt>")
        self.results.addItem(item)
        card = QtWidgets.QWidget()
        card.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        image = QtWidgets.QLabel()
        image.setFixedSize(176, 99)
        image.setStyleSheet("background: #303030")
        layout.addWidget(image)
        name = QtWidgets.QLabel()
        name.setTextFormat(QtCore.Qt.PlainText)
        name.setWordWrap(True)
        name.setFixedSize(176, 38)
        name.setText(title)
        layout.addWidget(name)
        duration = entry.get("duration")
        if entry.get("live_status") == "is_live" or entry.get("is_live"):
            duration = "AO VIVO"
        elif isinstance(duration, (int, float)) and duration >= 0:
            minutes, seconds = divmod(int(duration), 60)
            hours, minutes = divmod(minutes, 60)
            duration = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
        else:
            duration = ""
        channel = str(entry.get("channel") or entry.get("uploader") or "")
        views = entry.get("view_count")
        views = f"{views:,} visualizações".replace(",", ".") if isinstance(views, int) else ""
        details = QtWidgets.QLabel()
        details.setObjectName("details")
        details.setTextFormat(QtCore.Qt.PlainText)
        details.setFixedWidth(176)
        text = " · ".join(filter(None, (duration, channel)))
        details.setText(details.fontMetrics().elidedText(text, QtCore.Qt.ElideRight, 176))
        layout.addWidget(details)
        if views:
            count = QtWidgets.QLabel(views)
            count.setObjectName("details")
            layout.addWidget(count)
        item.setSizeHint(QtCore.QSize(188, 194))
        self.results.setItemWidget(item, card)
        self.visibleImages.setdefault(vid, []).append(image)
        if vid in self.thumbnails:
            image.setPixmap(self.thumbnails[vid])
        elif vid not in self.pendingImages.values():
            url = QtCore.QUrl(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg")
            self.pendingImages[self.network.get(QtNetwork.QNetworkRequest(url))] = vid

    def thumbnailFinished(self, reply):
        vid = self.pendingImages.pop(reply)
        pixmap = QtGui.QPixmap()
        if pixmap.loadFromData(reply.readAll()) and vid in self.visibleImages:
            pixmap = pixmap.scaled(176, 99, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            self.thumbnails[vid] = pixmap
            for label in self.visibleImages[vid]:
                label.setPixmap(pixmap)
        reply.deleteLater()

    def addSelection(self):
        item = self.results.currentItem()
        if item is None:
            return
        if not self.client.isConnectedAndInARoom() or not self.client.sharedPlaylistIsEnabled():
            self.status.setText("Entre em uma sala com playlist compartilhada para adicionar vídeos.")
            return
        window = self.parent()
        url = item.data(QtCore.Qt.UserRole)
        if window.isItemInPlaylist(url):
            self.status.setText("Este vídeo já está na playlist.")
            return
        live = item.data(QtCore.Qt.UserRole + 1)
        if self.client.serverFeatures.get("playlistYoutube"):
            self.client.addPlaylistYoutube(url, item.data(QtCore.Qt.UserRole + 2), live)
        elif live and self.client.serverFeatures.get("playlistLive"):
            self.client.addPlaylistLive(url)
        else:
            window.addStreamToPlaylist(url)
            window.playlistChangeCheck()
        self.accept()
