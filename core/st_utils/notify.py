"""Windows desktop notifications, sent by the server when a task ends.

The server runs on this machine, so the toast shows even when the browser
tab is in the background, minimized or closed.
"""

from __future__ import annotations

import os
import subprocess
import sys

# Text goes in through environment variables, so it never becomes script code.
_TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$title = [System.Security.SecurityElement]::Escape($env:VL_TOAST_TITLE)
$body = [System.Security.SecurityElement]::Escape($env:VL_TOAST_BODY)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$title</text><text>$body</text></binding></visual><audio src='ms-winsoundevent:Notification.Default'/></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def _enabled() -> bool:
    from core.utils.config_utils import load_key

    try:
        return bool(load_key("desktop_notify"))
    except KeyError:  # an older config.yaml without the setting
        return True


def desktop_notify(title: str, body: str) -> None:
    """Show a Windows toast. Never raises: a missed toast must not fail a task."""
    if sys.platform != "win32" or not _enabled():
        return
    env = {**os.environ, "VL_TOAST_TITLE": title, "VL_TOAST_BODY": body[:300]}
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as e:
        print(f"Desktop notification failed: {e}")
