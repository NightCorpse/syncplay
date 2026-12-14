from html import escape

from syncplay.utils import resourcespath
from syncplay.vendor.Qt import QtCore, QtGui, QtNetwork, QtWidgets


# TorBox's site palette: https://torbox.app/
CARD_STYLE = """
QDialog#torbox { background: #0d0f13; color: #f4f7f8; }
QDialog#torbox QLabel { color: #f4f7f8; background: transparent; }
QDialog#torbox QLabel#heading { font-size: 26px; font-weight: bold; }
QDialog#torbox QLabel#sectionHeading { color: #34ba90; font-weight: bold; }
QDialog#torbox QLabel#secondary { color: #a5adb9; }
QDialog#torbox QLabel#poster { background: #1e2129; color: #a5adb9; border-radius: 7px; }
QDialog#torbox QLabel#rating { color: #ffd377; font-weight: bold; }
QDialog#torbox QFrame#resultsPanel { background: #12141b; border: 1px solid #212a36; border-radius: 10px; }
QDialog#torbox QListWidget { background: #12141b; border: 0; outline: 0; }
QDialog#torbox QListWidget::item { border: 1px solid transparent; border-radius: 7px; }
QDialog#torbox QListWidget::item:hover { background: #1e2129; }
QDialog#torbox QListWidget::item:selected { background: #142a25; border-color: #04bf8a; }
QDialog#torbox QScrollBar:horizontal { background: #1e2129; height: 8px; margin: 0; }
QDialog#torbox QScrollBar::handle:horizontal { background: #3b5250; border-radius: 4px; min-width: 26px; }
QDialog#torbox QScrollBar::handle:horizontal:hover { background: #34ba90; }
QDialog#torbox QScrollBar::add-line:horizontal, QDialog#torbox QScrollBar::sub-line:horizontal { width: 0; }
QDialog#torbox QLineEdit, QDialog#torbox QPushButton {
    color: #f4f7f8; background: #1e2129; border: 1px solid #212a36; border-radius: 7px; padding: 8px 12px;
}
QDialog#torbox QLineEdit:focus, QDialog#torbox QPushButton:hover:enabled,
QDialog#torbox QPushButton:focus:enabled { border-color: #04bf8a; }
QDialog#torbox QPushButton#primary { background: #04bf8a; color: #0d0f13; font-weight: bold; }
QDialog#torbox QPushButton#primary:hover:enabled { background: #39d4a7; }
QDialog#torbox QPushButton#primary:pressed:enabled { background: #34ba90; }
QDialog#torbox QPushButton:disabled, QDialog#torbox QPushButton#primary:disabled {
    color: #7d8794; background: #161921; border-color: #212a36;
}
"""


