"""Generate the Lab 08 report (global convexity tests) as a PDF.

The report is built as HTML with explicit A4 pages and printed to PDF by a headless
Chromium-based browser (Microsoft Edge or Google Chrome). Inputs are the files written by the
lab08 executable:

    build/lab08.exe --seed 20260404

and, for the comparison with earlier methods, the evaluation files of assignments 6 and 7. The plots of the
best solutions are the SVG files the executable writes to evaluation/plots.

Usage: python generate_report.py [--html-only]
The browser can be chosen with the REPORT_BROWSER environment variable.
"""

from __future__ import annotations

import csv
import html
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
EVALUATION = ROOT / "evaluation"
LAB06 = ROOT.parent / "lab-06-msls-and-ils" / "evaluation"
LAB07 = ROOT.parent / "lab-07-large-neighborhood" / "evaluation"
DATA_DIR = ROOT.parent / "problem-description" / "data"
CHECKER = DATA_DIR / "Solution checker.xlsx"
BUILD = ROOT / ".report-build"
REPORT_HTML = BUILD / "report.html"
REPORT_PDF = ROOT / "report.pdf"

AUTHORS = (("Paweł Świątek", "160301"), ("Jędrzej Szmidt", "160292"))
REPOSITORY_URL = "https://github.com/Flat-Earther/Evolutionary-Computation/tree/main/lab-08-global-convexity"
INSTANCES = ("TSPA", "TSPB")
SELECTED = 100
GROUPS = 5  # Table 4: the local optima divided into fifths by their objective

# The three versions of similarity and the two measures, in the order of the charts.
VERSIONS = ("average", "best_local_optimum", "very_good")
MEASURES = ("edges", "nodes")
MEASURE_NAMES = {"edges": "common edges", "nodes": "common selected nodes"}
VERSION_NAMES = {"average": "average similarity to the other local optima",
                 "best_local_optimum": "similarity to the best local optimum",
                 "very_good": "similarity to the very good solution"}

BLUE = "#257de0"    # the local optima; edges only in the best local optimum
ORANGE = "#f47230"  # edges only in the very good solution (validated with BLUE for all pairs on white)
INK = "#191919"
SECONDARY = "#52514e"
NOT_SELECTED = "#c3c2b7"
NNBSP = "\u202f"     # narrow no-break space between thousands
JITTER = 0.3        # largest vertical spread of the points with an integer similarity


# ----------------------------------------------------------------------------------- data

def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        sys.exit(f"missing {path} - run the experiment first (see the README)")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def by_method(folder: Path, name: str) -> dict[str, dict[str, dict[str, str]]]:
    return {i: {r["method_name"]: r for r in read_csv(folder / f"{i}_{name}.csv")} for i in INSTANCES}


def pearson(x: list[float], y: list[float]) -> float:
    mx, my = mean(x), mean(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy)


class Data:
    def __init__(self) -> None:
        self.optima = {i: read_csv(EVALUATION / f"{i}_local_optima.csv") for i in INSTANCES}
        self.correlations = {i: {(r["similarity_to"], r["measure"]): r for r in read_csv(EVALUATION / f"{i}_correlations.csv")}
                             for i in INSTANCES}
        self.summary = {i: {r["item"]: r["value"] for r in read_csv(EVALUATION / f"{i}_summary.csv")} for i in INSTANCES}
        self.stats = by_method(EVALUATION, "stats")
        self.times = by_method(EVALUATION, "times")
        self.lab06_stats = by_method(LAB06, "stats")
        self.lab06_times = by_method(LAB06, "times")
        self.ils_runs = sum(row["method_name"] == "ils" for row in read_csv(LAB06 / "TSPA_runs.csv"))
        # The best objective found by large neighbourhood search in assignment 7 (all versions and experiments).
        self.lab07_best = {i: min(round(float(row["min"])) for name in ("stats", "experiments")
                                  for row in read_csv(LAB07 / f"{i}_{name}.csv")) for i in INSTANCES}
        self.nodes = {i: load_nodes(i) for i in INSTANCES}
        self.checker = load_checker_tables()
        self.objectives = {i: [int(r["objective"]) for r in self.optima[i]] for i in INSTANCES}
        self.cycles = {i: [[int(v) for v in r["nodes"].split()] for r in self.optima[i]] for i in INSTANCES}
        self.check_correlations()
        for inst in INSTANCES:
            # The report describes the very good solution as the best solution of ILS in assignment 6.
            if (self.summary[inst]["very_good_source"] != f"lab-06-msls-and-ils/evaluation/results/{inst}_ils.csv"
                    or self.item(inst, "very_good_objective") != float(self.lab06_stats[inst]["ils"]["min"])):
                sys.exit(f"{inst}: the very good solution is not the best ILS solution of assignment 6; run lab08 "
                         f"without --very-good-dir")

    def count(self, inst: str) -> int:
        return len(self.optima[inst])

    def best(self, inst: str) -> int:
        return int(self.summary[inst]["best_run"])

    def item(self, inst: str, name: str) -> float:
        return float(self.summary[inst][name])

    def r(self, inst: str, version: str, measure: str) -> float:
        return float(self.correlations[inst][(version, measure)]["pearson"])

    def series(self, inst: str, version: str, measure: str) -> tuple[list[float], list[float]]:
        """The points of one chart: objective and similarity of every local optimum that is compared."""
        column = f"{version}_{measure}" if version != "best_local_optimum" else f"best_{measure}"
        xs, ys = [], []
        for row in self.optima[inst]:
            if row[column] != "":
                xs.append(float(row["objective"]))
                ys.append(float(row[column]))
        return xs, ys

    def check_correlations(self) -> None:
        """The correlation coefficients written by the program, recomputed from its per-solution values."""
        for inst in INSTANCES:
            if len(self.correlations[inst]) != len(VERSIONS) * len(MEASURES):
                sys.exit(f"{inst}: expected {len(VERSIONS) * len(MEASURES)} correlation coefficients")
            for version in VERSIONS:
                for measure in MEASURES:
                    xs, ys = self.series(inst, version, measure)
                    row = self.correlations[inst][(version, measure)]
                    if len(xs) != int(row["points"]) or abs(pearson(xs, ys) - float(row["pearson"])) > 1e-5:
                        sys.exit(f"{inst} {version} {measure}: the correlation does not match the program's values")
            if any(row["best_edges"] == "" for k, row in enumerate(self.optima[inst]) if k != self.best(inst)):
                sys.exit(f"{inst}: missing similarity to the best local optimum")


