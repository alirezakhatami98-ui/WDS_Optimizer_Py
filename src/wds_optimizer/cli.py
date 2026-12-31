"""Command-line interface for WDS Optimizer.

Entry point: ``wds-optimize`` (installed via ``[project.scripts]``).
Also runnable as ``python -m wds_optimizer.cli`` - useful for CI and
for testing without installing the console script.

Subcommands
-----------
- ``run``       - run an optimisation on user-supplied files
- ``validate``  - check input files without running
- ``info``      - print environment metadata (versions, optional deps)
- ``benchmark`` - run on a built-in benchmark network

Exit codes
----------
0   success, feasible design found
1   success, but no feasible design was found
2   invalid input (missing file, bad value, constraint conflict)
3   hydraulics error (all runs failed)
4   cancelled (Ctrl+C)
10  unexpected error

Constraint units
----------------
By default, ``--pmin 30 --vmax 2.5`` means 30 in the network's own
pressure unit and 2.5 in its own velocity unit, exactly as the .inp
file defines.  The CLI detects those units automatically.  Pass
``--units si`` to interpret the values as metres and m/s instead.
This matches the API's "SI always" rule while keeping CLI users happy
(who typically type the numbers they see in the .inp file).
"""
from __future__ import annotations

import argparse
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

import numpy as np

from wds_optimizer.algorithms.registry import (
    ALGORITHM_REGISTRY, list_algorithms,
)
from wds_optimizer.plugins import (
    approve_registered_plugin, list_registered_plugins,
    register_plugin, remove_registered_plugin, restore_registered_plugins,
)
from wds_optimizer.optimization.policies import CONSTRAINT_POLICIES
from wds_optimizer.api import (
    OptimizationRequest,
    OptimizationResult,
    run_optimization,
)
from wds_optimizer.hydraulics.units import (
    detect_network_units,
    pressure_to_si,
    velocity_to_si,
)


# ---------------------------------------------------------------------------
#  Exit codes
# ---------------------------------------------------------------------------

EXIT_OK            = 0
EXIT_INFEASIBLE    = 1
EXIT_INVALID_INPUT = 2
EXIT_HYDRAULICS    = 3
EXIT_CANCELLED     = 4
EXIT_UNEXPECTED    = 10


# ---------------------------------------------------------------------------
#  SIGINT: graceful first, hard second
# ---------------------------------------------------------------------------

class _CancelFlag:
    def __init__(self):
        self.cancelled = False

    def __call__(self) -> bool:
        return self.cancelled


def _install_sigint_handler(flag: _CancelFlag) -> None:
    """First Ctrl+C: graceful stop.  Second Ctrl+C: immediate abort."""
    prev = signal.getsignal(signal.SIGINT)

    def handler(signum, frame):
        if flag.cancelled:
            signal.signal(signal.SIGINT, prev)
            raise KeyboardInterrupt
        flag.cancelled = True
        print(
            "\n[wds-optimize] stopping gracefully "
            "(press Ctrl+C again to abort immediately)",
            file=sys.stderr, flush=True,
        )

    signal.signal(signal.SIGINT, handler)


# ---------------------------------------------------------------------------
#  Progress reporting (no external dependency required)
# ---------------------------------------------------------------------------

class _Progress:
    """Minimal progress reporter; uses tqdm if available, else prints."""

    def __init__(self, *, quiet: bool):
        self.quiet = quiet
        self._tqdm_bar = None
        self._tqdm_mod = None
        self._last_bucket = -1
        self.algos: list[str] = []
        self.n_runs = 1
        self.max_gen = 1
        if not quiet:
            try:
                # tqdm is optional: if not installed, we fall back to
                # plain 10%-bucket printing below.  ``type: ignore``
                # silences Pylance's "could not be resolved from source"
                # warning in environments where the user has not
                # installed the [cli] extra; it does NOT affect runtime.
                from tqdm import tqdm   # type: ignore[import-untyped]
                self._tqdm_mod = tqdm
            except ImportError:
                self._tqdm_mod = None

    def start(self, algos, n_runs: int, max_gen: int) -> None:
        if self.quiet:
            return
        self.algos = list(algos)
        self.n_runs = n_runs
        self.max_gen = max_gen
        if self._tqdm_mod is not None:
            self._tqdm_bar = self._tqdm_mod(
                total=len(self.algos) * n_runs,
                desc="Optimising", unit="run", ncols=80,
            )

    def update(self, info: dict) -> None:
        if self.quiet:
            return
        algo = info.get("Algorithm", "")
        run_idx = int(info.get("RunIndex", 1))
        n_runs = int(info.get("NumberOfRuns", self.n_runs))
        gen = int(info.get("Generation", 0))
        max_gen = int(info.get("MaxGenerations", self.max_gen))
        a_idx = self.algos.index(algo) if algo in self.algos else 0

        frac = (a_idx * n_runs + (run_idx - 1)
                + gen / max(1, max_gen)) / max(1, len(self.algos) * n_runs)

        if self._tqdm_bar is not None:
            target_int = int(min(1.0, frac) * (len(self.algos) * n_runs))
            if target_int > self._tqdm_bar.n:
                self._tqdm_bar.update(target_int - self._tqdm_bar.n)
            return

        # Fallback: print at 10%-buckets only
        bucket = int(frac * 10)
        if bucket > self._last_bucket:
            self._last_bucket = bucket
            best = info.get("BestCost", 0.0)
            print(
                f"  [{int(frac * 100):3d}%] {algo} run {run_idx}/{n_runs}  "
                f"gen {gen}/{max_gen}  best={best:,.0f}",
                flush=True,
            )

    def finish(self) -> None:
        if self._tqdm_bar is not None:
            self._tqdm_bar.close()


