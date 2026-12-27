#include "hea.hpp"

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <limits>
#include <stdexcept>
#include <utility>

namespace {

using Clock = std::chrono::steady_clock;

constexpr int kCheckpoints = 10;  // the population is described at every tenth of the time limit
// Local optima drawn in a row as copies of members while the population is filled, before the run gives
// up (only tiny instances have fewer distinct local optima than the population needs).
constexpr int kAttempts = 1000;
constexpr int kSegment = 4;  // nodes replaced by the perturbation of ILS

double millisecondsSince(Clock::time_point begin) {
    return std::chrono::duration<double, std::milli>(Clock::now() - begin).count();
}

int randomInt(std::mt19937& rng, int low, int high) {
    return std::uniform_int_distribution<int>(low, high)(rng);
}

std::size_t at(int index) {
    return static_cast<std::size_t>(index);
}

}  // namespace

HybridEvolutionaryAlgorithm::HybridEvolutionaryAlgorithm(const DistanceMatrix& distances, std::vector<int> node_costs,
                                                         const TSPSolver& solver, MoveListSearch& local_search)
    : distances_(distances),
      costs_(std::move(node_costs)),
      solver_(solver),
      local_search_(local_search),
      repair_(distances, costs_),
      node_count_(distances.size()),
      target_count_(solver.targetCount()),
      selected_(at(node_count_), 0),
      next_(at(node_count_ + 1), -1) {
    if (target_count_ < 4 || target_count_ >= node_count_) {
        throw std::invalid_argument("the hybrid evolutionary algorithm needs 4 to n - 1 selected nodes");
    }
    path_nodes_.reserve(at(target_count_));
    path_starts_.reserve(at(target_count_) + 1);
    order_.reserve(at(target_count_));
    pool_.reserve(at(node_count_));
    open_.reserve(at(target_count_));
    buffer_.reserve(at(target_count_));
}

HeaRun HybridEvolutionaryAlgorithm::run(const HeaVariant& variant, double time_limit_ms, std::mt19937& rng) {
    const int size = variant.population_size;
    if (size < 2) {
        throw std::invalid_argument("the population needs at least 2 members");
    }
    if (variant.recombination == Recombination::Mixed && variant.diversification == Diversification::Mutation) {
        throw std::invalid_argument("operator 3 already perturbs the offspring of operator 2");
    }
    HeaRun run;
    population_.resize(at(size));
    const auto begin = Clock::now();
    fill(0, run, rng);
    const auto cost = [this](int member) { return population_[at(member)].solution.total_cost; };
    int best = 0;
    for (int member = 1; member < size; ++member) {
        best = cost(member) < cost(best) ? member : best;
    }
    run.population_ms = millisecondsSince(begin);
    run.trajectory.push_back({run.population_ms, 0, cost(best)});
    run.population.push_back(describe(run.population_ms, 0));
    int checkpoint = 1;  // the next tenth of the time limit at which the population is described
    while (checkpoint < kCheckpoints && run.population_ms >= time_limit_ms * checkpoint / kCheckpoints) {
        ++checkpoint;
    }
    double last_best_ms = run.population_ms;  // when the best solution was found (Restart)

    for (;;) {
        const double now = millisecondsSince(begin);
        if (now >= time_limit_ms) {
            break;
        }
        if (checkpoint < kCheckpoints && now >= time_limit_ms * checkpoint / kCheckpoints) {
            run.population.push_back(describe(now, run.iterations));
            ++checkpoint;
        }
        if (variant.diversification == Diversification::Restart && now - last_best_ms >= variant.stagnation_ms) {
            std::swap(population_[0], population_[at(best)]);  // the best is kept
            fill(1, run, rng);
            best = 0;
            for (int member = 1; member < size; ++member) {
                best = cost(member) < cost(best) ? member : best;
            }
            if (cost(best) < run.trajectory.back().objective) {
                run.trajectory.push_back({millisecondsSince(begin), run.iterations, cost(best)});
            }
            ++run.restarts;
            last_best_ms = millisecondsSince(begin);
            continue;
        }

        ++run.iterations;
        const int first = randomInt(rng, 0, size - 1);
        int second = randomInt(rng, 0, size - 2);
        second += second >= first ? 1 : 0;
        const Member& first_parent = population_[at(first)];
        const Member& second_parent = population_[at(second)];
        bool first_operator = variant.recombination == Recombination::CommonRandom;
        if (variant.recombination == Recombination::Mixed) {
            first_operator = randomInt(rng, 0, 1) == 0;
        }
        Result child = first_operator ? commonRandom(first_parent, second_parent, rng)
                                      : removeRepair(first_parent, second_parent, rng);
        if (variant.diversification == Diversification::Mutation ||
            (variant.recombination == Recombination::Mixed && !first_operator)) {
            perturb(child, rng);
        }
        if (variant.local_search) {
            child = local_search_.run(child, MoveListVariant::NewMoves);
        }
        run.first_operator += first_operator ? 1 : 0;

        int target = 0;  // the member that the offspring replaces if it is better
        if (variant.diversification == Diversification::Threshold || variant.diversification == Diversification::Crowding) {
            int most_common = -1;
            for (int member = 0; member < size; ++member) {
                const int common = commonEdges(population_[at(member)], child);
                if (common > most_common || (common == most_common && cost(member) > cost(target))) {
                    most_common = common;
                    target = member;
                }
            }
            const bool copy = most_common == target_count_ && sameCycle(population_[at(target)], child);
            if (copy || (variant.diversification == Diversification::Threshold &&
                         most_common >= variant.similarity_threshold)) {
                ++run.copies;
                continue;
            }
            if (variant.diversification == Diversification::Threshold) {
                target = 0;
                for (int member = 1; member < size; ++member) {
                    target = cost(member) > cost(target) ? member : target;
                }
            }
        } else {
            if (isCopy(child, size)) {
                ++run.copies;
                continue;
            }
            for (int member = 1; member < size; ++member) {
                target = cost(member) > cost(target) ? member : target;
            }
        }
        if (child.total_cost >= cost(target)) {
            continue;
        }
        load(population_[at(target)], std::move(child));
        ++run.accepted;
        run.first_operator_accepted += first_operator ? 1 : 0;
        if (target == best || cost(target) < cost(best)) {  // replacing the best (Crowding) improves it
            best = target;
        }
        if (cost(best) < run.trajectory.back().objective) {
            run.trajectory.push_back({millisecondsSince(begin), run.iterations, cost(best)});
            run.first_operator_best += first_operator ? 1 : 0;
            last_best_ms = run.trajectory.back().ms;
        }
    }
    run.ms = millisecondsSince(begin);
    run.population.push_back(describe(run.ms, run.iterations));
    run.best = population_[at(best)].solution;
    return run;
}

