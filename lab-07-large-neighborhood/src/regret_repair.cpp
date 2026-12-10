#include "regret_repair.hpp"

#include <algorithm>
#include <cstddef>
#include <limits>
#include <stdexcept>
#include <utility>

// The list of a node v holds insertions as integers delta * 2^shift + tail: delta is the insertion cost
// of v without cost(v), which is the same at every place, and tail the node before the place. Comparing
// two entries compares the deltas and breaks ties by the tail, so keeping a list sorted takes only minima
// and maxima.
//
// The last entry of a list is its horizon: every place whose insertion is smaller than the horizon is in
// the list. A new place is merged if it is below the horizon; if the list overflows, the largest entry
// becomes the horizon. When a place disappears, its entry is replaced with the horizon and moved to the
// end. The first two entries are therefore the two cheapest insertions of v, unless the second one equals
// the horizon; then the list is computed again.

namespace {

constexpr int kInfinity = std::numeric_limits<int>::max();
// Penalty of the nodes in the solution: they never have the highest score.
constexpr int kBlocked = 1 << 28;

// The loops over all nodes are free functions with __restrict parameters: compilers vectorise them
// only if they know that the arrays do not overlap.

// Merges the insertions into the edge (tail, head) into all lists.
void mergeEdge(const int* __restrict from_tail, const int* __restrict from_head, int shift, int constant,
               int* __restrict first, int* __restrict second, int* __restrict third, int* __restrict horizon, int n) {
    for (int node = 0; node < n; ++node) {
        const int insertion = ((from_tail[node] + from_head[node]) << shift) + constant;
        const int e0 = first[node];
        const int e1 = second[node];
        const int e2 = third[node];
        first[node] = std::min(e0, insertion);
        second[node] = std::min(e1, std::max(e0, insertion));
        third[node] = std::min(e2, std::max(e1, insertion));
        horizon[node] = std::min(horizon[node], std::max(e2, insertion));
    }
}

// Deletes the insertion into the edge that starts at `tail` from all lists and merges the insertions into
// the two edges that replace it.
void exchangeEdge(const int* __restrict from_tail, const int* __restrict from_inserted, const int* __restrict from_head,
                  int shift, int tail, int constant_a, int constant_b, int* __restrict first, int* __restrict second,
                  int* __restrict third, int* __restrict horizon, int n) {
    const int tail_mask = (1 << shift) - 1;
    for (int node = 0; node < n; ++node) {
        const int limit = horizon[node];
        const int d0 = (first[node] & tail_mask) == tail ? limit : first[node];
        const int d1 = (second[node] & tail_mask) == tail ? limit : second[node];
        const int d2 = (third[node] & tail_mask) == tail ? limit : third[node];
        const int e0 = std::min(d0, d1);
        const int between = std::max(d0, d1);
        const int e1 = std::min(between, d2);
        const int e2 = std::max(between, d2);
        const int a = ((from_tail[node] + from_inserted[node]) << shift) + constant_a;
        const int b = ((from_inserted[node] + from_head[node]) << shift) + constant_b;
        const int low = std::min(a, b);
        const int high = std::max(a, b);
        const int f0 = std::min(e0, low);
        const int f1 = std::min(e1, std::max(e0, low));
        const int f2 = std::min(e2, std::max(e1, low));
        const int f3 = std::min(limit, std::max(e2, low));
        first[node] = f0;  // high >= low, so it never becomes the first entry
        second[node] = std::min(f1, std::max(f0, high));
        third[node] = std::min(f2, std::max(f1, high));
        horizon[node] = std::min(f3, std::max(f2, high));
    }
}

// Number of nodes outside the solution whose second cheapest insertion is not known any more.
int countShortLists(const int* __restrict second, const int* __restrict horizon, const int* __restrict penalty, int n) {
    int count = 0;
    for (int node = 0; node < n; ++node) {
        count += static_cast<int>(second[node] == horizon[node]) & static_cast<int>(penalty[node] < kBlocked);
    }
    return count;
}

// Scores of all nodes; returns the highest one.
int computeScores(const int* __restrict first, const int* __restrict second, const int* __restrict penalty, int shift,
                  int* __restrict score, int n) {
    int highest = -kInfinity;
    for (int node = 0; node < n; ++node) {
        const int value = (second[node] >> shift) - 2 * (first[node] >> shift) - penalty[node];
        score[node] = value;
        highest = std::max(highest, value);
    }
    return highest;
}

// Among the nodes with the highest score, the one with the cheapest insertion, then the smallest index.
// Overwrites the scores. (The unsigned keys of nodes in the solution may wrap around, but are not used.)
int breakTies(const int* __restrict first, const int* __restrict penalty, int shift, int highest, int* __restrict score,
              int n) {
    for (int node = 0; node < n; ++node) {
        const unsigned insertion = static_cast<unsigned>((first[node] >> shift) + penalty[node]);
        const int key = static_cast<int>((insertion << shift) + static_cast<unsigned>(node));
        score[node] = score[node] == highest ? key : kInfinity;
    }
    int lowest = kInfinity;
    for (int node = 0; node < n; ++node) {
        lowest = std::min(lowest, score[node]);
    }
    return lowest & ((1 << shift) - 1);
}

}  // namespace