# ---------------------------------------------------------------------------
#  Helpers
# ---------------------------------------------------------------------------

def _detect_display_units(inp_path: str) -> dict:
    from wds_optimizer.api import _parse_network
    wn = _parse_network(inp_path)
    return detect_network_units(wn)

def _read_diameter_values(path: str | Path) -> list[float]:
    """Read numeric values from a D.txt file (one per line).

    Tolerant: skips blank lines, comment lines (leading ``#``, ``%``,
    ``/``), and any line whose first whitespace-delimited token is not
    a number.  Returns the list of floats in file order.
    """
    values: list[float] = []
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#%/":
            continue
        try:
            values.append(float(line.split()[0]))
        except (ValueError, IndexError):
            continue
    return values


def _sanity_check_diam_unit(
    units: dict, d_values: list[float], diam_unit: str,
) -> str | None:
    """Warn if D.txt values look inconsistent with ``diam_unit`` and
    the network's native unit system.

    Heuristic - never fails the run, only returns a warning string
    (or None if the values look plausible).

    Typical ranges for water distribution pipes:

    - SI networks (LPS/LPM/MLD): 100 - 2000 mm  (= 4 - 80 in)
    - US networks (GPM/CFS):      4 - 80 in     (= 100 - 2000 mm)

    So ``max(values) < 50`` almost always means the file is in inches
    being read as mm, and ``min(values) > 100`` almost always means
    the reverse.  Either case is worth a warning even if the user's
    answer is "yes, I really mean it".
    """
    if not d_values:
        return None
    system = units.get("System", "")
    d_min, d_max = min(d_values), max(d_values)

    # NOTE: ASCII-only return strings.  Windows consoles with cp1252 /
    # cp1256 raise UnicodeEncodeError on non-ASCII output when stdout/
    # stderr are pipes (e.g. when piped to a file or captured by a
    # test harness).  Keep this function's output ASCII so the CLI is
    # portable.
    if system == "SI" and diam_unit == "mm" and d_max < 50:
        return (
            f"D.txt values are {d_min:g}-{d_max:g} mm, unusually small "
            f"for an SI (metric) network.  If D.txt is in inches, use "
            f"--diam-unit in  (-> {d_min * 25.4:.1f}-{d_max * 25.4:.1f} mm)."
        )
    if system == "SI" and diam_unit == "in" and d_min > 100:
        return (
            f"D.txt values are {d_min:g}-{d_max:g} in, unusually large.  "
            f"If D.txt is in millimetres, use --diam-unit mm."
        )
    if system == "US" and diam_unit == "in" and d_min > 100:
        return (
            f"D.txt values are {d_min:g}-{d_max:g} in, unusually large "
            f"for a US network.  If D.txt is in millimetres, use "
            f"--diam-unit mm."
        )
    if system == "US" and diam_unit == "mm" and d_max < 50:
        return (
            f"D.txt values are {d_min:g}-{d_max:g} mm, unusually small "
            f"for a US network.  If D.txt is in inches, use "
            f"--diam-unit in  (-> {d_min * 25.4:.1f}-{d_max * 25.4:.1f} mm)."
        )
    return None

def _constraints_from_args(args, units: dict) -> dict:
    """Build the SI constraint dict from CLI args + detected units."""
    use_si = (getattr(args, "units", "auto") == "si")

    def _val(raw, kind):
        if raw is None:
            return None
        if use_si:
            return float(raw)
        if kind == "pressure":
            return pressure_to_si(float(raw), units)
        return velocity_to_si(float(raw), units)

    pmin = _val(args.pmin, "pressure")
    pmax = _val(args.pmax, "pressure")
    vmin = _val(args.vmin, "velocity")
    vmax = _val(args.vmax, "velocity")

    if all(x is None for x in (pmin, pmax, vmin, vmax)):
        raise ValueError(
            "specify at least one constraint: "
            "--pmin, --pmax, --vmin, --vmax"
        )

    return {
        "Pmin": {"enabled": pmin is not None,
                 "value": float(pmin) if pmin is not None else 30.0},
        "Pmax": {"enabled": pmax is not None,
                 "value": float(pmax) if pmax is not None else 100.0},
        "Vmin": {"enabled": vmin is not None,
                 "value": float(vmin) if vmin is not None else 0.0},
        "Vmax": {"enabled": vmax is not None,
                 "value": float(vmax) if vmax is not None else 2.5},
    }


