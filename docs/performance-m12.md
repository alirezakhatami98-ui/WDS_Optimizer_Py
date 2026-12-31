# M12 performance findings

Reproduce with `python tools/perf_baseline.py`. Measured on a Linux container
(Python 3.12); compare runs on one machine, not across machines.

| Measurement | Result |
|---|---|
| Convergence verification, 50 x 200 (population x generations, progress every generation) | 0.06 s |
| Same, 100 x 500 | 0.22 s |
| Same, 100 x 1000 | 0.64 s |
| Encode a 10,000-row result frame | about 5 ms, 185 kB |
| Adapter start and stop | about 1.6 s |

The verification index added in M12 first rebuilt itself on each progress
report and cost 0.55 s, 5.2 s and 21.7 s for the three sizes above. It was made
incremental before delivery.

No other change was made. The frontend's main chunk (about 669 kB, 173 kB
gzip) and code editor chunk (465 kB, already lazy) load from local disk, and
a size warning alone is not evidence of a bottleneck.

## Not measured

Rendering, memory retention and interaction latency need WebView2. To measure
on Windows, run `npm run tauri dev`, open DevTools (Ctrl+Shift+I), and record
in the Performance tab while: opening a result with 1000+ generations, opening
History with 100+ items, loading a large network, and running a sensitivity
batch. For memory, take heap snapshots before and after ten optimization runs.
Report any interaction over 200 ms or any heap that keeps growing.
