"""Generate the Lab 07 report (large neighbourhood search) as a PDF.

The report is built as HTML with explicit A4 pages and printed to PDF by a headless
Chromium-based browser (Microsoft Edge or Google Chrome). Inputs are the files written by the
lab07 executable:

    build/lab07.exe --seed 20260404 --experiments

and, for the comparison with earlier methods, the evaluation files of assignments 2, 2.5, 3 and 6. The
plots of the best solutions are the SVG files the executable writes to evaluation/plots.

Usage: python generate_report.py [--html-only]
The browser can be chosen with the REPORT_BROWSER environment variable.
"""

from __future__ import annotations

import csv
import html
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from statistics import mean, median, quantiles

ROOT = Path(__file__).resolve().parent
EVALUATION = ROOT / "evaluation"
LAB06 = ROOT.parent / "lab-06-msls-and-ils" / "evaluation"
DATA_DIR = ROOT.parent / "problem-description" / "data"
CHECKER = DATA_DIR / "Solution checker.xlsx"
BUILD = ROOT / ".report-build"
REPORT_HTML = BUILD / "report.html"
REPORT_PDF = ROOT / "report.pdf"

AUTHORS = (("Paweł Świątek", "160301"), ("Jędrzej Szmidt", "160292"))
REPOSITORY_URL = "https://github.com/Flat-Earther/Evolutionary-Computation/tree/main/lab-07-large-neighborhood"
INSTANCES = ("TSPA", "TSPB")
RUNS = 20
SELECTED = 100
REMOVED = 30  # nodes removed by every destroy operator in the main experiment (30 % of the selected nodes)

# Best methods of the earlier assignments: (evaluation folder, method id, label).
SINGLE, MSLS, ILS = "local_search", "msls", "ils"
PREVIOUS = (
    ("lab-02-greedy-regret-heuristics", "weighted_cycle", "Greedy weighted 2-regret, cycle (assignment 2)"),
    ("lab-02,5-greedy-regret-heuristics-the-other-way", "weighted_path_reversed",
     "Greedy weighted 2-regret, path (assignment 2.5)"),
    ("lab-03-local-search", "greedy_steepest_2opt", "Steepest local search from greedy solutions (assignment 3)"),
    ("lab-06-msls-and-ils", SINGLE, "One local search (LM) from a random solution (assignment 6)"),
    ("lab-06-msls-and-ils", MSLS, "Multiple start local search, MSLS (assignment 6)"),
    ("lab-06-msls-and-ils", ILS, "Iterated local search, ILS (assignment 6)"),
)

# Destroy operators: id, name, colour (validated for all pairs: colour-vision deficiencies and contrast on
# white) and marker. The last one is the optional heuristic operator.
OPERATORS = (
    ("nodes", "random nodes", "#2a78d6", "circle"),
    ("subpath", "one subpath", "#eb6834", "square"),
    ("subpaths", "3–5 subpaths", "#00a888", "triangle"),
    ("regions", "regions around bad nodes", "#8e2c8a", "diamond"),
)
REQUIRED = ("nodes", "subpath", "subpaths")
OPTIONAL = "regions"
INK = "#191919"
GRAY = "#8a8983"
ACCENT = "#c2417f"  # removed and inserted nodes in the illustration of the operators


def version(operator: str, local_search: bool) -> str:
    return f"lns_{operator}" + ("_ls" if local_search else "")


VERSIONS = [(operator, local_search) for local_search in (True, False) for operator, *_ in OPERATORS]
NAMES = {operator: name for operator, name, *_ in OPERATORS}


# ----------------------------------------------------------------------------------- data

def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        sys.exit(f"missing {path} - run the experiments first (see the README)")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def by_method(folder: Path, name: str) -> dict[str, dict[str, dict[str, str]]]:
    return {i: {r["method_name"]: r for r in read_csv(folder / f"{i}_{name}.csv")} for i in INSTANCES}


def read_trajectories(folder: Path, inst: str) -> dict[str, list[list[tuple[float, int]]]]:
    """Trajectory of the best solution of every run: method -> runs -> points (ms, objective). The last
    point of a run is its end."""
    runs: dict[tuple[str, int], list[tuple[float, int]]] = {}
    for row in read_csv(folder / f"{inst}_trajectory.csv"):
        runs.setdefault((row["method_name"], int(row["run"])), []).append((float(row["ms"]), int(row["objective"])))
    result: dict[str, list[list[tuple[float, int]]]] = {}
    for method, run in sorted(runs):
        result.setdefault(method, []).append(runs[(method, run)])
    return result


class Data:
    def __init__(self) -> None:
        self.stats = by_method(EVALUATION, "stats")
        self.times = by_method(EVALUATION, "times")
        self.iterations = by_method(EVALUATION, "iterations")
        self.runs = {i: read_csv(EVALUATION / f"{i}_runs.csv") for i in INSTANCES}
        self.lab06_times = by_method(LAB06, "times")
        self.lab06_searches = by_method(LAB06, "ls_runs")
        self.lab06_runs = {i: read_csv(LAB06 / f"{i}_runs.csv") for i in INSTANCES}
        for folder, method, _ in PREVIOUS:
            rows = by_method(ROOT.parent / folder / "evaluation", "stats")
            for inst in INSTANCES:
                self.stats[inst][method] = rows[inst][method]
        self.trajectories = {i: read_trajectories(LAB06, i) | read_trajectories(EVALUATION, i) for i in INSTANCES}
        # (method, repair version, removed percentage) -> row
        self.experiments = {i: {(r["method_name"], r["repair"], int(r["removed_percent"])): r
                                for r in read_csv(EVALUATION / f"{i}_experiments.csv")} for i in INSTANCES}
        self.percentages = sorted({key[2] for key in self.experiments[INSTANCES[0]]})
        self.nodes = {i: load_nodes(i) for i in INSTANCES}
        self.checker = load_checker_tables()

    def value(self, inst: str, method: str, field: str = "avg") -> float:
        return float(self.stats[inst][method][field])

    def experiment(self, inst: str, method: str, repair: str, percent: int) -> float:
        return float(self.experiments[inst][(method, repair, percent)]["avg"])

    def limit(self, inst: str) -> float:
        return float(self.times[inst][version("nodes", True)]["time_limit_ms"])

    def objectives(self, inst: str, method: str) -> list[int]:
        rows = self.lab06_runs[inst] if method in (MSLS, ILS) else self.runs[inst]
        return [int(r["objective"]) for r in rows if r["method_name"] == method]

    def best_known(self, inst: str) -> int:
        """The best solution found in assignments 6 and 7."""
        return min(round(float(row["min"])) for row in self.stats[inst].values())


def load_nodes(instance: str) -> list[tuple[int, int, int]]:
    nodes = []
    for line in (DATA_DIR / "example" / f"{instance}.csv").read_text(encoding="utf-8").splitlines():
        parts = line.replace(",", ";").split(";")
        if len(parts) >= 3 and parts[0].strip():
            nodes.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return nodes


def read_route(instance: str, method_id: str) -> list[int]:
    path = EVALUATION / "results" / f"{instance}_{method_id}.csv"
    route = [int(token) for token in path.read_text(encoding="utf-8").split()]
    return route[:-1] if len(route) > 1 and route[0] == route[-1] else route


def load_checker_tables() -> dict[str, dict[int, tuple[float, float, float]]]:
    """Node table (id -> x, y, cost) of every sheet of the provided solution checker workbook,
    read from its cells A3:D202."""
    main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    tables = {}
    with zipfile.ZipFile(CHECKER) as book:
        workbook = ET.fromstring(book.read("xl/workbook.xml"))
        targets = {rel.get("Id"): rel.get("Target") for rel in ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))}
        for sheet in workbook.iter(f"{main_ns}sheet"):
            target = targets[sheet.get(f"{rel_ns}id")].lstrip("/")
            target = target if target.startswith("xl/") else "xl/" + target
            values: dict[str, float] = {}
            for cell in ET.fromstring(book.read(target)).iter(f"{main_ns}c"):
                value = cell.find(f"{main_ns}v")
                if value is not None and cell.get("t") is None:
                    values[cell.get("r")] = float(value.text)
            tables[sheet.get("name")] = {int(values[f"A{row}"]): (values[f"B{row}"], values[f"C{row}"], values[f"D{row}"])
                                         for row in range(3, 203) if f"A{row}" in values}
    return tables


def checker_objective(table: dict[int, tuple[float, float, float]], route: list[int]) -> int | None:
    """The checker sheet's computation: node costs + INT(SQRT(dx^2 + dy^2) + 0.5) for every edge of
    the closed list of 100 nodes. None if the list is not a valid solution."""
    if len(route) != 100 or len(set(route)) != 100 or any(node not in table for node in route):
        return None
    total = 0
    for index, node in enumerate(route):
        x, y, cost = table[node]
        nx, ny, _ = table[route[(index + 1) % len(route)]]
        total += int(cost) + int(math.sqrt((x - nx) ** 2 + (y - ny) ** 2) + 0.5)
    return total


# ----------------------------------------------------------------------------- formatting

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def num(value: float, decimals: int = 0) -> str:
    """Number with thin spaces between thousands."""
    return f"{value:,.{decimals}f}".replace(",", " ")


def ms(value: float | str, decimals: int = 1) -> str:
    return f"{float(value):.{decimals}f}"


def objective_cell(row: dict[str, str]) -> str:
    return f"{float(row['avg']):.2f} ({float(row['min']):.0f} – {float(row['max']):.0f})"


def both(values) -> str:
    """One value per instance, in the order TSPA / TSPB."""
    return " / ".join(values(inst) for inst in INSTANCES)


def count_text(count: int, total: int) -> str:
    return f"all {total}" if count == total else f"{count} of the {total}"


# ------------------------------------------------------------------------------- figures

