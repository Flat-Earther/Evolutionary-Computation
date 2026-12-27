#include "own_method.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdlib>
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

OwnMethod::OwnMethod(const DistanceMatrix& distances, std::vector<int> node_costs, const TSPSolver& solver,
                     MoveListSearch& local_search)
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
        throw std::invalid_argument("the method needs 4 to n - 1 selected nodes");
    }
    path_nodes_.reserve(at(target_count_));
    path_starts_.reserve(at(target_count_) + 1);
    order_.reserve(at(target_count_));
    pool_.reserve(at(node_count_));
    open_.reserve(at(target_count_));
    buffer_.reserve(at(target_count_));
    stack_.reserve(at(node_count_));
    neighbours_.reserve(at(2 * node_count_));
}

OwnRun OwnMethod::run(const OwnVariant& variant, double time_limit_ms, std::mt19937& rng) {
    const int size = variant.population_size;
    if (size < 2) {
        throw std::invalid_argument("the population needs at least 2 members");
    }
    double total = 0;
    for (const double probability : variant.probability) {
        if (probability < 0) {
            throw std::invalid_argument("negative operator probability");
        }
        total += probability;
    }
    if (std::abs(total - 1.0) > 1e-9) {
        throw std::invalid_argument("the operator probabilities must sum to 1");
    }
    if (variant.subpath_min < 1 || variant.subpath_min > variant.subpath_max) {
        throw std::invalid_argument("invalid subpath lengths");
    }
    int last_operator = kOperators - 1;  // the one drawn when rounding leaves the draw above all sums
    while (variant.probability[at(last_operator)] == 0) {
        --last_operator;
    }

    OwnRun run;
    population_.resize(at(size));
    const auto begin = Clock::now();
    double paused = 0;  // spent describing the population
    const auto elapsed = [&begin, &paused]() { return millisecondsSince(begin) - paused; };
    const auto snapshot = [&](double now) {
        const auto start = Clock::now();
        run.population.push_back(describe(now, run.iterations));
        paused += millisecondsSince(start);
    };
    fill(run, rng);
    const auto cost = [this](int member) { return population_[at(member)].solution.total_cost; };
    int best = 0;
    for (int member = 1; member < size; ++member) {
        best = cost(member) < cost(best) ? member : best;
    }
    run.population_ms = elapsed();
    run.trajectory.push_back({run.population_ms, 0, cost(best)});
    snapshot(run.population_ms);
    int checkpoint = 1;  // the next tenth of the time limit at which the population is described
    while (checkpoint < kCheckpoints && run.population_ms >= time_limit_ms * checkpoint / kCheckpoints) {
        ++checkpoint;
    }

    std::uniform_real_distribution<double> uniform(0.0, 1.0);
    for (;;) {
        const double now = elapsed();
        if (now >= time_limit_ms) {
            break;
        }
        if (checkpoint < kCheckpoints && now >= time_limit_ms * checkpoint / kCheckpoints) {
            snapshot(now);
            ++checkpoint;
        }

        ++run.iterations;
        const int first = randomInt(rng, 0, size - 1);
        int second = randomInt(rng, 0, size - 2);
        second += second >= first ? 1 : 0;
        const double draw = uniform(rng);
        int op = 0;
        for (double sum = variant.probability[0]; op < last_operator && draw >= sum; sum += variant.probability[at(op)]) {
            ++op;
        }
        OperatorStats& stats = run.operators[at(op)];
        ++stats.offspring;
        bool improved = false;
        Result child = make(static_cast<Operator>(op), population_[at(first)], population_[at(second)], rng, variant,
                            improved, run.partition);
        const bool partition_child = improved;  // only the partition crossover sets it
        const int before = child.total_cost;
        child = local_search_.run(child, MoveListVariant::NewMoves);
        if (partition_child && child.total_cost == before) {
            ++run.partition.unchanged;
        }
        if (isCopy(child, size)) {
            ++run.copies;
            ++stats.copies;
            run.partition.copies += partition_child ? 1 : 0;
            continue;
        }
        int target = 0;  // the worst member
        for (int member = 1; member < size; ++member) {
            target = cost(member) > cost(target) ? member : target;
        }
        if (child.total_cost >= cost(target)) {
            continue;
        }
        load(population_[at(target)], std::move(child));
        ++run.accepted;
        ++stats.accepted;
        run.partition.accepted += partition_child ? 1 : 0;
        if (target == best || cost(target) < cost(best)) {
            best = target;
        }
        if (cost(best) < run.trajectory.back().objective) {
            run.trajectory.push_back({elapsed(), run.iterations, cost(best)});
            ++stats.best;
            run.partition.best += partition_child ? 1 : 0;
        }
    }
    run.ms = elapsed();
    snapshot(run.ms);
    run.best = population_[at(best)].solution;
    return run;
}

