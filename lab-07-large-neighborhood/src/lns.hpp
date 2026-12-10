#pragma once

#include "distance_matrix.hpp"
#include "lm_search.hpp"
#include "regret_repair.hpp"
#include "tsp_solver.hpp"

#include <random>
#include <string>
#include <vector>

// Destroy operators. Each removes the same number of nodes from the current cycle S[0..m-1] (30% of them
// by default); the neighbours of removed nodes are joined.
enum class DestroyOperator {
    // Nodes drawn uniformly, without repetition.
    RandomNodes,
    // One subpath: consecutive nodes from a random position.
    Subpath,
    // 3, 4 or 5 subpaths (drawn uniformly) at random positions: the removed nodes are divided into that
    // many subpaths and the kept nodes into that many gaps between them, all of random lengths >= 1.
    Subpaths,
    // Heuristic (optional part of the assignment): 3, 4 or 5 regions around "bad" nodes. The removed
    // nodes are divided evenly between the regions. The centre of a region is drawn from the nodes still
    // in the cycle with probability proportional to its contribution to the objective,
    //     d(previous, v) + d(v, following) - d(previous, following) + cost(v)   (at least 1),
    // which is high for costly nodes and for nodes joined by long edges; it is removed together with the
    // nodes still in the cycle that are nearest to it.
    BadRegions,
};

// Version of the greedy weighted 2-regret heuristic used as the repair operator (see RegretRepair). For
// the path version the destroy operator also breaks the cycle at a random place: between two
// consecutive kept nodes, all equally likely.
enum class RepairVersion { Path, Cycle };

struct LnsVariant {
    std::string id;
    std::string label;
    DestroyOperator destroy = DestroyOperator::RandomNodes;
    bool local_search = true;  // after every repair; the initial solution always gets local search
    double removed_fraction = 0.3;
    RepairVersion repair = RepairVersion::Path;
};

// A point of the trajectory of the best solution of a run: the time since the start of the run, the
// number of iterations of the main loop so far and the objective of the best solution at that moment.
struct TrajectoryPoint {
    double ms = 0;
    long long iterations = 0;
    int objective = 0;
};

// One run of large neighbourhood search.
struct LnsRun {
    Result best;
    double ms = 0;
    long long iterations = 0;    // of the main loop
    long long improvements = 0;  // iterations whose result was accepted
    long long unchanged = 0;     // iterations in which the repair rebuilt the current solution
    std::vector<TrajectoryPoint> trajectory;  // the first local optimum and every accepted solution
};

// The operators applied once to a given solution (for illustration).
struct DestroyRepairExample {
    std::vector<int> removed;  // nodes removed from the solution
    std::vector<int> centres;  // of the regions (BadRegions only)
    std::vector<int> kept;     // the remaining path from its first to its last node
    Result repaired;
};

// Large neighbourhood search. The local search is the steepest local search (2-opt and exchange of a
// selected and a not selected node) with the list of improving moves of assignment 5.
class LargeNeighbourhoodSearch {
public:
    LargeNeighbourhoodSearch(const DistanceMatrix& distances, std::vector<int> node_costs, const TSPSolver& solver,
                             MoveListSearch& local_search);

    // Local search from a random solution x, then until `time_limit_ms` has passed: y = repair(destroy(x)),
    // y = local search(y) if the variant uses it, and x = y if f(y) < f(x).
    LnsRun run(const LnsVariant& variant, double time_limit_ms, std::mt19937& rng);

    DestroyRepairExample demonstrate(const Result& solution, const LnsVariant& variant, std::mt19937& rng);

private:
    void setCurrent(Result solution);
    int removedNodes(double fraction) const;

    // Marks the nodes to remove from the current solution in removed_.
    void destroy(DestroyOperator destroy_operator, int count, std::mt19937& rng);
    void removeRandomNodes(int count, std::mt19937& rng);
    void removeSubpath(int count, std::mt19937& rng);
    void removeSubpaths(int count, std::mt19937& rng);
    void removeBadRegions(int count, std::mt19937& rng);

    // Joins the kept nodes to a cycle in next_, breaks it (path version) and completes it. Returns the
    // objective of the repaired solution.
    int repair(RepairVersion version, std::mt19937& rng);
    bool rebuiltCurrent(int objective) const;
    Result repairedSolution(int objective) const;

    const DistanceMatrix& distances_;
    std::vector<int> costs_;
    const TSPSolver& solver_;
    MoveListSearch& local_search_;
    RegretRepair repair_;
    int node_count_;
    int target_count_;
    std::vector<int> nearest_;  // row v: the other nodes by distance from v, node_count_ - 1 entries

    Result current_;
    std::vector<int> current_next_;   // successors in the current solution, -1 for nodes not in it
    std::vector<int> contribution_;   // of every position of the current route (BadRegions)
    std::vector<int> centres_;        // of the regions removed last (BadRegions)
    std::vector<char> removed_;       // by node
    std::vector<int> kept_;           // kept nodes in cycle order
    int break_after_ = 0;             // index in kept_ after which the cycle was broken (path version)
    std::vector<int> next_;           // successors in the partial, then in the repaired solution
    std::vector<int> positions_;      // scratch: a permutation of the positions
    std::vector<int> lengths_, gaps_, cuts_;  // scratch: subpaths
};