def embedded_plot(inst: str, method: str, label: str) -> str:
    """The program's plot of the method's best solution (evaluation/plots), inlined. Its small
    title is dropped (the card header repeats it) and the view is cropped to the plotted area."""
    path = EVALUATION / "plots" / f"{inst}_{method}.svg"
    if not path.exists():
        sys.exit(f"missing {path} - run the lab07 experiment first (see the README)")
    svg = re.sub(r"<text\b.*?</text>\s*", "", path.read_text(encoding="utf-8"), flags=re.S)
    opening = (f'<svg class="plot" viewBox="26 26 848 848" role="img" '
               f'aria-label="{esc(inst + ": best solution of " + label)}">')
    svg, replaced = re.subn(r"<svg\b[^>]*>", lambda _: opening, svg, count=1)
    if replaced != 1:
        sys.exit(f"{path} is not an SVG plot")
    return svg.strip()


def plot_legend(nodes: list[tuple[int, int, int]]) -> str:
    """Legend of the program's plots: node colour (blue to red) and radius follow the node cost."""
    costs = [n[2] for n in nodes]
    cmin, cmax = min(costs), max(costs)
    items = []
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        color = f"rgb({round(255 * t)},{round(80 * (1 - t))},{round(255 * (1 - t))})"
        items.append(f'<span class="key"><svg width="15" height="15" viewBox="0 0 15 15"><circle cx="7.5" cy="7.5" '
                     f'r="{(4 + 8 * t) * 0.5:.2f}" fill="{color}" stroke="#222" stroke-width="0.5"/></svg>'
                     f'{round(cmin + t * (cmax - cmin))}</span>')
    return ('<div class="legend"><span>Node cost (colour and size):</span>' + "".join(items) +
            '<span class="key"><svg width="20" height="10" viewBox="0 0 20 10"><line x1="1" y1="5" x2="19" y2="5" '
            'stroke="#333333" stroke-width="1.6"/></svg>cycle (nodes off it are not selected)</span></div>')


def nice_step(span: float, ticks: int = 6) -> float:
    raw = span / ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if factor * magnitude >= raw:
            return factor * magnitude
    return 10 * magnitude


def marker(shape: str, x: float, y: float, color: str, size: float = 4.2) -> str:
    """A data marker with a white ring."""
    ring = 'stroke="#ffffff" stroke-width="1.5" paint-order="stroke"'
    if shape == "circle":
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{size}" fill="{color}" {ring}/>'
    if shape == "square":
        side = size * 1.8
        return (f'<rect x="{x - side / 2:.1f}" y="{y - side / 2:.1f}" width="{side:.1f}" height="{side:.1f}" '
                f'fill="{color}" {ring}/>')
    reach = size * 1.3
    if shape == "triangle":
        points = f"{x:.1f},{y - reach:.1f} {x + reach:.1f},{y + 0.8 * reach:.1f} {x - reach:.1f},{y + 0.8 * reach:.1f}"
    else:
        points = f"{x:.1f},{y - reach:.1f} {x + reach:.1f},{y:.1f} {x:.1f},{y + reach:.1f} {x - reach:.1f},{y:.1f}"
    return f'<polygon points="{points}" fill="{color}" {ring}/>'


def operator_legend(extra: str = "", markers: bool = True) -> str:
    items = []
    for _, name, color, shape in OPERATORS:
        symbol = marker(shape, 13, 6, color, 3.6) if markers else ""
        items.append(f'<span class="key"><svg width="26" height="12" viewBox="0 0 26 12"><line x1="1" y1="6" x2="25" '
                     f'y2="6" stroke="{color}" stroke-width="2"/>{symbol}</svg>{name}</span>')
    return f'<div class="legend"><span>Destroy operator:</span>{"".join(items)}{extra}</div>'


def line_key(color: str, label: str, width: float = 2.0) -> str:
    return (f'<span class="key"><svg width="22" height="12" viewBox="0 0 22 12"><line x1="1" y1="6" x2="21" y2="6" '
            f'stroke="{color}" stroke-width="{width}"/></svg>{label}</span>')


def read_example(inst: str) -> dict[str, dict[str, tuple[str, list[int]]]]:
    """The operators applied once to one solution: destroy operator ('' for the solution) -> item ->
    (objective, nodes)."""
    example: dict[str, dict[str, tuple[str, list[int]]]] = {}
    for row in read_csv(EVALUATION / f"{inst}_operators_example.csv"):
        example.setdefault(row["destroy"], {})[row["item"]] = (row["objective"],
                                                              [int(node) for node in row["nodes"].split()])
    return example


def operators_figure(data: Data, inst: str) -> str:
    """Every destroy operator (left) and the repair (right) applied to the same solution."""
    nodes = data.nodes[inst]
    example = read_example(inst)
    current_objective, current = example[""]["current"]
    width, height, pad = 330.0, 168.0, 7.0
    max_x, max_y = max(n[0] for n in nodes), max(n[1] for n in nodes)
    scale = min((width - 2 * pad) / max_x, (height - 2 * pad) / max_y)

    def at(node: int) -> tuple[float, float]:
        return pad + nodes[node][0] * scale, height - pad - nodes[node][1] * scale

    def line(a: int, b: int, style: str) -> str:
        (xa, ya), (xb, yb) = at(a), at(b)
        return f'<line x1="{xa:.1f}" y1="{ya:.1f}" x2="{xb:.1f}" y2="{yb:.1f}" {style}/>'

    def dot(node: int, radius: float, style: str) -> str:
        x, y = at(node)
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius}" {style}/>'

    def panel(parts: list[str], label: str) -> str:
        return (f'<svg class="diagram" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{esc(label)}">'
                f'{"".join(parts)}</svg>')

    ink = f'stroke="{INK}" stroke-width="1.3"'
    old_edges = {frozenset(edge) for edge in zip(current, current[1:])}
    cells = []
    for operator, name, *_ in OPERATORS:
        item = example[version(operator, False)]
        removed, kept = item["removed"][1], item["kept"][1]
        centres = item["centres"][1] if "centres" in item else []
        repaired_objective, repaired = item["repaired"]
        kept_edges = {frozenset(edge) for edge in zip(kept, kept[1:])}
        others = [node for node in range(len(nodes)) if node not in set(current)]

        left = [line(*edge, 'stroke="#d5d4cc" stroke-width="1.1"') for edge in zip(current, current[1:])
                if frozenset(edge) not in kept_edges]
        left += [line(*edge, ink if frozenset(edge) in old_edges else f'{ink} stroke-dasharray="3 2"')
                 for edge in zip(kept, kept[1:])]
        left += [dot(node, 1.3, 'fill="#c3c2b7"') for node in others]
        left += [dot(node, 1.9, f'fill="{INK}"') for node in kept]
        left += [dot(node, 2.7, f'fill="#ffffff" stroke="{ACCENT}" stroke-width="1.4"') for node in removed]
        left += [dot(node, 3.6, f'fill="{ACCENT}" stroke="#ffffff" stroke-width="1"') for node in centres]
        for end in (kept[0], kept[-1]):
            x, y = at(end)
            left.append(f'<rect x="{x - 3.2:.1f}" y="{y - 3.2:.1f}" width="6.4" height="6.4" fill="{INK}" '
                        f'stroke="#ffffff" stroke-width="1"/>')

        inserted = [node for node in repaired[:-1] if node not in set(kept)]
        returned = len(set(inserted) & set(removed))
        right = [line(*edge, ink if frozenset(edge) in kept_edges else f'stroke="{ACCENT}" stroke-width="1.6"')
                 for edge in zip(repaired, repaired[1:])]
        right += [dot(node, 1.3, 'fill="#c3c2b7"') for node in range(len(nodes)) if node not in set(repaired)]
        right += [dot(node, 1.9, f'fill="{INK}"') for node in kept]
        right += [dot(node, 2.6, f'fill="{ACCENT}"') for node in inserted]
        optional = " (optional)" if operator == OPTIONAL else ""
        cells.append(f'<div><div class="cardhead"><b>{name[0].upper() + name[1:]}</b>{optional}: after the destroy '
                     f'operator</div>{panel(left, f"{inst}: {name}, after the destroy operator")}</div>'
                     f'<div><div class="cardhead">After the repair: f = {num(float(current_objective))} → '
                     f'{num(float(repaired_objective))}, {returned} of {len(removed)} nodes came back</div>'
                     f'{panel(right, f"{inst}: {name}, after the repair")}</div>')

    def key(symbol: str, label: str, box: int = 22) -> str:
        return f'<span class="key"><svg width="{box}" height="12" viewBox="0 0 {box} 12">{symbol}</svg>{label}</span>'

    legend = (key(f'<line x1="1" y1="6" x2="21" y2="6" {ink}/><circle cx="11" cy="6" r="2.2" fill="{INK}"/>', "kept path")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {ink} stroke-dasharray="3 2"/>', "joins the neighbours of removed nodes")
              + key(f'<rect x="3" y="2.8" width="6.4" height="6.4" fill="{INK}"/>', "its two ends (the break)", 12)
              + key(f'<circle cx="6" cy="6" r="3" fill="#ffffff" stroke="{ACCENT}" stroke-width="1.4"/>', "removed node", 12)
              + key(f'<circle cx="6" cy="6" r="3.8" fill="{ACCENT}"/>', "centre of a region", 12)
              + key('<line x1="1" y1="6" x2="21" y2="6" stroke="#d5d4cc" stroke-width="1.3"/>', "removed edge")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" stroke="{ACCENT}" stroke-width="1.6"/><circle cx="11" cy="6" '
                    f'r="2.8" fill="{ACCENT}"/>', "inserted by the repair")
              + key('<circle cx="6" cy="6" r="1.6" fill="#c3c2b7"/>', "not selected", 12))
    return f'<div class="legend">{legend}</div><div class="diagrams">{"".join(cells)}</div>'


