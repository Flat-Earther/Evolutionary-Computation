# Lab 09 - Hybrid Evolutionary Algorithm

This laboratory implements a hybrid evolutionary algorithm (HEA). It is a steady-state evolutionary algorithm with an elite population of 20 different local optima. In every iteration two members are recombined, local search improves the offspring, and the offspring replaces the worst member if it is better and not a copy of a member. HEA is compared with MSLS and ILS from Lab 06 and with LNS from Lab 07.

```text
P = 20 different local optima of random solutions
until the time limit:
    x, z = two different members of P, drawn uniformly
    y = recombine(x, z)
    y = local search(y)            (only in the versions with local search)
    if y is not a copy of a member of P and f(y) < f(worst member of P):
        y replaces the worst member
```

The time limit is the average running time of MSLS in Lab 06: 147.2 ms on TSPA and 148.4 ms on TSPB, read from its evaluation files. Building the initial population counts toward the limit and takes about 7 ms. The local search is the steepest local search with the list of improving moves (LM) from Lab 05, as in Labs 06 and 07 (`src/lm_search.{hpp,cpp}`, unchanged). The initial population always gets local search, including in the version without local search after the recombination.

## Population

A random solution consists of 100 of the 200 nodes, drawn uniformly without repetition, in random order. The initial population consists of local optima of such solutions. A local optimum that is a copy of a member is discarded, and the next random solution is tried.

Two solutions are copies if they have the same objective and the same cycle. Both cycles have 100 edges, so they are the same if every edge of one is an edge of the other. Every member stores the successor and the predecessor of every node, so the edges of an offspring can be looked up in O(m) time. This lookup runs only when the objectives are equal.

The parents are two different members drawn uniformly. The offspring replaces the worst member if its objective is lower and the population does not contain the same solution; otherwise it is discarded.

## Recombination operators

1. **Operator 1 - common parts and random nodes.** The offspring gets every node and every edge that both parents have. The common edges form paths, and a common node without a common edge is a path of one node. Random nodes complete the offspring to 100 nodes, which is 50% of the nodes. They are drawn uniformly from all other nodes, and each one is a path of one node. The paths are joined in a random order, each in a random direction.
2. **Operator 2 - remove and repair.** The offspring is the first parent x without the nodes that the second parent z does not select. The kept nodes keep their order and direction, and the neighbours of removed nodes are joined. The LNS repair from Lab 07 completes the offspring to 100 nodes: the cycle is broken at a random place, and the greedy weighted 2-regret heuristic completes the path (`src/regret_repair.{hpp,cpp}`, unchanged). The parents are drawn in random order, so either of them is x with probability 1/2.
3. **Operator 3 - custom.** Operator 1 with probability 1/2. Otherwise operator 2 followed by the mutation below.

The **mutation** is the perturbation of ILS from Lab 06. It is a double bridge (`A B C D` becomes `A C B D`, with three distinct random cuts), followed by replacing 4 consecutive nodes with random nodes that are not selected.

The main experiment has five versions:

| Name             | Recombination                    | Local search after the recombination |
| ---------------- | -------------------------------- | ------------------------------------ |
| `hea_op1_ls`     | operator 1                       | yes                                  |
| `hea_op2_ls`     | operator 2                       | yes                                  |
| `hea_op2`        | operator 2                       | no                                   |
| `hea_op2_mut_ls` | operator 2, then the mutation    | yes                                  |
| `hea_op3_ls`     | operator 3                       | yes                                  |

## Premature convergence

Operator 2 converges prematurely. Its offspring is the first parent with a few nodes replaced, so the local search often leads it back to a member: 66 / 65% of its offspring were copies (TSPA / TSPB). After a tenth of the time, two members of its population shared on average 82.4 / 87.3 of their 100 edges. With operator 1 they shared 57.7 / 56.2, and in the initial population 42.3 / 41.2. Half of the runs found their last new best solution before 61.5 / 18.1 ms.

Four mechanisms against premature convergence were tested, each with operator 2 and local search:

* **Mutation** (used in the main experiment): every offspring gets the perturbation of ILS before the local search. Only 16 / 8% of the offspring were copies, and the median time of the last new best solution rose to 119.3 / 102.4 ms.
* **Restarts**: when no new best solution has been found for 20 ms, all members except the best are replaced by new local optima of random solutions.
* **Similarity threshold**: an offspring with 95 or more common edges with a member is rejected like a copy.
* **Crowding**: the offspring replaces the member it shares the most edges with, instead of the worst member, if it is better than that member. If several members share the most edges, it is compared with the worst of them.

## Results

The table shows the average objective of 20 runs, with the minimum and maximum. MSLS and ILS are from Lab 06, and the two LNS versions are the best ones from Lab 07 (one on each instance). The steps column gives the average number of iterations (ILS, LNS) or offspring (HEA) in a run, and copies is the percentage of offspring rejected as copies of members:

| Method                          | TSPA                            | TSPB                            | Steps (TSPA / TSPB) | Copies     |
| ------------------------------- | ------------------------------- | ------------------------------- | ------------------- | ---------- |
| MSLS (Lab 06)                   | 73,584.35 (73,079 - 73,986)     | 50,086.90 (49,495 - 50,557)     |                     |            |
| ILS (Lab 06)                    | 71,594.50 (71,484 - 71,960)     | 48,250.10 (48,150 - 48,564)     | 3,681 / 3,644       |            |
| LNS + LS, 3-5 subpaths (Lab 07) | 71,592.00 (71,535 - 71,647)     | 48,344.25 (48,194 - 48,762)     | 4,728 / 4,461       |            |
| LNS + LS, regions (Lab 07)      | 71,587.35 (71,582 - 71,670)     | 48,463.55 (48,204 - 49,042)     | 4,625 / 4,411       |            |
| HEA, operator 1 + LS            | 71,548.00 (71,484 - 71,870)     | 48,427.65 (48,196 - 48,557)     | 4,298 / 4,026       | 46 / 45%   |
| HEA, operator 2 + LS            | 72,246.65 (71,793 - 72,657)     | 48,925.60 (48,462 - 49,479)     | 6,010 / 5,736       | 66 / 65%   |
| HEA, operator 2, no LS          | 72,591.25 (72,069 - 73,111)     | 49,204.70 (48,686 - 49,850)     | 17,236 / 16,522     | 63 / 49%   |
| HEA, operator 2 + mutation + LS | 71,602.90 (71,518 - 71,829)     | 48,215.90 (48,177 - 48,310)     | 2,880 / 2,876       | 16 / 8%    |
| HEA, operator 3 + LS            | **71,535.60** (71,484 - 71,693) | **48,200.85** (48,150 - 48,397) | 3,464 / 3,399       | 26 / 25%   |

* **Operator 3 has the lowest averages of all methods of Labs 01-09.** It reached the best known objectives, 71,484 / 48,150, in 5 / 5 of its 20 runs. ILS reached them in 1 / 1.
* **Every version is better than MSLS** in the same time.
* **Operator 1 is the better of the two required operators.** With local search it beats ILS on TSPA but not on TSPB. Its offspring are far from local optima, so one offspring takes 33 / 35 microseconds, against 23 / 25 with operator 2, but its population stays diverse longer.
* **The mutation keeps operator 2 from stagnating.** With it, operator 2 averages 71,602.90 / 48,215.90: about as good as ILS on TSPA and better than ILS on TSPB. The other mechanisms helped less (table below).
* **Local search after the recombination pays off.** Without it, operator 2 generates 2.9x as many offspring, but its averages are worse.
* **A population of 40 gave the lowest average in 7 of the 10 cases** (table below), and 10 members were worse than 20 in all 10 cases. Operator 2 with mutation hardly depends on the size.

Operator 2 with local search and the four mechanisms, with the percentage of rejected offspring. With the similarity threshold, rejected offspring include those that were too similar to a member:

| Mechanism                                | TSPA                          | TSPB                          | Rejected   |
| ---------------------------------------- | ----------------------------- | ----------------------------- | ---------- |
| None                                     | 72,246.65 (71,793 - 72,657)   | 48,925.60 (48,462 - 49,479)   | 66 / 65%   |
| Mutation                                 | 71,602.90 (71,518 - 71,829)   | 48,215.90 (48,177 - 48,310)   | 16 / 8%    |
| Restarts after 20 ms without a new best  | 72,003.70 (71,646 - 72,319)   | 48,571.55 (48,310 - 48,837)   | 75 / 60%   |
| Similarity threshold (95 common edges)   | 72,328.20 (71,927 - 72,607)   | 48,846.20 (48,325 - 49,468)   | 97 / 89%   |
| Crowding                                 | 72,179.40 (71,941 - 72,520)   | 48,592.80 (48,287 - 48,965)   | 21 / 14%   |

With restarts, a run replaced its population 3.2 / 3.9 times on average.

Average objective for populations of 10, 20 (the main experiment) and 40 members, with the lowest average of each version and instance in bold:

| Version                     | TSPA, 10 | TSPA, 20     | TSPA, 40     | TSPB, 10 | TSPB, 20     | TSPB, 40     |
| --------------------------- | -------- | ------------ | ------------ | -------- | ------------ | ------------ |
| operator 1 + LS             | 71,742.3 | 71,548.0     | **71,507.1** | 48,542.2 | **48,427.7** | 48,457.2     |
| operator 2 + LS             | 72,525.9 | 72,246.6     | **72,162.3** | 49,132.2 | 48,925.6     | **48,641.1** |
| operator 2, no LS           | 72,847.3 | 72,591.2     | **72,478.0** | 49,495.0 | 49,204.7     | **49,032.9** |
| operator 2 + mutation + LS  | 71,605.8 | **71,602.9** | 71,622.4     | 48,230.8 | **48,215.9** | 48,226.0     |
| operator 3 + LS             | 71,576.8 | 71,535.6     | **71,504.3** | 48,214.4 | 48,200.8     | **48,180.9** |