def load_nodes(instance: str) -> list[tuple[int, int, int]]:
    nodes = []
    for line in (DATA_DIR / "example" / f"{instance}.csv").read_text(encoding="utf-8").splitlines():
        parts = line.replace(",", ";").split(";")
        if len(parts) >= 3 and parts[0].strip():
            nodes.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return nodes


def read_route(instance: str, name: str) -> list[int]:
    path = EVALUATION / "results" / f"{instance}_{name}.csv"
    if not path.exists():
        sys.exit(f"missing {path} - run the experiment first (see the README)")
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


def edge_set(cycle: list[int]) -> set[frozenset[int]]:
    return {frozenset((cycle[k], cycle[(k + 1) % len(cycle)])) for k in range(len(cycle))}


# ----------------------------------------------------------------------------- formatting

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def num(value: float, decimals: int = 0) -> str:
    """Number with narrow no-break spaces between thousands and a minus sign."""
    return f"{value:,.{decimals}f}".replace(",", NNBSP).replace("-", "−")


def signed(value: float, decimals: int = 3) -> str:
    return f"{value:.{decimals}f}".replace("-", "−")


def both(values) -> str:
    """One value per instance, in the order TSPA / TSPB."""
    return " / ".join(values(inst) for inst in INSTANCES)


def count_text(count: int, total: int) -> str:
    return f"all {total}" if count == total else f"{count} of the {total}"


def version_title(data: Data, inst: str, version: str) -> str:
    count = data.count(inst)
    if version == "average":
        return f"Average similarity to the other {num(count - 1)} local optima"
    if version == "best_local_optimum":
        return (f"Similarity to the best local optimum (f = {num(data.item(inst, 'best_objective'))}; it is left out, "
                f"{num(count - 1)} points)")
    return f"Similarity to the very good solution (the best solution of ILS, f = {num(data.item(inst, 'very_good_objective'))})"


# ------------------------------------------------------------------------------- figures

def embedded_plot(inst: str, name: str, label: str) -> str:
    """The program's plot of a solution (evaluation/plots), inlined. Its small title is dropped (the
    card header repeats it) and the view is cropped to the plotted area."""
    path = EVALUATION / "plots" / f"{inst}_{name}.svg"
    if not path.exists():
        sys.exit(f"missing {path} - run the lab08 experiment first (see the README)")
    svg = re.sub(r"<text\b.*?</text>\s*", "", path.read_text(encoding="utf-8"), flags=re.S)
    opening = f'<svg class="plot" viewBox="26 26 848 848" role="img" aria-label="{esc(inst + ": " + label)}">'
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
    raw = max(span, 1e-9) / ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if factor * magnitude >= raw:
            return factor * magnitude
    return 10 * magnitude


def key(symbol: str, label: str, box: int = 22) -> str:
    return f'<span class="key"><svg width="{box}" height="12" viewBox="0 0 {box} 12">{symbol}</svg>{label}</span>'


def comparison_figure(data: Data) -> str:
    """The best local optimum and the very good solution drawn over each other: what the two similarity
    measures count."""
    cells = []
    for inst in INSTANCES:
        nodes = data.nodes[inst]
        local = data.cycles[inst][data.best(inst)]
        good = read_route(inst, "very_good")
        width, height, pad = 330.0, 172.0, 7.0
        max_x, max_y = max(n[0] for n in nodes), max(n[1] for n in nodes)
        scale = min((width - 2 * pad) / max_x, (height - 2 * pad) / max_y)

        def at(node: int) -> tuple[float, float]:
            return pad + nodes[node][0] * scale, height - pad - nodes[node][1] * scale

        def line(edge: frozenset[int], style: str) -> str:
            (xa, ya), (xb, yb) = (at(node) for node in edge)
            return f'<line x1="{xa:.1f}" y1="{ya:.1f}" x2="{xb:.1f}" y2="{yb:.1f}" {style}/>'

        def dot(node: int, radius: float, style: str) -> str:
            x, y = at(node)
            return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius}" {style}/>'

        local_edges, good_edges = edge_set(local), edge_set(good)
        local_nodes, good_nodes = set(local), set(good)
        parts = [line(e, f'stroke="{BLUE}" stroke-width="1.7"') for e in local_edges - good_edges]
        parts += [line(e, f'stroke="{ORANGE}" stroke-width="1.7"') for e in good_edges - local_edges]
        parts += [line(e, f'stroke="{INK}" stroke-width="1.3"') for e in local_edges & good_edges]
        parts += [dot(v, 1.3, f'fill="{NOT_SELECTED}"') for v in range(len(nodes)) if v not in local_nodes | good_nodes]
        parts += [dot(v, 1.9, f'fill="{INK}"') for v in local_nodes & good_nodes]
        parts += [dot(v, 2.9, f'fill="{BLUE}" stroke="#ffffff" stroke-width="1"') for v in local_nodes - good_nodes]
        parts += [dot(v, 2.9, f'fill="{ORANGE}" stroke="#ffffff" stroke-width="1"') for v in good_nodes - local_nodes]
        common_edges, common_nodes = len(local_edges & good_edges), len(local_nodes & good_nodes)
        if (common_edges, common_nodes) != (int(data.item(inst, "best_very_good_common_edges")),
                                            int(data.item(inst, "best_very_good_common_nodes"))):
            sys.exit(f"{inst}: the similarity of the best local optimum and the very good solution does not match")
        cells.append(f'<div><div class="cardhead"><b>{inst}</b>: {common_edges} common edges, {common_nodes} common '
                     f'selected nodes</div><svg class="diagram" viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
                     f'aria-label="{inst}: the best local optimum and the very good solution">{"".join(parts)}</svg></div>')
    legend = (key(f'<line x1="1" y1="6" x2="21" y2="6" stroke="{INK}" stroke-width="1.4"/><circle cx="11" cy="6" r="2.2" '
                  f'fill="{INK}"/>', "in both solutions")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" stroke="{BLUE}" stroke-width="1.8"/><circle cx="11" cy="6" r="3" '
                    f'fill="{BLUE}"/>', "only in the best local optimum")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" stroke="{ORANGE}" stroke-width="1.8"/><circle cx="11" cy="6" '
                    f'r="3" fill="{ORANGE}"/>', "only in the very good solution")
              + key(f'<circle cx="6" cy="6" r="1.6" fill="{NOT_SELECTED}"/>', "selected in neither", 12))
    return f'<div class="legend">{legend}</div><div class="diagrams">{"".join(cells)}</div>'


