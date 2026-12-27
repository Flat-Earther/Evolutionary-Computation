# Lab 10 - Own Method

This laboratory proposes HEA-PX, a hybrid evolutionary algorithm with a partition crossover. The task was to improve both the average and the best result of the earlier labs on both instances, with the same running time. HEA-PX is the steady-state HEA of Lab 09 with three changes:

1. a new recombination operator, the **partition crossover**, which combines the parts in which the parents differ by dynamic programming;
2. **SubpathRepair** instead of operator 2 with mutation: operator 2 of Lab 09 that also destroys a random subpath before the LNS repair;
3. **three operators used together** (operator 1 of Lab 09 with probability 0.4, SubpathRepair 0.3, the partition crossover 0.3) with a **population of 60** instead of 20.

```text
P = 60 different local optima of random solutions
until the time limit:
    x, z = two different members of P, drawn uniformly
    draw an operator: operator 1 (0.4), SubpathRepair (0.3) or the partition crossover (0.3)
    y = the offspring of x and z (the partition crossover falls back to SubpathRepair
        if no choice is better than x)
    y = local search(y)
    if y is not a copy of a member of P and f(y) < f(worst member of P):
        y replaces the worst member
```

The time limit is the average running time of MSLS in Lab 06: 147.2 ms on TSPA and 148.4 ms on TSPB, read from its evaluation files. Building the initial population counts toward the limit and takes about 22 ms. The local search is the steepest local search with the list of improving moves (LM) from Lab 05, as in Labs 06-09. The method is in `src/own_method.{hpp,cpp}`. The initial population, the copy test, operator 1, operator 2 and the mutation work as in `hea.cpp` of Lab 09, and the other source files except `main.cpp` are copied unchanged from Lab 09.

## Recombination operators

1. **Operator 1 - common parts and random nodes** (Lab 09). The offspring gets every node and every edge that both parents have; random nodes complete it to 100 nodes, and the paths are joined in a random order and direction.
2. **SubpathRepair.** The offspring is the first parent x without the nodes that the second parent z does not select. If more than s + 2 nodes are left, a subpath of s consecutive kept nodes (s drawn uniformly from 2-10), ending before a random kept node, is removed as well. The LNS repair of Lab 07 completes the offspring: the cycle is broken at a random place, and the greedy weighted 2-regret heuristic (path version) inserts nodes until the path has 100 nodes.
3. **Partition crossover.** The difference graph has the edges of x or z that are not common. Its connected components (found by depth-first search) are the parts in which the parents differ. A component that exactly two common edges leave is feasible: each parent traverses it as one path between the same two nodes, so the path of z can replace the path of x and the result is one cycle. Taking a feasible component C from z changes the number of selected nodes by dm(C) = |z in C| - |x in C| and the objective by df(C). A knapsack-like dynamic programming over the change of the number of nodes finds the subset of feasible components with sum dm = 0 and the lowest sum df. If that sum is negative, the offspring is x with these components taken from z, so it is better than x; otherwise SubpathRepair is used instead. The operator takes O(n + k D) time (k feasible components, D = sum of |dm|), a few microseconds.

Components left by four or more common edges are kept from x, because taking them from z may split the cycle.

## Results

The table shows the average objective of 20 runs, with the minimum and maximum:

| Method                                       | TSPA                            | TSPB                            |
| -------------------------------------------- | ------------------------------- | ------------------------------- |
| MSLS (Lab 06)                                | 73,584.35 (73,079 - 73,986)     | 50,086.90 (49,495 - 50,557)     |
| ILS (Lab 06)                                 | 71,594.50 (71,484 - 71,960)     | 48,250.10 (48,150 - 48,564)     |
| LNS + LS, 3-5 subpaths (Lab 07)              | 71,592.00 (71,535 - 71,647)     | 48,344.25 (48,194 - 48,762)     |
| LNS + LS, regions (Lab 07)                   | 71,587.35 (71,582 - 71,670)     | 48,463.55 (48,204 - 49,042)     |
| HEA, operator 1 + LS (Lab 09)                | 71,548.00 (71,484 - 71,870)     | 48,427.65 (48,196 - 48,557)     |
| HEA, operator 2 + mutation + LS (Lab 09)     | 71,602.90 (71,518 - 71,829)     | 48,215.90 (48,177 - 48,310)     |
| HEA, operator 3 + LS (Lab 09)                | 71,535.60 (71,484 - 71,693)     | 48,200.85 (48,150 - 48,397)     |
| HEA, operator 3 + LS, population 40 (Lab 09) | 71,504.30 (71,484 - 71,675)     | 48,180.90 (48,150 - 48,272)     |
| **HEA-PX**                                   | **71,486.80** (71,484 - 71,509) | **48,157.80** (48,149 - 48,272) |

