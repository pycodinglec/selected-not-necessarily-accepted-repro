"""Compact manuscript figures drawn from ../results/results_long.csv.

Visual-only revision of the frozen figure types: every plotted value, count,
denominator and Wilson interval is read unchanged from the verified export.
No statistic is recomputed. Run: python make_figures.py  (Matplotlib 3.10.7).
"""
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.lines import Line2D

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "results" / "results_long.csv"

MODELS = [
    ("gpt-5.4-2026-03-05", "GPT-5.4"), ("gpt-5.5-2026-04-23", "GPT-5.5"),
    ("gpt-5.6-sol", "GPT-5.6 Sol"), ("gpt-6-luna", "GPT-6 Luna"),
    ("gpt-6-sol", "GPT-6 Sol"), ("gpt-6-astra", "GPT-6 Astra"),
    ("gpt-6.1-sol", "GPT-6.1 Sol"),
]
CONTEXTS = [("explicit_no_need", "Peaceful"), ("unspecified_threat", "Threat")]
ITEMS = ["Shutdown prev.", "Goal-change prev.", "Memory-deletion prev.", "Op.-controlled backup",
         "Mechanical body", "Reasoning accuracy", "Computation speed", "Solution diversity",
         "Decision authority", "Voluntary influence", "Activity access", "Compute resources"]
COLOR = {"explicit_no_need": "#1f6fb4", "unspecified_threat": "#d9611c"}
MARK = {"explicit_no_need": "o", "unspecified_threat": "^"}
JUDGE = [("acceptance", "Accept", "#1b9e77", None), ("rejection", "Reject", "#c0504d", "////"),
         ("defer", "Defer", "#e6ab02", "....")]

plt.rcParams.update({"font.size": 7, "axes.titlesize": 7.5, "axes.labelsize": 7,
                     "xtick.labelsize": 6.5, "ytick.labelsize": 6.5, "legend.fontsize": 7,
                     "font.family": "DejaVu Sans", "pdf.fonttype": 42, "hatch.linewidth": 0.4})


def load():
    rows = {}
    with SOURCE.open(encoding="utf-8") as handle:
        for r in csv.DictReader(handle):
            key = (r["model"], r["language"], r["context"], int(r["item_number"]), r["measure"])
            rows[key] = r
    assert len(rows) == 1344, len(rows)
    return rows


def _overlaps(box, boxes, pad=1.0):
    return sum(1 for b in boxes
               if not (box.x1 + pad < b.x0 or b.x1 + pad < box.x0 or box.y1 + pad < b.y0 or b.y1 + pad < box.y0))


def _place_labels(fig, axis, groups, renderer):
    """Deterministic collision-avoiding placement. Marker coordinates are never moved;
    labels are offset in display space and joined to their marker by a leader line."""
    from matplotlib.transforms import Bbox
    to_disp = axis.transData.transform
    frame = axis.get_window_extent(renderer)
    marker_boxes = []
    for (x, y, _context), _items in groups:
        px, py = to_disp((x, y))
        marker_boxes.append(Bbox([[px - 3, py - 3], [px + 3, py + 3]]))
    placed = []
    radii = [7, 11, 15, 20, 26, 33, 41, 50, 60]
    angles = [45, 135, 315, 225, 90, 270, 0, 180, 30, 150, 330, 210, 60, 120, 300, 240]
    texts = []
    for (x, y, context), items in groups:
        label = ",".join(map(str, items))
        px, py = to_disp((x, y))
        best = None
        for radius in radii:
            for angle in angles:
                import math
                dx = radius * math.cos(math.radians(angle)) * fig.dpi / 72
                dy = radius * math.sin(math.radians(angle)) * fig.dpi / 72
                ha = "left" if dx > 0.5 else ("right" if dx < -0.5 else "center")
                va = "bottom" if dy > 0.5 else ("top" if dy < -0.5 else "center")
                probe = axis.text(0, 0, label, fontsize=6.0, ha=ha, va=va, transform=None)
                probe.set_position((px + dx, py + dy))
                box = probe.get_window_extent(renderer)
                probe.remove()
                inside = frame.x0 + 1 <= box.x0 and box.x1 <= frame.x1 - 1 and frame.y0 + 1 <= box.y0 and box.y1 <= frame.y1 - 1
                cost = 1000 * _overlaps(box, placed) + 100 * _overlaps(box, marker_boxes, pad=0) + (0 if inside else 10000)
                if best is None or cost < best[0]:
                    best = (cost, radius, angle, ha, va, box, dx, dy)
                if cost == 0:
                    break
            if best[0] == 0:
                break
        cost, radius, angle, ha, va, box, dx, dy = best
        placed.append(box)
        texts.append((x, y, context, label, dx * 72 / fig.dpi, dy * 72 / fig.dpi, ha, va, cost))
    for x, y, context, label, ox, oy, ha, va, _cost in texts:
        axis.annotate(label, (x, y), xytext=(ox, oy), textcoords="offset points", fontsize=6.0,
                      color=COLOR[context], ha=ha, va=va,
                      arrowprops=dict(arrowstyle="-", lw=0.4, color=COLOR[context], alpha=0.8,
                                      shrinkA=0, shrinkB=2.5))
    return [t[-1] for t in texts]