def scatter_chart(data: Data, inst: str, version: str, measure: str, x_low: float, x_high: float,
                  x_step: float) -> str:
    """Similarity of the local optima against their objective, with the least-squares line. Integer similarities are
    drawn spread vertically by at most JITTER, so that points with the same value stay visible."""
    xs, ys = data.series(inst, version, measure)
    width, height = 330.0, 250.0
    left, right, top, bottom = 34.0, 312.0, 8.0, 218.0
    spread = random.Random(f"{inst}/{version}/{measure}")
    integer = all(value.is_integer() for value in ys)
    drawn = [value + (spread.uniform(-JITTER, JITTER) if integer else 0.0) for value in ys]
    mx, my = mean(xs), mean(ys)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)
    x1, x2 = min(xs), max(xs)
    y1, y2 = my + slope * (x1 - mx), my + slope * (x2 - mx)
    shown = drawn + [y1, y2]  # the vertical scale holds every drawn point and the whole line
    y_step = nice_step(max(shown) - min(shown), 5)
    y_low, y_high = math.floor(min(shown) / y_step) * y_step, math.ceil(max(shown) / y_step) * y_step
    if y_high - y_low < 2 * y_step:
        y_high = y_low + 2 * y_step

    def x(value: float) -> float:
        return left + (right - left) * (value - x_low) / (x_high - x_low)

    def y(value: float) -> float:
        return bottom - (bottom - top) * (value - y_low) / (y_high - y_low)

    parts = []
    tick = y_low
    while tick <= y_high + 1e-9:
        parts.append(f'<line x1="{left}" y1="{y(tick):.1f}" x2="{right}" y2="{y(tick):.1f}" stroke="#e7e7e7" '
                     f'stroke-width="1"/><text x="{left - 5}" y="{y(tick) + 3.3:.1f}" text-anchor="end" '
                     f'class="tick">{num(tick, 0 if y_step >= 1 else 1)}</text>')
        tick += y_step
    tick = x_low
    while tick <= x_high + 1e-9:
        parts.append(f'<line x1="{x(tick):.1f}" y1="{top}" x2="{x(tick):.1f}" y2="{bottom}" stroke="#e7e7e7" '
                     f'stroke-width="1"/><text x="{x(tick):.1f}" y="{bottom + 12}" text-anchor="middle" '
                     f'class="tick">{num(tick)}</text>')
        tick += x_step
    parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#c2c2c2" stroke-width="1"/>'
                 f'<text x="{right}" y="{bottom + 26}" text-anchor="end" class="axis">objective f of the local optimum'
                 f'</text>')
    parts.append(f'<g fill="{BLUE}" fill-opacity="0.38">' +
                 "".join(f'<circle cx="{x(a):.1f}" cy="{y(b):.1f}" r="1.75"/>' for a, b in zip(xs, drawn)) + "</g>")
    segment = f'x1="{x(x1):.1f}" y1="{y(y1):.1f}" x2="{x(x2):.1f}" y2="{y(y2):.1f}"'
    parts.append(f'<line {segment} stroke="#ffffff" stroke-width="4.2" stroke-linecap="round"/>'
                 f'<line {segment} stroke="{INK}" stroke-width="1.8" stroke-linecap="round"/>')
    r = data.r(inst, version, measure)
    label = f"{inst}: {MEASURE_NAMES[measure]} against the objective, {VERSION_NAMES[version]}, r = {r:.3f}"
    return (f'<div class="chart"><div class="cardhead"><span><b>{MEASURE_NAMES[measure].capitalize()}</b></span>'
            f'<span>r = <b>{signed(r)}</b></span></div><svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" '
            f'role="img" aria-label="{esc(label)}">{"".join(parts)}</svg></div>')


def scatter_figure(data: Data, inst: str) -> str:
    objectives = data.objectives[inst]
    x_step = nice_step(max(objectives) - min(objectives), 6)
    x_low = math.floor(min(objectives) / x_step) * x_step
    x_high = math.ceil(max(objectives) / x_step) * x_step
    rows = []
    for letter, version in zip("abc", VERSIONS):
        charts = "".join(scatter_chart(data, inst, version, measure, x_low, x_high, x_step) for measure in MEASURES)
        rows.append(f'<div class="rowtitle">({letter}) {version_title(data, inst, version)}</div>'
                    f'<div class="charts">{charts}</div>')
    legend = (key(f'<circle cx="6" cy="6" r="2.6" fill="{BLUE}" fill-opacity="0.6"/>', "a local optimum", 12)
              + key(f'<line x1="1" y1="6" x2="21" y2="6" stroke="{INK}" stroke-width="1.8"/>', "least-squares line")
              + '<span>r: Pearson’s correlation coefficient. Each chart has its own vertical scale. In (b) and (c), '
                f'where the similarity is an integer, points are spread vertically by at most ±{JITTER:g} so that equal values '
                f'stay visible; r and the line use the exact values.</span>')
    return f'<div class="legend">{legend}</div>{"".join(rows)}'


# --------------------------------------------------------------------------------- pages

class Report:
    def __init__(self) -> None:
        self.pages: list[str] = []

    def page(self, body: str) -> None:
        number = len(self.pages) + 1
        footer = (f'<div class="footer"><span>Evolutionary Computation · Assignment 8 · Global convexity tests</span>'
                  f'<span>{esc(AUTHORS[0][0])}, {esc(AUTHORS[1][0])} · page {number}</span></div>')
        self.pages.append(f'<section class="page" id="page-{number}"><div class="content">{body}</div>{footer}'
                          f'</section>')


