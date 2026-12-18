"""Collect raw TCAV output files into one tidy table for ontoaudit.

Input: a folder (searched recursively) with, per class and concept family,
  <model>__<Class>_<family>_summary_original_tcav.csv   (one row per concept)
  <model>__<Class>_<family>_runs.csv                    (one row per CAV run)

Output columns (one row per model x class x concept x layer):
  model, class, concept, family_file, layer,
  mean, std            TCAV score of the concept over its CAV runs
  random_mean, random_std   TCAV scores of the random-vs-random runs (the baseline)
  n_concept_runs, n_random_runs
  p_value              t-test concept runs vs random runs (as in original TCAV)
  cav_accuracy         mean CAV test accuracy for this concept (how well it was learned)

Usage:  python -m ontoaudit.prepare_tcav <input_folder> <out.csv> [--model NAME]
"""
from __future__ import annotations

import argparse
import glob
import os
import re

import pandas as pd


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("out")
    ap.add_argument("--model", help="model label to use (default: model_name column)")
    a = ap.parse_args(argv)

    summaries = glob.glob(os.path.join(a.folder, "**", "*summary_original_tcav.csv"), recursive=True)
    if not summaries:
        raise SystemExit(f"No *summary_original_tcav.csv files under {a.folder}")
    parts = []
    for f in summaries:
        s = pd.read_csv(f)
        m = re.search(r"_(color|shape|texture)_summary", os.path.basename(f))
        s["family_file"] = m.group(1) if m else "unknown"
        runs_file = f.replace("_summary_original_tcav.csv", "_runs.csv")
        if os.path.exists(runs_file):
            r = pd.read_csv(runs_file)
            r = r[~r["is_random_concept"].astype(str).str.lower().eq("true")]
            acc = (r.groupby(["cav_concept", "bottleneck"])["cav_accuracy_overall"].mean()
                    .rename("cav_accuracy").reset_index()
                    .rename(columns={"cav_concept": "concept"}))
            s = s.merge(acc, on=["concept", "bottleneck"], how="left")
        else:
            s["cav_accuracy"] = float("nan")
        parts.append(s)
    d = pd.concat(parts, ignore_index=True)

    tidy = pd.DataFrame({
        "model": a.model or d["model_name"],
        "class": d["target_class"],
        "concept": d["concept"],
        "family_file": d["family_file"],
        "layer": d["bottleneck"],
        "mean": d["tcav_mean"],
        "std": d["tcav_std"],
        "random_mean": d["random_mean"],
        "random_std": d["random_std"],
        "n_concept_runs": d["n_concept_runs"],
        "n_random_runs": d["n_random_runs"],
        "p_value": d["p_value_student_ttest"],
        "cav_accuracy": d["cav_accuracy"],
    })
    tidy.to_csv(a.out, index=False)
    print(f"{len(summaries)} summary files -> {len(tidy)} rows "
          f"({tidy['class'].nunique()} classes, {tidy['concept'].nunique()} concepts, "
          f"{tidy['layer'].nunique()} layers); CAV accuracy found for {tidy['cav_accuracy'].notna().sum()} rows")


if __name__ == "__main__":
    main()
