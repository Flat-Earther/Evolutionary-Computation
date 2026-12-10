# Lab 07 - Large Neighborhood Search

This laboratory implements large neighborhood search (LNS): one solution is improved by repeatedly removing 30% of its nodes (destroy) and completing it again with a construction heuristic (repair). The result replaces the current solution if it is better.

```text
x = local search(random solution)
until the time limit:
    y = repair(destroy(x))
    y = local search(y)          (only in the versions with local search)
    if f(y) < f(x): x = y
```

The time limit is the average running time of MSLS in Lab 06 (147.2 ms on TSPA, 148.4 ms on TSPB; read from its evaluation files). The local search is the steepest local search with the list of improving moves (LM) of Lab 05, as in Lab 06 (`src/lm_search.{hpp,cpp}`, unchanged).

## Destroy operators

Every operator removes 30 of the 100 selected nodes. The kept nodes stay in their order and the neighbours of removed nodes are joined.

1. **Random nodes** - 30 different nodes drawn uniformly.
2. **One subpath** - 30 consecutive nodes from a random position.
3. **3-5 subpaths** - the number of subpaths is drawn uniformly from 3, 4 and 5; the removed nodes are divided into that many subpaths and the kept nodes into that many gaps between them, all of random lengths of at least 1.
4. **Regions around bad nodes** (the optional heuristic part) - 3, 4 or 5 regions. The centre of a region is drawn with probability proportional to its contribution to the objective, `d(previous, v) + d(v, following) - d(previous, following) + cost(v)`, which is high for costly nodes and nodes joined by long edges; it is removed together with the nearest nodes still in the cycle.

Each operator is used with and without local search after the repair: the six versions of the assignment and two versions with the optional operator.

## Repair operator

The repair is the greedy weighted 2-regret heuristic of Labs 02 and 02.5, the best construction heuristic so far, in its path version. The destroy operator breaks the cycle of the kept nodes at a random place, and the heuristic completes the resulting path. In every step the two cheapest insertions of every node outside the path give `score = (second - best) - best`, and the node with the highest score is inserted at its cheapest place. Finally the ends of the path are joined.

The path version was chosen because it gave better results in LNS than the cycle version in all 16 comparisons (4 operators, with and without local search, 2 instances).

`src/regret_repair.{hpp,cpp}` computes exactly the same insertions as the direct evaluation of all nodes and places (verified on random instances), but about 50x faster (13 instead of 700 microseconds per repair): the cheapest insertions of every node are kept in a short sorted list, and inserting a node removes one place and adds two, so all lists are updated with the same few vectorised operations. A list is computed from scratch only when it becomes too short (about once per repair).

## Results

Average objective of 20 runs; MSLS and ILS from Lab 06:

| Method                                 | TSPA      | TSPB      | Iterations (TSPA / TSPB) |
| -------------------------------------- | --------- | --------- | ------------------------ |
| MSLS                                   | 73,584.35 | 50,086.90 |                          |
| ILS                                    | 71,594.50 | 48,250.10 | 3,681 / 3,644            |
| LNS + LS, random nodes                 | 71,989.80 | 48,644.75 | 4,774 / 4,603            |
| LNS + LS, one subpath                  | 71,629.55 | 48,409.45 | 4,766 / 4,315            |
| LNS + LS, 3-5 subpaths                 | 71,592.00 | 48,344.25 | 4,728 / 4,461            |
| LNS + LS, regions around bad nodes     | 71,587.35 | 48,463.55 | 4,625 / 4,411            |
| LNS, random nodes                      | 72,074.55 | 48,822.25 | 9,935 / 9,966            |
| LNS, one subpath                       | 72,042.70 | 49,176.60 | 10,174 / 10,201          |
| LNS, 3-5 subpaths                      | 71,618.50 | 48,540.00 | 9,799 / 9,796            |
| LNS, regions around bad nodes          | 71,660.05 | 48,552.75 | 9,416 / 9,449            |

