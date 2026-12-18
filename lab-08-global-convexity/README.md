# Lab 08 - Global Convexity Tests

This laboratory tests whether the search space is globally convex (has a "big valley" structure): whether better local optima have more in common with each other and with very good solutions. For each instance, 1000 local optima are generated from random solutions, and the similarity of every local optimum is plotted against its objective. Pearson's correlation coefficient is computed for every chart.

```text
for k = 1..1000:  L[k] = greedy local search(random solution)
b = the best local optimum,  V = a very good solution
for each similarity measure (common edges, common selected nodes):
    (a) average similarity of L[k] to all other local optima
    (b) similarity of L[k] to L[b]          (L[b] itself is left out)
    (c) similarity of L[k] to V
    chart of (f(L[k]), similarity) and its correlation coefficient
```

## Local optima

A random solution consists of 100 of the 200 nodes, drawn uniformly without repetition, in random order. The greedy local search uses the neighbourhood of Labs 03-07: 2-opt (4,850 moves) and the exchange of a selected node with a node that is not selected (10,000 moves). In every iteration the 14,850 moves are browsed in a new, uniformly random order, and the first improving move is applied. The search stops when no move improves the solution.

`src/greedy_search.{hpp,cpp}` keeps all moves in one array. A move is identified by two edge positions (2-opt), or by a position in the cycle and an index in the list of nodes that are not selected (exchange). These identifiers stay valid after any move is applied, so the array is never rebuilt. Each iteration draws the next move uniformly from the moves not yet browsed, which is a lazy Fisher-Yates shuffle. A 2-opt move reverses the shorter of the two paths.

## Similarity

* **Common edges** - the number of edges (unordered pairs of nodes) found in both cycles.
* **Common selected nodes** - the number of nodes selected in both solutions.

Both measures lie between 0 and 100. Three versions are computed for every local optimum:

* **(a)** the average similarity to the other 999 local optima;
* **(b)** the similarity to the best of the 1000 local optima. The best local optimum itself is left out, so this chart has 999 points;
* **(c)** the similarity to a very good solution: the best solution of ILS from Lab 06 (f = 71,484 / 48,150 on TSPA / TSPB). It is better than every LNS solution of Lab 07, and it is a local optimum of the same neighbourhood.

`src/similarity.{hpp,cpp}` stores every solution as a bit set of its selected nodes and the two neighbours of every node. Common nodes take a bitwise AND and a population count. Common edges look up the edges of one cycle among the neighbours in the other. All 499,500 pairs of local optima of an instance are compared in about 0.14 s.

## Results

Objective of the 1000 local optima. The steepest local search of Lab 06 uses the same neighbourhood:

| Method                          | TSPA                          | TSPB                          |
| ------------------------------- | ----------------------------- | ----------------------------- |
| Greedy local search (this lab)  | 76,265.56 (73,418 - 80,235)   | 52,929.06 (50,527 - 56,295)   |
| Steepest local search (Lab 06)  | 76,192.72 (73,079 - 81,542)   | 52,588.74 (49,495 - 57,507)   |

One greedy local search, including the random starting solution, takes 1.225 / 1.320 ms on average (TSPA / TSPB) and applies about 416 / 420 moves. All 1000 local optima are different on both instances.

Correlation coefficient r between the objective and the similarity, with the average similarity in parentheses:

| Similarity to                  | TSPA, edges      | TSPA, nodes      | TSPB, edges      | TSPB, nodes      |
| ------------------------------ | ---------------- | ---------------- | ---------------- | ---------------- |
| (a) the other local optima     | -0.666 (42.67)   | -0.449 (86.48)   | -0.658 (41.39)   | -0.497 (81.90)   |
| (b) the best local optimum     | -0.390 (46.88)   | -0.356 (87.34)   | -0.350 (46.14)   | -0.429 (83.59)   |
| (c) the very good solution     | -0.598 (50.17)   | -0.678 (87.39)   | -0.586 (46.36)   | -0.633 (81.48)   |

