"""Reproduce every result with one command:  python -m src.run_all

Re-run only the downstream steps (e.g. after changing priority scoring):  python -m src.run_all --from 3

Order: flood detection -> analysis (sensitivity + method figures) -> exposure -> validation
       -> priority locations -> web export.
Each step is imported lazily, so a missing or broken module fails at its own step with a clear
message instead of breaking the import of the whole pipeline. Set FLOODGUARD_OUT / FLOODGUARD_WEB
to write into a scratch folder (see src/config.py).
"""
from __future__ import annotations

import argparse
import importlib
import sys
import time

import pandas as pd

from src import config

STEPS = [
    ("1/6 flood detection", "src.flood_detection"),
    ("2/6 analysis (sensitivity, figures)", "src.analysis"),
    ("3/6 exposure", "src.exposure"),
    ("4/6 validation", "src.validation"),
    ("5/6 priority locations", "src.priority"),
    ("6/6 web export", "src.export_web"),
]

HEADLINE = [
    ("likely_newly_flooded_area", "Newly flooded area"),
    ("potentially_exposed_cropland", "Potentially exposed cropland"),
    ("potentially_exposed_drivable_roads", "Exposed drivable roads (indicative)"),
    ("potentially_exposed_all_roads", "Exposed roads, all classes (indicative)"),
    ("diag_correctly_detected_flooding", "Correctly detected flooding"),
    ("diag_false_positives", "False positives"),
    ("diag_missed_flooding", "Missed flooding"),
    ("diag_correctly_non_flooded", "Correctly non-flooded"),
    ("diag_uncertain_cases", "Uncertain cases"),
]


def print_summary(timings: list[tuple[str, float]]) -> None:
    print("\nStep timings")
    for name, sec in timings:
        print(f"  {name:<40} {sec:7.1f} s")
    print(f"  {'total':<40} {sum(s for _, s in timings):7.1f} s")
    if not config.SUMMARY_METRICS.exists():
        return
    sm = pd.read_csv(config.SUMMARY_METRICS, dtype=str, keep_default_na=False).set_index("metric")
    print(f"\nHeadline results ({config.SUMMARY_METRICS})")
    for i, (metric, label) in enumerate(HEADLINE):
        if i == 4:
            print("  -- 36-point diagnostic sample (counts, not area-wide accuracy) --")
        value = sm.at[metric, "value"] if metric in sm.index else ""
        unit = sm.at[metric, "unit"] if metric in sm.index else ""
        print(f"  {label:<42} {value:>10} {unit}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="FloodGuard pipeline")
    parser.add_argument("--from", dest="start", type=int, default=1, choices=range(1, len(STEPS) + 1),
                        help="first step to run (1 = flood detection, default)")
    args = parser.parse_args(argv)
    timings = []
    for name, module in STEPS[args.start - 1:]:
        print(f"==> {name}  [{module}]", flush=True)
        t0 = time.perf_counter()
        try:
            mod = importlib.import_module(module)
        except ModuleNotFoundError as exc:
            sys.exit(f"Step '{name}' cannot run: {exc}")
        mod.run()
        timings.append((name, time.perf_counter() - t0))
    print_summary(timings)
    print(f"\nDone. Results are in {config.OUT} and {config.WEB_DATA}")


if __name__ == "__main__":
    main()
