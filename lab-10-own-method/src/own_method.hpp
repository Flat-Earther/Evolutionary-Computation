#pragma once

#include "distance_matrix.hpp"
#include "lm_search.hpp"
#include "regret_repair.hpp"
#include "tsp_solver.hpp"

#include <array>
#include <random>
#include <string>
#include <vector>

// Recombination operators. The parents x and z are two different cycles of m nodes; the offspring is a
// cycle of m distinct nodes, improved by local search afterwards.
enum class Operator {
    // Operator 1 of assignment 9. The offspring gets every node and every edge that both parents have
    // (the common edges form paths, a common node without a common edge is a path of one node); nodes drawn
    // uniformly from the other nodes complete it to m nodes; the paths are joined in a random order, each in
    // a random direction.
    CommonRandom,
    // Operator 2 of assignment 9 with a destroyed subpath: x without the nodes that z does not select and
    // without a random subpath of the kept nodes (2-10 of them, as the subpath destroy operator of LNS in
    // assignment 7); the rest keeps its order and direction and is completed to m nodes by the repair of LNS
    // (the cycle is broken at a random place, the greedy weighted 2-regret heuristic completes the path).
    SubpathRepair,
    // Partition crossover (new). The edges of both parents without the common edges form the difference
    // graph. A connected component of it that is entered by exactly two common edges is traversed by each
    // parent as one path between the same two nodes, so it can be taken from either parent. Starting from x,
    // the components taken from z are chosen by dynamic programming: the lowest objective with m nodes.
    // If no choice is better than x, operator SubpathRepair is applied instead.
    Partition,
    // Operator 2 of assignment 9 followed by the perturbation of ILS (assignment 6): a double bridge and 4
    // consecutive nodes replaced by random nodes that are not selected. Only for the comparison with the
    // operator 3 of assignment 9 (operator 1 or this one, each with probability 1/2).
    MutatedRepair,
};

constexpr int kOperators = 4;

struct OwnVariant {
    std::string id;
    std::string label;
    int population_size = 60;
    // Probability of each operator, in the order of Operator; they sum to 1.
    std::array<double, kOperators> probability = {0.4, 0.3, 0.3, 0.0};
    int subpath_min = 2;   // SubpathRepair: number of kept nodes removed with the subpath
    int subpath_max = 10;
    Operator fallback = Operator::SubpathRepair;  // Partition: the operator used if no choice is better than x
};

// A point of the trajectory of the best solution of a run.
struct TrajectoryPoint {
    double ms = 0;             // since the start of the run
    long long iterations = 0;  // offspring generated so far
    int objective = 0;
};

// The population at a moment of a run.
struct PopulationPoint {
    double ms = 0;
    long long iterations = 0;
    int best = 0;
    double average = 0;
    int worst = 0;
    double common_edges = 0;  // averages over all pairs of members
    double common_nodes = 0;
};

struct OperatorStats {
    long long offspring = 0;  // offspring made by the operator (Partition: including its fallbacks)
    long long accepted = 0;   // ... that replaced a member
    long long copies = 0;     // ... rejected as copies of a member
    long long best = 0;       // ... that were a new best solution
};

struct PartitionStats {
    long long calls = 0;
    long long improved = 0;    // a choice of components better than x was found
    long long components = 0;  // connected components of the difference graph
    long long feasible = 0;    // ... entered by exactly two common edges
    long long taken = 0;       // ... taken from z in the improved offspring
    // The improved offspring (not the offspring of the fallback operator) after local search:
    long long accepted = 0;    // ... that replaced a member
    long long copies = 0;      // ... rejected as copies of a member
    long long best = 0;        // ... that were a new best solution
    long long unchanged = 0;   // ... that the local search did not change (already a local optimum)
};

// One run of the method.
struct OwnRun {
    Result best;
    // Running time without the time spent describing the population (which does not count toward the
    // time limit); all times of a run are measured this way.
    double ms = 0;
    double population_ms = 0;      // spent on the initial population
    long long iterations = 0;      // offspring generated
    long long accepted = 0;        // offspring that replaced a member
    long long copies = 0;          // offspring rejected as copies of a member
    long long initial_copies = 0;  // local optima rejected as copies while the population was filled
    std::array<OperatorStats, kOperators> operators{};
    PartitionStats partition;
    std::vector<TrajectoryPoint> trajectory;  // the best of the initial population, then every new best
    // The population when the initial population is complete, at every tenth of the time limit after
    // that, and at the end.
    std::vector<PopulationPoint> population;
};

