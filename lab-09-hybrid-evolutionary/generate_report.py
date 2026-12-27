"""Generate the Lab 09 report (hybrid evolutionary algorithm) as a PDF.

The report is built as HTML with explicit A4 pages and printed to PDF by a headless
Chromium-based browser (Microsoft Edge or Google Chrome). Inputs are the files written by the
lab09 executable:

    build/lab09.exe --seed 20260404 --experiments

and, for the comparison with earlier methods, the evaluation files of assignments 6 and 7. The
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
LAB07 = ROOT.parent / "lab-07-large-neighborhood" / "evaluation"
DATA_DIR = ROOT.parent / "problem-description" / "data"
CHECKER = DATA_DIR / "Solution checker.xlsx"
BUILD = ROOT / ".report-build"
REPORT_HTML = BUILD / "report.html"
REPORT_PDF = ROOT / "report.pdf"

AUTHORS = (("Paweł Świątek", "160301"), ("Jędrzej Szmidt", "160292"))
REPOSITORY_URL = "https://github.com/Flat-Earther/Evolutionary-Computation/tree/main/lab-09-hybrid-evolutionary"
INSTANCES = ("TSPA", "TSPB")
RUNS = 20
SELECTED = 100
POPULATION = 20
SEGMENT = 4         # nodes replaced by the mutation
STAGNATION_MS = 20  # restarts: time without a new best solution
THRESHOLD = 95      # similarity threshold: common edges

# Earlier methods: (evaluation folder, method id, label, short label).
MSLS, ILS = "msls", "ils"
LNS, LNS_REGIONS = "lns_subpaths_ls", "lns_regions_ls"
PREVIOUS = (
    (LAB06, MSLS, "Multiple start local search, MSLS (assignment 6)", "MSLS"),
    (LAB06, ILS, "Iterated local search, ILS (assignment 6)", "ILS"),
    (LAB07, LNS, "LNS, 3–5 subpaths, with local search (assignment 7)", "LNS, 3–5 subpaths"),
    (LAB07, LNS_REGIONS, "LNS, regions around bad nodes, with local search (assignment 7)", "LNS, regions"),
)

# Versions of HEA: id, label, short label, colour and marker. The colours are those of assignment 7 and an
# olive; every pair was validated for colour-vision deficiencies and normal vision, contrast on white >= 3:1.
OP1, OP2, OP2_PLAIN, OP2_MUT, OP3 = "hea_op1_ls", "hea_op2_ls", "hea_op2", "hea_op2_mut_ls", "hea_op3_ls"
VERSIONS = (
    (OP1, "Operator 1, with local search", "operator 1 + LS", "#2a78d6", "circle"),
    (OP2, "Operator 2, with local search", "operator 2 + LS", "#eb6834", "square"),
    (OP2_PLAIN, "Operator 2, without local search", "operator 2, no LS", "#00a888", "triangle"),
    (OP2_MUT, "Operator 2 with mutation, with local search", "operator 2 + mutation + LS", "#8e2c8a", "diamond"),
    (OP3, "Operator 3 (custom), with local search", "operator 3 + LS", "#5e6b00", "down"),
)
HEA = [v[0] for v in VERSIONS]
NAME = {OP1: "operator 1", OP2: "operator 2 with local search", OP2_PLAIN: "operator 2 without local search",
        OP2_MUT: "operator 2 with mutation", OP3: "operator 3"}
LABEL = {v[0]: v[1] for v in VERSIONS}
SHORT = {v[0]: v[2] for v in VERSIONS}
COLOR = {v[0]: v[3] for v in VERSIONS}
SHAPE = {v[0]: v[4] for v in VERSIONS}
REQUIRED = (OP1, OP2, OP2_PLAIN)  # the versions of the assignment
MECHANISMS = (  # diversification of operator 2 with local search: (method id, label)
    (OP2, "None"),
    (OP2_MUT, "Mutation (used)"),
    ("hea_op2_restart_ls", f"Restarts after {STAGNATION_MS} ms without a new best solution"),
    ("hea_op2_threshold_ls", f"Similarity threshold ({THRESHOLD} common edges)"),
    ("hea_op2_crowding_ls", "Crowding"),
)
SIZES = (10, POPULATION, 40)
INK = "#191919"
GRAY = "#8a8983"
ACCENT = "#c2417f"  # edges and nodes of neither parent in the illustration of the operators


def sized(method: str, size: int) -> str:
    return method if size == POPULATION else f"{method}_p{size}"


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


def read_population(inst: str) -> dict[str, list[list[dict[str, str]]]]:
    """The population descriptions of every run: method -> runs -> points."""
    runs: dict[tuple[str, int], list[dict[str, str]]] = {}
    for row in read_csv(EVALUATION / f"{inst}_population.csv"):
        runs.setdefault((row["method_name"], int(row["run"])), []).append(row)
    result: dict[str, list[list[dict[str, str]]]] = {}
    for method, run in sorted(runs):
        result.setdefault(method, []).append(runs[(method, run)])
    return result


class Data:
    def __init__(self) -> None:
        self.stats = by_method(EVALUATION, "stats")
        self.times = by_method(EVALUATION, "times")
        self.iterations = by_method(EVALUATION, "iterations")
        self.runs = {i: read_csv(EVALUATION / f"{i}_runs.csv") for i in INSTANCES}
        self.experiments = by_method(EVALUATION, "experiments")
        self.population = {i: read_population(i) for i in INSTANCES}
        self.previous_runs = {i: read_csv(LAB06 / f"{i}_runs.csv") + read_csv(LAB07 / f"{i}_runs.csv")
                              for i in INSTANCES}
        for folder, method, *_ in PREVIOUS:
            stats, times = by_method(folder, "stats"), by_method(folder, "times")
            for inst in INSTANCES:
                self.stats[inst][method] = stats[inst][method]
                self.times[inst][method] = times[inst][method]
        self.trajectories = {i: read_trajectories(LAB06, i) | read_trajectories(LAB07, i) |
                             read_trajectories(EVALUATION, i) for i in INSTANCES}
        self.example = {i: read_example(i) for i in INSTANCES}
        self.nodes = {i: load_nodes(i) for i in INSTANCES}
        self.ils_best = {i: read_route_file(LAB06 / "results" / f"{i}_ils.csv") for i in INSTANCES}
        self.ils_iterations = {i: float(row[ILS]["average"]) - 1 for i, row in by_method(LAB06, "ls_runs").items()}
        self.lns_iterations = {i: float(row[LNS]["average"]) for i, row in by_method(LAB07, "iterations").items()}
        self.checker = load_checker_tables()

    def value(self, inst: str, method: str, field: str = "avg") -> float:
        return float(self.stats[inst][method][field])

    def experiment(self, inst: str, method: str, field: str = "avg") -> float:
        return float(self.experiments[inst][method][field])

    def limit(self, inst: str) -> float:
        return float(self.times[inst][OP1]["time_limit_ms"])

    def objectives(self, inst: str, method: str) -> list[int]:
        rows = self.runs[inst] if method in HEA else self.previous_runs[inst]
        return [int(r["objective"]) for r in rows if r["method_name"] == method]

    def best_known(self, inst: str) -> int:
        """The best solution found in assignments 6, 7 and 9."""
        return min(round(float(row["min"])) for row in self.stats[inst].values())

    def hits(self, inst: str, method: str) -> int:
        """Runs that reached the best known solution."""
        return sum(value == self.best_known(inst) for value in self.objectives(inst, method))

    def population_curve(self, inst: str, method: str, field: str) -> list[tuple[float, float]]:
        """Mean over the runs of a population statistic at every description: when the initial population is
        complete, at every tenth of the time limit and at the end (every run has the same descriptions)."""
        runs = self.population[inst][method]
        counts = {len(points) for points in runs}
        if len(counts) != 1:
            sys.exit(f"{inst} {method}: the runs have different numbers of population descriptions")
        return [(mean(float(points[k]["ms"]) for points in runs), mean(float(points[k][field]) for points in runs))
                for k in range(counts.pop())]

    def tenth(self, inst: str, method: str, field: str = "common_edges") -> float:
        """The statistic after a tenth of the time limit."""
        return self.population_curve(inst, method, field)[1][1]

    def final(self, inst: str, method: str, field: str = "common_edges") -> float:
        return self.population_curve(inst, method, field)[-1][1]

    def copies(self, inst: str, method: str) -> float:
        """Percentage of the offspring rejected as copies of members."""
        row = self.iterations[inst][method]
        return 100 * float(row["copies_average"]) / float(row["average"])

    def last_best(self, inst: str, method: str) -> float:
        """Median time at which the runs found their last new best solution."""
        return median(run[-2][0] for run in self.trajectories[inst][method])

    def offspring_us(self, inst: str, method: str) -> float:
        """Average time of one offspring after the initial population, in microseconds."""
        return mean(1000 * (float(r["time_ms"]) - float(r["population_ms"])) / int(r["iterations"])
                    for r in self.runs[inst] if r["method_name"] == method)

    def operator1_shares(self, inst: str) -> tuple[float, float, float]:
        """Operator 3: percentages of its offspring, accepted offspring and new best solutions that came from
        operator 1."""
        row = self.iterations[inst][OP3]
        return (100 * float(row["operator1_average"]) / float(row["average"]),
                100 * float(row["operator1_accepted_average"]) / float(row["accepted_average"]),
                100 * float(row["operator1_best_average"]) / float(row["improvements_average"]))

    def parents(self, inst: str) -> tuple[int, int, int]:
        """The example: common nodes and common edges of the parents, and the average objective of the parents."""
        (first_objective, first), (second_objective, second) = (self.example[inst]["first_parent"],
                                                                self.example[inst]["second_parent"])
        return (len(set(first) & set(second)), len(edge_set(first) & edge_set(second)),
                round((first_objective + second_objective) / 2))


def load_nodes(instance: str) -> list[tuple[int, int, int]]:
    nodes = []
    for line in (DATA_DIR / "example" / f"{instance}.csv").read_text(encoding="utf-8").splitlines():
        parts = line.replace(",", ";").split(";")
        if len(parts) >= 3 and parts[0].strip():
            nodes.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return nodes


def read_route_file(path: Path) -> list[int]:
    if not path.exists():
        sys.exit(f"missing {path} - run the experiments first (see the README)")
    route = [int(token) for token in path.read_text(encoding="utf-8").split()]
    return route[:-1] if len(route) > 1 and route[0] == route[-1] else route


def read_route(instance: str, method_id: str) -> list[int]:
    return read_route_file(EVALUATION / "results" / f"{instance}_{method_id}.csv")


def read_example(inst: str) -> dict[str, tuple[int, list[int]]]:
    """The operators applied once to two local optima: item -> (objective, nodes)."""
    return {row["item"]: (int(row["objective"]), [int(node) for node in row["nodes"].split()])
            for row in read_csv(EVALUATION / f"{inst}_operators_example.csv")}


def edge_set(cycle: list[int]) -> set[frozenset[int]]:
    return {frozenset((cycle[i], cycle[(i + 1) % len(cycle)])) for i in range(len(cycle))}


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
    return f"{value:,.{decimals}f}".replace(",", " ")


def ms(value: float | str, decimals: int = 1) -> str:
    return f"{float(value):.{decimals}f}"


def objective_cell(row: dict[str, str]) -> str:
    return f"{float(row['avg']):.2f} ({float(row['min']):.0f} – {float(row['max']):.0f})"


def both(values) -> str:
    """One value per instance, in the order TSPA / TSPB."""
    return " / ".join(values(inst) for inst in INSTANCES)


def count_text(count: int, total: int) -> str:
    if count == total:
        return "both" if total == 2 else f"all {total}"
    return f"{count} of the {total}"


def capital(text: str) -> str:
    return text[0].upper() + text[1:]


# ------------------------------------------------------------------------------- figures

def embedded_plot(inst: str, method: str, label: str) -> str:
    """The program's plot of the method's best solution (evaluation/plots), inlined. Its small
    title is dropped (the card header repeats it) and the view is cropped to the plotted area."""
    path = EVALUATION / "plots" / f"{inst}_{method}.svg"
    if not path.exists():
        sys.exit(f"missing {path} - run the lab09 experiment first (see the README)")
    svg = re.sub(r"<text\b.*?</text>\s*", "", path.read_text(encoding="utf-8"), flags=re.S)
    opening = (f'<svg class="plot" viewBox="26 26 848 848" role="img" '
               f'aria-label="{esc(inst + ": best solution of HEA, " + label)}">')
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
    elif shape == "down":
        points = f"{x:.1f},{y + reach:.1f} {x + reach:.1f},{y - 0.8 * reach:.1f} {x - reach:.1f},{y - 0.8 * reach:.1f}"
    else:
        points = f"{x:.1f},{y - reach:.1f} {x + reach:.1f},{y:.1f} {x:.1f},{y + reach:.1f} {x - reach:.1f},{y:.1f}"
    return f'<polygon points="{points}" fill="{color}" {ring}/>'


def version_legend(methods=tuple(HEA), extra: str = "", markers: bool = True) -> str:
    items = []
    for method in methods:
        symbol = marker(SHAPE[method], 13, 6, COLOR[method], 3.6) if markers else ""
        items.append(f'<span class="key"><svg width="26" height="12" viewBox="0 0 26 12"><line x1="1" y1="6" x2="25" '
                     f'y2="6" stroke="{COLOR[method]}" stroke-width="2"/>{symbol}</svg>{SHORT[method]}</span>')
    return f'<div class="legend"><span>HEA:</span>{"".join(items)}{extra}</div>'


def line_key(color: str, label: str, width: float = 2.0, dash: str = "") -> str:
    pattern = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<span class="key"><svg width="22" height="12" viewBox="0 0 22 12"><line x1="1" y1="6" x2="21" y2="6" '
            f'stroke="{color}" stroke-width="{width}"{pattern}/></svg>{label}</span>')


def operators_figure(data: Data, inst: str) -> str:
    """The two parents and the offspring of every operator, before and after local search. Edges and nodes
    are drawn by whether both parents, one parent or neither parent has them."""
    nodes = data.nodes[inst]
    example = data.example[inst]
    first_objective, first = example["first_parent"]
    second_objective, second = example["second_parent"]
    first_edges, second_edges = edge_set(first), edge_set(second)
    first_nodes, second_nodes = set(first), set(second)
    common_nodes, common_edges = first_nodes & second_nodes, first_edges & second_edges
    width, height, pad = 330.0, 168.0, 7.0
    max_x, max_y = max(n[0] for n in nodes), max(n[1] for n in nodes)
    scale = min((width - 2 * pad) / max_x, (height - 2 * pad) / max_y)

    def at(node: int) -> tuple[float, float]:
        return pad + nodes[node][0] * scale, height - pad - nodes[node][1] * scale

    both_style = f'stroke="{INK}" stroke-width="1.3"'
    one_style = f'stroke="{INK}" stroke-width="1.1" stroke-dasharray="3 2"'
    neither_style = f'stroke="{ACCENT}" stroke-width="1.5"'

    def panel(cycle: list[int], label: str) -> str:
        edges = [(cycle[i], cycle[(i + 1) % len(cycle)]) for i in range(len(cycle))]
        layers: dict[str, list[str]] = {both_style: [], one_style: [], neither_style: []}
        for a, b in edges:
            edge = frozenset((a, b))
            style = (both_style if edge in common_edges else
                     one_style if edge in first_edges or edge in second_edges else neither_style)
            (xa, ya), (xb, yb) = at(a), at(b)
            layers[style].append(f'<line x1="{xa:.1f}" y1="{ya:.1f}" x2="{xb:.1f}" y2="{yb:.1f}" {style}/>')
        parts = layers[one_style] + layers[both_style] + layers[neither_style]
        selected = set(cycle)
        for node in range(len(nodes)):
            x, y = at(node)
            if node not in selected:
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.3" fill="#c3c2b7"/>')
        for node in cycle:
            x, y = at(node)
            if node in common_nodes:
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.9" fill="{INK}"/>')
            elif node in first_nodes or node in second_nodes:
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="#ffffff" stroke="{INK}" '
                             f'stroke-width="1.1"/>')
            else:
                parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" fill="{ACCENT}"/>')
        return (f'<svg class="diagram" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{esc(label)}">'
                f'{"".join(parts)}</svg>')

    def of_first(cycle: list[int]) -> int:
        return len(edge_set(cycle) & first_edges)

    def cell(title: str, objective: int, cycle: list[int], note: str) -> str:
        return (f'<div><div class="cardhead"><b>{title}</b>: f = {num(objective)} · {note}</div>'
                f'{panel(cycle, f"{inst}: {title}")}</div>')

    m = len(first)
    op1_objective, op1 = example["operator_1_offspring"]
    op1_ls_objective, op1_ls = example["operator_1_local_optimum"]
    op2_objective, op2 = example["operator_2_offspring"]
    op2_ls_objective, op2_ls = example["operator_2_local_optimum"]
    mut_objective, mut = example["operator_2_mutated_offspring"]
    mut_ls_objective, mut_ls = example["operator_2_mutated_local_optimum"]
    cells = [
        cell("First parent x", first_objective, first, f"{len(common_nodes)} common nodes"),
        cell("Second parent z", second_objective, second, f"{len(common_edges)} common edges"),
        cell("Operator 1", op1_objective, op1, f"{m - len(common_nodes)} random nodes"),
        cell("Operator 1 + local search", op1_ls_objective, op1_ls,
             f"{len(edge_set(op1_ls) & common_edges)} common edges"),
        cell("Operator 2", op2_objective, op2, f"{m - len(common_nodes)} inserted, {of_first(op2)} edges of x"),
        cell("Operator 2 + local search", op2_ls_objective, op2_ls, f"{of_first(op2_ls)} edges of x"),
        cell("Operator 2 + mutation", mut_objective, mut, f"{of_first(mut)} edges of x"),
        cell("Operator 2 + mutation + local search", mut_ls_objective, mut_ls, f"{of_first(mut_ls)} edges of x"),
    ]

    def key(symbol: str, label: str, box: int = 22) -> str:
        return f'<span class="key"><svg width="{box}" height="12" viewBox="0 0 {box} 12">{symbol}</svg>{label}</span>'

    legend = (key(f'<line x1="1" y1="6" x2="21" y2="6" {both_style}/>', "edge of both parents")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {one_style}/>', "edge of one parent")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {neither_style}/>', "edge of neither parent")
              + key(f'<circle cx="6" cy="6" r="2.4" fill="{INK}"/>', "node of both parents", 12)
              + key(f'<circle cx="6" cy="6" r="2.8" fill="#ffffff" stroke="{INK}" stroke-width="1.1"/>',
                    "node of one parent", 12)
              + key(f'<circle cx="6" cy="6" r="3" fill="{ACCENT}"/>', "node of neither parent", 12)
              + key('<circle cx="6" cy="6" r="1.6" fill="#c3c2b7"/>', "not selected", 12))
    return f'<div class="legend">{legend}</div><div class="diagrams">{"".join(cells)}</div>'


def runs_figure(data: Data) -> str:
    """Distribution of the objective over the 20 runs of ILS, LNS and every version of HEA."""
    width, left, right, top = 670.0, 150.0, 650.0, 22.0
    row_height, group_gap = 16.5, 17.0
    panels = []
    for inst in INSTANCES:
        groups = [("Assignments 6 and 7", [(short, INK, data.objectives(inst, method))
                                           for _, method, _, short in PREVIOUS if method != MSLS]),
                  (f"HEA, population of {POPULATION}", [(capital(SHORT[m]), COLOR[m], data.objectives(inst, m))
                                                        for m in HEA])]
        values = [value for _, rows in groups for _, _, row_values in rows for value in row_values]
        step = nice_step(max(values) - min(values), 7)
        low, high = math.floor(min(values) / step) * step, math.ceil(max(values) / step) * step

        def x(value: float) -> float:
            return left + (right - left) * (value - low) / (high - low)

        marks = []
        y = top
        for title, rows in groups:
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
                      f'objective of the {RUNS} runs of ILS, LNS and every version of HEA"><text x="0" y="12" '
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


def diversity_figure(data: Data) -> str:
    """Average number of common edges of two members of the population against time, mean over the runs."""
    width, top, bottom, height = 670.0, 22.0, 168.0, 200.0
    columns = ((46.0, 330.0), (366.0, 650.0))
    low, high, step = 40.0, 100.0, 10.0
    parts = []
    for (left, right), inst in zip(columns, INSTANCES):
        x_step = nice_step(data.limit(inst), 6)
        x_high = math.ceil(data.limit(inst) / x_step) * x_step

        def x(t: float) -> float:
            return left + (right - left) * t / x_high

        def y(value: float) -> float:
            return bottom - (bottom - top) * (value - low) / (high - low)

        parts.append(f'<text x="{left}" y="12" class="panel">{inst}</text>')
        tick = low
        while tick <= high + 1e-9:
            parts.append(f'<line x1="{left}" y1="{y(tick):.1f}" x2="{right}" y2="{y(tick):.1f}" stroke="#e1e0d9" '
                         f'stroke-width="1"/><text x="{left - 6}" y="{y(tick) + 3.4:.1f}" text-anchor="end" '
                         f'class="tick">{tick:.0f}</text>')
            tick += step
        tick = 0.0
        while tick <= x_high + 1e-9:
            parts.append(f'<line x1="{x(tick):.1f}" y1="{bottom}" x2="{x(tick):.1f}" y2="{bottom + 3}" stroke="#c3c2b7" '
                         f'stroke-width="1"/><text x="{x(tick):.1f}" y="{bottom + 14}" text-anchor="middle" '
                         f'class="tick">{tick:g}</text>')
            tick += x_step
        parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#c3c2b7" stroke-width="1"/>'
                     f'<text x="{(left + right) / 2:.1f}" y="{bottom + 28}" text-anchor="middle" class="axis">time since '
                     f'the start of the run [ms]</text>')
        lines, points = [], []
        for method in HEA:
            curve = data.population_curve(inst, method, "common_edges")
            path = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in curve)
            lines.append(f'<polyline points="{path}" fill="none" stroke="{COLOR[method]}" stroke-width="2" '
                         f'stroke-linejoin="round"/>')
            points += [marker(SHAPE[method], x(t), y(v), COLOR[method], 3.3) for t, v in curve]
        parts += lines + points
    figure = (f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Average number of '
              f'common edges of two members of the population against time">{"".join(parts)}</svg>')
    return version_legend() + figure


# ---------------------------------------------------------------------- trajectories

TICKS_MS = (0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)
TICKS_PERCENT = (0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20)
LNS_DASH = "5 3"


def median_at(runs: list[list[tuple[float, int]]], times: list[float]) -> list[float]:
    """Median over the runs of the best objective found by each time (infinite while fewer than half of the
    runs have their first solution; a run that has ended keeps its final value)."""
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
    """Median excess over the best known solution against time, both axes logarithmic: the versions of the
    assignment (left) and the versions against premature convergence (right), with ILS and LNS."""
    width, top, bottom, height = 670.0, 22.0, 190.0, 222.0
    columns = ((46.0, 336.0), (360.0, 650.0))
    halves = ((REQUIRED, "versions of the assignment"), ((OP2_MUT, OP3), "mutation and operator 3"))
    rows = []
    for inst in INSTANCES:
        best = data.best_known(inst)
        curves = {method: [(t, 100 * (value / best - 1)) for t, value in median_curve(data, inst, method)]
                  for method in [ILS, LNS] + HEA}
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
        for (left, right), (methods, title) in zip(columns, halves):
            def x(t: float) -> float:
                return left + (right - left) * math.log(t / x_low) / math.log(x_high / x_low)

            def path(curve: list[tuple[float, float]]) -> str:
                d = f"M{x(curve[0][0]):.1f},{y(curve[0][1]):.1f}"
                for (_, previous), (t, value) in zip(curve, curve[1:]):
                    d += f"H{x(t):.1f}" + (f"V{y(value):.1f}" if value != previous else "")
                return d

            parts.append(f'<text x="{left}" y="12" class="panel">{inst}, {title}</text>')
            for tick in TICKS_PERCENT:
                if y_low <= tick <= y_high:
                    label = (f'<text x="{left - 6}" y="{y(tick) + 3.4:.1f}" text-anchor="end" class="tick">{tick:g} %</text>'
                             if left == columns[0][0] else "")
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
            parts.append(f'<path d="{path(curves[LNS])}" stroke="{INK}" stroke-width="1.4" stroke-dasharray="{LNS_DASH}"/>')
            parts.append(f'<path d="{path(curves[ILS])}" stroke="{INK}" stroke-width="1.6"/>')
            for method in methods:
                parts.append(f'<path d="{path(curves[method])}" stroke="{COLOR[method]}" stroke-width="2"/>')
            parts.append('</g>')
        rows.append(f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{inst}: median '
                    f'excess over the best known solution against time">{"".join(parts)}</svg>')
    legend = version_legend(extra=line_key(INK, "ILS (assignment 6)", 1.6) +
                            line_key(INK, "LNS, 3–5 subpaths (assignment 7)", 1.4, LNS_DASH), markers=False)
    return legend + "".join(rows)


# --------------------------------------------------------------------------------- pages

class Report:
    def __init__(self) -> None:
        self.pages: list[str] = []

    def page(self, body: str) -> None:
        number = len(self.pages) + 1
        footer = (f'<div class="footer"><span>Evolutionary Computation · Assignment 9 · Hybrid evolutionary algorithm'
                  f'</span><span>{esc(AUTHORS[0][0])}, {esc(AUTHORS[1][0])} · page {number}</span></div>')
        self.pages.append(f'<section class="page" id="page-{number}"><div class="content">{body}</div>{footer}'
                          f'</section>')


def first_page(report: Report, data: Data) -> None:
    authors = " &nbsp;·&nbsp; ".join(f"{esc(name)} ({esc(index)})" for name, index in AUTHORS)
    limits = " and ".join(f"{ms(data.limit(i))} ms ({i})" for i in INSTANCES)
    report.page(f"""
