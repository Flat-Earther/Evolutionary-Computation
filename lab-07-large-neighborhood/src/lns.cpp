#include "lns.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <numeric>
#include <stdexcept>
#include <utility>

namespace {

using Clock = std::chrono::steady_clock;

constexpr int kFewestParts = 3;  // subpaths or regions removed at once
constexpr int kMostParts = 5;

double millisecondsSince(Clock::time_point begin) {
    return std::chrono::duration<double, std::milli>(Clock::now() - begin).count();
}

int randomInt(std::mt19937& rng, int low, int high) {
    return std::uniform_int_distribution<int>(low, high)(rng);
}

std::size_t at(int index) {
    return static_cast<std::size_t>(index);
}

// Divides `total` into `parts` random positive integers, every division being equally likely.
void divideRandomly(int total, int parts, std::mt19937& rng, std::vector<int>& cuts, std::vector<int>& sizes) {
    cuts.assign(1, 0);
    while (static_cast<int>(cuts.size()) < parts) {
        const int cut = randomInt(rng, 1, total - 1);
        if (std::find(cuts.begin(), cuts.end(), cut) == cuts.end()) {
            cuts.push_back(cut);
        }
    }
    cuts.push_back(total);
    std::sort(cuts.begin(), cuts.end());
    sizes.clear();
    for (std::size_t index = 0; index + 1 < cuts.size(); ++index) {
        sizes.push_back(cuts[index + 1] - cuts[index]);
    }
}

}  // namespace

LargeNeighbourhoodSearch::LargeNeighbourhoodSearch(const DistanceMatrix& distances, std::vector<int> node_costs,
                                                   const TSPSolver& solver, MoveListSearch& local_search)
    : distances_(distances),
      costs_(std::move(node_costs)),
      solver_(solver),
      local_search_(local_search),
      repair_(distances, costs_),
      node_count_(distances.size()),
      target_count_(solver.targetCount()),
      current_next_(at(node_count_ + 1), -1),
      contribution_(at(target_count_), 0),
      removed_(at(node_count_), 0),
      next_(at(node_count_ + 1), -1),
      positions_(at(target_count_)) {
    if (target_count_ < 4) {
        throw std::invalid_argument("large neighbourhood search needs at least 4 selected nodes");
    }
    nearest_.reserve(at(node_count_) * at(node_count_ - 1));
    std::vector<int> others;
    for (int node = 0; node < node_count_; ++node) {
        others.clear();
        for (int other = 0; other < node_count_; ++other) {
            if (other != node) {
                others.push_back(other);
            }
        }
        const int* from_node = distances_.row(node);
        std::stable_sort(others.begin(), others.end(),
                         [from_node](int left, int right) { return from_node[left] < from_node[right]; });
        nearest_.insert(nearest_.end(), others.begin(), others.end());
    }
}

LnsRun LargeNeighbourhoodSearch::run(const LnsVariant& variant, double time_limit_ms, std::mt19937& rng) {
    LnsRun run;
    const int count = removedNodes(variant.removed_fraction);
    std::iota(positions_.begin(), positions_.end(), 0);  // a run does not depend on earlier ones
    const auto begin = Clock::now();
    setCurrent(local_search_.run(solver_.randomStartingSolution(rng), MoveListVariant::NewMoves));
    run.trajectory.push_back({millisecondsSince(begin), 0, current_.total_cost});
    while (millisecondsSince(begin) < time_limit_ms) {
        ++run.iterations;
        destroy(variant.destroy, count, rng);
        const int repaired_objective = repair(variant.repair, rng);
        if (rebuiltCurrent(repaired_objective)) {
            ++run.unchanged;
            continue;  // the current solution again (with local search, it is a local optimum already)
        }
        if (variant.local_search) {
            Result candidate = local_search_.run(repairedSolution(repaired_objective), MoveListVariant::NewMoves);
            if (candidate.total_cost >= current_.total_cost) {
                continue;
            }
            setCurrent(std::move(candidate));
        } else {
            if (repaired_objective >= current_.total_cost) {
                continue;
            }
            setCurrent(repairedSolution(repaired_objective));
        }
        ++run.improvements;
        run.trajectory.push_back({millisecondsSince(begin), run.iterations, current_.total_cost});
    }
    run.best = current_;
    run.ms = millisecondsSince(begin);
    return run;
}

DestroyRepairExample LargeNeighbourhoodSearch::demonstrate(const Result& solution, const LnsVariant& variant,
                                                           std::mt19937& rng) {
    setCurrent(solution);
    std::iota(positions_.begin(), positions_.end(), 0);
    destroy(variant.destroy, removedNodes(variant.removed_fraction), rng);
    DestroyRepairExample example;
    for (int position = 0; position < target_count_; ++position) {
        const int node = current_.route[at(position)];
        if (removed_[at(node)]) {
            example.removed.push_back(node);
        }
    }
    example.centres = centres_;
    const int objective = repair(variant.repair, rng);
    example.kept.assign(kept_.begin() + break_after_ + 1, kept_.end());
    example.kept.insert(example.kept.end(), kept_.begin(), kept_.begin() + break_after_ + 1);
    example.repaired = repairedSolution(objective);
    return example;
}