* **All 12 coefficients are negative**, from -0.350 to -0.678, which are moderate to fairly strong correlations. The better a local optimum, the more edges and selected nodes it tends to share with the other local optima, with the best of them and with the very good solution, so both instances show global convexity.
* **Local optima mostly agree on which nodes to select.** Two local optima share on average 86.5 / 81.9 of their 100 selected nodes, but only 42.7 / 41.4 of their edges.
* **The best local optimum is the weakest reference.** Its correlations are the weakest in all four cases (instance and measure).
* **Neither measure is stronger in every version.** Common edges correlate more strongly in the average similarity. Common nodes correlate more strongly in the similarity to the very good solution.

The best local optimum (f = 73,418 / 50,527) shares 54 / 59 edges and 90 / 89 selected nodes with the very good solution.

## Evaluation

Every local optimum starts from its own random solution. Generator stream 8 is used, so these starting solutions differ from the ones of Labs 06 and 07. The evaluation stores:

* `{TSPA,TSPB}_local_optima.csv` - `run,objective,time_ms,moves,browsed,average_edges,average_nodes,best_edges,best_nodes,very_good_edges,very_good_nodes,nodes`. Each row is one local optimum: its objective, the running time, the numbers of applied and browsed moves, its six similarities and its node list. The `best_` columns are empty for the best local optimum itself;
* `{TSPA,TSPB}_correlations.csv` - `similarity_to,measure,points,pearson,average,minimum,maximum`: the six correlation coefficients of the instance with the average, minimum and maximum similarity. `similarity_to` is `average`, `best_local_optimum` or `very_good`;
* `{TSPA,TSPB}_stats.csv` - `method_name,min,max,avg,sd` of the objective of the local optima;
* `{TSPA,TSPB}_times.csv` - `method_name,average_ms,minimum_ms,maximum_ms` of one run: the random solution and the greedy local search;
* `{TSPA,TSPB}_summary.csv` - `item,value`: the number of local optima and of distinct ones, the size of the neighbourhood, the applied and browsed moves, the best local optimum, the very good solution and its source file, their common edges and nodes, and the time of the similarity computation;
* `results/` - closed routes of the best and the worst local optimum (`greedy_ls`, `greedy_ls_worst`) and of the very good solution (`very_good`);
* `plots/` - SVG visualisations of the same routes. The report uses the plots of the best local optimum and of the very good solution.

Every local optimum is checked: it must be a valid cycle of 100 distinct nodes, its objective is recomputed from scratch, and the plain steepest local search must not find an improving move from it. The very good solution must be a valid solution as well. Whether it is a local optimum is written to the summary; it is one on both instances.

## Build and run

From this directory:

```text
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
build/lab08.exe --seed 20260404
```

`CMakeLists.txt` defaults to `Release` (`-O3`). For GCC/Clang, `LAB08_ARCH` sets the instruction-set level (default `x86-64-v2`, as in Labs 06 and 07); `-DLAB08_ARCH=` keeps the compiler default.

The executable accepts these options:

* `TSPA` or `TSPB` - run one instance;
* `--data-dir DIR` - override the data location;
* `--seed N` - the seed of the random generators;
* `--local-optima N` - the number of local optima per instance (default 1000, at least 3);
* `--very-good-dir DIR` - read the very good solutions `{TSPA,TSPB}_ils.csv` from another directory.

By default the very good solutions are read from `lab-06-msls-and-ils/evaluation/results`, so Lab 06 must be evaluated first. The report needs this default.

The experiment takes a few seconds. For a given seed, the local optima are the same in every execution with the same compiler and standard library; only the running times differ.

Evaluation artifacts are written to:

```text
lab-08-global-convexity/evaluation/
```

The report is generated from the evaluation files with:

```text
python generate_report.py
```

The generator also reads the results of earlier methods from the `evaluation/` directories of Labs 06 and 07. It recomputes every correlation coefficient from the similarities in `{TSPA,TSPB}_local_optima.csv`. It checks the best local optima and the very good solutions with the data and formulas of `problem-description/data/Solution checker.xlsx`.

It builds the report as HTML (`.report-build/report.html`) and prints it to `report.pdf` with a headless Chromium-based browser: Microsoft Edge or Google Chrome, or the one named by the `REPORT_BROWSER` environment variable. `--html-only` skips the PDF. The plots of the best solutions are taken from `evaluation/plots`. The generated report is available at:

```text
lab-08-global-convexity/report.pdf
```