<div class="title">
  <div class="kicker">Evolutionary Computation · Assignment 9 · Report</div>
  <h1>Hybrid evolutionary algorithm (HEA)</h1>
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
<p>A <b>hybrid evolutionary algorithm (HEA)</b> keeps a population of good solutions and creates new solutions by
<b>recombining</b> two of them; every new solution (offspring) is improved by local search. We implemented a
<b>steady-state</b> HEA with an <b>elite population of {POPULATION}</b> different local optima. In every iteration two
different members are drawn uniformly as parents. Their offspring replaces the worst member if it is better and is
not the same solution as a member, so the population never contains copies. A run stops after the average running
time of MSLS in assignment 6: {limits}.</p>
<ul>
<li><b>Recombination operators</b> (Section 2.1): <b>operator 1</b> keeps the nodes and edges common to both parents
and completes the offspring at random; <b>operator 2</b> removes from one parent the nodes that the other parent does
not select and repairs it with the heuristic of LNS. Our custom <b>operator 3</b> applies one of them at random.</li>
<li><b>Versions</b> (Section 2.2): operators 1 and 2 with local search after the recombination, and operator 2
without it; the initial population always gets local search. Operator 2 converges prematurely (Section 5.1), so we
added a <b>mutation</b> as a diversification mechanism: the perturbation of ILS applied to every offspring before local
search. Restarts, a similarity threshold and crowding were tested as alternatives (Section 5.3).</li>
<li><b>Local search</b>: the steepest local search with 2-opt and the exchange of a selected and a not selected node,
implemented with the list of improving moves (LM) of assignment 5 (Section 3.1). MSLS, ILS and LNS used the same
local search in assignments 6 and 7.</li>
</ul>
<p>This gives five versions of HEA (Table 1). Each was run {RUNS} times per instance with a population of
{POPULATION}; populations of {SIZES[0]} and {SIZES[-1]} were tested as well. They are compared with MSLS and ILS
(assignment 6) and with the two best versions of LNS (assignment 7).</p>""")


def operator_pages(report: Report, data: Data) -> None:
    report.page(f"""
