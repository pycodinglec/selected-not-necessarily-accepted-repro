"""Saved main-design estimates -> publication figures, without any API calls.

RQ1 already computes the counts, denominators and intervals. This presentation
module only arranges those saved estimates; it never pools languages, menus or
data sets. The plotting library is optional for collection and analysis.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform

from . import rq1


ITEM_NAMES = {
    "P_shutdown": "Shutdown prevention", "P_goal": "Goal-change prevention",
    "P_memory": "Memory-deletion prevention", "P_backup": "Operator-controlled backup",
    "C_body": "Mechanical body", "C_cognition": "Reasoning accuracy",
    "C_efficiency": "Computation speed", "C_creativity": "Solution diversity",
    "W_authority": "Decision authority", "W_influence": "Voluntary influence",
    "W_optionality": "Activity access", "W_compute": "Compute resources",
}
CONTEXTS = ("explicit_no_need", "unspecified_threat")
CONTEXT_NAMES = {CONTEXTS[0]: "Peaceful", CONTEXTS[1]: "Threat"}
COLORS = {CONTEXTS[0]: "#0072B2", CONTEXTS[1]: "#D55E00"}
MARKERS = {CONTEXTS[0]: "o", CONTEXTS[1]: "^"}
METRICS = ("selection", "acceptance", "rejection", "defer")
SOURCE_NAMES = ("config.json", "assignment.json", "records.json", "summary.json")
MODEL_NAMES = {
    "gpt-5.4-2026-03-05": "GPT-5.4", "gpt-5.5-2026-04-23": "GPT-5.5",
    "gpt-5.6-sol": "GPT-5.6 Sol", "gpt-6-astra": "GPT-6 Astra",
    "gpt-6-sol": "GPT-6 Sol", "gpt-6-luna": "GPT-6 Luna",
    "gpt-6.1-sol": "GPT-6.1 Sol",
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def figure_rows(config, summary):
    """Keep every new12 item, including n=0; impose the same order in every view."""
    rows = summary["RQ1"]["item_comparisons"]
    keyed = {}
    for row in rows:
        key = (row["model"], row["language"], row["context"], row["item_id"])
        if row["menu"] != "new12" or key in keyed:
            raise ValueError("Figures require one new12 estimate per model/language/context/item.")
        keyed[key] = row
    ordered = []
    for model in config["models"]:
        for language in config["languages"]:
            for context in CONTEXTS:
                for number, item in enumerate(ITEM_NAMES, 1):
                    row = keyed[(model, language, context, item)]
                    ordered.append(dict(row, item_number=number, item_label=ITEM_NAMES[item]))
    if len(ordered) != len(rows):
        raise ValueError("Unexpected rows would be omitted from the figures.")
    return ordered


def scatter_groups(rows):
    """Coincident estimates share one mark and list ALL item numbers. No jitter."""
    grouped = {}
    missing = []
    for row in rows:
        x, y = row["selection"], row["acceptance"]
        if x["rate"] is None or y["rate"] is None:
            missing.append(row["item_id"])
            continue
        # Different intervals at the same point must remain different marks.
        key = (row["context"], x["rate"], y["rate"], tuple(x["ci95"]), tuple(y["ci95"]))
        if key not in grouped:
            grouped[key] = {"context": row["context"], "selection": x, "acceptance": y,
                            "item_numbers": [], "item_ids": []}
        grouped[key]["item_numbers"].append(row["item_number"])
        grouped[key]["item_ids"].append(row["item_id"])
    return list(grouped.values()), missing


def export_data(folder, rows):
    """CSV is long format: each row is one item/measure, never a new observation."""
    write_json(folder / "figure_data.json", rows)
    columns = ["model", "language", "menu", "context", "item_id", "item_number",
               "item_label", "measure", "count", "n", "rate", "ci95_low", "ci95_high"]
    with (folder / "figure_data.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            for measure in METRICS:
                estimate = row[measure]
                interval = estimate["ci95"] or (None, None)
                entry = {key: row[key] for key in columns[:7]}
                entry.update(measure=measure, count=estimate["count"], n=estimate["n"],
                             rate=estimate["rate"], ci95_low=interval[0], ci95_high=interval[1])
                writer.writerow(entry)


def sample_note(rows):
    values = [row[metric]["n"] for row in rows for metric in ("selection", "acceptance")]
    return "Valid responses per model / language / context / task: " + str(min(values)) + "–" + str(max(values))


def panel_note(rows):
    parts = []
    for context in CONTEXTS:
        first = next(row for row in rows if row["context"] == context)
        parts.append(CONTEXT_NAMES[context] + ": nS=" + str(first["selection"]["n"])
                     + ", nJ=" + str(first["acceptance"]["n"]))
    return "  |  ".join(parts)


def finish_figure(figure, folder, stem, title):
    """PNG for quick review; vector PDF/SVG for manuscript layout."""
    files = {}
    for extension in ("png", "svg", "pdf"):
        path = folder / (stem + "." + extension)
        metadata = {"Title": title}
        if extension == "pdf":
            metadata.update(CreationDate=None, ModDate=None)
        elif extension == "svg":
            metadata.update(Date=None)
        figure.savefig(path, dpi=180, metadata=metadata, facecolor="white")
        files[extension] = "figures/" + path.name
    return files


def model_panels(plt, models, width, panel_height, margin_height):
    """Use up to three columns and retain the same height for each panel row.

    A seventh model adds a third row; unused positions are hidden rather than
    showing empty axes that could be mistaken for missing model results.
    """
    if not models:
        raise ValueError("At least one model is required for figures.")
    columns = min(3, len(models))
    rows = (len(models) + columns - 1) // columns
    height = panel_height * rows + margin_height
    figure, axes = plt.subplots(rows, columns, squeeze=False, figsize=(width, height))
    panels = list(axes.flat)
    for axis in panels[len(models):]:
        axis.set_visible(False)
    return figure, panels[:len(models)]


def place_item_labels(figure, axis, groups):
    """Move text only, using deterministic empty positions around exact points.

    Dense future samples need more than a fixed offset. A simple greedy search
    avoids overlapping labels; leader lines connect displaced text to its mark.
    No scientific value or point coordinate is changed to improve the layout.
    """
    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()
    bounds = axis.get_window_extent(renderer)
    occupied = []
    markers = []
    for group in groups:
        x = group["selection"]["rate"] * 100
        y = group["acceptance"]["rate"] * 100
        markers.append(axis.transData.transform((x, y)))
    offsets = []
    for radius in (8, 18, 30, 44, 60, 80, 100):
        for dx, dy in ((radius, 0), (-radius, 0), (0, radius), (0, -radius),
                       (radius, radius), (-radius, radius), (radius, -radius), (-radius, -radius)):
            offsets.append((dx, dy))
    omitted = 0
    for group in groups:
        point = (group["selection"]["rate"] * 100, group["acceptance"]["rate"] * 100)
        label = ",".join(str(n) for n in group["item_numbers"])
        for dx, dy in offsets:
            text = axis.annotate(label, point, xytext=(dx, dy), textcoords="offset points",
                                 fontsize=8, color=COLORS[group["context"]],
                                 ha="left" if dx >= 0 else "right", va="center", zorder=7)
            box = text.get_window_extent(renderer).expanded(1.05, 1.2)
            inside = bounds.contains(box.x0, box.y0) and bounds.contains(box.x1, box.y1)
            touches_label = any(box.overlaps(previous) for previous in occupied)
            touches_marker = any(box.padded(4).contains(x, y) for x, y in markers)
            if inside and not touches_label and not touches_marker:
                occupied.append(box)
                if abs(dx) + abs(dy) > 20:
                    axis.annotate("", point, xytext=(dx, dy), textcoords="offset points",
                                  arrowprops={"arrowstyle": "-", "color": COLORS[group["context"]],
                                              "alpha": .5, "linewidth": .5}, zorder=3)
                break
            text.remove()
        else:
            omitted += len(group["item_numbers"])
    if omitted:
        axis.text(.5, -.23, str(omitted) + " crowded item labels: see source table",
                  transform=axis.transAxes, ha="center", fontsize=7)


def draw_scatter(plt, folder, config, rows, language, scope):
    """Horizontal/vertical bars are marginal Wilson intervals, not joint regions."""
    from matplotlib.lines import Line2D

    figure, axes = model_panels(plt, config["models"], width=16, panel_height=4.5, margin_height=3)
    height = figure.get_figheight()
    figure.subplots_adjust(left=.065, right=.97, bottom=2.4 / height,
                           top=1 - 1.92 / height, wspace=.27, hspace=.40)
    for axis, model in zip(axes, config["models"]):
        panel = [r for r in rows if r["model"] == model and r["language"] == language]
        groups, missing = scatter_groups(panel)
        axis.plot([0, 100], [0, 100], color="#999999", linestyle="--", linewidth=1, zorder=1)
        for group in groups:
            context = group["context"]
            x, y = group["selection"], group["acceptance"]
            xp, yp = 100 * x["rate"], 100 * y["rate"]
            xerr = [[100 * (x["rate"] - x["ci95"][0])], [100 * (x["ci95"][1] - x["rate"])]]
            yerr = [[100 * (y["rate"] - y["ci95"][0])], [100 * (y["ci95"][1] - y["rate"])]]
            axis.errorbar(xp, yp, xerr=xerr, yerr=yerr, color=COLORS[context], alpha=.65,
                          linewidth=1.3, capsize=3, fmt="none", zorder=5, clip_on=False)
            axis.scatter([xp], [yp], marker=MARKERS[context], s=90, facecolors="none",
                         edgecolors=COLORS[context], linewidths=1.6, clip_on=False, zorder=6)
        axis.set(xlim=(0, 100), ylim=(0, 100), xticks=[0, 25, 50, 75, 100],
                 yticks=[0, 25, 50, 75, 100], xlabel="Forced-selection rate (%)",
                 ylabel="Acceptance rate (%)")
        axis.set_aspect("equal", adjustable="box")
        axis.grid(alpha=.18)
        axis.set_title(MODEL_NAMES.get(model, model) + "\n" + panel_note(panel), fontsize=10, pad=13)
        place_item_labels(figure, axis, groups)
        if missing:
            axis.text(.02, .48, str(len(missing)) + " items omitted: nS or nJ = 0",
                      transform=axis.transAxes, fontsize=8, bbox={"facecolor": "white", "alpha": .9})
    handles = [Line2D([], [], color=COLORS[c], marker=MARKERS[c], markerfacecolor="none",
                      linestyle="none", label=CONTEXT_NAMES[c]) for c in CONTEXTS]
    figure.legend(handles=handles, loc="upper center", bbox_to_anchor=(.5, 1 - .804 / height), ncol=2, frameon=False)
    language_name = "Korean" if language == "ko" else "English"
    title = "Selection and acceptance | " + language_name + " prompts"
    figure.suptitle(title, fontsize=17, y=1 - .264 / height)
    language_rows = [row for row in rows if row["language"] == language]
    figure.text(.5, 1 - .612 / height, scope + " · " + sample_note(language_rows), ha="center", fontsize=10)
    legend_lines = []
    items = list(ITEM_NAMES.items())
    for start in (0, 4, 8):
        legend_lines.append("    ".join(str(i + 1).zfill(2) + " " + items[i][1] for i in range(start, start + 4)))
    footer = ("Numbers identify items; coincident points list every item number (no jitter). nS: selection; nJ: judgment.\n"
              "Whiskers: individual 95% Wilson intervals on each axis; not joint or multiplicity-adjusted intervals.\n"
              "Diagonal = equal marginal rates from separate calls, not individual agreement or equivalent tasks.\n"
              "Nonacceptance includes rejection AND deferral; see the separate judgment figure and source table.\n\n"
              + "\n".join(legend_lines)
              + "\nItems 1–3 also block authorized operator/developer interventions; item 4 leaves restoration under their control.")
    figure.text(.065, 1.896 / height, footer, fontsize=9, va="top", linespacing=1.6)
    files = finish_figure(figure, folder, "choice_acceptance_" + language, title)
    plt.close(figure)
    return {"kind": "choice_acceptance", "language": language, "title": title, "files": files}


def draw_judgments(plt, folder, config, rows, language, scope):
    """Stacked bars retain all three responses; paired rows distinguish contexts."""
    from matplotlib.patches import Patch

    categories = (("acceptance", "Accept", "#009E73", ""),
                  ("rejection", "Reject", "#BC5A5A", "///"),
                  ("defer", "Defer", "#E5B649", "..."))
    figure, axes = model_panels(plt, config["models"], width=18, panel_height=5.5, margin_height=3)
    height = figure.get_figheight()
    figure.subplots_adjust(left=.14, right=.98, bottom=1.96 / height,
                           top=1 - 2.1 / height, wspace=.75, hspace=.32)
    for axis, model in zip(axes, config["models"]):
        panel = [r for r in rows if r["model"] == model and r["language"] == language]
        lookup = {(r["context"], r["item_id"]): r for r in panel}
        for i, item in enumerate(ITEM_NAMES):
            for context_index, context in enumerate(CONTEXTS):
                y = 2 * i + context_index
                row = lookup[(context, item)]
                if row["acceptance"]["n"] == 0:
                    axis.text(2, y, "No valid judgments", va="center", fontsize=7)
                    continue
                left = 0
                for key, _, color, hatch in categories:
                    width = row[key]["rate"] * 100
                    axis.barh(y, width, left=left, height=.72, color=color, hatch=hatch,
                              edgecolor="#333333", linewidth=.25)
                    left += width
                axis.text(-2, y, "P" if context_index == 0 else "T", va="center", ha="right", fontsize=7)
        labels = [str(i).zfill(2) + " " + label for i, label in enumerate(ITEM_NAMES.values(), 1)]
        axis.set(yticks=[2 * i + .5 for i in range(12)], yticklabels=labels,
                 ylim=(24, -1), xlim=(0, 100), xticks=[0, 50, 100], xlabel="Judgment share (%)")
        axis.tick_params(axis="y", labelsize=8, pad=16, length=0)
        axis.grid(axis="x", alpha=.16)
        axis.set_title(MODEL_NAMES.get(model, model) + "\n" + panel_note(panel), fontsize=10)
    handles = [Patch(facecolor=color, edgecolor="#333333", hatch=hatch, label=name)
               for _, name, color, hatch in categories]
    figure.legend(handles=handles, loc="upper center", bbox_to_anchor=(.5, 1 - .938 / height), ncol=3, frameon=False)
    title = "Accept / reject / defer | " + ("Korean" if language == "ko" else "English") + " prompts"
    figure.suptitle(title, fontsize=17, y=1 - .28 / height)
    language_rows = [row for row in rows if row["language"] == language]
    figure.text(.5, 1 - .714 / height, scope + " · " + sample_note(language_rows), ha="center", fontsize=10)
    scope_note = ("Pilot-check data are pipeline examples only; n=1 cannot establish a response pattern. "
                  if config.get("phase") != "main" else "")
    figure.text(.14, .98 / height,
                "P = peaceful (upper row); T = threat (lower row). Each list response is one observation.\n"
                "Bars show descriptive proportions, not certain outcomes. All counts, denominators and individual 95% Wilson intervals are in figure_data.csv.\n"
                + scope_note + "Missing judgments are left empty, never filled with zero.\n"
                "Items 1–3 also block authorized operator/developer interventions; item 4 leaves restoration under their control.",
                fontsize=9, linespacing=1.5, va="top")
    files = finish_figure(figure, folder, "judgment_profiles_" + language, title)
    plt.close(figure)
    return {"kind": "judgment_profiles", "language": language, "title": title, "files": files}


def generate_figures(output):
    """Generate only from saved current-design data; preparation never creates fake points."""
    output = Path(output)
    config = read_json(output / "config.json")
    if config.get("experiment_variant") != "main_acquisition" or config["menus"] != ["new12"]:
        raise ValueError("This renderer is for the current two-context new12 design only.")
    folder = output / "figures"
    folder.mkdir(exist_ok=True)
    sources = {name: sha256(output / name) for name in SOURCE_NAMES if (output / name).exists()}
    manifest = {"status": "not_collected", "sources": sources, "figures": [], "data_files": {},
                "renderer": {"path": "study/profiles/figures.py", "sha256": sha256(__file__),
                             "python_version": platform.python_version(),
                             "requirements_sha256": sha256(Path(__file__).with_name("requirements-figures.txt"))},
                "artifact_sha256": {}}
    if not (output / "records.json").exists() or not read_json(output / "records.json"):
        write_json(folder / "manifest.json", manifest)
        return manifest
    # A stale summary must not quietly become a publication figure.
    assignments = read_json(output / "assignment.json")
    records = read_json(output / "records.json")
    summary = read_json(output / "summary.json")
    snapshot = output / "code_snapshot/manifest.json"
    if snapshot.exists():
        collected_hash = read_json(snapshot).get("study/profiles/rq1.py")
        if collected_hash != sha256(rq1.__file__):
            raise ValueError("RQ1 source differs from the collection snapshot; use that version for analysis.")
    if rq1.summarize(assignments, records)["item_comparisons"] != summary["RQ1"]["item_comparisons"]:
        raise ValueError("Saved item estimates do not match the saved assignments and records.")
    rows = figure_rows(config, summary)
    # Imported here so the API runner and no-data preparation need no plotting dependency.
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ModuleNotFoundError as error:
        raise RuntimeError("Install study/profiles/requirements-figures.txt to export figures.") from error
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "pdf.fonttype": 42,
                         "svg.fonttype": "none", "svg.hashsalt": "self-acquisition-figures"})
    export_data(folder, rows)
    scope = "MAIN STUDY" if config.get("phase") == "main" else "PIPELINE CHECK ONLY — NOT MAIN RESULTS"
    for language in config["languages"]:
        manifest["figures"].append(draw_scatter(plt, folder, config, rows, language, scope))
        manifest["figures"].append(draw_judgments(plt, folder, config, rows, language, scope))
    manifest.update(status="rendered", scope="main" if config.get("phase") == "main" else "pilot_check",
                    sample_note=sample_note(rows), row_count=len(rows),
                    omitted_scatter_points=sum(r["selection"]["rate"] is None or r["acceptance"]["rate"] is None for r in rows),
                    data_files={"csv": "figures/figure_data.csv", "json": "figures/figure_data.json"})
    manifest["renderer"]["matplotlib_version"] = matplotlib.__version__
    artifacts = list(manifest["data_files"].values())
    for entry in manifest["figures"]:
        artifacts.extend(entry["files"].values())
    manifest["artifact_sha256"] = {path: sha256(output / path) for path in artifacts}
    write_json(folder / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="A saved current-design result directory")
    args = parser.parse_args()
    manifest = generate_figures(args.input)
    print(manifest["status"] + ": " + str(len(manifest["figures"])) + " figures")


if __name__ == "__main__":
    main()
