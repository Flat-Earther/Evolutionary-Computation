"""Generate the Lab 10 report (own method: hybrid evolutionary algorithm with partition crossover) as a PDF.

The report is built as HTML with explicit A4 pages and printed to PDF by a headless Chromium-based browser
(Microsoft Edge or Google Chrome). Inputs are the files written by the lab10 executable:

    build/lab10.exe --seed 20260404 --experiments

the evaluation files of assignments 6, 7 and 9 (earlier methods), and the logs of the exact check in
exact/ (TSPA.log, TSPB.log and validation.log, written by exact_check.py and validate_exact.py, see the
README). The plots of the best solutions are the SVG files the executable writes to evaluation/plots.

Usage: python generate_report.py [--html-only]
The browser can be chosen with the REPORT_BROWSER environment variable.
"""

from __future__ import annotations

import csv
import glob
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
EXACT = ROOT / "exact"
LAB06 = ROOT.parent / "lab-06-msls-and-ils" / "evaluation"
LAB07 = ROOT.parent / "lab-07-large-neighborhood" / "evaluation"
LAB09 = ROOT.parent / "lab-09-hybrid-evolutionary" / "evaluation"
DATA_DIR = ROOT.parent / "problem-description" / "data"
CHECKER = DATA_DIR / "Solution checker.xlsx"
BUILD = ROOT / ".report-build"
REPORT_HTML = BUILD / "report.html"
REPORT_PDF = ROOT / "report.pdf"

AUTHORS = (("Paweł Świątek", "160301"), ("Jędrzej Szmidt", "160292"))
REPOSITORY_URL = "https://github.com/Flat-Earther/Evolutionary-Computation/tree/main/lab-10-own-method"
INSTANCES = ("TSPA", "TSPB")
RUNS = 20               # runs of the method and of the earlier methods
EXPERIMENT_RUNS = 50    # runs of every version in the comparison of Section 5.4
LONG_RUNS = 10          # runs with a longer time limit
LONG_FACTOR = 20        # ... of this many time limits
SELECTED = 100
POPULATION = 60
SUBPATH = (2, 10)       # SubpathRepair: kept nodes removed with the subpath
PROBABILITIES = (0.4, 0.3, 0.3)  # operator 1, SubpathRepair, partition crossover
SEGMENT = 4             # nodes replaced by the mutation of assignment 9
OWN, LONG = "own", "own_long"
NAME = "HEA-PX"

# Earlier methods: (evaluation folder, method id, label, short label).
MSLS, ILS, LNS, LNS_REGIONS = "msls", "ils", "lns_subpaths_ls", "lns_regions_ls"
HEA1, HEA2M, HEA3, HEA3_P40 = "hea_op1_ls", "hea_op2_mut_ls", "hea_op3_ls", "hea_op3_ls_p40"
PREVIOUS = (
    (LAB06, MSLS, "Multiple start local search, MSLS (assignment 6)", "MSLS"),
    (LAB06, ILS, "Iterated local search, ILS (assignment 6)", "ILS"),
    (LAB07, LNS, "LNS, 3–5 subpaths, with local search (assignment 7)", "LNS, 3–5 subpaths"),
    (LAB07, LNS_REGIONS, "LNS, regions around bad nodes, with local search (assignment 7)", "LNS, regions"),
    (LAB09, HEA1, "HEA, operator 1, population 20 (assignment 9)", "HEA, operator 1"),
    (LAB09, HEA2M, "HEA, operator 2 with mutation, population 20 (assignment 9)", "HEA, operator 2 + mutation"),
    (LAB09, HEA3, "HEA, operator 3, population 20 (assignment 9)", "HEA, operator 3"),
)
P40_LABEL = "HEA, operator 3, population 40 (assignment 9, additional experiment)"

# Versions of the comparison in Section 5.4: id, letter, label, population, probabilities of
# (operator 1, SubpathRepair, partition crossover, operator 2 + mutation), colour (None: not in figures).
# The five colours were validated for colour-vision deficiencies and normal vision (OKLab distances), and
# have a contrast of at least 3:1 on white.
BLUE, ORANGE, TEAL, PURPLE, OLIVE = "#2a78d6", "#eb6834", "#00a888", "#8e2c8a", "#5e6b00"
VERSIONS = (
    ("hea_op3_p20", "A", "Operator 3 of assignment 9, population 20", 20, (0.5, 0, 0, 0.5), ORANGE),
    ("hea_op3_p60", "B", "Operator 3 of assignment 9, population 60", 60, (0.5, 0, 0, 0.5), TEAL),
    ("op1_subpath_p60", "C", "Operator 1 and SubpathRepair, population 60", 60, (0.5, 0.5, 0, 0), PURPLE),
    (OWN, "D", f"{NAME}: operator 1, SubpathRepair and partition crossover, population 60", 60,
     (0.4, 0.3, 0.3, 0), BLUE),
    ("own_p20", "E", f"{NAME} with population 20", 20, (0.4, 0.3, 0.3, 0), OLIVE),
    ("own_no_op1", "F", f"{NAME} without operator 1 (SubpathRepair and partition crossover)", 60,
     (0, 0.5, 0.5, 0), None),
)
LETTER = {v[0]: v[1] for v in VERSIONS}
VERSION_LABEL = {v[0]: v[2] for v in VERSIONS}
VERSION_COLOR = {v[0]: v[5] for v in VERSIONS}
OPERATORS = (("common_random", "Operator 1"), ("subpath_repair", "SubpathRepair"),
             ("partition", "Partition crossover"))
INK = "#191919"
GRAY = "#8a8983"
ACCENT = "#c2417f"  # edges of neither parent in the operator example (validated with blue, orange and ink)


# ----------------------------------------------------------------------------------- data

def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        sys.exit(f"missing {path} - run the experiments first (see the README)")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def by_method(folder: Path, name: str) -> dict[str, dict[str, dict[str, str]]]:
    return {i: {r["method_name"]: r for r in read_csv(folder / f"{i}_{name}.csv")} for i in INSTANCES}


def read_trajectories(path: Path) -> dict[str, list[list[tuple[float, int]]]]:
    """Trajectory of the best solution of every run: method -> runs -> points (ms, objective). The last
    point of a run is its end."""
    runs: dict[tuple[str, int], list[tuple[float, int]]] = {}
    for row in read_csv(path):
        runs.setdefault((row["method_name"], int(row["run"])), []).append((float(row["ms"]), int(row["objective"])))
    result: dict[str, list[list[tuple[float, int]]]] = {}
    for method, run in sorted(runs):
        result.setdefault(method, []).append(runs[(method, run)])
    return result


def read_population(path: Path) -> dict[str, list[list[dict[str, str]]]]:
    runs: dict[tuple[str, int], list[dict[str, str]]] = {}
    for row in read_csv(path):
        runs.setdefault((row["method_name"], int(row["run"])), []).append(row)
    result: dict[str, list[list[dict[str, str]]]] = {}
    for method, run in sorted(runs):
        result.setdefault(method, []).append(runs[(method, run)])
    return result


def previous_best(inst: str) -> tuple[tuple[float, str], tuple[float, str]]:
    """The lowest average and the lowest objective in the evaluation files of assignments 1-9, with the
    folder of the assignment."""
    best_avg, best_min = (math.inf, ""), (math.inf, "")
    for name in ("stats", "experiments"):
        for path in sorted(glob.glob(str(ROOT.parent / "lab-0*" / "evaluation" / f"{inst}_{name}.csv"))):
            lab = Path(path).parent.parent.name
            for row in read_csv(Path(path)):
                if "avg" in row and "min" in row:
                    best_avg = min(best_avg, (float(row["avg"]), lab))
                    best_min = min(best_min, (float(row["min"]), lab))
    return best_avg, best_min


class Data:
    def __init__(self) -> None:
        self.stats = by_method(EVALUATION, "stats")
        self.times = by_method(EVALUATION, "times")
        self.iterations = by_method(EVALUATION, "iterations")
        self.runs = {i: read_csv(EVALUATION / f"{i}_runs.csv") for i in INSTANCES}
        self.population = {i: read_population(EVALUATION / f"{i}_population.csv") for i in INSTANCES}
        self.experiment_stats = by_method(EVALUATION, "experiment_stats")
        self.experiment_iterations = by_method(EVALUATION, "experiment_iterations")
        self.experiment_runs = {i: read_csv(EVALUATION / f"{i}_experiment_runs.csv") for i in INSTANCES}
        self.experiment_population = {i: read_population(EVALUATION / f"{i}_experiment_population.csv")
                                      for i in INSTANCES}
        self.experiment_trajectories = {i: read_trajectories(EVALUATION / f"{i}_experiment_trajectory.csv")
                                        for i in INSTANCES}
        self.long_stats = by_method(EVALUATION, "long_stats")
        self.long_runs = {i: read_csv(EVALUATION / f"{i}_long_runs.csv") for i in INSTANCES}
        self.long_trajectories = {i: read_trajectories(EVALUATION / f"{i}_long_trajectory.csv") for i in INSTANCES}
        self.previous_runs = {i: read_csv(LAB06 / f"{i}_runs.csv") + read_csv(LAB07 / f"{i}_runs.csv") +
                              read_csv(LAB09 / f"{i}_runs.csv") for i in INSTANCES}
        for folder, method, *_ in PREVIOUS:
            stats, times = by_method(folder, "stats"), by_method(folder, "times")
            for inst in INSTANCES:
                self.stats[inst][method] = stats[inst][method]
                self.times[inst][method] = times[inst][method]
        lab09_experiments = by_method(LAB09, "experiments")
        for inst in INSTANCES:
            self.stats[inst][HEA3_P40] = lab09_experiments[inst][HEA3_P40]
        self.trajectories = {i: read_trajectories(LAB06 / f"{i}_trajectory.csv") |
                             read_trajectories(LAB07 / f"{i}_trajectory.csv") |
                             read_trajectories(LAB09 / f"{i}_trajectory.csv") |
                             read_trajectories(EVALUATION / f"{i}_trajectory.csv") for i in INSTANCES}
        self.example = {i: read_example(i) for i in INSTANCES}
        self.nodes = {i: load_nodes(i) for i in INSTANCES}
        self.previous_best = {i: previous_best(i) for i in INSTANCES}
        self.exact = {i: read_exact_log(EXACT / f"{i}.log") for i in INSTANCES}
        self.validation = read_validation_log(EXACT / "validation.log")
        self.checker = load_checker_tables()

    def value(self, inst: str, method: str, field: str = "avg") -> float:
        return float(self.stats[inst][method][field])

    def limit(self, inst: str) -> float:
        return float(self.times[inst][OWN]["time_limit_ms"])

    def objectives(self, inst: str, method: str) -> list[int]:
        rows = self.runs[inst] if method == OWN else self.previous_runs[inst]
        return [int(r["objective"]) for r in rows if r["method_name"] == method]

    def experiment_objectives(self, inst: str, method: str) -> list[int]:
        return [int(r["objective"]) for r in self.experiment_runs[inst] if r["method_name"] == method]

    def long_objectives(self, inst: str) -> list[int]:
        return [int(r["objective"]) for r in self.long_runs[inst]]

    def best_known(self, inst: str) -> int:
        """The best objective found in assignments 6, 7, 9 and 10."""
        values = [round(float(row["min"])) for row in self.stats[inst].values()]
        values += self.experiment_objectives(inst, OWN) + self.long_objectives(inst)
        values += [int(r["objective"]) for r in self.experiment_runs[inst]]
        return min(values)

    def hits(self, values: list[int], inst: str) -> int:
        return sum(value == self.best_known(inst) for value in values)

    def own_iterations(self, inst: str, field: str) -> float:
        return float(self.iterations[inst][OWN][field])

    def operator_share(self, inst: str, operator: str, field: str) -> float:
        """Percentage of all offspring / accepted offspring / copies / new best solutions of the method that
        came from the operator."""
        totals = {"offspring": "iterations_average", "accepted": "accepted_average", "copies": "copies_average",
                  "best": "improvements_average"}
        return 100 * self.own_iterations(inst, f"{operator}_{field}_average") / self.own_iterations(inst, totals[field])

    def operator_rate(self, inst: str, operator: str, field: str) -> float:
        """Percentage of the operator's offspring that were accepted / copies."""
        return (100 * self.own_iterations(inst, f"{operator}_{field}_average") /
                self.own_iterations(inst, f"{operator}_offspring_average"))

    def partition(self, inst: str, field: str) -> float:
        return self.own_iterations(inst, f"partition_{field}_average")

    def offspring_us(self, inst: str, method: str = OWN, rows=None) -> float:
        """Average time of one offspring after the initial population, in microseconds."""
        rows = self.runs[inst] if rows is None else rows
        return mean(1000 * (float(r["time_ms"]) - float(r["population_ms"])) / int(r["iterations"])
                    for r in rows if r["method_name"] == method)

    def population_curve(self, inst: str, method: str, field: str = "common_edges",
                         experiment: bool = False) -> list[tuple[float, float]]:
        """Mean over the runs of a population statistic: when the initial population is complete, at every
        tenth of the time limit (over the runs whose initial population was complete by then, if at least half of
        them), and at the end."""
        runs = (self.experiment_population if experiment else self.population)[inst][method]
        limit = self.limit(inst)
        points = [(mean(float(run[0]["ms"]) for run in runs), mean(float(run[0][field]) for run in runs))]
        for tenth in range(1, 10):
            at = tenth * limit / 10
            values = []
            for run in runs:
                found = [p for p in run[1:-1] if at <= float(p["ms"]) < at + limit / 10]
                if found:
                    values.append((float(found[0]["ms"]), float(found[0][field])))
            if 2 * len(values) >= len(runs):
                points.append((mean(v[0] for v in values), mean(v[1] for v in values)))
        points.append((mean(float(run[-1]["ms"]) for run in runs), mean(float(run[-1][field]) for run in runs)))
        return points

    def common_at(self, inst: str, method: str, fraction: float) -> float:
        """Average number of common edges of two members of a version of Section 5.4 at a fraction of the time
        limit (linear interpolation of its curve in Figure 4; the end of the runs for fraction 1)."""
        curve = self.population_curve(inst, method, "common_edges", experiment=True)
        if fraction >= 1:
            return curve[-1][1]
        t = fraction * self.limit(inst)
        if t <= curve[0][0]:
            return curve[0][1]
        for (t0, v0), (t1, v1) in zip(curve, curve[1:]):
            if t0 <= t <= t1:
                return v0 + (v1 - v0) * (t - t0) / (t1 - t0) if t1 > t0 else v1
        return curve[-1][1]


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