<h2>2.1 Recombination operators</h2>
<p>The parents x and z are two different cycles of m = {SELECTED} nodes; x is the first parent drawn. A node is
<b>common</b> if both parents select it, an edge is <b>common</b> if both cycles contain it, in either direction.</p>
<ol>
<li><b>Operator 1: common parts, random rest.</b> The common edges form paths of common nodes; they cannot form a
cycle, because then the parents would be the same cycle. A common node on no common edge is a path of one node. The
offspring gets all common nodes and edges and is completed to m nodes with nodes drawn uniformly from all other
nodes, selected by one parent or by neither; each of them is another path of one node. The paths are joined into a
cycle in a uniformly random order, every path of two or more nodes in a random direction, which is the random choice of
the end connected to the previous path.</li>
<li><b>Operator 2: remove and repair.</b> All nodes that z does not select are removed from x. The other nodes keep
the order and the traversal direction of x, and the two neighbours of every removed node are joined. The result is
completed to m nodes by the repair operator of LNS (assignment 7): the cycle is broken at a random place, the greedy
weighted 2-regret heuristic (path version) inserts nodes until the path has m nodes, and its ends are joined. Unlike
operator 1, the offspring keeps not only the common subpaths but the whole order of x.</li>
<li><b>Operator 3 (custom).</b> Operator 1 with probability 1/2, otherwise operator 2 followed by the mutation of
Section 2.2. The two operators complement each other. Operator 1 joins the common parts of the parents in a new order
and leaves the rest to local search, so its offspring differ much from both parents. Operator 2 keeps most of x and
changes it only locally, and the mutation keeps it from returning to x.</li>
</ol>
<p>Local optima of the same neighbourhood share most of their nodes but fewer edges. In the example of Figure 1 the
parents have {both(lambda i: str(data.parents(i)[0]))} common nodes and {both(lambda i: str(data.parents(i)[1]))} common
edges (TSPA / TSPB, two random local optima of each instance). Operator 1 therefore joins
{both(lambda i: str(SELECTED - data.parents(i)[1]))} paths at random, and the objective of its offspring is
{both(lambda i: f"{data.example[i]['operator_1_offspring'][0] / data.parents(i)[2]:.1f}")} times the average objective
of the parents. Operator 2 inserts only {both(lambda i: str(SELECTED - data.parents(i)[0]))} nodes into an almost
complete cycle.</p>
<h2>2.2 Versions and diversification</h2>
<ul>
<li><b>Versions of the assignment:</b> operator 1 with local search, operator 2 with local search, and operator 2
without local search after the recombination (only the initial population is improved by local search).</li>
<li><b>Mutation:</b> the perturbation of ILS from assignment 6, applied to every offspring of operator 2 before local
search. It is a double bridge (the cycle A B C D, cut at three different random positions, becomes A C B D, no part is
reversed), followed by {SEGMENT} consecutive nodes from a random position replaced by {SEGMENT} different random nodes
that are not selected.</li>
<li><b>Copies:</b> two solutions are the same if they have the same objective and the same m edges. Every version
rejects an offspring that is the same as a member, and the initial population consists of {POPULATION} different
local optima of random solutions.</li>
<li><b>Other mechanisms against premature convergence</b> (Section 5.3), each with operator 2 and local search:
<b>restarts</b>: when no new best solution has been found for {STAGNATION_MS} ms, all members except the best are
replaced by new local optima of random solutions; <b>similarity threshold</b>: an offspring that has {THRESHOLD} or more
common edges with any member is rejected like a copy; <b>crowding</b>: the offspring replaces the member with which it
has the most common edges (the worse of equally similar members), if it is better than that member.</li>
</ul>""")
    report.page(f"""
