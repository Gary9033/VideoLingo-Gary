"""Run a heavy pipeline step in its own Python process.

Demucs, WhisperX and the missed-speech scan load large models. Run inside the
Streamlit server, their memory is never fully returned and grows run after run
(the server reached 69 GB committed). In a child process everything is freed
when it exits, and a stop request can end the step at once instead of waiting
for it to finish.

    steps = [("Transcribe", isolated(_2_asr.transcribe))]

Child side: python -m core.st_utils.isolated_step module:function result.json
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Callable

POLL_SECONDS = 0.5


class StepStopped(Exception):
    """The user stopped the task while this step was running."""


class IsolatedStep:
    def __init__(self, func: Callable[[], object]):
        self.target = f"{func.__module__}:{func.__name__}"
        self.__name__ = func.__name__

    def __call__(self, stop_event: threading.Event | None = None) -> None:
        with tempfile.TemporaryDirectory(prefix="videolingo-step-") as folder:
            result_path = Path(folder) / "result.json"
            process = subprocess.Popen(
                [sys.executable, "-m", __name__, self.target, str(result_path)],
                cwd=os.getcwd(),
                # Emoji in progress logs must not crash a cp950 console/pipe.
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
            while True:
                try:
                    code = process.wait(timeout=POLL_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    if stop_event is not None and stop_event.is_set():
                        _kill_tree(process)
                        raise StepStopped(self.target)
            if code != 0:
                message = f"{self.target} exited with code {code}"
                if result_path.exists():
                    message = json.loads(result_path.read_text(encoding="utf-8"))["error"]
                raise RuntimeError(message)


def isolated(func: Callable[[], object]) -> IsolatedStep:
    return IsolatedStep(func)


def _kill_tree(process: subprocess.Popen) -> None:
    """End the step and anything it started (ffmpeg and the like)."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            capture_output=True,
        )
    else:
        process.kill()
    process.wait()


def _child_main(target: str, result_path: str) -> int:
    module_name, func_name = target.split(":")
    try:
        getattr(importlib.import_module(module_name), func_name)()
    except SystemExit as error:
        if error.code in (0, None):
            return 0
        Path(result_path).write_text(
            json.dumps({"error": f"{target} exited with code {error.code}"}),
            encoding="utf-8",
        )
        return 1
    except BaseException as error:
        traceback.print_exc()
        Path(result_path).write_text(
            json.dumps({"error": str(error) or type(error).__name__}),
            encoding="utf-8",
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_child_main(sys.argv[1], sys.argv[2]))
