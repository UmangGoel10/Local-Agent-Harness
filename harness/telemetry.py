"""Background sampling of system memory while a task runs.

On Apple Silicon the model's weights and KV cache live in wired unified memory,
so peak `wired` and any swap growth are the honest signals of whether a
model + context setting actually fits next to VS Code and macOS.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time


def parse_vm_stat(text: str) -> dict:
    page = int(re.search(r"page size of (\d+) bytes", text).group(1))

    def pages(label):
        m = re.search(rf"^{label}:\s+(\d+)\.", text, re.M)
        return int(m.group(1)) if m else 0

    gb = lambda n: n * page / 1e9
    return {
        "free_gb": gb(pages("Pages free")),
        "active_gb": gb(pages("Pages active")),
        "inactive_gb": gb(pages("Pages inactive")),
        "wired_gb": gb(pages("Pages wired down")),
        "compressed_gb": gb(pages("Pages occupied by compressor")),
    }


def parse_swap(text: str) -> float:
    m = re.search(r"used = ([\d.]+)([MG])", text)
    if not m:
        return 0.0
    value = float(m.group(1))
    return value / 1000 if m.group(2) == "M" else value


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def sample() -> dict:
    s = parse_vm_stat(_run(["vm_stat"]) or "page size of 4096 bytes")
    s["swap_used_gb"] = parse_swap(_run(["sysctl", "-n", "vm.swapusage"]))
    s["t"] = time.time()
    return s


class SystemSampler:
    """Context manager that samples memory on a daemon thread every `interval` seconds."""

    def __init__(self, interval: float = 1.0):
        self.interval = interval
        self.samples: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            self.samples.append(sample())
            self._stop.wait(self.interval)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=10)
        self.samples.append(sample())

    def summary(self) -> dict:
        if not self.samples:
            return {"samples": 0}
        pick = lambda k: [s[k] for s in self.samples]
        r = lambda x: round(x, 2)
        return {
            "samples": len(self.samples),
            "peak_wired_gb": r(max(pick("wired_gb"))),
            "peak_compressed_gb": r(max(pick("compressed_gb"))),
            "min_free_gb": r(min(pick("free_gb"))),
            "peak_swap_used_gb": r(max(pick("swap_used_gb"))),
            "swap_growth_gb": r(max(pick("swap_used_gb")) - self.samples[0]["swap_used_gb"]),
        }