Result OwnMethod::make(Operator op, const Member& first, const Member& second, std::mt19937& rng,
                       const OwnVariant& variant, bool& partition_improved, PartitionStats& stats) {
    switch (op) {
        case Operator::CommonRandom:
            return commonRandom(first, second, rng);
        case Operator::SubpathRepair:
            return subpathRepair(first, second, rng, randomInt(rng, variant.subpath_min, variant.subpath_max));
        case Operator::Partition: {
            Result child;
            partition_improved = partition(first, second, child, stats, nullptr);
            if (partition_improved) {
                return child;
            }
            if (variant.fallback == Operator::Partition) {
                throw std::invalid_argument("the partition crossover cannot be its own fallback");
            }
            return make(variant.fallback, first, second, rng, variant, partition_improved, stats);
        }
        case Operator::MutatedRepair: {
            Result child = subpathRepair(first, second, rng, 0);
            perturb(child, rng);
            return child;
        }
    }
    throw std::invalid_argument("unknown operator");
}

Result OwnMethod::recombine(Operator op, const Result& first, const Result& second, std::mt19937& rng, bool* improved,
                            PartitionLabels* labels, int subpath) {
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
    switch (op) {
        case Operator::CommonRandom:
            return commonRandom(first_parent_, second_parent_, rng);
        case Operator::SubpathRepair:
            return subpathRepair(first_parent_, second_parent_, rng, subpath >= 0 ? subpath : randomInt(rng, 2, 10));
        case Operator::Partition: {
            PartitionStats stats;
            Result child;
            const bool better = partition(first_parent_, second_parent_, child, stats, labels);
            if (improved != nullptr) {
                *improved = better;
            }
            return better ? child : first;
        }
        case Operator::MutatedRepair: {
            Result child = subpathRepair(first_parent_, second_parent_, rng, 0);
            perturb(child, rng);
            return child;
        }
    }
    throw std::invalid_argument("unknown operator");
}

std::vector<Result> OwnMethod::populationSolutions() const {
    std::vector<Result> solutions;
    for (const Member& member : population_) {
        solutions.push_back(member.solution);
    }
    return solutions;
}

