import unittest
from unittest.mock import patch

from benchmark import (
    parse_frame_histogram, interval_percentiles, CpuPoint, Sample, cpu_percent, frame_delta, markdown, observe, parse_frame_counters,
    parse_proc_stat, parse_pss, parse_visible_overlays,
)


def proc(pid, user=34, system=16, started=123):
    fields = ["S"] + ["0"] * 20
    fields[11], fields[12], fields[19] = str(user), str(system), str(started)
    return f"{pid} (a process) name) " + " ".join(fields)


def window(number, title, kind="APPLICATION_OVERLAY", visibility="true"):
    flags = f"isVisible={visibility}\n" if visibility is not None else ""
    return (
        f"  Window #{number} Window{{abcd u0 {title}}}:\n"
        f"    mAttrs={{ty={kind}}}\n    mHasSurface=true\n    {flags}"
    )


class ParserTests(unittest.TestCase):
    def test_cpu_uses_device_tick_rate_and_rejects_reused_pid(self):
        start = parse_proc_stat(proc(7), 7)
        self.assertEqual(start, CpuPoint(7, 123, 50))
        end = parse_proc_stat(proc(7, user=74), 7)
        self.assertEqual(cpu_percent(start, end, 200, 2), 10)
        self.assertIsNone(cpu_percent(start, CpuPoint(7, 124, 90), 200, 2))
        self.assertIsNone(cpu_percent(start, end, None, 2))

    def test_pss_is_not_guessed_when_missing(self):
        self.assertEqual(parse_pss("TOTAL PSS: 8192 TOTAL RSS: 20480"), 8)
        self.assertIsNone(parse_pss("TOTAL RSS: 20480"))

    def test_frames_use_counters_instead_of_resetting_gfxinfo(self):
        before = parse_frame_counters("Total frames rendered: 200\nJanky frames: 10 (5%)")
        self.assertEqual(frame_delta(before, (300, 15)), (100, 5, 5))
        self.assertEqual(frame_delta(before, (30, 4)), (None, None, None))
        self.assertEqual(frame_delta(before, before), (0, 0, None))

    def test_ignores_activities_prefix_matches_and_hidden_surfaces(self):
        dump = (
            window(0, "com.example.app") +
            window(1, "com.example.app/.MainActivity", "BASE_APPLICATION") +
            window(2, "com.example.app.extra") +
            window(3, "com.example.app", visibility="false")
        )
        self.assertEqual(parse_visible_overlays(dump, "com.example.app"), 1)
        self.assertEqual(parse_visible_overlays(dump, "com.example.missing"), 0)
        self.assertIsNone(parse_visible_overlays("unmatched dump", "com.example.app"))
        self.assertIsNone(parse_visible_overlays(window(0, "com.example.app", visibility=None), "com.example.app"))

    def test_interval_histogram_rejects_bad_samples(self):
        start = parse_frame_histogram("HISTOGRAM: 5ms=100 10ms=30 20ms=9")
        end = parse_frame_histogram("HISTOGRAM: 5ms=154 10ms=72 20ms=13")
        self.assertEqual(interval_percentiles(start, end, 100), (5, 10, 20))
        self.assertIsNone(interval_percentiles(start, end, 99))
        self.assertIsNone(interval_percentiles(end, start, 100))
        self.assertIsNone(parse_frame_histogram("HISTOGRAM: 1ms=1\nHISTOGRAM: 1ms=1"))

    def test_numeric_overlay_type_and_visibility_fallback(self):
        block = window(0, "com.example.app", "2038", None)
        visible = block + "mViewVisibility=0x0 mAppOpVisibility=true"
        self.assertEqual(parse_visible_overlays(visible, "com.example.app"), 1)
        self.assertEqual(parse_visible_overlays(visible + " mRemoveAfterExit=true", "com.example.app"), 0)
        self.assertIsNone(parse_visible_overlays(block, "com.example.app"))

    def test_markdown_keeps_unavailable_distinct_from_zero(self):
        from dataclasses import asdict
        report = {
            "package": "com.example.app", "label": "demo", "source": "synthetic",
            "samples": [asdict(Sample(60, None, None, None, 0, 0, None, 0, 0))],
        }
        self.assertIn("| 60 | - | - | - | 0 | 0 | - | 0 | 0 | - |", markdown(report))

    def test_observation_uses_only_read_commands(self):
        class FakeAdb:
            def __init__(self):
                self.commands = []
            def shell(self, *args):
                self.commands.append(args)
                kind = args[:2]
                if args == ("pidof", "-s", "com.example.app"):
                    return "7"
                if kind == ("cat", "/proc/7/stat"):
                    return proc(7)
                if args == ("dumpsys", "window", "windows"):
                    return window(0, "com.example.app")
                if args == ("dumpsys", "meminfo", "com.example.app"):
                    return "TOTAL PSS: 8192"
                if args == ("dumpsys", "gfxinfo", "com.example.app"):
                    return "Total frames rendered: 200\nJanky frames: 10"
                raise AssertionError(args)

        fake = FakeAdb()
        with patch("benchmark.time.sleep"), patch("benchmark.time.monotonic", side_effect=[1, 1, 61, 61]):
            observed = observe(fake, "com.example.app", 60, 100)
        self.assertEqual(observed, Sample(60, 0, 8, 8, 0, 0, None, 1, 1))
        self.assertEqual(len(fake.commands), 10)