<div class="tablehead">Figure 1. Two local optima of TSPA as parents and the offspring of operator 1, operator 2 and
operator 2 with mutation, before and after local search</div>
{operators_figure(data, "TSPA")}""")


PSEUDOCODE_HEA = """<span class="c">Notation</span>
  n nodes, m = ⌈n/2⌉ selected; d(u, v) distance matrix; c(v) node cost; f objective
  S[0..m−1]  cycle of the selected nodes (positions modulo m);  μ = 20  population size
  same(x, y):  f(x) = f(y) and the cycles x and y have the same m edges
  LOCAL-SEARCH(S)  steepest local search with the list of moves (LM) of assignment 5, Section 3.1

<b>RANDOM-SOLUTION</b>()
  Q <- random permutation of {0, ..., n−1};  return (Q[0], ..., Q[m−1])

<b>HEA</b>(T)                                        <span class="c">// T = average running time of MSLS in assignment 6</span>
  P <- ∅                                         <span class="c">// the initial population is part of the running time</span>
  while |P| < μ:
    y <- LOCAL-SEARCH(RANDOM-SOLUTION())
    if same(y, w) for no w in P:  P <- P ∪ {y}
  while the elapsed time < T:
    draw x from P uniformly;  draw z from P \\ {x} uniformly       <span class="c">// the parents</span>
    y <- RECOMBINE(x, z)                         <span class="c">// OPERATOR-1, OPERATOR-2 or OPERATOR-3</span>
    in the version with mutation:  y <- MUTATE(y)
    in the versions with local search:  y <- LOCAL-SEARCH(y)
    w <- the worst member of P
    if f(y) < f(w) and same(y, v) for no v in P:  P <- (P \\ {w}) ∪ {y}
  return the best member of P

