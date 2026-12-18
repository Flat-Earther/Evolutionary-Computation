#include "greedy_search.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace {

constexpr std::uint32_t kExchangeFlag = 1U << 31;
constexpr int kMaxIndex = 1 << 15;  // positions, edges and list indices are packed in 15 bits

}  // namespace

GreedyLocalSearch::GreedyLocalSearch(const DistanceMatrix& distances, std::vector<int> node_costs)
    : distances_(distances),
      costs_(std::move(node_costs)),
      node_count_(static_cast<int>(costs_.size())),
      selected_count_(static_cast<int>(std::ceil(costs_.size() / 2.0))) {
    if (distances_.size() != node_count_) {
        throw std::invalid_argument("the distance matrix does not match the node costs");
    }
    if (selected_count_ < 3 || node_count_ >= kMaxIndex) {
        throw std::invalid_argument("greedy local search needs between 5 and 32767 nodes");
    }
    const int m = selected_count_;
    for (int first = 0; first < m; ++first) {
        for (int second = first + 2; second < m; ++second) {
            if (first == 0 && second == m - 1) {
                continue;  // edges m - 1 and 0 share the node route_[0]
            }
            moves_.push_back(static_cast<std::uint32_t>(first) << 16 | static_cast<std::uint32_t>(second));
        }
    }
    for (int position = 0; position < m; ++position) {
        for (int index = 0; index < node_count_ - m; ++index) {
            moves_.push_back(kExchangeFlag | static_cast<std::uint32_t>(position) << 16 |
                             static_cast<std::uint32_t>(index));
        }
    }
    position_.assign(static_cast<std::size_t>(node_count_), -1);
    outside_index_.assign(static_cast<std::size_t>(node_count_), -1);
}

void GreedyLocalSearch::load(const std::vector<int>& closed_route) {
    const int m = selected_count_;
    if (closed_route.size() != static_cast<std::size_t>(m + 1) || closed_route.front() != closed_route.back()) {
        throw std::invalid_argument("greedy local search received an invalid closed route");
    }
    route_.assign(closed_route.begin(), closed_route.end() - 1);
    std::fill(position_.begin(), position_.end(), -1);
    for (int position = 0; position < m; ++position) {
        const int node = route_[static_cast<std::size_t>(position)];
        if (node < 0 || node >= node_count_ || position_[static_cast<std::size_t>(node)] != -1) {
            throw std::invalid_argument("greedy local search received a route without distinct valid nodes");
        }
        position_[static_cast<std::size_t>(node)] = position;
    }
    outside_.clear();
    std::fill(outside_index_.begin(), outside_index_.end(), -1);
    for (int node = 0; node < node_count_; ++node) {
        if (position_[static_cast<std::size_t>(node)] == -1) {
            outside_index_[static_cast<std::size_t>(node)] = static_cast<int>(outside_.size());
            outside_.push_back(node);
        }
    }
}

// Edges first_edge < second_edge without a common node: (a, b) and (c, d) become (a, c) and (b, d).
int GreedyLocalSearch::twoOptDelta(int first_edge, int second_edge) const {
    const int m = selected_count_;
    const int a = route_[static_cast<std::size_t>(first_edge)];
    const int b = route_[static_cast<std::size_t>(first_edge + 1)];
    const int c = route_[static_cast<std::size_t>(second_edge)];
    const int d = route_[static_cast<std::size_t>(second_edge + 1 == m ? 0 : second_edge + 1)];
    return distance(a, c) + distance(b, d) - distance(a, b) - distance(c, d);
}

// The selected node at `position` is replaced by the not selected node outside_[outside_index].
int GreedyLocalSearch::exchangeDelta(int position, int outside_index) const {
    const int m = selected_count_;
    const int previous = route_[static_cast<std::size_t>(position == 0 ? m - 1 : position - 1)];
    const int next = route_[static_cast<std::size_t>(position + 1 == m ? 0 : position + 1)];
    const int removed = route_[static_cast<std::size_t>(position)];
    const int added = outside_[static_cast<std::size_t>(outside_index)];
    return distance(previous, added) + distance(added, next) - distance(previous, removed) - distance(removed, next) +
           costs_[static_cast<std::size_t>(added)] - costs_[static_cast<std::size_t>(removed)];
}

