"""Optimality check by integer programming (SciPy / HiGHS), with subtour cuts added iteratively.

usage: python -I exact_check.py INSTANCE_CSV UPPER_BOUND [TIME_LIMIT_S]

Proves that no solution with objective below UPPER_BOUND exists (then UPPER_BOUND is optimal if a
solution with that objective is known), or finds such a solution.

Model: y_i = node i selected, x_e = edge e in the cycle.
    min  sum d_e x_e + sum c_i y_i
    sum y_i = m;   sum_{e at i} x_e = 2 y_i;   x_e <= y_i (added when violated);
    x(delta(S)) >= 2 y_k for k in S, for node sets S with |S| < m (generalised subtour cuts).
The LP relaxation is strengthened by separating the cuts (connected components and Gomory-Hu min cuts of
the support graph). From the duals of the last LP, a weak-duality bound and reduced costs are computed
(valid whatever the accuracy of the LP solution); edges whose reduced cost exceeds UPPER_BOUND - 1 - bound
are removed; then the MILP with objective <= UPPER_BOUND - 1 is solved repeatedly, adding the cuts
violated by its subtours, until it is infeasible (proof) or has a single cycle (a better solution).

options: --route FILE (check a known solution against the model), --lp-rounds K (limit the LP phase).
"""
import math
import sys
import time

import networkx as nx
import numpy as np
from scipy.optimize import LinearConstraint, linprog, milp, Bounds
from scipy.sparse import coo_matrix, csr_matrix, vstack


def load(path):
    nodes = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line:
            x, y, c = (int(v) for v in line.split(";"))
            nodes.append((x, y, c))
    return nodes


MARGIN = 0.01  # tolerance for the LP bound and the reduced costs (objective values are integers)


def read_route(path):
    """A route file: node indices separated by white space or commas, optionally closed; the first
    line may be a header or a 'run ... route' prefix (everything up to 'route' is skipped)."""
    text = open(path, encoding="utf-8").read()
    if "route" in text:
        text = text.split("route", 1)[1]
    route = [int(token) for token in text.replace(",", " ").split() if token.lstrip("-").isdigit()]
    if len(route) > 1 and route[0] == route[-1]:
        route.pop()
    return route