def _build_request_from_args(
    args, *, warn: bool = True,
) -> OptimizationRequest:
    units = _detect_display_units(args.inp)

    if warn:
        d_values = _read_diameter_values(args.d)
        w = _sanity_check_diam_unit(units, d_values, args.diam_unit)
        if w:
            print(f"Warning: {w}", file=sys.stderr)
            # "press Ctrl+C..." is ASCII - including the em dash would
            # trip UnicodeEncodeError on Windows.
            print("  Continuing - press Ctrl+C within 3 s to abort.",
                  file=sys.stderr, flush=True)
            time.sleep(3)

    constraints = _constraints_from_args(args, units)
    return OptimizationRequest(
        inp_path=args.inp,
        d_path=args.d,
        cost_path=args.cost,
        diam_unit=args.diam_unit,
        algorithms=args.algo or ["GA"],
        n_runs=args.n_runs,
        seed=args.seed,
        ns=args.ns,
        max_gen=args.max_gen,
        constraints=constraints,
        fixed_pipes=args.fixed or "",
        constraint_policy=args.constraint_policy,
    )


def _print_summary(result: OptimizationResult) -> None:
    from wds_optimizer.experiments.runner import summarize_experiment

    print()
    print("=" * 62)
    status = "feasible" if result.best_feasible else "INFEASIBLE"
    print(f"  BEST RESULT ({status})")
    print("=" * 62)
    print(f"  Algorithm:    {result.best_algo} (run {result.best_run_index})")
    print(f"  Cost:         {result.best_score:,.2f}")
    print(f"  Hydraulics:   "
          f"{'converged' if result.hydraulics_converged else 'NOT converged'}")
    print(f"  Time:         {result.elapsed_seconds:.1f} s")
    print("=" * 62)

    print("\n  Per-algorithm summary:")
    summary = summarize_experiment(result.experiment)
    for algo, s in summary.items():
        n_ok = max(1, s["n_success"])
        feas_pct = 100 * s["n_feasible"] / n_ok
        # ASCII-only placeholder: em dash would crash on Windows
        # consoles with cp1252/cp1256 when this line is printed.
        best = f"{s['best']:,.0f}" if np.isfinite(s["best"]) else "-"
        mean = f"{s['mean']:,.0f}" if np.isfinite(s["mean"]) else "-"
        print(f"    {algo:6s}  feasible={feas_pct:3.0f}%  "
              f"best={best:>14s}  mean={mean:>14s}")
    print()


def _try_version() -> str:
    try:
        from wds_optimizer import __version__
        return __version__
    except (ImportError, AttributeError):
        return "0.1.0"


# ---------------------------------------------------------------------------
#  Subcommand: run
# ---------------------------------------------------------------------------

def cmd_run(args) -> int:
    try:
        request = _build_request_from_args(args)
        request.validate()
    except KeyboardInterrupt:
        # Happens when Ctrl+C is pressed during the 3-second warning
        # sleep (or during the brief network load before it).  No
        # SIGINT handler is installed yet, so the default behaviour
        # raises KeyboardInterrupt; catch it cleanly instead of letting
        # the traceback escape (see the crash report in the changelog).
        print("\nCancelled before run started.", file=sys.stderr)
        return EXIT_CANCELLED
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except Exception as e:
        print(f"Error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_INVALID_INPUT

    cancel_flag = _CancelFlag()
    _install_sigint_handler(cancel_flag)

    progress = _Progress(quiet=args.quiet)
    progress.start(args.algo or ["GA"], args.n_runs, args.max_gen)

    result: OptimizationResult | None = None
    try:
        result = run_optimization(
            request,
            progress_callback=progress.update,
            cancel_callback=cancel_flag,
        )
    except KeyboardInterrupt:
        print("\nCancelled by user.", file=sys.stderr)
        return EXIT_CANCELLED
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_HYDRAULICS
    except Exception as e:
        print(f"Unexpected error: {type(e).__name__}: {e}",
              file=sys.stderr)
        return EXIT_UNEXPECTED
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)

    progress.finish()

    if cancel_flag.cancelled:
        print("\n[wds-optimize] stopped by user (Ctrl+C).",
              file=sys.stderr)

    _print_summary(result)

    if args.output:
        Path(args.output).write_bytes(result.to_json())
        print(f"Wrote {args.output}")
    if args.csv:
        Path(args.csv).write_bytes(result.to_csv())
        print(f"Wrote {args.csv}")
    if args.excel:
        Path(args.excel).write_bytes(result.to_excel())
        print(f"Wrote {args.excel}")
    if args.report:
        Path(args.report).write_bytes(result.to_report_zip(
            reference_cost=args.reference_cost,
            success_tol_pct=args.success_tol,
        ))
        print(f"Wrote {args.report}")

    # Cancellation is signalled in two ways:
    # 1. cancel_flag.cancelled - set by our SIGINT handler, the usual
    #    case when a user presses Ctrl+C in a terminal.
    # 2. result.experiment.cancelled - set by run_experiment when any
    #    run ended with status Partial / Cancelled / NotStarted.
    #    A non-CLI caller of run_optimization (embedded API use,
    #    programmatic cancellation from a script, or a future
    #    subcommand with its own timeout) sets this without ever
    #    touching our SIGINT flag.
    # Either indicates the run did not complete normally, so either
    # should map to EXIT_CANCELLED.
    cancelled = (cancel_flag.cancelled
                 or bool(getattr(result.experiment, "cancelled", False)))
    if cancelled:
        return EXIT_CANCELLED
    if not result.best_feasible:
        return EXIT_INFEASIBLE
    return EXIT_OK


