
import hashlib
import json
import os
import socket
import ssl
import sys
from datetime import datetime

import syncplay
from syncplay import constants
from syncplay import utils
from syncplay.messages import getMessage, getLanguages, setLanguage, getInitialLanguage, messages_en
from syncplay.watched import getDefaultWatchedHistoryExportFilename, WatchedHistoryError, WatchedHistoryImportExportHelper, WatchedHistoryInvalidImportError
from syncplay.utils import isLinux, isMacOS, isWindows
from syncplay.utils import resourcespath, posixresourcespath

from syncplay.vendor.Qt import QtCore, QtWidgets, QtGui, __binding__, IsPySide, IsPySide2, IsPySide6
from syncplay.vendor.Qt.QtCore import Qt, QSettings, QCoreApplication, QSize, QPoint, QLine, QEventLoop, Signal
from syncplay.vendor.Qt.QtWidgets import QApplication, QLineEdit, QLabel, QCheckBox, QButtonGroup, QRadioButton, QDoubleSpinBox, QSpinBox, QPlainTextEdit
from syncplay.vendor.Qt.QtGui import QCursor, QIcon, QDesktopServices
if not IsPySide6:
    try:
        if hasattr(QtCore.Qt, 'AA_EnableHighDpiScaling'):
            QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    except AttributeError:
        pass  # To ignore error "Attribute Qt::AA_EnableHighDpiScaling must be set before QCoreApplication is created"
    if hasattr(QtCore.Qt, 'AA_UseHighDpiPixmaps'):
        QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
if IsPySide6:
    from PySide6.QtCore import QStandardPaths
elif IsPySide2:
    from PySide2.QtCore import QStandardPaths


class GuiConfiguration:
    def __init__(self, config, error=None, defaultConfig=None):
        self.defaultConfig = defaultConfig
        self.config = config
        self.error = error
        constants.DEBUG_MODE = config['debug']

    def run(self):
        if QCoreApplication.instance() is None:
            self.app = QtWidgets.QApplication(sys.argv)
        dialog = ConfigDialog(self.config, self.error, self.defaultConfig)
        configLoop = QEventLoop()
        dialog.show()
        dialog.closed.connect(configLoop.quit)
        configLoop.exec_()

    def getProcessedConfiguration(self):
        return self.config

    class WindowClosed(Exception):
        pass


