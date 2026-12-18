"""Print-readable figure of audit results: one panel per model,
rows = classes, columns = layers, each cell labelled with outcome and
alignment so nothing depends on colour or hover."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import re

import pandas as pd

COLORS = {
    "consistent": "#7FB2E5",
    "incomplete": "#FAC775",
    "mixed": "#B5D4F4",
    "suspicious": "#E8875F",
    "non-selective": "#D3D1C7",
    "uninformative": "#D3D1C7",
    "no expectation": "#FFFFFF",
}


def figure(summary: pd.DataFrame, path_stem: str):
    models = list(summary["model"].unique())
    layers = sorted(summary["layer"].unique(),
                    key=lambda x: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)])
    classes = sorted(summary["class"].unique())
    w = 1.9 * len(layers) + 2.2
    ncols = min(3, len(models)); nrows = -(-len(models) // ncols)
    fig, axes = plt.subplots(nrows, ncols, figsize=(w * ncols, (0.55 * len(classes) + 1.6) * nrows),
                             squeeze=False)
    for ax in axes.flat[len(models):]:
        ax.axis("off")
    for ax, m in zip(axes.flat, models):
        sub = summary[summary["model"] == m].set_index(["class", "layer"])
        for i, c in enumerate(classes):
            for j, l in enumerate(layers):
                if (c, l) not in sub.index:
                    continue
                r = sub.loc[(c, l)]
                ax.add_patch(plt.Rectangle((j, i), 1, 1, facecolor=COLORS.get(r["outcome"], "#fff"),
                                           edgecolor="#444441", linewidth=0.5))
                a = "" if pd.isna(r["alignment"]) else f"\nalign {r['alignment']:.2f}"
                miss = [col[len("sensitive_to_own_"):] for col in r.index
                        if col.startswith("sensitive_to_own_") and str(r.get(col)) == "False"]
                if miss:
                    a += "\nown " + " & ".join(miss) + ": not sensitive"
                ax.text(j + 0.5, i + 0.5, f"{r['outcome']}{a}", ha="center", va="center", fontsize=8)
        ax.set_xlim(0, len(layers)); ax.set_ylim(len(classes), 0)
        ax.set_xticks([j + 0.5 for j in range(len(layers))]); ax.set_xticklabels(layers, fontsize=9)
        ax.set_yticks([i + 0.5 for i in range(len(classes))]); ax.set_yticklabels(classes, fontsize=9)
        ax.tick_params(length=0)
        for s in ax.spines.values():
            s.set_visible(False)
        ax.set_title(f"Class-level explanations vs ontology: {m}", fontsize=10)
    fig.tight_layout()
    fig.savefig(path_stem + ".png", dpi=200)
    fig.savefig(path_stem + ".pdf")
    plt.close(fig)