# ---------------------------------------------------------------------------
#  Subcommand: validate
# ---------------------------------------------------------------------------

def cmd_validate(args) -> int:
    from wds_optimizer.api import _parse_network
    try:
        wn = _parse_network(args.inp)
    except Exception as e:
        print(f"Error reading .inp: {type(e).__name__}: {e}",
              file=sys.stderr)
        return EXIT_INVALID_INPUT

    units = detect_network_units(wn)

    print(f"Network: {args.inp}")
    print(f"  Pipes:     {len(wn.pipe_name_list)}")
    print(f"  Junctions: {len(wn.junction_name_list)}")
    print(f"  Units:     {units['System']}  "
          f"(pressure {units['PressureUnit']}, "
          f"velocity {units['VelocityUnit']})")
    print(f"  Diameter file: {args.d}  (unit: {args.diam_unit})")
    print(f"  Cost file:     {args.cost}")

    d_values = _read_diameter_values(args.d)
    if d_values:
        d_min, d_max = min(d_values), max(d_values)
        print(f"  Diameter options: {len(d_values)}  "
              f"(values {d_min:g}-{d_max:g} {args.diam_unit})")
    else:
        print(f"  Diameter options: 0 (file empty or unreadable)")
        print(f"  Warning: D.txt has no numeric values; "
              f"did you mean a different file?", file=sys.stderr)

    try:
        c_lines = [l.strip()
                   for l in Path(args.cost).read_text().splitlines()
                   if l.strip()]
        print(f"  Cost entries:     {len(c_lines)}")
    except Exception as e:
        print(f"  Warning: cannot read Cost.txt: {e}", file=sys.stderr)

    # Sanity check: does --diam-unit match the actual values?
    warning = _sanity_check_diam_unit(units, d_values, args.diam_unit)
    if warning:
        # ASCII-only (!).  See comment in _sanity_check_diam_unit.
        print(f"\n  [!]  {warning}")
        print(f"  (validate still reports OK; re-run with the suggested "
              f"flag to proceed.)")
        return EXIT_OK

    print("\nAll checks passed.")
    return EXIT_OK


# ---------------------------------------------------------------------------
#  Subcommand: info
# ---------------------------------------------------------------------------

def cmd_info(args) -> int:
    import platform
    import wntr
    print(f"wds-optimizer:  {_try_version()}")
    print(f"Python:         {platform.python_version()}")
    print(f"wntr:           {getattr(wntr, '__version__', 'unknown')}")
    print(f"Platform:       {platform.platform()}")
    try:
        import streamlit
        print(f"streamlit:      {streamlit.__version__} "
              f"(optional, GUI)")
    except ImportError:
        print("streamlit:      not installed (GUI not available)")
    try:
        import pandas
        print(f"pandas:         {pandas.__version__}")
    except ImportError:
        print("pandas:         not installed")
    return EXIT_OK


# ---------------------------------------------------------------------------
#  Subcommand: benchmark
# ---------------------------------------------------------------------------

_DEMO_NETWORK = """\
[TITLE]
demo 3-pipe line

[JUNCTIONS]
J1  0  5
J2  0  5
J3  0  5

[RESERVOIRS]
R1  50

[PIPES]
P1  R1  J1  1000  200  100  0  Open
P2  J1  J2   800  200  100  0  Open
P3  J2  J3  1200  200  100  0  Open

[OPTIONS]
 Units      LPS
 Headloss   H-W

[END]
"""

_DEMO_D    = "150\n200\n250\n"
_DEMO_COST = "100\n150\n200\n"

_BENCHMARKS = {
    "demo": {
        "inp": _DEMO_NETWORK,
        "d": _DEMO_D,
        "cost": _DEMO_COST,
        "diam_unit": "mm",
    },
}


