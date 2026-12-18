# Android Overlay Benchmark

A read-only ADB benchmark for Android screen overlays. It writes a JSON report and a Markdown summary with CPU, memory, frame counters and visible window counts for a selected package. It needs Python 3.10+ and Android platform-tools. The device must be authorized for ADB.

![A synthetic ADB sample showing the command, two snapshots, interval metrics and report files.](docs/measurement-flow.gif)

The preview uses synthetic ADB responses and shows metrics calculated by the benchmark.

## Run

Open the app and reach the desired scenario on the device before starting a measurement. Use a stable foreground screen behind the overlay.

```sh
python benchmark.py com.example.overlay --label "one overlay" --seconds 60 --repeats 3
python benchmark.py com.example.overlay --label "two overlays" --seconds 60 --repeats 3
```

Use `--serial` when multiple devices are attached and `--adb` if ADB is outside PATH. Reports are written under `measurements/` by default. The tool uses read-only ADB commands and leaves application preferences, processes and graphics counters unchanged.

## Frame duration and overlay visibility

Reports include approximate p50, p95 and p99 frame durations in milliseconds when the start and end HWUI histograms have matching buckets, valid counter deltas and the same frame population as the counter sample. These are histogram estimates for the measured interval. Use `-` in Markdown or `null` in JSON when the histogram is unavailable or ambiguous. The additional `frame_percentiles_ms` field is part of JSON schema version 2.

Window counts include only the chosen package's application overlay windows. The parser accepts both `APPLICATION_OVERLAY` and numeric type `2038`. An explicit visibility flag takes priority. If that flag is missing, the parser checks the displayed view, surface and app-op flags and excludes windows pending removal. These counts are snapshots at the start and end of each sample.

Run the parser tests with `python -m unittest discover -s tests -v`.

## Interpret results

- CPU is normalized to one logical core and can exceed 100% on multi-threaded workloads. It uses the device clock tick rate and a stable process identity. A missing measurement is represented by null in JSON and a dash in Markdown.
- PSS is a package memory estimate. Frame deltas come from package-level `gfxinfo` counters and can include activity frames. They do not measure compositor timing or whole-device rendering.
- Window counts use the package title, the `APPLICATION_OVERLAY` window type and an explicit visibility flag. A retained surface, regular activity or similarly named package does not count. Custom titles and OEM dump formats can prevent attribution.
- Use the same build, foreground screen, brightness, refresh rate, charge state and scene settings when comparing runs. Record one and multiple overlays separately. This tool does not estimate battery drain.

[Example JSON](examples/synthetic.json) and [Markdown report](examples/synthetic.md) use synthetic values.

## Test

```sh
python -m unittest discover -s tests -v
```

Tests use generated command fixtures with no device access. MIT License. See [LICENSE](LICENSE).
