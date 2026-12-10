#include "distance_matrix.hpp"
#include "instance.hpp"
#include "lm_search.hpp"
#include "lns.hpp"
#include "solution_space.hpp"
#include "tsp_solver.hpp"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr int kRuns = 20;  // runs of every version of LNS per instance
// Generator stream of ILS in assignment 6: with the same seed, every version of LNS starts from the
// same 20 random solutions as ILS did.
constexpr unsigned int kStream = 2;

struct Options {
    std::string data_dir;
    unsigned int seed = 20260404U;
    double time_limit_ms = 0;  // 0: the average running time of MSLS in assignment 6
    bool experiments = false;
    std::vector<std::string> instances;
};

// The six versions of the assignment and the two with the optional heuristic destroy operator.
std::vector<LnsVariant> mainVariants() {
    std::vector<LnsVariant> variants;
    for (const bool local_search : {true, false}) {
        const std::string id_suffix = local_search ? "_ls" : "";
        const std::string label_suffix = local_search ? ", with local search" : ", without local search";
        variants.push_back({"lns_nodes" + id_suffix, "LNS, random nodes" + label_suffix,
                            DestroyOperator::RandomNodes, local_search});
        variants.push_back({"lns_subpath" + id_suffix, "LNS, one subpath" + label_suffix,
                            DestroyOperator::Subpath, local_search});
        variants.push_back({"lns_subpaths" + id_suffix, "LNS, 3-5 subpaths" + label_suffix,
                            DestroyOperator::Subpaths, local_search});
        variants.push_back({"lns_regions" + id_suffix, "LNS, regions around bad nodes" + label_suffix,
                            DestroyOperator::BadRegions, local_search});
    }
    return variants;
}

// Additional experiments (--experiments): the cycle version of the repair heuristic, and other
// fractions of removed nodes.
std::vector<LnsVariant> experimentVariants() {
    std::vector<LnsVariant> variants;
    for (LnsVariant variant : mainVariants()) {
        variant.repair = RepairVersion::Cycle;
        variants.push_back(variant);
    }
    for (const double fraction : {0.1, 0.2, 0.4, 0.5}) {
        for (LnsVariant variant : mainVariants()) {
            variant.removed_fraction = fraction;
            variants.push_back(variant);
        }
    }
    return variants;
}

std::mt19937 makeRng(unsigned int seed, unsigned int instance_code, unsigned int stream, int run) {
    std::seed_seq sequence{seed, instance_code, stream, static_cast<unsigned int>(run)};
    return std::mt19937(sequence);
}

struct Series {
    LnsVariant variant;
    SolutionSpace space;
    std::vector<LnsRun> runs;

    std::vector<double> collect(double (*value)(const LnsRun&)) const {
        std::vector<double> values;
        for (const LnsRun& run : runs) {
            values.push_back(value(run));
        }
        return values;
    }
};

double average(const std::vector<double>& values) {
    double sum = 0;
    for (const double value : values) {
        sum += value;
    }
    return sum / static_cast<double>(values.size());
}

double minimum(const std::vector<double>& values) {
    return *std::min_element(values.begin(), values.end());
}

double maximum(const std::vector<double>& values) {
    return *std::max_element(values.begin(), values.end());
}

double runMilliseconds(const LnsRun& run) { return run.ms; }
double runIterations(const LnsRun& run) { return static_cast<double>(run.iterations); }
double runImprovements(const LnsRun& run) { return static_cast<double>(run.improvements); }
double runUnchanged(const LnsRun& run) { return static_cast<double>(run.unchanged); }

