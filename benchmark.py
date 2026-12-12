"""Observe one Android package over ADB without changing device or app state."""

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import statistics
import subprocess
import time

PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*")
WINDOW = re.compile(r"(?m)^[ \t]*Window #\d+[ \t]+Window\{[^\r\n]*?\bu\d+ ([^}\r\n]+)\}")


class Adb:
    def __init__(self, executable="adb", serial=None):
        self.prefix = [executable, "-s", serial] if serial else [executable]

    def shell(self, *args):
        result = subprocess.run(
            [*self.prefix, "shell", *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15
        )
        return result.stdout if result.returncode == 0 else None

    def check_device(self):
        result = subprocess.run(
            [*self.prefix, "get-state"],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode or result.stdout.strip() != "device":
            raise RuntimeError(result.stderr.strip() or "ADB device unavailable")


@dataclass(frozen=True)
class CpuPoint:
    pid: int
    started_ticks: int
    cpu_ticks: int


@dataclass(frozen=True)
class Sample:
    duration_s: float
    cpu_pct_one_core: float | None
    pss_mib_start: float | None
    pss_mib_end: float | None
    frames: int | None
    janky_frames: int | None
    jank_pct: float | None
    visible_overlays_start: int | None
    visible_overlays_end: int | None


def parse_proc_stat(output, pid):
    if not output or ")" not in output or output.split(" ", 1)[0] != str(pid):
        return None
    # State is field 3, so utime, stime and starttime have indexes 11, 12 and 19.
    fields = output.rsplit(")", 1)[1].split()
    try:
        return CpuPoint(pid, int(fields[19]), int(fields[11]) + int(fields[12]))
    except (IndexError, ValueError):
        return None


def cpu_percent(start, end, hz, seconds):
    if (not start or not end or not hz or seconds <= 0 or
            (start.pid, start.started_ticks) != (end.pid, end.started_ticks)):
        return None
    delta = end.cpu_ticks - start.cpu_ticks
    return round(100 * delta / hz / seconds, 2) if delta >= 0 else None


def integer_field(output, pattern):
    match = re.search(pattern, output or "", re.M)
    return int(match[1]) if match else None


def parse_pss(output):
    value = integer_field(output, r"^\s*TOTAL PSS:\s+(\d+)")
    return round(value / 1024, 2) if value is not None else None


def parse_frame_counters(output):
    frames = integer_field(output, r"^\s*Total frames rendered:\s*(\d+)")
    jank = integer_field(output, r"^\s*Janky frames:\s*(\d+)")
    return (frames, jank) if frames is not None and jank is not None else None


def frame_delta(start, end):
    if start is None or end is None:
        return None, None, None
    total, jank = (new - old for old, new in zip(start, end))
    if not 0 <= jank <= total:
        return None, None, None
    return total, jank, round(100 * jank / total, 2) if total else None


def parse_visible_overlays(output, package):
    """Count typed application overlays with an explicit visible flag."""
    if not output:
        return None
    windows = list(WINDOW.finditer(output))
    if not windows:
        return None  # Unknown dump format or missing window list.
    visible = 0
    for index, header in enumerate(windows):
        title = header[1].strip()
        end = windows[index + 1].start() if index + 1 < len(windows) else len(output)
        block = output[header.end():end]
        if title.split("/", 1)[0] != package or not re.search(r"\bty=APPLICATION_OVERLAY\b", block):
            continue
        flag = re.search(r"(?m)^[ \t]*isVisible=(true|false)\b", block)
        if flag is None:
            return None
        visible += flag[1] == "true"
    return visible


def digit(text):
    value = (text or "").strip()
    return int(value) if value.isdecimal() and int(value) > 0 else None


def cpu_snapshot(adb, package):
    begin = time.monotonic()
    pid = digit(adb.shell("pidof", "-s", package))
    stat = parse_proc_stat(adb.shell("cat", f"/proc/{pid}/stat"), pid) if pid else None
    return stat, (begin + time.monotonic()) / 2


def observe(adb, package, seconds, hz):
    windows_start = parse_visible_overlays(adb.shell("dumpsys", "window", "windows"), package)
    pss_start = parse_pss(adb.shell("dumpsys", "meminfo", package))
    frame_start = parse_frame_counters(adb.shell("dumpsys", "gfxinfo", package))
    cpu_start, start = cpu_snapshot(adb, package)
    time.sleep(seconds)
    cpu_end, end = cpu_snapshot(adb, package)
    frame_end = parse_frame_counters(adb.shell("dumpsys", "gfxinfo", package))
    pss_end = parse_pss(adb.shell("dumpsys", "meminfo", package))
    windows_end = parse_visible_overlays(adb.shell("dumpsys", "window", "windows"), package)

    same_process = cpu_start and cpu_end and (
        cpu_start.pid, cpu_start.started_ticks
    ) == (cpu_end.pid, cpu_end.started_ticks)
    frames = frame_delta(frame_start, frame_end) if same_process else (None, None, None)
    return Sample(round(end - start, 2), cpu_percent(cpu_start, cpu_end, hz, end - start),
                  pss_start, pss_end, *frames, windows_start, windows_end)


def markdown(report):
    def row(values):
        return "| " + " | ".join("-" if value is None else str(value) for value in values) + " |"

    data = report["samples"]
    lines = [
        "# Android overlay measurement", "",
        f"Package: {report['package']}", f"Scenario: {report['label']}",
        f"Source: {report['source']}", "",
        row(["Seconds", "CPU % (one core)", "PSS start (MiB)", "PSS end (MiB)",
             "Frames", "Janky", "Jank %", "Visible overlays start", "Visible overlays end"]),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    keys = ("duration_s", "cpu_pct_one_core", "pss_mib_start", "pss_mib_end",
            "frames", "janky_frames", "jank_pct", "visible_overlays_start", "visible_overlays_end")
    lines.extend(row(sample[key] for key in keys) for sample in data)
    lines.extend(["", "Medians include only available samples.", ""])
    for title, metric in (("CPU %", "cpu_pct_one_core"), ("PSS end (MiB)", "pss_mib_end"), ("Jank %", "jank_pct")):
        values = [entry[metric] for entry in data if entry[metric] is not None]
        if values:
            lines.append(f"- {title}: {statistics.median(values):.2f}, range {min(values):.2f} to {max(values):.2f}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", help="Android package to observe")
    parser.add_argument("--label", default="manual", help="short description of the controlled test scenario")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("measurements"))
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", help="ADB device selector when multiple devices are connected")
    args = parser.parse_args()
    if not PACKAGE.fullmatch(args.package) or args.seconds < 1 or args.repeats < 1:
        parser.error("Supply a valid package name and positive seconds and repetition counts.")
    if "\r" in args.label or "\n" in args.label:
        parser.error("Use a single line for the scenario label.")

    try:
        adb = Adb(args.adb, args.serial)
        adb.check_device()
        args.output.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        hz = digit(adb.shell("getconf", "CLK_TCK"))
        report = {
            "schema_version": 1,
            "source": "adb",
            "started_utc": stamp,
            "package": args.package,
            "label": args.label,
            "cpu_ticks_per_second": hz,
            "samples": [],
        }
        for index in range(args.repeats):
            result = observe(adb, args.package, args.seconds, hz)
            report["samples"].append(asdict(result))
            print(f"Sample {index + 1}/{args.repeats}: {result.duration_s:.2f}s", flush=True)
        paths = [args.output / f"measurement-{stamp}.{ext}" for ext in ("json", "md")]
        for path, content in zip(paths, (json.dumps(report, indent=2) + "\n", markdown(report))):
            with path.open("x", encoding="utf-8") as file:
                file.write(content)
            print(path)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        parser.exit(1, f"Measurement failed: {exc}\n")


if __name__ == "__main__":
    main()
