
import os
import subprocess
import sys

from syncplay import ui
from syncplay.messages import getMessage
from syncplay.ui.ConfigurationGetter import ConfigurationGetter


class SyncplayClientManager(object):
    def run(self):
        config = ConfigurationGetter().getConfiguration()
        from syncplay.client import SyncplayClient  # Imported later, so the proper reactor is installed
        menuBar = config['menuBar'] if 'menuBar' in config else None
        interface = ui.getUi(graphical=not config["noGui"], passedBar=menuBar)
        syncplayClient = SyncplayClient(config["playerClass"], interface, config)
        if syncplayClient:
            interface.addClient(syncplayClient)
            syncplayClient.start(config['host'], config['port'])
            if getattr(interface, "returningToSetup", False):
                appimage = os.environ.get("APPIMAGE")
                if appimage:
                    command = [appimage]
                elif getattr(sys, "frozen", False):
                    command = [sys.executable]
                elif os.path.basename(sys.argv[0]) == "ep_client.py":
                    command = [sys.executable, "-m", "syncplay.ep_client"]
                else:
                    command = [sys.executable, os.path.abspath(sys.argv[0])]
                subprocess.Popen(command + sys.argv[1:], env=dict(
                    os.environ, SYNCPLAY_RETURN_TO_SETUP="1", PYINSTALLER_RESET_ENVIRONMENT="1"))
        else:
            interface.showErrorMessage(getMessage("unable-to-start-client-error"), True)