* **HEA-PX has the lowest averages of all labs** on both instances: 0.004 / 0.018% above the optimum (TSPA / TSPB).
* **Best solutions:** 71,484 on TSPA (equal to the best earlier solution, which is optimal) and 48,149 on TSPB (better than the earlier 48,150). Both are proven optimal by the exact check below. HEA-PX reached them in 17 / 7 of its 20 runs.
* **Significance:** against every earlier method whose runs were saved, the two-sided Mann-Whitney test gives p < 0.001 on both instances. For the population of 40 of Lab 09, only the average and the standard deviation were saved; Welch's t-test gives p = 0.099 / 0.023.
* **One offspring takes 33.5 / 36.0 microseconds** on average, including the local search; a run generates about 3,750 / 3,540 offspring.
* The partition crossover found an offspring better than the first parent in 32 / 54% of its calls. These offspring were 10 / 16% of all offspring but gave 36 / 47% of the new best solutions.

## Comparison of versions

Six versions were run 50 times each with the same time limit. A-D add the changes one by one to operator 3 of Lab 09; E and F remove a part of HEA-PX. The p-value is that of the Mann-Whitney test against D:

| Version | Population | Operators (op 1 / SubpathRepair / PX / op 2 + mutation) | TSPA                            | p (TSPA) | TSPB                            | p (TSPB) |
| ------- | ---------- | ------------------------------------------------------- | ------------------------------- | -------- | ------------------------------- | -------- |
| A       | 20         | 0.5 / 0 / 0 / 0.5 (operator 3 of Lab 09)                | 71,529.96 (71,484 - 71,755)     | < 0.001  | 48,179.44 (48,149 - 48,440)     | 0.002    |
| B       | 60         | 0.5 / 0 / 0 / 0.5                                       | 71,505.68 (71,484 - 71,716)     | < 0.001  | 48,206.72 (48,156 - 48,332)     | < 0.001  |
| C       | 60         | 0.5 / 0.5 / 0 / 0                                       | 71,490.90 (71,484 - 71,513)     | < 0.001  | 48,194.62 (48,150 - 48,315)     | < 0.001  |
| D       | 60         | 0.4 / 0.3 / 0.3 / 0 (HEA-PX)                            | **71,488.64** (71,484 - 71,606) |          | **48,162.64** (48,149 - 48,387) |          |
| E       | 20         | 0.4 / 0.3 / 0.3 / 0                                     | 71,528.52 (71,484 - 71,744)     | < 0.001  | 48,183.64 (48,149 - 48,421)     | 0.376    |
| F       | 60         | 0 / 0.5 / 0.5 / 0                                       | 71,520.26 (71,484 - 71,657)     | < 0.001  | 48,195.96 (48,149 - 48,553)     | 0.059    |

* Every part of HEA-PX lowers the average on both instances: SubpathRepair (B to C), the partition crossover (C to D), the population of 60 with these operators (E to D) and operator 1 (F to D). On TSPA all four differences are significant at the 5% level. On TSPB only the partition crossover's is; B to C, E to D and F to D give p = 0.073, 0.376 and 0.059.
* A population of 60 alone does not help operator 3 of Lab 09 (A to B: -24.3 / +27.3, p = 0.910 / < 0.001): it generates fewer offspring (2,546 / 2,316 against 3,509 / 3,465).
* In version A, two members of the population share on average 93 / 94 of their 100 edges after half of the time limit. In HEA-PX (version D) they share 89 / 88 edges.

## Long runs

HEA-PX was also run 10 times with 20 times the time limit (2,944 / 2,968 ms). All 10 runs ended at 71,484 on TSPA; on TSPB the average was 48,150.00 (48,149 - 48,154), with 4 runs at 48,149 and 5 at 48,150. The median run found its last new best solution after 102 / 123 ms, within the normal time limit. The best earlier solution of TSPB (48,150, found by ILS in Lab 06 and HEA in Lab 09) differs from the optimum in 5 selected nodes and 16 edges.