class TorboxDialog(QtWidgets.QDialog):
    def __init__(self, parent, client):
        super().__init__(parent)
        self.client = client
        self.history = []
        self.rows = []
        self.active = True
        self.pendingRequest = None
        self.images = {}
        self.imageRequests = {}
        self.visibleImages = {}
        self.network = QtNetwork.QNetworkAccessManager(self)
        self.setWindowTitle("TorBox")
        icon = QtGui.QIcon(resourcespath + "torbox.png")
        self.setWindowIcon(icon)
        self.setObjectName("torbox")
        self.setStyleSheet(CARD_STYLE)
        self.resize(900, 730)
        self.query = QtWidgets.QLineEdit()
        self.query.setPlaceholderText("Buscar filmes e séries")
        self.query.setMaxLength(200)
        self.searchButton = QtWidgets.QPushButton("Buscar")
        self.searchButton.setObjectName("primary")
        self.backButton = QtWidgets.QPushButton("Voltar")
        self.openButton = QtWidgets.QPushButton("Abrir")
        self.openButton.setObjectName("primary")
        self.results = self.resultList()
        self.seriesResults = self.resultList()
        self.selectedList = self.results
        self.moviesHeading = QtWidgets.QLabel("Filmes")
        self.seriesHeading = QtWidgets.QLabel("Séries")
        self.moviesHeading.setObjectName("sectionHeading")
        self.seriesHeading.setObjectName("sectionHeading")
        resultsPanel = QtWidgets.QFrame()
        resultsPanel.setObjectName("resultsPanel")
        sections = QtWidgets.QVBoxLayout(resultsPanel)
        sections.addWidget(self.moviesHeading)
        sections.addWidget(self.results, 1)
        sections.addWidget(self.seriesHeading)
        sections.addWidget(self.seriesResults, 1)
        heading = QtWidgets.QLabel("TorBox")
        heading.setObjectName("heading")
        logo = QtWidgets.QLabel()
        logo.setPixmap(icon.pixmap(26, 26))
        header = QtWidgets.QHBoxLayout()
        header.addWidget(logo)
        header.addWidget(heading, 1)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(self.query)
        bar.addWidget(self.searchButton)
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.backButton)
        actions.addStretch()
        actions.addWidget(self.openButton)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.addLayout(header)
        layout.addLayout(bar)
        layout.addWidget(resultsPanel, 1)
        layout.addWidget(self.status)
        layout.addLayout(actions)
        self.searchButton.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)
        self.backButton.clicked.connect(self.back)
        self.openButton.clicked.connect(self.openSelection)
        self.finished.connect(self._finished)
        self.showRows([], "")

    def resultList(self):
        results = QtWidgets.QListWidget()
        results.setResizeMode(QtWidgets.QListView.Adjust)
        results.setMovement(QtWidgets.QListView.Static)
        results.setSpacing(6)
        results.itemDoubleClicked.connect(self.openSelection)
        results.currentRowChanged.connect(lambda row: self.selectionChanged(results, row))
        return results

    def selectionChanged(self, results, row):
        if row >= 0:
            self.selectedList = results
            other = self.seriesResults if results is self.results else self.results
            other.setCurrentRow(-1)
        self.openButton.setEnabled(self.selectedList.isEnabled() and self.selectedList.currentRow() >= 0)

    def setStatus(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _finished(self):
        self.active = False
        self.pendingRequest = None
        if self.view == "sources" and self.history:
            self.back()
        else:
            self.setStatus(self.viewLabel)
            self.setBusy(False)
        for reply in list(self.imageRequests.values()):
            reply.abort()

    def showEvent(self, event):
        super().showEvent(event)
        self.active = True
        for url, labels in list(self.visibleImages.items()):
            if url not in self.images:
                for label in labels:
                    self.loadImage(url, label)

    def request(self, action, callback, **payload):
        pending = self.pendingRequest = object()
        self.setStatus("Carregando…")
        self.setBusy(True)

        def done(result):
            if self.pendingRequest is not pending:
                return
            self.pendingRequest = None
            if "error" in result:
                self.setStatus(result["error"])
                self.setBusy(False)
            else:
                self.setStatus("")
                self.setBusy(False)
                callback(result)

        self.client.requestTorbox(action, done, **payload)

    def setBusy(self, busy):
        self.query.setEnabled(not busy)
        self.searchButton.setEnabled(not busy)
        self.results.setEnabled(not busy)
        self.seriesResults.setEnabled(not busy)
        self.backButton.setEnabled(not busy and bool(self.history))
        self.openButton.setEnabled(not busy and self.selectedList.currentRow() >= 0)

    def showRows(self, rows, status, remember=False, add=False, view="list"):
        if remember:
            scroll = [(results.horizontalScrollBar().value(), results.verticalScrollBar().value())
                      for results in (self.results, self.seriesResults)]
            self.history.append((self.rows, self.viewLabel, self.view, self.selectedList,
                                 self.selectedList.currentRow(), scroll))
        self.rows = rows
        self.viewLabel = status
        self.view = view
        self.visibleImages.clear()
        search = view == "search"
        mainRows = [row for row in rows if row[3]["kind"] == "movie"] if search else rows
        seriesRows = [row for row in rows if row[3]["kind"] == "series"] if search else []
        self.moviesHeading.setVisible(search and bool(mainRows))
        self.results.setVisible(not search or bool(mainRows))
        self.seriesHeading.setVisible(bool(seriesRows))
        self.seriesResults.setVisible(bool(seriesRows))
        self.populateList(self.results, mainRows, view)
        self.populateList(self.seriesResults, seriesRows, view)
        self.selectedList = self.results if mainRows or not seriesRows else self.seriesResults
        self.selectedList.setCurrentRow(0 if rows else -1)
        self.openButton.setText("Adicionar à playlist" if add else "Abrir")
        self.setStatus(status)
        self.setBusy(False)

    def populateList(self, results, rows, view):
        results.clear()
        posters = view in ("search", "posters")
        strip = view == "search"
        results.setViewMode(QtWidgets.QListView.IconMode if posters else QtWidgets.QListView.ListMode)
        results.setFlow(QtWidgets.QListView.LeftToRight if posters else QtWidgets.QListView.TopToBottom)
        results.setWrapping(posters and not strip)
        results.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff if strip else QtCore.Qt.ScrollBarAsNeeded)
        results.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded if strip else QtCore.Qt.ScrollBarAlwaysOff)
        results.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        results.setMinimumHeight(286 if strip and rows else 0)
        for text, detail, action, payload, *art in rows:
            image, meta, badge = art if art else (None, "", None)
            rating = ""
            if badge:
                rating, background, foreground = badge
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.UserRole, (action, payload))
            item.setData(QtCore.Qt.AccessibleTextRole, " · ".join(filter(None, (text, meta, rating))))
            if detail:
                item.setToolTip("<qt>{}</qt>".format(escape(detail)))
            results.addItem(item)
            card = QtWidgets.QWidget()
            card.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            body = QtWidgets.QVBoxLayout()
            body.setSpacing(3)
            block = QtWidgets.QVBoxLayout(card) if posters else QtWidgets.QHBoxLayout(card)
            block.setContentsMargins(8, 7, 8, 7)
            block.setSpacing(10)
            if posters or view == "episodes":
                size = QtCore.QSize(120, 174) if posters else QtCore.QSize(144, 81)
                preview = QtWidgets.QLabel("Sem imagem")
                preview.setObjectName("poster")
                preview.setAlignment(QtCore.Qt.AlignCenter)
                preview.setFixedSize(size)
                block.addWidget(preview, alignment=QtCore.Qt.AlignHCenter if posters else QtCore.Qt.AlignVCenter)
                self.loadImage(image, preview)
            title = QtWidgets.QLabel()
            title.setTextFormat(QtCore.Qt.PlainText)
            title.setText(text)
            title.setWordWrap(True)
            title.setMaximumHeight(title.fontMetrics().lineSpacing() * 2 + 4)
            font = title.font()
            font.setBold(True)
            title.setFont(font)
            body.addWidget(title)
            for value, name in ((meta, "secondary"), (rating, "rating")):
                if value:
                    label = QtWidgets.QLabel()
                    label.setObjectName(name)
                    label.setTextFormat(QtCore.Qt.PlainText)
                    label.setText(value)
                    if name == "rating":
                        label.setStyleSheet(
                            f"QLabel#rating {{ background: {background}; color: {foreground}; "
                            "border-radius: 4px; padding: 2px 6px; }"
                        )
                        body.addWidget(label, alignment=QtCore.Qt.AlignLeft)
                    else:
                        body.addWidget(label)
            body.addStretch()
            block.addLayout(body, 1)
            item.setSizeHint(QtCore.QSize(144, 263) if posters else QtCore.QSize(0, 97 if view == "episodes" else (63 if meta else 45)))
            results.setItemWidget(item, card)

    def back(self):
        rows, status, view, selectedList, row, scroll = self.history.pop()
        self.showRows(rows, status, view=view)
        selectedList.setCurrentRow(row)
        for results, (horizontal, vertical) in zip((self.results, self.seriesResults), scroll):
            results.doItemsLayout()
            results.horizontalScrollBar().setValue(horizontal)
            results.verticalScrollBar().setValue(vertical)

    def loadImage(self, url, label):
        if not isinstance(url, str):
            return
        address = QtCore.QUrl(url)
        if address.scheme() != "https" or address.host() not in {
            "image.tmdb.org", "media.kitsu.io", "media.kitsu.app", "images.kitsu.io", "images.kitsu.app",
            "cdn.kitsu.io", "cdn.kitsu.app", "s4.anilist.co", "cdn.myanimelist.net",
        } or address.userInfo():
            return
        labels = self.visibleImages.setdefault(url, [])
        if label not in labels:
            labels.append(label)
        if url in self.images:
            self.showImage(url, label)
            return
        if not self.active or url in self.imageRequests:
            return
        request = QtNetwork.QNetworkRequest(address)
        request.setAttribute(QtNetwork.QNetworkRequest.RedirectPolicyAttribute, QtNetwork.QNetworkRequest.SameOriginRedirectPolicy)
        if hasattr(request, "setTransferTimeout"):
            request.setTransferTimeout(12000)
        reply = self.network.get(request)
        self.imageRequests[url] = reply

        def finished():
            self.imageRequests.pop(url, None)
            if self.active and reply.error() == QtNetwork.QNetworkReply.NoError and reply.bytesAvailable() <= 4 * 1024 * 1024:
                image = QtGui.QPixmap()
                if image.loadFromData(reply.readAll()):
                    if len(self.images) >= 96:
                        self.images.pop(next(iter(self.images)))
                    self.images[url] = image
                    for target in self.visibleImages.get(url, []):
                        self.showImage(url, target)
            reply.deleteLater()

        reply.finished.connect(finished)

    def showImage(self, url, label):
        image = self.images[url].scaled(label.size(), QtCore.Qt.KeepAspectRatioByExpanding, QtCore.Qt.SmoothTransformation)
        x = (image.width() - label.width()) // 2
        y = (image.height() - label.height()) // 2
        label.setPixmap(image.copy(x, y, label.width(), label.height()))

    def search(self):
        query = self.query.text().strip()
        if not query or not self.searchButton.isEnabled():
            return
        self.request("search", self.showSearch, query=query)

    def showSearch(self, data):
        self.history.clear()
        entries = data["movies"] + data["series"]
        rows = []
        for entry in entries:
            kind = entry["kind"]
            meta = entry["year"] or ""
            rating = self.rating(entry.get("rating"), entry.get("ratingSource", "tmdb"))
            action = "sources" if kind == "movie" else "show"
            rows.append((entry["title"], entry["overview"], action,
                         {"kind": kind, "media": entry["id"]}, entry.get("thumb"), meta, rating))
        self.showRows(rows, "" if rows else "Nenhum filme ou série encontrado.", view="search")

    @staticmethod
    def rating(value, source="imdb"):
        if value is None:
            return None
        if source != "imdb":
            return f"★ {value:.1f} TMDB", "#303443", "#ffd377"
        # Match the IMDb episode rating scale used in NightlyCinema.
        colors = ((9, "#186a3b", "#ffffff"), (8, "#28b463", "#ffffff"),
                  (7.5, "#f4d03f", "#1d1d1f"), (7, "#f39c12", "#1d1d1f"),
                  (6, "#e74c3c", "#ffffff"), (0, "#633974", "#ffffff"))
        background, foreground = next((bg, fg) for minimum, bg, fg in colors if value >= minimum)
        return f"IMDb {value:.1f}", background, foreground

    def openSelection(self):
        item = self.selectedList.currentItem()
        if item is None or not self.selectedList.isEnabled():
            return
        action, payload = item.data(QtCore.Qt.UserRole)
        callbacks = {
            "show": lambda data: self.showSeasons(data, payload["media"]),
            "season": lambda data: self.showEpisodes(data, payload["media"], payload["season"]),
            "sources": self.showSources,
            "add": lambda data: self.accept(),
        }
        self.request(action, callbacks[action], **payload)

    def showSeasons(self, data, media):
        rows = [(f"{item['name']} · {item['episodes']} episódios", "", "season",
                 {"media": media, "season": item["number"]}, data.get("thumb"), "Temporada", "") for item in data["seasons"]]
        self.showRows(rows, data["title"], remember=True, view="posters")

    def showEpisodes(self, data, media, season):
        rows = [(f"{item['number']:02d} · {item['title']}",
                 item["overview"], "sources",
                 {"kind": "series", "media": media, "season": season, "episode": item["number"]},
                 item.get("thumb"), " · ".join(filter(None, (item.get("date"), f"{item['runtime']} min" if item.get("runtime") else ""))),
                 self.rating(item.get("rating")))
                for item in data["episodes"]]
        self.showRows(rows, f"Episódios da temporada {season}", remember=True, view="episodes")

    def showSources(self, data):
        rows = []
        for item in data["sources"]:
            fields = [item["quality"], item["size"], item["languages"], item["site"]]
            if item["seeders"] is not None:
                fields.insert(2, f"{item['seeders']} seeds")
            rows.append((item["release"], item["file"], "add", {"token": item["token"]},
                         None, " · ".join(filter(None, fields)), ""))
        label = data["title"] if rows else f"{data['title']} — nenhuma fonte em cache no TorBox."
        self.showRows(rows, label, remember=True, add=True, view="sources")