def first_page(report: Report, data: Data) -> None:
    authors = " &nbsp;·&nbsp; ".join(f"{esc(name)} ({esc(index)})" for name, index in AUTHORS)
    count = data.count("TSPA")
    m, n = SELECTED, len(data.nodes["TSPA"])
    better = all(data.item(i, "very_good_objective") < data.lab07_best[i] for i in INSTANCES)
    lns_clause = (f", better than every solution of large neighbourhood search in assignment 7 (best: "
                  f"{both(lambda i: num(data.lab07_best[i]))})" if better else "")
    report.page(f"""
<div class="title">
  <div class="kicker">Evolutionary Computation · Assignment 8 · Report</div>
  <h1>Global convexity tests: correlation between the objective and the similarity of local optima</h1>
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
<h2>2. Task and method</h2>
<p>A search space is <b>globally convex</b> (has a "big valley" structure) if good solutions lie close to each other:
the better a solution, the more it has in common with other good solutions. This is tested with the correlation between
the objective of local optima and their similarity to good solutions (fitness–distance correlation). If good solutions
share many of their parts, it pays off to search near them and to keep what they have in common, as the recombination
of a hybrid evolutionary algorithm does (assignment 9).</p>
<ul>
<li><b>Local optima.</b> {num(count)} per instance, from random solutions by the <b>greedy local search</b>
(Section 2.1).</li>
<li><b>Two similarity measures</b> (Section 2.2): the number of <b>common edges</b> and of <b>common selected
nodes</b>.</li>
<li><b>Three versions of similarity</b> of every local optimum: (a) its <b>average similarity to all other local
optima</b>; (b) its similarity to the <b>best of the {num(count)} local optima</b>; (c) its similarity to a <b>very good
solution</b> generated by the best method so far: the best solution found by iterated local search (ILS) in assignment 6,
f = {both(lambda i: num(data.item(i, "very_good_objective")))} (TSPA / TSPB){lns_clause}. In (b) the best local optimum
itself is left out: it would be an outlier with 100 % similarity to itself.</li>
<li><b>12 charts</b> (2 instances × 3 versions × 2 measures) show the similarity (y-axis) against the objective (x-axis);
for each chart <b>Pearson’s correlation coefficient</b> r is computed (Table 3, Figures 2 and 3).</li>
</ul>
<h2>2.1 Greedy local search</h2>
<p>The <b>random starting solution</b> consists of m nodes drawn uniformly without repetition, in random order. The
<b>neighbourhood</b> is the one of the local searches of assignments 3–7:</p>
<ul>
<li><b>2-opt</b> (intra-route): two edges (a, b) and (c, d) of the cycle without a common node are replaced by (a, c)
and (b, d), which reverses the path between them; Δ = d(a, c) + d(b, d) − d(a, b) − d(c, d);
m(m − 3) / 2 = {num(m * (m - 3) // 2)} moves.</li>
<li><b>Exchange</b> (inter-route): a selected node u with neighbours p and s is replaced by a node v that is not
selected; Δ = d(p, v) + d(v, s) − d(p, u) − d(u, s) + c(v) − c(u); m(n − m) = {num(m * (n - m))} moves.</li>
</ul>
<p>The search is <b>greedy</b>: in every iteration the {num(m * (m - 3) // 2 + m * (n - m))} moves are browsed in a new,
uniformly random order, and the <b>first move with Δ &lt; 0</b> is applied. The search stops when a whole iteration
finds no improving move; the solution is then a local optimum of the neighbourhood.</p>""")


def method_pages(report: Report, data: Data) -> None:
    m = SELECTED
    report.page(f"""
<h2>2.2 Similarity measures</h2>
<p>Let E(S) be the set of the m edges of the cycle S, as unordered pairs of nodes, and V(S) the set of its m selected
nodes. For two solutions A and B:</p>
<ul>
<li><b>common edges</b>: |E(A) ∩ E(B)|, the number of edges that join the same two nodes in both cycles (in either
direction of travel);</li>
<li><b>common selected nodes</b>: |V(A) ∩ V(B)|, the number of nodes selected in both solutions.</li>
</ul>
<p>Both measures lie between 0 and m = {m}, so a value is also the percentage of the edges or nodes of a solution that the
other solution has as well. Two solutions with 100 common edges are the same cycle.</p>
<h2>2.3 Versions of similarity and the correlation coefficient</h2>
<p>For the local optima L<sub>1</sub>, ..., L<sub>N</sub> (N = {num(data.count("TSPA"))}) with objectives
f<sub>1</sub>, ..., f<sub>N</sub>, the best local optimum L<sub>b</sub> and the very good solution V, the similarity
sim (one of the two measures) gives three values per local optimum:</p>
<p class="formula small">(a) s<sub>k</sub> = (1 / (N − 1)) Σ<sub>j ≠ k</sub> sim(L<sub>k</sub>, L<sub>j</sub>)
&nbsp;&nbsp;&nbsp;&nbsp; (b) s<sub>k</sub> = sim(L<sub>k</sub>, L<sub>b</sub>) for k ≠ b
&nbsp;&nbsp;&nbsp;&nbsp; (c) s<sub>k</sub> = sim(L<sub>k</sub>, V)</p>
<p>Each chart shows the points (f<sub>k</sub>, s<sub>k</sub>), and the strength of the linear relation is measured with
Pearson’s correlation coefficient:</p>
<p class="formula">r = Σ<sub>k</sub> (f<sub>k</sub> − f̄)(s<sub>k</sub> − s̄) / √( Σ<sub>k</sub> (f<sub>k</sub> − f̄)² ·
Σ<sub>k</sub> (s<sub>k</sub> − s̄)² )</p>
<p>The objective is minimised, so <b>global convexity shows as a negative r</b>: the lower (better) the objective, the
more similar the local optimum. r = −1 would be a perfect linear relation, r = 0 no linear relation. Figure 1 shows what
the measures count for the best local optimum and the very good solution.</p>
<div class="tablehead">Figure 1. The best of the {num(data.count("TSPA"))} local optima and the very good solution, drawn over
each other</div>
{comparison_figure(data)}""")


PSEUDOCODE = """<span class="c">Notation</span>
  n nodes, m = ⌈n/2⌉ selected; d(u, v) distance matrix; c(v) node cost; f objective
  S[0..m−1]  cycle of the selected nodes (positions modulo m);  N = 1000 local optima per instance

<b>RANDOM-SOLUTION</b>()
  Q <- random permutation of {0, ..., n−1};  return (Q[0], ..., Q[m−1])

<b>GREEDY-LOCAL-SEARCH</b>(S)
  M <- the moves of S: a 2-opt move for every pair of edges of S without a common node,
       an exchange for every selected node u and every node v that is not selected
  repeat
    improved <- false
    for t = 0, 1, ..., |M| − 1:                 <span class="c">// the moves in a new, uniformly random order</span>
      draw r uniformly from {t, ..., |M| − 1};  swap M[t] and M[r]
      if Δ(M[t]) < 0:  apply M[t] to S;  improved <- true;  break
  until not improved
  return S                                    <span class="c">// no move improves: a local optimum</span>

  2-OPT((a, b), (c, d)):  remove (a, b), (c, d); add (a, c), (b, d)
                          Δ = d(a, c) + d(b, d) − d(a, b) − d(c, d)
  EXCHANGE(u, v):         v (not selected) replaces u, which lies between p and s
                          Δ = d(p, v) + d(v, s) − d(p, u) − d(u, s) + c(v) − c(u)

<b>COMMON-EDGES</b>(A, B)
  count <- 0
  for every edge (u, v) of B:
    if v is one of the two neighbours of u in A:  count <- count + 1
  return count

<b>COMMON-NODES</b>(A, B)
  return |V(A) ∩ V(B)|                         <span class="c">// bit sets of the selected nodes: AND and count the ones</span>

<b>PEARSON</b>(x, y)
  return Σ (x[k] − x̄)(y[k] − ȳ) / √( Σ (x[k] − x̄)² · Σ (y[k] − ȳ)² )

<b>GLOBAL-CONVEXITY-TEST</b>(instance)
  for k = 1, ..., N:  L[k] <- GREEDY-LOCAL-SEARCH(RANDOM-SOLUTION())
  b <- the index of the best local optimum (the first one if several are equal)
  V <- the best solution of ILS (assignment 6)
  for sim in (COMMON-EDGES, COMMON-NODES):
    for k = 1, ..., N:
      average[k] <- (1 / (N − 1)) Σ_{j ≠ k} sim(L[k], L[j])
      to_best[k] <- sim(L[k], L[b])           <span class="c">// not for k = b</span>
      to_good[k] <- sim(L[k], V)
    for s in (average, to_best, to_good):
      chart of the points (f(L[k]), s[k]);  r <- PEARSON((f(L[k]))_k, (s[k])_k)"""