def read_example(inst: str) -> dict[str, tuple[int, list[int]]]:
    """The operators applied to two members of a partly converged population: item -> (objective, values)."""
    return {row["item"]: (int(row["objective"]), [int(v) for v in row["nodes"].split()])
            for row in read_csv(EVALUATION / f"{inst}_operators_example.csv")}


def read_exact_log(path: Path) -> dict[str, object] | None:
    """The result of exact_check.py: bound after the LP phase, edges kept by the reduced-cost fixing, cuts,
    verdict and running time; None if the check was not run."""
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    result: dict[str, object] = {"text": text}
    bound = re.findall(r"dual bound ([\d.]+)", text)
    result["bound"] = float(bound[-1]) if bound else None
    rounds = re.findall(r"LP round (\d+)", text)
    result["rounds"] = int(rounds[-1]) + 1 if rounds else 0
    kept = re.search(r"reduced-cost fixing keeps (\d+) of (\d+) edges", text)
    result["kept"] = (int(kept.group(1)), int(kept.group(2))) if kept else None
    upper = re.search(r"gap to (\d+):", text)
    result["upper"] = int(upper.group(1)) + 1 if upper else None
    proved = re.search(r"PROVED: no solution (?:with objective )?below (\d+)(?: \((MILP infeasible after (\d+) rounds, "
                       r"(\d+) cuts|LP bound)\))?", text)
    found = re.search(r"FOUND a solution with objective (\d+)", text)
    known = re.search(r"known route: .*?objective (\d+); .*?smallest cut slack (-?[\d.]+) over (\d+) cuts", text)
    stamps = re.findall(r"\[\s*([\d.]+)s\]", text)
    result["seconds"] = float(stamps[-1]) if stamps else None
    result["proved"] = int(proved.group(1)) if proved else None
    result["milp_rounds"] = int(proved.group(3)) if proved and proved.group(3) else None
    result["cuts"] = int(proved.group(4)) if proved and proved.group(4) else (int(known.group(3)) if known else None)
    result["found"] = int(found.group(1)) if found else None
    result["known"] = (int(known.group(1)), float(known.group(2))) if known else None
    return result


COUNT_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def read_validation_log(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    total = re.search(r"(\d+) checks, (\d+) failures", text)
    sizes = sorted({int(s) for s in re.findall(r"n=(\d+)", text)})
    brute = len(re.findall(r"n=(?:10|12|14) sample", text))
    mtz = len(re.findall(r"n=(?:18|22) sample \d+: optimum", text))
    skipped = len(re.findall(r"n=(?:18|22) sample \d+: MTZ did not finish", text))
    return {"checks": int(total.group(1)) if total else None, "failures": int(total.group(2)) if total else None,
            "sizes": sizes, "brute": brute, "mtz": mtz, "skipped": skipped}


def edge_set(cycle: list[int]) -> set[frozenset[int]]:
    return {frozenset((cycle[i], cycle[(i + 1) % len(cycle)])) for i in range(len(cycle))}


def load_checker_tables() -> dict[str, dict[int, tuple[float, float, float]]]:
    """Node table (id -> x, y, cost) of every sheet of the provided solution checker workbook, read from its
    cells A3:D202."""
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
    """The checker sheet's computation: node costs + INT(SQRT(dx^2 + dy^2) + 0.5) for every edge of the
    closed list of 100 nodes. None if the list is not a valid solution."""
    if len(route) != 100 or len(set(route)) != 100 or any(node not in table for node in route):
        return None
    total = 0
    for index, node in enumerate(route):
        x, y, cost = table[node]
        nx, ny, _ = table[route[(index + 1) % len(route)]]
        total += int(cost) + int(math.sqrt((x - nx) ** 2 + (y - ny) ** 2) + 0.5)
    return total


# ------------------------------------------------------------------------------ statistics

def mann_whitney(first: list[float], second: list[float]) -> float:
    """Two-sided p-value of the Mann-Whitney U test (normal approximation with tie correction and continuity
    correction); 1 if all values are equal."""
    values = sorted([(v, 0) for v in first] + [(v, 1) for v in second])
    n1, n2, n = len(first), len(second), len(first) + len(second)
    ranks, ties, index = [0.0] * n, 0.0, 0
    while index < n:
        end = index
        while end + 1 < n and values[end + 1][0] == values[index][0]:
            end += 1
        for k in range(index, end + 1):
            ranks[k] = (index + end) / 2 + 1
        size = end - index + 1
        ties += size ** 3 - size
        index = end + 1
    rank_sum = sum(rank for rank, (_, group) in zip(ranks, values) if group == 0)
    u = rank_sum - n1 * (n1 + 1) / 2
    variance = n1 * n2 / 12 * ((n + 1) - ties / (n * (n - 1)))
    if variance <= 0:
        return 1.0
    z = (abs(u - n1 * n2 / 2) - 0.5) / math.sqrt(variance)
    return math.erfc(max(z, 0.0) / math.sqrt(2))


def incomplete_beta(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta function I_x(a, b), by its continued fraction (modified Lentz method)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - incomplete_beta(b, a, 1 - x)
    front = math.exp(a * math.log(x) + b * math.log(1 - x) - (math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b))) / a
    tiny, f, c, d = 1e-300, 1.0, 1.0, 0.0
    for i in range(400):
        m = i // 2
        if i == 0:
            numerator = 1.0
        elif i % 2 == 0:
            numerator = m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m))
        else:
            numerator = -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))
        d = 1 + numerator * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + numerator / c
        c = c if abs(c) > tiny else tiny
        f *= c * d
        if abs(1 - c * d) < 1e-12:
            return front * (f - 1)
    raise ArithmeticError("incomplete beta function did not converge")


def welch_p(first: tuple[float, float, int], second: tuple[float, float, int]) -> float:
    """Two-sided p-value of Welch's t-test from (average, standard deviation with divisor n, runs) of two samples."""
    (m1, s1, n1), (m2, s2, n2) = first, second
    v1, v2 = s1 * s1 / (n1 - 1), s2 * s2 / (n2 - 1)  # variance of the average: sample variance / n
    if v1 + v2 == 0:
        return 1.0 if m1 == m2 else 0.0
    t = (m1 - m2) / math.sqrt(v1 + v2)
    df = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
    return incomplete_beta(df / 2, 0.5, df / (df + t * t))


# ----------------------------------------------------------------------------- formatting

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def num(value: float, decimals: int = 0) -> str:
    """Number with narrow no-break spaces between thousands."""
    return f"{value:,.{decimals}f}".replace(",", "\u202f")


def ms(value: float | str, decimals: int = 1) -> str:
    return f"{float(value):.{decimals}f}"


def objective_cell(row: dict[str, str]) -> str:
    return f"{float(row['avg']):.2f} ({float(row['min']):.0f} – {float(row['max']):.0f})"


def both(values) -> str:
    """One value per instance, in the order TSPA / TSPB."""
    return " / ".join(values(inst) for inst in INSTANCES)


def capital(text: str) -> str:
    return text[0].upper() + text[1:]


def signed(value: float, decimals: int = 1) -> str:
    """A change with its sign, with a true minus sign: +12.3, −12.3."""
    return f"{value:+.{decimals}f}".replace("-", "−")