def runs_figure(data: Data) -> str:
    """Distribution of the objective over the 20 runs of ILS and of every version of LNS."""
    width, left, right, top = 670.0, 176.0, 650.0, 22.0
    row_height, group_gap = 16.5, 17.0
    panels = []
    for inst in INSTANCES:
        groups = [("", [("ILS (assignment 6)", INK, data.objectives(inst, ILS))])]
        for local_search in (True, False):
            groups.append((f"LNS {'with' if local_search else 'without'} local search",
                           [(name, color, data.objectives(inst, version(operator, local_search)))
                            for operator, name, color, _ in OPERATORS]))
        values = [value for _, rows in groups for _, _, row_values in rows for value in row_values]
        step = nice_step(max(values) - min(values), 7)
        low, high = math.floor(min(values) / step) * step, math.ceil(max(values) / step) * step

        def x(value: float) -> float:
            return left + (right - left) * (value - low) / (high - low)

        marks = []
        y = top
        for title, rows in groups:
            if title:
                y += group_gap
                marks.append(f'<text x="0" y="{y - 4:.1f}" class="group">{title}</text>')
            for name, color, row_values in rows:
                center = y + row_height / 2
                first, middle, third = quantiles(row_values, n=4, method="inclusive")
                box = max(x(third) - x(first), 2.0)
                marks.append(f'<text x="{left - 10}" y="{center + 3.6:.1f}" text-anchor="end" class="row">{name}</text>'
                             f'<line x1="{x(min(row_values)):.1f}" y1="{center:.1f}" x2="{x(max(row_values)):.1f}" '
                             f'y2="{center:.1f}" stroke="{color}" stroke-width="1.5"/>'
                             f'<rect x="{x(first):.1f}" y="{center - 5:.1f}" width="{box:.1f}" height="10" rx="1.5" '
                             f'fill="#ffffff"/><rect x="{x(first):.1f}" y="{center - 5:.1f}" width="{box:.1f}" height="10" '
                             f'rx="1.5" fill="{color}" fill-opacity="0.38"/>'
                             f'<line x1="{x(middle):.1f}" y1="{center - 5:.1f}" x2="{x(middle):.1f}" y2="{center + 5:.1f}" '
                             f'stroke="{color}" stroke-width="2"/>'
                             f'<circle cx="{x(mean(row_values)):.1f}" cy="{center:.1f}" r="3.2" fill="{INK}" '
                             f'stroke="#ffffff" stroke-width="1.4"/>')
                y += row_height
        axis_y = y + 5
        grid = []
        tick = low
        while tick <= high + 1e-9:
            grid.append(f'<line x1="{x(tick):.1f}" y1="{top - 2}" x2="{x(tick):.1f}" y2="{axis_y:.1f}" stroke="#e1e0d9" '
                        f'stroke-width="1"/><text x="{x(tick):.1f}" y="{axis_y + 13:.1f}" text-anchor="middle" '
                        f'class="tick">{num(tick)}</text>')
            tick += step
        grid.append(f'<line x1="{left}" y1="{axis_y:.1f}" x2="{right}" y2="{axis_y:.1f}" stroke="#c3c2b7" '
                    f'stroke-width="1"/>')
        panels.append(f'<svg class="figure" viewBox="0 0 {width:.0f} {axis_y + 20:.0f}" role="img" aria-label="{inst}: '
                      f'objective of the {RUNS} runs of ILS and of every version of LNS"><text x="0" y="12" '
                      f'class="panel">{inst}</text>{"".join(grid)}{"".join(marks)}</svg>')
    legend = (f'<span class="key"><svg width="46" height="12" viewBox="0 0 46 12"><line x1="1" y1="6" x2="45" y2="6" '
              f'stroke="{GRAY}" stroke-width="1.5"/></svg>minimum to maximum</span>'
              f'<span class="key"><svg width="20" height="12" viewBox="0 0 20 12"><rect x="1" y="1" width="18" height="10" '
              f'rx="1.5" fill="{GRAY}" fill-opacity="0.45"/></svg>middle half of the runs</span>'
              f'<span class="key"><svg width="6" height="12" viewBox="0 0 6 12"><line x1="3" y1="1" x2="3" y2="11" '
              f'stroke="{GRAY}" stroke-width="2"/></svg>median</span>'
              f'<span class="key"><svg width="10" height="12" viewBox="0 0 10 12"><circle cx="5" cy="6" r="3.2" '
              f'fill="{INK}"/></svg>average</span>')
    return f'<div class="legend">{legend}</div>{"".join(panels)}'


def percentage_figure(data: Data) -> str:
    """Average objective against the percentage of removed nodes; one panel per instance and version with or
    without local search, the two panels of an instance on the same axis."""
    width, top, bottom, height = 670.0, 22.0, 150.0, 178.0
    columns = ((60.0, 336.0), (374.0, 650.0))
    percentages = data.percentages
    rows = []
    for inst in INSTANCES:
        averages = {(operator, local_search): [data.experiment(inst, version(operator, local_search), "path", p)
                                               for p in percentages] for operator, local_search in VERSIONS}
        reference = data.value(inst, ILS)
        values = [value for series in averages.values() for value in series] + [reference]
        step = nice_step(max(values) - min(values), 5)
        low, high = math.floor(min(values) / step) * step, math.ceil(max(values) / step) * step

        def y(value: float) -> float:
            return bottom - (bottom - top) * (value - low) / (high - low)

        parts = []
        for (left, right), local_search in zip(columns, (True, False)):
            def x(percent: float) -> float:
                first, last = percentages[0] - 4, percentages[-1] + 4
                return left + (right - left) * (percent - first) / (last - first)

            parts.append(f'<text x="{left}" y="12" class="panel">{inst}, {"with" if local_search else "without"} local '
                         f'search</text>')
            tick = low
            while tick <= high + 1e-9:
                label = (f'<text x="{left - 7}" y="{y(tick) + 3.4:.1f}" text-anchor="end" class="tick">{num(tick)}</text>'
                         if local_search else "")
                parts.append(f'<line x1="{left}" y1="{y(tick):.1f}" x2="{right}" y2="{y(tick):.1f}" stroke="#e1e0d9" '
                             f'stroke-width="1"/>{label}')
                tick += step
            parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#c3c2b7" stroke-width="1"/>')
            for percent in percentages:
                parts.append(f'<text x="{x(percent):.1f}" y="{bottom + 13}" text-anchor="middle" class="tick">{percent} %'
                             f'</text>')
            parts.append(f'<line x1="{left}" y1="{y(reference):.1f}" x2="{right}" y2="{y(reference):.1f}" stroke="{INK}" '
                         f'stroke-width="1.2"/>')
            lines, points = [], []
            for operator, _, color, shape in OPERATORS:
                series = averages[(operator, local_search)]
                path = " ".join(f"{x(p):.1f},{y(v):.1f}" for p, v in zip(percentages, series))
                lines.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2" '
                             f'stroke-linejoin="round"/>')
                points += [marker(shape, x(p), y(v), color, 3.6) for p, v in zip(percentages, series)]
            parts += lines + points
        rows.append(f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{inst}: average '
                    f'objective against the percentage of removed nodes">{"".join(parts)}</svg>')
    return operator_legend(line_key(INK, "ILS (average, assignment 6)", 1.2)) + "".join(rows)


# ---------------------------------------------------------------------- trajectories

TICKS_MS = (0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)
TICKS_PERCENT = (0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20)


def median_at(runs: list[list[tuple[float, int]]], times: list[float]) -> list[float]:
    """Median over the runs of the best objective found by each time (infinite while fewer than half of the
    runs have finished their first local search; a run that has ended keeps its final value)."""
    columns = []
    for run in runs:
        column, index = [], -1
        for t in times:
            while index + 1 < len(run) and run[index + 1][0] <= t:
                index += 1
            column.append(float(run[index][1]) if index >= 0 else math.inf)
        columns.append(column)
    return [median(column[k] for column in columns) for k in range(len(times))]


def median_curve(data: Data, inst: str, method: str) -> list[tuple[float, float]]:
    """The median as a step function, until the time limit."""
    runs = data.trajectories[inst][method]
    limit = data.limit(inst)
    times = sorted({t for run in runs for t, _ in run if t <= limit}) + [limit]
    return [(t, value) for t, value in zip(times, median_at(runs, times)) if math.isfinite(value)]


def overtaking_time(data: Data, inst: str, late: str, early: str) -> float:
    """Time from which the median of `late` stays below the median of `early` until the time limit (infinite
    if it is not below at the end)."""
    limit = data.limit(inst)
    runs = data.trajectories[inst]
    times = sorted({t for method in (late, early) for run in runs[method] for t, _ in run if t <= limit}) + [limit]
    pairs = list(zip(times, median_at(runs[late], times), median_at(runs[early], times)))
    overtaken = math.inf
    for t, late_value, early_value in reversed(pairs):
        if not late_value < early_value:
            break
        overtaken = t
    return overtaken