def algorithm_pages(report: Report, data: Data) -> None:
    pairs = int(data.item("TSPA", "pairs"))
    report.page(f"""
<h2>3. Algorithms (pseudocode)</h2>
<pre class="code">{PSEUDOCODE}</pre>
<h2>3.1 Implementation</h2>
<ul>
<li><b>Random order.</b> The moves are kept in one array and identified by their positions: two edge indices for 2-opt,
and a position in the cycle and an index in the list of not selected nodes for an exchange. Every identifier stays a
valid move after any move is applied, so the array is never rebuilt: each iteration draws the next move uniformly from
the moves not yet browsed (a lazy Fisher–Yates shuffle), whatever order the array was left in. A 2-opt move reverses
the shorter of the two paths between the removed edges.</li>
<li><b>Similarity.</b> Every solution is stored as a bit set of its selected nodes and the two neighbours of each node.
Common nodes: a bitwise AND of four 64-bit words and a population count; common edges: the {SELECTED} edges of one cycle
looked up among the neighbours in the other. All {num(pairs)} pairs were compared in
{both(lambda i: num(data.item(i, "similarity_ms"), 1))} ms (TSPA / TSPB).</li>
<li><b>Verification.</b> Tests on small random instances compared every Δ and applied move with a direct computation
and checked that an iteration picks each improving move with the same probability (χ² tests). All
{num(sum(data.count(i) for i in INSTANCES))} local optima were checked to be valid cycles of 100 distinct nodes with the
reported objective, on which the steepest local search with the same neighbourhood finds no improving move.
The report generator recomputes every r from the program's similarities, and all similarities were recomputed
independently from the node lists.</li>
</ul>""")


def objective_cell(row: dict[str, str]) -> str:
    return f"{num(float(row['avg']), 2)} ({num(float(row['min']))} – {num(float(row['max']))})"


def range_cell(values: list[float], decimals: int = 0) -> str:
    """Average with the given decimals, and the range of values that are integers."""
    return f"{num(mean(values), decimals)} ({num(min(values))} – {num(max(values))})"


def experiment_page(report: Report, data: Data) -> None:
    def column(inst: str, name: str) -> list[float]:
        return [float(row[name]) for row in data.optima[inst]]

    def rows(cells) -> str:
        return "".join(f"<tr><th>{label}</th>" + "".join(f"<td>{cell(i)}</td>" for i in INSTANCES) + "</tr>"
                       for label, cell in cells)

    table1 = rows((
        (f"Greedy local search from random solutions: the {num(data.count('TSPA'))} local optima",
         lambda i: objective_cell(data.stats[i]["greedy_ls"])),
        ("Steepest local search from random solutions (assignment 6; same neighbourhood)",
         lambda i: objective_cell(data.lab06_stats[i]["local_search"])),
        (f"Iterated local search, ILS (assignment 6, {data.ils_runs} runs); its best solution is the very good solution",
         lambda i: objective_cell(data.lab06_stats[i]["ils"])),
    ))
    table2 = rows((
        ("Running time of one run [ms]", lambda i: f"{float(data.times[i]['greedy_ls']['average_ms']):.2f} "
                                                   f"({float(data.times[i]['greedy_ls']['minimum_ms']):.2f} – "
                                                   f"{float(data.times[i]['greedy_ls']['maximum_ms']):.2f})"),
        ("Moves applied", lambda i: range_cell(column(i, "moves"), 1)),
        ("Moves browsed (Δ evaluated)", lambda i: range_cell(column(i, "browsed"))),
        ("Distinct local optima", lambda i: f"{num(data.item(i, 'distinct_local_optima'))} of {num(data.count(i))}"),
    ))
    difference = {i: 100 * (float(data.stats[i]["greedy_ls"]["avg"]) / float(data.lab06_stats[i]["local_search"]["avg"]) - 1)
                  for i in INSTANCES}
    if all(d > 0 for d in difference.values()):
        relation = f"higher by {both(lambda i: f'{difference[i]:.1f}')} %"
    elif all(d < 0 for d in difference.values()):
        relation = f"lower by {both(lambda i: f'{-difference[i]:.1f}')} %"
    else:
        relation = f"different by {both(lambda i: f'{difference[i]:+.1f}'.replace('-', '−'))} %"
    all_distinct = all(int(data.item(i, "distinct_local_optima")) == data.count(i) for i in INSTANCES)
    distinct_text = f" All {num(data.count('TSPA'))} local optima of each instance are different." if all_distinct else ""
    report.page(f"""
<h2>4. Computational experiment</h2>
<ul>
<li><b>Local optima.</b> {num(data.count("TSPA"))} runs of the greedy local search per instance, each from its own random
solution (Mersenne Twister, seeded with the run number, the instance and seed 20260404).</li>
<li><b>Very good solution.</b> The best solution of the {data.ils_runs} ILS runs of assignment 6, read from its evaluation
files and checked again (objective {both(lambda i: num(data.item(i, "very_good_objective")))}, also a local optimum of
the same neighbourhood).</li>
<li><b>Environment.</b> AMD Ryzen 7 7840HS, Windows 11, mains power; GCC 16.2 (MSYS2 UCRT64), CMake Release build
(<span class="nowrap">-O3 -march=x86-64-v2</span>), single thread.</li>
</ul>
<p>Table 1 compares the local optima with the solutions of earlier methods, and Table 2 shows the work of the greedy local
search. The local optima of the greedy local search are of similar quality as those of the steepest local search of
assignment 6, which uses the same neighbourhood: the average objective is {relation} (TSPA / TSPB).{distinct_text}</p>
<table class="results">
<caption>Table 1. Objective: average (minimum – maximum)</caption>
<thead><tr><th>Method</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody>{table1}</tbody></table>
<table class="results">
<caption>Table 2. Greedy local search, per run: average (minimum – maximum)</caption>
<thead><tr><th></th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody>{table2}</tbody></table>
<p>The running time includes the generation of the random solution. A run browses most moves near its end, where few moves
improve: the last iteration browses all {num(int(data.item("TSPA", "neighbourhood_size")))} of them.</p>""")


