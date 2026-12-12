# Android Overlay Benchmark

A read-only ADB benchmark for Android screen overlays. It writes a JSON report and a Markdown summary with CPU, memory, frame counters and visible window counts for a selected package. It needs Python 3.10+ and Android platform-tools. The device must be authorized for ADB.

## Run

Open the app and reach the desired scenario on the device before starting a measurement. Use a stable foreground screen behind the overlay.

```sh
python benchmark.py com.example.overlay --label "one overlay" --seconds 60 --repeats 3
python benchmark.py com.example.overlay --label "two overlays" --seconds 60 --repeats 3
```

Use `--serial` when multiple devices are attached and `--adb` if ADB is outside PATH. Reports are written under `measurements/` by default. The tool uses read-only ADB commands and leaves application preferences, processes and graphics counters unchanged.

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
