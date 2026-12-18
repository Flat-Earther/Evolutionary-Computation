#include "distance_matrix.hpp"
#include "greedy_search.hpp"
#include "instance.hpp"
#include "similarity.hpp"
#include "solution_space.hpp"
#include "tsp_solver.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr int kLocalOptima = 1000;  // local optima per instance
// Generator stream of this assignment (assignments 6 and 7 used streams 0-2), so the random starting
// solutions differ from the ones used before.
constexpr unsigned int kStream = 8;

struct Options {
    std::string data_dir;
    unsigned int seed = 20260404U;
    int local_optima = kLocalOptima;
    std::string very_good_dir;  // empty: the results of assignment 6
    std::vector<std::string> instances;
};

struct LocalOptimum {
    Result result;          // closed cycle
    double ms = 0;          // random solution and greedy local search
    long long moves = 0;    // moves applied by the local search
    long long browsed = 0;  // moves browsed (evaluated) by the local search
};

// Similarity of every local optimum, by both measures: to the other local optima on average, to the
// best local optimum and to the very good solution.
struct Similarities {
    std::vector<double> average_edges;
    std::vector<double> average_nodes;
    std::vector<int> best_edges;  // the entry of the best local optimum itself is not used
    std::vector<int> best_nodes;
    std::vector<int> very_good_edges;
    std::vector<int> very_good_nodes;
};

std::mt19937 makeRng(unsigned int seed, unsigned int instance_code, unsigned int stream, int run) {
    std::seed_seq sequence{seed, instance_code, stream, static_cast<unsigned int>(run)};
    return std::mt19937(sequence);
}

std::vector<int> openRoute(const Result& result) {
    return {result.route.begin(), result.route.end() - 1};
}

int objectiveOf(const std::vector<int>& open_route, const DistanceMatrix& distances, const std::vector<int>& costs) {
    int objective = 0;
    for (std::size_t index = 0; index < open_route.size(); ++index) {
        objective += costs[static_cast<std::size_t>(open_route[index])] +
                     distances(open_route[index], open_route[(index + 1) % open_route.size()]);
    }
    return objective;
}

// A reported solution must be a closed cycle of distinct nodes with the reported objective; a local
// optimum must also be one of the (plain) steepest local search, which uses the same neighbourhood.
void checkResult(const Result& result, const DistanceMatrix& distances, const std::vector<int>& costs,
                 const TSPSolver& solver, bool local_optimum, const std::string& what) {
    const std::vector<int>& route = result.route;
    if (route.size() != static_cast<std::size_t>(solver.targetCount() + 1) || route.front() != route.back()) {
        throw std::runtime_error(what + ": invalid route");
    }
    std::vector<char> seen(costs.size(), 0);
    for (std::size_t index = 0; index + 1 < route.size(); ++index) {
        const int node = route[index];
        if (node < 0 || node >= distances.size() || seen[static_cast<std::size_t>(node)]) {
            throw std::runtime_error(what + ": invalid route");
        }
        seen[static_cast<std::size_t>(node)] = 1;
    }
    if (objectiveOf(openRoute(result), distances, costs) != result.total_cost) {
        throw std::logic_error(what + ": wrong objective");
    }
    if (local_optimum && solver.steepestLocalSearch(result, false).route != route) {
        throw std::logic_error(what + ": not a local optimum");
    }
}

// The very good solution: the best solution of ILS (assignment 6), the best method so far.
Result readVeryGoodSolution(const fs::path& path, const DistanceMatrix& distances, const std::vector<int>& costs,
                            const TSPSolver& solver) {
    std::ifstream in(path);
    if (!in) {
        throw std::runtime_error("cannot read the very good solution " + path.string());
    }
    std::vector<int> route;
    for (int node = 0; in >> node;) {
        route.push_back(node);
    }
    if (route.size() == static_cast<std::size_t>(solver.targetCount() + 1) && route.front() == route.back()) {
        route.pop_back();
    }
    if (route.size() != static_cast<std::size_t>(solver.targetCount())) {
        throw std::runtime_error(path.string() + " is not a solution of this instance");
    }
    Result result{route, objectiveOf(route, distances, costs)};
    result.route.push_back(route.front());
    checkResult(result, distances, costs, solver, false, "the very good solution");
    return result;
}