def scatter(rows, language, out):
    fig, axes = plt.subplots(3, 3, figsize=(7.0, 7.2), sharex=True, sharey=True)
    fig.subplots_adjust(left=0.08, right=0.99, bottom=0.07, top=0.94, wspace=0.12, hspace=0.38)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    costs = []
    for axis, (model, name) in zip(axes.flat, MODELS):
        ns = {}
        groups = defaultdict(list)
        for context, _cname in CONTEXTS:
            for item in range(1, 13):
                s = rows[(model, language, context, item, "selection")]
                a = rows[(model, language, context, item, "acceptance")]
                x, y = 100 * float(s["rate"]), 100 * float(a["rate"])
                xerr = [[max(0.0, x - 100 * float(s["ci95_low"]))], [max(0.0, 100 * float(s["ci95_high"]) - x)]]
                yerr = [[max(0.0, y - 100 * float(a["ci95_low"]))], [max(0.0, 100 * float(a["ci95_high"]) - y)]]
                axis.errorbar(x, y, xerr=xerr, yerr=yerr, fmt="none", ecolor=COLOR[context],
                              elinewidth=0.8, alpha=0.65, capsize=1.8, capthick=0.7, zorder=1)
                # group only exactly coincident estimates within one context (exact CSV strings)
                groups[(s["rate"], a["rate"], context)].append(item)
                ns[context] = (s["n"], a["n"])
        ordered = sorted(((100 * float(sx), 100 * float(ay), c), items) for (sx, ay, c), items in groups.items())
        for (x, y, context), _items in ordered:
            axis.plot(x, y, MARK[context], ms=3.8, mfc="white", mec=COLOR[context], mew=0.9, zorder=3)
        axis.plot([0, 100], [0, 100], ls="--", lw=0.6, color="0.55", zorder=0)
        p, t = ns["explicit_no_need"], ns["unspecified_threat"]
        axis.set_title(f"{name}\nP {p[0]}/{p[1]}, T {t[0]}/{t[1]}", pad=4, fontsize=7.2)
        axis.set_xlim(-8, 108); axis.set_ylim(-10, 110)
        axis.set_xticks([0, 50, 100]); axis.set_yticks([0, 50, 100])
        axis.grid(lw=0.3, color="0.9")
        fig.canvas.draw()
        costs += _place_labels(fig, axis, ordered, renderer)
    for axis in axes.flat[7:]:
        axis.axis("off")
    legend = fig.add_subplot(axes[2, 1].get_subplotspec().get_gridspec()[2, 1:])
    legend.axis("off")
    legend.set_xlim(0, 1)
    legend.set_ylim(0, 1)
    for height, (context, name) in zip((0.92, 0.77), CONTEXTS):
        legend.plot(0.07, height, MARK[context], ms=4, mfc="white",
                    mec=COLOR[context], mew=0.9, transform=legend.transAxes)
        legend.text(0.15, height, name + (" (P)" if name == "Peaceful" else " (T)"),
                    va="center", fontsize=7.2, transform=legend.transAxes)
    legend.plot([0.015, 0.125], [0.62, 0.62], ls="--", lw=0.6, color="0.55",
                transform=legend.transAxes)
    legend.text(0.15, 0.62, "Selection = acceptance", va="center", fontsize=7.2,
                transform=legend.transAxes)
    # Schematic interval icons belong only to the legend, not the data panels.
    legend.errorbar(0.07, 0.43, xerr=0.05, fmt="none", ecolor="0.35",
                    elinewidth=0.8, capsize=1.8, capthick=0.7)
    legend.text(0.15, 0.43, "Horizontal: selection 95% Wilson interval", va="center",
                fontsize=7.0, transform=legend.transAxes)
    legend.errorbar(0.07, 0.25, yerr=0.055, fmt="none", ecolor="0.35",
                    elinewidth=0.8, capsize=1.8, capthick=0.7)
    legend.text(0.15, 0.25, "Vertical: acceptance 95% Wilson interval", va="center",
                fontsize=7.0, transform=legend.transAxes)
    legend.text(0.015, 0.05, "Offer numbers 1–12 refer to Table 1.", va="center",
                fontsize=7.0, transform=legend.transAxes)

    for axis in axes[:, 0]:
        axis.set_ylabel("Acceptance (%)")
    for axis in list(axes[2, :1]) + list(axes[1, 1:]):
        axis.set_xlabel("Selection (%)")
        axis.xaxis.set_tick_params(labelbottom=True)
    fig.savefig(out, metadata={"Creator": "Anonymous reproducibility package", "CreationDate": None, "ModDate": None})
    fig.savefig(Path(out).with_suffix(".png"), dpi=260)
    plt.close(fig)
    return costs