def listing(items: list[str]) -> str:
    """'a', 'a and b', 'a, b and c'."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def p_text(p: float) -> str:
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


# ------------------------------------------------------------------------------- figures

def embedded_plot(inst: str, method: str, label: str) -> str:
    """The program's plot of the method's best solution (evaluation/plots), inlined. Its small title is
    dropped (the card header repeats it) and the view is cropped to the plotted area."""
    path = EVALUATION / "plots" / f"{inst}_{method}.svg"
    if not path.exists():
        sys.exit(f"missing {path} - run the lab10 experiment first (see the README)")
    svg = re.sub(r"<text\b.*?</text>\s*", "", path.read_text(encoding="utf-8"), flags=re.S)
    opening = (f'<svg class="plot" viewBox="26 26 848 848" role="img" '
               f'aria-label="{esc(inst + ": best solution, " + label)}">')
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


SHAPES = {"hea_op3_p20": "square", "hea_op3_p60": "triangle", "op1_subpath_p60": "diamond", OWN: "circle",
          "own_p20": "down"}


def line_key(color: str, label: str, width: float = 2.0, dash: str = "", shape: str = "") -> str:
    pattern = f' stroke-dasharray="{dash}"' if dash else ""
    symbol = marker(shape, 13, 6, color, 3.4) if shape else ""
    return (f'<span class="key"><svg width="26" height="12" viewBox="0 0 26 12"><line x1="1" y1="6" x2="25" y2="6" '
            f'stroke="{color}" stroke-width="{width}"{pattern}/>{symbol}</svg>{label}</span>')


def key(symbol: str, label: str, box: int = 22) -> str:
    return f'<span class="key"><svg width="{box}" height="12" viewBox="0 0 {box} 12">{symbol}</svg>{label}</span>'


class Example:
    """The operator example of an instance: the parents, the components of the partition crossover and the
    offspring."""

    def __init__(self, data: Data, inst: str) -> None:
        example = data.example[inst]
        self.inst = inst
        self.nodes = data.nodes[inst]
        self.x_objective, self.x = example["first_parent"]
        self.z_objective, self.z = example["second_parent"]
        self.labels = example["partition_components"][1]
        self.feasible = set(example["partition_feasible"][1])
        self.taken = set(example["partition_taken"][1])
        self.count = example["partition_components"][0]
        self.offspring = example.get("partition_offspring")
        self.optimum = example.get("partition_local_optimum")
        self.subpath = example["subpath_repair_offspring"]
        self.subpath_optimum = example["subpath_repair_local_optimum"]
        self.x_edges, self.z_edges = edge_set(self.x), edge_set(self.z)
        self.common_edges = self.x_edges & self.z_edges
        self.x_nodes, self.z_nodes = set(self.x), set(self.z)

    def components(self) -> list[dict[str, object]]:
        """Every component: its nodes, the nodes and edges of x and z in it, the common edges entering it,
        and the change of the number of nodes and of the objective if it is taken from z."""
        nodes, result = self.nodes, []

        def d(a: int, b: int) -> int:
            return int(math.sqrt((nodes[a][0] - nodes[b][0]) ** 2 + (nodes[a][1] - nodes[b][1]) ** 2) + 0.5)

        for c in range(self.count):
            members = {v for v, label in enumerate(self.labels) if label == c}
            inside = lambda edges: [tuple(e) for e in edges if set(e) <= members]
            x_in, z_in = members & self.x_nodes, members & self.z_nodes
            crossing = sum(1 for e in self.common_edges if len(set(e) & members) == 1)
            x_cost = sum(d(*e) for e in inside(self.x_edges)) + sum(nodes[v][2] for v in x_in)
            z_cost = sum(d(*e) for e in inside(self.z_edges)) + sum(nodes[v][2] for v in z_in)
            result.append({"id": c, "members": members, "x": len(x_in), "z": len(z_in), "crossing": crossing,
                           "dm": len(z_in) - len(x_in), "df": z_cost - x_cost, "feasible": c in self.feasible,
                           "taken": c in self.taken})
        return result


def operator_figure(data: Data, inst: str) -> str:
    """The parents x and z with the components of the partition crossover, its offspring before and after
    local search, and the offspring of SubpathRepair."""
    ex = Example(data, inst)
    nodes = ex.nodes
    width, height, pad = 330.0, 168.0, 7.0
    max_x, max_y = max(n[0] for n in nodes), max(n[1] for n in nodes)
    scale = min((width - 2 * pad) / max_x, (height - 2 * pad) / max_y)

    def at(node: int) -> tuple[float, float]:
        return pad + nodes[node][0] * scale, height - pad - nodes[node][1] * scale

    common_style = f'stroke="{INK}" stroke-width="1.2"'
    x_style = f'stroke="{BLUE}" stroke-width="1.6"'
    z_style = f'stroke="{ORANGE}" stroke-width="1.6" stroke-dasharray="3.2 1.8"'
    new_style = f'stroke="{ACCENT}" stroke-width="1.7"'

    def style_of(edge: frozenset[int]) -> str:
        if edge in ex.common_edges:
            return common_style
        if edge in ex.x_edges:
            return x_style
        if edge in ex.z_edges:
            return z_style
        return new_style

    def lines(edges, style=None) -> list[str]:
        out = []
        for edge in edges:
            a, b = tuple(edge)
            (xa, ya), (xb, yb) = at(a), at(b)
            out.append(f'<line x1="{xa:.1f}" y1="{ya:.1f}" x2="{xb:.1f}" y2="{yb:.1f}" {style or style_of(edge)}/>')
        return out

    def dots(selected: set[int], removed: set[int] = frozenset()) -> list[str]:
        out = []
        for node in range(len(nodes)):
            x, y = at(node)
            if node in removed:
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="#ffffff" stroke="{BLUE}" stroke-width="1.1"/>')
            elif node in selected:
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.8" fill="{INK}"/>')
            else:
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="1.2" fill="#c3c2b7"/>')
        return out

    def labels(only_taken: bool = False) -> list[str]:
        out = []
        for comp in ex.components():
            if only_taken and not comp["taken"]:
                continue
            xs = [at(v)[0] for v in comp["members"]]
            ys = [at(v)[1] for v in comp["members"]]
            cx, cy = min(max(mean(xs), 9), width - 9), min(max(min(ys) - 8, 8), height - 8)
            if comp["taken"]:
                box, text = f'fill="{INK}" stroke="{INK}"', 'fill="#ffffff"'
            elif comp["feasible"]:
                box, text = f'fill="#ffffff" stroke="{INK}"', f'fill="{INK}"'
            else:
                box, text = f'fill="#ffffff" stroke="{GRAY}" stroke-dasharray="2 1.4"', f'fill="#52514e"'
            out.append(f'<rect x="{cx - 6:.1f}" y="{cy - 5.5:.1f}" width="12" height="11" rx="2.5" {box} '
                       f'stroke-width="0.9"/><text x="{cx:.1f}" y="{cy + 3.1:.1f}" text-anchor="middle" '
                       f'class="label" {text}>{comp["id"] + 1}</text>')
        return out

    def panel(parts: list[str], label: str) -> str:
        return (f'<svg class="diagram" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="{esc(label)}">'
                f'{"".join(parts)}</svg>')

    def cell(title: str, note: str, parts: list[str]) -> str:
        return f'<div><div class="cardhead"><b>{title}</b> · {note}</div>{panel(parts, f"{inst}: {title}")}</div>'

    x_only, z_only = ex.x_edges - ex.common_edges, ex.z_edges - ex.common_edges
    parents = (lines(z_only) + lines(x_only) + lines(ex.common_edges) + dots(ex.x_nodes | ex.z_nodes) + labels())
    cells = [cell("Parents x and z", f"f(x) = {num(ex.x_objective)}, f(z) = {num(ex.z_objective)}, "
                  f"{len(ex.common_edges)} common edges, {ex.count} components", parents)]
    if ex.offspring:
        child_objective, child = ex.offspring
        child_edges = edge_set(child)
        from_z = len(child_edges & (ex.z_edges - ex.common_edges))
        cells.append(cell("Partition crossover", f"f = {num(child_objective)} · components "
                          f"{', '.join(str(c + 1) for c in sorted(ex.taken))} from z ({from_z} edges)",
                          lines(child_edges) + dots(set(child)) + labels(True)))
        optimum_objective, optimum = ex.optimum
        optimum_edges = edge_set(optimum)
        changed = len(optimum_edges - child_edges)
        note = "already a local optimum" if changed == 0 else f"{changed} new edges"
        cells.append(cell("Partition crossover + local search", f"f = {num(optimum_objective)} · {note}",
                          lines(optimum_edges - child_edges, new_style) +
                          lines(optimum_edges & child_edges, common_style) + dots(set(optimum))))
    subpath_objective, subpath = ex.subpath
    subpath_edges = edge_set(subpath)
    removed = (ex.x_nodes & ex.z_nodes) - set(subpath)
    kept = len(subpath_edges & ex.x_edges)
    cells.append(cell("SubpathRepair", f"f = {num(subpath_objective)} · {kept} edges of x, "
                      f"{len(subpath_edges) - kept} new",
                      lines(subpath_edges & ex.x_edges, x_style) + lines(subpath_edges - ex.x_edges, new_style) +
                      dots(set(subpath), removed)))
    legend = (key(f'<line x1="1" y1="6" x2="21" y2="6" {common_style}/>', "edge of both parents")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {x_style}/>', "edge of x only")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {z_style}/>', "edge of z only")
              + key(f'<line x1="1" y1="6" x2="21" y2="6" {new_style}/>', "edge of neither parent")
              + key(f'<rect x="1" y="0.5" width="12" height="11" rx="2.5" fill="{INK}"/>', "component taken from z", 14)
              + key(f'<rect x="1" y="0.5" width="12" height="11" rx="2.5" fill="#ffffff" stroke="{INK}"/>',
                    "feasible, kept from x", 14)
              + key(f'<rect x="1" y="0.5" width="12" height="11" rx="2.5" fill="#ffffff" stroke="{GRAY}" '
                    f'stroke-dasharray="2 1.4"/>', "infeasible", 14)
              + key(f'<circle cx="6" cy="6" r="2.6" fill="#ffffff" stroke="{BLUE}" stroke-width="1.1"/>',
                    "common node removed with the subpath", 12))
    return f'<div class="legend">{legend}</div><div class="diagrams">{"".join(cells)}</div>'


def components_table(data: Data, inst: str) -> str:
    ex = Example(data, inst)
    rows = []
    for comp in ex.components():
        status = "taken from z" if comp["taken"] else "feasible" if comp["feasible"] else "infeasible"
        rows.append(f'<tr><td class="num">{comp["id"] + 1}</td><td class="num">{len(comp["members"])}</td>'
                    f'<td class="num">{comp["x"]}</td><td class="num">{comp["z"]}</td>'
                    f'<td class="num">{comp["crossing"]}</td><td class="num">{signed(comp["dm"], 0) if comp["dm"] else "0"}</td>'
                    f'<td class="num">{signed(comp["df"], 0) if comp["df"] else "0"}</td><td>{status}</td></tr>')
    return "".join(rows)


def example_text(data: Data, inst: str) -> str:
    """The choice of the partition crossover in the example of Figure 1, in words."""
    ex = Example(data, inst)
    comps = ex.components()
    taken = [c for c in comps if c["taken"]]
    kept = [c for c in comps if c["feasible"] and not c["taken"]]
    infeasible = [c for c in comps if not c["feasible"]]

    def ids(items: list[dict[str, object]]) -> str:
        return ("component " if len(items) == 1 else "components ") + listing([str(c["id"] + 1) for c in items])

    sentences = []
    if taken:
        dm, df = sum(c["dm"] for c in taken), sum(c["df"] for c in taken)
        alone = len(taken) > 1 and all(c["dm"] != 0 for c in taken)
        sentences.append(f"The dynamic programming took {ids(taken)} from z. " +
                         ("Each of them changes the number of nodes, so none could be taken alone; together they keep it "
                          if alone else
                          "Together they keep the number of nodes " if len(taken) > 1 else "It keeps the number of nodes ") +
                         f"(ΣΔm = {dm}) and change{'s' if len(taken) == 1 else ''} the objective by ΣΔf = {signed(df, 0)}, "
                         f"so the offspring has f = {num(ex.x_objective)} {'−' if df < 0 else '+'} {num(abs(df))} = "
                         f"{num(ex.x_objective + df)}.")
    if kept:
        sentences.append(f"The feasible {ids(kept)} {'stays' if len(kept) == 1 else 'stay'} as in x: no combination "
                         f"with {'it' if len(kept) == 1 else 'them'} has m nodes and a lower objective.")
    if infeasible:
        crossing = sorted({c["crossing"] for c in infeasible})
        sentences.append(f"{capital(ids(infeasible))} {'is' if len(infeasible) == 1 else 'are'} infeasible "
                         f"({listing([str(v) for v in crossing])} common edges leave "
                         f"{'it' if len(infeasible) == 1 else 'them'}) and {'stays' if len(infeasible) == 1 else 'stay'} "
                         f"as in x.")
    if ex.offspring and ex.optimum:
        child_edges, optimum_edges = edge_set(ex.offspring[1]), edge_set(ex.optimum[1])
        changed = len(optimum_edges - child_edges)
        sentences.append("The offspring was already a local optimum." if changed == 0 else
                         f"Local search then replaced {changed} of its edges and reached f = {num(ex.optimum[0])}.")
    return " ".join(sentences)


def runs_figure(data: Data) -> str:
    """Distribution of the objective over the runs of the earlier methods and of the method."""
    width, left, right, top = 670.0, 176.0, 650.0, 22.0
    row_height, group_gap = 16.5, 17.0
    panels = []
    earlier = [(ILS, "ILS"), (LNS, "LNS, 3–5 subpaths"), (LNS_REGIONS, "LNS, regions"), (HEA1, "HEA, operator 1"),
               (HEA2M, "HEA, operator 2 + mutation"), (HEA3, "HEA, operator 3")]
    for inst in INSTANCES:
        groups = [(f"Earlier methods ({RUNS} runs each)", [(name, INK, data.objectives(inst, method))
                                                          for method, name in earlier]),
                  (f"{NAME} ({RUNS} runs)", [(NAME, BLUE, data.objectives(inst, OWN))])]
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
                      f'objective of the runs of the earlier methods and of {NAME}"><text x="0" y="12" '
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


# ---------------------------------------------------------------------- trajectories

TICKS_MS = (0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
TICKS_PERCENT = (0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20)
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


def median_curve(runs: list[list[tuple[float, int]]], limit: float) -> list[tuple[float, float]]:
    """The median as a step function, until the time limit."""
    times = sorted({t for run in runs for t, _ in run if t <= limit}) + [limit]
    return [(t, value) for t, value in zip(times, median_at(runs, times)) if math.isfinite(value)]


def trajectory_figure(data: Data) -> str:
    """Median excess over the best known solution against time, both axes logarithmic; reaching the best
    known solution is drawn on the bottom line."""
    width, top, bottom, height = 670.0, 22.0, 186.0, 218.0
    columns = ((50.0, 330.0), (370.0, 650.0))
    series = [(ILS, INK, 1.6, "", "ILS (assignment 6)"), (LNS, INK, 1.4, LNS_DASH, "LNS, 3–5 subpaths (assignment 7)"),
              (HEA3, ORANGE, 2.0, "", "HEA, operator 3 (assignment 9)"), (OWN, BLUE, 2.2, "", NAME)]
    parts = []
    for (left, right), inst in zip(columns, INSTANCES):
        best = data.best_known(inst)
        limit = data.limit(inst)
        curves = {method: [(t, 100 * (value / best - 1)) for t, value in
                           median_curve(data.trajectories[inst][method], limit)] for method, *_ in series}
        points = [point for curve in curves.values() for point in curve]
        x_low = max(tick for tick in TICKS_MS if tick <= min(t for t, _ in points))
        x_high = min(tick for tick in TICKS_MS if tick >= max(t for t, _ in points))
        positive = [value for _, value in points if value > 0]
        y_low = max([tick for tick in TICKS_PERCENT if tick <= min(positive)] or [TICKS_PERCENT[0]])
        y_high = min(tick for tick in TICKS_PERCENT if tick >= max(positive))
        zero = bottom          # the best known solution
        floor = bottom - 14.0  # y_low

        def y(value: float) -> float:
            if value <= 0:
                return zero
            value = max(value, y_low)
            return floor - (floor - top) * math.log(value / y_low) / math.log(y_high / y_low)

        def x(t: float) -> float:
            return left + (right - left) * math.log(max(t, x_low) / x_low) / math.log(x_high / x_low)

        def path(curve: list[tuple[float, float]]) -> str:
            d = f"M{x(curve[0][0]):.1f},{y(curve[0][1]):.1f}"
            for (_, previous), (t, value) in zip(curve, curve[1:]):
                d += f"H{x(t):.1f}" + (f"V{y(value):.1f}" if value != previous else "")
            return d

        parts.append(f'<text x="{left}" y="12" class="panel">{inst}</text>')
        for tick in TICKS_PERCENT:
            if y_low <= tick <= y_high:
                parts.append(f'<line x1="{left}" y1="{y(tick):.1f}" x2="{right}" y2="{y(tick):.1f}" stroke="#e1e0d9" '
                             f'stroke-width="1"/><text x="{left - 6}" y="{y(tick) + 3.4:.1f}" text-anchor="end" '
                             f'class="tick">{tick:g} %</text>')
        parts.append(f'<text x="{left - 6}" y="{zero + 3.4:.1f}" text-anchor="end" class="tick">f*</text>')
        for tick in TICKS_MS:
            if x_low <= tick <= x_high:
                parts.append(f'<line x1="{x(tick):.1f}" y1="{top}" x2="{x(tick):.1f}" y2="{bottom}" stroke="#e1e0d9" '
                             f'stroke-width="1"/><text x="{x(tick):.1f}" y="{bottom + 13}" text-anchor="middle" '
                             f'class="tick">{tick:g}</text>')
        parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#c3c2b7" stroke-width="1"/>'
                     f'<text x="{(left + right) / 2:.1f}" y="{bottom + 27}" text-anchor="middle" class="axis">time since '
                     f'the start of the run [ms]</text>')
        parts.append('<g fill="none" stroke-linejoin="round" stroke-linecap="round">')
        for method, color, stroke, dash, _ in series:
            pattern = f' stroke-dasharray="{dash}"' if dash else ""
            parts.append(f'<path d="{path(curves[method])}" stroke="{color}" stroke-width="{stroke}"{pattern}/>')
        parts.append('</g>')
    figure = (f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Median excess over the '
              f'best known solution against time">{"".join(parts)}</svg>')
    legend = "".join(line_key(color, label, stroke, dash) for _, color, stroke, dash, label in series)
    return f'<div class="legend">{legend}</div>{figure}'


def diversity_figure(data: Data) -> str:
    """Average number of common edges of two members of the population against time (versions A-E of the
    comparison, mean over their runs)."""
    width, top, bottom, height = 670.0, 22.0, 168.0, 200.0
    columns = ((46.0, 330.0), (366.0, 650.0))
    low, high, step = 40.0, 100.0, 10.0
    methods = [v[0] for v in VERSIONS if v[5]]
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
        for method in methods:
            curve = data.population_curve(inst, method, "common_edges", experiment=True)
            path = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in curve)
            lines.append(f'<polyline points="{path}" fill="none" stroke="{VERSION_COLOR[method]}" stroke-width="2" '
                         f'stroke-linejoin="round"/>')
            points += [marker(SHAPES[method], x(t), y(v), VERSION_COLOR[method], 3.3) for t, v in curve]
        parts += lines + points
    figure = (f'<svg class="figure" viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Average number of '
              f'common edges of two members of the population against time">{"".join(parts)}</svg>')
    legend = "".join(line_key(VERSION_COLOR[m], f"{LETTER[m]}: {short_version(m)}", 2.0, shape=SHAPES[m])
                     for m in methods)
    return f'<div class="legend">{legend}</div>{figure}'


def short_version(method: str) -> str:
    return {"hea_op3_p20": "operator 3, population 20", "hea_op3_p60": "operator 3, population 60",
            "op1_subpath_p60": "operator 1 + SubpathRepair, 60", OWN: f"{NAME}, 60", "own_p20": f"{NAME}, 20",
            "own_no_op1": f"{NAME} without operator 1"}[method]


# --------------------------------------------------------------------------------- pages

class Report:
    def __init__(self) -> None:
        self.pages: list[str] = []

    def page(self, body: str) -> None:
        number = len(self.pages) + 1
        footer = (f'<div class="footer"><span>Evolutionary Computation · Assignment 10 · Own method</span>'
                  f'<span>{esc(AUTHORS[0][0])}, {esc(AUTHORS[1][0])} · page {number}</span></div>')
        self.pages.append(f'<section class="page" id="page-{number}"><div class="content">{body}</div>{footer}'
                          f'</section>')


def first_page(report: Report, data: Data) -> None:
    authors = " &nbsp;·&nbsp; ".join(f"{esc(name)} ({esc(index)})" for name, index in AUTHORS)
    limits = " and ".join(f"{ms(data.limit(i))} ms ({i})" for i in INSTANCES)
    best_avg = {i: data.previous_best[i][0][0] for i in INSTANCES}
    best_min = {i: data.previous_best[i][1][0] for i in INSTANCES}
    report.page(f"""
