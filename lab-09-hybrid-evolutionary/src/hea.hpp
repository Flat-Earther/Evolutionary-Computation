#pragma once

#include "distance_matrix.hpp"
#include "lm_search.hpp"
#include "regret_repair.hpp"
#include "tsp_solver.hpp"

#include <random>
#include <string>
#include <vector>

// Recombination operators of the hybrid evolutionary algorithm. The parents are two different cycles of
// m nodes; the offspring is a cycle of m distinct nodes.
enum class Recombination {
    // Operator 1. The offspring gets every node and every edge that both parents have: the common edges
    // form paths, and a common node without a common edge is a path of one node. Nodes drawn uniformly
    // from the other nodes complete it to m nodes, each a path of one node. The paths are joined in a
    // random order, each in a random direction.
    CommonRandom,
    // Operator 2. The offspring is the first parent without the nodes that the second parent does not
    // select; the other nodes keep their order and direction, and the neighbours of removed nodes are
    // joined. The repair of LNS completes it to m nodes: the cycle is broken at a random place, and the
    // greedy weighted 2-regret heuristic completes the path.
    RemoveRepair,
    // Operator 3 (custom). Operator 1 with probability 1/2; otherwise operator 2 followed by the
    // perturbation of ILS (see Diversification::Mutation).
    Mixed,
};

// Mechanisms against premature convergence. Every variant rejects an offspring that is a copy of a member.
enum class Diversification {
    None,
    // Every offspring gets the perturbation of ILS (assignment 6) before local search: a double bridge
    // (A B C D becomes A C B D) and 4 consecutive nodes replaced by random nodes that are not selected.
    Mutation,
    // When no new best solution has been found for `stagnation_ms`, all members except the best are
    // replaced by new local optima of random solutions.
    Restart,
    // An offspring with `similarity_threshold` or more common edges with a member is rejected like a copy.
    Threshold,
    // The offspring replaces the member with which it has the most common edges (the worse one of several),
    // if it is better than that member, instead of the worst member.
    Crowding,
};

struct HeaVariant {
    std::string id;
    std::string label;
    Recombination recombination = Recombination::RemoveRepair;
    bool local_search = true;  // on every offspring; the initial population always gets local search
    Diversification diversification = Diversification::None;
    int population_size = 20;
    double stagnation_ms = 20;       // Restart
    int similarity_threshold = 95;   // Threshold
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

// One run of the hybrid evolutionary algorithm.
struct HeaRun {
    Result best;
    double ms = 0;
    double population_ms = 0;      // spent on the initial population
    long long iterations = 0;      // offspring generated
    long long accepted = 0;        // offspring that replaced a member
    long long copies = 0;          // offspring rejected as copies (or, with Threshold, as too similar to a member)
    long long initial_copies = 0;  // local optima rejected as copies while the population was filled
    long long restarts = 0;
    // Operator 3: offspring of operator 1, how many of them were accepted and how many were a new best.
    long long first_operator = 0;
    long long first_operator_accepted = 0;
    long long first_operator_best = 0;
    std::vector<TrajectoryPoint> trajectory;  // the best of the initial population, then every new best
    // The population when the initial population is complete, at every tenth of the time limit after that,
    // and at the end.
    std::vector<PopulationPoint> population;
};

// Steady-state hybrid evolutionary algorithm. The initial population consists of different local optima of
// the steepest local search with the list of improving moves (assignment 5), started from random solutions.
// Until the time limit has passed: two different members are drawn uniformly as parents, their offspring is
// improved by the same local search (if the variant uses it), and it replaces the worst member if it is
// better and the population does not contain the same solution.
class HybridEvolutionaryAlgorithm {
public:
    HybridEvolutionaryAlgorithm(const DistanceMatrix& distances, std::vector<int> node_costs, const TSPSolver& solver,
                                MoveListSearch& local_search);

    HeaRun run(const HeaVariant& variant, double time_limit_ms, std::mt19937& rng);

    // The offspring of operator 1 or 2 of two parents (closed routes of different cycles) before local search.
    Result recombine(Recombination recombination, const Result& first, const Result& second, std::mt19937& rng);
    // The solution after the perturbation of ILS.
    Result perturbed(const Result& solution, std::mt19937& rng);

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
    void fill(int from, HeaRun& run, std::mt19937& rng);
    Result commonRandom(const Member& first, const Member& second, std::mt19937& rng);
    Result removeRepair(const Member& first, const Member& second, std::mt19937& rng);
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
    Member first_parent_;   // parents given to recombine()
    Member second_parent_;
    std::vector<int> path_nodes_;   // operator 1: the paths, one after another
    std::vector<int> path_starts_;  // operator 1: where every path starts in path_nodes_, then its size
    std::vector<int> order_;        // operator 1: the paths in random order
    std::vector<int> pool_;         // nodes to draw from (operator 1, perturbation)
    std::vector<int> open_;         // the offspring as an open route
    std::vector<int> buffer_;       // perturbation: the route after the double bridge
    std::vector<char> selected_;    // perturbation: the selected nodes
    std::vector<int> next_;         // operator 2: successors for the repair, node_count_ + 1 entries
};