// Every reported solution must be a closed cycle of distinct nodes with the reported objective; with
// local search it must also be a local optimum of the (plain) steepest local search.
void checkResult(const Result& result, const DistanceMatrix& distances, const std::vector<int>& costs,
                 const TSPSolver& solver, bool local_optimum, const std::string& what) {
    const std::vector<int>& route = result.route;
    if (route.size() != static_cast<std::size_t>(solver.targetCount() + 1) || route.front() != route.back()) {
        throw std::runtime_error(what + " produced an invalid route");
    }
    std::vector<char> seen(costs.size(), 0);
    int objective = 0;
    for (std::size_t index = 0; index + 1 < route.size(); ++index) {
        const int node = route[index];
        if (node < 0 || node >= distances.size() || seen[static_cast<std::size_t>(node)]) {
            throw std::runtime_error(what + " produced an invalid route");
        }
        seen[static_cast<std::size_t>(node)] = 1;
        objective += costs[static_cast<std::size_t>(node)] + distances(node, route[index + 1]);
    }
    if (objective != result.total_cost) {
        throw std::logic_error(what + " reported a wrong objective");
    }
    if (local_optimum && solver.steepestLocalSearch(result, false).route != route) {
        throw std::logic_error(what + " did not end in a local optimum");
    }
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

// Average running time of MSLS on the instance, from the evaluation of assignment 6.
double mslsMilliseconds(const std::string& instance_name, const fs::path& lab_dir) {
    const fs::path path = lab_dir.parent_path() / "lab-06-msls-and-ils" / "evaluation" / (instance_name + "_times.csv");
    std::ifstream in(path);
    std::string line;
    while (std::getline(in, line)) {
        std::istringstream fields(line);
        std::string method;
        std::string average_ms;
        if (std::getline(fields, method, ',') && std::getline(fields, average_ms, ',') && method == "msls") {
            return std::stod(average_ms);
        }
    }
    throw std::runtime_error("no running time of MSLS in " + path.string() + " (use --time-limit MS)");
}

// Runs every variant kRuns times. The variants take turns (run 0 of all variants, then run 1, ...), so a
// change of the processor clock affects all of them alike.
std::vector<Series> runVariants(const std::vector<LnsVariant>& variants, LargeNeighbourhoodSearch& search,
                                double time_limit_ms, unsigned int seed, unsigned int instance_code) {
    std::vector<Series> all;
    for (const LnsVariant& variant : variants) {
        all.push_back({variant, {}, {}});
    }
    for (int run = 0; run < kRuns; ++run) {
        for (Series& series : all) {
            std::mt19937 rng = makeRng(seed, instance_code, kStream, run);
            series.runs.push_back(search.run(series.variant, time_limit_ms, rng));
        }
    }
    for (Series& series : all) {
        for (const LnsRun& run : series.runs) {
            series.space.addSolution(run.best);
        }
    }
    return all;
}

void runInstance(const std::string& instance_name, const Options& options, const fs::path& lab_dir) {
    const std::string data_path = findDataFile(instance_name, options.data_dir);
    const std::vector<Node> nodes = loadInstance(data_path);
    const DistanceMatrix distances(nodes);
    const std::vector<int> costs = nodeCosts(nodes);
    const TSPSolver solver(distances, costs, 1);  // random solutions and the local-optimum check
    MoveListSearch local_search(distances, costs);
    LargeNeighbourhoodSearch search(distances, costs, solver, local_search);
    const unsigned int instance_code = instance_name == "TSPB" ? 0xB00BU : 0xA11AU;
    const double time_limit_ms =
        options.time_limit_ms > 0 ? options.time_limit_ms : mslsMilliseconds(instance_name, lab_dir);

    std::cout << "=== " << instance_name << " ===\n"
              << "Loaded " << nodes.size() << " nodes from " << data_path << "; " << solver.targetCount()
              << " selected; " << kRuns << " runs of every version, time limit " << time_limit_ms << " ms\n";

    const std::vector<Series> all =
        runVariants(mainVariants(), search, time_limit_ms, options.seed, instance_code);

    const fs::path evaluation_dir = lab_dir / "evaluation";
    const fs::path results_dir = evaluation_dir / "results";
    const fs::path plots_dir = evaluation_dir / "plots";
    fs::create_directories(results_dir);
    fs::create_directories(plots_dir);

    std::ofstream stats_out = openOutput(evaluation_dir / (instance_name + "_stats.csv"));
    stats_out << "method_name,min,max,avg,sd\n" << std::fixed << std::setprecision(2);
    std::ofstream times_out = openOutput(evaluation_dir / (instance_name + "_times.csv"));
    times_out << "method_name,average_ms,minimum_ms,maximum_ms,time_limit_ms\n" << std::fixed << std::setprecision(4);
    std::ofstream iterations_out = openOutput(evaluation_dir / (instance_name + "_iterations.csv"));
    iterations_out << "method_name,average,minimum,maximum,improvements_average,unchanged_average\n"
                   << std::fixed << std::setprecision(2);
    std::ofstream runs_out = openOutput(evaluation_dir / (instance_name + "_runs.csv"));
    runs_out << "method_name,run,objective,time_ms,iterations,improvements,unchanged\n"
             << std::fixed << std::setprecision(4);
    std::ofstream trajectory_out = openOutput(evaluation_dir / (instance_name + "_trajectory.csv"));
    trajectory_out << "method_name,run,event,ms,iterations,objective\n" << std::fixed << std::setprecision(4);

    for (const Series& series : all) {
        const LnsVariant& variant = series.variant;
        for (const LnsRun& run : series.runs) {
            checkResult(run.best, distances, costs, solver, variant.local_search, variant.label);
        }
        const Stats stats = series.space.stats();
        const std::vector<double> times = series.collect(runMilliseconds);
        const std::vector<double> iterations = series.collect(runIterations);
        stats_out << variant.id << ',' << stats.min << ',' << stats.max << ',' << stats.avg << ',' << stats.sd << '\n';
        times_out << variant.id << ',' << average(times) << ',' << minimum(times) << ',' << maximum(times) << ','
                  << time_limit_ms << '\n';
        iterations_out << variant.id << ',' << average(iterations) << ',' << minimum(iterations) << ','
                       << maximum(iterations) << ',' << average(series.collect(runImprovements)) << ','
                       << average(series.collect(runUnchanged)) << '\n';
        for (std::size_t index = 0; index < series.runs.size(); ++index) {
            const LnsRun& run = series.runs[index];
            runs_out << variant.id << ',' << index << ',' << run.best.total_cost << ',' << run.ms << ','
                     << run.iterations << ',' << run.improvements << ',' << run.unchanged << '\n';
            for (std::size_t point = 0; point < run.trajectory.size(); ++point) {
                trajectory_out << variant.id << ',' << index << ',' << (point == 0 ? "start" : "improvement") << ','
                               << run.trajectory[point].ms << ',' << run.trajectory[point].iterations << ','
                               << run.trajectory[point].objective << '\n';
            }
            trajectory_out << variant.id << ',' << index << ",end," << run.ms << ',' << run.iterations << ','
                           << run.best.total_cost << '\n';
        }
        series.space.writeBestSolutionCsv((results_dir / (instance_name + "_" + variant.id + ".csv")).string());
        series.space.writeWorstSolutionCsv((results_dir / (instance_name + "_" + variant.id + "_worst.csv")).string());
        series.space.writeSvg((plots_dir / (instance_name + "_" + variant.id + ".svg")).string(), nodes,
                              instance_name + " " + variant.label);
        series.space.writeWorstSvg((plots_dir / (instance_name + "_" + variant.id + "_worst.svg")).string(), nodes,
                                   instance_name + " " + variant.label + " (worst)");
        std::cout << "*** " << variant.label << " ***\nMin: " << stats.min << "  Max: " << stats.max
                  << "  Avg: " << stats.avg << "  iterations " << average(iterations) << " (" << minimum(iterations)
                  << " - " << maximum(iterations) << ")\nBest route: " << joinNodes(series.space.bestSolution().route)
                  << '\n';
    }

    // Every destroy operator and the repair applied once to the same solution (for the report).
    std::ofstream example_out = openOutput(evaluation_dir / (instance_name + "_operators_example.csv"));
    example_out << "destroy,item,objective,nodes\n";
    std::mt19937 example_rng = makeRng(options.seed, instance_code, 1000, 0);
    const Result example = local_search.run(solver.randomStartingSolution(example_rng), MoveListVariant::NewMoves);
    example_out << ",current," << example.total_cost << ',' << joinNodes(example.route) << '\n';
    for (const Series& series : all) {
        if (!series.variant.local_search) {
            const DestroyRepairExample shown = search.demonstrate(example, series.variant, example_rng);
            checkResult(shown.repaired, distances, costs, solver, false, "destroy and repair");
            if (!shown.centres.empty()) {
                example_out << series.variant.id << ",centres,," << joinNodes(shown.centres) << '\n';
            }
            example_out << series.variant.id << ",removed,," << joinNodes(shown.removed) << '\n'
                        << series.variant.id << ",kept,," << joinNodes(shown.kept) << '\n'
                        << series.variant.id << ",repaired," << shown.repaired.total_cost << ','
                        << joinNodes(shown.repaired.route) << '\n';
        }
    }

    if (!options.experiments) {
        return;
    }
    const std::vector<Series> extra =
        runVariants(experimentVariants(), search, time_limit_ms, options.seed, instance_code);
    std::ofstream experiments_out = openOutput(evaluation_dir / (instance_name + "_experiments.csv"));
    experiments_out << "method_name,repair,removed_percent,min,max,avg,sd,iterations_average\n"
                    << std::fixed << std::setprecision(2);
    const auto write_experiment = [&](const Series& series) {
        const LnsVariant& variant = series.variant;
        for (const LnsRun& run : series.runs) {
            checkResult(run.best, distances, costs, solver, variant.local_search, variant.label);
        }
        const Stats stats = series.space.stats();
        const std::string repair = variant.repair == RepairVersion::Path ? "path" : "cycle";
        const long percent = std::lround(100 * variant.removed_fraction);
        experiments_out << variant.id << ',' << repair << ',' << percent << ',' << stats.min << ',' << stats.max << ','
                        << stats.avg << ',' << stats.sd << ',' << average(series.collect(runIterations)) << '\n';
        std::cout << "  " << variant.id << ", " << repair << " repair, " << percent << "% removed: avg " << stats.avg
                  << " (" << stats.min << " - " << stats.max << ")\n";
    };
    for (const Series& series : all) {  // the main series belongs to both experiments
        write_experiment(series);
    }
    for (const Series& series : extra) {
        write_experiment(series);
    }
}

Options parseOptions(int argc, char** argv) {
    Options options;
    for (int index = 1; index < argc; ++index) {
        const std::string argument = argv[index];
        if (argument == "--data-dir" && index + 1 < argc) {
            options.data_dir = argv[++index];
        } else if (argument == "--seed" && index + 1 < argc) {
            options.seed = static_cast<unsigned int>(std::stoul(argv[++index]));
        } else if (argument == "--time-limit" && index + 1 < argc) {
            options.time_limit_ms = std::stod(argv[++index]);
        } else if (argument == "--experiments") {
            options.experiments = true;
        } else if (argument == "--help") {
            std::cout << "Usage: lab07 [--data-dir DIR] [--seed N] [--time-limit MS] [--experiments] [TSPA] [TSPB]\n";
            std::exit(0);
        } else {
            options.instances.push_back(argument);
        }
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