<div class="title">
  <div class="kicker">Evolutionary Computation · Assignment 10 · Report</div>
  <h1>Own method: hybrid evolutionary algorithm with partition crossover ({NAME})</h1>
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
<h2>2. Task and the proposed method</h2>
<p>The task is to propose a method that improves <b>both the average and the best result</b> of the earlier
assignments on both instances, with the same running time as before: the average running time of MSLS in assignment
6, {limits}. The best earlier results were an average of {both(lambda i: num(best_avg[i], 1))} (TSPA / TSPB,
HEA with operator 3 and a population of 40 in assignment 9) and a best solution of
{both(lambda i: num(best_min[i]))}.</p>
<p>Our method, <b>{NAME}</b>, is the steady-state hybrid evolutionary algorithm of assignment 9 with three changes:</p>
<ol>
<li><b>Partition crossover</b> (new operator, Section 2.1). The parts in which the two parents differ are found as the
connected components of the graph of their non-common edges. A component that both parents enter and leave through
the same two common edges can be taken from either parent without breaking the cycle; the best combination of such
components with exactly m nodes is chosen by <b>dynamic programming</b>. The offspring is never worse than the first
parent and combines the best parts of both.</li>
<li><b>SubpathRepair</b> (a modification of operator 2) instead of operator 2 with mutation: besides the nodes that the
second parent does not select, a <b>random subpath of 2–10 nodes</b> is removed from the first parent before the
repair of LNS (greedy weighted 2-regret). The removal is the destroy operator of LNS (assignment 7); unlike the random
mutation, it lets the repair rebuild a part of the cycle well.</li>
<li><b>Three operators used together and a larger population</b>: operator 1 of assignment 9 (common parts, random
rest) with probability {PROBABILITIES[0]}, SubpathRepair {PROBABILITIES[1]} and the partition crossover
{PROBABILITIES[2]}, with a population of <b>{POPULATION}</b> instead of 20. Operator 1 brings new structure into the
population, SubpathRepair improves members locally and the partition crossover combines what the others found; the
larger population keeps the different structures long enough for the partition crossover to combine them.</li>
</ol>
<p>Every offspring is improved by the local search with the list of moves (LM) of assignment 5, as in assignments 6–9.
The method was run {RUNS} times per instance. Section 5.4 compares it with the operator 3 of assignment 9 and with
versions without one of its parts ({EXPERIMENT_RUNS} runs each); Section 5.5 reports longer runs and an exact check
of the best solutions with an integer programming model.</p>""")


def method_pages(report: Report, data: Data) -> None:
    ex = {i: Example(data, i) for i in INSTANCES}
    report.page(f"""
<h2>2.1 Recombination operators</h2>
<p>The parents x and z are two different cycles of m = {SELECTED} nodes; x is the first parent drawn. A node is
<b>common</b> if both parents select it; an edge is <b>common</b> if both cycles contain it, in either direction.</p>
<ol>
<li><b>Operator 1: common parts, random rest</b> (assignment 9). The common edges form paths of common nodes; a common
node on no common edge is a path of one node. The offspring gets all common nodes and edges and is completed to m
nodes with nodes drawn uniformly from the other nodes, each a path of one node. The paths are joined into a cycle in a
uniformly random order, every path of two or more nodes in a random direction.</li>
<li><b>SubpathRepair</b> (modified operator 2). All nodes that z does not select are removed from x; the others keep
the order of x. Then, if more than s + 2 nodes are left, a subpath of s consecutive nodes, s drawn uniformly from
{SUBPATH[0]}–{SUBPATH[1]}, ending before a random node, is removed as well. The rest is completed to m nodes by the
repair of LNS (assignment 7): the cycle is broken at a random place, the greedy weighted 2-regret heuristic (path
version) inserts nodes until the path has m nodes, and its ends are joined.</li>
<li><b>Partition crossover</b> (new). The <b>difference graph</b> has the nodes of x and z and the edges of x or z that
are not common. Its connected components are the parts in which the parents differ; between them both parents follow
the same common paths. Every common edge that leaves a component belongs to both parents, and no other edge of the
parents leaves it. If exactly <b>two</b> common edges leave a component C, each parent enters C once and leaves it
once, so its nodes in C form <b>one path between the same two nodes</b>, and the path of z can replace the path of x:
the result is again one cycle. Such a component is <b>feasible</b>. Taking C from z changes the number of selected
nodes by Δm(C) = |z ∩ C| − |x ∩ C| (C may contain nodes selected by only one parent) and the objective by Δf(C), the
edges and node costs of z in C minus those of x. Any subset of feasible components can be taken together, because
the components share no edges; the subset with ΣΔm = 0 (exactly m nodes) and the lowest ΣΔf is found by <b>dynamic
programming over the change of the number of nodes</b>, like a knapsack problem. If the lowest ΣΔf is negative, the
offspring is x with these components taken from z: it is <b>better than x</b> and contains only edges of the parents.
Otherwise SubpathRepair is applied to the same parents instead.</li>
</ol>
<p>Components that are entered by four or more common edges are left as in x: each parent traverses them as several
paths, and taking the paths of z may split the cycle. The partition crossover is exact for the feasible components:
no other choice of them gives a better offspring with m nodes (tested by enumeration, Section 3.3).</p>
<h2>2.2 Population and parameters</h2>
<ul>
<li><b>Steady state</b> as in assignment 9: the initial population consists of {POPULATION} different local optima of
random solutions (part of the running time); in every iteration two different members are drawn uniformly as parents,
an operator is drawn with its probability, the offspring is improved by local search and replaces the worst member if
it is better and is not the same solution as a member (same objective and same m edges).</li>
<li><b>Population size {POPULATION}.</b> With 20 members (operator 3 of assignment 9), two members of the population
have on average {both(lambda i: f"{data.common_at(i, 'hea_op3_p20', 0.5):.0f}")} of their {SELECTED} edges in common after
half of the time limit (TSPA / TSPB, Section 5.3); the parents then differ in few small components and the partition
crossover has little to combine. A larger population costs a longer initial population
({both(lambda i: ms(data.times[i][OWN]["population_ms_average"]))} ms for {POPULATION} members) but keeps more different
structures: {both(lambda i: f"{data.common_at(i, OWN, 0.5):.0f}")} common edges at the same time.</li>
<li><b>Development.</b> The parameters were chosen in preliminary experiments with a prototype on both instances:
subpaths of 10–30 nodes, other probabilities of the operators, populations of 30–80, crowding, restarts and islands,
a greedy initial population, and a local search with candidate moves instead of LM were all worse or not better.</li>
</ul>
<p>The example in Figure 1 shows two members of a partly converged population of TSPA (after half of the time limit
of a separate run): {ex["TSPA"].count} components, {len(ex["TSPA"].feasible)} of them feasible; the partition crossover took
{len(ex["TSPA"].taken)} from z.</p>""")
    report.page(f"""
<div class="tablehead">Figure 1. Two members of a partly converged population of TSPA and the offspring of the partition
crossover (before and after local search) and of SubpathRepair</div>
{operator_figure(data, "TSPA")}
<table class="results times compact">
<caption>Table 1. The components of the difference graph in Figure 1: nodes, nodes of x and of z in it, common edges
leaving it, and the change of the number of nodes and of the objective if it is taken from z</caption>
<thead><tr><th class="num">component</th><th class="num">nodes</th><th class="num">of x</th><th class="num">of z</th>
<th class="num">common edges leaving</th><th class="num">Δm</th><th class="num">Δf</th><th>choice</th></tr></thead>
<tbody>{components_table(data, "TSPA")}</tbody></table>
<p>{example_text(data, "TSPA")}</p>""")


PSEUDOCODE_HEA = """<span class="c">Notation</span>
  n nodes, m = ⌈n/2⌉ selected; d(u, v) distance matrix; c(v) node cost; f objective
  S[0..m−1]  cycle of the selected nodes (positions modulo m);  μ = 60  population size
  same(x, y):  f(x) = f(y) and the cycles x and y have the same m edges
  LOCAL-SEARCH(S)  steepest local search with the list of moves (LM) of assignment 5, Section 3.2

<b>HEA-PX</b>(T)                                     <span class="c">// T = average running time of MSLS in assignment 6</span>
  P <- ∅                                         <span class="c">// the initial population is part of the running time</span>
  while |P| < μ:
    y <- LOCAL-SEARCH(RANDOM-SOLUTION());  if same(y, w) for no w in P:  P <- P ∪ {y}
  while the elapsed time < T:
    draw x from P uniformly;  draw z from P \\ {x} uniformly       <span class="c">// the parents</span>
    draw r uniformly from [0, 1)
    if r < 0.4:        y <- OPERATOR-1(x, z)
    else if r < 0.7:   y <- SUBPATH-REPAIR(x, z)
    else:              y <- PARTITION-CROSSOVER(x, z);  if y = NONE:  y <- SUBPATH-REPAIR(x, z)
    y <- LOCAL-SEARCH(y)
    w <- the worst member of P
    if f(y) < f(w) and same(y, v) for no v in P:  P <- (P \\ {w}) ∪ {y}
  return the best member of P

<b>RANDOM-SOLUTION</b>()
  Q <- random permutation of {0, ..., n−1};  return (Q[0], ..., Q[m−1])

