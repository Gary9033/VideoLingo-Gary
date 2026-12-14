"""
Background task runner for Streamlit with pause/resume/stop control.

Usage:
    runner = TaskRunner.get()
    runner.start(steps)  # list of (label, callable) tuples
    runner.pause() / runner.resume() / runner.stop()
    runner.state  # idle | running | paused | stopping | stopped | completed | error
"""

from __future__ import annotations

import threading
import traceback
from dataclasses import dataclass, field
from typing import Callable

from core.st_utils.isolated_step import IsolatedStep, StepStopped
from core.st_utils.notify import desktop_notify


# All browser sessions on this server share the same output directory.
_runners: dict[str, TaskRunner] = {}
_runners_lock = threading.Lock()

# Names used in the desktop notification.
_TASK_NAMES = {"_text_runner": "字幕", "_audio_runner": "配音"}


def active_task_label() -> str | None:
    """Label of a step running in any session on this server, or None."""
    with _runners_lock:
        runners = list(_runners.values())
    for runner in runners:
        if runner.is_active:
            return runner.current_label or "處理中"
    return None


class StopTask(Exception):
    """Raised when the task is stopped by user."""

    pass


@dataclass
class TaskRunner:
    """Manages a background thread that executes a sequence of steps with pause/stop control."""

    # Public read-only state
    state: str = "idle"
    current_step: int = -1  # 0-indexed, -1 = not started
    total_steps: int = 0
    current_label: str = ""
    error_msg: str = ""
    name: str = ""
    done_message: tuple[str, str] | None = None  # (title, body) for the toast

    # Internal
    _pause_event: threading.Event = field(default_factory=threading.Event)
    _stop_event: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None
    _steps: list = field(default_factory=list)

    def __post_init__(self):
        self._pause_event.set()  # not paused initially

    @staticmethod
    def get(key: str = "_task_runner") -> "TaskRunner":
        """Return the server's runner for a given task panel."""
        with _runners_lock:
            if key not in _runners:
                _runners[key] = TaskRunner(name=_TASK_NAMES.get(key, "VideoLingo"))
            return _runners[key]

    # ------ Control API ------

    def start(
        self,
        steps: list[tuple[str, Callable]],
        done_message: tuple[str, str] | None = None,
    ):
        """Start executing steps in a background thread.

        Args:
            steps: list of (label, callable) — each callable takes no args.
            done_message: (title, body) of the notification when all steps finish.
        """
        with self._lock:
            if self.state != "idle":
                return
            self._steps = steps
            self.done_message = done_message
            self.total_steps = len(steps)
            self._pause_event.set()
            self._stop_event.clear()
            self.state = "running"
            self._thread = threading.Thread(target=self._run, daemon=True)
            try:
                self._thread.start()
            except RuntimeError:
                self.state = "idle"
                raise

    def pause(self):
        with self._lock:
            if self.state == "running":
                self._pause_event.clear()
                self.state = "paused"

    def resume(self):
        with self._lock:
            if self.state == "paused":
                self.state = "running"
                self._pause_event.set()

    def stop(self):
        """Request stop. The task will halt before the next step."""
        with self._lock:
            if self.state in ("running", "paused"):
                self.state = "stopping"
                self._stop_event.set()
                self._pause_event.set()

    def reset(self):
        """Reset to idle state (only when not running)."""
        with self._lock:
            if self.is_done:
                self.current_step = -1
                self.total_steps = 0
                self.current_label = ""
                self.error_msg = ""
                self._steps = []
                self.state = "idle"

    @property
    def step_labels(self) -> list[str]:
        return [label for label, _ in self._steps]

    @property
    def is_active(self) -> bool:
        return self.state in ("running", "paused", "stopping")

    @property
    def is_done(self) -> bool:
        return self.state in ("completed", "stopped", "error")

    @property
    def progress(self) -> float:
        """0.0 to 1.0"""
        total_steps = self.total_steps
        if total_steps == 0:
            return 0.0
        return min((self.current_step + 1) / total_steps, 1.0)

    # ------ Internal ------

    def _run(self):
        """Execute steps sequentially in background thread."""
        try:
            for i, (label, func) in enumerate(self._steps):
                self._pause_event.wait()
                with self._lock:
                    if self._stop_event.is_set():
                        self.state = "stopped"
                        return
                    self.current_step = i
                    self.current_label = label
                if isinstance(func, IsolatedStep):
                    # Runs in a child process, so a stop can end it right away.
                    func(self._stop_event)
                else:
                    func()

            with self._lock:
                self.state = "stopped" if self._stop_event.is_set() else "completed"
        except StepStopped:
            with self._lock:
                self.state = "stopped"
        except Exception as e:
            traceback.print_exc()
            with self._lock:
                self.error_msg = str(e)
                self.state = "error"
        finally:
            self._notify_end()

    def _notify_end(self):
        step = f"（{self.current_step + 1}/{self.total_steps}）{self.current_label}"
        if self.state == "completed":
            title, body = self.done_message or (
                f"{self.name}任務完成",
                f"共 {self.total_steps} 個步驟都已完成。",
            )
            desktop_notify(f"✅ {title}", body)
        elif self.state == "error":
            desktop_notify(f"❌ {self.name}任務出錯", f"{step}\n{self.error_msg}")
        elif self.state == "stopped":
            desktop_notify(f"⏹️ {self.name}任務已停止", step)