<b>OPERATOR-1</b>(x, z)                            <span class="c">// common nodes and edges, random rest</span>
  V <- the nodes selected by x and by z;  E <- the edges of both x and z
  Q <- the paths formed by E, and a path of one node for every node of V on no edge of E
  draw m − |V| different nodes uniformly from the nodes not in V;  add a path of one node for each to Q
  shuffle Q uniformly;  reverse every path in Q with probability 1/2
  return the cycle that joins the paths of Q in this order

<b>OPERATOR-2</b>(x, z)                            <span class="c">// the first parent without the nodes not in z, repaired</span>
  C <- the nodes of x that z selects, in the order of x (a cycle)
  return REPAIR(BREAK(C))

<b>OPERATOR-3</b>(x, z)                            <span class="c">// custom operator</span>
  with probability 1/2:  return OPERATOR-1(x, z)
  return MUTATE(OPERATOR-2(x, z))

<b>MUTATE</b>(S)                                   <span class="c">// the perturbation of ILS, assignment 6</span>
  draw three different positions 1 ≤ i < j < k ≤ m − 1
  S <- S[0..i−1] S[j..k−1] S[i..j−1] S[k..m−1]       <span class="c">// double bridge: A B C D becomes A C B D</span>
  draw p uniformly from {0, ..., m−1}
  replace S[p], ..., S[p+3] with 4 different random nodes that are not in S
  return S

<b>BREAK</b>(C)
  draw an edge (a, b) of the cycle C uniformly, b following a;  return the path from b to a

<b>REPAIR</b>(P)                       <span class="c">// greedy weighted 2-regret heuristic, path version (assignment 7)</span>
  while P has fewer than m nodes:
    for every node v not in P:
      best(v), second(v) <- the two smallest costs of inserting v into P:
          d(v, a) + c(v)                          before the first node a of P
          d(b, v) + c(v)                          after the last node b of P
          d(a, v) + d(v, b) − d(a, b) + c(v)      between consecutive nodes a, b of P
      score(v) <- (second(v) − best(v)) − best(v)
    insert the node with the highest score at its cheapest place
  return the cycle obtained by joining the ends of P

<span class="c">Other diversification mechanisms (Section 5.3), each changing one step of HEA (with OPERATOR-2):</span>
  restarts:   if no new best solution for 20 ms:  P <- {the best member} ∪ μ − 1 new local optima, as above
  threshold:  y is also rejected if it has 95 or more common edges with a member of P
  crowding:   w <- the member with the most common edges with y (of equally similar members the worst)"""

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
    def offspring(method: str) -> str:
        return both(lambda i: num(data.offspring_us(i, method)))

    report.page(f"""
<h2>3. Algorithms (pseudocode)</h2>
<pre class="code">{PSEUDOCODE_HEA}</pre>""")
    report.page(f"""
<h2>3.1 Local search with a list of moves (LM)</h2>
<p>LOCAL-SEARCH is the steepest local search with the list of improving moves (LM) of assignment 5, in the variant that
evaluates the new moves after each move; it is the local search of MSLS, ILS and LNS in assignments 6 and 7. LM keeps
the improving moves ordered by Δ; a stored move is checked before it is applied, and after a move only the moves that
involve one of its new edges or a node whose neighbours changed are evaluated. It applies the same moves and reaches
the same local optimum as the basic steepest local search, about 2.3× faster (assignment 5).</p>
<pre class="code">{PSEUDOCODE_LM}</pre>""")
    report.page(f"""
<h2>3.2 Implementation</h2>
<ul>
<li><b>Population.</b> Every member is stored with its route and with the successor and the predecessor of every node.
Whether an offspring is the same as a member is decided by comparing the objectives first; only if they are equal, its m
edges are looked up among the neighbours of the member. Counting the common edges of an offspring and a member
(similarity threshold, crowding) takes the same m look-ups.</li>
<li><b>Operator 1.</b> The paths are collected in one pass along the first parent. The pass starts after an edge that
the second parent does not have, so that no path is split. The random nodes are the first elements of a partial
Fisher–Yates shuffle and the order of the paths is a Fisher–Yates shuffle, so an offspring is built in O(n) time.</li>
<li><b>Operator 2.</b> The repair is the implementation of assignment 7: the cheapest insertions of every node are
kept in short sorted lists that are updated after each insertion, with the same result as the direct computation.
The repair needs at least 2 nodes, so if the parents had fewer common nodes, the first two nodes of x would be
kept.</li>
<li><b>Running time.</b> The initial population ({POPULATION} local searches from random solutions) took
{both(lambda i: ms(data.times[i][OP1]["population_ms_average"]))} ms (TSPA / TSPB), about
{both(lambda i: f"{100 * float(data.times[i][OP1]['population_ms_average']) / data.limit(i):.0f}")} % of the time
limit. One offspring, including the recombination, the local search and the replacement, took on average
{offspring(OP1)} µs with operator 1, {offspring(OP2)} µs with operator 2, {offspring(OP2_PLAIN)} µs with operator 2
without local search, {offspring(OP2_MUT)} µs with operator 2 and mutation, and {offspring(OP3)} µs with operator 3.
The local search of assignments 5–7 is used unchanged; its memory is allocated once per instance.</li>
<li><b>Verification.</b> Tests on small random instances check that operator 1 keeps all common nodes and edges and
gives every possible offspring with the same probability (chi-square test over all offspring of small examples), that
operator 2 gives the same cycle as a direct implementation of the repair, and that the population never contains the
same solution twice. Every reported solution is checked to be a valid cycle of 100 distinct nodes, and its objective is
recomputed from scratch. With local search, the basic steepest local search (without LM), run from it as an
independent check, must not find an improving move. The best solutions were also checked with the provided solution
checker (Section 6).</li>
</ul>
<h2>4. Computational experiment</h2>
<ul>
<li><b>Runs.</b> Every version of HEA was run {RUNS} times on each instance. The versions took turns (first run of all
versions, second run of all versions, ...), so that changes of the processor clock affect all of them alike.</li>
<li><b>Stopping condition.</b> The average running time of MSLS on the instance in assignment 6,
{both(lambda i: ms(data.limit(i)))} ms (TSPA / TSPB), checked before every offspring. The time includes the initial
population.</li>
<li><b>Initial populations.</b> In every run all versions start from the same initial population: the same random
solutions and their local optima. The {RUNS} runs have different initial populations.</li>
<li><b>Earlier methods.</b> The results of MSLS and ILS are those of assignment 6 and the results of LNS those of
assignment 7, obtained on the same computer with the same compiler settings and, for ILS and LNS, the same time
limit.</li>
<li><b>Additional experiments.</b> Restarts, the similarity threshold and crowding with operator 2 (Table 5), and
populations of {SIZES[0]} and {SIZES[-1]} for all five versions (Table 6), {RUNS} runs each with the same time limit.</li>
<li><b>Environment.</b> AMD Ryzen 7 7840HS, Windows 11, mains power; GCC 16.2 (MSYS2 UCRT64), CMake Release build
(<span class="nowrap">-O3 -march=x86-64-v2</span>), single thread.</li>
</ul>""")


def hea_rows(cells, columns: int, title: str = f"HEA, population of {POPULATION}", short: bool = False) -> str:
    """Table rows of all versions of HEA; short labels for wide tables (LS = local search)."""
    rows = [f'<tr class="group"><th colspan="{columns}">{title}</th></tr>']
    for method in HEA:
        label = capital(SHORT[method]) if short else LABEL[method]
        rows.append(f'<tr class="member"><th class="nowrap">{label}</th>{cells(method)}</tr>')
    return "".join(rows)


def results_pages(report: Report, data: Data) -> None:
    methods = [method for _, method, *_ in PREVIOUS] + HEA
    best_avg = {i: min(data.value(i, m) for m in methods) for i in INSTANCES}

    def score_cells(method: str) -> str:
        return "".join(f'<td{" class=best" if data.value(i, method) == best_avg[i] else ""}>'
                       f'{objective_cell(data.stats[i][method])}</td>' for i in INSTANCES)

    def time_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            row = data.times[inst][method]
            cells.append(f"<td>{ms(row['average_ms'])} ({ms(row['minimum_ms'])} – {ms(row['maximum_ms'])})</td>"
                         f'<td class="num">{ms(row["population_ms_average"]) if method in HEA else "—"}</td>')
        return "".join(cells)

    earlier = "".join(f"<tr><th>{esc(label)}</th>{score_cells(method)}</tr>" for _, method, label, _ in PREVIOUS)
    earlier_times = "".join(f"<tr><th>{esc(label)}</th>{time_cells(method)}</tr>" for _, method, label, _ in PREVIOUS)
    report.page(f"""