void OwnMethod::fill(OwnRun& run, std::mt19937& rng) {
    const int size = static_cast<int>(population_.size());
    for (int filled = 0, attempts = 0; filled < size;) {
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

void OwnMethod::load(Member& member, Result solution) const {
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
bool OwnMethod::sameCycle(const Member& member, const Result& solution) const {
    return member.solution.total_cost == solution.total_cost && commonEdges(member, solution) == target_count_;
}

int OwnMethod::commonEdges(const Member& member, const Result& solution) const {
    int common = 0;
    const std::vector<int>& route = solution.route;
    for (int position = 0; position < target_count_; ++position) {
        const int node = route[at(position)];
        const int following = route[at(position + 1)];
        common += member.next[at(node)] == following || member.previous[at(node)] == following ? 1 : 0;
    }
    return common;
}

bool OwnMethod::isCopy(const Result& solution, int members) const {
    for (int member = 0; member < members; ++member) {
        if (sameCycle(population_[at(member)], solution)) {
            return true;
        }
    }
    return false;
}

Result OwnMethod::commonRandom(const Member& first, const Member& second, std::mt19937& rng) {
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

Result OwnMethod::subpathRepair(const Member& first, const Member& second, std::mt19937& rng, int subpath) {
    const std::vector<int>& route = first.solution.route;
    open_.clear();
    for (int position = 0; position < target_count_; ++position) {
        const int node = route[at(position)];
        if (second.next[at(node)] >= 0) {
            open_.push_back(node);
        }
    }
    const int common = static_cast<int>(open_.size());
    if (subpath > 0 && common > subpath + 2) {
        // The subpath ends before a random kept node: rotate it to the end of the kept nodes and drop it.
        std::rotate(open_.begin(), open_.begin() + randomInt(rng, 0, common - 1), open_.end());
        open_.resize(at(common - subpath));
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

// Partition crossover for the problem with node selection. A node of the difference graph has an edge of a
// or b that is not common; its connected components are found by depth-first search. The common edges that
// leave a component are edges of both parents, and no other edge leaves it; if there are exactly two, each
// parent enters the component once and leaves it once, so its nodes in the component form one path between
// the same two nodes, and the path of b can replace the path of a. Taking a component from b changes the
// number of nodes by |b in C| - |a in C| and the objective by (edges and costs of b in C) - (those of a);
// the subset of feasible components with no change of the number of nodes and the lowest change of the
// objective is found by dynamic programming over the number of nodes.
bool OwnMethod::partition(const Member& a, const Member& b, Result& child, PartitionStats& stats,
                          PartitionLabels* labels) {
    ++stats.calls;
    const int n = node_count_;
    const auto in_a = [&a](int v) { return a.next[at(v)] >= 0; };
    const auto in_b = [&b](int v) { return b.next[at(v)] >= 0; };
    const auto common = [&](int u, int v) {
        return in_a(u) && in_b(u) && (a.next[at(u)] == v || a.previous[at(u)] == v) &&
               (b.next[at(u)] == v || b.previous[at(u)] == v);
    };
    component_.assign(at(n), -1);
    int components = 0;
    for (int v = 0; v < n; ++v) {
        if (component_[at(v)] >= 0 || (!in_a(v) && !in_b(v))) {
            continue;
        }
        const int around[4] = {a.next[at(v)], a.previous[at(v)], b.next[at(v)], b.previous[at(v)]};
        bool different = false;
        for (const int w : around) {
            different = different || (w >= 0 && !common(v, w));
        }
        if (!different) {
            continue;
        }
        component_[at(v)] = components;
        stack_.assign(1, v);
        while (!stack_.empty()) {
            const int u = stack_.back();
            stack_.pop_back();
            const int next_to[4] = {a.next[at(u)], a.previous[at(u)], b.next[at(u)], b.previous[at(u)]};
            for (const int w : next_to) {
                if (w >= 0 && component_[at(w)] < 0 && !common(u, w)) {
                    component_[at(w)] = components;
                    stack_.push_back(w);
                }
            }
        }
        ++components;
    }
    stats.components += components;
    if (labels != nullptr) {
        labels->component = component_;
        labels->feasible.assign(at(components), 0);
        labels->taken.assign(at(components), 0);
    }
    if (components == 0) {
        return false;
    }
    crossing_.assign(at(components), 0);
    count_change_.assign(at(components), 0);
    cost_change_.assign(at(components), 0);  // edges inside a component are counted from both ends
    for (int v = 0; v < n; ++v) {
        const int c = component_[at(v)];
        if (c < 0) {
            continue;
        }
        if (in_a(v)) {
            --count_change_[at(c)];
            cost_change_[at(c)] -= 2 * costs_[at(v)];
            for (const int w : {a.next[at(v)], a.previous[at(v)]}) {
                if (component_[at(w)] == c) {
                    cost_change_[at(c)] -= distances_(v, w);
                } else {
                    ++crossing_[at(c)];  // a common edge leaving the component
                }
            }
        }
        if (in_b(v)) {
            ++count_change_[at(c)];
            cost_change_[at(c)] += 2 * costs_[at(v)];
            for (const int w : {b.next[at(v)], b.previous[at(v)]}) {
                if (component_[at(w)] == c) {
                    cost_change_[at(c)] += distances_(v, w);
                }
            }
        }
    }
    feasible_.clear();
    int span = 0;  // the largest possible change of the number of nodes
    for (int c = 0; c < components; ++c) {
        if (crossing_[at(c)] != 2) {
            continue;
        }
        cost_change_[at(c)] /= 2;
        feasible_.push_back(c);
        span += std::abs(count_change_[at(c)]);
        if (labels != nullptr) {
            labels->feasible[at(c)] = 1;
        }
    }
    stats.feasible += static_cast<long long>(feasible_.size());
    if (feasible_.empty()) {
        return false;
    }
    // table_[i][offset]: the lowest change of the objective with the first i feasible components decided and
    // the number of nodes changed by offset - span.
    const int width = 2 * span + 1;
    const int count = static_cast<int>(feasible_.size());
    constexpr int kUnreachable = std::numeric_limits<int>::max() / 2;
    table_.assign(at((count + 1) * width), kUnreachable);
    choice_.assign(at((count + 1) * width), 0);
    table_[at(span)] = 0;
    for (int i = 0; i < count; ++i) {
        const int c = feasible_[at(i)];
        for (int offset = 0; offset < width; ++offset) {
            const int value = table_[at(i * width + offset)];
            if (value == kUnreachable) {
                continue;
            }
            const std::size_t keep = at((i + 1) * width + offset);
            if (value < table_[keep]) {
                table_[keep] = value;
                choice_[keep] = 0;
            }
            const int moved = offset + count_change_[at(c)];
            if (moved >= 0 && moved < width) {
                const std::size_t take = at((i + 1) * width + moved);
                if (value + cost_change_[at(c)] < table_[take]) {
                    table_[take] = value + cost_change_[at(c)];
                    choice_[take] = 1;
                }
            }
        }
    }
    const int change = table_[at(count * width + span)];
    if (change >= 0) {
        return false;  // no choice is better than a
    }
    taken_.assign(at(components), 0);
    for (int i = count, offset = span; i > 0; --i) {
        const int c = feasible_[at(i - 1)];
        if (choice_[at(i * width + offset)] != 0) {
            taken_[at(c)] = 1;
            offset -= count_change_[at(c)];
            ++stats.taken;
            if (labels != nullptr) {
                labels->taken[at(c)] = 1;
            }
        }
    }
    // The offspring: the neighbours of every node in a, and in b for the nodes of the components taken from b.
    neighbours_.assign(at(2 * n), -1);
    for (int v = 0; v < n; ++v) {
        const int c = component_[at(v)];
        const Member& source = c >= 0 && taken_[at(c)] != 0 ? b : a;
        if (source.next[at(v)] >= 0) {
            neighbours_[at(2 * v)] = source.next[at(v)];
            neighbours_[at(2 * v + 1)] = source.previous[at(v)];
        }
    }
    open_.clear();
    const int start = a.solution.route.front();  // a common path or a component kept from a contains it...
    int first_node = start;
    if (neighbours_[at(2 * first_node)] < 0) {  // ... unless it is in a component taken from b
        first_node = -1;
        for (int v = 0; v < n && first_node < 0; ++v) {
            first_node = neighbours_[at(2 * v)] >= 0 ? v : -1;
        }
    }
    int previous = -1;
    int node = first_node;
    do {
        open_.push_back(node);
        const int following =
            neighbours_[at(2 * node)] != previous ? neighbours_[at(2 * node)] : neighbours_[at(2 * node + 1)];
        previous = node;
        node = following;
    } while (node != first_node && static_cast<int>(open_.size()) <= target_count_);
    if (node != first_node || static_cast<int>(open_.size()) != target_count_) {
        throw std::logic_error("the partition crossover built an invalid cycle");
    }
    child = closedRoute(open_);
    if (child.total_cost != a.solution.total_cost + change) {
        throw std::logic_error("the partition crossover predicted a wrong objective");
    }
    ++stats.improved;
    return true;
}

// The perturbation of ILS in assignment 6. S = A B C D with three distinct random cuts becomes A C B D (no
// segment is reversed), then 4 consecutive positions from a random one get distinct random nodes that were
// not selected.
void OwnMethod::perturb(Result& solution, std::mt19937& rng) {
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

Result OwnMethod::closedRoute(const std::vector<int>& open_route) const {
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

PopulationPoint OwnMethod::describe(double ms, long long iterations) const {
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