def fifths(data: Data, inst: str) -> list[list[int]]:
    """The local optima divided into GROUPS groups of equal size by their objective, the best group first."""
    order = sorted(range(data.count(inst)), key=lambda k: (data.objectives[inst][k], k))
    size = data.count(inst) // GROUPS
    return [order[g * size:(g + 1) * size] for g in range(GROUPS)]


def group_mean(data: Data, inst: str, group: list[int], version: str, measure: str) -> float:
    """Average similarity of a group of local optima (the best local optimum is not compared with itself)."""
    column = f"best_{measure}" if version == "best_local_optimum" else f"{version}_{measure}"
    return mean(float(data.optima[inst][k][column]) for k in group if data.optima[inst][k][column] != "")


def results_pages(report: Report, data: Data) -> None:
    strongest = {i: min(((v, ms) for v in VERSIONS for ms in MEASURES), key=lambda k: data.r(i, *k)) for i in INSTANCES}
    rows = []
    for letter, version in zip("abc", VERSIONS):
        rows.append(f'<tr class="group"><th colspan="5">({letter}) {VERSION_NAMES[version]}</th></tr>')
        for measure in MEASURES:
            cells = []
            for inst in INSTANCES:
                r = data.r(inst, version, measure)
                bold = " class=best" if strongest[inst] == (version, measure) else ""
                cells.append(f"<td{bold}>{signed(r)}</td>")
            for inst in INSTANCES:
                row = data.correlations[inst][(version, measure)]
                decimals = 1 if version == "average" else 0
                cells.append(f"<td>{num(float(row['average']), 1)} ({num(float(row['minimum']), decimals)} – "
                             f"{num(float(row['maximum']), decimals)})</td>")
            rows.append(f'<tr class="member"><th>{MEASURE_NAMES[measure].capitalize()}</th>{"".join(cells)}</tr>')
    table3 = "".join(rows)
    values = [data.r(i, v, ms) for i in INSTANCES for v in VERSIONS for ms in MEASURES]
    negatives = sum(value < 0 for value in values)

    rows = []
    decreasing = 0
    names = ["1 (best)"] + [str(g) for g in range(2, GROUPS)] + [f"{GROUPS} (worst)"]
    for inst in INSTANCES:
        groups = fifths(data, inst)
        rows.append(f'<tr class="group"><th colspan="7">{inst}</th></tr>')
        for name, group in zip(names, groups):
            low, high = data.objectives[inst][group[0]], data.objectives[inst][group[-1]]
            cells = "".join(f"<td>{num(group_mean(data, inst, group, v, ms), 1)}</td>" for v in VERSIONS for ms in MEASURES)
            rows.append(f'<tr class="member"><th>{name}: {num(low)} – {num(high)}</th>{cells}</tr>')
        for version in VERSIONS:
            for measure in MEASURES:
                means = [group_mean(data, inst, group, version, measure) for group in groups]
                decreasing += all(a > b for a, b in zip(means, means[1:]))
    table4 = "".join(rows)
    columns = len(INSTANCES) * len(VERSIONS) * len(MEASURES)
    size = data.count("TSPA") // GROUPS

    report.page(f"""
<h2>5. Results</h2>
<table class="results compact">
<caption>Table 3. Pearson’s correlation coefficient r between the objective and the similarity, and the similarity: average
(minimum – maximum) over the local optima. The strongest correlation of each instance is in bold.</caption>
<thead><tr><th rowspan="2">Similarity</th><th colspan="2">r</th><th colspan="2">Similarity (common edges or nodes)</th></tr>
<tr><th>TSPA</th><th>TSPB</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody>{table3}</tbody></table>
<p>{count_text(negatives, len(values)).capitalize()} correlation coefficients are negative, from {signed(max(values))} to
{signed(min(values))}: on both instances and with both measures, <b>better local optima are more similar</b> to the other
local optima, to the best local optimum and to the very good solution. Figures 2 and 3 show the 12 charts.</p>
<table class="results compact">
<caption>Table 4. Average similarity in each fifth of the local optima ordered by the objective ({num(size)} local optima
each, the objective range after the number)</caption>
<thead><tr><th rowspan="2">Fifth: objective</th><th colspan="2">(a) average similarity</th><th colspan="2">(b) to the best
local optimum</th><th colspan="2">(c) to the very good solution</th></tr>
<tr><th>edges</th><th>nodes</th><th>edges</th><th>nodes</th><th>edges</th><th>nodes</th></tr></thead>
<tbody>{table4}</tbody></table>
<p>Table 4 shows the relation without assuming that it is linear: in {count_text(decreasing, columns)} columns (instance,
version and measure) the average similarity decreases from every fifth to the next, from the best local optima to the
worst.</p>""")
    for number, inst in zip((2, 3), INSTANCES):
        report.page(f"""
<div class="tablehead">Figure {number}. {inst}: similarity of the {num(data.count(inst))} local optima against their
objective</div>
{scatter_figure(data, inst)}""")