<h2>5. Results</h2>
<table class="results">
<caption>Table 1. Objective function: average (minimum – maximum) over {RUNS} runs; the lowest average in bold</caption>
<thead><tr><th>Method</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody><tr class="group"><th colspan="3">Earlier methods</th></tr>{earlier}{hea_rows(score_cells, 3)}</tbody></table>
<table class="results times">
<caption>Table 2. Running time of one run in ms: average (minimum – maximum), and the average time of the initial
population of HEA</caption>
<thead><tr><th rowspan="2">Method</th><th colspan="2">TSPA</th><th colspan="2">TSPB</th></tr>
<tr><th>run</th><th class="num">population</th><th>run</th><th class="num">population</th></tr></thead>
<tbody><tr class="group"><th colspan="5">Earlier methods</th></tr>{earlier_times}{hea_rows(time_cells, 5)}</tbody>
</table>""")

    def offspring_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            row = data.iterations[inst][method]
            cells.append(f"<td>{num(float(row['average']))} ({num(float(row['minimum']))} – {num(float(row['maximum']))})"
                         f'</td><td class="num">{float(row["accepted_average"]):.1f}</td><td class="num">'
                         f'{data.copies(inst, method):.0f} %</td><td class="num">{float(row["improvements_average"]):.1f}</td>')
        return "".join(cells)

    shares = {i: data.operator1_shares(i) for i in INSTANCES}
    report.page(f"""
<table class="results times compact small">
<caption>Table 3. Offspring generated in one run: average (minimum – maximum); average numbers of accepted offspring and of
new best solutions; percentage of offspring rejected as copies of members (LS = local search)</caption>
<thead><tr><th rowspan="2">Version</th><th colspan="4">TSPA</th><th colspan="4">TSPB</th></tr>
<tr><th>offspring</th><th class="num">accepted</th><th class="num">copies</th><th class="num">new best</th><th>offspring</th>
<th class="num">accepted</th><th class="num">copies</th><th class="num">new best</th></tr></thead>
<tbody>{hea_rows(offspring_cells, 9, short=True)}</tbody></table>
<p>Half of the offspring of operator 3 came from operator 1 ({both(lambda i: f"{shares[i][0]:.1f}")} %), and they were
{both(lambda i: f"{shares[i][1]:.0f}")} % of its accepted offspring and {both(lambda i: f"{shares[i][2]:.0f}")} % of its new
best solutions (TSPA / TSPB). For comparison, ILS performed {both(lambda i: num(data.ils_iterations[i], 1))} iterations
(a perturbation and a local search each) and LNS with 3–5 subpaths {both(lambda i: num(data.lns_iterations[i], 1))}
iterations in the same time.</p>
<div class="tablehead">Figure 2. Objective of the {RUNS} runs of ILS, LNS and every version of HEA</div>
{runs_figure(data)}""")


def convergence_page(report: Report, data: Data) -> None:
    def cells(method: str) -> str:
        return "".join(f'<td class="num">{data.tenth(i, method):.1f}</td><td class="num">{data.final(i, method):.1f}</td>'
                       f'<td class="num">{data.final(i, method, "common_nodes"):.1f}</td>'
                       f'<td class="num">{num(data.last_best(i, method), 1)}</td>' for i in INSTANCES)

    start = both(lambda i: f"{data.population_curve(i, OP1, 'common_edges')[0][1]:.1f}")
    report.page(f"""
<h2>5.1 Premature convergence</h2>
<p>Every run describes its population when the initial population is complete, at every tenth of the time limit and at
the end. Figure 3 shows the average number of common edges of two members (mean over the {RUNS} runs). The initial
population, {POPULATION} local optima of random solutions, starts at {start} common edges (TSPA / TSPB), close to the
similarity of local optima in assignment 8.</p>
<p>With <b>operator 2</b> the population becomes uniform very quickly: after a tenth of the time two members shared
{both(lambda i: f"{data.tenth(i, OP2):.1f}")} edges with and {both(lambda i: f"{data.tenth(i, OP2_PLAIN):.1f}")} without
local search, against {both(lambda i: f"{data.tenth(i, OP1):.1f}")} with operator 1. An offspring of operator 2 is the
first parent with a few nodes replaced, so local search often leads it back to a member of the population:
{both(lambda i: f"{data.copies(i, OP2):.0f}")} % of its offspring were copies (Table 3). Half of the runs found their last
new best solution before {both(lambda i: num(data.last_best(i, OP2), 1))} ms and did not improve in the rest of the run.
This is premature convergence. With the <b>mutation</b>, the members are as similar at the end, but the perturbed offspring
are different local optima: only {both(lambda i: f"{data.copies(i, OP2_MUT):.0f}")} % were copies, and the runs kept
finding better solutions until {both(lambda i: num(data.last_best(i, OP2_MUT), 1))} ms (median).</p>
<div class="tablehead">Figure 3. Average number of common edges of two members of the population against time (mean over
the {RUNS} runs)</div>
{diversity_figure(data)}
<table class="results times compact">
<caption>Table 4. Similarity of the population: average common edges of two members after a tenth of the time limit and at
the end, average common nodes at the end (means over the runs), and the median time of the last new best solution
in ms (LS = local search)</caption>
<thead><tr><th rowspan="2">Version</th><th colspan="4" class="center">TSPA</th><th colspan="4" class="center">TSPB</th></tr>
<tr><th class="num">edges, 1/10</th><th class="num">edges, end</th><th class="num">nodes, end</th><th class="num">last best</th>
<th class="num">edges, 1/10</th><th class="num">edges, end</th><th class="num">nodes, end</th><th class="num">last best</th></tr>
</thead><tbody>{hea_rows(cells, 9, short=True)}</tbody></table>""")


def trajectory_page(report: Report, data: Data) -> None:
    overtaken = {i: overtaking_time(data, i, OP3, ILS) for i in INSTANCES}

    def excess(inst: str, method: str, t: float) -> float:
        return 100 * (median_at(data.trajectories[inst][method], [t])[0] / data.best_known(inst) - 1)

    limit_text = both(lambda i: f"{excess(i, OP3, data.limit(i)):.2f}")
    overtaking = (f"The median of operator 3 fell below that of ILS for good after "
                  f"{both(lambda i: num(overtaken[i], 1))} ms (TSPA / TSPB) and ended {limit_text} % above the best "
                  f"known solution, ILS {both(lambda i: f'{excess(i, ILS, data.limit(i)):.2f}')} %."
                  if all(math.isfinite(t) for t in overtaken.values()) else "")
    report.page(f"""