def trajectory_figure(data: Data) -> str:
    """Median excess over the best known solution against time, both axes logarithmic."""
    width, top, bottom, height = 670.0, 22.0, 190.0, 222.0
    columns = ((46.0, 336.0), (360.0, 650.0))
    rows = []
    for inst in INSTANCES:
        best = data.best_known(inst)
        curves = {method: [(t, 100 * (value / best - 1)) for t, value in median_curve(data, inst, method)]
                  for method in [MSLS, ILS] + [version(*v) for v in VERSIONS]}
        points = [point for curve in curves.values() for point in curve]
        x_low = max(tick for tick in TICKS_MS if tick <= min(t for t, _ in points))
        x_high = min(tick for tick in TICKS_MS if tick >= max(t for t, _ in points))
        lowest = min(value for _, value in points if value > 0)
        y_low = max([tick for tick in TICKS_PERCENT if tick <= lowest] or [TICKS_PERCENT[0]])
        y_high = min(tick for tick in TICKS_PERCENT if tick >= max(value for _, value in points))

        def y(value: float) -> float:
            value = max(value, y_low)
            return bottom - (bottom - top) * math.log(value / y_low) / math.log(y_high / y_low)

        parts = []
        for (left, right), local_search in zip(columns, (True, False)):
            def x(t: float) -> float:
                return left + (right - left) * math.log(t / x_low) / math.log(x_high / x_low)

            def path(curve: list[tuple[float, float]]) -> str:
                d = f"M{x(curve[0][0]):.1f},{y(curve[0][1]):.1f}"
                for (_, previous), (t, value) in zip(curve, curve[1:]):
                    d += f"H{x(t):.1f}" + (f"V{y(value):.1f}" if value != previous else "")
                return d

            parts.append(f'<text x="{left}" y="12" class="panel">{inst}, LNS {"with" if local_search else "without"} local '
                         f'search</text>')
            for tick in TICKS_PERCENT:
                if y_low <= tick <= y_high:
                    label = (f'<text x="{left - 6}" y="{y(tick) + 3.4:.1f}" text-anchor="end" class="tick">{tick:g} %</text>'
                             if local_search else "")
                    parts.append(f'<line x1="{left}" y1="{y(tick):.1f}" x2="{right}" y2="{y(tick):.1f}" stroke="#e1e0d9" '
                                 f'stroke-width="1"/>{label}')
            for tick in TICKS_MS:
                if x_low <= tick <= x_high:
                    parts.append(f'<line x1="{x(tick):.1f}" y1="{top}" x2="{x(tick):.1f}" y2="{bottom}" stroke="#e1e0d9" '
                                 f'stroke-width="1"/><text x="{x(tick):.1f}" y="{bottom + 13}" text-anchor="middle" '
                                 f'class="tick">{tick:g}</text>')
            parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#c3c2b7" stroke-width="1"/>'
                         f'<text x="{(left + right) / 2:.1f}" y="{bottom + 27}" text-anchor="middle" class="axis">time since '
                         f'the start of the run [ms]</text>')
            parts.append('<g fill="none" stroke-linejoin="round" stroke-linecap="round">')
            parts.append(f'<path d="{path(curves[MSLS])}" stroke="{GRAY}" stroke-width="1.6"/>')
            for operator, _, color, _ in OPERATORS:
                parts.append(f'<path d="{path(curves[version(operator, local_search)])}" stroke="{color}" '
                             f'stroke-width="2"/>')
            parts.append(f'<path d="{path(curves[ILS])}" stroke="{INK}" stroke-width="1.6"/></g>')
        rows.append(f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{inst}: median '
                    f'excess over the best known solution against time">{"".join(parts)}</svg>')
    legend = operator_legend(line_key(INK, "ILS", 1.6) + line_key(GRAY, "MSLS (assignment 6)", 1.6), markers=False)
    return legend + "".join(rows)


# --------------------------------------------------------------------------------- pages

class Report:
    def __init__(self) -> None:
        self.pages: list[str] = []

    def page(self, body: str) -> None:
        number = len(self.pages) + 1
        footer = (f'<div class="footer"><span>Evolutionary Computation · Assignment 7 · Large neighbourhood search</span>'
                  f'<span>{esc(AUTHORS[0][0])}, {esc(AUTHORS[1][0])} · page {number}</span></div>')
        self.pages.append(f'<section class="page" id="page-{number}"><div class="content">{body}</div>{footer}'
                          f'</section>')


def first_page(report: Report, data: Data) -> None:
    authors = " &nbsp;·&nbsp; ".join(f"{esc(name)} ({esc(index)})" for name, index in AUTHORS)
    limits = " and ".join(f"{ms(data.limit(i))} ms ({i})" for i in INSTANCES)
    report.page(f"""
<div class="title">
  <div class="kicker">Evolutionary Computation · Assignment 7 · Report</div>
  <h1>Large neighbourhood search (LNS)</h1>
  <div class="meta">{authors}<br>Poznań University of Technology, Artificial Intelligence · December 2026<br>
  Source code: <a href="{REPOSITORY_URL}">{esc(REPOSITORY_URL)}</a></div>
</div>
<h2>1. Problem description</h2>
<p>Every node has integer coordinates (x, y) and an integer cost. The task is to select exactly
<b>m = ⌈n / 2⌉</b> nodes and to arrange them in a Hamiltonian cycle so that the <b>length of the cycle plus the
total cost of the selected nodes</b> is minimal:</p>
<p class="formula">f(S) = Σ<sub>i</sub> d(S[i], S[i+1]) + Σ<sub>i</sub> c(S[i]), &nbsp;&nbsp; S[m] = S[0]</p>
<p>Distances are Euclidean distances rounded mathematically to integers,
d(u, v) = round(√((x<sub>u</sub> − x<sub>v</sub>)² + (y<sub>u</sub> − y<sub>v</sub>)²)). The distance matrix is
computed once after reading an instance; the optimisation methods access only the distance matrix and the node
costs, never the coordinates. Both instances (TSPA, TSPB) have n = 200 nodes, so every solution selects m = 100
nodes. A solution is a list of m distinct node indices (0-based); the closing edge back to the first node is part
of the objective.</p>
<h2>2. Task and methods</h2>
<p><b>Large neighbourhood search (LNS)</b> improves one solution by repeatedly removing a large part of it and
completing it again with a construction heuristic. It starts from a random solution improved by local search. In
every iteration a <b>destroy</b> operator removes {REMOVED} % of the nodes of the current solution and a
<b>repair</b> operator adds nodes until the solution has m nodes again; the result replaces the current solution if
it is better. LNS stops after the average running time of MSLS in assignment 6: {limits}.</p>
<ul>
<li><b>Destroy operators</b> (Section 2.1), each used separately: removal of <b>random nodes</b>, of <b>one random
subpath</b>, and of <b>3–5 random subpaths</b>. As the optional part, we propose a randomised heuristic operator that
removes <b>regions around bad nodes</b>, i.e. around costly nodes and nodes joined by long edges.</li>
<li><b>Repair operator</b> (Section 2.2): the <b>greedy weighted 2-regret heuristic</b>, the best construction
heuristic of the earlier assignments, in its path version.</li>
<li><b>Two versions</b> of LNS with every destroy operator: <b>with</b> local search after every repair and
<b>without</b> it. The local search is the steepest local search with 2-opt and the exchange of a selected and a not
selected node, implemented with the list of improving moves (LM) of assignment 5 (Section 3.1). The initial solution
is always improved by local search.</li>
</ul>
<p>This gives the six versions of the assignment and two versions with the optional operator. Each was run {RUNS} times
per instance. They are compared with MSLS and ILS (assignment 6), the best construction heuristics (assignments 2 and
2.5) and the best local searches (assignments 3 and 6).</p>""")


def operator_pages(report: Report, data: Data) -> None:
    report.page(f"""
<h2>2.1 Destroy operators</h2>
<p>Every operator removes r = {REMOVED} of the m = {SELECTED} nodes of the current cycle S[0..m−1] (positions are
counted modulo m). The {SELECTED - REMOVED} kept nodes stay in their order, and the neighbours of removed nodes are
joined.</p>
<ol>
<li><b>Random nodes.</b> r different nodes are drawn uniformly from the cycle.</li>
<li><b>One subpath.</b> A position p is drawn uniformly, and the r consecutive nodes S[p], S[p+1], ..., S[p+r−1] are
removed.</li>
<li><b>3–5 subpaths.</b> The number s of subpaths is drawn uniformly from {{3, 4, 5}}. The r removed nodes are divided
at random into s subpaths and the m − r kept nodes into s gaps between them; all lengths are at least 1 and every
division is equally likely. Starting from a random position, the first subpath is removed, the first gap is kept, the
second subpath is removed, and so on.</li>
<li><b>Regions around bad nodes</b> (optional heuristic). The badness of a selected node is its contribution to
the objective: the decrease of f if the node is left out and its neighbours are joined:
<div class="formula small">w(S[i]) = d(S[i−1], S[i]) + d(S[i], S[i+1]) − d(S[i−1], S[i+1]) + c(S[i])&nbsp;&nbsp;(at least 1)</div>
It is high for costly nodes and for nodes joined by long edges. The number s of regions is drawn uniformly from
{{3, 4, 5}} and the r nodes are divided as evenly as possible between them. For every region a centre is drawn from the
nodes still in the cycle <b>with probability proportional to w</b>; it is removed together with the nodes still in the
cycle that are nearest to it. Bad places are therefore rebuilt more often, but every part of the solution can be
chosen.</li>
</ol>
<p>The repair heuristic builds a path, so the destroy operator finally <b>breaks the cycle of the kept nodes at a random
place</b>: one of its {SELECTED - REMOVED} edges, drawn uniformly, is removed. The result is a path P of
{SELECTED - REMOVED} nodes.</p>
<h2>2.2 Repair operator</h2>
<p>The repair operator is the greedy weighted 2-regret heuristic of assignments 2 and 2.5 in its path version. It
starts from the path P instead of a single node and inserts nodes one by one until the path has m nodes. In every step,
for each node v that is not in the path — the removed nodes as well as the nodes that were not selected before — the
cost of inserting v is computed for every place:</p>
<ul>
<li>between two consecutive nodes a and b of the path: d(a, v) + d(v, b) − d(a, b) + c(v),</li>
<li>before the first node a: d(v, a) + c(v), and after the last node b: d(b, v) + c(v).</li>
</ul>
<p>Let best(v) and second(v) be the two smallest of these costs. The regret second(v) − best(v) tells how much is lost if
v cannot be inserted at its best place later. The node with the highest</p>
<p class="formula">score(v) = (second(v) − best(v)) − best(v)</p>
<p>(regret minus the best insertion cost, both with weight 1) is inserted at its cheapest place. Ties are broken in favour
of the cheaper insertion, then of the smaller node index. Finally the two ends of the path are joined. Removed nodes may
come back, at the same or at another place, or be replaced by other nodes.</p>
<p>The weighted 2-regret heuristics gave the best constructed solutions of all earlier assignments, the cycle version on
TSPA and the path version on TSPB (Table 1). The path version was chosen as the repair operator because it gave better
results than the cycle version in LNS (Table 4). Figure 1 shows all operators on an example.</p>""")
    report.page(f"""
<div class="tablehead">Figure 1. The destroy operators and the repair operator applied once to the same local optimum of
TSPA ({REMOVED} of {SELECTED} nodes removed)</div>
{operators_figure(data, "TSPA")}""")