Result HybridEvolutionaryAlgorithm::recombine(Recombination recombination, const Result& first, const Result& second,
                                              std::mt19937& rng) {
    for (const Result* parent : {&first, &second}) {
        if (parent->route.size() != at(target_count_) + 1 || parent->route.front() != parent->route.back()) {
            throw std::invalid_argument("a parent is not a closed route of the selected number of nodes");
        }
    }
    load(first_parent_, first);
    load(second_parent_, second);
    if (sameCycle(first_parent_, second)) {
        throw std::invalid_argument("the parents are the same cycle");
    }
    switch (recombination) {
        case Recombination::CommonRandom:
            return commonRandom(first_parent_, second_parent_, rng);
        case Recombination::RemoveRepair:
            return removeRepair(first_parent_, second_parent_, rng);
        case Recombination::Mixed:
            break;
    }
    throw std::invalid_argument("recombine() applies operator 1 or 2");
}

Result HybridEvolutionaryAlgorithm::perturbed(const Result& solution, std::mt19937& rng) {
    if (solution.route.size() != at(target_count_) + 1 || solution.route.front() != solution.route.back()) {
        throw std::invalid_argument("not a closed route of the selected number of nodes");
    }
    Result copy = solution;
    perturb(copy, rng);
    return copy;
}

void HybridEvolutionaryAlgorithm::fill(int from, HeaRun& run, std::mt19937& rng) {
    const int size = static_cast<int>(population_.size());
    for (int filled = from, attempts = 0; filled < size;) {
        Result candidate = local_search_.run(solver_.randomStartingSolution(rng), MoveListVariant::NewMoves);
        if (isCopy(candidate, filled)) {
            ++run.initial_copies;
            if (++attempts == kAttempts) {
                throw std::runtime_error("too few different local optima for the population");
            }
            continue;
        }
        attempts = 0;
        load(population_[at(filled)], std::move(candidate));
        ++filled;
    }
}