class ConfigDialog(QtWidgets.QDialog):

    pressedclosebutton = True
    moreToggling = False

    closed = Signal()

    def moreToggled(self):
        self.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        if self.moreToggling is False:
            self.moreToggling = True

            if self.showmoreCheckbox.isChecked():
                self.tabListFrame.show()
                self.resetButton.show()
                self.playerargsTextbox.show()
                self.playerargsLabel.show()
                self.mediapathTextbox.show()
                self.mediapathLabel.show()
                self.mediabrowseButton.show()
                self.saveMoreState(True)
                self.tabListWidget.setCurrentRow(0)
                self.ensureTabListIsVisible()
                if isMacOS(): self.mediaplayerSettingsGroup.setFixedHeight(self.mediaplayerSettingsGroup.minimumSizeHint().height())
                self.stackedFrame.setFixedHeight(self.stackedFrame.minimumSizeHint().height())
            else:
                self.tabListFrame.hide()
                self.resetButton.hide()
                self.playerargsTextbox.hide()
                self.playerargsLabel.hide()
                if self.mediapathTextbox.text() == "":
                    self.mediapathTextbox.hide()
                    self.mediapathLabel.hide()
                    self.mediabrowseButton.hide()
                else:
                    self.mediapathTextbox.show()
                    self.mediapathLabel.show()
                    self.mediabrowseButton.show()
                self.saveMoreState(False)
                self.stackedLayout.setCurrentIndex(0)
                if isMacOS():
                    self.mediaplayerSettingsGroup.setFixedHeight(self.mediaplayerSettingsGroup.minimumSizeHint().height())
                    newHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+50
                else:
                    newHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+13
                if self.error:
                    newHeight += self.errorLabel.height()+3
                self.stackedFrame.setFixedHeight(newHeight)
            self.adjustSize()
            if isMacOS():
                newHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+50+16
                self.setFixedWidth(self.sizeHint().width())
                self.setFixedHeight(newHeight)
            else:
                self.setFixedSize(self.sizeHint())
        self.moreToggling = False
        self.setFixedWidth(self.minimumSizeHint().width())

    def changedPlayerArgs(self):
        self.perPlayerArgs[self.config["playerPath"]] = utils.parseCommandLineString(self.playerargsTextbox.text())

    def languageChanged(self):
        setLanguage(str(self.languageCombobox.itemData(self.languageCombobox.currentIndex())))
        QtWidgets.QMessageBox.information(self, "Syncplay", getMessage("language-changed-msgbox-label"))

    def loadLastUpdateCheckDate(self):
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "Interface")
        settings.beginGroup("Update")
        try:
            self.lastCheckedForUpdates = settings.value("lastCheckedQt", None)
            if self.lastCheckedForUpdates:
                if self.config["lastCheckedForUpdates"] != None and self.config["lastCheckedForUpdates"] != "":
                    if self.lastCheckedForUpdates.toPython() > datetime.strptime(self.config["lastCheckedForUpdates"], "%Y-%m-%d %H:%M:%S.%f"):
                        self.config["lastCheckedForUpdates"] = self.lastCheckedForUpdates.toString("yyyy-MM-d HH:mm:ss.z")
                else:
                    self.config["lastCheckedForUpdates"] = self.lastCheckedForUpdates.toString("yyyy-MM-d HH:mm:ss.z")
        except:
            self.config["lastCheckedForUpdates"] = None

    def loadMediaBrowseSettings(self):
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MediaBrowseDialog")
        settings.beginGroup("MediaBrowseDialog")
        self.mediadirectory = settings.value("mediadir", "")
        settings.endGroup()

    def saveMediaBrowseSettings(self):
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MediaBrowseDialog")
        settings.beginGroup("MediaBrowseDialog")
        settings.setValue("mediadir", self.mediadirectory)
        settings.endGroup()

    def getMoreState(self):
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MoreSettings")
        settings.beginGroup("MoreSettings")
        morestate = str.lower(str(settings.value("ShowMoreSettings", "false")))
        settings.endGroup()
        if morestate == "true":
            return True
        else:
            return False

    def saveMoreState(self, morestate):
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MoreSettings")
        settings.beginGroup("MoreSettings")
        settings.setValue("ShowMoreSettings", morestate)
        settings.endGroup()

    def showErrorMessage(self, errorMessage, critical=False):
        if critical:
            QtWidgets.QMessageBox.critical(self, "Syncplay", errorMessage)
        else:
            QtWidgets.QMessageBox.warning(self, "Syncplay", errorMessage)

    def _getWatchedHistoryDefaultDirectory(self):
        return QStandardPaths.standardLocations(QStandardPaths.DocumentsLocation)[0]

    def _exportWatchedHistory(self):
        options = QtWidgets.QFileDialog.Options()
        exportPath, filtr = QtWidgets.QFileDialog.getSaveFileName(
            self,
            getMessage("watched-history-export-title"),
            os.path.join(self._getWatchedHistoryDefaultDirectory(), getDefaultWatchedHistoryExportFilename()),
            getMessage("watched-history-json-filter"), "", options)
        if not exportPath:
            return

        helper = WatchedHistoryImportExportHelper(
            self.config,
            utils.convertMultilineStringToList(self.mediasearchTextEdit.toPlainText()),
            self.watchedSubfolderEdit.text())
        addMissingFiles = False
        try:
            missingFiles = helper.getUnindexedWatchedSubfolderFiles()
            if missingFiles:
                examples = missingFiles[:10]
                messageBox = QtWidgets.QMessageBox(self)
                messageBox.setWindowTitle(getMessage("watched-history-export-title"))
                messageBox.setText(getMessage("watched-history-reconcile-prompt").format(len(missingFiles), "\n".join(examples)))
                addButton = messageBox.addButton(getMessage("watched-history-add-and-export"), QtWidgets.QMessageBox.AcceptRole)
                exportOnlyButton = messageBox.addButton(getMessage("watched-history-export-without-adding"), QtWidgets.QMessageBox.ActionRole)
                messageBox.addButton(QtWidgets.QMessageBox.Cancel)
                messageBox.exec_()
                clickedButton = messageBox.clickedButton()
                if clickedButton == addButton:
                    addMissingFiles = True
                elif clickedButton == exportOnlyButton:
                    addMissingFiles = False
                else:
                    return

            result = helper.exportWatchedHistory(exportPath, addMissingFiles)
            message = getMessage("watched-history-export-success").format(exportPath)
            if result.get("added"):
                message += "\n\n" + getMessage("watched-history-export-added").format(result.get("added"))
            if result.get("backupPath"):
                message += "\n\n" + getMessage("watched-history-backup-created").format(result.get("backupPath"))
            QtWidgets.QMessageBox.information(self, "Syncplay", message)
        except WatchedHistoryInvalidImportError:
            self.showErrorMessage(getMessage("watched-history-invalid-error"))
        except WatchedHistoryError as e:
            self.showErrorMessage(getMessage("watched-history-operation-error").format(e))
        except Exception as e:
            self.showErrorMessage(getMessage("watched-history-operation-error").format(e))

    def _importWatchedHistory(self):
        options = QtWidgets.QFileDialog.Options()
        importPath, filtr = QtWidgets.QFileDialog.getOpenFileName(
            self,
            getMessage("watched-history-import-title"),
            self._getWatchedHistoryDefaultDirectory(),
            getMessage("watched-history-json-filter"), "", options)
        if not importPath:
            return

        helper = WatchedHistoryImportExportHelper(
            self.config,
            utils.convertMultilineStringToList(self.mediasearchTextEdit.toPlainText()),
            self.watchedSubfolderEdit.text())
        try:
            result = helper.importAndMergeWatchedHistory(importPath)
            if result.get("changed"):
                message = getMessage("watched-history-import-success").format(
                    result.get("added"), result.get("updated"), result.get("unchanged"), result.get("skipped"))
                if result.get("backupPath"):
                    message += "\n" + getMessage("watched-history-backup-created").format(result.get("backupPath"))
            else:
                message = getMessage("watched-history-no-import-changes")
            QtWidgets.QMessageBox.information(self, "Syncplay", message)
        except WatchedHistoryInvalidImportError:
            self.showErrorMessage(getMessage("watched-history-invalid-error"))
        except WatchedHistoryError as e:
            self.showErrorMessage(getMessage("watched-history-operation-error").format(e))
        except Exception as e:
            self.showErrorMessage(getMessage("watched-history-operation-error").format(e))

    def browseMediapath(self):
        self.loadMediaBrowseSettings()
        options = QtWidgets.QFileDialog.Options()
        if IsPySide:
            if self.config["mediaSearchDirectories"] and os.path.isdir(self.config["mediaSearchDirectories"][0]):
                defaultdirectory = self.config["mediaSearchDirectories"][0]
            elif os.path.isdir(self.mediadirectory):
                defaultdirectory = self.mediadirectory
            elif os.path.isdir(QDesktopServices.storageLocation(QDesktopServices.MoviesLocation)):
                defaultdirectory = QDesktopServices.storageLocation(QDesktopServices.MoviesLocation)
            elif os.path.isdir(QDesktopServices.storageLocation(QDesktopServices.HomeLocation)):
                defaultdirectory = QDesktopServices.storageLocation(QDesktopServices.HomeLocation)
            else:
                defaultdirectory = ""
        elif IsPySide6 or IsPySide2:
            if self.config["mediaSearchDirectories"] and os.path.isdir(self.config["mediaSearchDirectories"][0]):
                defaultdirectory = self.config["mediaSearchDirectories"][0]
            elif os.path.isdir(self.mediadirectory):
                defaultdirectory = self.mediadirectory
            elif os.path.isdir(QStandardPaths.standardLocations(QStandardPaths.MoviesLocation)[0]):
                defaultdirectory = QStandardPaths.standardLocations(QStandardPaths.MoviesLocation)[0]
            elif os.path.isdir(QStandardPaths.standardLocations(QStandardPaths.HomeLocation)[0]):
                defaultdirectory = QStandardPaths.standardLocations(QStandardPaths.HomeLocation)[0]
            else:
                defaultdirectory = ""
        browserfilter = "All files (*)"
        fileName, filtr = QtWidgets.QFileDialog.getOpenFileName(
            self, "Browse for media files", defaultdirectory,
            browserfilter, "", options)
        if fileName:
            self.mediapathTextbox.setText(os.path.normpath(fileName))
            self.mediadirectory = os.path.dirname(fileName)
            self.saveMediaBrowseSettings()

    def _checkServerPassword(self, host, port, username, password, room):
        authErrors = {
            getMessage("password-required-server-error"),
            getMessage("wrong-password-server-error"),
            messages_en.en["password-required-server-error"],
            messages_en.en["wrong-password-server-error"],
        }
        if not host or not port:
            return None
        sock = None
        try:
            sock = socket.create_connection((host, int(port)), timeout=5)
            sock.settimeout(5)
            buf = b""

            def recvMessage():
                nonlocal buf
                while b"\n" not in buf:
                    chunk = sock.recv(4096)
                    if not chunk:
                        return None
                    buf += chunk
                line, buf = buf.split(b"\n", 1)
                return json.loads(line.decode("utf-8", errors="replace").strip())

            def sendMessage(payload):
                sock.sendall((json.dumps(payload) + "\r\n").encode("utf-8"))

            def sendHello():
                hello = {
                    "username": username,
                    "room": {"name": room or constants.DEFAULT_ROOM},
                    "version": "1.2.255",
                    "realversion": syncplay.version,
                }
                if password:
                    hello["password"] = hashlib.md5(password.encode("utf-8")).hexdigest()
                sendMessage({"Hello": hello})

            sendMessage({"TLS": {"startTLS": "send"}})
            msg = recvMessage()
            if msg and "TLS" in msg and str(msg["TLS"].get("startTLS", "")).lower() == "true":
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=host)
                sock.settimeout(5)
                sendHello()
                msg = recvMessage()
            elif msg and "TLS" in msg:
                sendHello()
                msg = recvMessage()
            elif msg and "Error" in msg and "startTLS" in str(msg["Error"].get("message", "")):
                sendHello()
                msg = recvMessage()

            if msg and "Error" in msg:
                err = str(msg["Error"].get("message", ""))
                if err in authErrors:
                    if err in (getMessage("wrong-password-server-error"), messages_en.en["wrong-password-server-error"]):
                        return ("critical", getMessage("wrong-password-server-error"))
                    return ("warning", getMessage("password-required-server-error"))
        except (OSError, socket.error):
            return ("critical", getMessage("connection-failed-notification"))
        except Exception:
            return None
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
        return None

    def _saveDataAndLeave(self):
        username = self.usernameTextbox.text().strip()
        if not username:
            self.showErrorMessage(getMessage("username-required-error"))
            self.usernameTextbox.setFocus()
            return
        password = self.serverpassTextbox.text()
        if not password:
            self.showErrorMessage(getMessage("password-required-server-error"))
            self.serverpassTextbox.setFocus()
            return
        self.usernameTextbox.setText(username)
        self.runButton.setEnabled(False)
        QApplication.processEvents()
        try:
            checkError = self._checkServerPassword(
                self.config.get("host"), self.config.get("port"),
                username, password, self.config.get("room"),
            )
        finally:
            self.runButton.setEnabled(True)
        if checkError:
            level, message = checkError
            self.showErrorMessage(message, critical=(level == "critical"))
            if message == getMessage("wrong-password-server-error"):
                self.serverpassTextbox.setFocus()
                self.serverpassTextbox.selectAll()
            return
        self.loadLastUpdateCheckDate()

        self.config["perPlayerArguments"] = self.perPlayerArgs
        self.config["mediaSearchDirectories"] = utils.convertMultilineStringToList(self.mediasearchTextEdit.toPlainText())
        self.config["trustedDomains"] = utils.convertMultilineStringToList(self.trusteddomainsTextEdit.toPlainText())

        self.config['password'] = password
        self.processWidget(self, lambda w: self.saveValues(w))
        self.config['language'] = str(self.languageCombobox.itemData(self.languageCombobox.currentIndex()))
        if self.mediapathTextbox.text() == "":
            self.config['file'] = None
        elif os.path.isfile(os.path.abspath(self.mediapathTextbox.text())):
            self.config['file'] = os.path.abspath(self.mediapathTextbox.text())
        else:
            self.config['file'] = str(self.mediapathTextbox.text())
        self.pressedclosebutton = False
        self.close()
        self.closed.emit()

    def closeEvent(self, event):
        if self.pressedclosebutton:
            super(ConfigDialog, self).closeEvent(event)
            self.closed.emit()
            sys.exit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            sys.exit()

    def dragEnterEvent(self, event):
        data = event.mimeData()
        urls = data.urls()
        if urls and urls[0].scheme() == 'file':
            event.acceptProposedAction()

    def dropEvent(self, event):
        data = event.mimeData()
        urls = data.urls()
        if urls and urls[0].scheme() == 'file':
            dropfilepath = os.path.abspath(str(event.mimeData().urls()[0].toLocalFile()))
            if dropfilepath[-4:].lower() == ".exe":
                event.ignore()
                return
            else:
                self.mediapathTextbox.setText(dropfilepath)
                self.mediapathTextbox.show()
                self.mediapathLabel.show()
                self.mediabrowseButton.show()
                if not self.showmoreCheckbox.isChecked():
                    newHeight = self.connectionSettingsGroup.minimumSizeHint().height() + self.mediaplayerSettingsGroup.minimumSizeHint().height() + self.bottomButtonFrame.minimumSizeHint().height() + 3
                    if self.error:
                        newHeight += self.errorLabel.height() + 3
                    self.stackedFrame.setFixedHeight(newHeight)
                    self.adjustSize()
                    self.setFixedSize(self.sizeHint())

    def processWidget(self, container, torun):
        for widget in container.children():
            self.processWidget(widget, torun)
            if hasattr(widget, 'objectName') and widget.objectName() and widget.objectName()[:3] != "qt_":
                torun(widget)

    def loadTooltips(self, widget):
        tooltipName = widget.objectName().lower().split(constants.CONFIG_NAME_MARKER)[0] + "-tooltip"
        if tooltipName[:1] == constants.INVERTED_STATE_MARKER or tooltipName[:1] == constants.LOAD_SAVE_MANUALLY_MARKER:
            tooltipName = tooltipName[1:]
        widget.setToolTip(getMessage(tooltipName))

    def loadValues(self, widget):
        valueName = str(widget.objectName())
        if valueName[:1] == constants.LOAD_SAVE_MANUALLY_MARKER:
            return

        if isinstance(widget, QCheckBox) and widget.objectName():
            if valueName[:1] == constants.INVERTED_STATE_MARKER:
                valueName = valueName[1:]
                inverted = True
            else:
                inverted = False
            if self.config[valueName] is None:
                widget.setTristate(True)
                widget.setCheckState(Qt.PartiallyChecked)
                widget.stateChanged.connect(lambda: widget.setTristate(False))
            else:
                widget.setChecked(self.config[valueName] != inverted)
        elif isinstance(widget, QRadioButton):
            radioName, radioValue = valueName.split(constants.CONFIG_NAME_MARKER)[1].split(constants.CONFIG_VALUE_MARKER)
            if self.config[radioName] == radioValue:
                widget.setChecked(True)
        elif isinstance(widget, QLineEdit):
            widget.setText(self.config[valueName])
        elif isinstance(widget, QSpinBox):
            try:
                widget.setValue(int(self.config[valueName]))
            except (KeyError, TypeError, ValueError):
                pass

    def saveValues(self, widget):
        valueName = str(widget.objectName())
        if valueName[:1] == constants.LOAD_SAVE_MANUALLY_MARKER:
            return

        if isinstance(widget, QCheckBox) and widget.objectName():
            if widget.checkState() == Qt.PartiallyChecked:
                self.config[valueName] = None
            else:
                if valueName[:1] == constants.INVERTED_STATE_MARKER:
                    valueName = valueName[1:]
                    inverted = True
                else:
                    inverted = False
                self.config[valueName] = widget.isChecked() != inverted
        elif isinstance(widget, QRadioButton):
            radioName, radioValue = valueName.split(constants.CONFIG_NAME_MARKER)[1].split(constants.CONFIG_VALUE_MARKER)
            if widget.isChecked():
                self.config[radioName] = radioValue
        elif isinstance(widget, QLineEdit):
            self.config[valueName] = widget.text()
        elif isinstance(widget, QSpinBox):
            try:
                self.config[valueName] = widget.value()
            except (KeyError, AttributeError):
                pass

    def connectChildren(self, widget):
        widgetName = str(widget.objectName())
        if widgetName in self.subitems:
            widget.stateChanged.connect(lambda: self.updateSubwidgets(self, widget))
            self.updateSubwidgets(self, widget)

    def updateSubwidgets(self, container, parentwidget, subwidgets=None):
        widgetName = parentwidget.objectName()
        if not subwidgets:
            subwidgets = self.subitems[widgetName]
        for widget in container.children():
            self.updateSubwidgets(widget, parentwidget, subwidgets)
            if hasattr(widget, 'objectName') and widget.objectName() and widget.objectName() in subwidgets:
                widget.setDisabled(not parentwidget.isChecked())

    def addBasicTab(self):
        config = self.config
        error = self.error
        if self.datacleared == True:
            error = constants.ERROR_MESSAGE_MARKER + "{}".format(getMessage("gui-data-cleared-notification"))
            self.error = error
        self.perPlayerArgs = self.config["perPlayerArguments"]
        self.mediaSearchDirectories = self.config["mediaSearchDirectories"]
        self.trustedDomains = self.config["trustedDomains"]

        self.connectionSettingsGroup = QtWidgets.QGroupBox(getMessage("connection-group-title"))
        self.usernameLabel = QLabel(getMessage("name-label"), self)
        self.usernameTextbox = QLineEdit(self)
        self.usernameTextbox.returnPressed.connect(self._saveDataAndLeave)
        self.defaultroomLabel = QLabel(getMessage("room-label"), self)
        self.defaultroomTextbox = QLineEdit(config["room"], self)
        self.defaultroomTextbox.setDisabled(True)
        self.serverpassLabel = QLabel(getMessage("password-label"), self)
        self.serverpassTextbox = QLineEdit(config["password"] or "", self)
        self.serverpassTextbox.setEchoMode(QLineEdit.Password)
        self.serverpassTextbox.returnPressed.connect(self._saveDataAndLeave)
        self.usernameLabel.setObjectName("name")
        self.usernameTextbox.setObjectName("name")
        self.serverpassLabel.setObjectName("password")
        self.serverpassTextbox.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "password")
        self.defaultroomLabel.setObjectName("room")
        self.defaultroomTextbox.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "room")

        self.connectionSettingsLayout = QtWidgets.QGridLayout()
        self.connectionSettingsLayout.addWidget(self.usernameLabel, 0, 0)
        self.connectionSettingsLayout.addWidget(self.usernameTextbox, 0, 1)
        self.connectionSettingsLayout.addWidget(self.defaultroomLabel, 1, 0)
        self.connectionSettingsLayout.addWidget(self.defaultroomTextbox, 1, 1)
        self.connectionSettingsLayout.addWidget(self.serverpassLabel, 2, 0)
        self.connectionSettingsLayout.addWidget(self.serverpassTextbox, 2, 1)
        self.connectionSettingsLayout.setSpacing(10)
        self.connectionSettingsGroup.setLayout(self.connectionSettingsLayout)
        if isMacOS():
            self.connectionSettingsGroup.setFixedHeight(self.connectionSettingsGroup.minimumSizeHint().height())
        else:
            self.connectionSettingsGroup.setMaximumHeight(self.connectionSettingsGroup.minimumSizeHint().height())

        self.playerargsTextbox = QLineEdit(
            utils.getPlayerArgumentsByPathAsText(self.perPlayerArgs, config["playerPath"]), self)
        self.playerargsTextbox.textEdited.connect(self.changedPlayerArgs)
        self.playerargsLabel = QLabel(getMessage("player-arguments-label"), self)

        self.mediaplayerSettingsGroup = QtWidgets.QGroupBox(getMessage("media-setting-title"))
        self.executablepathLabel = QLabel(getMessage("media-player-label"), self)
        self.mpvLabel = QLabel("mpv", self)
        mpvIconLabel = QLabel(self)
        mpvIconLabel.setPixmap(QIcon(resourcespath + constants.MPV_ICONPATH).pixmap(16, 16))
        mpvDisplay = QtWidgets.QHBoxLayout()
        mpvDisplay.setSpacing(10)
        mpvDisplay.addWidget(self.executablepathLabel)
        mpvDisplay.addWidget(mpvIconLabel)
        mpvDisplay.addWidget(self.mpvLabel)
        mpvDisplay.addStretch()
        self.mediapathTextbox = QLineEdit(config['file'], self)
        self.mediapathLabel = QLabel(getMessage("media-path-label"), self)
        self.mediabrowseButton = QtWidgets.QPushButton(QtGui.QIcon(resourcespath + 'folder_explore.png'), getMessage("browse-label"))
        self.mediabrowseButton.clicked.connect(self.browseMediapath)

        self.executablepathLabel.setObjectName("executable-path")
        self.mediapathLabel.setObjectName("media-path")
        self.mediapathTextbox.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "media-path")
        self.playerargsLabel.setObjectName("player-arguments")
        self.playerargsTextbox.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "player-arguments")

        self.mediaplayerSettingsLayout = QtWidgets.QGridLayout()
        self.mediaplayerSettingsLayout.addLayout(mpvDisplay, 0, 0, 1, 4)
        self.mediaplayerSettingsLayout.addWidget(self.mediapathLabel, 1, 0, 1, 2)
        self.mediaplayerSettingsLayout.addWidget(self.mediapathTextbox, 1, 2, 1, 1)
        self.mediaplayerSettingsLayout.addWidget(self.mediabrowseButton, 1, 3, 1, 1)
        self.mediaplayerSettingsLayout.addWidget(self.playerargsLabel, 2, 0, 1, 2)
        self.mediaplayerSettingsLayout.addWidget(self.playerargsTextbox, 2, 2, 1, 2)
        self.mediaplayerSettingsLayout.setSpacing(10)
        self.mediaplayerSettingsGroup.setLayout(self.mediaplayerSettingsLayout)

        maxWidth = max(
            self.usernameLabel.minimumSizeHint().width(),
            self.serverpassLabel.minimumSizeHint().width(),
            self.defaultroomLabel.minimumSizeHint().width(),
            self.executablepathLabel.minimumSizeHint().width(),
            self.mediapathLabel.minimumSizeHint().width(),
            self.playerargsLabel.minimumSizeHint().width()
        )

        self.usernameLabel.setMinimumWidth(maxWidth)
        self.serverpassLabel.setMinimumWidth(maxWidth)
        self.defaultroomLabel.setMinimumWidth(maxWidth)
        self.executablepathLabel.setMinimumWidth(maxWidth)
        self.mediapathLabel.setMinimumWidth(maxWidth)
        self.playerargsLabel.setMinimumWidth(maxWidth)

        self.showmoreCheckbox = QCheckBox(getMessage("more-title"))
        self.showmoreCheckbox.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "more")

        self.basicOptionsFrame = QtWidgets.QFrame()
        self.basicOptionsLayout = QtWidgets.QVBoxLayout()
        if error:
            error = str(error)
            self.errorLabel = QLabel(self)
            if error[:1] != constants.ERROR_MESSAGE_MARKER:
                self.errorLabel.setStyleSheet(constants.STYLE_ERRORLABEL)
            else:
                error = error[1:]
                self.errorLabel.setStyleSheet(constants.STYLE_SUCCESSLABEL)
            self.errorLabel.setText(error)
            self.errorLabel.setAlignment(Qt.AlignCenter)
            self.basicOptionsLayout.addWidget(self.errorLabel)
        self.connectionSettingsGroup.setMaximumHeight(self.connectionSettingsGroup.minimumSizeHint().height())
        self.basicOptionsLayout.setAlignment(Qt.AlignTop)
        self.basicOptionsLayout.addWidget(self.connectionSettingsGroup)
        self.basicOptionsLayout.addSpacing(5)
        self.basicOptionsLayout.addWidget(self.mediaplayerSettingsGroup)
        self.basicOptionsFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.basicOptionsFrame.setLayout(self.basicOptionsLayout)
        self.stackedLayout.addWidget(self.basicOptionsFrame)

    def addFolderTab(self):
        self.folderFrame = QtWidgets.QFrame()
        self.folderLayout = QtWidgets.QVBoxLayout()
        self.folderLayout.setAlignment(Qt.AlignTop)
        self.folderFrame.setLayout(self.folderLayout)

        ## Media path directories

        self.mediasearchSettingsGroup = QtWidgets.QGroupBox(getMessage("syncplay-mediasearchdirectories-title"))
        self.mediasearchSettingsLayout = QtWidgets.QVBoxLayout()
        self.mediasearchSettingsGroup.setLayout(self.mediasearchSettingsLayout)

        self.mediasearchTextEdit = QPlainTextEdit(utils.getListAsMultilineString(self.mediaSearchDirectories))
        self.mediasearchTextEdit.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "mediasearcdirectories-arguments")
        self.mediasearchTextEdit.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.mediasearchSettingsLayout.addWidget(self.mediasearchTextEdit)
        self.mediasearchSettingsGroup.setMaximumHeight(self.mediasearchSettingsGroup.minimumSizeHint().height())

        # Watched files

        self.watchedVideosSettingsGroup = QtWidgets.QGroupBox(getMessage("syncplay-watchedfiles-title"))
        self.watchedVideosSettingsLayout = QtWidgets.QVBoxLayout()
        self.watchedVideosSettingsGroup.setLayout(self.watchedVideosSettingsLayout)

        self.watchedHistoryEnabledCheck = QtWidgets.QCheckBox(getMessage("syncplay-watchedhistoryenabled-label"))
        self.watchedHistoryEnabledCheck.setObjectName("watchedHistoryEnabled")
        self.watchedVideosSettingsLayout.addWidget(self.watchedHistoryEnabledCheck)

        self.autoRemoveWatchedFromPlaylistCheck = QtWidgets.QCheckBox(getMessage("syncplay-autoremovefromplaylist-label"))
        self.autoRemoveWatchedFromPlaylistCheck.setObjectName("autoRemoveWatchedFromPlaylist")
        self.watchedVideosSettingsLayout.addWidget(self.autoRemoveWatchedFromPlaylistCheck)

        self.autoMoveWatchedCheck = QtWidgets.QCheckBox(getMessage("syncplay-watchedautomove-label"))
        self.autoMoveWatchedCheck.setObjectName("watchedAutoMove")
        self.watchedVideosSettingsLayout.addWidget(self.autoMoveWatchedCheck)

        self.moveWatchedVideoFolderWidget = QtWidgets.QWidget()
        self.moveWatchedVideoFolderLayout = QtWidgets.QHBoxLayout()
        self.moveWatchedVideoFolderWidget.setLayout(self.moveWatchedVideoFolderLayout)
        self.moveWatchedVideoFolderLayout.setContentsMargins(0, 0, 0, 0)

        self.watchedSubfolderLabel = QtWidgets.QLabel(getMessage("syncplay-watchedmovesubfolder-label"))

        self.watchedSubfolderEdit = QtWidgets.QLineEdit("")
        self.watchedSubfolderEdit.setObjectName("watchedSubfolder")

        self.moveWatchedVideoFolderLayout.addWidget(self.watchedSubfolderLabel)
        self.moveWatchedVideoFolderLayout.addWidget(self.watchedSubfolderEdit)

        self.watchedVideosSettingsLayout.addWidget(self.moveWatchedVideoFolderWidget)

        self.autoCreateSubfolderCheck = QtWidgets.QCheckBox(getMessage("syncplay-watchedsubfolderautocreate-label"))
        self.autoCreateSubfolderCheck.setObjectName("watchedSubfolderAutocreate")
        self.watchedVideosSettingsLayout.addWidget(self.autoCreateSubfolderCheck)

        self.watchedHistoryImportExportWidget = QtWidgets.QWidget()
        self.watchedHistoryImportExportLayout = QtWidgets.QHBoxLayout()
        self.watchedHistoryImportExportLayout.setContentsMargins(0, 0, 0, 0)
        self.watchedHistoryImportExportWidget.setLayout(self.watchedHistoryImportExportLayout)
        self.exportWatchedHistoryButton = QtWidgets.QPushButton(getMessage("syncplay-watchedhistory-export-label"))
        self.exportWatchedHistoryButton.clicked.connect(self._exportWatchedHistory)
        self.importWatchedHistoryButton = QtWidgets.QPushButton(getMessage("syncplay-watchedhistory-import-label"))
        self.importWatchedHistoryButton.clicked.connect(self._importWatchedHistory)
        self.watchedHistoryImportExportLayout.addWidget(self.exportWatchedHistoryButton)
        self.watchedHistoryImportExportLayout.addWidget(self.importWatchedHistoryButton)
        self.watchedVideosSettingsLayout.addWidget(self.watchedHistoryImportExportWidget)

        self.watchedVideosSettingsGroup.setMaximumHeight(self.watchedVideosSettingsGroup.minimumSizeHint().height())

        # Bring it all together
        self.folderLayout.addWidget(self.mediasearchSettingsGroup)
        self.folderLayout.addWidget(self.watchedVideosSettingsGroup)
        self.stackedLayout.addWidget(self.folderFrame)

    def addReadinessTab(self):
        self.readyFrame = QtWidgets.QFrame()
        self.readyLayout = QtWidgets.QVBoxLayout()
        self.readyFrame.setLayout(self.readyLayout)

        # Initial state

        self.readyInitialGroup = QtWidgets.QGroupBox(getMessage("readiness-title"))
        self.readyInitialLayout = QtWidgets.QVBoxLayout()
        self.readyInitialGroup.setLayout(self.readyInitialLayout)
        self.readyatstartCheckbox = QCheckBox(getMessage("readyatstart-label"))
        self.readyatstartCheckbox.setObjectName("readyAtStart")
        self.readyInitialLayout.addWidget(self.readyatstartCheckbox)
        self.readyLayout.addWidget(self.readyInitialGroup)

        # Automatically pausing
        self.readyPauseGroup = QtWidgets.QGroupBox(getMessage("pausing-title"))
        self.readyPauseLayout = QtWidgets.QVBoxLayout()
        self.readyPauseGroup.setLayout(self.readyPauseLayout)
        self.pauseonleaveCheckbox = QCheckBox(getMessage("pauseonleave-label"))
        self.pauseonleaveCheckbox.setObjectName("pauseOnLeave")
        self.readyPauseLayout.addWidget(self.pauseonleaveCheckbox)
        self.readyLayout.addWidget(self.readyPauseGroup)

        # Unpausing
        self.readyUnpauseGroup = QtWidgets.QGroupBox(getMessage("unpause-title"))
        self.readyUnpauseLayout = QtWidgets.QVBoxLayout()
        self.readyUnpauseGroup.setLayout(self.readyUnpauseLayout)
        self.readyUnpauseButtonGroup = QButtonGroup()
        self.unpauseIfAlreadyReadyOption = QRadioButton(getMessage("unpause-ifalreadyready-option"))
        self.readyUnpauseButtonGroup.addButton(self.unpauseIfAlreadyReadyOption)
        self.unpauseIfAlreadyReadyOption.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.unpauseIfAlreadyReadyOption.setObjectName("unpause-ifalreadyready" + constants.CONFIG_NAME_MARKER + "unpauseAction" + constants.CONFIG_VALUE_MARKER + constants.UNPAUSE_IFALREADYREADY_MODE)
        self.readyUnpauseLayout.addWidget(self.unpauseIfAlreadyReadyOption)
        self.unpauseIfOthersReadyOption = QRadioButton(getMessage("unpause-ifothersready-option"))
        self.readyUnpauseButtonGroup.addButton(self.unpauseIfOthersReadyOption)
        self.unpauseIfOthersReadyOption.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.unpauseIfOthersReadyOption.setObjectName("unpause-ifothersready" + constants.CONFIG_NAME_MARKER + "unpauseAction" + constants.CONFIG_VALUE_MARKER + constants.UNPAUSE_IFOTHERSREADY_MODE)
        self.readyUnpauseLayout.addWidget(self.unpauseIfOthersReadyOption)
        self.unpauseIfMinUsersReadyOption = QRadioButton(getMessage("unpause-ifminusersready-option"))
        self.readyUnpauseButtonGroup.addButton(self.unpauseIfMinUsersReadyOption)
        self.unpauseIfMinUsersReadyOption.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.unpauseIfMinUsersReadyOption.setObjectName("unpause-ifminusersready" + constants.CONFIG_NAME_MARKER + "unpauseAction" + constants.CONFIG_VALUE_MARKER + constants.UNPAUSE_IFMINUSERSREADY_MODE)
        self.readyUnpauseLayout.addWidget(self.unpauseIfMinUsersReadyOption)
        self.unpauseAlwaysUnpauseOption = QRadioButton(getMessage("unpause-always"))
        self.readyUnpauseButtonGroup.addButton(self.unpauseAlwaysUnpauseOption)
        self.unpauseAlwaysUnpauseOption.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.unpauseAlwaysUnpauseOption.setObjectName("unpause-always" + constants.CONFIG_NAME_MARKER + "unpauseAction" + constants.CONFIG_VALUE_MARKER + constants.UNPAUSE_ALWAYS_MODE)
        self.readyUnpauseLayout.addWidget(self.unpauseAlwaysUnpauseOption)
        self.readyLayout.addWidget(self.readyUnpauseGroup)

        self.readyLayout.setAlignment(Qt.AlignTop)
        self.stackedLayout.addWidget(self.readyFrame)

    def addMiscTab(self):
        self.miscFrame = QtWidgets.QFrame()
        self.miscLayout = QtWidgets.QVBoxLayout()
        self.miscFrame.setLayout(self.miscLayout)

        self.coreSettingsGroup = QtWidgets.QGroupBox(getMessage("core-behaviour-title"))
        self.coreSettingsLayout = QtWidgets.QGridLayout()
        self.coreSettingsGroup.setLayout(self.coreSettingsLayout)

        ### Privacy:

        self.filenameprivacyLabel = QLabel(getMessage("filename-privacy-label"), self)
        self.filenameprivacyButtonGroup = QButtonGroup()
        self.filenameprivacySendRawOption = QRadioButton(getMessage("privacy-sendraw-option"))
        self.filenameprivacySendHashedOption = QRadioButton(getMessage("privacy-sendhashed-option"))
        self.filenameprivacyDontSendOption = QRadioButton(getMessage("privacy-dontsend-option"))
        self.filenameprivacyButtonGroup.addButton(self.filenameprivacySendRawOption)
        self.filenameprivacyButtonGroup.addButton(self.filenameprivacySendHashedOption)
        self.filenameprivacyButtonGroup.addButton(self.filenameprivacyDontSendOption)

        self.filesizeprivacyLabel = QLabel(getMessage("filesize-privacy-label"), self)
        self.filesizeprivacyButtonGroup = QButtonGroup()
        self.filesizeprivacySendRawOption = QRadioButton(getMessage("privacy-sendraw-option"))
        self.filesizeprivacySendHashedOption = QRadioButton(getMessage("privacy-sendhashed-option"))
        self.filesizeprivacyDontSendOption = QRadioButton(getMessage("privacy-dontsend-option"))
        self.filesizeprivacyButtonGroup.addButton(self.filesizeprivacySendRawOption)
        self.filesizeprivacyButtonGroup.addButton(self.filesizeprivacySendHashedOption)
        self.filesizeprivacyButtonGroup.addButton(self.filesizeprivacyDontSendOption)

        self.filenameprivacyLabel.setObjectName("filename-privacy")
        self.filenameprivacySendRawOption.setObjectName("privacy-sendraw" + constants.CONFIG_NAME_MARKER + "filenamePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_SENDRAW_MODE)
        self.filenameprivacySendHashedOption.setObjectName("privacy-sendhashed" + constants.CONFIG_NAME_MARKER + "filenamePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_SENDHASHED_MODE)
        self.filenameprivacyDontSendOption.setObjectName("privacy-dontsend" + constants.CONFIG_NAME_MARKER + "filenamePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_DONTSEND_MODE)
        self.filesizeprivacyLabel.setObjectName("filesize-privacy")
        self.filesizeprivacySendRawOption.setObjectName("privacy-sendraw" + constants.CONFIG_NAME_MARKER + "filesizePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_SENDRAW_MODE)
        self.filesizeprivacySendHashedOption.setObjectName("privacy-sendhashed" + constants.CONFIG_NAME_MARKER + "filesizePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_SENDHASHED_MODE)
        self.filesizeprivacyDontSendOption.setObjectName("privacy-dontsend" + constants.CONFIG_NAME_MARKER + "filesizePrivacyMode" + constants.CONFIG_VALUE_MARKER + constants.PRIVACY_DONTSEND_MODE)

        self.coreSettingsLayout.addWidget(self.filenameprivacyLabel, 3, 0)
        self.coreSettingsLayout.addWidget(self.filenameprivacySendRawOption, 3, 1, Qt.AlignLeft)
        self.coreSettingsLayout.addWidget(self.filenameprivacySendHashedOption, 3, 2, Qt.AlignLeft)
        self.coreSettingsLayout.addWidget(self.filenameprivacyDontSendOption, 3, 3, Qt.AlignLeft)
        self.coreSettingsLayout.addWidget(self.filesizeprivacyLabel, 4, 0)
        self.coreSettingsLayout.addWidget(self.filesizeprivacySendRawOption, 4, 1, Qt.AlignLeft)
        self.coreSettingsLayout.addWidget(self.filesizeprivacySendHashedOption, 4, 2, Qt.AlignLeft)
        self.coreSettingsLayout.addWidget(self.filesizeprivacyDontSendOption, 4, 3, Qt.AlignLeft)

        self.miscLayout.addWidget(self.coreSettingsGroup)
        self.miscLayout.setAlignment(Qt.AlignTop)
        self.stackedLayout.addWidget(self.miscFrame)

    def addSyncTab(self):
        self.syncSettingsFrame = QtWidgets.QFrame()
        self.syncSettingsLayout = QtWidgets.QVBoxLayout()

        self.desyncSettingsGroup = QtWidgets.QGroupBox(getMessage("sync-otherslagging-title"))
        self.desyncOptionsFrame = QtWidgets.QFrame()
        self.desyncSettingsOptionsLayout = QtWidgets.QHBoxLayout()
        config = self.config

        self.slowdownCheckbox = QCheckBox(getMessage("slowondesync-label"))
        self.slowdownCheckbox.setObjectName("slowOnDesync")
        self.rewindCheckbox = QCheckBox(getMessage("rewindondesync-label"))
        self.rewindCheckbox.setObjectName("rewindOnDesync")
        self.fastforwardCheckbox = QCheckBox(getMessage("fastforwardondesync-label"))
        self.fastforwardCheckbox.setObjectName("fastforwardOnDesync")

        self.desyncSettingsLayout = QtWidgets.QGridLayout()
        self.desyncSettingsLayout.setSpacing(2)
        self.desyncFrame = QtWidgets.QFrame()
        self.desyncFrame.setLineWidth(0)
        self.desyncFrame.setMidLineWidth(0)

        self.desyncSettingsLayout.addWidget(self.slowdownCheckbox, 0, 0, 1, 2, Qt.AlignLeft)
        self.desyncSettingsLayout.addWidget(self.rewindCheckbox, 1, 0, 1, 2, Qt.AlignLeft)

        self.desyncSettingsLayout.setAlignment(Qt.AlignLeft)
        self.desyncSettingsGroup.setLayout(self.desyncSettingsLayout)
        self.desyncSettingsOptionsLayout.addWidget(self.desyncFrame)

        self.desyncFrame.setLayout(self.syncSettingsLayout)

        self.othersyncSettingsGroup = QtWidgets.QGroupBox(getMessage("sync-youlaggging-title"))
        self.othersyncOptionsFrame = QtWidgets.QFrame()
        self.othersyncSettingsLayout = QtWidgets.QGridLayout()

        self.dontslowwithmeCheckbox = QCheckBox(getMessage("dontslowdownwithme-label"))
        self.dontslowwithmeCheckbox.setObjectName("dontSlowDownWithMe")

        self.othersyncSettingsLayout.addWidget(self.dontslowwithmeCheckbox, 2, 0, 1, 2, Qt.AlignLeft)

        self.othersyncSettingsLayout.setAlignment(Qt.AlignLeft)
        self.othersyncSettingsLayout.addWidget(self.fastforwardCheckbox, 3, 0, 1, 2, Qt.AlignLeft)

        ## Trusted domains

        self.trusteddomainsSettingsGroup = QtWidgets.QGroupBox(getMessage("syncplay-trusteddomains-title"))
        self.trusteddomainsSettingsLayout = QtWidgets.QVBoxLayout()
        self.trusteddomainsSettingsGroup.setLayout(self.trusteddomainsSettingsLayout)

        self.trusteddomainsTextEdit = QPlainTextEdit(utils.getListAsMultilineString(self.trustedDomains))
        self.trusteddomainsTextEdit.setObjectName(constants.LOAD_SAVE_MANUALLY_MARKER + "trusteddomains-arguments")
        self.trusteddomainsTextEdit.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.trusteddomainsSettingsLayout.addWidget(self.trusteddomainsTextEdit)
        self.trusteddomainsSettingsGroup.setMaximumHeight(self.trusteddomainsSettingsGroup.minimumSizeHint().height())

        self.othersyncSettingsGroup.setLayout(self.othersyncSettingsLayout)
        self.othersyncSettingsGroup.setMaximumHeight(self.othersyncSettingsGroup.minimumSizeHint().height())
        self.syncSettingsLayout.addWidget(self.othersyncSettingsGroup)
        self.syncSettingsLayout.addWidget(self.desyncSettingsGroup)
        self.syncSettingsLayout.addWidget(self.trusteddomainsSettingsGroup)
        self.syncSettingsFrame.setLayout(self.syncSettingsLayout)
        self.desyncSettingsGroup.setMaximumHeight(self.desyncSettingsGroup.minimumSizeHint().height())
        self.syncSettingsLayout.setAlignment(Qt.AlignTop)
        self.stackedLayout.addWidget(self.syncSettingsFrame)

    def addChatTab(self):
        self.chatFrame = QtWidgets.QFrame()
        self.chatLayout = QtWidgets.QVBoxLayout()
        self.chatLayout.setAlignment(Qt.AlignTop)

        # Input
        self.chatInputGroup = QtWidgets.QGroupBox(getMessage("chat-title"))
        self.chatInputLayout = QtWidgets.QGridLayout()
        self.chatLayout.addWidget(self.chatInputGroup)
        self.chatInputGroup.setLayout(self.chatInputLayout)
        self.chatDirectInputCheckbox = QCheckBox(getMessage("chatdirectinput-label"))
        self.chatDirectInputCheckbox.setObjectName("chatDirectInput")
        self.chatDirectInputCheckbox.setStyleSheet(
            constants.STYLE_SUBCHECKBOX.format(self.posixresourcespath + "chevrons_right.png"))
        self.chatInputLayout.addWidget(self.chatDirectInputCheckbox, 0, 0, 1, 1, Qt.AlignLeft)

        self.inputFontLayout = QtWidgets.QHBoxLayout()
        self.inputFontLayout.setContentsMargins(0, 0, 0, 0)
        self.inputFontFrame = QtWidgets.QFrame()
        self.inputFontFrame.setLayout(self.inputFontLayout)
        self.inputFontFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.chatFontLabel = QLabel(getMessage("chatinputfont-label"), self)
        self.chatFontLabel.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(self.posixresourcespath + "chevrons_right.png"))
        self.chatFontLabel.setObjectName("font-label")
        self.chatInputFontButton = QtWidgets.QPushButton(getMessage("chatfont-label"))
        self.chatInputFontButton.setObjectName("set-input-font")
        self.chatInputFontButtonGroup = QtWidgets.QButtonGroup()
        self.chatInputFontButtonGroup.addButton(self.chatInputFontButton)
        self.chatInputFontButton.released.connect(lambda: self.fontDialog("chatInput"))
        self.chatInputColourButton = QtWidgets.QPushButton(getMessage("chatcolour-label"))
        self.chatInputColourButton.setObjectName("set-input-colour")
        self.chatInputColourButtonGroup = QtWidgets.QButtonGroup()
        self.chatInputColourButtonGroup.addButton(self.chatInputColourButton)
        self.chatInputColourButton.released.connect(lambda: self.colourDialog("chatInput"))
        self.inputFontLayout.addWidget(self.chatFontLabel, Qt.AlignLeft)
        self.inputFontLayout.addWidget(self.chatInputFontButton, Qt.AlignLeft)
        self.inputFontLayout.addWidget(self.chatInputColourButton, Qt.AlignLeft)
        self.chatInputLayout.addWidget(self.inputFontFrame, 1, 0, 1, 3, Qt.AlignLeft)

        self.chatInputPositionFrame = QtWidgets.QFrame()
        self.chatInputPositionLayout = QtWidgets.QHBoxLayout()
        self.chatInputPositionLayout.setContentsMargins(0, 0, 0, 0)
        self.chatInputPositionFrame.setLayout(self.chatInputPositionLayout)
        self.chatInputPositionFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.chatInputPositionLabel = QLabel(getMessage("chatinputposition-label"), self)
        self.chatInputPositionLabel.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(self.posixresourcespath + "chevrons_right.png"))
        self.chatInputPositionGroup = QButtonGroup()
        self.chatInputTopOption = QRadioButton(getMessage("chat-top-option"))
        self.chatInputMiddleOption = QRadioButton(getMessage("chat-middle-option"))
        self.chatInputBottomOption = QRadioButton(getMessage("chat-bottom-option"))
        self.chatInputPositionGroup.addButton(self.chatInputTopOption)
        self.chatInputPositionGroup.addButton(self.chatInputMiddleOption)
        self.chatInputPositionGroup.addButton(self.chatInputBottomOption)

        self.chatInputPositionLabel.setObjectName("chatinputposition")
        self.chatInputTopOption.setObjectName("chatinputposition-top" + constants.CONFIG_NAME_MARKER + "chatInputPosition" + constants.CONFIG_VALUE_MARKER + constants.INPUT_POSITION_TOP)
        self.chatInputMiddleOption.setObjectName("chatinputposition-middle" + constants.CONFIG_NAME_MARKER + "chatInputPosition" + constants.CONFIG_VALUE_MARKER + constants.INPUT_POSITION_MIDDLE)
        self.chatInputBottomOption.setObjectName("chatinputposition-bottom" + constants.CONFIG_NAME_MARKER + "chatInputPosition" + constants.CONFIG_VALUE_MARKER + constants.INPUT_POSITION_BOTTOM)

        self.chatInputPositionLayout.addWidget(self.chatInputPositionLabel)
        self.chatInputPositionLayout.addWidget(self.chatInputTopOption)
        self.chatInputPositionLayout.addWidget(self.chatInputMiddleOption)
        self.chatInputPositionLayout.addWidget(self.chatInputBottomOption)
        self.chatInputLayout.addWidget(self.chatInputPositionFrame)

        # Output
        self.chatOutputGroup = QtWidgets.QGroupBox(getMessage("chatoutputheader-label"))
        self.chatOutputLayout = QtWidgets.QGridLayout()
        self.chatLayout.addWidget(self.chatOutputGroup)
        self.chatOutputGroup.setLayout(self.chatOutputLayout)
        self.chatOutputEnabledCheckbox = QCheckBox(getMessage("chatoutputenabled-label"))
        self.chatOutputEnabledCheckbox.setObjectName("chatOutputEnabled")
        self.chatOutputLayout.addWidget(self.chatOutputEnabledCheckbox, 1, 0, 1, 1, Qt.AlignLeft)

        self.outputFontLayout = QtWidgets.QHBoxLayout()
        self.outputFontLayout.setContentsMargins(0, 0, 0, 0)
        self.outputFontFrame = QtWidgets.QFrame()
        self.outputFontFrame.setLayout(self.outputFontLayout)
        self.outputFontFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.chatOutputFontLabel = QLabel(getMessage("chatoutputfont-label"), self)
        self.chatOutputFontLabel.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(self.posixresourcespath + "chevrons_right.png"))
        self.chatOutputFontLabel.setObjectName("font-output-label")
        self.chatOutputFontButton = QtWidgets.QPushButton(getMessage("chatfont-label"))
        self.chatOutputFontButton.setObjectName("set-output-font")
        self.chatOutputFontButtonGroup = QtWidgets.QButtonGroup()
        self.chatOutputFontButtonGroup.addButton(self.chatOutputFontButton)
        self.chatOutputFontButton.released.connect(lambda: self.fontDialog("chatOutput"))
        self.chatOutputColourButton = QtWidgets.QPushButton(getMessage("chatcolour-label"))
        self.outputFontLayout.addWidget(self.chatOutputFontLabel, Qt.AlignLeft)
        self.outputFontLayout.addWidget(self.chatOutputFontButton, Qt.AlignLeft)
        self.chatOutputLayout.addWidget(self.outputFontFrame, 2, 0, 1, 3, Qt.AlignLeft)

        self.chatOutputModeLabel = QLabel(getMessage("chatoutputposition-label"), self)
        self.chatOutputModeLabel.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(self.posixresourcespath + "chevrons_right.png"))
        self.chatOutputModeGroup = QButtonGroup()
        self.chatOutputChatroomOption = QRadioButton(getMessage("chat-chatroom-option"))
        self.chatOutputScrollingOption = QRadioButton(getMessage("chat-scrolling-option"))
        self.chatOutputModeGroup.addButton(self.chatOutputChatroomOption)
        self.chatOutputModeGroup.addButton(self.chatOutputScrollingOption)

        self.chatOutputModeLabel.setObjectName("chatoutputmode")
        self.chatOutputChatroomOption.setObjectName("chatoutputmode-chatroom" + constants.CONFIG_NAME_MARKER + "chatOutputMode" + constants.CONFIG_VALUE_MARKER + constants.CHATROOM_MODE)
        self.chatOutputScrollingOption.setObjectName("chatoutputmode-scrolling" + constants.CONFIG_NAME_MARKER + "chatOutputMode" + constants.CONFIG_VALUE_MARKER + constants.SCROLLING_MODE)

        self.chatOutputModeFrame = QtWidgets.QFrame()
        self.chatOutputModeLayout = QtWidgets.QHBoxLayout()
        self.chatOutputModeLayout.setContentsMargins(0, 0, 0, 0)
        self.chatOutputModeFrame.setLayout(self.chatOutputModeLayout)
        self.chatOutputModeFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.chatOutputModeLayout.addWidget(self.chatOutputModeLabel)
        self.chatOutputModeLayout.addWidget(self.chatOutputChatroomOption)
        self.chatOutputModeLayout.addWidget(self.chatOutputScrollingOption)
        self.chatOutputLayout.addWidget(self.chatOutputModeFrame)

        self.subitems['chatOutputEnabled'] = [self.chatOutputModeLabel.objectName(), self.chatOutputChatroomOption.objectName(),
                                              self.chatOutputScrollingOption.objectName(), self.chatOutputFontButton.objectName(),
                                              self.chatOutputFontLabel.objectName()]
        # chatFrame
        self.chatFrame.setLayout(self.chatLayout)
        self.stackedLayout.addWidget(self.chatFrame)

    def fontDialog(self, configName):
            font = QtGui.QFont()
            font.setFamily(self.config[configName + "FontFamily"])
            font.setPointSize(self.config[configName + "RelativeFontSize"])
            if IsPySide6:
                font.setLegacyWeight(int(self.config[configName + "FontWeight"]))
            else:
                font.setWeight(self.config[configName + "FontWeight"])
            font.setUnderline(self.config[configName + "FontUnderline"])
            ok, value = QtWidgets.QFontDialog.getFont(font)
            if ok:
                self.config[configName + "FontFamily"] = value.family()
                self.config[configName + "RelativeFontSize"] = value.pointSize()
                if IsPySide6:
                    self.config[configName + "FontWeight"] = value.legacyWeight()
                else:
                    self.config[configName + "FontWeight"] = value.weight()
                self.config[configName + "FontUnderline"] = value.underline()

    def colourDialog(self, configName):
            oldColour = QtGui.QColor()
            oldColour.setNamedColor(self.config[configName + "FontColor"])
            colour = QtWidgets.QColorDialog.getColor(oldColour, self)
            if colour.isValid():
                self.config[configName + "FontColor"] = colour.name()

    def addMessageTab(self):
        self.messageFrame = QtWidgets.QFrame()
        self.messageLayout = QtWidgets.QVBoxLayout()
        self.messageLayout.setAlignment(Qt.AlignTop)

        # OSD
        self.osdSettingsGroup = QtWidgets.QGroupBox(getMessage("messages-osd-title"))
        self.osdSettingsLayout = QtWidgets.QVBoxLayout()
        self.osdSettingsFrame = QtWidgets.QFrame()

        self.showOSDCheckbox = QCheckBox(getMessage("showosd-label"))
        self.showOSDCheckbox.setObjectName("showOSD")
        self.osdSettingsLayout.addWidget(self.showOSDCheckbox)

        self.showSameRoomOSDCheckbox = QCheckBox(getMessage("showsameroomosd-label"))
        self.showSameRoomOSDCheckbox.setObjectName("showSameRoomOSD")
        self.showSameRoomOSDCheckbox.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.osdSettingsLayout.addWidget(self.showSameRoomOSDCheckbox)

        self.showNonControllerOSDCheckbox = QCheckBox(getMessage("shownoncontrollerosd-label"))
        self.showNonControllerOSDCheckbox.setObjectName("showNonControllerOSD")
        self.showNonControllerOSDCheckbox.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.osdSettingsLayout.addWidget(self.showNonControllerOSDCheckbox)

        self.showDifferentRoomOSDCheckbox = QCheckBox(getMessage("showdifferentroomosd-label"))
        self.showDifferentRoomOSDCheckbox.setObjectName("showDifferentRoomOSD")
        self.showDifferentRoomOSDCheckbox.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.osdSettingsLayout.addWidget(self.showDifferentRoomOSDCheckbox)

        self.slowdownOSDCheckbox = QCheckBox(getMessage("showslowdownosd-label"))
        self.slowdownOSDCheckbox.setObjectName("showSlowdownOSD")
        self.slowdownOSDCheckbox.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.osdSettingsLayout.addWidget(self.slowdownOSDCheckbox)

        self.showOSDWarningsCheckbox = QCheckBox(getMessage("showosdwarnings-label"))
        self.showOSDWarningsCheckbox.setObjectName("showOSDWarnings")
        self.showOSDWarningsCheckbox.setStyleSheet(constants.STYLE_SUBCHECKBOX.format(posixresourcespath + "chevrons_right.png"))
        self.osdSettingsLayout.addWidget(self.showOSDWarningsCheckbox)

        self.subitems['showOSD'] = ["showSameRoomOSD", "showDifferentRoomOSD", "showSlowdownOSD", "showOSDWarnings", "showNonControllerOSD"]

        self.osdSettingsGroup.setLayout(self.osdSettingsLayout)
        self.osdSettingsGroup.setMaximumHeight(self.osdSettingsGroup.minimumSizeHint().height())
        self.osdSettingsLayout.setAlignment(Qt.AlignTop)
        self.messageLayout.addWidget(self.osdSettingsGroup)

        # Other display

        self.displaySettingsGroup = QtWidgets.QGroupBox(getMessage("messages-other-title"))
        self.displaySettingsLayout = QtWidgets.QVBoxLayout()
        self.displaySettingsFrame = QtWidgets.QFrame()

        self.showDurationNotificationCheckbox = QCheckBox(getMessage("showdurationnotification-label"))
        self.showDurationNotificationCheckbox.setObjectName("showDurationNotification")
        self.displaySettingsLayout.addWidget(self.showDurationNotificationCheckbox)

        self.showPlaylistSkipWarningsCheckbox = QCheckBox(getMessage("showplaylistskipwarnings-label"))
        self.showPlaylistSkipWarningsCheckbox.setObjectName("showPlaylistSkipWarnings")
        self.displaySettingsLayout.addWidget(self.showPlaylistSkipWarningsCheckbox)

        self.showPlaylistOrderWarningsCheckbox = QCheckBox(getMessage("showplaylistorderwarnings-label"))
        self.showPlaylistOrderWarningsCheckbox.setObjectName("showPlaylistOrderWarnings")
        self.displaySettingsLayout.addWidget(self.showPlaylistOrderWarningsCheckbox)

        self.languageFrame = QtWidgets.QFrame()
        self.languageLayout = QtWidgets.QHBoxLayout()
        self.languageLayout.setContentsMargins(0, 0, 0, 0)
        self.languageFrame.setLayout(self.languageLayout)
        self.languageFrame.setSizePolicy(QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Minimum)
        self.languageLabel = QLabel(getMessage("language-label"), self)
        self.languageCombobox = QtWidgets.QComboBox(self)
        self.languageCombobox.addItem(getMessage("automatic-language").format(getMessage("LANGUAGE", getInitialLanguage())))

        self.languages = getLanguages()
        for lang in self.languages:
            self.languageCombobox.addItem(self.languages[lang], lang)
            if lang == self.config['language']:
                self.languageCombobox.setCurrentIndex(self.languageCombobox.count()-1)
        self.languageCombobox.currentIndexChanged.connect(self.languageChanged)
        self.languageLayout.addWidget(self.languageLabel, 1, Qt.AlignLeft)
        self.languageLayout.addWidget(self.languageCombobox, 1, Qt.AlignLeft)
        self.displaySettingsLayout.addWidget(self.languageFrame)

        self.languageLabel.setObjectName("language")
        self.languageCombobox.setObjectName("language")
        self.languageFrame.setMaximumWidth(self.languageFrame.minimumSizeHint().width())

        self.displaySettingsGroup.setLayout(self.displaySettingsLayout)
        self.displaySettingsGroup.setMaximumHeight(self.displaySettingsGroup.minimumSizeHint().height())
        self.messageLayout.addWidget(self.displaySettingsGroup)

        # messageFrame
        self.messageFrame.setLayout(self.messageLayout)
        self.stackedLayout.addWidget(self.messageFrame)

    def addBottomLayout(self):
        config = self.config

        self.bottomButtonFrame = QtWidgets.QFrame()
        self.bottomButtonLayout = QtWidgets.QHBoxLayout()
        self.resetButton = QtWidgets.QPushButton(QtGui.QIcon(resourcespath + 'cog_delete.png'), getMessage("reset-label"))
        self.resetButton.setMaximumSize(self.resetButton.sizeHint())
        self.resetButton.setObjectName("reset")
        self.resetButton.released.connect(self.resetSettings)

        self.runButton = QtWidgets.QPushButton(QtGui.QIcon(resourcespath + 'accept.png'), getMessage("run-label"))
        self.runButton.setDefault(True)
        self.runButton.setAutoDefault(True)
        self.runButton.clicked.connect(self._saveDataAndLeave)
        self.bottomButtonLayout.addWidget(self.resetButton)
        self.bottomButtonLayout.addWidget(self.runButton)
        self.bottomButtonFrame.setLayout(self.bottomButtonLayout)
        if isMacOS():
            self.bottomButtonLayout.setContentsMargins(15, 0, 15, 0)
        else:
            self.bottomButtonLayout.setContentsMargins(5, 0, 5, 0)
        self.mainLayout.addWidget(self.bottomButtonFrame, 1, 0, 1, 2)

        self.bottomCheckboxFrame = QtWidgets.QFrame()
        if isMacOS():
            self.bottomCheckboxFrame.setContentsMargins(3, 0, 6, 0)
        else:
            self.bottomCheckboxFrame.setContentsMargins(0, 0, 0, 0)
        self.bottomCheckboxLayout = QtWidgets.QGridLayout()

        self.bottomCheckboxLayout.addWidget(self.showmoreCheckbox)
        self.bottomCheckboxFrame.setLayout(self.bottomCheckboxLayout)

        self.mainLayout.addWidget(self.bottomCheckboxFrame, 2, 0, 1, 2)

    def tabList(self):
        self.tabListLayout = QtWidgets.QHBoxLayout()
        self.tabListFrame = QtWidgets.QFrame()
        self.tabListWidget = QtWidgets.QListWidget()
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "house.png"), getMessage("basics-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "folder_film.png"), getMessage("files-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "control_pause_blue.png"), getMessage("readiness-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "film_link.png"), getMessage("sync-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "user_comment.png"), getMessage("chat-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "error.png"), getMessage("messages-label")))
        self.tabListWidget.addItem(QtWidgets.QListWidgetItem(QtGui.QIcon(resourcespath + "cog.png"), getMessage("misc-label")))
        self.tabListLayout.addWidget(self.tabListWidget)
        self.tabListFrame.setLayout(self.tabListLayout)
        self.tabListFrame.setFixedWidth(self.tabListFrame.minimumSizeHint().width() + constants.TAB_PADDING)
        self.tabListWidget.setStyleSheet(constants.STYLE_TABLIST)

        self.tabListWidget.currentItemChanged.connect(self.tabChange)
        self.tabListWidget.itemClicked.connect(self.tabChange)
        self.tabListWidget.itemPressed.connect(self.tabChange)
        self.mainLayout.addWidget(self.tabListFrame, 0, 0, 1, 1)

    def ensureTabListIsVisible(self):
        self.stackedFrame.setFixedWidth(self.stackedFrame.width())
        while self.tabListWidget.horizontalScrollBar().isVisible() and self.tabListFrame.width() < constants.MAXIMUM_TAB_WIDTH:
            self.tabListFrame.setFixedWidth(self.tabListFrame.width()+1)

    def tabChange(self):
        self.setFocus()
        self.stackedLayout.setCurrentIndex(self.tabListWidget.currentRow())

    def resetSettings(self):
        self.clearGUIData(leaveMore=True)
        self.config['resetConfig'] = True
        self.pressedclosebutton = False
        self.close()
        self.closed.emit()

    def showEvent(self, *args, **kwargs):
        self.ensureTabListIsVisible()
        self.setFixedWidth(self.minimumSizeHint().width())

    def clearGUIData(self, leaveMore=False):
        if leaveMore:
            settings = QSettings(constants.QSETTINGS_ORGANIZATION, "Configuration")
            settings.clear()
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "PlayerList")
        settings.clear()
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MediaBrowseDialog")
        settings.clear()
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MainWindow")
        settings.clear()
        settings = QSettings(constants.QSETTINGS_ORGANIZATION, "Interface")
        settings.beginGroup("Update")
        settings.setValue("lastChecked", None)
        settings.setValue("lastCheckedQt", None)
        settings.endGroup()
        settings.beginGroup("PublicServerList")
        settings.setValue("publicServers", None)
        settings.endGroup()
        if not leaveMore:
            settings = QSettings(constants.QSETTINGS_ORGANIZATION, "MoreSettings")
            settings.clear()
        self.datacleared = True

    def createMenubar(self):
        self.menuBar = QtWidgets.QMenuBar()

        # Edit menu
        self.editMenu = QtWidgets.QMenu(getMessage("edit-menu-label"), self)

        self.cutAction = self.editMenu.addAction(getMessage("cut-menu-label"))
        self.cutAction.setShortcuts(QtGui.QKeySequence.Cut)

        self.copyAction = self.editMenu.addAction(getMessage("copy-menu-label"))
        self.copyAction.setShortcuts(QtGui.QKeySequence.Copy)

        self.pasteAction = self.editMenu.addAction(getMessage("paste-menu-label"))
        self.pasteAction.setShortcuts(QtGui.QKeySequence.Paste)

        self.selectAction = self.editMenu.addAction(getMessage("selectall-menu-label"))
        self.selectAction.setShortcuts(QtGui.QKeySequence.SelectAll)

        self.editMenu.addSeparator()

        self.menuBar.addMenu(self.editMenu)

        self.mainLayout.setMenuBar(self.menuBar)

    def __init__(self, config, error, defaultConfig):
        self.config = config
        self.defaultConfig = defaultConfig
        self.datacleared = False
        self.config['resetConfig'] = False
        self.subitems = {}

        if self.config['clearGUIData'] == True:
            self.config['clearGUIData'] = False
            self.clearGUIData()

        self.QtWidgets = QtWidgets
        self.error = error
        if isWindows():
            resourcespath = utils.findWorkingDir() + "\\resources\\"
        else:
            resourcespath = utils.findWorkingDir() + "/resources/"
        self.posixresourcespath = utils.findWorkingDir().replace("\\", "/") + "/resources/"
        self.resourcespath = resourcespath

        super(ConfigDialog, self).__init__()

        self.setWindowTitle(getMessage("config-window-title"))
        self.setWindowFlags(self.windowFlags() & Qt.WindowCloseButtonHint & ~Qt.WindowContextHelpButtonHint)
        self.setWindowIcon(QtGui.QIcon(resourcespath + "syncplay.png"))

        self.stackedLayout = QtWidgets.QStackedLayout()
        self.stackedFrame = QtWidgets.QFrame()
        self.stackedFrame.setLayout(self.stackedLayout)

        self.mainLayout = QtWidgets.QGridLayout()
        self.mainLayout.setSpacing(0)
        self.mainLayout.setContentsMargins(0, 0, 0, 0)

        self.addBasicTab()
        self.addFolderTab()
        self.addReadinessTab()
        self.addSyncTab()
        self.addChatTab()
        self.addMessageTab()
        self.addMiscTab()
        self.tabList()

        if isMacOS():
            self.createMenubar()
            self.config['menuBar'] = dict()
            self.config['menuBar']['bar'] = self.menuBar
            self.config['menuBar']['editMenu'] = self.editMenu
        else:
            self.config['menuBar'] = None

        self.mainLayout.addWidget(self.stackedFrame, 0, 1)
        self.addBottomLayout()

        if self.getMoreState() == False:
            self.tabListFrame.hide()
            self.resetButton.hide()
            self.playerargsTextbox.hide()
            self.playerargsLabel.hide()
            if self.mediapathTextbox.text() == "":
                self.mediapathTextbox.hide()
                self.mediapathLabel.hide()
                self.mediabrowseButton.hide()
            else:
                self.mediapathTextbox.show()
                self.mediapathLabel.show()
                self.mediabrowseButton.show()
            if isMacOS():
                newHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+50
            else:
                newHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+13
            if self.error:
                newHeight += self.errorLabel.height() + 3
            self.stackedFrame.setFixedHeight(newHeight)
        else:
            self.showmoreCheckbox.setChecked(True)
            self.tabListWidget.setCurrentRow(0)
            self.stackedFrame.setFixedHeight(self.stackedFrame.minimumSizeHint().height())


        self.showmoreCheckbox.toggled.connect(self.moreToggled)

        self.setLayout(self.mainLayout)
        self.runButton.setFocus()
        if isMacOS():
            initialHeight = self.connectionSettingsGroup.minimumSizeHint().height()+self.mediaplayerSettingsGroup.minimumSizeHint().height()+self.bottomButtonFrame.minimumSizeHint().height()+50
            if self.error:
                initialHeight += 40
            self.setFixedWidth(self.sizeHint().width())
            self.setFixedHeight(initialHeight)
        else:
            self.setFixedSize(self.sizeHint())
        self.setAcceptDrops(True)

        if constants.SHOW_TOOLTIPS:
            self.processWidget(self, lambda w: self.loadTooltips(w))
        self.processWidget(self, lambda w: self.loadValues(w))
        self.processWidget(self, lambda w: self.connectChildren(w))