PSEUDOCODE_LNS = """<span class="c">Notation</span>
  n nodes, m = ⌈n/2⌉ selected; d(u, v) distance matrix; c(v) node cost; f objective
  S[0..m−1]  cycle of the selected nodes (positions modulo m);  r = 0.3 m  number of removed nodes
  LOCAL-SEARCH(S)  steepest local search with the list of moves (LM) of assignment 5, Section 3.1

<b>RANDOM-SOLUTION</b>()
  Q <- random permutation of {0, ..., n−1};  return (Q[0], ..., Q[m−1])

<b>LNS</b>(T)                                       <span class="c">// T = average running time of MSLS in assignment 6</span>
  x <- LOCAL-SEARCH(RANDOM-SOLUTION())
  while the elapsed time < T:
    R <- DESTROY(x)                              <span class="c">// the nodes to remove, by one of the operators below</span>
    C <- cycle of the nodes of x that are not in R, in the order of x
    y <- REPAIR(BREAK(C))
    in the version with local search: y <- LOCAL-SEARCH(y)
    if f(y) < f(x): x <- y
  return x

<b>DESTROY-RANDOM-NODES</b>(S)
  return r different nodes of S, drawn uniformly

<b>DESTROY-SUBPATH</b>(S)
  draw p uniformly from {0, ..., m−1}
  return {S[p], S[p+1], ..., S[p+r−1]}

<b>DESTROY-SUBPATHS</b>(S)
  draw s uniformly from {3, 4, 5}
  (l[1], ..., l[s]) <- random division of r into s positive integers
  (g[1], ..., g[s]) <- random division of m − r into s positive integers
  draw p uniformly from {0, ..., m−1};  R <- ∅
  for k = 1, ..., s:  R <- R ∪ {S[p], ..., S[p + l[k] − 1]};  p <- p + l[k] + g[k]
  return R

<b>DESTROY-BAD-REGIONS</b>(S)                  <span class="c">// optional heuristic operator</span>
  for every i: w(S[i]) <- max(1, d(S[i−1], S[i]) + d(S[i], S[i+1]) − d(S[i−1], S[i+1]) + c(S[i]))
  draw s uniformly from {3, 4, 5};  R <- ∅
  divide r into q[1], ..., q[s] as evenly as possible
  for k = 1, ..., s:
    draw u from S \\ R with probability proportional to w(u)
    R <- R ∪ {u} ∪ {the q[k] − 1 nodes of S \\ (R ∪ {u}) nearest to u}
  return R

<b>BREAK</b>(C)
  draw an edge (a, b) of the cycle C uniformly, b following a;  return the path from b to a

<b>REPAIR</b>(P)                             <span class="c">// greedy weighted 2-regret heuristic, path version</span>
  while P has fewer than m nodes:
    for every node v not in P:
      best(v), second(v) <- the two smallest costs of inserting v into P:
          d(v, a) + c(v)                          before the first node a of P
          d(b, v) + c(v)                          after the last node b of P
          d(a, v) + d(v, b) − d(a, b) + c(v)      between consecutive nodes a, b of P
      score(v) <- (second(v) − best(v)) − best(v)
    insert the node with the highest score at its cheapest place
  return the cycle obtained by joining the ends of P"""

PSEUDOCODE_LM = """<span class="c">a→b  an edge of S traversed in the direction of S.  Moves: only the change Δ of f is computed</span>
  <b>2-OPT</b>(a→b, c→d)      two edges of S without a common node
      remove (a, b), (c, d); add (a, c), (b, d)          <span class="c">// reverses the path b → ... → c</span>
      Δ = d(a, c) + d(b, d) − d(a, b) − d(c, d)
  <b>EXCHANGE</b>(u, v)       u selected, with neighbours p and s in S; v not selected
      v replaces u: remove (p, u), (u, s); add (p, v), (v, s)
      Δ = d(p, v) + d(v, s) + c(v) − d(p, u) − d(u, s) − c(u)

<span class="c">LM: improving moves ordered by Δ, the best first. A stored move consists of nodes only:</span>
<span class="c">  2-opt (a→b, c→d): the removed edges with their directions at evaluation; adds (a, c), (b, d)</span>
<span class="c">  exchange (u, p, s, v): u, between p and s, is replaced by v</span>

<b>CHECK</b>(move, S)                                         <span class="c">// the three situations</span>
  if move = 2-opt (a→b, c→d):
    if {a, b} or {c, d} is not an edge of S:       return REMOVE    <span class="c">// (1) an edge is gone</span>
    if a→b and c→d in S, or b→a and d→c in S:      return APPLY     <span class="c">// (3) same relative direction</span>
    return KEEP                                    <span class="c">// (2) different relative direction</span>
  if move = exchange (u, p, s, v):
    if u is selected between p and s (in either order) and v is not selected:  return APPLY
    return REMOVE

<b>TAKE-BEST</b>(LM, S)
  for move in LM, from the best Δ:
    switch CHECK(move, S):
      REMOVE: delete move from LM
      KEEP:   leave move in LM and continue browsing
      APPLY:  delete move from LM; return move
              <span class="c">// equal Δ: the applicable move first in the scan order of the basic steepest search</span>
  return NONE

<b>ADD-PAIR</b>(LM, a→b, c→d)                <span class="c">// two edges of S without a common node, both reconnections</span>
  Δ1 = d(a, c) + d(b, d) − d(a, b) − d(c, d)
  if Δ1 < 0: insert 2-opt (a→b, c→d) with Δ1 into LM        <span class="c">// applicable now</span>
  Δ2 = d(a, d) + d(b, c) − d(a, b) − d(c, d)
  if Δ2 < 0: insert 2-opt (a→b, d→c) with Δ2 into LM        <span class="c">// relatively inverted edges</span>

<b>ADD-EXCHANGE</b>(LM, u, v)                 <span class="c">// u selected (neighbours p, s), v not selected</span>
  if Δ(EXCHANGE(u, v)) < 0: insert exchange (u, p, s, v) with Δ into LM

<b>EVALUATE-ALL</b>(S, LM)
  for every pair of edges of S without a common node: ADD-PAIR     <span class="c">// m(m−3)/2 pairs, 2 moves each</span>
  for every selected u and not selected v: ADD-EXCHANGE(LM, u, v)   <span class="c">// m(n−m) moves</span>

<b>EVALUATE-NEW</b>(S, LM, move)              <span class="c">// after move has been applied to S</span>
  E <- the two edges added by move;  N <- their end nodes (4 for 2-opt; p, v, s for an exchange)
  for e in E, for every edge f of S without a common node with e: ADD-PAIR(LM, e, f)   <span class="c">// each pair once</span>
  for u in N, for every not selected v: ADD-EXCHANGE(LM, u, v)
  if move was an exchange that removed u: for every selected w not in N: ADD-EXCHANGE(LM, w, u)
  <span class="c">// a pair of two old edges keeps its Δ; whether it can be applied is decided by CHECK</span>

<b>LOCAL-SEARCH</b>(S)                        <span class="c">// steepest local search with LM: new moves evaluated after each move</span>
  LM <- ∅;  EVALUATE-ALL(S, LM)
  loop
    move <- TAKE-BEST(LM, S)
    if move = NONE: return S              <span class="c">// LM holds every improving move: local optimum</span>
    apply move to S;  EVALUATE-NEW(S, LM, move)"""


def algorithm_pages(report: Report, data: Data) -> None:
    def per_iteration(inst: str, local_search: bool) -> float:
        """Average time of one iteration in microseconds, over the required operators."""
        return mean(1000 * float(data.times[inst][version(o, local_search)]["average_ms"]) /
                    float(data.iterations[inst][version(o, local_search)]["average"]) for o in REQUIRED)

    report.page(f"""
<h2>3. Algorithms (pseudocode)</h2>
<pre class="code">{PSEUDOCODE_LNS}</pre>""")
    report.page(f"""
<h2>3.1 Local search with a list of moves (LM)</h2>
<p>LOCAL-SEARCH is the steepest local search with the list of improving moves (LM) of assignment 5, in the variant that
evaluates the new moves after each move; it is the local search of MSLS and ILS in assignment 6. LM keeps the improving
moves ordered by Δ; a stored move is checked before it is applied, and after a move only the moves that involve one of
its new edges or a node whose neighbours changed are evaluated. It applies the same moves and reaches the same local
optimum as the basic steepest local search, about 2.3× faster (assignment 5).</p>
<pre class="code">{PSEUDOCODE_LM}</pre>""")
    report.page(f"""
<h2>3.2 Implementation</h2>
<ul>
<li><b>Repair.</b> Computing every insertion cost in every step would take about 300 000 evaluations per repair (30
steps, about 115 nodes outside the path, about 85 places). Instead, the cheapest insertions of every node are kept in a
short sorted list: its three best places and a lower bound for all others. Inserting a node removes one place and adds
two, so after each step every list is updated with the same few operations, which are vectorised; a list is computed
again from the whole path only when too few of its entries are left. The inserted nodes and places are exactly those of
the direct computation (verified on random instances), which is about 50 times slower.</li>
<li><b>Path version.</b> The open end of the path is treated as an artificial node between its last and first node, at
distance 0 from every node, so all insertions have the same formula.</li>
<li><b>Iterations.</b> The objective of the repaired solution is updated from the removed edges and nodes and the
insertion costs. If the repair rebuilds exactly the current solution, nothing else is done in this iteration (with local
search, the current solution is a local optimum already). An iteration took on average
{both(lambda i: num(per_iteration(i, False)))} µs (TSPA / TSPB) without and
{both(lambda i: num(per_iteration(i, True)))} µs with local search (required operators).</li>
<li><b>Local search.</b> The LM implementation of assignments 5 and 6 is used unchanged; its memory is allocated once per
instance and reused by all local searches.</li>
<li><b>Verification.</b> Every reported solution is checked to be a valid cycle of 100 distinct nodes, and its objective
is recomputed from scratch. With local search, the basic steepest local search (without LM), run from it as an
independent check, must not find an improving move. The best solutions were also checked with the provided solution
checker (Section 6).</li>
</ul>
<h2>4. Computational experiment</h2>
<ul>
<li><b>Runs.</b> Every version of LNS was run {RUNS} times on each instance. The versions took turns (first run of all
versions, second run of all versions, ...), so that changes of the processor clock affect all of them alike.</li>
<li><b>Stopping condition.</b> The average running time of MSLS on the instance in assignment 6,
{both(lambda i: ms(data.limit(i)))} ms (TSPA / TSPB), checked before every iteration. The time includes the generation
and the local search of the starting solution.</li>
<li><b>Starting solutions.</b> Every run starts from a random solution. All versions use the same {RUNS} random
solutions, which are also the ones ILS started from in assignment 6.</li>
<li><b>Earlier methods.</b> The results of MSLS, ILS and the single local search are those of assignment 6, obtained on
the same computer with the same compiler settings and, for ILS, the same time limit. The results of the construction
heuristics and of the local search from greedy solutions come from assignments 2, 2.5 and 3 (200 solutions each).</li>
<li><b>Additional experiments.</b> All versions were also run with the cycle version of the repair heuristic (Table 4) and
with {", ".join(str(p) for p in data.percentages if p != REMOVED)} % of the nodes removed (Figure 3), {RUNS} times each with the
same time limit and the same starting solutions.</li>
<li><b>Environment.</b> AMD Ryzen 7 7840HS, Windows 11, mains power; GCC 16.2 (MSYS2 UCRT64), CMake Release build
(<span class="nowrap">-O3 -march=x86-64-v2</span>), single thread.</li>
</ul>""")