def cmd_benchmark(args) -> int:
    if args.list:
        print("Available benchmarks:")
        for name in _BENCHMARKS:
            print(f"  {name}")
        print("\nReal-world benchmarks (Hanoi, NYTP, Anytown) "
              "will be added in a follow-up release.")
        return EXIT_OK

    if not args.network:
        print("Error: --network is required (or use --list).",
              file=sys.stderr)
        return EXIT_INVALID_INPUT

    if args.network not in _BENCHMARKS:
        print(
            f"Error: unknown benchmark {args.network!r}. "
            f"Available: {sorted(_BENCHMARKS)}",
            file=sys.stderr,
        )
        return EXIT_INVALID_INPUT

    data = _BENCHMARKS[args.network]
    tmpdir = Path(tempfile.mkdtemp(prefix="wds_benchmark_"))
    inp_p = tmpdir / "net.inp";   inp_p.write_text(data["inp"])
    d_p = tmpdir / "D.txt";       d_p.write_text(data["d"])
    c_p = tmpdir / "Cost.txt";    c_p.write_text(data["cost"])

    # Materialise into args and delegate to cmd_run
    args.inp = str(inp_p)
    args.d = str(d_p)
    args.cost = str(c_p)
    args.diam_unit = data["diam_unit"]
    if args.pmin is None and args.pmax is None \
            and args.vmin is None and args.vmax is None:
        # Sensible defaults so --network demo works without flags
        args.pmin = 30.0
        args.vmax = 2.5
    return cmd_run(args)

# ---------------------------------------------------------------------------
#  Subcommand: plugins
# ---------------------------------------------------------------------------

def cmd_plugins_list(args) -> int:
    """List manifest-registered plugins and their execution state."""
    report = restore_registered_plugins()
    try:
        entries = list_registered_plugins()
    except Exception as exc:
        print(f"Plugin registry error: {exc}", file=sys.stderr)
        return EXIT_UNEXPECTED

    if not entries:
        print("No custom algorithms are registered.")
        print("Use 'wds-optimize plugins load <path-to-file.py>'.")
        return EXIT_OK

    loaded = set(report.loaded)
    pending = {Path(path): message for path, message in report.pending}
    failed = {Path(path): message for path, message in report.failed}
    print(f"Registered custom algorithms ({len(entries)}):")
    for entry in entries:
        source = Path(entry["source_path"])
        sid = entry["short_id"]
        metadata = entry.get("metadata_snapshot") or {}
        display = metadata.get("display_name", sid)
        if sid in loaded:
            status = "loaded"
        elif source in pending:
            status = "approval required"
        elif source in failed:
            status = "unavailable / failed"
        else:
            status = "not loaded"
        print(f"  {sid} - {display} [{status}]")
        print(f"    Source: {source}")
        if source in pending:
            print(f"    {pending[source]}")
            print(f'    Approve with: wds-optimize plugins trust "{source}"')
        if source in failed:
            print(f"    {failed[source]}")

    for warning in report.warnings:
        print(f"Warning: {warning}")
    return EXIT_OK


def _confirm_plugin_trust(path: Path, assume_yes: bool) -> bool:
    """Ask the user to approve this exact plugin file revision."""
    print(f"\nPlugin file: {path}")
    print("A plugin is Python code. It runs in a separate, limited process, "
          "but still has your account's permissions. Only approve source "
          "code you have reviewed and trust.")
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print("Not approved: this is a non-interactive session. Re-run "
              "with --yes to approve.", file=sys.stderr)
        return False
    answer = input("Approve and enable this exact source revision? [y/N] ")
    return answer.strip().lower() in ("y", "yes")