// Reverses the path between the two edges: positions first_edge + 1, ..., second_edge, or the rest of
// the cycle if that is shorter (both give the same cycle).
void GreedyLocalSearch::applyTwoOpt(int first_edge, int second_edge) {
    const int m = selected_count_;
    const int inner = second_edge - first_edge;
    if (2 * inner <= m) {
        reverse(first_edge + 1, second_edge, inner);
    } else {
        reverse(second_edge + 1 == m ? 0 : second_edge + 1, first_edge, m - inner);
    }
}

// Reverses the `length` nodes at the cyclic positions from, from + 1, ..., to.
void GreedyLocalSearch::reverse(int from, int to, int length) {
    const int m = selected_count_;
    for (int step = 0; step < length / 2; ++step) {
        const int x = route_[static_cast<std::size_t>(from)];
        const int y = route_[static_cast<std::size_t>(to)];
        route_[static_cast<std::size_t>(from)] = y;
        position_[static_cast<std::size_t>(y)] = from;
        route_[static_cast<std::size_t>(to)] = x;
        position_[static_cast<std::size_t>(x)] = to;
        from = from + 1 == m ? 0 : from + 1;
        to = to == 0 ? m - 1 : to - 1;
    }
}

void GreedyLocalSearch::applyExchange(int position, int outside_index) {
    const int removed = route_[static_cast<std::size_t>(position)];
    const int added = outside_[static_cast<std::size_t>(outside_index)];
    route_[static_cast<std::size_t>(position)] = added;
    position_[static_cast<std::size_t>(added)] = position;
    position_[static_cast<std::size_t>(removed)] = -1;
    outside_[static_cast<std::size_t>(outside_index)] = removed;
    outside_index_[static_cast<std::size_t>(removed)] = outside_index;
    outside_index_[static_cast<std::size_t>(added)] = -1;
}

// One iteration: the moves are browsed in a new uniformly random order until the first improving one,
// which is applied. Returns its delta, or 0 if no move improves (a local optimum).
int GreedyLocalSearch::improve(std::mt19937& rng, long long& browsed) {
    const auto total = static_cast<std::uint32_t>(moves_.size());
    for (std::uint32_t next = 0; next < total; ++next) {
        // moves_[next], ..., moves_[total - 1] have not been browsed in this iteration: draw one of them.
        std::uniform_int_distribution<std::uint32_t> draw(next, total - 1);
        std::swap(moves_[next], moves_[draw(rng)]);
        const std::uint32_t move = moves_[next];
        const int first = static_cast<int>((move >> 16) & 0x7FFFU);
        const int second = static_cast<int>(move & 0xFFFFU);
        ++browsed;
        if ((move & kExchangeFlag) != 0) {
            const int delta = exchangeDelta(first, second);
            if (delta < 0) {
                applyExchange(first, second);
                return delta;
            }
        } else {
            const int delta = twoOptDelta(first, second);
            if (delta < 0) {
                applyTwoOpt(first, second);
                return delta;
            }
        }
    }
    return 0;
}

Result GreedyLocalSearch::run(const Result& initial, std::mt19937& rng, long long* applied_moves,
                              long long* browsed_moves) {
    load(initial.route);
    long long applied = 0;
    long long browsed = 0;
    long long change = 0;
    for (int delta = improve(rng, browsed); delta < 0; delta = improve(rng, browsed)) {
        change += delta;
        ++applied;
    }

    Result result;
    result.route = route_;
    result.route.push_back(route_.front());
    long long objective = 0;
    for (std::size_t index = 0; index + 1 < result.route.size(); ++index) {
        objective += costs_[static_cast<std::size_t>(result.route[index])] +
                     distance(result.route[index], result.route[index + 1]);
    }
    if (objective != initial.total_cost + change) {
        throw std::logic_error("greedy local search: the sum of the move deltas disagrees with the objective");
    }
    result.total_cost = static_cast<int>(objective);
    if (applied_moves != nullptr) {
        *applied_moves = applied;
    }
    if (browsed_moves != nullptr) {
        *browsed_moves = browsed;
    }
    return result;
}