def main():
    args = sys.argv[1:]
    route_path, lp_rounds = None, 200
    if "--route" in args:
        index = args.index("--route"); route_path = args[index + 1]; del args[index:index + 2]
    if "--lp-rounds" in args:
        index = args.index("--lp-rounds"); lp_rounds = int(args[index + 1]); del args[index:index + 2]
    path, upper = args[0], int(args[1])
    time_limit = float(args[2]) if len(args) > 2 else 3600.0
    start_time = time.time()
    nodes = load(path)
    n = len(nodes)
    m = (n + 1) // 2
    edges = [(i, j) for i in range(n) for j in range(i + 1, n)]
    dist = np.array([int(math.sqrt((nodes[i][0] - nodes[j][0]) ** 2 + (nodes[i][1] - nodes[j][1]) ** 2) + 0.5)
                     for i, j in edges], dtype=float)
    costs = np.array([c for _, _, c in nodes], dtype=float)
    E = len(edges)
    ends = np.array(edges)

    def log(*args):
        print(f"[{time.time() - start_time:7.1f}s]", *args, flush=True)

    # Variables: x_0..x_{E-1}, y_0..y_{n-1}.
    def degree_rows(edge_ids):
        rows, cols, vals = [], [], []
        for col, e in enumerate(edge_ids):
            i, j = edges[e]
            rows += [i, j]; cols += [col, col]; vals += [1.0, 1.0]
        k = len(edge_ids)
        for i in range(n):
            rows.append(i); cols.append(k + i); vals.append(-2.0)
        a = coo_matrix((vals, (rows, cols)), shape=(n, k + n)).tocsr()
        card = csr_matrix((np.ones(n), (np.zeros(n, dtype=int), k + np.arange(n))), shape=(1, k + n))
        return a, card

    cuts = []  # (kind, data): ("sec", (frozenset S, k)) or ("xy", (e, i))

    def cut_rows(edge_ids):
        position = {e: col for col, e in enumerate(edge_ids)}
        k = len(edge_ids)
        rows, cols, vals, lows = [], [], [], []
        for r, (kind, data) in enumerate(cuts):
            if kind == "sec":
                S, node = data
                for e in edge_ids:
                    i, j = edges[e]
                    if (i in S) != (j in S):
                        rows.append(r); cols.append(position[e]); vals.append(1.0)
                rows.append(r); cols.append(k + node); vals.append(-2.0)
                lows.append(0.0)
            else:
                e, i = data
                if e in position:
                    rows.append(r); cols.append(position[e]); vals.append(-1.0)
                rows.append(r); cols.append(k + i); vals.append(1.0)
                lows.append(0.0)
        return coo_matrix((vals, (rows, cols)), shape=(len(cuts), k + n)).tocsr(), np.array(lows)

    def components_of(x, edge_ids, threshold=1e-6):
        g = nx.Graph()
        g.add_nodes_from(range(n))
        for value, e in zip(x, edge_ids):
            if value > threshold:
                g.add_edge(*edges[e], weight=value)
        return g

    def separate(x, y, edge_ids):
        added = 0
        g = components_of(x, edge_ids)
        # x_e <= y_i
        for value, e in zip(x, edge_ids):
            if value > 1e-6:
                for i in edges[e]:
                    if value > y[i] + 1e-6:
                        cuts.append(("xy", (e, i))); added += 1
        # connected components of the support
        for comp in nx.connected_components(g):
            S = frozenset(comp)
            if 1 <= len(S) < m:
                best = max(S, key=lambda i: y[i])
                if y[best] > 1e-6:
                    for i in S:
                        if y[i] > 0.5 or i == best:
                            cuts.append(("sec", (S, i))); added += 1
        if added:
            return added
        # Gomory-Hu min cuts of the (connected) support graph
        h = nx.Graph()
        h.add_nodes_from([i for i in range(n) if y[i] > 1e-6])
        for value, e in zip(x, edge_ids):
            if value > 1e-6:
                h.add_edge(*edges[e], capacity=value)
        if h.number_of_edges() == 0 or not nx.is_connected(h):
            return 0
        tree = nx.gomory_hu_tree(h)
        for u, v, w in list(tree.edges(data="weight")):
            tree.remove_edge(u, v)
            side = nx.node_connected_component(tree, u)
            tree.add_edge(u, v, weight=w)
            for S in (frozenset(side), frozenset(set(h.nodes) - side)):
                if len(S) < m:
                    best = max(S, key=lambda i: y[i])
                    if w < 2 * y[best] - 1e-6:
                        cuts.append(("sec", (S, best))); added += 1
        return added

    # LP phase
    edge_ids = list(range(E))
    objective = np.concatenate([dist, costs])
    lp_bound = None
    for round_ in range(max(lp_rounds, 1)):
        a, card = degree_rows(edge_ids)
        c_rows, c_low = cut_rows(edge_ids)
        A_eq = vstack([a, card]).tocsr()
        b_eq = np.concatenate([np.zeros(n), [m]])
        A_ub = -c_rows if len(cuts) else None
        b_ub = -c_low if len(cuts) else None
        res = linprog(objective, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=(0, 1), method="highs")
        if res.status != 0:
            log("LP failed", res.message); return
        lp_bound = res.fun
        x, y = res.x[:len(edge_ids)], res.x[len(edge_ids):]
        if round_ + 1 >= lp_rounds:  # the last LP: keep its duals for the reduced costs
            log(f"LP round {round_}: bound {lp_bound:.2f}, cuts {len(cuts)} (last round)")
            break
        added = separate(x, y, edge_ids)
        log(f"LP round {round_}: bound {lp_bound:.2f}, cuts {len(cuts)}, added {added}")
        if added == 0:
            break
    # A bound that does not depend on the accuracy of the LP solution (weak duality). With multipliers lam
    # of the equations and mu >= 0 of the cuts (c_rows x >= c_low), every x with 0 <= x <= 1 satisfying the
    # constraints has  c x >= lam b_eq + mu c_low + sum_j min(0, r_j),  r = c - A_eq^T lam - c_rows^T mu,
    # and a solution with x_j = 1 for an r_j > 0 costs at least that bound + r_j. The multipliers are the
    # duals of the last LP (mu clipped at 0); any multipliers give a valid bound, good ones a tight one.
    a, card = degree_rows(edge_ids)
    c_rows, c_low = cut_rows(edge_ids)
    A_eq = vstack([a, card]).tocsr()
    b_eq = np.concatenate([np.zeros(n), [m]])
    lam = res.eqlin.marginals
    reduced = objective - A_eq.T @ lam
    dual_bound = float(lam @ b_eq)
    if len(cuts):
        mu = np.maximum(-res.ineqlin.marginals, 0.0)
        reduced = reduced - c_rows.T @ mu
        dual_bound += float(mu @ c_low)
    dual_bound += float(np.minimum(reduced, 0.0).sum())
    bound_marginals = res.lower.marginals + res.upper.marginals
    log(f"LP value {lp_bound:.4f}, dual bound {dual_bound:.4f}; max |r - bound marginals| "
        f"{np.max(np.abs(reduced - bound_marginals)):.2e}")
    lp_bound = dual_bound
    gap = upper - 1 - lp_bound
    log(f"bound {lp_bound:.2f}; gap to {upper - 1}: {gap:.2f}")

    if route_path is not None:
        route = read_route(route_path)
        index_of = {edge: e for e, edge in enumerate(edges)}
        route_edges = [index_of[(min(u, v), max(u, v))] for u, v in zip(route, route[1:] + route[:1])]
        value = int(dist[route_edges].sum() + costs[route].sum())
        on = set(route)
        vector = np.zeros(len(edge_ids) + n)
        vector[route_edges] = 1.0
        vector[len(edge_ids) + np.array(route)] = 1.0
        slack = c_rows @ vector - c_low if len(cuts) else np.zeros(1)
        degree = A_eq @ vector - np.concatenate([np.zeros(n), [m]])
        reduced_sum = reduced[route_edges].sum() + reduced[len(edge_ids) + np.array(route)].sum()
        log(f"known route: {len(route)} nodes ({len(on)} distinct), objective {value}; "
            f"max |degree residual| {np.max(np.abs(degree)):.1e}, smallest cut slack {np.min(slack):.3f} "
            f"over {len(cuts)} cuts; sum of its reduced costs {reduced_sum:.2f} "
            f"<= objective - bound {value - lp_bound:.2f}; "
            f"edges with reduced cost above the gap: {sum(1 for e in route_edges if reduced[e] > gap + MARGIN)}")

    # The objective is an integer, so a bound above upper - 1 proves the claim; the margin absorbs the
    # rounding errors of the sums (a tight bound ends a hair above the optimum).
    if lp_bound > upper - 1 + MARGIN:
        log(f"PROVED: no solution below {upper} (LP bound)"); return
    reduced = reduced[:len(edge_ids)]
    keep = [e for e, r in zip(edge_ids, reduced) if r <= gap + MARGIN]  # removing fewer is always valid
    log(f"reduced-cost fixing keeps {len(keep)} of {E} edges")
    edge_ids = keep
    objective = np.concatenate([dist[edge_ids], costs])

    # MILP phase
    for round_ in range(1000):
        remaining = time_limit - (time.time() - start_time)
        if remaining <= 0:
            log("time limit reached"); return
        a, card = degree_rows(edge_ids)
        c_rows, c_low = cut_rows(edge_ids)
        constraints = [LinearConstraint(vstack([a, card]).tocsr(), np.concatenate([np.zeros(n), [m]]),
                                        np.concatenate([np.zeros(n), [m]])),
                       LinearConstraint(csr_matrix(objective.reshape(1, -1)), -np.inf, upper - 1)]
        if len(cuts):
            constraints.append(LinearConstraint(c_rows, c_low, np.inf))
        res = milp(objective, integrality=np.ones(len(objective)), bounds=Bounds(0, 1), constraints=constraints,
                   options={"time_limit": remaining, "disp": False})
        if res.status == 2 or (res.x is None and "nfeasible" in str(res.message)):
            log(f"PROVED: no solution with objective below {upper} (MILP infeasible after {round_} rounds, {len(cuts)} cuts)")
            return
        if res.x is None:
            log("MILP stopped:", res.message); return
        x, y = res.x[:len(edge_ids)], res.x[len(edge_ids):]
        g = components_of(x, edge_ids, 0.5)
        comps = [c for c in nx.connected_components(g) if len(c) > 1]
        log(f"MILP round {round_}: objective {res.fun:.0f}, {len(comps)} cycles, sizes {sorted(len(c) for c in comps)[:10]}")
        if len(comps) == 1 and len(comps[0]) == m:
            log(f"FOUND a solution with objective {res.fun:.0f} < {upper}")
            return
        for comp in comps:
            S = frozenset(comp)
            if len(S) < m:
                for i in S:
                    cuts.append(("sec", (S, i)))


if __name__ == "__main__":
    main()
