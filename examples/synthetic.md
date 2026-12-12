# Android overlay measurement

Package: com.example.overlay
Scenario: two test sprites
Source: synthetic example

| Seconds | CPU % (one core) | PSS start (MiB) | PSS end (MiB) | Frames | Janky | Jank % | Visible overlays start | Visible overlays end |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 60.01 | 12.2 | 91.2 | 92.0 | 1100 | 11 | 1.0 | 2 | 2 |
| 60.0 | 11.6 | 92.0 | 92.4 | 1080 | 18 | 1.67 | 2 | 2 |
| 60.02 | 12.0 | 92.4 | 92.5 | 1060 | 14 | 1.32 | 2 | 2 |

Medians include only available samples.

- CPU %: 12.00, range 11.60 to 12.20
- PSS end (MiB): 92.40, range 92.00 to 92.50
- Jank %: 1.32, range 1.00 to 1.67