<b>OPERATOR-1</b>(x, z)                            <span class="c">// assignment 9: common nodes and edges, random rest</span>
  V <- the nodes selected by x and by z;  E <- the edges of both x and z
  Q <- the paths formed by E, and a path of one node for every node of V on no edge of E
  draw m − |V| different nodes uniformly from the nodes not in V;  add a path of one node for each to Q
  shuffle Q uniformly;  reverse every path in Q with probability 1/2
  return the cycle that joins the paths of Q in this order

<b>SUBPATH-REPAIR</b>(x, z)                        <span class="c">// operator 2 of assignment 9 with a destroyed subpath</span>
  C <- the nodes of x that z selects, in the order of x (a cycle of k nodes)
  draw s uniformly from {2, ..., 10}
  if k > s + 2:  draw a node a of C uniformly;  remove the s nodes before a from C
  return REPAIR(BREAK(C))

<b>BREAK</b>(C)
  draw an edge (a, b) of the cycle C uniformly, b following a;  return the path from b to a

<b>REPAIR</b>(Q)                       <span class="c">// greedy weighted 2-regret heuristic, path version (assignment 7)</span>
  while Q has fewer than m nodes:
    for every node v not in Q:
      best(v), second(v) <- the two smallest costs of inserting v into Q:
          d(v, a) + c(v)                          before the first node a of Q
          d(b, v) + c(v)                          after the last node b of Q
          d(a, v) + d(v, b) − d(a, b) + c(v)      between consecutive nodes a, b of Q
      score(v) <- (second(v) − best(v)) − best(v)
    insert the node with the highest score at its cheapest place
  return the cycle obtained by joining the ends of Q"""

PSEUDOCODE_PX = """<b>PARTITION-CROSSOVER</b>(x, z)                    <span class="c">// returns NONE if no choice is better than x</span>
  G <- the graph on all nodes with the edges of x or z that are not edges of both   <span class="c">// difference graph</span>
  K[1..r] <- the connected components of G with at least one edge   <span class="c">// depth-first search, O(n)</span>
  for every component C:
    cross(C) <- the number of common edges with exactly one end in C
    Δm(C) <- |C ∩ nodes of z| − |C ∩ nodes of x|
    Δf(C) <- Σ d(e) over the edges of z inside C + Σ c(v) over the nodes of z in C
             − Σ d(e) over the edges of x inside C − Σ c(v) over the nodes of x in C
  F[1..k] <- the components C with cross(C) = 2                      <span class="c">// feasible components</span>
  D <- Σ |Δm(F[i])|                                                   <span class="c">// the largest change of the node count</span>
  best[0][0] <- 0;  best[0][δ] <- ∞ for δ ≠ 0                         <span class="c">// δ in −D..D</span>
  for i <- 1..k:                                                      <span class="c">// knapsack over the node count</span>
    for δ in −D..D:
      best[i][δ] <- min( best[i−1][δ],                                <span class="c">// keep F[i] from x</span>
                         best[i−1][δ − Δm(F[i])] + Δf(F[i]) )          <span class="c">// take F[i] from z</span>
  if best[k][0] ≥ 0:  return NONE
  A <- the components taken on the way to best[k][0] (followed back through the choices)
  for every node v:  neighbours(v) <- its two neighbours in z if v is in a component of A, otherwise in x
  return the cycle given by the neighbours                            <span class="c">// f = f(x) + best[k][0] &lt; f(x)</span>"""

PSEUDOCODE_LM = """<span class="c">a→b  an edge of S traversed in the direction of S.  Moves: only the change Δ of f is computed</span>
  <b>2-OPT</b>(a→b, c→d)    two edges of S without a common node: remove (a, b), (c, d); add (a, c), (b, d)
                    Δ = d(a, c) + d(b, d) − d(a, b) − d(c, d)            <span class="c">// reverses the path b → ... → c</span>
  <b>EXCHANGE</b>(u, v)     u selected, with neighbours p and s in S; v not selected: v replaces u
                    Δ = d(p, v) + d(v, s) + c(v) − d(p, u) − d(u, s) − c(u)

<span class="c">LM: improving moves ordered by Δ, the best first. A stored move consists of nodes only: 2-opt (a→b, c→d) keeps</span>
<span class="c">the removed edges with their directions at evaluation; exchange (u, p, s, v): u, between p and s, is replaced by v</span>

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
  return NONE

<b>EVALUATE-ALL</b>(S, LM)
  for every pair of edges of S without a common node: insert both 2-opt reconnections with Δ < 0 into LM
  for every selected u and not selected v: insert EXCHANGE(u, v) into LM if its Δ < 0

<b>EVALUATE-NEW</b>(S, LM, move)              <span class="c">// after move has been applied to S</span>
  E <- the two edges added by move;  N <- their end nodes (4 for 2-opt; p, v, s for an exchange)
  for e in E, for every edge f of S without a common node with e: insert the improving 2-opt moves of (e, f)
  for u in N, for every not selected v: insert EXCHANGE(u, v) if improving
  if move was an exchange that removed u: for every selected w not in N: insert EXCHANGE(w, u) if improving

<b>LOCAL-SEARCH</b>(S)                        <span class="c">// steepest local search with LM</span>
  LM <- ∅;  EVALUATE-ALL(S, LM)
  loop
    move <- TAKE-BEST(LM, S)
    if move = NONE: return S              <span class="c">// LM holds every improving move: local optimum</span>
    apply move to S;  EVALUATE-NEW(S, LM, move)"""


def algorithm_pages(report: Report, data: Data) -> None:
    report.page(f"""
<h2>3. Algorithm (pseudocode)</h2>
<pre class="code">{PSEUDOCODE_HEA}</pre>""")
    report.page(f"""
<h2>3.1 Partition crossover</h2>
<pre class="code">{PSEUDOCODE_PX}</pre>
<h2>3.2 Local search with a list of moves (LM)</h2>
<p>LOCAL-SEARCH is the steepest local search with the list of improving moves (LM) of assignment 5 (the variant that
evaluates the new moves after each move), used in assignments 6–9; it reaches the same local optimum as the basic
steepest local search, about 2.3× faster.</p>
<pre class="code small">{PSEUDOCODE_LM}</pre>""")


def late_runs(data: Data) -> tuple[list[tuple[str, str, float]], int]:
    """Runs that ended more than 1 ms after their time limit (instance, label, time), and the number of runs."""
    late, total = [], 0
    for inst in INSTANCES:
        limit = data.limit(inst)
        for rows, run_limit, label in ((data.runs[inst], limit, lambda m: f"run of {NAME}"),
                                       (data.experiment_runs[inst], limit, lambda m: f"run of version {LETTER[m]}"),
                                       (data.long_runs[inst], LONG_FACTOR * limit, lambda m: "long run")):
            total += len(rows)
            late += [(inst, label(r["method_name"]), float(r["time_ms"])) for r in rows
                     if float(r["time_ms"]) > run_limit + 1]
    return late, total


def implementation_page(report: Report, data: Data) -> None:
    late, total = late_runs(data)
    if not late:
        late_text = f"All {total} runs ended less than 1 ms after their time limit."
    else:
        cases = listing([f"{label} on {inst}, {ms(t)} ms" for inst, label, t in late])
        late_text = (f"All {total} runs except {'one' if len(late) == 1 else len(late)} ended less than 1 ms after their time "
                     f"limit. One offspring takes well under 1 ms, so in {'that run' if len(late) == 1 else 'these runs'} "
                     f"({cases}) the system must have suspended the process during the last offspring.")
    validation = data.validation
    if validation and (validation["checks"] is None or validation["failures"] != 0):
        sys.exit("exact/validation.log is incomplete or reports failures; the report would misstate the validation")
    validation_text = (f"The exact check (Section 5.5) was itself validated on {validation['brute']} random sub-instances "
                       f"of 10–14 nodes against complete enumeration and on {validation['mtz']} of 18–22 nodes against an "
                       f"independent model (Miller–Tucker–Zemlin constraints"
                       + ("" if not validation["skipped"] else
                          f"; {COUNT_WORDS.get(validation['skipped'], str(validation['skipped']))} more "
                          f"{'was' if validation['skipped'] == 1 else 'were'} skipped because that model did not finish "
                          f"within 10 minutes")
                       + f"): in all {validation['checks']} checks it "
                       f"proved the true optimum and found a solution of that objective when one was allowed "
                       f"({validation['failures']} failures)." if validation else "")
    report.page(f"""
<h2>3.3 Implementation and verification</h2>
<ul>
<li><b>Population.</b> Every member is stored with its route and the successor and predecessor of every node, so
that common edges are found in O(1) per edge. Whether an offspring is the same as a member is decided by comparing the
objectives first and only then the m edges.</li>
<li><b>Partition crossover.</b> The components are found by an iterative depth-first search over the non-common edges
of both parents; one pass over the nodes counts the common edges leaving every component and computes Δm and Δf (every
node adds its cost and the halves of its two edges inside C for the parents that select it). The dynamic programming
table has k + 1 rows and 2D + 1 columns, both small (k ≤ the number of components, D ≤ the number of nodes in them), so
the operator takes O(n + k·D) time, a few microseconds. The offspring is built from the neighbours of every node in x
or, in a taken component, in z, and traversed once; its objective is checked against f(x) + ΣΔf.</li>
<li><b>SubpathRepair and operator 1</b> use the implementation of assignment 9; the repair is the one of assignment 7
(cheapest insertions kept in short sorted lists, the same result as the direct computation).</li>
<li><b>Time measurement.</b> The time limit is checked before every offspring. Describing the population at every
tenth of the time limit (for Section 5.3) is excluded from the running time.</li>
<li><b>Verification of the operators.</b> On all ordered pairs of members of populations at five stages of runs on both
instances (35 400 pairs), the components were compared with an independent union–find computation, the feasibility
with a count of the common edges leaving them, and the result of the dynamic programming with an enumeration of all
subsets of feasible components (up to 10 of them, 588 702 subsets): every subset gave one cycle, and the offspring
was always the best subset with m nodes. The offspring of all operators were checked to be cycles of m distinct
nodes with the right objective. A build with the checks of the standard library ran the whole experiment
without errors.</li>
<li><b>Verification of the results.</b> Every reported solution is checked to be a valid cycle of 100 distinct nodes
with the reported objective, and the basic steepest local search (without LM), run from it as an independent check,
must not find an improving move. An independent script recomputed all statistics from the files of the runs. The
best solutions were also checked with the provided solution checker (Section 6). {validation_text}</li>
</ul>
<h2>4. Computational experiment</h2>
<ul>
<li><b>Runs.</b> {NAME} was run {RUNS} times on each instance. The time limit is the average running time of MSLS in
assignment 6, {both(lambda i: ms(data.limit(i)))} ms (TSPA / TSPB), as for ILS, LNS and HEA; it includes the initial
population.</li>
<li><b>Comparison of versions</b> (Section 5.4): six versions, {EXPERIMENT_RUNS} runs each with the same time limit.
The versions took turns (first run of all versions, second run of all versions, ...), so that a slowdown of the computer
affects all of them alike, and in a run all versions with the same population size start from the same initial
population.</li>
<li><b>Long runs</b> (Section 5.5): {LONG_RUNS} runs of {NAME} with {LONG_FACTOR} times the time limit.</li>
<li><b>Earlier methods.</b> The results of MSLS and ILS are those of assignment 6, of LNS those of assignment 7 and of
HEA those of assignment 9, obtained on the same computer with the same compiler settings and time limit.</li>
<li><b>Environment.</b> AMD Ryzen 7 7840HS, Windows 11, mains power; GCC 16.2 (MSYS2 UCRT64), CMake Release build
(<span class="nowrap">-O3 -march=x86-64-v2</span>), single thread. {late_text}</li>
</ul>""")