// Steady-state hybrid evolutionary algorithm with three recombination operators. The initial population
// consists of different local optima of the steepest local search with the list of improving moves
// (assignment 5), started from random solutions. Until the time limit has passed: two different members are
// drawn uniformly as parents, an operator is drawn with its probability, the offspring is improved by the
// same local search, and it replaces the worst member if it is better and the population does not contain
// the same solution.
class OwnMethod {
public:
    OwnMethod(const DistanceMatrix& distances, std::vector<int> node_costs, const TSPSolver& solver,
              MoveListSearch& local_search);

    OwnRun run(const OwnVariant& variant, double time_limit_ms, std::mt19937& rng);

    // The offspring of one operator for two parents (closed routes of different cycles), before local
    // search; for Partition, `improved` (if given) tells whether a choice better than x was found (if not,
    // the result is the offspring of SubpathRepair). `labels` (if given) receives, for Partition, the
    // component of every node (-1: none) and whether each component is feasible / taken from z.
    struct PartitionLabels {
        std::vector<int> component;  // per node
        std::vector<char> feasible;  // per component
        std::vector<char> taken;     // per component
    };
    Result recombine(Operator op, const Result& first, const Result& second, std::mt19937& rng,
                     bool* improved = nullptr, PartitionLabels* labels = nullptr, int subpath = -1);

    // Population of the last run (for the operator example).
    std::vector<Result> populationSolutions() const;

private:
    struct Member {
        Result solution;            // closed route
        std::vector<int> next;      // the node after v in the cycle, -1 if v is not selected
        std::vector<int> previous;  // the node before v in the cycle, -1 if v is not selected
    };

    void load(Member& member, Result solution) const;
    bool sameCycle(const Member& member, const Result& solution) const;
    int commonEdges(const Member& member, const Result& solution) const;
    bool isCopy(const Result& solution, int members) const;
    void fill(OwnRun& run, std::mt19937& rng);
    Result make(Operator op, const Member& first, const Member& second, std::mt19937& rng, const OwnVariant& variant,
                bool& partition_improved, PartitionStats& stats);
    Result commonRandom(const Member& first, const Member& second, std::mt19937& rng);
    Result subpathRepair(const Member& first, const Member& second, std::mt19937& rng, int subpath);
    bool partition(const Member& first, const Member& second, Result& child, PartitionStats& stats,
                   PartitionLabels* labels);
    void perturb(Result& solution, std::mt19937& rng);
    Result closedRoute(const std::vector<int>& open_route) const;
    PopulationPoint describe(double ms, long long iterations) const;

    const DistanceMatrix& distances_;
    std::vector<int> costs_;
    const TSPSolver& solver_;
    MoveListSearch& local_search_;
    RegretRepair repair_;
    int node_count_;
    int target_count_;
    std::vector<Member> population_;
    Member first_parent_;  // parents given to recombine()
    Member second_parent_;
    // Buffers of the operators.
    std::vector<int> path_nodes_;   // operator 1: the paths, one after another
    std::vector<int> path_starts_;  // operator 1: where every path starts in path_nodes_, then its size
    std::vector<int> order_;        // operator 1: the paths in random order
    std::vector<int> pool_;         // nodes to draw from (operator 1, perturbation)
    std::vector<int> open_;         // the offspring as an open route
    std::vector<int> buffer_;       // perturbation: the route after the double bridge
    std::vector<char> selected_;    // perturbation: the selected nodes
    std::vector<int> next_;         // repair: successors, node_count_ + 1 entries
    std::vector<int> component_;    // partition: component of every node, -1 if none
    std::vector<int> crossing_;     // partition: common edges entering every component
    std::vector<int> count_change_; // partition: change of the number of nodes if taken from z
    std::vector<int> cost_change_;  // partition: change of the objective if taken from z (times 2 at first)
    std::vector<int> stack_;
    std::vector<int> feasible_;     // partition: the feasible components
    std::vector<int> table_;        // partition: dynamic programming, (feasible + 1) x width
    std::vector<char> choice_;
    std::vector<char> taken_;
    std::vector<int> neighbours_;   // partition: two neighbours of every node in the offspring
};