Every version is better than MSLS. Among the required operators, 3-5 subpaths are the best in all four cases; with local search they are as good as ILS on TSPA (with a smaller spread) and 0.2% worse on TSPB. Local search after the repair helps every operator. LNS improves much faster than ILS at the beginning of a run, but ILS overtakes it later.

## Evaluation

Every version is run 20 times per instance. The versions take turns (run 0 of all versions, then run 1, ...), so changes of the processor clock affect all of them alike. All versions start from the same 20 random solutions, which are also the starting solutions of ILS in Lab 06. The evaluation stores:

* `{TSPA,TSPB}_stats.csv` - `method_name,min,max,avg,sd` of the objective;
* `{TSPA,TSPB}_times.csv` - `method_name,average_ms,minimum_ms,maximum_ms,time_limit_ms`;
* `{TSPA,TSPB}_iterations.csv` - `method_name,average,minimum,maximum,improvements_average,unchanged_average`: iterations of the main loop, accepted solutions and iterations in which the repair rebuilt the current solution;
* `{TSPA,TSPB}_runs.csv` - `method_name,run,objective,time_ms,iterations,improvements,unchanged` of every run;
* `{TSPA,TSPB}_trajectory.csv` - `method_name,run,event,ms,iterations,objective`: the first local optimum (`start`), every accepted solution (`improvement`) and the `end` of every run;
* `{TSPA,TSPB}_operators_example.csv` - `destroy,item,objective,nodes`: every destroy operator and the repair applied once to the same solution (drawn in the report);
* `{TSPA,TSPB}_experiments.csv` - written with `--experiments`: `method_name,repair,removed_percent,min,max,avg,sd,iterations_average` for the cycle version of the repair heuristic and for 10, 20, 40 and 50% removed nodes (the main series is included);
* `results/` - best and worst closed routes of every version;
* `plots/` - SVG visualisations of the best and worst routes (the best ones are used by the report).

The method names are `lns_{nodes,subpath,subpaths,regions}`, with the suffix `_ls` for the versions with local search.

Every reported solution is checked: it must be a valid cycle of 100 distinct nodes and its objective is recomputed from scratch; with local search, the plain steepest local search must not find an improving move from it.

## Build and run

From this directory:

```text
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
build/lab07.exe --seed 20260404 --experiments
```

The methods get a fixed time, so the build must be optimised; `CMakeLists.txt` defaults to `Release` (`-O3`). For GCC/Clang the instruction-set level is set by `LAB07_ARCH` (default `x86-64-v2`, the level used in Lab 06); `-DLAB07_ARCH=` keeps the compiler default. The executable accepts `TSPA` or `TSPB` to run one instance, `--data-dir DIR` to override the data location, `--seed N` for the random generators, `--time-limit MS` to replace the running time of MSLS from Lab 06, and `--experiments` for the additional experiments. The main experiment takes about 50 seconds, the additional ones about 4 more minutes. LNS stops after a time, so its results can differ slightly between executions. The time limit was measured on mains power, so run the experiment with the laptop plugged in and other programs closed.

Evaluation artifacts are written to:

```text
lab-07-large-neighborhood/evaluation/
```

The report is generated from the evaluation files with:

```text
python generate_report.py
```

It needs the files of the run with `--experiments`, and it reads the results of earlier methods from the `evaluation/` directories of Labs 02, 02.5, 03 and 06. It builds the report as HTML (`.report-build/report.html`) and prints it to `report.pdf` with a headless Chromium-based browser - Microsoft Edge or Google Chrome, or the one named by the `REPORT_BROWSER` environment variable; `--html-only` skips the PDF. The plots of the best solutions are taken from `evaluation/plots`. It also checks every reported best solution with the data and formulas of `problem-description/data/Solution checker.xlsx`. The generated report is available at:

```text
lab-07-large-neighborhood/report.pdf
```