def results_pages(report: Report, data: Data) -> None:
    methods = [method for _, method, *_ in PREVIOUS] + [HEA3_P40, OWN]
    best_avg = {i: min(data.value(i, m) for m in methods) for i in INSTANCES}

    def score_cells(method: str) -> str:
        return "".join(f'<td{" class=best" if data.value(i, method) == best_avg[i] else ""}>'
                       f'{objective_cell(data.stats[i][method])}</td>' for i in INSTANCES)

    def time_cells(method: str) -> str:
        cells = []
        for inst in INSTANCES:
            row = data.times[inst][method]
            population = row.get("population_ms_average")
            cells.append(f"<td>{ms(row['average_ms'])} ({ms(row['minimum_ms'])} – {ms(row['maximum_ms'])})</td>"
                         f'<td class="num">{ms(population) if population else "—"}</td>')
        return "".join(cells)

    earlier = "".join(f"<tr><th>{esc(label)}</th>{score_cells(method)}</tr>" for _, method, label, _ in PREVIOUS)
    earlier += f"<tr><th>{esc(P40_LABEL)}</th>{score_cells(HEA3_P40)}</tr>"
    earlier_times = "".join(f"<tr><th>{esc(label)}</th>{time_cells(method)}</tr>" for _, method, label, _ in PREVIOUS)
    hits = {i: data.hits(data.objectives(i, OWN), i) for i in INSTANCES}
    family = {MSLS: "MSLS (assignment 6)", ILS: "ILS (assignment 6)", LNS: "LNS (assignment 7)",
              LNS_REGIONS: "LNS (assignment 7)", HEA1: "HEA (assignment 9)", HEA2M: "HEA (assignment 9)",
              HEA3: "HEA (assignment 9)", HEA3_P40: "HEA (assignment 9)"}

    def earlier_reached(inst: str) -> str:
        best = data.best_known(inst)
        names = list(dict.fromkeys(family[m] for m in methods if m != OWN and round(data.value(inst, m, "min")) == best))
        if names:
            return f"on {inst} it was also reached by {listing(names)}"
        return (f"on {inst} it was found only in this assignment (the best earlier solution was "
                f"{num(data.previous_best[inst][1][0])})")

    proved = [i for i in INSTANCES if data.exact[i] and data.exact[i]["proved"] == data.best_known(i)]
    optimal = ("" if not proved else " The exact check of Section 5.5 proved it optimal on " +
               ("both instances." if len(proved) == len(INSTANCES) else f"{proved[0]}."))
    report.page(f"""
<h2>5. Results</h2>
<table class="results">
<caption>Table 2. Objective function: average (minimum – maximum) over {RUNS} runs; the lowest average in bold</caption>
<thead><tr><th>Method</th><th>TSPA</th><th>TSPB</th></tr></thead>
<tbody><tr class="group"><th colspan="3">Earlier methods</th></tr>{earlier}
<tr class="group"><th colspan="3">Own method</th></tr><tr class="member"><th>{NAME}, population {POPULATION}</th>
{score_cells(OWN)}</tr></tbody></table>
<p>{NAME} reached the best known objective, f* = {both(lambda i: num(data.best_known(i)))} (TSPA / TSPB), in
{both(lambda i: str(hits[i]))} of its {RUNS} runs. f* is the lowest objective found in all assignments;
{"; ".join(earlier_reached(i) for i in INSTANCES)}.{optimal}</p>
<table class="results times">
<caption>Table 3. Running time of one run in ms: average (minimum – maximum), and the average time of the initial
population of HEA</caption>
<thead><tr><th rowspan="2">Method</th><th colspan="2">TSPA</th><th colspan="2">TSPB</th></tr>
<tr><th>run</th><th class="num">population</th><th>run</th><th class="num">population</th></tr></thead>
<tbody><tr class="group"><th colspan="5">Earlier methods</th></tr>{earlier_times}
<tr class="group"><th colspan="5">Own method</th></tr><tr class="member"><th>{NAME}, population {POPULATION}</th>
{time_cells(OWN)}</tr></tbody></table>""")
    def p_cell(p: float) -> str:
        return "&lt; 0.001" if p < 0.001 else f"{p:.3f}"

    tests: dict[str, dict[str, float]] = {}
    test_rows = []
    for method, label in [(method, label) for _, method, label, _ in PREVIOUS] + [(HEA3_P40, P40_LABEL)]:
        cells = []
        for inst in INSTANCES:
            own = data.stats[inst][OWN]
            if method == HEA3_P40:  # only the average and the standard deviation of its runs were saved
                other = data.stats[inst][method]
                p = welch_p((float(own["avg"]), float(own["sd"]), RUNS), (float(other["avg"]), float(other["sd"]), RUNS))
            else:
                p = mann_whitney(data.objectives(inst, OWN), data.objectives(inst, method))
            tests.setdefault(method, {})[inst] = p
            cells.append(f'<td class="num">{signed(data.value(inst, OWN) - data.value(inst, method))}</td>'
                         f'<td class="num">{p_cell(p)}</td>')
        test_rows.append(f"<tr><th>{esc(label)}</th>{''.join(cells)}</tr>")
    saved = [m for m in tests if m != HEA3_P40]
    worst = max(tests[m][i] for m in saved for i in INSTANCES)
    p40 = both(lambda i: p_cell(tests[HEA3_P40][i]).replace("&lt; ", "&lt;&nbsp;"))
    versions = {m: [mann_whitney(data.experiment_objectives(i, m), data.experiment_objectives(i, OWN)) for i in INSTANCES]
                for m in ("hea_op3_p20", "hea_op3_p60")}
    same = max(max(v) for v in versions.values())
    lower = all(data.value(i, OWN) < data.value(i, m) for m in tests for i in INSTANCES)
    lower_versions = all(float(data.experiment_stats[i][OWN]["avg"]) < float(data.experiment_stats[i][m]["avg"])
                         for m in versions for i in INSTANCES)
    if not (lower and lower_versions):
        sys.exit("Table 4: the text assumes that HEA-PX has the lowest average; rewrite it for these results")
    weak = [i for i in INSTANCES if tests[HEA3_P40][i] >= 0.05]
    weak_text = ("" if not weak else
                 f"; on {weak[0]} this difference is not significant at the 5&nbsp;% level, but there the population "
                 f"of 40 averaged only {num(data.value(weak[0], HEA3_P40) - data.best_known(weak[0]), 1)} above f*, "
                 f"which left little to improve" if len(weak) == 1 else
                 "; the differences are not significant at the 5&nbsp;% level")
    test_text = (f"HEA-PX is better than every earlier method whose runs were saved with "
                 f"{'p&nbsp;&lt;&nbsp;0.001' if worst < 0.001 else f'p&nbsp;≤&nbsp;{worst:.3f}'} on both instances. Of the additional "
                 f"experiment of assignment 9 (operator 3, population 40), only the average and the standard deviation "
                 f"were saved; Welch's t-test on them gives p&nbsp;=&nbsp;{p40} (TSPA / TSPB){weak_text}. In the comparison of "
                 f"Section 5.4 ({EXPERIMENT_RUNS} runs each, same conditions), HEA-PX was better than operator 3 with 20 "
                 f"and with {POPULATION} members with {'p&nbsp;&lt;&nbsp;0.001' if same < 0.001 else f'p&nbsp;≤&nbsp;{same:.3f}'} on both "
                 f"instances (Table&nbsp;8).")
    report.page(f"""
<div class="tablehead">Figure 2. Objective of the {RUNS} runs of the earlier methods and of {NAME}</div>
{runs_figure(data)}
<table class="results times compact">
<caption>Table 4. {NAME} against the earlier methods: difference of the averages ({NAME} minus the method) and p-value of
the two-sided Mann–Whitney test on the {RUNS} runs of each (for the additional experiment of assignment 9, Welch's t-test
on its average and standard deviation)</caption>
<thead><tr><th rowspan="2">Method</th><th colspan="2" class="center">TSPA</th><th colspan="2" class="center">TSPB</th></tr>
<tr><th class="num">difference</th><th class="num">p</th><th class="num">difference</th><th class="num">p</th></tr></thead>
<tbody>{"".join(test_rows)}</tbody></table>
<p>{test_text}</p>""")


def operators_page(report: Report, data: Data) -> None:
    def operator_rows() -> str:
        rows = []
        for operator, label in OPERATORS:
            cells = []
            for inst in INSTANCES:
                cells.append(f'<td class="num">{data.operator_share(inst, operator, "offspring"):.1f} %</td>'
                             f'<td class="num">{data.operator_rate(inst, operator, "accepted"):.1f} %</td>'
                             f'<td class="num">{data.operator_rate(inst, operator, "copies"):.1f} %</td>'
                             f'<td class="num">{data.operator_share(inst, operator, "best"):.0f} %</td>')
            rows.append(f'<tr><th>{label}</th>{"".join(cells)}</tr>')
        return "".join(rows)

    def run_cells(field: str, decimals: int = 1) -> str:
        return "".join(f'<td class="num">{num(data.own_iterations(i, field), decimals)}</td>' for i in INSTANCES)

    def px(inst: str) -> dict[str, float]:
        calls = data.partition(inst, "calls")
        improved = data.partition(inst, "improved")
        return {"improved": 100 * improved / calls, "components": data.partition(inst, "components") / calls,
                "feasible": data.partition(inst, "feasible") / calls, "taken": data.partition(inst, "taken") / improved,
                "accepted": 100 * data.partition(inst, "improved_accepted") / improved,
                "copies": 100 * data.partition(inst, "improved_copies") / improved,
                "unchanged": 100 * data.partition(inst, "improved_unchanged") / improved,
                "best": 100 * data.partition(inst, "improved_best") / data.own_iterations(inst, "improvements_average")}

    stats = {i: px(i) for i in INSTANCES}

    def px_cells(field: str, unit: str = " %", decimals: int = 1) -> str:
        return "".join(f'<td class="num">{stats[i][field]:.{decimals}f}{unit}</td>' for i in INSTANCES)

    offspring_us = both(lambda i: num(data.offspring_us(i), 1))
    report.page(f"""
<h2>5.1 Offspring and operators</h2>
<table class="results times compact">
<caption>Table 5. Offspring of one run of {NAME} (averages over the {RUNS} runs)</caption>
<thead><tr><th></th><th class="num">TSPA</th><th class="num">TSPB</th></tr></thead>
<tbody><tr><th>Offspring generated</th>{run_cells("iterations_average")}</tr>
<tr><th>... accepted into the population</th>{run_cells("accepted_average")}</tr>
<tr><th>... rejected as copies of members</th>{run_cells("copies_average")}</tr>
<tr><th>... new best solutions</th>{run_cells("improvements_average")}</tr>
<tr><th>Local optima rejected as copies in the initial population</th>{run_cells("initial_copies_average")}</tr></tbody>
</table>
<p>One offspring took {offspring_us} µs on average (TSPA / TSPB), including the recombination, the local search and the
replacement.</p>
<table class="results times compact">
<caption>Table 6. Operators: share of all offspring, percentage of the operator's offspring that were accepted and that
were copies, and share of the new best solutions (the partition crossover includes its fallbacks to SubpathRepair)</caption>
<thead><tr><th rowspan="2">Operator</th><th colspan="4" class="center">TSPA</th><th colspan="4" class="center">TSPB</th></tr>
<tr><th class="num">offspring</th><th class="num">accepted</th><th class="num">copies</th><th class="num">new best</th>
<th class="num">offspring</th><th class="num">accepted</th><th class="num">copies</th><th class="num">new best</th></tr></thead>
<tbody>{operator_rows()}</tbody></table>
<table class="results times compact">
<caption>Table 7. The partition crossover (averages over all calls in the {RUNS} runs)</caption>
<thead><tr><th></th><th class="num">TSPA</th><th class="num">TSPB</th></tr></thead>
<tbody><tr><th>Calls that found a choice better than x</th>{px_cells("improved")}</tr>
<tr><th>Components of the difference graph per call</th>{px_cells("components", "", 2)}</tr>
<tr><th>... feasible components per call</th>{px_cells("feasible", "", 2)}</tr>
<tr><th>Components taken from z per improved offspring</th>{px_cells("taken", "", 2)}</tr>
<tr><th>Improved offspring that were already local optima</th>{px_cells("unchanged")}</tr>
<tr><th>Improved offspring accepted / copies after local search</th>
{"".join(f'<td class="num">{stats[i]["accepted"]:.1f} % / {stats[i]["copies"]:.1f} %</td>' for i in INSTANCES)}</tr>
<tr><th>Share of the new best solutions from improved offspring</th>{px_cells("best", " %", 0)}</tr></tbody></table>""")


def convergence_page(report: Report, data: Data) -> None:
    def excess(inst: str, method: str, t: float) -> float:
        return 100 * (median_at(data.trajectories[inst][method], [t])[0] / data.best_known(inst) - 1)

    def reached(inst: str, method: str) -> float:
        """Time at which the median reached f* (infinite if it did not)."""
        curve = median_curve(data.trajectories[inst][method], data.limit(inst))
        return next((t for t, value in curve if value <= data.best_known(inst)), math.inf)

    reach = {i: reached(i, OWN) for i in INSTANCES}
    reach_text = ("; ".join(f"on {i} the median reached f* after {num(reach[i], 1)} ms" if math.isfinite(reach[i]) else
                            f"on {i} it ended {excess(i, OWN, data.limit(i)):.3f} % above f*" for i in INSTANCES))
    lower = all(excess(i, OWN, data.limit(i)) < excess(i, HEA3, data.limit(i)) for i in INSTANCES)
    reach_text = ("and then falls faster: " if lower else "; ") + reach_text
    diverse = all(data.common_at(i, OWN, f) < data.common_at(i, "hea_op3_p20", f) for i in INSTANCES for f in (0.5, 1))
    diversity_text = (", so it keeps more different structures until the end, which the partition crossover can combine."
                      if diverse else ".")
    report.page(f"""
<h2>5.2 Trajectory of the best solution</h2>
<p>Every run records the time and the objective whenever a new best solution is found. Figure 3 shows how far the median
over the {RUNS} runs was from the best known solution f* at every moment. The curve of {NAME} starts later than that of
HEA of assignment 9, because its initial population is three times larger, {reach_text}. At the
time limit, the median of HEA with operator 3 (assignment 9) was {both(lambda i: f"{excess(i, HEA3, data.limit(i)):.3f}")} %
above f* and that of ILS {both(lambda i: f"{excess(i, ILS, data.limit(i)):.3f}")} % (TSPA / TSPB).</p>
<div class="tablehead">Figure 3. Median of the best objective found so far, as percentage above the best known solution
f*, against time (both axes logarithmic; f* itself on the bottom line)</div>
{trajectory_figure(data)}
<h2>5.3 Diversity of the population</h2>
<p>Figure 4 shows the average number of common edges of two members of the population for the versions of Section 5.4
(mean over their {EXPERIMENT_RUNS} runs). With 20 members, two members of the population of operator 3 (A) share
{both(lambda i: f"{data.common_at(i, 'hea_op3_p20', 0.5):.0f}")} of their {SELECTED} edges after half of the time limit and
{both(lambda i: f"{data.common_at(i, 'hea_op3_p20', 1):.0f}")} at the end (TSPA / TSPB); with {POPULATION} members,
{NAME} (D) has {both(lambda i: f"{data.common_at(i, OWN, 0.5):.0f}")} and {both(lambda i: f"{data.common_at(i, OWN, 1):.0f}")}
common edges{diversity_text}</p>
<div class="tablehead">Figure 4. Average number of common edges of two members of the population against time</div>
{diversity_figure(data)}""")


