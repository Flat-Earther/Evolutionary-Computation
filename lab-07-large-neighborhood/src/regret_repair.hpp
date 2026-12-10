#pragma once

#include "distance_matrix.hpp"

#include <vector>

// Repair operator of LNS: the greedy weighted 2-regret heuristic of assignments 2 and 2.5, started from
// a partial solution instead of a single node. Until the solution has the required number of nodes, the
// cost of inserting every node v that is not in it at every place is computed:
//     between consecutive nodes a and b:      d(a, v) + d(v, b) - d(a, b) + cost(v),
//     path version, before the first node f:  d(v, f) + cost(v),
//     path version, after the last node l:    d(l, v) + cost(v).
// The cheapest and the second cheapest insertion of v give its regret, and the node with the highest
//     regret - best = (second - best) - best
// is inserted at its cheapest place (both weights of the assignment are 1). Ties: the node with the
// cheaper insertion, then the smaller node index; between equally cheap places of a node, the one after
// the node with the smaller index (the place before the first node of a path comes last).
//
// Both versions are exact but not evaluated naively. For every node the cheapest insertions are kept in
// a short sorted list. Inserting a node removes one place and adds two, so a list is updated by deleting
// one entry and merging two; this takes the same few operations for every node and is vectorised. A list
// is computed from scratch only when deletions leave it too short.
class RegretRepair {
public:
    RegretRepair(const DistanceMatrix& distances, std::vector<int> node_costs);

    // The partial solution is a cycle given by successors: next[v] is the node after v, -1 if v is not in
    // it. `next` has one more entry than there are nodes; the last one is used internally and stays -1.

    // Cycle version: completes the cycle, which contains `start` and has `size` >= 2 nodes, to
    // `target_size` nodes. Returns the change of the objective.
    int completeCycle(std::vector<int>& next, int start, int size, int target_size);

    // Path version: the cycle is broken between `last` and the node after it, the path is completed to
    // `target_size` nodes, and its ends are joined. Returns the change of the objective, including the
    // broken and the joining edge.
    int completePath(std::vector<int>& next, int last, int size, int target_size);

    // Lists computed from scratch by all calls so far (for statistics).
    long long rescans() const { return rescans_; }

private:
    // The open end of a path is an artificial node between its last and its first node, at distance 0
    // from every node; insertions next to it are then ordinary insertions.
    const int* row(int node) const { return node == node_count_ ? zeros_.data() : distances_.row(node); }
    int distance(int from, int to) const { return from == node_count_ || to == node_count_ ? 0 : distances_(from, to); }

    int complete(std::vector<int>& next, int start, int insertions);
    void addEdge(int tail, int head);
    bool replaceEdge(int tail, int inserted, int head);
    void rescan(const std::vector<int>& next, int start, int node);
    int choose();

    const DistanceMatrix& distances_;
    std::vector<int> costs_;
    int node_count_;
    int shift_;  // an insertion is stored as (its cost without cost(v)) * 2^shift_ + the node before it
    std::vector<int> zeros_;
    // The list of node v: first_[v] <= second_[v] <= third_[v] <= horizon_[v] (see regret_repair.cpp).
    std::vector<int> first_, second_, third_, horizon_;
    std::vector<int> penalty_;  // cost of every node outside the solution, kBlocked for the nodes in it
    std::vector<int> score_;
    long long rescans_ = 0;
};
