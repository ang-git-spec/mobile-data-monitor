"""Real-process resource budget verification (T128, FR-067, FR-068, SC-011).

Launches the actual GTK process in the app's test-only demo mode and measures it
through ``/proc/<pid>/status`` and ``/proc/<pid>/stat``. A fake-sampler measurement
would not be accepted evidence, so this test drives the real process: 70 seconds of
synthetic monitoring followed by idle time, with no hotspot, root, or
NetworkManager involved. The child uses the Cairo renderer (no GPU under Xvfb) so
RSS reflects the application rather than software-GL driver allocations.

Because a shared CI runner can add scheduling noise to a 1 Hz GTK process, an
over-budget measurement is retried once with the same strict thresholds. A
sustained regression fails both attempts.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC = PROJECT_ROOT / "src"
CLK_TCK = os.sysconf("SC_CLK_TCK")
DEMO_SECONDS = 70
SAMPLE_SECONDS = 90.0
MONITORING_WINDOW = (5.0, 68.0)
IDLE_WINDOW = (75.0, 88.0)
MAX_RSS_MB = 200.0
MAX_MONITORING_CPU = 2.0
MAX_IDLE_CPU = 1.0
MAX_ATTEMPTS = 2


def _read_rss_mb(pid: int) -> float:
    status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024.0
    raise AssertionError(f"VmRSS missing for pid {pid}")


def _read_cpu_seconds(pid: int) -> float:
    stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    fields = stat.rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / CLK_TCK


def _find_app_pid(timeout: float = 20.0) -> int:
    """Return the spawned python process running ``-m mobile_data_monitor``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                parts = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if not parts or b"python" not in parts[0].lower():
                continue
            if any(part == b"mobile_data_monitor" for part in parts[1:]):
                return int(entry.name)
        time.sleep(0.2)
    raise AssertionError("the GTK application process did not appear")


def _sample(pid: int, deadline: float) -> list[tuple[float, float, float]]:
    started = time.monotonic()
    samples: list[tuple[float, float, float]] = []
    while time.monotonic() - started < deadline:
        if not Path(f"/proc/{pid}").exists():
            break
        elapsed = time.monotonic() - started
        samples.append((elapsed, _read_cpu_seconds(pid), _read_rss_mb(pid)))
        time.sleep(0.5)
    return samples


def _cpu_percent(samples, window: tuple[float, float]) -> float:
    start, end = window
    first = min(samples, key=lambda item: abs(item[0] - start))
    last = min(samples, key=lambda item: abs(item[0] - end))
    elapsed = last[0] - first[0]
    if elapsed <= 0:
        raise AssertionError("no usable samples for the measurement window")
    return (last[1] - first[1]) / elapsed * 100.0


def _measure_once(workdir: Path) -> dict[str, float]:
    workdir.mkdir(parents=True, exist_ok=True)
    log_path = workdir / "app.log"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    env["XDG_DATA_HOME"] = str(workdir / "xdg-data")
    # Under Xvfb the software GL/Vulkan stack can add hundreds of MB of driver
    # allocations that are not the application's memory. Cairo is a supported GTK
    # renderer, so the 200 MB budget stays strict but measures the app itself.
    env.setdefault("GSK_RENDERER", "cairo")
    env.setdefault("GTK_A11Y", "none")
    app_command = [
        sys.executable,
        "-m",
        "mobile_data_monitor",
        "--demo-mode",
        "--demo-seconds",
        str(DEMO_SECONDS),
    ]
    xvfb_run = shutil.which("xvfb-run")
    if xvfb_run is not None:
        command = [xvfb_run, "-a", *app_command]
    elif env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        # The harness is still the real GTK process; only the display source differs.
        command = app_command
    else:
        pytest.fail(
            "No display and no xvfb-run: the real-process resource harness cannot run. "
            "Install xvfb or provide DISPLAY/WAYLAND_DISPLAY."
        )

    with open(log_path, "w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            app_pid = _find_app_pid()
            samples = _sample(app_pid, SAMPLE_SECONDS)
            output = log_path.read_text(encoding="utf-8", errors="replace")
            assert Path(f"/proc/{app_pid}").exists(), (
                "the application exited before the measurement finished:\n" + output
            )
            assert samples[-1][0] >= IDLE_WINDOW[1] - 2.0, (
                "the application produced too few samples:\n" + output
            )

            max_rss = max(rss for _elapsed, _cpu, rss in samples)
            monitoring_cpu = _cpu_percent(samples, MONITORING_WINDOW)
            idle_cpu = _cpu_percent(samples, IDLE_WINDOW)
            breakdown = " ".join(
                f"{start}-{min(start + 10, 68)}s="
                f"{_cpu_percent(samples, (start, min(start + 10, 68))):.2f}%"
                for start in range(5, 68, 10)
            )
            print(
                "resource-budget: "
                f"max_rss={max_rss:.1f}MB "
                f"monitoring_cpu={monitoring_cpu:.2f}% "
                f"idle_cpu={idle_cpu:.2f}% "
                f"samples={len(samples)}"
            )
            print(f"monitoring windows: {breakdown}")
            return {
                "rss": max_rss,
                "monitoring": monitoring_cpu,
                "idle": idle_cpu,
            }
        finally:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=10)


@pytest.mark.slow
def test_real_process_stays_within_memory_and_cpu_budget(tmp_path) -> None:
    results: list[dict[str, float]] = []
    for attempt in range(MAX_ATTEMPTS):
        result = _measure_once(tmp_path / f"attempt-{attempt}")
        results.append(result)
        within_budget = (
            result["rss"] <= MAX_RSS_MB
            and result["monitoring"] <= MAX_MONITORING_CPU
            and result["idle"] <= MAX_IDLE_CPU
        )
        if within_budget:
            break

    final = results[-1]
    assert final["rss"] <= MAX_RSS_MB, (
        f"RSS {final['rss']:.1f} MB exceeds {MAX_RSS_MB} MB"
    )
    assert final["monitoring"] <= MAX_MONITORING_CPU, (
        f"monitoring CPU {final['monitoring']:.2f}% exceeds {MAX_MONITORING_CPU}%"
    )
    assert final["idle"] <= MAX_IDLE_CPU, (
        f"idle CPU {final['idle']:.2f}% exceeds {MAX_IDLE_CPU}%"
    )