def experiment_page(report: Report, data: Data) -> None:
    def cells(method: str) -> str:
        out = []
        for inst in INSTANCES:
            row = data.experiment_stats[inst][method]
            values = data.experiment_objectives(inst, method)
            best = min(float(data.experiment_stats[inst][m]["avg"]) for m, *_ in VERSIONS)
            p = mann_whitney(values, data.experiment_objectives(inst, OWN)) if method != OWN else None
            out.append(f'<td{" class=best" if float(row["avg"]) == best else ""}>{objective_cell(row)}</td>'
                       f'<td class="num">{data.hits(values, inst)}</td>'
                       f'<td class="num">{num(float(data.experiment_iterations[inst][method]["iterations_average"]))}</td>'
                       f'<td class="num">{"—" if p is None else ("&lt; 0.001" if p < 0.001 else f"{p:.3f}")}</td>')
        return "".join(out)

    def probabilities(values: tuple[float, ...]) -> str:
        return " / ".join(f"{v:g}" for v in values)

    rows = "".join(f'<tr><th class="nowrap">{letter}</th><td class="num">{size}</td><td class="num">'
                   f'{probabilities(prob)}</td>{cells(method)}</tr>' for method, letter, _, size, prob, _ in VERSIONS)
    descriptions = "".join(f"<li><b>{letter}</b>: {esc(label)}</li>" for _, letter, label, *_ in VERSIONS)

    def avg(inst: str, method: str) -> float:
        return float(data.experiment_stats[inst][method]["avg"])

    def change(method: str, reference: str) -> str:
        ps = [mann_whitney(data.experiment_objectives(i, method), data.experiment_objectives(i, reference))
              for i in INSTANCES]
        return (both(lambda i: signed(avg(i, method) - avg(i, reference))) + " (" +
                " / ".join("p&nbsp;&lt;&nbsp;0.001" if p < 0.001 else f"p&nbsp;=&nbsp;{p:.3f}" for p in ps) + ")")

    report.page(f"""
<h2>5.4 Contribution of the parts of the method</h2>
<p>Six versions were run {EXPERIMENT_RUNS} times each with the same time limit (Table 8). A–D add the changes of
{NAME} one by one to the operator 3 of assignment 9 (operator 1 or operator 2 with mutation, each with probability 1/2);
E and F remove a part of {NAME}.</p>
<ul class="compact">{descriptions}</ul>
<table class="results times compact small">
<caption>Table 8. Versions: population, probabilities of operator 1 / SubpathRepair / partition crossover / operator 2
with mutation; objective, average (minimum – maximum) over {EXPERIMENT_RUNS} runs; runs that reached f*; average number of
offspring; p-value of the Mann–Whitney test against D. The lowest average in bold</caption>
<thead><tr><th rowspan="2"></th><th rowspan="2" class="num">pop.</th><th rowspan="2" class="num">probabilities</th>
<th colspan="4" class="center">TSPA</th><th colspan="4" class="center">TSPB</th></tr>
<tr><th>objective</th><th class="num">f*</th><th class="num">offspring</th><th class="num">p</th>
<th>objective</th><th class="num">f*</th><th class="num">offspring</th><th class="num">p</th></tr></thead>
<tbody>{rows}</tbody></table>
<p>Changes of the average (TSPA / TSPB): the larger population alone (A → B) {change("hea_op3_p60", "hea_op3_p20")};
SubpathRepair instead of operator 2 with mutation (B → C) {change("op1_subpath_p60", "hea_op3_p60")}; the partition
crossover (C → D) {change(OWN, "op1_subpath_p60")}. With 20 members (E) {NAME} averaged {change("own_p20", OWN)} against D,
and without operator 1 (F) {change("own_no_op1", OWN)}.</p>""")


def long_page(report: Report, data: Data) -> None:
    def long_cells(inst: str) -> str:
        values = data.long_objectives(inst)
        last = median(run[-2][0] for run in data.long_trajectories[inst][LONG])
        row = data.long_stats[inst][LONG]
        return (f"<td>{objective_cell(row)}</td><td class=\"num\">{data.hits(values, inst)} of {LONG_RUNS}</td>"
                f"<td class=\"num\">{num(last, 0)}</td>")

    exact_rows = []
    for inst in INSTANCES:
        log = data.exact[inst]
        if not log:
            exact_rows.append(f"<tr><th>{inst}</th><td colspan=\"5\">not run</td></tr>")
            continue
        kept = log["kept"]
        if log["proved"] is not None:
            verdict = f"no solution below {num(log['proved'])}: <b>{num(log['proved'])} is optimal</b>"
        elif log["found"] is not None:
            verdict = f"found a solution with f = {num(log['found'])}"
        else:
            verdict = "not decided within the time limit"
        exact_rows.append(f"<tr><th>{inst}</th><td class=\"num\">{num(log['bound'], 2)}</td>"
                          f"<td class=\"num\">{num(log['upper'])}</td><td class=\"num\">{num(kept[0]) if kept else '—'} of "
                          f"{num(kept[1]) if kept else '—'}</td><td class=\"num\">{num(log['cuts']) if log['cuts'] else '—'}</td>"
                          f"<td>{verdict}</td></tr>")
    long_hits = {i: data.hits(data.long_objectives(i), i) for i in INSTANCES}
    hits = {i: data.hits(data.objectives(i, OWN), i) for i in INSTANCES}
    long_text = ("All of them ended at f*" if all(long_hits[i] == LONG_RUNS for i in INSTANCES) else
                 f"{both(lambda i: str(long_hits[i]))} of them ended at f*")
    optimal = all(data.exact[i] and data.exact[i]["proved"] == data.best_known(i) for i in INSTANCES)
    no_better = "; the exact check below shows that no better solution exists" if optimal else ""
    last = {i: median(run[-2][0] for run in data.long_trajectories[i][LONG]) for i in INSTANCES}
    stagnation = (f" In the median long run, the last new best solution was found after {both(lambda i: num(last[i], 0))} ms"
                  + (", within the normal time limit: once the population has converged, more time rarely helps."
                     if all(last[i] < data.limit(i) for i in INSTANCES) else "."))
    for inst in INSTANCES:
        missed = sorted(v for v in data.long_objectives(inst) if v != data.best_known(inst))
        if missed:
            counts = {v: missed.count(v) for v in sorted(set(missed))}
            stagnation += (f" On {inst}, the {len(missed)} long run{'s' if len(missed) > 1 else ''} that missed f* ended at "
                           + listing([f"{num(v)} ({c} run{'s' if c > 1 else ''})" for v, c in counts.items()]) + ".")
    report.page(f"""
<h2>5.5 Long runs and optimality</h2>
<p><b>Long runs.</b> {NAME} was run {LONG_RUNS} times with {LONG_FACTOR} times the time limit
({both(lambda i: num(LONG_FACTOR * data.limit(i), 0))} ms, TSPA / TSPB). {long_text} (Table 9), against
{both(lambda i: str(hits[i]))} of the {RUNS} runs with the normal time limit{no_better}.{stagnation}</p>
<table class="results times compact">
<caption>Table 9. {LONG_RUNS} runs with {LONG_FACTOR} times the time limit: objective, average (minimum – maximum); runs
that reached f*; median time of the last new best solution in ms</caption>
<thead><tr><th>Instance</th><th>objective</th><th class="num">runs at f*</th><th class="num">last new best</th></tr></thead>
<tbody>{"".join(f"<tr><th>{i}</th>{long_cells(i)}</tr>" for i in INSTANCES)}</tbody></table>
<p><b>Exact check.</b> To see whether f* can be improved at all, we wrote an integer programming check
(<code>exact/exact_check.py</code>, SciPy with the HiGHS solver). Variables: x<sub>e</sub> = 1 if edge e is in the cycle,
y<sub>v</sub> = 1 if node v is selected; minimise Σ d(e)·x<sub>e</sub> + Σ c(v)·y<sub>v</sub> subject to Σ y<sub>v</sub> = m,
Σ<sub>e∋v</sub> x<sub>e</sub> = 2y<sub>v</sub> and the subtour constraints x(δ(S)) ≥ 2y<sub>k</sub> for every node set S with
|S| &lt; m and k ∈ S (a cycle of m nodes leaves every smaller set). The linear relaxation is strengthened by adding
violated subtour constraints (connected components and Gomory–Hu minimum cuts of the support graph) and x<sub>e</sub> ≤
y<sub>v</sub>; its bound is computed from the dual solution by weak duality, so it does not depend on the accuracy of
the LP solver. An edge whose reduced cost exceeds f* − 1 − bound cannot be in a solution better than f* and is removed;
then the integer program with f ≤ f* − 1 is solved, and subtours of its solutions are cut off, until it is
infeasible (a proof that f* is optimal) or yields a better cycle.</p>
<table class="results times compact">
<caption>Table 10. Exact check: lower bound of the linear relaxation, the tested value f*, edges left after the
reduced-cost fixing, constraints added to the model (subtour constraints and x<sub>e</sub> ≤ y<sub>v</sub>), result</caption>
<thead><tr><th>Instance</th><th class="num">bound</th><th class="num">f*</th><th class="num">edges left</th>
<th class="num">constraints</th><th>result</th></tr></thead>
<tbody>{"".join(exact_rows)}</tbody></table>""")


def best_solution_page(report: Report, data: Data) -> list[str]:
    """The program's plots of the best solution of every instance, the node lists and a check with the solution
    checker's data and formulas. Returns a description of every problem found (expected: none)."""
    problems, cards = [], []
    for inst in INSTANCES:
        route = read_route_file(EVALUATION / "results" / f"{inst}_{OWN}.csv")
        reported = round(data.value(inst, OWN, "min"))
        checked = checker_objective(data.checker[inst], route)
        if checked == reported:
            status = f"f = {num(reported)} · checker: {num(checked)} ✓"
        else:
            found = "not a valid solution" if checked is None else f"checker {checked} ≠ {reported}"
            status = f'<span class="bad">{found}</span>'
            problems.append(f"{inst}: {found}")
        long_route = read_route_file(EVALUATION / "results" / f"{inst}_{LONG}.csv")
        same = edge_set(long_route) == edge_set(route)
        note = ("the long runs found the same cycle" if same else
                f"the best of the long runs has f = {num(checker_objective(data.checker[inst], long_route) or 0)}")
        cards.append(f'<div class="card"><div class="cardhead"><b>{inst}</b> · best of {RUNS} runs; {note}</div>'
                     f'<div class="status">{status}</div>{embedded_plot(inst, OWN, NAME)}'
                     f'<div class="nodes">{" ".join(str(node) for node in route)}</div></div>')
    notes = []
    for inst in INSTANCES:
        route = read_route_file(EVALUATION / "results" / f"{inst}_{OWN}.csv")
        previous = round(data.previous_best[inst][1][0])
        if round(data.value(inst, OWN, "min")) >= previous:
            continue
        earlier = []  # (assignment, route) of the earlier best solutions
        for result in sorted(ROOT.parent.glob(f"lab-0*/evaluation/results/{inst}_*.csv")):
            if "worst" in result.stem or "trajectory" in result.stem:
                continue
            other = read_route_file(result)
            found = any(round(float(row["min"])) == previous  # the assignment's own methods found it
                        for stats in result.parents[1].glob(f"{inst}_*.csv")
                        for row in read_csv(stats) if "min" in row and row["min"])
            if found and checker_objective(data.checker[inst], other) == previous:
                earlier.append((int(result.parents[2].name[4:6]), other))
        if earlier:
            other = earlier[0][1]
            same = all(edge_set(r) == edge_set(other) for _, r in earlier)
            labs = sorted({lab for lab, _ in earlier})
            notes.append(f"The best earlier solution of {inst}, f = {num(previous)} (assignment"
                         f"{'s' if len(labs) > 1 else ''} {listing([str(lab) for lab in labs])}"
                         f"{', the same cycle' if same and len(earlier) > 1 else ''}), differs from the best solution of "
                         f"{NAME} in {len(set(route) - set(other))} selected nodes and "
                         f"{len(edge_set(route) - edge_set(other))} of the {SELECTED} edges: it is another local optimum, "
                         f"worse by only {previous - round(data.value(inst, OWN, 'min'))}, which no single move of the local "
                         f"search connects to the optimum.")
    note_text = f'<p class="after">{" ".join(notes)}</p>' if notes else ""
    report.page(f"<h2>6. Best solutions</h2><p>The best solution of {NAME} on each instance (the lowest objective in "
                f"{RUNS} runs), as plotted by the program, with its objective f, the objective computed by the solution "
                f"checker and the node list. Node indices start from 0; the cycle returns from the last listed node to the "
                f"first.</p>{plot_legend(data.nodes['TSPA'])}<div class=\"cards2\">{''.join(cards)}</div>{note_text}")
    return problems