void LargeNeighbourhoodSearch::setCurrent(Result solution) {
    current_ = std::move(solution);
    const std::vector<int>& route = current_.route;
    std::fill(current_next_.begin(), current_next_.end(), -1);
    for (int position = 0; position < target_count_; ++position) {
        const int previous = route[at(position == 0 ? target_count_ - 1 : position - 1)];
        const int node = route[at(position)];
        const int following = route[at(position + 1)];  // the route is closed
        current_next_[at(node)] = following;
        contribution_[at(position)] =
            std::max(1, distances_(previous, node) + distances_(node, following) - distances_(previous, following) +
                            costs_[at(node)]);
    }
}

int LargeNeighbourhoodSearch::removedNodes(double fraction) const {
    const int count = static_cast<int>(std::lround(fraction * target_count_));
    return std::clamp(count, 1, target_count_ - 2);  // the repair starts from at least two nodes
}

void LargeNeighbourhoodSearch::destroy(DestroyOperator destroy_operator, int count, std::mt19937& rng) {
    std::fill(removed_.begin(), removed_.end(), static_cast<char>(0));
    centres_.clear();
    switch (destroy_operator) {
        case DestroyOperator::RandomNodes:
            removeRandomNodes(count, rng);
            break;
        case DestroyOperator::Subpath:
            removeSubpath(count, rng);
            break;
        case DestroyOperator::Subpaths:
            removeSubpaths(count, rng);
            break;
        case DestroyOperator::BadRegions:
            removeBadRegions(count, rng);
            break;
    }
}

void LargeNeighbourhoodSearch::removeRandomNodes(int count, std::mt19937& rng) {
    for (int step = 0; step < count; ++step) {  // the first `count` steps of a random permutation
        std::swap(positions_[at(step)], positions_[at(randomInt(rng, step, target_count_ - 1))]);
        removed_[at(current_.route[at(positions_[at(step)])])] = 1;
    }
}

void LargeNeighbourhoodSearch::removeSubpath(int count, std::mt19937& rng) {
    const int start = randomInt(rng, 0, target_count_ - 1);
    for (int step = 0; step < count; ++step) {
        removed_[at(current_.route[at((start + step) % target_count_)])] = 1;
    }
}

void LargeNeighbourhoodSearch::removeSubpaths(int count, std::mt19937& rng) {
    const int parts = std::min({randomInt(rng, kFewestParts, kMostParts), count, target_count_ - count});
    divideRandomly(count, parts, rng, cuts_, lengths_);
    divideRandomly(target_count_ - count, parts, rng, cuts_, gaps_);
    int position = randomInt(rng, 0, target_count_ - 1);
    for (int part = 0; part < parts; ++part) {
        for (int step = 0; step < lengths_[at(part)]; ++step) {
            removed_[at(current_.route[at(position % target_count_)])] = 1;
            ++position;
        }
        position += gaps_[at(part)];
    }
}

void LargeNeighbourhoodSearch::removeBadRegions(int count, std::mt19937& rng) {
    const int parts = std::min(randomInt(rng, kFewestParts, kMostParts), count);
    int total = std::accumulate(contribution_.begin(), contribution_.end(), 0);  // of the nodes still in the cycle
    int centre = -1;
    for (int part = 0; part < parts; ++part) {
        int left = randomInt(rng, 0, total - 1);
        for (int position = 0; position < target_count_; ++position) {
            const int node = current_.route[at(position)];
            if (removed_[at(node)]) {
                continue;
            }
            left -= contribution_[at(position)];
            if (left < 0) {
                centre = node;
                break;
            }
        }
        const int size = count / parts + (part < count % parts ? 1 : 0);
        centres_.push_back(centre);
        removed_[at(centre)] = 1;
        const int* neighbour = nearest_.data() + static_cast<std::ptrdiff_t>(centre) * (node_count_ - 1);
        for (int found = 1; found < size; ++neighbour) {
            if (current_next_[at(*neighbour)] >= 0 && !removed_[at(*neighbour)]) {
                removed_[at(*neighbour)] = 1;
                ++found;
            }
        }
        total = 0;
        for (int position = 0; position < target_count_; ++position) {
            total += removed_[at(current_.route[at(position)])] ? 0 : contribution_[at(position)];
        }
    }
}

int LargeNeighbourhoodSearch::repair(RepairVersion version, std::mt19937& rng) {
    kept_.clear();
    for (int position = 0; position < target_count_; ++position) {
        const int node = current_.route[at(position)];
        if (!removed_[at(node)]) {
            kept_.push_back(node);
        }
    }
    std::fill(next_.begin(), next_.end(), -1);
    const int kept = static_cast<int>(kept_.size());
    int objective = 0;
    int previous = kept_.back();
    for (const int node : kept_) {
        next_[at(previous)] = node;
        objective += distances_(previous, node) + costs_[at(node)];
        previous = node;
    }
    if (version == RepairVersion::Cycle) {
        break_after_ = kept - 1;
        return objective + repair_.completeCycle(next_, kept_.front(), kept, target_count_);
    }
    break_after_ = randomInt(rng, 0, kept - 1);
    return objective + repair_.completePath(next_, kept_[at(break_after_)], kept, target_count_);
}

// The kept nodes keep their cyclic order and direction, so equal solutions have equal successors.
bool LargeNeighbourhoodSearch::rebuiltCurrent(int objective) const {
    return objective == current_.total_cost && next_ == current_next_;
}

Result LargeNeighbourhoodSearch::repairedSolution(int objective) const {
    Result solution;
    solution.total_cost = objective;
    solution.route.reserve(at(target_count_) + 1);
    const int start = kept_.front();
    int node = start;
    do {
        solution.route.push_back(node);
        node = next_[at(node)];
    } while (node != start);
    solution.route.push_back(start);
    return solution;
}
