"""Validates exact_check.py against independent optima on small random sub-instances of TSPA and TSPB.

usage: python -I validate_exact.py DATA_DIR

The sub-instances are written to a temporary directory: per instance 8 each with 10, 12 and 14 nodes and
3 each with 18 and 22 nodes.

The optimum OPT of a sub-instance with up to 14 nodes is found by enumerating all node subsets of size
m = ceil(n/2) (Held-Karp on each); that of a larger one by an independent model (directed arcs, a root,
Miller-Tucker-Zemlin order) solved with HiGHS, and the sub-instance is skipped if that model does not
finish within 10 minutes. exact_check.py must then prove UPPER = OPT ("PROVED") and, with UPPER = OPT + 1,
find a solution of objective OPT ("FOUND"); both with the LP phase limited to 1 and 3 rounds (weak bounds,
so the reduced-cost fixing and the MILP phase do the work) and with the full LP phase.
"""
import itertools
import math
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line:
            rows.append(tuple(int(v) for v in line.split(";")))
    return rows


def distance(a, b):
    return int(math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) + 0.5)


def held_karp(subset, d):
    first, rest = subset[0], subset[1:]
    k = len(rest)
    best = {}
    for j in range(k):
        best[(1 << j, j)] = d[first][rest[j]]
    for mask in range(1, 1 << k):
        for j in range(k):
            if not mask & (1 << j) or (mask, j) not in best:
                continue
            value = best[(mask, j)]
            for t in range(k):
                if mask & (1 << t):
                    continue
                key = (mask | (1 << t), t)
                candidate = value + d[rest[j]][rest[t]]
                if candidate < best.get(key, math.inf):
                    best[key] = candidate
    full = (1 << k) - 1
    return min(best[(full, j)] + d[rest[j]][first] for j in range(k))


def brute_force(nodes):
    n = len(nodes)
    m = (n + 1) // 2
    d = [[distance(nodes[i], nodes[j]) for j in range(n)] for i in range(n)]
    return min(held_karp(subset, d) + sum(nodes[i][2] for i in subset)
               for subset in itertools.combinations(range(n), m))


def mtz_optimum(nodes, time_limit=600):
    """Independent model: directed arcs, a root among the selected nodes, Miller-Tucker-Zemlin order."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import lil_matrix
    n = len(nodes)
    m = (n + 1) // 2
    arcs = [(i, j) for i in range(n) for j in range(n) if i != j]
    A = len(arcs)
    X, Y, R, U = 0, A, A + n, A + 2 * n  # offsets of x, y, r, u
    size = A + 3 * n
    c = np.zeros(size)
    for k, (i, j) in enumerate(arcs):
        c[X + k] = distance(nodes[i], nodes[j])
    for i in range(n):
        c[Y + i] = nodes[i][2]
    rows = 2 * n + 2 + n + A
    M = lil_matrix((rows, size))
    lo = np.zeros(rows)
    hi = np.zeros(rows)
    r = 0
    for i in range(n):  # out-degree and in-degree equal y_i
        for k, (a, b) in enumerate(arcs):
            if a == i:
                M[r, X + k] = 1
            if b == i:
                M[r + 1, X + k] = 1
        M[r, Y + i] = -1
        M[r + 1, Y + i] = -1
        r += 2
    for i in range(n):
        M[r, Y + i] = 1
    lo[r] = hi[r] = m
    r += 1
    for i in range(n):
        M[r, R + i] = 1
    lo[r] = hi[r] = 1
    r += 1
    for i in range(n):  # r_i <= y_i
        M[r, R + i] = 1
        M[r, Y + i] = -1
        lo[r], hi[r] = -np.inf, 0
        r += 1
    for k, (i, j) in enumerate(arcs):  # u_j - u_i - m x_ij + m r_j >= 1 - m
        M[r, U + j] += 1
        M[r, U + i] -= 1
        M[r, X + k] -= m
        M[r, R + j] += m
        lo[r], hi[r] = 1 - m, np.inf
        r += 1
    integrality = np.ones(size)
    integrality[U:] = 0
    upper = np.ones(size)
    upper[U:] = m - 1
    res = milp(c, integrality=integrality, bounds=Bounds(np.zeros(size), upper),
               constraints=[LinearConstraint(M.tocsr(), lo, hi)], options={"time_limit": time_limit})
    if res.status != 0:
        return None
    return int(round(res.fun))


def run_check(path, upper, rounds):
    command = [sys.executable, "-I", str(HERE / "exact_check.py"), str(path), str(upper), "120"]
    if rounds is not None:
        command += ["--lp-rounds", str(rounds)]
    output = subprocess.run(command, capture_output=True, text=True, timeout=600).stdout
    if "PROVED" in output:
        return "PROVED", None
    found = re.search(r"FOUND a solution with objective (\d+)", output)
    if found:
        return "FOUND", int(found.group(1))
    return "OTHER", output[-400:]


def main():
    data = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as folder:
        validate(data, Path(folder))


def validate(data, OUT):
    rng = random.Random(11)
    failures = 0
    checks = 0
    for name in ("TSPA", "TSPB"):
        nodes = load(data / f"{name}.csv")
        for size, samples in ((10, 8), (12, 8), (14, 8), (18, 3), (22, 3)):
            for sample in range(samples):
                chosen = rng.sample(range(len(nodes)), size)
                sub = [nodes[i] for i in chosen]
                path = OUT / f"{name}_{size}_{sample}.csv"
                path.write_text("".join(f"{x};{y};{c}\n" for x, y, c in sub), encoding="utf-8")
                optimum = brute_force(sub) if size <= 14 else mtz_optimum(sub)
                if optimum is None:
                    print(f"{name} n={size} sample {sample}: MTZ did not finish", flush=True)
                    continue
                results = []
                for rounds in (1, 3, None):
                    proved = run_check(path, optimum, rounds)
                    found = run_check(path, optimum + 1, rounds)
                    ok = proved[0] == "PROVED" and found == ("FOUND", optimum)
                    checks += 1
                    failures += 0 if ok else 1
                    results.append(f"rounds {rounds}: {proved[0]}/{found[0]} {found[1]}" + ("" if ok else " FAIL"))
                print(f"{name} n={size} sample {sample}: optimum {optimum}; " + "; ".join(results), flush=True)
    print(f"{checks} checks, {failures} failures")


if __name__ == "__main__":
    main()
