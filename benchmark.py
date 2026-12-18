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
    frame_percentiles_ms: tuple[int, int, int] | None = None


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


def parse_frame_histogram(output):
    """Return the first HWUI frame-duration histogram, when unambiguous."""
    rows = re.findall(r"(?m)^\s*HISTOGRAM:\s*([^\r\n]+)", output or "")
    if len(rows) != 1:
        return None
    counts = {}
    for bucket in rows[0].split():
        match = re.fullmatch(r"(\d+)ms=(\d+)", bucket)
        if not match:
            return None
        duration, count = map(int, match.groups())
        if duration in counts:
            return None
        counts[duration] = count
    return counts or None


def interval_percentiles(start, end, frames):
    if not start or not end or start.keys() != end.keys() or not frames:
        return None
    delta = {key: end[key] - start[key] for key in end}
    # Reject counter resets and histograms whose population disagrees with gfxinfo.
    if min(delta.values()) < 0 or sum(delta.values()) != frames:
        return None
    ranks = [(frames * p + 99) // 100 for p in (50, 95, 99)]
    result = []
    cumulative = 0
    for bucket in sorted(delta):
        cumulative += delta[bucket]
        while ranks and cumulative >= ranks[0]:
            result.append(bucket)
            ranks.pop(0)
    return tuple(result)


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
        if title.split("/", 1)[0] != package or not re.search(r"\b(?:ty=APPLICATION_OVERLAY|(?:ty|type)=2038)\b", block):
            continue
        flag = re.search(r"(?m)^[ \t]*isVisible=(true|false)\b", block)
        if flag is not None:
            visible += flag[1] == "true"
            continue
        # Some Android 16 dumps omit isVisible. Require all fallback fields.
        fields = [re.search(r"\b" + pattern, block) for pattern in (
            r"mViewVisibility=(0x[0-9a-fA-F]+)\b", r"mHasSurface=(true|false)\b",
            r"mAppOpVisibility=(true|false)\b")]
        if not all(fields):
            return None
        shown = int(fields[0][1], 16) == 0 and all(f[1] == "true" for f in fields[1:])
        visible += shown and not re.search(r"\bmRemoveAfterExit=true\b", block)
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
    gfx_start = adb.shell("dumpsys", "gfxinfo", package)
    frame_start = parse_frame_counters(gfx_start)
    cpu_start, start = cpu_snapshot(adb, package)
    time.sleep(seconds)
    cpu_end, end = cpu_snapshot(adb, package)
    gfx_end = adb.shell("dumpsys", "gfxinfo", package)
    frame_end = parse_frame_counters(gfx_end)
    pss_end = parse_pss(adb.shell("dumpsys", "meminfo", package))
    windows_end = parse_visible_overlays(adb.shell("dumpsys", "window", "windows"), package)

    same_process = cpu_start and cpu_end and (
        cpu_start.pid, cpu_start.started_ticks
    ) == (cpu_end.pid, cpu_end.started_ticks)
    frames = frame_delta(frame_start, frame_end) if same_process else (None, None, None)
    percentiles = interval_percentiles(
        parse_frame_histogram(gfx_start), parse_frame_histogram(gfx_end), frames[0]
    )
    return Sample(round(end - start, 2), cpu_percent(cpu_start, cpu_end, hz, end - start),
                  pss_start, pss_end, *frames, windows_start, windows_end, percentiles)


def markdown(report):
    def row(values):
        return "| " + " | ".join("-" if value is None else str(value) for value in values) + " |"

    data = report["samples"]
    lines = [
        "# Android overlay measurement", "",
        f"Package: {report['package']}", f"Scenario: {report['label']}",
        f"Source: {report['source']}", "",
        row(["Seconds", "CPU % (one core)", "PSS start (MiB)", "PSS end (MiB)",
             "Frames", "Janky", "Jank %", "Visible overlays start", "Visible overlays end", "p50/p95/p99 (ms)"]),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    keys = ("duration_s", "cpu_pct_one_core", "pss_mib_start", "pss_mib_end",
            "frames", "janky_frames", "jank_pct", "visible_overlays_start", "visible_overlays_end")
    for sample in data:
        percentiles = sample.get("frame_percentiles_ms")
        lines.append(row([*(sample[key] for key in keys),
                          "/".join(map(str, percentiles)) if percentiles else None]))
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
            "schema_version": 2,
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