// Two lists describe the same cycle if one is a rotation of the other, possibly reversed.
std::vector<int> canonicalCycle(std::vector<int> cycle) {
    std::rotate(cycle.begin(), std::min_element(cycle.begin(), cycle.end()), cycle.end());
    if (cycle.size() > 2 && cycle.back() < cycle[1]) {
        std::reverse(cycle.begin() + 1, cycle.end());
    }
    return cycle;
}

std::ofstream openOutput(const fs::path& path) {
    std::ofstream out(path);
    if (!out) {
        throw std::runtime_error("cannot write " + path.string());
    }
    return out;
}

std::string joinNodes(const std::vector<int>& nodes) {
    std::ostringstream out;
    for (std::size_t index = 0; index < nodes.size(); ++index) {
        out << (index > 0 ? " " : "") << nodes[index];
    }
    return out.str();
}

Similarities computeSimilarities(const std::vector<LocalOptimum>& optima, std::size_t best, const Result& very_good,
                                 int node_count) {
    const std::size_t count = optima.size();
    std::vector<SolutionProfile> profiles;
    profiles.reserve(count);
    for (const LocalOptimum& optimum : optima) {
        profiles.emplace_back(openRoute(optimum.result), node_count);
    }
    const SolutionProfile reference(openRoute(very_good), node_count);

    std::vector<long long> edge_sums(count, 0);
    std::vector<long long> node_sums(count, 0);
    for (std::size_t first = 0; first < count; ++first) {
        for (std::size_t second = first + 1; second < count; ++second) {
            const int edges = profiles[first].commonEdges(profiles[second]);
            const int nodes = profiles[first].commonNodes(profiles[second]);
            edge_sums[first] += edges;
            edge_sums[second] += edges;
            node_sums[first] += nodes;
            node_sums[second] += nodes;
        }
    }
    Similarities similarities;
    for (std::size_t index = 0; index < count; ++index) {
        const double others = static_cast<double>(count - 1);
        similarities.average_edges.push_back(static_cast<double>(edge_sums[index]) / others);
        similarities.average_nodes.push_back(static_cast<double>(node_sums[index]) / others);
        similarities.best_edges.push_back(profiles[index].commonEdges(profiles[best]));
        similarities.best_nodes.push_back(profiles[index].commonNodes(profiles[best]));
        similarities.very_good_edges.push_back(profiles[index].commonEdges(reference));
        similarities.very_good_nodes.push_back(profiles[index].commonNodes(reference));
    }
    return similarities;
}

// One chart: similarity of the local optima (except `excluded`, if any) to the reference against their
// objective.
struct Chart {
    std::string similarity_to;  // average, best_local_optimum or very_good
    std::string measure;        // edges or nodes
    std::vector<double> objectives;
    std::vector<double> values;
};

template <typename Value>
Chart makeChart(const std::string& similarity_to, const std::string& measure, const std::vector<LocalOptimum>& optima,
                const std::vector<Value>& values, std::size_t excluded) {
    Chart chart{similarity_to, measure, {}, {}};
    for (std::size_t index = 0; index < optima.size(); ++index) {
        if (index != excluded) {
            chart.objectives.push_back(optima[index].result.total_cost);
            chart.values.push_back(static_cast<double>(values[index]));
        }
    }
    return chart;
}