def cmd_plugins_trust(args) -> int:
    """Approve a registered plugin's exact current source revision."""
    path = Path(args.path).expanduser().resolve()
    if not path.is_file():
        print(f"Error: source file not found: {path}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    if not _confirm_plugin_trust(path, args.yes):
        return EXIT_INVALID_INPUT
    result = approve_registered_plugin(path, verbose=True)
    if result.status == "loaded":
        print(f"Approved and loaded {result.short_id!r}")
        return EXIT_OK
    print(f"{result.status.capitalize()}: {result.error}", file=sys.stderr)
    return (EXIT_INVALID_INPUT if result.status in ("skipped", "pending")
            else EXIT_UNEXPECTED)


def cmd_plugins_load(args) -> int:
    """Inspect and register a plugin at its original path; do not approve it."""
    source = Path(args.path).expanduser().resolve()
    if not source.is_file():
        print(f"Error: source file not found: {source}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    result = register_plugin(
        source, verbose=True,
        allow_inspection_execution=args.allow_inspection_execution)
    if result.status == "needs_inspection_consent":
        print(result.error, file=sys.stderr)
        print("Nothing was executed. To run its top-level code in the Worker "
              "for inspection only, add --allow-inspection-execution.",
              file=sys.stderr)
        return EXIT_INVALID_INPUT
    if result.status == "loaded":
        print(f"Registered and loaded {result.short_id!r} from {source}")
        print("An existing approval for this exact SHA-256 was reused.")
        return EXIT_OK
    if result.status == "pending":
        print(f"Registered {result.short_id!r} from {source}")
        print("The source file was not copied or modified.")
        print("Execution is still disabled. Review and approve it with:")
        print(f'  wds-optimize plugins trust "{source}"')
        return EXIT_OK
    print(f"{result.status.capitalize()}: {result.error}", file=sys.stderr)
    return EXIT_INVALID_INPUT if result.status == "skipped" else EXIT_UNEXPECTED


def cmd_plugins_remove(args) -> int:
    """Remove a custom registration without deleting its source file."""
    source = Path(args.path).expanduser().resolve()
    try:
        removed = remove_registered_plugin(source)
    except Exception as exc:
        print(f"Plugin registry error: {exc}", file=sys.stderr)
        return EXIT_UNEXPECTED
    if not removed:
        print(f"Not registered: {source}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    print(f"Unregistered {source}; the source file was left untouched.")
    return EXIT_OK


#  Subcommand: sensitivity
# ---------------------------------------------------------------------------

def cmd_sensitivity(args) -> int:
    """Run a batch sensitivity analysis from the CLI."""
    from wds_optimizer.sensitivity.batch import (
        PlanRow, run_batch_sweep, validate_plan,
    )
    from wds_optimizer.sensitivity.config import (
        build_sensitivity_parameters, normalize_param_name,
        parse_sensitivity_values,
    )
    from wds_optimizer.reporting.sensitivity import (
        batch_report_markdown, batch_report_csv,
    )
    from wds_optimizer.api import build_problem
    from wds_optimizer.algorithms.config import build_algorithm_config

    try:
        if not args.sweep:
            raise ValueError("at least one --sweep is required")
        if not args.algo:
            raise ValueError("at least one --algo is required")

        catalog = build_sensitivity_parameters()
        rows = []
        for spec in args.sweep:
            if "=" not in spec:
                raise ValueError(
                    f"--sweep must be PARAM=V1,V2,... (got {spec!r})"
                )
            param, raw_vals = spec.split("=", 1)
            param = param.strip()
            values = parse_sensitivity_values(raw_vals)

            owning = catalog.get(
                normalize_param_name(param), {}
            ).get("algorithm")
            if owning:
                if owning not in args.algo:
                    raise ValueError(
                        f"Parameter {param!r} belongs to {owning!r}, "
                        f"but --algo is {args.algo}."
                    )
                rows.append(PlanRow(
                    param=param, algorithm=owning, values=values,
                ))
            else:
                for algo in args.algo:
                    rows.append(PlanRow(
                        param=param, algorithm=algo, values=values,
                    ))

        validate_plan(rows)

        # Build problem
        units_dict = _detect_display_units(args.inp)
        constraints = _constraints_from_args(args, units_dict)
        problem, units, wn = build_problem(
            inp_path=args.inp,
            d_path=args.d,
            cost_path=args.cost,
            diam_unit=args.diam_unit,
            constraints=constraints,
            fixed_pipes=args.fixed or "",
        )

        base_cfg = build_algorithm_config(
            NS=args.ns, MaxGen=args.max_gen,
        )
        base_cfg.Seed = args.seed
        base_cfg.Cache = {}
        if args.constraint_policy:
            base_cfg.constraint_policy = args.constraint_policy

        result = run_batch_sweep(
            problem, base_cfg,
            rows=rows,
            n_runs=args.n_runs,
            experiment_seed=args.seed,
        )

        # Summary to stdout
        for pr in result.params:
            if pr.recommended_value is not None:
                print(
                    f"  {pr.param} ({pr.algorithm}): "
                    f"recommended {pr.recommended_value}  "
                    f"(mean ${pr.recommended_mean:,.0f}; {pr.reason})"
                )
            else:
                print(
                    f"  {pr.param} ({pr.algorithm}): {pr.reason}"
                )

        if args.output_dir:
            from pathlib import Path
            output_dir = Path(args.output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            for pr in result.params:
                _save_sensitivity_param_json(
                    pr, result, output_dir, args.inp,
                )
            print(f"Wrote per-param JSONs to {output_dir}")

        if args.markdown:
            from pathlib import Path
            Path(args.markdown).write_text(
                batch_report_markdown(result),
                encoding="utf-8",
            )
            print(f"Wrote {args.markdown}")

        if args.csv:
            from pathlib import Path
            Path(args.csv).write_bytes(batch_report_csv(result))
            print(f"Wrote {args.csv}")

        return EXIT_OK
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    except Exception as e:
        print(f"Unexpected error: {type(e).__name__}: {e}",
              file=sys.stderr)
        return EXIT_UNEXPECTED


def _save_sensitivity_param_json(pr, batch, output_dir, inp_path):
    """Helper: save one BatchParamResult to JSON."""
    import json
    from datetime import datetime
    from pathlib import Path
    import numpy as np

    bench = Path(inp_path).stem
    out_path = (
        output_dir / bench / pr.algorithm
        / f"{pr.param.replace('.', '_')}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def _j(v):
        if isinstance(v, (bool, int, float, str)):
            return v
        return str(v)

    data = {
        "benchmark": bench,
        "algorithm": pr.algorithm,
        "parameter": pr.param,
        "values": [_j(v) for v in pr.values],
        "n_runs": batch.n_runs,
        "experiment_seed": batch.experiment_seed,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "recommended_value": (
            _j(pr.recommended_value)
            if pr.recommended_value is not None else None
        ),
        "recommended_mean": pr.recommended_mean,
        "reason": pr.reason,
        "points": [
            {
                "value": _j(p.value),
                "status": p.status,
                "best_score": (
                    p.best_score if np.isfinite(p.best_score) else None
                ),
                "mean_score": (
                    p.mean_score if np.isfinite(p.mean_score) else None
                ),
                "std_score": (
                    p.std_score if np.isfinite(p.std_score) else None
                ),
                "feasible_pct": p.feasible_pct,
                "mean_time_s": p.mean_time,
                "error": p.error,
            }
            for p in pr.points
        ],
    }
    out_path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

# ---------------------------------------------------------------------------
#  Argument parser
# ---------------------------------------------------------------------------

def _add_common_algo_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--algo", action="append",
        choices=list_algorithms(),
        help="Algorithm(s) to run; repeat for multiple (default GA).",
    )
    p.add_argument("--n-runs", type=int, default=1,
                   help="Runs per algorithm (default 1).")
    p.add_argument("--seed", type=int, default=1,
                   help="Experiment seed (default 1).")
    p.add_argument("--ns", type=int, default=100,
                   help="Population / swarm size (default 100).")
    p.add_argument("--max-gen", type=int, default=500,
                   help="Max generations (default 500).")


def _add_constraint_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("constraints (at least one required)")
    g.add_argument("--pmin", type=float,
                   help="Enable Pmin with this value.")
    g.add_argument("--pmax", type=float,
                   help="Enable Pmax with this value.")
    g.add_argument("--vmin", type=float,
                   help="Enable Vmin with this value.")
    g.add_argument("--vmax", type=float,
                   help="Enable Vmax with this value.")
    p.add_argument(
        "--units", choices=["auto", "si"], default="auto",
        help="Units for constraint values: 'auto' (default) = the "
             "network's own units, auto-detected from the .inp; "
             "'si' = metres and m/s.",
    )
    p.add_argument("--fixed", default="",
                   help="Fixed pipe IDs, e.g. '1, 3'.")
    p.add_argument(
        "--constraint-policy",
        choices=list(CONSTRAINT_POLICIES),
        default="deb_prefers",
        help="How to compare infeasible designs during selection. "
             "deb_prefers (default) = Deb's feasibility rules; "
             "fixed_penalty_prefers = add 1e9 penalty for infeasible; "
             "simple_cost_only_prefers = ignore feasibility "
             "(diagnostic only).",
    )


def _add_output_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--output",
                   help="Write snapshot JSON to this path.")
    p.add_argument("--csv",
                   help="Write per-run CSV to this path.")
    p.add_argument("--excel",
                   help="Write Excel workbook to this path.")
    p.add_argument("--report",
                   help="Write full report ZIP to this path.")
    p.add_argument("--reference-cost", type=float,
                   help="Reference cost for success statistics (optional).")
    p.add_argument("--success-tol", type=float, default=1.0,
                   help="Success tolerance %% above reference (default 1.0).")
    p.add_argument("--quiet", action="store_true",
                   help="Suppress progress output.")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wds-optimize",
        description="Optimise water distribution system designs.",
    )
    parser.add_argument(
        "--version", action="version",
        version=f"%(prog)s {_try_version()}",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser(
        "run", help="Run an optimisation on user-supplied files.",
    )
    p_run.add_argument("--inp", required=True, help="EPANET .inp file.")
    p_run.add_argument("--d", required=True,
                       help="Diameter-options file.")
    p_run.add_argument("--cost", required=True, help="Unit-cost file.")
    p_run.add_argument(
        "--diam-unit", choices=["mm", "in"], default="mm",
        help="Unit of the values in the diameter file (default mm). "
             "If unsure, run `wds-optimize validate` first - it "
             "warns when the values look inconsistent with the "
             "network's units.",
    )
    _add_common_algo_args(p_run)
    _add_constraint_args(p_run)
    _add_output_args(p_run)
    p_run.set_defaults(func=cmd_run)

    p_val = sub.add_parser(
        "validate", help="Check input files without running.",
    )
    p_val.add_argument("--inp", required=True)
    p_val.add_argument("--d", required=True)
    p_val.add_argument("--cost", required=True)
    p_val.add_argument("--diam-unit", choices=["mm", "in"], default="mm")
    p_val.set_defaults(func=cmd_validate)

    p_info = sub.add_parser("info", help="Print environment metadata.")
    p_info.set_defaults(func=cmd_info)

    p_bench = sub.add_parser(
        "benchmark", help="Run on a built-in benchmark network.",
    )
    p_bench.add_argument("--list", action="store_true",
                         help="List available benchmarks.")
    p_bench.add_argument("--network",
                         help="Benchmark name (see --list).")
    _add_common_algo_args(p_bench)
    _add_constraint_args(p_bench)
    _add_output_args(p_bench)
    p_bench.set_defaults(func=cmd_benchmark)

    p_pl = sub.add_parser(
        "plugins", help="Manage user-installed plugins.",
    )
    pl_sub = p_pl.add_subparsers(dest="plugins_command", required=True)

    p_pl_list = pl_sub.add_parser("list", help="List plugins.")
    p_pl_list.set_defaults(func=cmd_plugins_list)

    p_pl_load = pl_sub.add_parser(
        "load", help="Inspect and register a .py file at its original path.",
    )
    p_pl_load.add_argument("path", help="Absolute or relative path to a .py file.")
    p_pl_load.add_argument(
        "--allow-inspection-execution", action="store_true",
        help="If the file cannot be read statically, run its top-level code "
             "in the Worker to inspect it. Does not approve execution.",
    )
    p_pl_load.set_defaults(func=cmd_plugins_load)

    p_pl_trust = pl_sub.add_parser(
        "trust", help="Approve a registered plugin source revision.",
    )
    p_pl_trust.add_argument("path", help="Exact source path shown by plugins list.")
    p_pl_trust.add_argument("--yes", action="store_true",
                            help="Approve without asking.")
    p_pl_trust.set_defaults(func=cmd_plugins_trust)

    p_pl_remove = pl_sub.add_parser(
        "remove", help="Remove a registration without deleting its source file.",
    )
    p_pl_remove.add_argument("path", help="Exact registered source path.")
    p_pl_remove.set_defaults(func=cmd_plugins_remove)

    p_sens = sub.add_parser(
        "sensitivity",
        help="Run a batch sensitivity analysis.",
    )
    p_sens.add_argument("--inp", required=True)
    p_sens.add_argument("--d", required=True)
    p_sens.add_argument("--cost", required=True)
    p_sens.add_argument("--diam-unit", choices=["mm", "in"], default="mm")
    # NOTE: do not call _add_common_algo_args here — it adds --n-runs
    # with default=1, which conflicts with our --n-runs default=3 and
    # also with our --sweep flag.  We define the algorithm-related
    # flags explicitly with sensitivity-appropriate defaults.
    p_sens.add_argument(
        "--algo", action="append", choices=list_algorithms(),
        help="Algorithm(s) to analyze; repeat for multiple.",
    )
    p_sens.add_argument("--seed", type=int, default=42,
                        help="Experiment seed (default 42).")
    p_sens.add_argument("--ns", type=int, default=100,
                        help="Population / swarm size (default 100).")
    p_sens.add_argument("--max-gen", type=int, default=500,
                        help="Max generations (default 500).")
    p_sens.add_argument(
        "--n-runs", type=int, default=3,
        help="Runs per point (default 3).  Use >= 5 for reliable "
             "statistics.",
    )
    _add_constraint_args(p_sens)
    p_sens.add_argument(
        "--sweep", action="append", required=True,
        help="PARAM=V1,V2,... (repeatable).  "
             "Examples: --sweep 'GA.ga_pc=0.6,0.7,0.8,0.9' "
             "--sweep 'Pmin=25,30,35'",
    )
    p_sens.add_argument(
        "--output-dir", default=None,
        help="Write per-parameter JSONs under this directory (optional).",
    )
    p_sens.add_argument(
        "--markdown", default=None,
        help="Write a markdown report to this path (optional).",
    )
    p_sens.add_argument(
        "--csv", default=None,
        help="Write a CSV report to this path (optional).",
    )
    p_sens.set_defaults(func=cmd_sensitivity)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # Restore only explicitly registered and hash-approved plugin sources
    # before building the parser. The legacy plugins directory is ignored.
    try:
        report = restore_registered_plugins(verbose=False)
        for warning in report.warnings:
            print(f"[plugins] {warning}", file=sys.stderr)
    except Exception as e:
        print(f"[plugins] registry restore error: {e}", file=sys.stderr)

    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as e:
        return int(e.code) if e.code is not None else EXIT_OK
    except KeyboardInterrupt:
        # Safety net: any code path that does not catch Ctrl+C itself
        # (e.g. a future subcommand) still exits cleanly with code 4
        # instead of dumping a traceback.
        print("\nCancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    except Exception as e:
        print(f"Unexpected error: {type(e).__name__}: {e}",
              file=sys.stderr)
        return EXIT_UNEXPECTED


if __name__ == "__main__":
    sys.exit(main())