def operator_label(operator: str) -> str:
    return NAMES[operator][0].upper() + NAMES[operator][1:] + (" (optional)" if operator == OPTIONAL else "")


def grouped_rows(cells, columns: int) -> str:
    """Table rows of all versions of LNS, grouped by the use of local search."""
    rows = []
    for local_search in (True, False):
        rows.append(f'<tr class="group"><th colspan="{columns}">LNS {"with" if local_search else "without"} local search, '
                    f'destroy operator:</th></tr>')
        for operator, *_ in OPERATORS:
            rows.append(f'<tr class="member"><th>{operator_label(operator)}</th>{cells(version(operator, local_search))}</tr>')
    return "".join(rows)


def results_pages(report: Report, data: Data) -> None:
    methods = [method for _, method, _ in PREVIOUS] + [version(*v) for v in VERSIONS]
    best_avg = {i: min(data.value(i, m) for m in methods) for i in INSTANCES}

    def score_cells(method: str) -> str:
        return "".join(f'<td{" class=best" if data.value(i, method) == best_avg[i] else ""}>'
                       f'{objective_cell(data.stats[i][method])}</td>' for i in INSTANCES)

    def time_cells(method: str) -> str:
        source = data.lab06_times if method in (MSLS, ILS) else data.times
        return "".join(f"<td>{ms(source[i][method]['average_ms'])} ({ms(source[i][method]['minimum_ms'])} – "
                       f"{ms(source[i][method]['maximum_ms'])})</td>" for i in INSTANCES)

    earlier = "".join(f"<tr><th>{esc(label)}</th>{score_cells(method)}</tr>" for _, method, label in PREVIOUS)
    labels = {method: label for _, method, label in PREVIOUS}
    earlier_times = "".join(f"<tr><th>{esc(labels[method])}</th>{time_cells(method)}</tr>" for method in (MSLS, ILS))
    report.page(f"""
<h2>5. Results</h2>
<table class="results">
<caption>Table 1. Objective function: average (minimum – maximum); the lowest average in bold. LNS, MSLS and ILS: {RUNS}
runs each</caption>
<thead><tr><th>Method</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody>{earlier}{grouped_rows(score_cells, 3)}</tbody></table>
<table class="results times">
<caption>Table 2. Running time of one run in ms: average (minimum – maximum)</caption>
<thead><tr><th>Method</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody>{earlier_times}{grouped_rows(time_cells, 3)}</tbody></table>""")

    def iteration_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            row = data.iterations[inst][method]
            cells.append(f"<td>{num(float(row['average']), 1)} ({num(float(row['minimum']))} – {num(float(row['maximum']))})"
                         f'</td><td class="num">{float(row["improvements_average"]):.1f}</td><td class="num">'
                         f'{100 * float(row["unchanged_average"]) / float(row["average"]):.0f} %</td>')
        return "".join(cells)

    ils_cells = []
    for inst in INSTANCES:
        row = data.lab06_searches[inst][ILS]
        ils_cells.append(f"<td>{num(float(row['average']) - 1, 1)} ({num(float(row['minimum']) - 1)} – "
                         f"{num(float(row['maximum']) - 1)})</td><td class=\"num\">{float(row['improvements_average']):.1f}</td>"
                         f'<td class="num">—</td>')
    report.page(f"""
<table class="results times">
<caption>Table 3. Number of iterations of the main loop in one run: average (minimum – maximum); average number of accepted
solutions; percentage of iterations in which the repair rebuilt the current solution</caption>
<thead><tr><th rowspan="2">Method</th><th colspan="3">TSPA</th><th colspan="3">TSPB</th></tr>
<tr><th>iterations</th><th class="num">accepted</th><th class="num">rebuilt</th><th>iterations</th><th
class="num">accepted</th><th class="num">rebuilt</th></tr></thead>
<tbody><tr><th>ILS (assignment 6)</th>{"".join(ils_cells)}</tr>{grouped_rows(iteration_cells, 7)}</tbody></table>
<div class="tablehead">Figure 2. Objective of the {RUNS} runs of ILS and of every version of LNS</div>
{runs_figure(data)}""")


def experiment_pages(report: Report, data: Data) -> None:
    pairs = [(inst, version(*v)) for inst in INSTANCES for v in VERSIONS]
    path_wins = sum(data.experiment(i, m, "path", REMOVED) < data.experiment(i, m, "cycle", REMOVED) for i, m in pairs)

    def repair_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            values = {repair: data.experiment(inst, method, repair, REMOVED) for repair in ("path", "cycle")}
            for repair in ("path", "cycle"):
                best = " best" if values[repair] == min(values.values()) else ""
                cells.append(f'<td class="num{best}">{values[repair]:.2f}</td>')
        return "".join(cells)

    def percentage_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            values = [data.experiment(inst, method, "path", p) for p in data.percentages]
            cells += [f'<td class="num{" best" if value == min(values) else ""}">{num(value)}</td>' for value in values]
        return "".join(cells)

    heads = "".join(f'<th class="num">{p} %</th>' for p in data.percentages)
    report.page(f"""
<h2>5.1 Version of the repair heuristic</h2>
<p>With the cycle version of the weighted 2-regret heuristic the cycle of the kept nodes is not broken: nodes are only
inserted between consecutive nodes of the closed cycle. The path version gave the lower average in
{count_text(path_wins, len(pairs))} comparisons of Table 4. The cycle version always rebuilds the same partial solution in
the same way, whereas the random break gives the path version a second source of variety: around the break the cycle
can be closed differently.</p>
<table class="results times">
<caption>Table 4. Average objective of LNS with the path and the cycle version of the repair heuristic ({REMOVED} % of the
nodes removed); the lower average of each pair in bold</caption>
<thead><tr><th rowspan="2">Version</th><th colspan="2" class="num">TSPA</th><th colspan="2" class="num">TSPB</th></tr>
<tr><th class="num">path (used)</th><th class="num">cycle</th><th class="num">path (used)</th><th class="num">cycle</th></tr>
</thead><tbody>{grouped_rows(repair_cells, 5)}</tbody></table>
<h2>5.2 Percentage of removed nodes</h2>
<p>All versions were also run with other percentages of removed nodes. Figure 3 shows the averages, Table 5 gives their
values.</p>
<div class="tablehead">Figure 3. Average objective against the percentage of removed nodes</div>
{percentage_figure(data)}""")
    report.page(f"""
<table class="results times compact">
<caption>Table 5. Average objective for different percentages of removed nodes; the lowest average of each version and
instance in bold</caption>
<thead><tr><th rowspan="2">Version</th><th colspan="{len(data.percentages)}" class="num">TSPA</th><th
colspan="{len(data.percentages)}" class="num">TSPB</th></tr><tr>{heads}{heads}</tr></thead>
<tbody>{grouped_rows(percentage_cells, 1 + 2 * len(data.percentages))}</tbody></table>
<h2>5.3 Trajectory of the best solution</h2>
<p>Every run records the time and the objective whenever a new solution is accepted. Figure 4 shows how far the median
over the {RUNS} runs was from the best known solution, f* = {both(lambda i: num(data.best_known(i)))} (TSPA / TSPB, the
best solution found in assignments 6 and 7), at every moment of the runs.</p>
<div class="tablehead">Figure 4. Median of the best objective found so far, as percentage above the best known solution,
against time (both axes logarithmic)</div>
{trajectory_figure(data)}""")


def best_solution_pages(report: Report, data: Data) -> list[str]:
    """The program's plots of the best solution of every version, the node lists and a check with the solution
    checker's data and formulas. Returns a description of every problem found (expected: none)."""
    problems = []
    for inst in INSTANCES:
        blocks = []
        for local_search in (True, False):
            cards = []
            for operator, *_ in OPERATORS:
                method = version(operator, local_search)
                route = read_route(inst, method)
                reported = round(data.value(inst, method, "min"))
                checked = checker_objective(data.checker[inst], route)
                if checked == reported:
                    status = f"f = {reported} · checker: {checked} ✓"
                else:
                    found = "not a valid solution" if checked is None else f"checker {checked} ≠ {reported}"
                    status = f'<span class="bad">{found}</span>'
                    problems.append(f"{inst} {method}: {found}")
                cards.append(f'<div class="card"><div class="cardhead"><b>{"Regions (optional)" if operator == OPTIONAL else operator_label(operator)}</b></div>'
                             f'<div class="status">{status}</div>{embedded_plot(inst, method, NAMES[operator])}'
                             f'<div class="nodes">{" ".join(str(node) for node in route)}</div></div>')
            blocks.append(f'<div class="rowtitle">LNS {"with" if local_search else "without"} local search</div>'
                          f'<div class="cards4">{"".join(cards)}</div>')
        report.page(f"<h2>6. Best solutions — {inst}</h2><p>The best solution of every version of LNS (the lowest objective in "
                    f"{RUNS} runs), as plotted by the program, with its objective f, the objective computed by the solution "
                    f"checker and the node list. Node indices start from 0; the cycle returns from the last listed node to the "
                    f"first.</p>{plot_legend(data.nodes[inst])}{''.join(blocks)}")
    return problems