void HybridEvolutionaryAlgorithm::load(Member& member, Result solution) const {
    member.next.assign(at(node_count_), -1);
    member.previous.assign(at(node_count_), -1);
    const std::vector<int>& route = solution.route;  // closed
    for (int position = 0; position < target_count_; ++position) {
        const int node = route[at(position)];
        const int following = route[at(position + 1)];
        member.next[at(node)] = following;
        member.previous[at(following)] = node;
    }
    member.solution = std::move(solution);
}

// Both cycles have m edges, so they are the same if every edge of the solution is an edge of the member.
bool HybridEvolutionaryAlgorithm::sameCycle(const Member& member, const Result& solution) const {
    return member.solution.total_cost == solution.total_cost && commonEdges(member, solution) == target_count_;
}

int HybridEvolutionaryAlgorithm::commonEdges(const Member& member, const Result& solution) const {
    int common = 0;
    const std::vector<int>& route = solution.route;
    for (int position = 0; position < target_count_; ++position) {
        const int node = route[at(position)];
        const int following = route[at(position + 1)];
        common += member.next[at(node)] == following || member.previous[at(node)] == following ? 1 : 0;
    }
    return common;
}

bool HybridEvolutionaryAlgorithm::isCopy(const Result& solution, int members) const {
    for (int member = 0; member < members; ++member) {
        if (sameCycle(population_[at(member)], solution)) {
            return true;
        }
    }
    return false;
}

Result HybridEvolutionaryAlgorithm::commonRandom(const Member& first, const Member& second, std::mt19937& rng) {
    const std::vector<int>& route = first.solution.route;
    const auto common_edge = [&second](int tail, int head) {
        return second.next[at(tail)] == head || second.previous[at(tail)] == head;
    };
    // The paths are collected along the first parent, starting after one of its edges that the second parent
    // does not have (it has one, because the parents are different cycles with m edges each).
    int start = -1;
    for (int position = 0; position < target_count_ && start < 0; ++position) {
        if (!common_edge(route[at(position)], route[at(position + 1)])) {
            start = (position + 1) % target_count_;
        }
    }
    if (start < 0) {
        throw std::logic_error("the parents are the same cycle");
    }
    path_nodes_.clear();
    path_starts_.clear();
    int previous = -1;  // the node before `node` in the first parent, if it is common
    for (int step = 0; step < target_count_; ++step) {
        const int node = route[at((start + step) % target_count_)];
        if (second.next[at(node)] < 0) {  // not selected by the second parent
            previous = -1;
            continue;
        }
        if (previous < 0 || !common_edge(previous, node)) {
            path_starts_.push_back(static_cast<int>(path_nodes_.size()));
        }
        path_nodes_.push_back(node);
        previous = node;
    }
    pool_.clear();
    for (int node = 0; node < node_count_; ++node) {
        if (first.next[at(node)] < 0 || second.next[at(node)] < 0) {
            pool_.push_back(node);
        }
    }
    const int random_nodes = target_count_ - static_cast<int>(path_nodes_.size());
    const int pool = static_cast<int>(pool_.size());
    for (int step = 0; step < random_nodes; ++step) {  // the first steps of a random permutation of the pool
        std::swap(pool_[at(step)], pool_[at(randomInt(rng, step, pool - 1))]);
        path_starts_.push_back(static_cast<int>(path_nodes_.size()));
        path_nodes_.push_back(pool_[at(step)]);
    }
    const int paths = static_cast<int>(path_starts_.size());
    path_starts_.push_back(static_cast<int>(path_nodes_.size()));
    order_.resize(at(paths));
    for (int index = 0; index < paths; ++index) {  // a random permutation of the paths
        const int other = randomInt(rng, 0, index);
        order_[at(index)] = order_[at(other)];
        order_[at(other)] = index;
    }
    open_.clear();
    for (const int path : order_) {
        const int path_begin = path_starts_[at(path)];
        const int path_end = path_starts_[at(path + 1)];
        if (path_end - path_begin > 1 && randomInt(rng, 0, 1) == 1) {
            for (int index = path_end - 1; index >= path_begin; --index) {
                open_.push_back(path_nodes_[at(index)]);
            }
        } else {
            open_.insert(open_.end(), path_nodes_.begin() + path_begin, path_nodes_.begin() + path_end);
        }
    }
    return closedRoute(open_);
}