## Exact check

`exact/exact_check.py` decides with integer programming (SciPy with the HiGHS solver) whether a solution better than a given objective exists:

* variables x_e (edge e in the cycle) and y_v (node v selected); minimise sum d_e x_e + sum c_v y_v subject to sum y_v = m, sum of x_e at v = 2 y_v, and the subtour constraints x(delta(S)) >= 2 y_k for every node set S with |S| < m and k in S;
* the linear relaxation is strengthened by separating violated subtour constraints (connected components and Gomory-Hu minimum cuts of the support graph) and x_e <= y_v;
* its lower bound is computed from the dual solution by weak duality, so it does not depend on the accuracy of the LP solver; edges whose reduced cost exceeds UPPER - 1 - bound are removed;
* the integer program with objective <= UPPER - 1 is then solved, adding the subtour constraints violated by its solutions, until it is infeasible (a proof that nothing below UPPER exists) or yields a single cycle (a better solution).

| Instance | LP bound  | Tested value | Edges left    | Added constraints | Result                                  | Time  |
| -------- | --------- | ------------ | ------------- | ----------------- | --------------------------------------- | ----- |
| TSPA     | 71,395.57 | 71,484       | 594 of 19,900 | 2,207             | no solution below 71,484: it is optimal | 430 s |
| TSPB     | 48,084.00 | 48,149       | 630 of 19,900 | 2,987             | no solution below 48,149: it is optimal | 741 s |

The added constraints are the subtour constraints and the constraints x_e <= y_v separated in the LP phase. On both instances the first integer program was already infeasible, so the integer phase added none.

`exact/validate_exact.py` validates the checker on random sub-instances of TSPA and TSPB. For each instance there are 24 sub-instances with 10-14 nodes, checked against complete enumeration (Held-Karp on every subset of m = ceil(n/2) nodes). There are also 6 with 18-22 nodes, checked against an independent model with directed arcs and Miller-Tucker-Zemlin constraints. A sub-instance is skipped if that model does not finish within 10 minutes; this happened once (TSPA, 22 nodes), so 59 sub-instances were checked, in 177 checks without a failure. For every sub-instance, the checker must prove the optimum OPT ("PROVED") and, with UPPER = OPT + 1, find a solution of objective OPT ("FOUND"); both with the LP phase limited to 1 and 3 rounds and with the full LP phase. The logs are in `exact/`: `TSPA.log`, `TSPB.log` and `validation.log`.

The scripts need Python 3 with NumPy, SciPy 1.9 or newer and NetworkX. From this directory:

```text
python -I exact/exact_check.py ../problem-description/data/example/TSPA.csv 71484 3000 --route evaluation/results/TSPA_own.csv
python -I exact/exact_check.py ../problem-description/data/example/TSPB.csv 48149 3000 --route evaluation/results/TSPB_own.csv
python -I exact/validate_exact.py ../problem-description/data/example
```

The arguments are the instance, the tested value UPPER and a time limit in seconds (default 3600). `--route FILE` also reports how a known solution fits the model: its degree residuals, the smallest slack of the added subtour constraints and its reduced costs. It does not change the result; the logs were made with other routes of the same objectives. `--lp-rounds K` limits the LP phase (default 200 rounds). The validation takes about 45 minutes.

## Evaluation

The method is run 20 times per instance (generator stream 10). With `--experiments`, the six versions are run 50 times each (stream 11; the versions take turns, and in a run the versions with the same population size start from the same initial population), and the method is run 10 times with 20 times the time limit (stream 12). The files of the three groups have no prefix, the prefix `experiment_` and the prefix `long_`:

* `{TSPA,TSPB}_[prefix]stats.csv` - `method_name,min,max,avg,sd` of the objective (sd divides by the number of runs);
* `{TSPA,TSPB}_[prefix]times.csv` - `method_name,average_ms,minimum_ms,maximum_ms,time_limit_ms,population_ms_average`;
* `{TSPA,TSPB}_[prefix]iterations.csv` - per version: the population size and the probabilities of the operators (`probability_common_random`, `probability_subpath_repair`, `probability_partition`, `probability_mutated_repair`), the minimum, maximum and average number of offspring, and the averages of the counters of `runs.csv`;
* `{TSPA,TSPB}_[prefix]runs.csv` - `method_name,run,objective,time_ms,population_ms` and the counters of every run:
  * `iterations` (offspring), `accepted`, `copies`, `improvements` (new best solutions), `initial_copies` (local optima rejected while the initial population was built);
  * for every operator (`common_random`, `subpath_repair`, `partition`, `mutated_repair`): `_offspring`, `_accepted`, `_copies`, `_best`; the partition crossover includes its fallbacks to SubpathRepair;
  * `partition_calls`, `partition_improved` (calls that found a choice better than x), `partition_components`, `partition_feasible`, `partition_taken` (summed over the calls), and for the improved offspring `partition_improved_accepted`, `partition_improved_copies`, `partition_improved_best` and `partition_improved_unchanged` (already a local optimum);
* `{TSPA,TSPB}_[prefix]trajectory.csv` - `method_name,run,event,ms,iterations,objective`: the best member of the initial population (`start`), every new best solution (`improvement`) and the `end` of every run;
* `{TSPA,TSPB}_[prefix]population.csv` - `method_name,run,ms,iterations,best,average,worst,common_edges,common_nodes`: the population when it is complete, at every tenth of the time limit and at the end (the time spent on these descriptions is excluded from the running time);
* `{TSPA,TSPB}_operators_example.csv` - `item,objective,nodes`: data for Figure 1 of the report:
  * two members x and z (`first_parent`, `second_parent`) of the population at the end of a separate run with half of the time limit (stream 1010), for which the partition crossover gives an offspring better than both;
  * the components of their difference graph (`partition_components`: the number of components and a label per node, -1 outside the graph; `partition_feasible` and `partition_taken`: the number and the labels of the feasible components and of those taken from z);
  * the offspring of the three operators before and after local search (`*_offspring`, `*_local_optimum`);
* `results/` - best and worst closed routes of the method (`own`) and of the long runs (`own_long`);
* `plots/` - SVG visualisations of these routes (the report uses the best ones).

Every reported solution is checked: it must be a valid cycle of 100 distinct nodes with the reported objective, and the plain steepest local search must not find an improving move from it. The partition crossover checks that its offspring is one cycle and that its objective is f(x) + sum df.

## Build and run

From this directory:

```text
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
build/lab10.exe --seed 20260404 --experiments
```

The methods get a fixed time, so the build must be optimised; `CMakeLists.txt` defaults to `Release` (`-O3`). For GCC/Clang, `LAB10_ARCH` sets the instruction-set level (default `x86-64-v2`, the level used in Labs 06-09); `-DLAB10_ARCH=` keeps the compiler default.

The executable accepts these options:

* `TSPA` or `TSPB` - run one instance;
* `--data-dir DIR` - override the data location;
* `--seed N` - the seed of the random generators;
* `--time-limit MS` - replace the running time of MSLS from Lab 06;
* `--experiments` - also run the comparison of versions and the long runs.

Without `--time-limit`, the time limit is read from `lab-06-msls-and-ils/evaluation/{TSPA,TSPB}_times.csv`, so Lab 06 must be evaluated first. The main experiment takes a few seconds, and `--experiments` about 2.5 minutes in total. HEA-PX stops after a fixed time, so its results can differ slightly between executions. The time limit was measured on mains power, so run the experiment with the laptop plugged in and other programs closed.

Evaluation artifacts are written to:

```text
lab-10-own-method/evaluation/
```

The report is generated from the evaluation files with:

```text
python generate_report.py
```

It needs the files of the run with `--experiments` and the logs in `exact/`. It reads the results of MSLS, ILS, LNS and HEA from the `evaluation/` directories of Labs 06, 07 and 09, and checks every reported best solution with the data and formulas of `problem-description/data/Solution checker.xlsx`.

The generator builds the report as HTML (`.report-build/report.html`) and prints it to `report.pdf` with a headless Chromium-based browser: Microsoft Edge or Google Chrome, or the one named by the `REPORT_BROWSER` environment variable. `--html-only` skips the PDF. The plots of the best solutions are taken from `evaluation/plots`. The generated report is available at:

```text
lab-10-own-method/report.pdf
```