def conclusions_page(report: Report, data: Data, problems: list[str]) -> None:
    value = data.value
    lns = [version(*v) for v in VERSIONS]
    required = [version(o, ls) for ls in (True, False) for o in REQUIRED]

    def avg(method: str) -> str:
        return both(lambda i: num(value(i, method), 2))

    beats_msls = sum(value(i, m) < value(i, MSLS) for i in INSTANCES for m in lns)
    beats_msls_best = sum(value(i, m, "max") < value(i, MSLS, "min") for i in INSTANCES for m in lns)
    msls_text = (f"<b>LNS is much better than MSLS in the same time.</b> In {count_text(beats_msls, 2 * len(lns))} combinations of "
                 f"version and instance its average was below that of MSLS ({avg(MSLS)}, TSPA / TSPB)"
                 + (f", and in {count_text(beats_msls_best, 2 * len(lns))} even its worst run was better than the best run of MSLS."
                    if beats_msls_best else "."))

    best = {i: min(required, key=lambda m: value(i, m)) for i in INSTANCES}

    def described(method: str) -> str:
        operator = method.removeprefix("lns_").removesuffix("_ls")
        return f"{NAMES[operator]}, {'with' if method.endswith('_ls') else 'without'} local search"

    same_best = best[INSTANCES[0]] == best[INSTANCES[1]]
    gap = {i: 100 * (value(i, best[i]) / value(i, ILS) - 1) for i in INSTANCES}

    def against_ils(inst: str) -> str:
        if abs(gap[inst]) < 0.05:
            relation = "practically equal to"
        else:
            relation = f"{abs(gap[inst]):.1f} % {'above' if gap[inst] > 0 else 'below'}"
        return (f"on {inst} its average of {num(value(inst, best[inst]), 2)} was {relation} that of ILS "
                f"({num(value(inst, ILS), 2)}), and its worst run was {num(value(inst, best[inst], 'max'))} "
                f"(ILS: {num(value(inst, ILS, 'max'))})")

    better = [i for i in INSTANCES if gap[i] < -0.05]
    worse = [i for i in INSTANCES if gap[i] > 0.05]
    if better and not worse:
        heading = "The best version of LNS is better than ILS."
    elif worse:
        heading = "LNS comes close to ILS, but is not better."
    else:
        heading = "The best version of LNS is as good as ILS."
    ils_text = f"<b>{heading}</b> " + (
        f"The best required version was the same on both instances ({described(best[INSTANCES[0]])}): " if same_best else
        f"The best required versions were {described(best['TSPA'])} (TSPA) and {described(best['TSPB'])} (TSPB): ")
    ils_text += "; ".join(against_ils(i) for i in INSTANCES) + "."

    cases = [(i, ls) for i in INSTANCES for ls in (True, False)]
    subpaths_first = sum(min(REQUIRED, key=lambda o: value(i, version(o, ls))) == "subpaths" for i, ls in cases)
    nodes_last = sum(max(REQUIRED, key=lambda o: value(i, version(o, ls))) == "nodes" for i, ls in cases)
    operators_text = (f"<b>Several subpaths are the best of the required destroy operators,</b> in {count_text(subpaths_first, len(cases))} "
                      f"cases (two instances, with and without local search). Random nodes were the worst in "
                      f"{count_text(nodes_last, len(cases))}: the neighbours of most removed nodes are still in place, so the order of "
                      f"the cycle hardly changes. A single subpath rebuilds only one part of the cycle per iteration. With local "
                      f"search, the averages were {avg(version('nodes', True))} for random nodes, {avg(version('subpath', True))} for "
                      f"one subpath and {avg(version('subpaths', True))} for 3–5 subpaths.")

    ls_wins = sum(value(i, version(o, True)) < value(i, version(o, False)) for i in INSTANCES for o, *_ in OPERATORS)
    ratio = mean(float(data.iterations[i][version(o, False)]["average"]) / float(data.iterations[i][version(o, True)]["average"])
                 for i in INSTANCES for o in REQUIRED)
    largest = max(((i, o) for i in INSTANCES for o in REQUIRED),
                  key=lambda k: value(k[0], version(k[1], False)) - value(k[0], version(k[1], True)))
    ls_text = (f"<b>Local search after the repair pays off.</b> It gave the lower average in {count_text(ls_wins, 2 * len(OPERATORS))} "
               f"comparisons, although the versions without it performed about {ratio:.1f}× as many iterations in the same time "
               f"(Table 3). The difference was largest for {NAMES[largest[1]]} on {largest[0]} "
               f"({num(value(largest[0], version(largest[1], True)), 2)} instead of "
               f"{num(value(largest[0], version(largest[1], False)), 2)}) and small for 3–5 subpaths "
               f"({avg(version('subpaths', True))} instead of {avg(version('subpaths', False))}).")

    optional_wins = sum(value(i, version(OPTIONAL, ls)) < value(i, version("subpaths", ls)) for i, ls in cases)
    optional_beats_nodes = sum(value(i, version(OPTIONAL, ls)) < value(i, version("nodes", ls)) for i, ls in cases)
    heuristic_heading = ("is better than 3–5 random subpaths" if optional_wins > len(cases) / 2 else
                         "brought no clear improvement")
    heuristic_text = (f"<b>The heuristic destroy operator {heuristic_heading}.</b> Removing regions around bad nodes gave "
                      f"{avg(version(OPTIONAL, True))} with and {avg(version(OPTIONAL, False))} without local search: better than random "
                      f"nodes in {count_text(optional_beats_nodes, len(cases))} cases, but better than 3–5 random subpaths in only "
                      f"{optional_wins} of {len(cases)}. Both operators remove several connected parts of the solution at once; where "
                      f"these parts are seems to matter less.")

    pairs = [(inst, m) for inst in INSTANCES for m in lns]
    path_wins = sum(data.experiment(i, m, "path", REMOVED) < data.experiment(i, m, "cycle", REMOVED) for i, m in pairs)
    repair_text = (f"<b>The path version of the heuristic is the better repair operator.</b> LNS was better with it than with the cycle "
                   f"version in {count_text(path_wins, len(pairs))} comparisons (Table 4). The random break of the cycle adds variety to an "
                   f"otherwise deterministic repair and lets the cycle be closed at another place.")

    def best_percentages(operators) -> list[int]:
        chosen = []
        for inst in INSTANCES:
            for operator in operators:
                for local_search in (True, False):
                    method = version(operator, local_search)
                    chosen.append(min(data.percentages, key=lambda p: data.experiment(inst, method, "path", p)))
        return chosen

    node_best, subpaths_best = best_percentages(["nodes"]), best_percentages(["subpaths"])
    few, many = data.percentages[0], data.percentages[-1]
    loss_few = mean(100 * (data.experiment(i, version("subpaths", ls), "path", few) /
                           data.experiment(i, version("subpaths", ls), "path", REMOVED) - 1) for i, ls in cases)
    percentage_text = (f"<b>Removing {REMOVED} % of the nodes is a good choice for 3–5 subpaths</b> (Table 5, Figure 3): the best "
                       f"percentages were between {min(subpaths_best)} and {max(subpaths_best)} %, with small differences, while "
                       f"{few} % gave averages {loss_few:.1f} % higher. Random nodes work better if more of them are removed (best at "
                       f"{min(node_best)}–{max(node_best)} %)." if min(node_best) != max(node_best) else
                       f"<b>Removing {REMOVED} % of the nodes is a good choice for 3–5 subpaths</b> (Table 5, Figure 3): the best "
                       f"percentages were between {min(subpaths_best)} and {max(subpaths_best)} %, with small differences, while "
                       f"{few} % gave averages {loss_few:.1f} % higher. Random nodes work better if more of them are removed (best at "
                       f"{many} %).")

    leader = version("subpaths", True)
    early = 5.0

    def excess(inst: str, method: str, t: float) -> float:
        return 100 * (median_at(data.trajectories[inst][method], [t])[0] / data.best_known(inst) - 1)

    overtaken = {i: overtaking_time(data, i, ILS, leader) for i in INSTANCES}

    def last_accepted(method: str) -> str:
        """Median time of the last accepted solution (the point before the end of the run)."""
        return both(lambda i: num(median(run[-2][0] for run in data.trajectories[i][method])))

    trajectory_text = (f"<b>LNS improves much faster at the beginning</b> (Figure 4). After {early:g} ms the median of LNS with 3–5 "
                       f"subpaths and local search was {both(lambda i: f'{excess(i, leader, early):.1f}')} % above the best known "
                       f"solution, that of ILS {both(lambda i: f'{excess(i, ILS, early):.1f}')} %. "
                       + (f"ILS overtook it only after {both(lambda i: num(overtaken[i]))} ms: LNS stops improving earlier (half of its "
                          f"runs accepted their last solution before {last_accepted(leader)} ms, half of the ILS runs before "
                          f"{last_accepted(ILS)} ms)." if all(math.isfinite(t) for t in overtaken.values()) else ""))

    heuristics = [method for _, method, _ in PREVIOUS[:2]]
    constructive = {i: min(value(i, m) for m in heuristics) for i in INSTANCES}
    constructive_text = (f"<b>Compared with the best construction heuristic</b> on each instance, the average objective of LNS with "
                         f"3–5 subpaths and local search was lower by "
                         f"{both(lambda i: f'{100 * (1 - value(i, leader) / constructive[i]):.1f}')} %, compared with the best local "
                         f"search from greedy solutions (assignment 3) by "
                         f"{both(lambda i: f'{100 * (1 - value(i, leader) / value(i, PREVIOUS[2][1])):.1f}')} %.")
    checked = ("All best solutions shown in Section 6 were checked with the provided solution checker (its node data "
               "and formulas, applied to the node lists): every one is a valid solution and the checker objective equals "
               "the reported one." if not problems else
               "The solution checker reported problems: " + "; ".join(esc(p) for p in problems) + ".")
    items = [msls_text, ils_text, trajectory_text, operators_text, ls_text, heuristic_text, repair_text, percentage_text,
             constructive_text, checked]
    report.page('<h2>7. Conclusions</h2><ul class="conclusions">' + "".join(f"<li>{item}</li>" for item in items) +
                f'</ul><h2>8. Source code</h2><p>The complete source code, the evaluation files and this report '
                f'generator are available at <a href="{REPOSITORY_URL}">{esc(REPOSITORY_URL)}</a>. Build with CMake '
                f'(Release), then run <code>lab07 --seed 20260404 --experiments</code> and '
                f'<code>python generate_report.py</code>.</p>')