Result HybridEvolutionaryAlgorithm::removeRepair(const Member& first, const Member& second, std::mt19937& rng) {
    const std::vector<int>& route = first.solution.route;
    open_.clear();
    for (int position = 0; position < target_count_; ++position) {
        const int node = route[at(position)];
        if (second.next[at(node)] >= 0) {
            open_.push_back(node);
        }
    }
    if (open_.size() < 2) {  // the repair starts from at least 2 nodes
        open_.assign(route.begin(), route.begin() + 2);
    }
    std::fill(next_.begin(), next_.end(), -1);
    const int kept = static_cast<int>(open_.size());
    int objective = 0;
    int previous = open_.back();
    for (const int node : open_) {
        next_[at(previous)] = node;
        objective += distances_(previous, node) + costs_[at(node)];
        previous = node;
    }
    objective += repair_.completePath(next_, open_[at(randomInt(rng, 0, kept - 1))], kept, target_count_);
    Result child;
    child.total_cost = objective;
    child.route.reserve(at(target_count_) + 1);
    const int start = open_.front();
    int node = start;
    do {
        child.route.push_back(node);
        node = next_[at(node)];
    } while (node != start);
    child.route.push_back(start);
    return child;
}

// The perturbation of ILS in assignment 6. S = A B C D with three distinct random cuts becomes A C B D (no
// segment is reversed), then 4 consecutive positions from a random one get distinct random nodes that were
// not selected.
void HybridEvolutionaryAlgorithm::perturb(Result& solution, std::mt19937& rng) {
    const int m = target_count_;
    const std::vector<int>& route = solution.route;
    int cuts[3];
    do {
        for (int& cut : cuts) {
            cut = randomInt(rng, 1, m - 1);
        }
        std::sort(cuts, cuts + 3);
    } while (cuts[0] == cuts[1] || cuts[1] == cuts[2]);
    buffer_.clear();
    buffer_.insert(buffer_.end(), route.begin(), route.begin() + cuts[0]);            // A
    buffer_.insert(buffer_.end(), route.begin() + cuts[1], route.begin() + cuts[2]);  // C
    buffer_.insert(buffer_.end(), route.begin() + cuts[0], route.begin() + cuts[1]);  // B
    buffer_.insert(buffer_.end(), route.begin() + cuts[2], route.begin() + m);        // D
    std::fill(selected_.begin(), selected_.end(), static_cast<char>(0));
    for (const int node : buffer_) {
        selected_[at(node)] = 1;
    }
    pool_.clear();
    for (int node = 0; node < node_count_; ++node) {
        if (!selected_[at(node)]) {
            pool_.push_back(node);
        }
    }
    const int pool = static_cast<int>(pool_.size());
    const int count = std::min(kSegment, pool);
    const int start = randomInt(rng, 0, m - 1);
    for (int step = 0; step < count; ++step) {
        std::swap(pool_[at(step)], pool_[at(randomInt(rng, step, pool - 1))]);
        buffer_[at((start + step) % m)] = pool_[at(step)];
    }
    solution = closedRoute(buffer_);
}

Result HybridEvolutionaryAlgorithm::closedRoute(const std::vector<int>& open_route) const {
    Result solution;
    solution.route.reserve(open_route.size() + 1);
    solution.route.assign(open_route.begin(), open_route.end());
    solution.route.push_back(open_route.front());
    for (std::size_t index = 0; index + 1 < solution.route.size(); ++index) {
        const int node = solution.route[index];
        solution.total_cost += distances_(node, solution.route[index + 1]) + costs_[at(node)];
    }
    return solution;
}

PopulationPoint HybridEvolutionaryAlgorithm::describe(double ms, long long iterations) const {
    PopulationPoint point;
    point.ms = ms;
    point.iterations = iterations;
    point.best = std::numeric_limits<int>::max();
    point.worst = std::numeric_limits<int>::min();
    const int size = static_cast<int>(population_.size());
    long long total = 0;
    long long edges = 0;
    long long nodes = 0;
    for (int member = 0; member < size; ++member) {
        const Member& one = population_[at(member)];
        point.best = std::min(point.best, one.solution.total_cost);
        point.worst = std::max(point.worst, one.solution.total_cost);
        total += one.solution.total_cost;
        for (int other = member + 1; other < size; ++other) {
            const Member& two = population_[at(other)];
            edges += commonEdges(two, one.solution);
            for (int position = 0; position < target_count_; ++position) {
                nodes += two.next[at(one.solution.route[at(position)])] >= 0 ? 1 : 0;
            }
        }
    }
    const double pairs = static_cast<double>(size) * (size - 1) / 2;
    point.average = static_cast<double>(total) / size;
    point.common_edges = static_cast<double>(edges) / pairs;
    point.common_nodes = static_cast<double>(nodes) / pairs;
    return point;
}