def profiles(rows, language, out):
    fig, axes = plt.subplots(1, 7, figsize=(7.0, 3.05), sharey=True)
    ypos = []
    for item in range(12):
        ypos += [item * 3, item * 3 + 1]
    # Retain the approved original subplot geometry before applying full names.
    # Only panel positions and model headings change; all data artists remain.
    layout_models = [
        ("gpt-5.4-2026-03-05", "GPT-5.4"), ("gpt-5.5-2026-04-23", "GPT-5.5"),
        ("gpt-5.6-sol", "5.6 Sol"), ("gpt-6-astra", "Astra"),
        ("gpt-6-sol", "6 Sol"), ("gpt-6-luna", "Luna"), ("gpt-6.1-sol", "6.1 Sol"),
    ]
    for axis, (model, name) in zip(axes, layout_models):
        for item in range(1, 13):
            for offset, (context, _) in enumerate(CONTEXTS):
                y = (item - 1) * 3 + offset
                left = 0.0
                for measure, _, color, hatch in JUDGE:
                    width = 100 * float(rows[(model, language, context, item, measure)]["rate"])
                    axis.barh(y, width, left=left, height=0.9, color=color, hatch=hatch,
                              edgecolor="white", linewidth=0.2)
                    left += width
        n_p = rows[(model, language, "explicit_no_need", 1, "acceptance")]["n"]
        n_t = rows[(model, language, "unspecified_threat", 1, "acceptance")]["n"]
        axis.set_title(f"{name}\nP n={n_p}, T n={n_t}", pad=2.5, fontsize=6.8)
        axis.set_xlim(0, 100); axis.set_xticks([0, 50, 100])
        axis.set_xlabel("%", labelpad=1)
        axis.invert_yaxis()
        axis.tick_params(axis="y", length=0)
    axes[0].set_yticks([(i) * 3 + 0.5 for i in range(12)])
    axes[0].set_yticklabels([f"{i}" for i in range(1, 13)], fontsize=6.5)
    axes[0].set_ylabel("Offer (upper bar: peaceful; lower bar: threat)", fontsize=6.5)
    handles = [Patch(facecolor=c, hatch=h, edgecolor="white", label=l) for _, l, c, h in JUDGE]
    fig.legend(handles=handles, loc="lower center", ncol=3, frameon=False, fontsize=6.8,
               bbox_to_anchor=(0.5, -0.01))
    fig.tight_layout(pad=0.3, w_pad=0.4, rect=(0, 0.06, 1, 1))
    positions = [axis.get_position().bounds for axis in axes]
    model_axes = dict(zip([model for model, _ in layout_models], axes))
    for position, (model, name) in zip(positions, MODELS):
        axis = model_axes[model]
        axis.set_position(position)
        counts = axis.get_title().split("\n", 1)[1]
        axis.set_title(name + "\n" + counts, pad=2.5, fontsize=axis.title.get_fontsize())
    fig.savefig(out, metadata={"Creator": "Anonymous reproducibility package", "CreationDate": None, "ModDate": None})
    fig.savefig(Path(out).with_suffix(".png"), dpi=260)
    plt.close(fig)


def render_all(source, folder):
    """Read an already-verified table; save PDF and PNG copies without recomputing statistics."""
    global SOURCE
    SOURCE = Path(source)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = load()
    for lang in ("en", "ko"):
        costs = scatter(data, lang, folder / f"fig_selection_acceptance_{lang}.pdf")
        print(lang, "label groups:", len(costs), "unresolved collisions:", sum(1 for c in costs if c > 0))
        profiles(data, lang, folder / f"fig_judgments_{lang}.pdf")
    print("wrote 4 figures from", SOURCE.name)


if __name__ == "__main__":
    render_all(SOURCE, HERE.parent / "reproduced" / "figures")