# ------------------------------------------------------------------------------- styling

CSS = """
@page { size: A4; margin: 0; }
* { box-sizing: border-box; }
html { background: #d9d8d3; }
body { margin: 0; font-family: "Segoe UI", system-ui, -apple-system, sans-serif; font-size: 9.6pt; line-height: 1.42;
       color: #0b0b0b; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.page { width: 210mm; height: 297mm; padding: 15mm 16mm 0; background: #ffffff; position: relative; overflow: hidden;
        break-after: page; margin: 0 auto; }
.content { height: calc(297mm - 15mm - 15mm); overflow: hidden; }
.footer { position: absolute; left: 16mm; right: 16mm; bottom: 7mm; display: flex; justify-content: space-between;
          font-size: 7.5pt; color: #52514e; border-top: 0.5pt solid #e1e0d9; padding-top: 1.8mm; }
h1 { font-size: 20pt; line-height: 1.15; margin: 1mm 0 3mm; font-weight: 650; }
h2 { font-size: 13pt; margin: 5mm 0 2mm; font-weight: 650; }
.content > h2:first-child { margin-top: 0; }
p { margin: 0 0 2.4mm; }
ul, ol { margin: 0 0 2.5mm; padding-left: 5mm; }
li { margin-bottom: 1.2mm; }
a { color: #256abf; text-decoration: none; }
code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 0.92em; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.title { border-bottom: 1.2pt solid #2a78d6; padding-bottom: 4mm; margin-bottom: 5mm; }
.kicker { font-size: 9pt; font-weight: 650; color: #256abf; letter-spacing: 0.04em; text-transform: uppercase; }
.meta { color: #52514e; font-size: 9.4pt; }
.formula { text-align: center; font-size: 11pt; margin: 2.5mm 0; }
.formula.small { font-size: 9.6pt; margin: 1.2mm 0; }
pre.code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 7.6pt; line-height: 1.36; background: #f7f7f5;
           border: 0.5pt solid #e1e0d9; border-radius: 2mm; padding: 2.6mm 3.4mm; margin: 0 0 3mm; white-space: pre; }
pre.code .c { color: #52514e; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
caption { caption-side: top; text-align: left; font-weight: 650; padding: 0 0 1.5mm; font-size: 9.2pt; }
table.results { margin: 0 0 5mm; font-size: 8.8pt; }
table.results th, table.results td { border-bottom: 0.5pt solid #e1e0d9; padding: 1.05mm 2mm; text-align: left; }
table.results thead th { background: #f0efec; font-weight: 650; border-bottom: 0.8pt solid #c3c2b7; }
table.results tbody th { font-weight: 600; }
table.results tr.group th { border-top: 0.9pt solid #c3c2b7; font-weight: 650; }
table.results tr.member th { font-weight: 500; padding-left: 6mm; }
table.results td { white-space: nowrap; }
table.results td.num, table.results th.num { text-align: right; }
table.results td.best { font-weight: 700; }
table.times { font-size: 8.4pt; }
table.compact th, table.compact td { padding-left: 1.2mm; padding-right: 1.2mm; }
.tablehead { font-weight: 650; font-size: 9.2pt; margin: 0 0 1.5mm; }
svg.figure { width: 100%; height: auto; display: block; margin-bottom: 2mm; }
svg.figure text { font-family: "Segoe UI", system-ui, sans-serif; fill: #0b0b0b; font-variant-numeric: tabular-nums; }
svg.figure text.tick { font-size: 9.5px; fill: #52514e; }
svg.figure text.row { font-size: 10px; }
svg.figure text.group { font-size: 10px; font-weight: 600; }
svg.figure text.panel { font-size: 11px; font-weight: 650; }
svg.figure text.axis { font-size: 9.5px; fill: #52514e; }
.diagrams { display: grid; grid-template-columns: 1fr 1fr; gap: 2.2mm 5mm; }
svg.diagram { width: 100%; height: auto; display: block; border: 0.5pt solid #e1e0d9; border-radius: 1mm; }
.cards4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 2mm 3.5mm; margin-bottom: 2mm; }
.cards4 .cardhead { font-size: 7.8pt; white-space: nowrap; }
.cards4 .status { font-size: 7.4pt; }
.cards4 .nodes { font-size: 6.4pt; word-spacing: 0; }
.rowtitle { font-weight: 650; font-size: 10pt; margin: 2mm 0 1mm; }
.legend { font-size: 8.2pt; margin: 0 0 3mm; display: flex; flex-wrap: wrap; align-items: center; gap: 1mm 3.5mm; }
.legend .key { display: inline-flex; align-items: center; gap: 1mm; }
.card { break-inside: avoid; min-width: 0; }
.cardhead { font-size: 8.4pt; line-height: 1.3; }
.cardhead b { font-weight: 650; }
svg.plot { width: 100%; height: auto; display: block; border: 0.5pt solid #e1e0d9; border-radius: 1mm; background: #ffffff; }
.status { font-size: 7.8pt; margin: 0.2mm 0 1mm; }
.nodes { font-family: "Cascadia Mono", Consolas, monospace; font-size: 6.8pt; line-height: 1.32; margin-top: 1.2mm; }
.bad { color: #d03b3b; font-weight: 700; }
.conclusions li { margin-bottom: 2.2mm; }
@media screen { .page { margin: 0 auto 6mm; } }
"""

OVERFLOW_SCRIPT = """<script>
document.addEventListener('DOMContentLoaded', () => {
  for (const page of document.querySelectorAll('.page')) {
    const content = page.querySelector('.content');
    const extra = content.scrollHeight - content.clientHeight;
    const wide = Math.max(0, ...[...content.querySelectorAll('pre, table, svg, .card, .cardhead')].map(
      element => element.getBoundingClientRect().right - content.getBoundingClientRect().right));
    if (extra > 1) page.setAttribute('data-overflow', String(extra));
    if (wide > 1) page.setAttribute('data-wide', String(Math.round(wide)));
  }
});
</script>"""


# ---------------------------------------------------------------------------- the report

def build_html() -> tuple[str, list[str]]:
    data = Data()
    report = Report()
    first_page(report, data)
    operator_pages(report, data)
    algorithm_pages(report, data)
    results_pages(report, data)
    experiment_pages(report, data)
    problems = best_solution_pages(report, data)
    conclusions_page(report, data, problems)
    document = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lab 07 — Large neighbourhood '
                f'search</title><style>{CSS}</style></head><body>{"".join(report.pages)}{OVERFLOW_SCRIPT}</body></html>')
    return document, problems


def find_browser() -> str:
    candidates = [os.environ.get("REPORT_BROWSER", "")]
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
                 os.environ.get("LOCALAPPDATA", "")):
        if base:
            candidates += [str(Path(base) / "Microsoft/Edge/Application/msedge.exe"),
                           str(Path(base) / "Google/Chrome/Application/chrome.exe")]
    candidates += [shutil.which(name) or "" for name in ("msedge", "google-chrome", "chromium", "chrome")]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    sys.exit("no Chromium-based browser found; set REPORT_BROWSER to msedge or chrome")


def run_browser(browser: str, arguments: list[str]) -> subprocess.CompletedProcess:
    # With a Windows compatibility layer set in the environment (__COMPAT_LAYER, inherited by some
    # shells), headless Edge exits without writing anything, so the browser does not inherit it.
    environment = {key: value for key, value in os.environ.items() if key.upper() != "__COMPAT_LAYER"}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        return subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                               f"--user-data-dir={profile}", *arguments], env=environment,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    document, problems = build_html()
    REPORT_HTML.write_text(document, encoding="utf-8")
    print(f"wrote {REPORT_HTML}")
    if problems:
        print("solution checker problems:\n  " + "\n  ".join(problems))
    if "--html-only" in sys.argv:
        return
    browser = find_browser()
    url = REPORT_HTML.resolve().as_uri()
    dom = run_browser(browser, ["--dump-dom", url]).stdout
    for attribute, what in (("data-overflow", "content does not fit on"), ("data-wide", "content is too wide on")):
        found = re.findall(rf'<section class="page[^"]*" id="(page-\d+)"[^>]*{attribute}="(\d+)"', dom)
        if found:
            print(f"warning: {what} " + ", ".join(f"{page} (+{extra}px)" for page, extra in found))
    if REPORT_PDF.exists():
        REPORT_PDF.unlink()
    result = run_browser(browser, ["--no-pdf-header-footer", f"--print-to-pdf={REPORT_PDF}", url])
    if not REPORT_PDF.exists():
        sys.exit(f"printing failed: {result.stderr}")
    pages = len(re.findall(rb"/Type\s*/Page[^s]", REPORT_PDF.read_bytes()))
    print(f"wrote {REPORT_PDF} ({pages} pages)")


if __name__ == "__main__":
    main()