RegretRepair::RegretRepair(const DistanceMatrix& distances, std::vector<int> node_costs)
    : distances_(distances),
      costs_(std::move(node_costs)),
      node_count_(static_cast<int>(costs_.size())),
      shift_(0),
      zeros_(costs_.size(), 0),
      first_(costs_.size()),
      second_(costs_.size()),
      third_(costs_.size()),
      horizon_(costs_.size()),
      penalty_(costs_.size()),
      score_(costs_.size()) {
    if (distances_.size() != node_count_) {
        throw std::invalid_argument("distance matrix and node costs have different sizes");
    }
    while ((1 << shift_) < node_count_ + 1) {  // + 1: the open end of a path
        ++shift_;
    }
    int max_distance = 0;
    int max_cost = 0;
    for (int from = 0; from < node_count_; ++from) {
        max_cost = std::max(max_cost, costs_[static_cast<std::size_t>(from)]);
        max_distance = std::max(max_distance, *std::max_element(distances_.row(from), distances_.row(from) + node_count_));
    }
    if (((2LL * max_distance + max_cost + 1) << shift_) >= kInfinity || 4LL * max_distance + max_cost >= kBlocked) {
        throw std::invalid_argument("distances and node costs are too large for the repair operator");
    }
}

int RegretRepair::completeCycle(std::vector<int>& next, int start, int size, int target_size) {
    if (size < 2 || target_size < size || target_size > node_count_) {
        throw std::invalid_argument("the repair operator needs at least 2 nodes and enough nodes to insert");
    }
    return complete(next, start, target_size - size);
}

int RegretRepair::completePath(std::vector<int>& next, int last, int size, int target_size) {
    if (size < 2 || target_size < size || target_size > node_count_) {
        throw std::invalid_argument("the repair operator needs at least 2 nodes and enough nodes to insert");
    }
    const std::size_t open_end = static_cast<std::size_t>(node_count_);
    const int broken = distances_(last, next[static_cast<std::size_t>(last)]);
    next[open_end] = next[static_cast<std::size_t>(last)];
    next[static_cast<std::size_t>(last)] = node_count_;
    const int inserted = complete(next, last, target_size - size);
    while (next[static_cast<std::size_t>(last)] != node_count_) {  // nodes may have been added after `last`
        last = next[static_cast<std::size_t>(last)];
    }
    const int first = next[open_end];
    next[static_cast<std::size_t>(last)] = first;
    next[open_end] = -1;
    return inserted - broken + distances_(last, first);
}

// Inserts `insertions` nodes; returns the sum of their insertion costs.
int RegretRepair::complete(std::vector<int>& next, int start, int insertions) {
    for (int node = 0; node < node_count_; ++node) {
        const std::size_t index = static_cast<std::size_t>(node);
        penalty_[index] = next[index] < 0 ? costs_[index] : kBlocked;
    }
    for (std::vector<int>* entries : {&first_, &second_, &third_, &horizon_}) {
        std::fill(entries->begin(), entries->end(), kInfinity);
    }
    int edge_tail = start;
    do {
        const int edge_head = next[static_cast<std::size_t>(edge_tail)];
        addEdge(edge_tail, edge_head);
        edge_tail = edge_head;
    } while (edge_tail != start);

    const int tail_mask = (1 << shift_) - 1;
    int total = 0;
    for (int remaining = insertions; remaining > 0; --remaining) {
        const int node = choose();
        const int insertion = first_[static_cast<std::size_t>(node)];
        const int tail = insertion & tail_mask;
        const int head = next[static_cast<std::size_t>(tail)];
        total += (insertion >> shift_) + costs_[static_cast<std::size_t>(node)];
        next[static_cast<std::size_t>(tail)] = node;
        next[static_cast<std::size_t>(node)] = head;
        penalty_[static_cast<std::size_t>(node)] = kBlocked;
        if (remaining > 1 && replaceEdge(tail, node, head)) {
            for (int other = 0; other < node_count_; ++other) {
                const std::size_t index = static_cast<std::size_t>(other);
                if (second_[index] == horizon_[index] && penalty_[index] < kBlocked) {
                    rescan(next, start, other);
                }
            }
        }
    }
    return total;
}

void RegretRepair::addEdge(int tail, int head) {
    mergeEdge(row(tail), row(head), shift_, tail - (distance(tail, head) << shift_), first_.data(), second_.data(),
              third_.data(), horizon_.data(), node_count_);
}

// `inserted` has been inserted between tail and head. Returns true if a list has become too short.
bool RegretRepair::replaceEdge(int tail, int inserted, int head) {
    exchangeEdge(row(tail), row(inserted), row(head), shift_, tail, tail - (distance(tail, inserted) << shift_),
                 inserted - (distance(inserted, head) << shift_), first_.data(), second_.data(), third_.data(),
                 horizon_.data(), node_count_);
    return countShortLists(second_.data(), horizon_.data(), penalty_.data(), node_count_) > 0;
}

// Computes the list of one node from the whole solution.
void RegretRepair::rescan(const std::vector<int>& next, int start, int node) {
    ++rescans_;
    int e0 = kInfinity;
    int e1 = kInfinity;
    int e2 = kInfinity;
    int e3 = kInfinity;
    int tail = start;
    do {
        const int head = next[static_cast<std::size_t>(tail)];
        const int delta = distance(node, tail) + distance(node, head) - distance(tail, head);
        const int insertion = delta * (1 << shift_) + tail;
        if (insertion < e3) {
            e3 = std::max(e2, insertion);
            e2 = std::min(e2, std::max(e1, insertion));
            e1 = std::min(e1, std::max(e0, insertion));
            e0 = std::min(e0, insertion);
        }
        tail = head;
    } while (tail != start);
    const std::size_t index = static_cast<std::size_t>(node);
    first_[index] = e0;
    second_[index] = e1;
    third_[index] = e2;
    horizon_[index] = e3;
}

int RegretRepair::choose() {
    const int highest =
        computeScores(first_.data(), second_.data(), penalty_.data(), shift_, score_.data(), node_count_);
    return breakTies(first_.data(), penalty_.data(), shift_, highest, score_.data(), node_count_);
}
