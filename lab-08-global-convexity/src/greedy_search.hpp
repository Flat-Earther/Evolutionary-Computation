#pragma once

#include "distance_matrix.hpp"
#include "tsp_solver.hpp"

#include <cstdint>
#include <random>
#include <vector>

// Greedy local search: the first improving move is applied. The neighbourhood is the one of the
// local searches of assignments 3-7: 2-opt moves (two edges of the cycle without a common node are
// replaced by the two edges that reconnect it) and exchanges of a selected and a not selected node.
// In every iteration the moves are browsed in a new, uniformly random order, until the first move
// that decreases the objective, which is applied. The search stops when no move improves.
//
// The random order is drawn lazily (Fisher-Yates): the next move is drawn uniformly from the moves
// not yet browsed in the iteration, so an iteration costs as many draws as moves it browses. The moves
// are identified by edge indices, positions and indices in the list of not selected nodes, so every
// identifier remains a valid move after any move is applied.
class GreedyLocalSearch {
public:
    GreedyLocalSearch(const DistanceMatrix& distances, std::vector<int> node_costs);

    // initial: closed cycle (first node repeated at the end) of ceil(n / 2) distinct nodes. If given,
    // applied_moves receives the number of moves applied and browsed_moves the number of moves browsed.
    Result run(const Result& initial, std::mt19937& rng, long long* applied_moves = nullptr,
               long long* browsed_moves = nullptr);

    int selectedCount() const { return selected_count_; }
    // Size of the neighbourhood: m(m-3)/2 2-opt moves and m(n-m) exchanges.
    int neighbourhoodSize() const { return static_cast<int>(moves_.size()); }

private:
    void load(const std::vector<int>& closed_route);
    int improve(std::mt19937& rng, long long& browsed);
    int twoOptDelta(int first_edge, int second_edge) const;
    int exchangeDelta(int position, int outside_index) const;
    void applyTwoOpt(int first_edge, int second_edge);
    void applyExchange(int position, int outside_index);
    void reverse(int from, int to, int length);
    int distance(int from, int to) const { return distances_(from, to); }

    const DistanceMatrix& distances_;
    std::vector<int> costs_;
    int node_count_;
    int selected_count_;
    // Moves packed in 32 bits: kExchangeFlag | position << 16 | index in outside_ for an exchange,
    // first edge << 16 | second edge for 2-opt (edge e joins route_[e] and route_[e + 1]). The vector
    // is a permutation of all moves of the neighbourhood, shuffled lazily during the search.
    std::vector<std::uint32_t> moves_;
    std::vector<int> route_;          // the selected nodes in the order of the cycle
    std::vector<int> position_;       // position of a node in route_, -1 if it is not selected
    std::vector<int> outside_;        // the nodes that are not selected
    std::vector<int> outside_index_;  // index of a not selected node in outside_
};