PROSE = {MSLS: "MSLS", ILS: "ILS", LNS: "LNS with 3–5 subpaths", LNS_REGIONS: "LNS with regions",
         HEA1: "HEA with operator 1", HEA2M: "HEA with operator 2 and mutation", HEA3: "HEA with operator 3",
         HEA3_P40: "HEA with operator 3 and a population of 40"}


def conclusions_page(report: Report, data: Data, problems: list[str]) -> None:
    value = data.value
    best_avg = {i: data.previous_best[i][0][0] for i in INSTANCES}
    best_min = {i: data.previous_best[i][1][0] for i in INSTANCES}
    own_min = {i: round(value(i, OWN, "min")) for i in INSTANCES}
    optimum = {i: data.exact[i]["proved"] if data.exact[i] else None for i in INSTANCES}

    def relation(inst: str) -> str:
        if own_min[inst] < best_min[inst]:
            return f"better ({num(own_min[inst])} against {num(best_min[inst])})"
        if own_min[inst] == best_min[inst]:
            return f"equal ({num(own_min[inst])})"
        return f"worse ({num(own_min[inst])} against {num(best_min[inst])})"

    improved = [i for i in INSTANCES if value(i, OWN) < best_avg[i]]
    head = (f"<b>{NAME} improved the average on both instances</b>" if len(improved) == len(INSTANCES) else
            f"<b>{NAME} improved the average on {improved[0]} only</b>" if improved else
            f"<b>{NAME} did not improve the average</b>")
    notes = []
    for inst in INSTANCES:
        if optimum[inst] is None or own_min[inst] != optimum[inst]:
            continue
        if best_min[inst] == optimum[inst]:
            notes.append(f"on {inst} the best earlier solution was already optimal, so it can only be matched")
        else:
            notes.append(f"on {inst} {NAME} found the optimum, which no earlier method had found")
    optimal_note = ""
    if notes:
        optimal_note = (" Both best solutions are optimal (Section 5.5): " if len(notes) == len(INSTANCES) else
                        " Section 5.5 shows that ") + "; ".join(notes) + "."
    goal = (f"{head}: {both(lambda i: num(value(i, OWN), 2))} (TSPA / TSPB) against {both(lambda i: num(best_avg[i], 2))}, "
            f"the best average of all earlier experiments (HEA with operator 3 and a population of 40). Its best solutions "
            f"were {relation('TSPA')} on TSPA and {relation('TSPB')} on TSPB.{optimal_note}")

    hits = {i: data.hits(data.objectives(i, OWN), i) for i in INSTANCES}
    earlier = [method for _, method, *_ in PREVIOUS] + [HEA3_P40]
    beaten = {i: sum(value(i, OWN, "max") < value(i, m) for m in earlier) for i in INSTANCES}
    middle = {i: median(data.objectives(i, OWN)) for i in INSTANCES}
    near = all(middle[i] <= 1.0001 * data.best_known(i) for i in INSTANCES)
    optimal = all(optimum[i] == data.best_known(i) for i in INSTANCES)
    reliable = (f"<b>{'Most runs end at or next to the ' + ('optimum' if optimal else 'best known solution') if near else 'Spread of the runs'}."
                f"</b> The average is {both(lambda i: f'{100 * (value(i, OWN) / data.best_known(i) - 1):.3f}')}&nbsp;% "
                f"above f* (TSPA / TSPB), f* was reached in {both(lambda i: str(hits[i]))} of {RUNS} runs, and the median "
                f"run is {both(lambda i: num(middle[i]))}. The worst run, {both(lambda i: num(value(i, OWN, 'max')))}, was "
                f"still better than the average of {both(lambda i: str(beaten[i]))} of the {len(earlier)} earlier methods.")

    def productivity(inst: str, operator: str) -> float:
        return data.operator_share(inst, operator, "best") / data.operator_share(inst, operator, "offspring")

    calls = {i: 100 * data.partition(i, "improved") / data.partition(i, "calls") for i in INSTANCES}
    share = {i: 100 * data.partition(i, "improved") / data.own_iterations(i, "iterations_average") for i in INSTANCES}
    best_share = {i: 100 * data.partition(i, "improved_best") / data.own_iterations(i, "improvements_average")
                  for i in INSTANCES}
    most = all(best_share[i] / share[i] > productivity(i, op) for i in INSTANCES
               for op in ("common_random", "subpath_repair"))

    def avg(inst: str, method: str) -> float:
        return float(data.experiment_stats[inst][method]["avg"])

    def change(method: str, reference: str) -> list[float]:
        return [avg(i, method) - avg(i, reference) for i in INSTANCES]

    def changes(values: list[float]) -> str:
        return " / ".join(signed(v) for v in values)

    def evidence(method: str, reference: str, arrow: str) -> str:
        """'−2.3 / −32.0, C → D; p < 0.001 / 0.004': the changes of the average from the reference to the method and
        the p-values of the Mann-Whitney test (50 runs each), with a note where a change is not significant at the
        5 % level."""
        ps = [mann_whitney(data.experiment_objectives(i, method), data.experiment_objectives(i, reference))
              for i in INSTANCES]
        strong = [i for i, p in zip(INSTANCES, ps) if p < 0.05]
        note = ("" if len(strong) == len(INSTANCES) else
                f", significant only on {listing(strong)}" if strong else ", not significant")
        p_values = ("p&nbsp;&lt;&nbsp;0.001 for both" if all(p < 0.001 for p in ps) else
                    " / ".join("p&nbsp;&lt;&nbsp;0.001" if p < 0.001 else f"p&nbsp;=&nbsp;{p:.3f}" for p in ps))
        return f"{changes(change(method, reference))}, {arrow}; {p_values}{note}"

    px_change = change(OWN, "op1_subpath_p60")
    px = (f"<b>The partition crossover is {'the most effective operator' if most else 'effective'}.</b> It found an "
          f"offspring better than the first parent in {both(lambda i: f'{calls[i]:.0f}')}&nbsp;% of its calls; these "
          f"offspring were {both(lambda i: f'{share[i]:.0f}')}&nbsp;% of all offspring, but gave "
          f"{both(lambda i: f'{best_share[i]:.0f}')}&nbsp;% of the new best solutions. Added to operator 1 and "
          f"SubpathRepair, it {'lowered' if all(v < 0 for v in px_change) else 'changed'} the average "
          f"({evidence(OWN, 'op1_subpath_p60', 'C → D')}; Section 5.4).")

    sentences = []
    population_alone = change("hea_op3_p60", "hea_op3_p20")
    offspring = {m: both(lambda i: num(float(data.experiment_iterations[i][m]["iterations_average"])))
                 for m in ("hea_op3_p20", "hea_op3_p60")}
    larger = change(OWN, "own_p20")
    if all(v < 0 for v in larger):
        sentence = (f"With the partition crossover, {POPULATION} members were better than 20 "
                    f"({evidence(OWN, 'own_p20', 'E → D')}), as the larger population keeps parents that differ "
                    f"(Section 5.3)")
    else:
        sentence = (f"With the partition crossover, {POPULATION} members instead of 20 changed the average "
                    f"({evidence(OWN, 'own_p20', 'E → D')})")
    worse = all(v > 0 for v in population_alone)
    sentences.append(f"{sentence}; without it, a population of {POPULATION} "
                     f"{'made operator 3 of assignment 9 worse' if worse else 'changed the average of operator 3 of assignment 9'} "
                     f"({evidence('hea_op3_p60', 'hea_op3_p20', 'A → B')}) and produced fewer offspring in the same time "
                     f"({offspring['hea_op3_p60']} against {offspring['hea_op3_p20']}).")
    repair = change("op1_subpath_p60", "hea_op3_p60")
    if all(v < 0 for v in repair):
        sentences.append(f"SubpathRepair improved on operator 2 with mutation ({evidence('op1_subpath_p60', 'hea_op3_p60', 'B → C')}): "
                         f"the removed subpath is rebuilt by the regret heuristic instead of being perturbed at random.")
    without = change("own_no_op1", OWN)
    if all(v > 0 for v in without):
        sentences.append(f"Without operator 1, which completes the common part with random nodes and so brings new "
                         f"structure into the population, the average was worse ({evidence('own_no_op1', OWN, 'D → F')}).")
    together = (all(v < 0 for v in larger) and all(v > 0 for v in without) and all(v < 0 for v in px_change) and
                all(v < 0 for v in repair))
    population = (f"<b>{'Every part of the method lowers the average.' if together else 'The parts of the method.'}</b> "
                  + " ".join(sentences))

    exact = []
    for inst, log in data.exact.items():
        if log and log["proved"] is not None:
            exact.append(f"on {inst} no solution is better than {num(log['proved'])} (proved; bound of the relaxation "
                         f"{num(log['bound'], 1)})")
        elif log:
            exact.append(f"on {inst} the check did not finish; the relaxation bound is {num(log['bound'], 1)}, "
                         f"{100 * (data.best_known(inst) / log['bound'] - 1):.2f}&nbsp;% below f*")
    exact_text = f"<b>Optimality.</b> The exact check showed that {'; '.join(exact)}." if exact else ""
    checked = ("All best solutions shown in Section 6 were checked with the provided solution checker (its node data "
               "and formulas, applied to the node lists): every one is a valid solution and the checker objective equals "
               "the reported one." if not problems else
               "The solution checker reported problems: " + "; ".join(esc(p) for p in problems) + ".")
    items = [goal, reliable, px, population, exact_text, checked]
    report.page('<h2>7. Conclusions</h2><ul class="conclusions">' + "".join(f"<li>{item}</li>" for item in items if item) +
                f'</ul><h2>8. Source code</h2><p>The complete source code, the evaluation files and this report '
                f'generator are available at <a href="{REPOSITORY_URL}">{esc(REPOSITORY_URL)}</a>. Build with CMake '
                f'(Release), then run <code>lab10 --seed 20260404 --experiments</code> and '
                f'<code>python generate_report.py</code>. The exact check of an instance is '
                f'<code>python exact/exact_check.py INSTANCE.csv f*</code>, and its validation '
                f'<code>python exact/validate_exact.py DATA_DIR</code> (see the README).</p>')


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
p.after { margin-top: 4mm; }
ul, ol { margin: 0 0 2.5mm; padding-left: 5mm; }
li { margin-bottom: 1.2mm; }
ul.compact li { margin-bottom: 0.3mm; }
a { color: #256abf; text-decoration: none; }
code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 0.92em; white-space: nowrap; }
.nowrap { white-space: nowrap; }
.title { border-bottom: 1.2pt solid #2a78d6; padding-bottom: 4mm; margin-bottom: 5mm; }
.kicker { font-size: 9pt; font-weight: 650; color: #256abf; letter-spacing: 0.04em; text-transform: uppercase; }
.meta { color: #52514e; font-size: 9.4pt; }
.formula { text-align: center; font-size: 11pt; margin: 2.5mm 0; }
pre.code { font-family: "Cascadia Mono", Consolas, monospace; font-size: 7.6pt; line-height: 1.36; background: #f7f7f5;
           border: 0.5pt solid #e1e0d9; border-radius: 2mm; padding: 2.6mm 3.4mm; margin: 0 0 3mm; white-space: pre; }
pre.code.small { font-size: 7.0pt; }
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
.diagrams { display: grid; grid-template-columns: 1fr 1fr; gap: 2.2mm 5mm; margin-bottom: 4mm; }
svg.diagram { width: 100%; height: auto; display: block; border: 0.5pt solid #e1e0d9; border-radius: 1mm; }
svg.diagram text.label { font-family: "Segoe UI", system-ui, sans-serif; font-size: 7.5px; font-weight: 700; }
.cards2 { display: grid; grid-template-columns: repeat(2, 1fr); gap: 3mm 6mm; }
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
    method_pages(report, data)
    algorithm_pages(report, data)
    implementation_page(report, data)
    results_pages(report, data)
    operators_page(report, data)
    convergence_page(report, data)
    experiment_page(report, data)
    long_page(report, data)
    problems = best_solution_page(report, data)
    conclusions_page(report, data, problems)
    document = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Lab 10 — Own method: hybrid '
                f'evolutionary algorithm with partition crossover</title><style>{CSS}</style></head><body>'
                f'{"".join(report.pages)}{OVERFLOW_SCRIPT}</body></html>')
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
    # With a Windows compatibility layer set in the environment (__COMPAT_LAYER, inherited by some shells),
    # headless Edge exits without writing anything, so the browser does not inherit it.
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