<h2>5.2 Trajectory of the best solution</h2>
<p>Every run records the time and the objective whenever a new best solution is found. Figure 4 shows how far the median
over the {RUNS} runs was from the best known solution, f* = {both(lambda i: num(data.best_known(i)))} (TSPA / TSPB, the best
solution found in assignments 6, 7 and 9), at every moment of the runs. The curves of HEA start when the initial
population is complete, at its best member. ILS and LNS improve a single solution and are ahead at first. The
populations of operator 2 without mutation stop improving early. {overtaking}</p>
<div class="tablehead">Figure 4. Median of the best objective found so far, as percentage above the best known solution,
against time (both axes logarithmic)</div>
{trajectory_figure(data)}""")


def experiment_page(report: Report, data: Data) -> None:
    def mechanism_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            row = data.experiments[inst][method]
            best = min(data.experiment(inst, m) for m, _ in MECHANISMS)
            cells.append(f'<td{" class=best" if float(row["avg"]) == best else ""}>{objective_cell(row)}</td>'
                         f'<td class="num">{num(float(row["iterations_average"]))}</td>'
                         f'<td class="num">{100 * float(row["copies_average"]) / float(row["iterations_average"]):.0f} %</td>')
        return "".join(cells)

    mechanism_rows = "".join(f'<tr><th>{label}</th>{mechanism_cells(method)}</tr>' for method, label in MECHANISMS)

    def size_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            values = [data.experiment(inst, sized(method, size)) for size in SIZES]
            cells += [f'<td class="num{" best" if value == min(values) else ""}">{num(value, 1)}</td>' for value in values]
        return "".join(cells)

    heads = "".join(f'<th class="num">{size}</th>' for size in SIZES)
    restarts = both(lambda i: f"{data.experiment(i, 'hea_op2_restart_ls', 'restarts_average'):.1f}")
    threshold = "hea_op2_threshold_ls"
    rejected = both(lambda i: f"{100 * data.experiment(i, threshold, 'copies_average') / data.experiment(i, threshold, 'iterations_average'):.0f}")
    report.page(f"""
<h2>5.3 Additional experiments</h2>
<p><b>Mechanisms against premature convergence.</b> Table 5 compares the mutation with the other mechanisms of Section
2.2, all with operator 2 and local search. With restarts, a run replaced its population {restarts} times on average
(TSPA / TSPB). The similarity threshold rejected {rejected} % of the offspring, because most offspring of operator 2 had
{THRESHOLD} or more common edges with a member, so few new solutions entered the population.</p>
<table class="results times compact">
<caption>Table 5. Operator 2 with local search and different mechanisms against premature convergence: objective, average
(minimum – maximum); average number of offspring; percentage of rejected offspring. The lowest average in bold</caption>
<thead><tr><th rowspan="2">Mechanism</th><th colspan="3">TSPA</th><th colspan="3">TSPB</th></tr>
<tr><th>objective</th><th class="num">offspring</th><th class="num">rejected</th><th>objective</th><th class="num">offspring</th>
<th class="num">rejected</th></tr></thead><tbody>{mechanism_rows}</tbody></table>
<p><b>Population size.</b> All five versions were also run with populations of {SIZES[0]} and {SIZES[-1]} members
(Table 6). The initial population takes proportionally longer: about
{both(lambda i: ms(2 * float(data.times[i][OP1]["population_ms_average"]), 0))} ms with {SIZES[-1]} members.</p>
<table class="results times compact">
<caption>Table 6. Average objective for different population sizes; the lowest average of each version and instance in
bold</caption>
<thead><tr><th rowspan="2">Version</th><th colspan="{len(SIZES)}" class="center">TSPA</th><th colspan="{len(SIZES)}"
class="center">TSPB</th></tr><tr>{heads}{heads}</tr></thead>
<tbody>{hea_rows(size_cells, 1 + 2 * len(SIZES), "HEA, population size:")}</tbody></table>""")


def best_solution_pages(report: Report, data: Data) -> list[str]:
    """The program's plots of the best solution of every version, the node lists and a check with the solution
    checker's data and formulas. Returns a description of every problem found (expected: none)."""
    problems = []
    for inst in INSTANCES:
        ils = data.ils_best[inst]
        ils_edges, ils_objective = edge_set(ils), checker_objective(data.checker[inst], ils)
        cards, same, tied = [], [], []
        for method in HEA:
            route = read_route(inst, method)
            reported = round(data.value(inst, method, "min"))
            checked = checker_objective(data.checker[inst], route)
            if checked == reported:
                status = f"f = {num(reported)} · checker: {num(checked)} ✓"
            else:
                found = "not a valid solution" if checked is None else f"checker {checked} ≠ {reported}"
                status = f'<span class="bad">{found}</span>'
                problems.append(f"{inst} {method}: {found}")
            if edge_set(route) == ils_edges:
                same.append(NAME[method])
            elif reported == ils_objective:
                tied.append((NAME[method], len(edge_set(route) & ils_edges)))
            cards.append(f'<div class="card"><div class="cardhead"><b>{capital(SHORT[method])}</b></div>'
                         f'<div class="status">{status}</div>{embedded_plot(inst, method, LABEL[method])}'
                         f'<div class="nodes">{" ".join(str(node) for node in route)}</div></div>')
        remarks = []
        if same:
            remarks.append(f"The best solution of {' and of '.join(same)} is the best solution of ILS in assignment 6 "
                           f"(f = {num(ils_objective)}).")
        for name, common in tied:
            remarks.append(f"The best solution of {name} is a different cycle with the same objective ({common} common "
                           f"edges with it).")
        report.page(f"<h2>6. Best solutions — {inst}</h2><p>The best solution of every version of HEA (the lowest objective "
                    f"in {RUNS} runs; LS = local search), as plotted by the program, with its objective f, the objective "
                    f"computed by the solution checker and the node list. Node indices start from 0; the cycle returns from "
                    f"the last listed node to the first. {' '.join(remarks)}</p>{plot_legend(data.nodes[inst])}"
                    f'<div class="cards3">{"".join(cards)}</div>')
    return problems