void runInstance(const std::string& instance_name, const Options& options, const fs::path& lab_dir) {
    using Clock = std::chrono::steady_clock;
    const std::string data_path = findDataFile(instance_name, options.data_dir);
    const std::vector<Node> nodes = loadInstance(data_path);
    const DistanceMatrix distances(nodes);
    const std::vector<int> costs = nodeCosts(nodes);
    const TSPSolver solver(distances, costs, 1);  // random solutions and the local-optimum check
    GreedyLocalSearch search(distances, costs);
    const unsigned int instance_code = instance_name == "TSPB" ? 0xB00BU : 0xA11AU;
    const int count = options.local_optima;

    std::cout << "=== " << instance_name << " ===\n"
              << "Loaded " << nodes.size() << " nodes from " << data_path << "; " << solver.targetCount()
              << " selected; " << count << " local optima of the greedy local search (neighbourhood of "
              << search.neighbourhoodSize() << " moves)\n";

    std::vector<LocalOptimum> optima;
    optima.reserve(static_cast<std::size_t>(count));
    for (int run = 0; run < count; ++run) {
        std::mt19937 rng = makeRng(options.seed, instance_code, kStream, run);
        LocalOptimum optimum;
        const auto start = Clock::now();
        const Result initial = solver.randomStartingSolution(rng);
        optimum.result = search.run(initial, rng, &optimum.moves, &optimum.browsed);
        optimum.ms = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
        optima.push_back(optimum);
    }
    SolutionSpace space;
    std::set<std::vector<int>> distinct;
    for (const LocalOptimum& optimum : optima) {
        checkResult(optimum.result, distances, costs, solver, true, "greedy local search");
        space.addSolution(optimum.result);
        distinct.insert(canonicalCycle(openRoute(optimum.result)));
    }

    // The best local optimum (the first one if several have the lowest objective) and the very good solution.
    const auto best = static_cast<std::size_t>(
        std::min_element(optima.begin(), optima.end(), [](const LocalOptimum& lhs, const LocalOptimum& rhs) {
            return lhs.result.total_cost < rhs.result.total_cost;
        }) - optima.begin());
    const fs::path very_good_dir = options.very_good_dir.empty()
                                       ? lab_dir.parent_path() / "lab-06-msls-and-ils" / "evaluation" / "results"
                                       : fs::path(options.very_good_dir);
    const fs::path very_good_path = very_good_dir / (instance_name + "_ils.csv");
    const std::string very_good_source = options.very_good_dir.empty()
                                             ? "lab-06-msls-and-ils/evaluation/results/" + instance_name + "_ils.csv"
                                             : very_good_path.generic_string();
    const Result very_good = readVeryGoodSolution(very_good_path, distances, costs, solver);
    const bool very_good_local_optimum = solver.steepestLocalSearch(very_good, false).route == very_good.route;

    const auto similarity_start = Clock::now();
    const Similarities similarities = computeSimilarities(optima, best, very_good, distances.size());
    const double similarity_ms = std::chrono::duration<double, std::milli>(Clock::now() - similarity_start).count();

    const std::size_t none = optima.size();
    const std::vector<Chart> charts = {
        makeChart("average", "edges", optima, similarities.average_edges, none),
        makeChart("average", "nodes", optima, similarities.average_nodes, none),
        makeChart("best_local_optimum", "edges", optima, similarities.best_edges, best),
        makeChart("best_local_optimum", "nodes", optima, similarities.best_nodes, best),
        makeChart("very_good", "edges", optima, similarities.very_good_edges, none),
        makeChart("very_good", "nodes", optima, similarities.very_good_nodes, none),
    };

    const fs::path evaluation_dir = lab_dir / "evaluation";
    const fs::path results_dir = evaluation_dir / "results";
    const fs::path plots_dir = evaluation_dir / "plots";
    fs::create_directories(results_dir);
    fs::create_directories(plots_dir);

    std::ofstream optima_out = openOutput(evaluation_dir / (instance_name + "_local_optima.csv"));
    optima_out << "run,objective,time_ms,moves,browsed,average_edges,average_nodes,best_edges,best_nodes,"
                  "very_good_edges,very_good_nodes,nodes\n";
    for (std::size_t index = 0; index < optima.size(); ++index) {
        const LocalOptimum& optimum = optima[index];
        optima_out << index << ',' << optimum.result.total_cost << ',' << std::fixed << std::setprecision(4) << optimum.ms
                   << ',' << optimum.moves << ',' << optimum.browsed << ',' << similarities.average_edges[index] << ','
                   << similarities.average_nodes[index] << ',';
        if (index != best) {  // the best local optimum is not compared with itself
            optima_out << similarities.best_edges[index] << ',' << similarities.best_nodes[index];
        } else {
            optima_out << ',';
        }
        optima_out << ',' << similarities.very_good_edges[index] << ',' << similarities.very_good_nodes[index] << ','
                   << joinNodes(openRoute(optimum.result)) << '\n';
    }

    std::ofstream correlations_out = openOutput(evaluation_dir / (instance_name + "_correlations.csv"));
    correlations_out << "similarity_to,measure,points,pearson,average,minimum,maximum\n" << std::fixed;
    std::cout << std::fixed;
    for (const Chart& chart : charts) {
        const double pearson = pearsonCorrelation(chart.objectives, chart.values);
        double sum = 0;
        for (const double value : chart.values) {
            sum += value;
        }
        const double average = sum / static_cast<double>(chart.values.size());
        const double minimum = *std::min_element(chart.values.begin(), chart.values.end());
        const double maximum = *std::max_element(chart.values.begin(), chart.values.end());
        correlations_out << chart.similarity_to << ',' << chart.measure << ',' << chart.values.size() << ','
                         << std::setprecision(6) << pearson << ',' << std::setprecision(4) << average << ',' << minimum
                         << ',' << maximum << '\n';
        std::cout << "  common " << chart.measure << ", similarity to " << chart.similarity_to << ": r = "
                  << std::setprecision(4) << pearson << ", similarity " << std::setprecision(2) << average << " ("
                  << minimum << " - " << maximum << "), " << chart.values.size() << " points\n";
    }

    const Stats stats = space.stats();
    std::vector<double> times;
    std::vector<double> moves;
    double browsed = 0;
    for (const LocalOptimum& optimum : optima) {
        times.push_back(optimum.ms);
        moves.push_back(static_cast<double>(optimum.moves));
        browsed += static_cast<double>(optimum.browsed);
    }
    const auto mean = [](const std::vector<double>& values) {
        double sum = 0;
        for (const double value : values) {
            sum += value;
        }
        return sum / static_cast<double>(values.size());
    };

    std::ofstream stats_out = openOutput(evaluation_dir / (instance_name + "_stats.csv"));
    stats_out << "method_name,min,max,avg,sd\n"
              << std::fixed << std::setprecision(2) << "greedy_ls," << stats.min << ',' << stats.max << ',' << stats.avg
              << ',' << stats.sd << '\n';
    std::ofstream times_out = openOutput(evaluation_dir / (instance_name + "_times.csv"));
    times_out << "method_name,average_ms,minimum_ms,maximum_ms\n"
              << std::fixed << std::setprecision(4) << "greedy_ls," << mean(times) << ','
              << *std::min_element(times.begin(), times.end()) << ',' << *std::max_element(times.begin(), times.end())
              << '\n';

    const SolutionProfile best_profile(openRoute(optima[best].result), distances.size());
    const SolutionProfile very_good_profile(openRoute(very_good), distances.size());
    std::ofstream summary_out = openOutput(evaluation_dir / (instance_name + "_summary.csv"));
    summary_out << "item,value\n"
                << "local_optima," << optima.size() << '\n'
                << "distinct_local_optima," << distinct.size() << '\n'
                << "neighbourhood_size," << search.neighbourhoodSize() << '\n'
                << std::fixed << std::setprecision(2) << "moves_average," << mean(moves) << '\n'
                << "moves_minimum," << *std::min_element(moves.begin(), moves.end()) << '\n'
                << "moves_maximum," << *std::max_element(moves.begin(), moves.end()) << '\n'
                << "browsed_average," << browsed / static_cast<double>(optima.size()) << '\n'
                << "best_run," << best << '\n'
                << "best_objective," << optima[best].result.total_cost << '\n'
                << "very_good_source," << very_good_source << '\n'
                << "very_good_objective," << very_good.total_cost << '\n'
                << "very_good_local_optimum," << (very_good_local_optimum ? 1 : 0) << '\n'
                << "best_very_good_common_edges," << best_profile.commonEdges(very_good_profile) << '\n'
                << "best_very_good_common_nodes," << best_profile.commonNodes(very_good_profile) << '\n'
                << "pairs," << optima.size() * (optima.size() - 1) / 2 << '\n'
                << std::setprecision(1) << "similarity_ms," << similarity_ms << '\n';

    space.writeBestSolutionCsv((results_dir / (instance_name + "_greedy_ls.csv")).string());
    space.writeWorstSolutionCsv((results_dir / (instance_name + "_greedy_ls_worst.csv")).string());
    space.writeSvg((plots_dir / (instance_name + "_greedy_ls.svg")).string(), nodes,
                   instance_name + " greedy local search (best of " + std::to_string(count) + " local optima)");
    space.writeWorstSvg((plots_dir / (instance_name + "_greedy_ls_worst.svg")).string(), nodes,
                        instance_name + " greedy local search (worst of " + std::to_string(count) + " local optima)");
    SolutionSpace reference_space;
    reference_space.addSolution(very_good);
    reference_space.writeBestSolutionCsv((results_dir / (instance_name + "_very_good.csv")).string());
    reference_space.writeSvg((plots_dir / (instance_name + "_very_good.svg")).string(), nodes,
                             instance_name + " very good solution" +
                                 (options.very_good_dir.empty() ? " (best of ILS, assignment 6)" : ""));

    std::cout << std::setprecision(2) << "Greedy local search: min " << stats.min << "  max " << stats.max << "  avg "
              << stats.avg << "  time " << std::setprecision(3) << mean(times) << " ms (" << *std::min_element(times.begin(), times.end())
              << " - " << *std::max_element(times.begin(), times.end()) << "), " << std::setprecision(1) << mean(moves)
              << " moves, " << distinct.size() << " distinct local optima\n"
              << "Best local optimum: run " << best << ", f = " << optima[best].result.total_cost
              << "; very good solution: f = " << very_good.total_cost
              << (very_good_local_optimum ? " (a local optimum)" : " (NOT a local optimum)") << ", common with the best "
              << "local optimum: " << best_profile.commonEdges(very_good_profile) << " edges, "
              << best_profile.commonNodes(very_good_profile) << " nodes\n"
              << "Similarities of " << optima.size() * (optima.size() - 1) / 2 << " pairs computed in " << similarity_ms
              << " ms\n";
}