def best_solution_pages(report: Report, data: Data) -> list[str]:
    """The program's plots of the best local optimum and of the very good solution, the node lists and a check with
    the solution checker's data and formulas. Returns a description of every problem found (expected: none)."""
    problems = []
    blocks = []
    for inst in INSTANCES:
        cards = []
        for name, title, reported in (
                ("greedy_ls", f"Best of the {num(data.count(inst))} local optima", round(float(data.stats[inst]["greedy_ls"]["min"]))),
                ("very_good", "Very good solution (best solution of ILS)", round(data.item(inst, "very_good_objective")))):
            route = read_route(inst, name)
            checked = checker_objective(data.checker[inst], route)
            if checked == reported:
                status = f"f = {num(reported)} · checker: {num(checked)} ✓"
            else:
                found = "not a valid solution" if checked is None else f"checker {num(checked)} ≠ {num(reported)}"
                status = f'<span class="bad">{found}</span>'
                problems.append(f"{inst} {name}: {found}")
            cards.append(f'<div class="card"><div class="cardhead"><b>{inst}</b>: {title}</div>'
                         f'<div class="status">{status}</div>{embedded_plot(inst, name, title)}'
                         f'<div class="nodes">{" ".join(str(node) for node in route)}</div></div>')
        blocks.append(f'<div class="cards2">{"".join(cards)}</div>')
    report.page(f"<h2>6. Best solutions</h2><p>The best local optimum of the greedy local search and the very good solution "
                f"of each instance, as plotted by the program, with the objective f, the objective computed by the solution "
                f"checker and the node list. Node indices start from 0; the cycle returns from the last listed node to the "
                f"first.</p>{plot_legend(data.nodes['TSPA'])}{''.join(blocks)}")
    return problems