def conclusions_page(report: Report, data: Data, problems: list[str]) -> None:
    value = data.value

    def avg(method: str) -> str:
        return both(lambda i: num(value(i, method), 2))

    def against(method: str, reference: str = ILS, name: str = "ILS") -> str:
        """How the average of the method compares with that of the reference on each instance."""
        parts = []
        for inst in INSTANCES:
            gap = 100 * (value(inst, method) / value(inst, reference) - 1)
            relation = ("practically equal to" if abs(gap) < 0.02 else
                        "better than" if gap < 0 else "worse than")
            parts.append(f"{relation} {name} on {inst} ({num(value(inst, method), 2)} against "
                         f"{num(value(inst, reference), 2)})")
        return " and ".join(parts)

    previous = [method for _, method, *_ in PREVIOUS]
    best_hea = {i: min(HEA, key=lambda m: value(i, m)) for i in INSTANCES}
    winner = best_hea[INSTANCES[0]]
    leads = best_hea[INSTANCES[0]] == best_hea[INSTANCES[1]] and all(
        value(i, winner) < min(value(i, m) for m in previous) for i in INSTANCES)
    best_lns = {i: min((LNS, LNS_REGIONS), key=lambda m: value(i, m)) for i in INSTANCES}
    if leads:
        best_text = (f"<b>HEA with {NAME[winner]} is the best method of all assignments.</b> Its average "
                     f"objective, {avg(winner)} (TSPA / TSPB), was below that of ILS ({avg(ILS)}) and of the best version "
                     f"of LNS on each instance ({both(lambda i: num(value(i, best_lns[i]), 2))}). It reached the best "
                     f"known objective, {both(lambda i: num(data.best_known(i)))}, in {both(lambda i: str(data.hits(i, winner)))} "
                     f"of its {RUNS} runs, ILS in {both(lambda i: str(data.hits(i, ILS)))}.")
    else:
        best_text = (f"<b>The best versions of HEA</b> were {SHORT[best_hea['TSPA']]} on TSPA ({num(value('TSPA', best_hea['TSPA']), 2)}) "
                     f"and {SHORT[best_hea['TSPB']]} on TSPB ({num(value('TSPB', best_hea['TSPB']), 2)}); ILS averaged {avg(ILS)}.")

    worst_hea = {i: max(HEA, key=lambda m: value(i, m)) for i in INSTANCES}
    msls_text = (f"<b>Every version of HEA is much better than MSLS</b> in the same time: even the weakest one "
                 f"({NAME[worst_hea['TSPA']]}, {avg(worst_hea['TSPA'])}) beat MSLS ({avg(MSLS)})."
                 if all(value(i, worst_hea[i]) < value(i, MSLS) for i in INSTANCES) and worst_hea['TSPA'] == worst_hea['TSPB']
                 else "")

    ls_versions = [m for m in HEA if m != OP2_PLAIN]
    op2_worst = all(max(ls_versions, key=lambda m: value(i, m)) == OP2 for i in INSTANCES)
    premature_text = (f"<b>Operator 2 converges prematurely.</b> After a tenth of the time two members of its population "
                      f"shared {both(lambda i: f'{data.tenth(i, OP2):.1f}')} of 100 edges (operator 1: "
                      f"{both(lambda i: f'{data.tenth(i, OP1):.1f}')}, Figure 3); {both(lambda i: f'{data.copies(i, OP2):.0f}')} % "
                      f"of its offspring were copies of members, and half of the runs found their last new best solution "
                      f"before {both(lambda i: num(data.last_best(i, OP2), 1))} ms. Its offspring keep most of the first "
                      f"parent, so local search often returns to a member. "
                      + (f"Its average, {avg(OP2)}, was the worst of the versions with local search."
                         if op2_worst else f"Its average was {avg(OP2)}."))

    mechanism_values = {method: avg(method) if method in HEA else both(lambda i: num(data.experiment(i, method), 2))
                        for method, _ in MECHANISMS}
    restarts = both(lambda i: f"{data.experiment(i, 'hea_op2_restart_ls', 'restarts_average'):.1f}")
    mutation_best = all(min((m for m, _ in MECHANISMS), key=lambda m: data.experiment(i, m)) == OP2_MUT for i in INSTANCES)
    mutation_text = (f"<b>Mutation keeps operator 2 from stagnating.</b> Its population becomes as similar (Figure 3), but "
                     f"with the perturbation of ILS before local search only {both(lambda i: f'{data.copies(i, OP2_MUT):.0f}')} % "
                     f"of the offspring were copies, "
                     f"the median time of the last new best solution rose to {both(lambda i: num(data.last_best(i, OP2_MUT), 1))} ms, "
                     f"and the average fell to {avg(OP2_MUT)}: {against(OP2_MUT)}. "
                     + ("It was the best of the mechanisms tested with operator 2 (Table 5): " if mutation_best else
                        "The other mechanisms tested with operator 2 (Table 5) gave: ")
                     + f"restarts {mechanism_values['hea_op2_restart_ls']}, crowding {mechanism_values['hea_op2_crowding_ls']} "
                       f"and the similarity threshold {mechanism_values['hea_op2_threshold_ls']}, against {avg(OP2)} without "
                       f"any mechanism. Restarts brought new local optima into the population only {restarts} times per "
                       f"run, and crowding changes only which member is replaced, while the mutation changes every "
                       f"offspring.")

    operator1_text = (f"<b>Operator 1 is the better operator of the assignment.</b> With local search it averaged {avg(OP1)}: "
                      f"{against(OP1)}. Its offspring are far from local optima (f = "
                      f"{num(data.example['TSPA']['operator_1_offspring'][0])} in Figure 1, where the parents had "
                      f"{num(data.example['TSPA']['first_parent'][0])} and {num(data.example['TSPA']['second_parent'][0])}), "
                      f"so one offspring took {both(lambda i: num(data.offspring_us(i, OP1)))} µs instead of "
                      f"{both(lambda i: num(data.offspring_us(i, OP2)))} µs with operator 2, but its population stayed "
                      f"diverse longer.")

    ratio = mean(float(data.iterations[i][OP2_PLAIN]["average"]) / float(data.iterations[i][OP2]["average"])
                 for i in INSTANCES)
    ls_text = (f"<b>Local search after the recombination pays off.</b> Without it, operator 2 generated {ratio:.1f}× as many "
               f"offspring in the same time, but averaged {avg(OP2_PLAIN)} instead of {avg(OP2)}, and its population "
               f"converged even faster ({both(lambda i: f'{data.tenth(i, OP2_PLAIN):.1f}')} common edges after a tenth "
               f"of the time).")

    beats_first = sum(value(i, OP3) < value(i, OP1) for i in INSTANCES)
    beats_mutation = sum(value(i, OP3) < value(i, OP2_MUT) for i in INSTANCES)
    accepted_share = both(lambda i: f"{data.operator1_shares(i)[1]:.0f}")
    best_share = both(lambda i: f"{data.operator1_shares(i)[2]:.0f}")
    operator3_text = (f"<b>The custom operator 3 combines the strengths of both operators.</b> It was better than operator "
                      f"1 alone on {count_text(beats_first, 2)} instances and better than operator 2 with mutation on "
                      f"{count_text(beats_mutation, 2)}. Both halves contribute: half of its offspring came from operator 1, "
                      f"and they were {accepted_share} % of the accepted offspring and {best_share} % of the new best "
                      f"solutions.")

    cases = [(i, m) for i in INSTANCES for m in HEA]
    largest = sum(min(SIZES, key=lambda s: data.experiment(i, sized(m, s))) == SIZES[-1] for i, m in cases)
    smallest_worse = sum(data.experiment(i, sized(m, SIZES[0])) > data.experiment(i, m) for i, m in cases)
    spread = both(lambda i: num(max(data.experiment(i, sized(OP2_MUT, s)) for s in SIZES) -
                                min(data.experiment(i, sized(OP2_MUT, s)) for s in SIZES), 1))
    size_text = (f"<b>A population of {SIZES[-1]} was better than {POPULATION} for most versions.</b> {SIZES[-1]} members gave "
                 f"the lowest average in {count_text(largest, len(cases))} cases of Table 6, e.g. "
                 f"{both(lambda i: num(data.experiment(i, sized(OP2, SIZES[-1])), 2))} for operator 2 with local search "
                 f"(with {POPULATION}: {avg(OP2)}) and {both(lambda i: num(data.experiment(i, sized(OP3, SIZES[-1])), 2))} "
                 f"for operator 3. With {SIZES[0]} members "
                 f"the average was worse than with {POPULATION} in {count_text(smallest_worse, len(cases))} cases. Operator 2 "
                 f"with mutation hardly depends on the size (the averages differ by at most {spread}).")

    checked = ("All best solutions shown in Section 6 were checked with the provided solution checker (its node data "
               "and formulas, applied to the node lists): every one is a valid solution and the checker objective equals "
               "the reported one." if not problems else
               "The solution checker reported problems: " + "; ".join(esc(p) for p in problems) + ".")
    items = [best_text, msls_text, premature_text, mutation_text, operator1_text, ls_text, operator3_text, size_text, checked]
    report.page('<h2>7. Conclusions</h2><ul class="conclusions">' + "".join(f"<li>{item}</li>" for item in items if item) +
                f'</ul><h2>8. Source code</h2><p>The complete source code, the evaluation files and this report '
                f'generator are available at <a href="{REPOSITORY_URL}">{esc(REPOSITORY_URL)}</a>. Build with CMake '
                f'(Release), then run <code>lab09 --seed 20260404 --experiments</code> and '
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
table.results th.center { text-align: center; }
table.results td.best { font-weight: 700; }
table.times { font-size: 8.4pt; }
table.compact th, table.compact td { padding-left: 1.2mm; padding-right: 1.2mm; }
table.small { font-size: 8.1pt; }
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
.cards3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 3mm 4.5mm; }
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
    convergence_page(report, data)
    trajectory_page(report, data)
    experiment_page(report, data)
    problems = best_solution_pages(report, data)
    conclusions_page(report, data, problems)
    document = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lab 09 — Hybrid evolutionary '
                f'algorithm</title><style>{CSS}</style></head><body>{"".join(report.pages)}{OVERFLOW_SCRIPT}</body></html>')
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
