"""Notifications sent by the server when a download or task ends.

- Windows toast: the server runs on this machine, so it shows even when the
  browser tab is in the background, minimized or closed.
- ntfy push (https://ntfy.sh): reaches a phone or another computer, e.g. one
  that opens the page over Tailscale. Anyone who knows the topic can read it,
  so the topic should be hard to guess.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import threading

import requests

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

NTFY_TIMEOUT_SECONDS = 10


def _setting(key: str, default):
    from core.utils.config_utils import load_key

    try:
        return load_key(key)
    except KeyError:  # an older config.yaml without the setting
        return default


def new_ntfy_topic() -> str:
    """A topic name nobody can guess."""
    return f"videolingo-{secrets.token_hex(8)}"


def notify(title: str, body: str) -> None:
    """Send to every enabled channel. Never raises: a missed notification
    must not fail a task."""
    body = body[:300]
    if _setting("desktop_notify", True):
        _windows_toast(title, body)
    topic = str(_setting("ntfy_topic", "") or "").strip()
    if topic:
        # A slow network must not hold up the task that just ended.
        threading.Thread(
            target=_ntfy_push_logged, args=(topic, title, body), daemon=True
        ).start()


def _windows_toast(title: str, body: str) -> None:
    if sys.platform != "win32":
        return
    env = {**os.environ, "VL_TOAST_TITLE": title, "VL_TOAST_BODY": body}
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


def ntfy_push(topic: str, title: str, body: str) -> None:
    """Publish to ntfy. Raises on failure, so a test button can show why."""
    server = str(_setting("ntfy_server", "https://ntfy.sh") or "https://ntfy.sh")
    # JSON publishing keeps non-ASCII titles intact (HTTP headers would not).
    response = requests.post(
        server.rstrip("/"),
        json={
            "topic": topic,
            "title": title,
            "message": body,
            "priority": 4 if title.startswith("❌") else 3,
        },
        timeout=NTFY_TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def _ntfy_push_logged(topic: str, title: str, body: str) -> None:
    try:
        ntfy_push(topic, title, body)
    except Exception as e:
        print(f"ntfy notification failed: {e}")