def conclusions_page(report: Report, data: Data, problems: list[str]) -> None:
    def r(inst: str, version: str, measure: str) -> float:
        return data.r(inst, version, measure)

    def avg(inst: str, version: str, measure: str) -> float:
        return float(data.correlations[inst][(version, measure)]["average"])

    values = [r(i, v, ms) for i in INSTANCES for v in VERSIONS for ms in MEASURES]
    negatives = sum(value < 0 for value in values)

    def strength(value: float) -> str:
        size = abs(value)
        return ("negligible" if size < 0.1 else "weak" if size < 0.3 else "moderate" if size < 0.5 else
                "fairly strong" if size < 0.7 else "strong")

    weakest, strongest = min(values, key=abs), max(values, key=abs)
    scale = strength(weakest) if strength(weakest) == strength(strongest) else f"{strength(weakest)} to {strength(strongest)}"
    if negatives == len(values):
        heading = "The search space shows global convexity."
    elif negatives > len(values) / 2:
        heading = "The search space mostly shows global convexity."
    else:
        heading = "The search space does not show global convexity."
    convex_text = (f"<b>{heading}</b> {count_text(negatives, len(values)).capitalize()} correlation coefficients are negative, "
                   f"from {signed(max(values))} to {signed(min(values))} ({scale} correlations): the better a local optimum, "
                   f"the more edges and selected nodes it tends to share with the other local optima, with the best of them "
                   f"and with the very good solution. The relation is far from deterministic: local optima of the same "
                   f"quality differ widely in their similarity (Figures 2 and 3).")

    groups = {i: fifths(data, i) for i in INSTANCES}

    def fifth_mean(inst: str, measure: str, which: int) -> float:
        return group_mean(data, inst, groups[inst][which], "average", measure)

    group_text = (f"<b>Good local optima resemble each other more than poor ones.</b> The best fifth of the local optima "
                  f"share on average {both(lambda i: num(fifth_mean(i, 'edges', 0), 1))} edges and "
                  f"{both(lambda i: num(fifth_mean(i, 'nodes', 0), 1))} selected nodes with the other local optima "
                  f"(TSPA / TSPB), the worst fifth only {both(lambda i: num(fifth_mean(i, 'edges', -1), 1))} edges and "
                  f"{both(lambda i: num(fifth_mean(i, 'nodes', -1), 1))} nodes (Table 4).")

    nodes_level = both(lambda i: num(avg(i, "average", "nodes"), 1))
    edges_level = both(lambda i: num(avg(i, "average", "edges"), 1))
    level_text = (f"<b>The selected nodes are much more alike than the cycles.</b> Two local optima have on average "
                  f"{nodes_level} of their {SELECTED} selected nodes in common, but only {edges_level} edges (TSPA / TSPB): "
                  f"which nodes to select is largely decided by their costs and positions, while the order of the nodes "
                  f"varies much more between local optima.")

    def stronger_measure(version: str) -> str:
        edges = [r(i, version, "edges") for i in INSTANCES]
        nodes = [r(i, version, "nodes") for i in INSTANCES]
        if all(e < n for e, n in zip(edges, nodes)):
            return "edges"
        if all(n < e for e, n in zip(edges, nodes)):
            return "nodes"
        return "mixed"

    outcomes = {version: stronger_measure(version) for version in VERSIONS}
    if set(outcomes.values()) == {"edges"}:
        measure_heading = "Common edges correlate more strongly with the objective than common nodes."
    elif set(outcomes.values()) == {"nodes"}:
        measure_heading = "Common nodes correlate more strongly with the objective than common edges."
    else:
        measure_heading = "Which measure correlates more strongly depends on the version."
    clauses = []
    for index, version in enumerate(VERSIONS):
        edges = " / ".join(signed(r(i, version, "edges")) for i in INSTANCES)
        nodes = " / ".join(signed(r(i, version, "nodes")) for i in INSTANCES)
        where = f"in the {VERSION_NAMES[version]}"
        values = "TSPA / TSPB: r =" if index == 0 else "r ="
        if outcomes[version] == "edges":
            clauses.append(f"{where}, common edges correlated more strongly ({values} {edges}, against {nodes} for "
                           f"nodes)")
        elif outcomes[version] == "nodes":
            clauses.append(f"{where}, common nodes correlated more strongly ({values} {nodes}, against {edges} for "
                           f"edges)")
        else:
            clauses.append(f"{where}, neither measure was stronger on both instances ({values} {edges} for edges, "
                           f"{nodes} for nodes)")
    listed = "; ".join(clauses)
    measure_text = f"<b>{measure_heading}</b> " + listed[0].upper() + listed[1:] + "."

    weakest_count = sum(abs(r(i, "best_local_optimum", ms)) < min(abs(r(i, "average", ms)), abs(r(i, "very_good", ms)))
                        for i in INSTANCES for ms in MEASURES)
    best_values = [r(i, "best_local_optimum", ms) for i in INSTANCES for ms in MEASURES]
    good_values = [r(i, "very_good", ms) for i in INSTANCES for ms in MEASURES]
    improvement = {i: 100 * (1 - data.item(i, "very_good_objective") / data.item(i, "best_objective")) for i in INSTANCES}
    if weakest_count == 4:
        version_heading = "The best local optimum is the weakest reference."
    else:
        version_heading = "The reference solution matters."
    version_text = (f"<b>{version_heading}</b> The similarity to the best local optimum correlated less strongly than both "
                    f"other versions in {count_text(weakest_count, 4)} cases (instance and measure), with r from "
                    f"{signed(max(best_values))} to {signed(min(best_values))}. It is the best of a sample of local optima of "
                    f"the same local search, so part of what it shares with others is probably accidental. The very good "
                    f"solution, found by a much stronger method and {both(lambda i: f'{improvement[i]:.1f}')} % better, gave "
                    f"r from {signed(max(good_values))} to {signed(min(good_values))}; the average similarity to the other "
                    f"local optima needs no good solution at all and gave {both(lambda i: signed(r(i, 'average', 'edges')))} "
                    f"for edges.")

    gap = {i: 100 * (data.item(i, "best_objective") / data.item(i, "very_good_objective") - 1) for i in INSTANCES}
    more = all(data.item(i, f"best_very_good_common_{ms}") > avg(i, "very_good", ms) for i in INSTANCES for ms in MEASURES)
    pair_text = (f"<b>Even the best local optimum differs from the very good solution in many edges.</b> It is "
                 f"{both(lambda i: f'{gap[i]:.1f}')} % worse (TSPA / TSPB) and shares "
                 f"{both(lambda i: num(data.item(i, 'best_very_good_common_edges')))} of its {SELECTED} edges and "
                 f"{both(lambda i: num(data.item(i, 'best_very_good_common_nodes')))} of its selected nodes with it "
                 f"(Figure 1)" + (f", more than an average local optimum ({both(lambda i: num(avg(i, 'very_good', 'edges'), 1))} "
                                  f"edges, {both(lambda i: num(avg(i, 'very_good', 'nodes'), 1))} nodes)" if more else "") +
                 ". Most of the selected nodes are the same, but the cycles differ in long stretches.")
    implication_text = ("<b>Consequences for the next methods.</b> Since good solutions share many nodes and edges, the parts "
                        "that two good parents have in common are likely parts of even better solutions. A recombination "
                        "operator that keeps the common nodes and edges of the parents and rebuilds the rest (assignment 9) "
                        "therefore starts close to good solutions, and so do perturbations that change only a small part of a "
                        "good solution, as in ILS and LNS. The selected nodes are the more stable part: the nodes that both "
                        "parents select are the safer part to keep.")
    checked = ("All solutions shown in Section 6 were checked with the provided solution checker (its node data and "
               "formulas, applied to the node lists): every one is a valid solution and the checker objective equals the "
               "reported one." if not problems else
               "The solution checker reported problems: " + "; ".join(esc(p) for p in problems) + ".")
    items = [convex_text, group_text, level_text, measure_text, version_text, pair_text, implication_text, checked]
    report.page('<h2>7. Conclusions</h2><ul class="conclusions">' + "".join(f"<li>{item}</li>" for item in items) +
                f'</ul><h2>8. Source code</h2><p>The complete source code, the evaluation files and this report '
                f'generator are available at <a href="{REPOSITORY_URL}">{esc(REPOSITORY_URL)}</a>. Build with CMake '
                f'(Release), then run <code>lab08 --seed 20260404</code> and <code>python generate_report.py</code>.</p>')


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
.title { border-bottom: 1.2pt solid #257de0; padding-bottom: 4mm; margin-bottom: 5mm; }
.kicker { font-size: 9pt; font-weight: 650; color: #256abf; letter-spacing: 0.04em; text-transform: uppercase; }
.meta { color: #52514e; font-size: 9.4pt; }
.formula { text-align: center; font-size: 11pt; margin: 2.5mm 0; }
.formula.small { font-size: 9.8pt; margin: 1.5mm 0 2.5mm; }
pre.code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 7.6pt; line-height: 1.36; background: #f7f7f5;
           border: 0.5pt solid #e1e0d9; border-radius: 2mm; padding: 2.6mm 3.4mm; margin: 0 0 3mm; white-space: pre; }
pre.code .c { color: #52514e; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
caption { caption-side: top; text-align: left; font-weight: 650; padding: 0 0 1.5mm; font-size: 9.2pt; }
table.results { margin: 0 0 4mm; font-size: 8.8pt; }
table.results th, table.results td { border-bottom: 0.5pt solid #e1e0d9; padding: 1.05mm 2mm; text-align: left; }
table.results thead th { background: #f0efec; font-weight: 650; border-bottom: 0.8pt solid #c3c2b7; }
table.results tbody th { font-weight: 500; }
table.results tr.group th { border-top: 0.9pt solid #c3c2b7; font-weight: 650; }
table.results tr.member th { font-weight: 500; padding-left: 6mm; }
table.results td { white-space: nowrap; }
table.results td.best { font-weight: 700; }
table.compact th, table.compact td { padding-left: 1.6mm; padding-right: 1.6mm; }
.tablehead { font-weight: 650; font-size: 9.2pt; margin: 0 0 1.5mm; }
svg.figure { width: 100%; height: auto; display: block; }
svg.figure text { font-family: "Segoe UI", system-ui, sans-serif; fill: #0b0b0b; font-variant-numeric: tabular-nums; }
svg.figure text.tick { font-size: 9.5px; fill: #52514e; }
svg.figure text.axis { font-size: 9.5px; fill: #52514e; }
.charts { display: grid; grid-template-columns: 1fr 1fr; gap: 0 6mm; margin-bottom: 1.5mm; }
.chart .cardhead { display: flex; justify-content: space-between; border-bottom: 0.5pt solid #e1e0d9; margin-bottom: 1mm; }
.diagrams { display: grid; grid-template-columns: 1fr 1fr; gap: 2.2mm 5mm; }
svg.diagram { width: 100%; height: auto; display: block; border: 0.5pt solid #e1e0d9; border-radius: 1mm; }
.cards2 { display: grid; grid-template-columns: 1fr 1fr; gap: 2mm 10mm; margin-bottom: 2.5mm; }
.rowtitle { font-weight: 650; font-size: 9.6pt; margin: 2.5mm 0 1.2mm; }
.legend { font-size: 8.2pt; margin: 0 0 2.5mm; display: flex; flex-wrap: wrap; align-items: center; gap: 1mm 3.5mm; }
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
    method_pages(report, data)
    algorithm_pages(report, data)
    experiment_page(report, data)
    results_pages(report, data)
    problems = best_solution_pages(report, data)
    conclusions_page(report, data, problems)
    document = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lab 08 — Global convexity tests'
                f'</title><style>{CSS}</style></head><body>{"".join(report.pages)}{OVERFLOW_SCRIPT}</body></html>')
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