On TSPA, the best solutions of operators 1 and 3 both have f = 71,484. Operator 1's is the best solution of ILS; operator 3's is a different cycle with the same objective. On TSPB, the best solution of operator 3 (f = 48,150) is the best solution of ILS.

## Evaluation

Every version is run 20 times per instance. The versions take turns (run 0 of all versions, then run 1, ...), so changes of the processor clock affect all of them alike. Within a run, all versions of the main experiment start from the same initial population. Generator stream 9 is used, so the populations differ from the starting solutions of Labs 06-08. The evaluation stores:

* `{TSPA,TSPB}_stats.csv` - `method_name,min,max,avg,sd` of the objective;
* `{TSPA,TSPB}_times.csv` - `method_name,average_ms,minimum_ms,maximum_ms,time_limit_ms,population_ms_average`: the running time and the time spent on the initial population;
* `{TSPA,TSPB}_iterations.csv` - `method_name,average,minimum,maximum,accepted_average,copies_average,improvements_average,initial_copies_average,operator1_average,operator1_accepted_average,operator1_best_average`, one row per version:
  * the number of offspring generated in a run (average, minimum, maximum);
  * offspring that replaced a member, offspring rejected as copies, and new best solutions;
  * local optima rejected as copies while the initial population was built;
  * for operator 3: offspring of operator 1, how many of them were accepted, and how many were a new best;
* `{TSPA,TSPB}_runs.csv` - `method_name,run,objective,time_ms,population_ms,iterations,accepted,copies,improvements,initial_copies,operator1,operator1_accepted,operator1_best` of every run;
* `{TSPA,TSPB}_trajectory.csv` - `method_name,run,event,ms,iterations,objective`: the best member of the initial population (`start`), every new best solution (`improvement`) and the `end` of every run; `iterations` counts the offspring generated so far;
* `{TSPA,TSPB}_population.csv` - `method_name,run,ms,iterations,best,average,worst,common_edges,common_nodes`, 11 rows per run:
  * one row when the initial population is complete, one at every tenth of the time limit after that, and one at the end;
  * each row has the best, average and worst objective in the population, and the average numbers of common edges and common selected nodes over all pairs of members;
* `{TSPA,TSPB}_operators_example.csv` - `item,objective,nodes`: data for Figure 1 of the report. It contains two local optima of random solutions (`first_parent`, `second_parent`), the offspring of operators 1 and 2, and the offspring of operator 2 after the mutation, each before and after local search;
* `{TSPA,TSPB}_experiments.csv` - written with `--experiments`: `method_name,diversification,population,min,max,avg,sd,iterations_average,accepted_average,copies_average,restarts_average`. It covers the three other mechanisms with operator 2 and populations of 10 and 40 for every main version; the main series are included;
* `results/` - best and worst closed routes of every main version;
* `plots/` - SVG visualisations of the best and worst routes (the report uses the best ones).

The additional experiments are named `hea_op2_restart_ls`, `hea_op2_threshold_ls` and `hea_op2_crowding_ls`; the versions with other population sizes add the suffix `_p10` or `_p40` to the main names.

Every reported solution is checked. It must be a valid cycle of 100 distinct nodes, and its objective is recomputed from scratch. With local search, the plain steepest local search must not find an improving move from it. The solutions of the operator example are checked in the same way.

## Build and run

From this directory:

```text
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
build/lab09.exe --seed 20260404 --experiments
```

The methods get a fixed time, so the build must be optimised; `CMakeLists.txt` defaults to `Release` (`-O3`). For GCC/Clang, `LAB09_ARCH` sets the instruction-set level (default `x86-64-v2`, the level used in Labs 06 and 07); `-DLAB09_ARCH=` keeps the compiler default.

The executable accepts these options:

* `TSPA` or `TSPB` - run one instance;
* `--data-dir DIR` - override the data location;
* `--seed N` - the seed of the random generators;
* `--time-limit MS` - replace the running time of MSLS from Lab 06;
* `--experiments` - also run the additional experiments.

Without `--time-limit`, the time limit is read from `lab-06-msls-and-ils/evaluation/{TSPA,TSPB}_times.csv`, so Lab 06 must be evaluated first. The main experiment takes about 30 seconds, and the additional experiments take about 80 more seconds. HEA stops after a fixed time, so its results can differ slightly between executions. The time limit was measured on mains power, so run the experiment with the laptop plugged in and other programs closed.

Evaluation artifacts are written to:

```text
lab-09-hybrid-evolutionary/evaluation/
```

The report is generated from the evaluation files with:

```text
python generate_report.py
```

It needs the files of the run with `--experiments`. It reads the results of MSLS, ILS and LNS from the `evaluation/` directories of Labs 06 and 07. It checks every reported best solution with the data and formulas of `problem-description/data/Solution checker.xlsx`.

The generator builds the report as HTML (`.report-build/report.html`) and prints it to `report.pdf` with a headless Chromium-based browser: Microsoft Edge or Google Chrome, or the one named by the `REPORT_BROWSER` environment variable. `--html-only` skips the PDF. The plots of the best solutions are taken from `evaluation/plots`. The generated report is available at:

```text
lab-09-hybrid-evolutionary/report.pdf
```