Options parseOptions(int argc, char** argv) {
    Options options;
    for (int index = 1; index < argc; ++index) {
        const std::string argument = argv[index];
        if (argument == "--data-dir" && index + 1 < argc) {
            options.data_dir = argv[++index];
        } else if (argument == "--seed" && index + 1 < argc) {
            options.seed = static_cast<unsigned int>(std::stoul(argv[++index]));
        } else if (argument == "--local-optima" && index + 1 < argc) {
            options.local_optima = std::stoi(argv[++index]);
        } else if (argument == "--very-good-dir" && index + 1 < argc) {
            options.very_good_dir = argv[++index];
        } else if (argument == "--help") {
            std::cout << "Usage: lab08 [--data-dir DIR] [--seed N] [--local-optima N] [--very-good-dir DIR] [TSPA] [TSPB]\n";
            std::exit(0);
        } else {
            options.instances.push_back(argument);
        }
    }
    if (options.local_optima < 3) {
        throw std::invalid_argument("--local-optima must be at least 3");
    }
    if (options.instances.empty()) {
        options.instances = {"TSPA", "TSPB"};
    }
    return options;
}

fs::path resolveLabDirectory(const char* executable) {
    fs::path resolved = fs::current_path();
    for (fs::path cursor = fs::absolute(executable).parent_path();; cursor = cursor.parent_path()) {
        if (fs::exists(cursor / "src" / "main.cpp") && fs::exists(cursor / "CMakeLists.txt")) {
            resolved = cursor;
            break;
        }
        if (!cursor.has_parent_path() || cursor == cursor.root_path()) {
            break;
        }
    }
    return resolved;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parseOptions(argc, argv);
        const fs::path lab_dir = resolveLabDirectory(argv[0]);
        for (const auto& instance : options.instances) {
            runInstance(instance, options, lab_dir);
        }
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "Error: " << ex.what() << '\n';
        return 1;
    }
}
