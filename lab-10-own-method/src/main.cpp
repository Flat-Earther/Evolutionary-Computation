#include "distance_matrix.hpp"
#include "instance.hpp"
#include "lm_search.hpp"
#include "own_method.hpp"
#include "solution_space.hpp"
#include "tsp_solver.hpp"

#include <algorithm>
#include <array>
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
#include <tuple>
#include <utility>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr int kRuns = 20;            // runs of the method per instance, as for the methods before
constexpr int kExperimentRuns = 50;  // runs of every version compared in the additional experiments
constexpr int kLongRuns = 10;        // runs with a longer time limit (additional experiments)
constexpr double kLongFactor = 20;   // ... of this many time limits
// Generator streams of this assignment (assignments 6-9 used streams 0-2, 8, 9 and 1000).
constexpr unsigned int kStream = 10;
constexpr unsigned int kExperimentStream = 11;
constexpr unsigned int kLongStream = 12;
constexpr unsigned int kExampleStream = 1010;
// The operator example takes two members of the population after this fraction of the time limit, when
// the population has partly converged and the parents share many edges.
constexpr double kExampleFraction = 0.5;
constexpr int kExampleMaxComponents = 8;  // ... with a difference graph of at most this many components

const std::array<const char*, kOperators> kOperatorNames = {"common_random", "subpath_repair", "partition",
                                                           "mutated_repair"};

struct Options {
    std::string data_dir;
    unsigned int seed = 20260404U;
    double time_limit_ms = 0;  // 0: the average running time of MSLS in assignment 6
    bool experiments = false;
    std::vector<std::string> instances;
};

OwnVariant makeVariant(std::string id, std::string label, int population_size,
                       std::array<double, kOperators> probability) {
    OwnVariant variant;
    variant.id = std::move(id);
    variant.label = std::move(label);
    variant.population_size = population_size;
    variant.probability = probability;
    return variant;
}

// The proposed method: population 60, operator 1 with probability 0.4, SubpathRepair 0.3, the partition
// crossover 0.3 (SubpathRepair when it finds nothing better than the first parent).
OwnVariant ownMethod() {
    return makeVariant("own", "Own method", 60, {0.4, 0.3, 0.3, 0.0});
}

// Additional experiments (--experiments): the steps from the operator 3 of assignment 9 to the method, and
// the method without one of its parts.
std::vector<OwnVariant> experimentVariants() {
    return {
        makeVariant("hea_op3_p20", "HEA of assignment 9, operator 3, population 20", 20, {0.5, 0.0, 0.0, 0.5}),
        makeVariant("hea_op3_p60", "HEA of assignment 9, operator 3, population 60", 60, {0.5, 0.0, 0.0, 0.5}),
        makeVariant("op1_subpath_p60", "Operator 1 and SubpathRepair, population 60", 60, {0.5, 0.5, 0.0, 0.0}),
        ownMethod(),
        makeVariant("own_p20", "Own method, population 20", 20, {0.4, 0.3, 0.3, 0.0}),
        makeVariant("own_no_op1", "Own method without operator 1", 60, {0.0, 0.5, 0.5, 0.0}),
    };
}

std::mt19937 makeRng(unsigned int seed, unsigned int instance_code, unsigned int stream, int run) {
    std::seed_seq sequence{seed, instance_code, stream, static_cast<unsigned int>(run)};
    return std::mt19937(sequence);
}

struct Series {
    OwnVariant variant;
    SolutionSpace space;
    std::vector<OwnRun> runs;

    template <typename Value>
    std::vector<double> collect(Value value) const {
        std::vector<double> values;
        for (const OwnRun& run : runs) {
            values.push_back(static_cast<double>(value(run)));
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

// The counters of a run, in the order of the columns of the files.
std::vector<long long> counters(const OwnRun& run) {
    std::vector<long long> values = {run.iterations, run.accepted, run.copies,
                                     static_cast<long long>(run.trajectory.size()) - 1, run.initial_copies};
    for (const OperatorStats& stats : run.operators) {
        values.insert(values.end(), {stats.offspring, stats.accepted, stats.copies, stats.best});
    }
    const PartitionStats& partition = run.partition;
    values.insert(values.end(), {partition.calls, partition.improved, partition.components, partition.feasible,
                                 partition.taken, partition.accepted, partition.copies, partition.best,
                                 partition.unchanged});
    return values;
}

std::string counterHeader(const std::string& suffix) {
    std::string header = "iterations" + suffix + ",accepted" + suffix + ",copies" + suffix + ",improvements" +
                         suffix + ",initial_copies" + suffix;
    for (const char* name : kOperatorNames) {
        for (const char* field : {"offspring", "accepted", "copies", "best"}) {
            header += std::string(",") + name + "_" + field + suffix;
        }
    }
    // The partition crossover itself (the columns partition_offspring ... above include its fallbacks).
    for (const char* field : {"calls", "improved", "components", "feasible", "taken", "improved_accepted",
                              "improved_copies", "improved_best", "improved_unchanged"}) {
        header += std::string(",partition_") + field + suffix;
    }
    return header;
}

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

template <typename Values>
std::string joinValues(const Values& values) {
    std::ostringstream out;
    bool first = true;
    for (const auto& value : values) {
        out << (first ? "" : " ") << value;
        first = false;
    }
    return out.str();
}

std::vector<int> openRoute(const Result& result) {
    return std::vector<int>(result.route.begin(), result.route.end() - 1);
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

// Runs every variant `runs` times. The variants take turns (run 0 of all variants, then run 1, ...), so a
// change of the processor clock affects all of them alike; run r of every variant uses the same generator,
// so variants with the same population size start from the same initial population.
std::vector<Series> runVariants(const std::vector<OwnVariant>& variants, OwnMethod& method, double time_limit_ms,
                                int runs, unsigned int seed, unsigned int instance_code, unsigned int stream) {
    std::vector<Series> all;
    for (const OwnVariant& variant : variants) {
        all.push_back({variant, {}, {}});
    }
    for (int run = 0; run < runs; ++run) {
        for (Series& series : all) {
            std::mt19937 rng = makeRng(seed, instance_code, stream, run);
            series.runs.push_back(method.run(series.variant, time_limit_ms, rng));
        }
    }
    for (Series& series : all) {
        for (const OwnRun& run : series.runs) {
            series.space.addSolution(run.best);
        }
    }
    return all;
}

struct Context {
    std::string instance_name;
    std::vector<Node> nodes;
    const DistanceMatrix& distances;
    const std::vector<int>& costs;
    const TSPSolver& solver;
    fs::path evaluation_dir;
};

// Files of a group of series, named <instance>_<prefix><kind>.csv: stats, times, iterations (averages of
// the counters), runs (the counters of every run), trajectory (the best solution of every run against
// time), population (the population of every run at its checkpoints).
void writeSeries(const Context& context, const std::string& prefix, const std::vector<Series>& all,
                 double time_limit_ms) {
    const auto file = [&](const std::string& kind) {
        return openOutput(context.evaluation_dir / (context.instance_name + "_" + prefix + kind + ".csv"));
    };
    std::ofstream stats_out = file("stats");
    stats_out << "method_name,min,max,avg,sd\n" << std::fixed << std::setprecision(2);
    std::ofstream times_out = file("times");
    times_out << "method_name,average_ms,minimum_ms,maximum_ms,time_limit_ms,population_ms_average\n" << std::fixed
              << std::setprecision(4);
    std::ofstream iterations_out = file("iterations");
    iterations_out << "method_name,population,probability_common_random,probability_subpath_repair,"
                      "probability_partition,probability_mutated_repair,iterations_minimum,iterations_maximum,"
                   << counterHeader("_average") << '\n'
                   << std::fixed << std::setprecision(2);
    std::ofstream runs_out = file("runs");
    runs_out << "method_name,run,objective,time_ms,population_ms," << counterHeader("") << '\n' << std::fixed
             << std::setprecision(4);
    std::ofstream trajectory_out = file("trajectory");
    trajectory_out << "method_name,run,event,ms,iterations,objective\n" << std::fixed << std::setprecision(4);
    std::ofstream population_out = file("population");
    population_out << "method_name,run,ms,iterations,best,average,worst,common_edges,common_nodes\n" << std::fixed
                   << std::setprecision(4);

    for (const Series& series : all) {
        const OwnVariant& variant = series.variant;
        for (const OwnRun& run : series.runs) {
            checkResult(run.best, context.distances, context.costs, context.solver, true, variant.label);
        }
        const Stats stats = series.space.stats();
        const std::vector<double> times = series.collect([](const OwnRun& run) { return run.ms; });
        const std::vector<double> iterations = series.collect([](const OwnRun& run) { return run.iterations; });
        stats_out << variant.id << ',' << stats.min << ',' << stats.max << ',' << stats.avg << ',' << stats.sd << '\n';
        times_out << variant.id << ',' << average(times) << ',' << minimum(times) << ',' << maximum(times) << ','
                  << time_limit_ms << ','
                  << average(series.collect([](const OwnRun& run) { return run.population_ms; })) << '\n';
        iterations_out << variant.id << ',' << variant.population_size;
        for (const double probability : variant.probability) {
            iterations_out << ',' << probability;
        }
        iterations_out << ',' << minimum(iterations) << ',' << maximum(iterations);
        const std::size_t columns = counters(series.runs.front()).size();
        for (std::size_t column = 0; column < columns; ++column) {
            iterations_out << ','
                           << average(series.collect([column](const OwnRun& run) { return counters(run)[column]; }));
        }
        iterations_out << '\n';
        for (std::size_t index = 0; index < series.runs.size(); ++index) {
            const OwnRun& run = series.runs[index];
            runs_out << variant.id << ',' << index << ',' << run.best.total_cost << ',' << run.ms << ','
                     << run.population_ms;
            for (const long long value : counters(run)) {
                runs_out << ',' << value;
            }
            runs_out << '\n';
            for (std::size_t point = 0; point < run.trajectory.size(); ++point) {
                trajectory_out << variant.id << ',' << index << ',' << (point == 0 ? "start" : "improvement") << ','
                               << run.trajectory[point].ms << ',' << run.trajectory[point].iterations << ','
                               << run.trajectory[point].objective << '\n';
            }
            trajectory_out << variant.id << ',' << index << ",end," << run.ms << ',' << run.iterations << ','
                           << run.best.total_cost << '\n';
            for (const PopulationPoint& point : run.population) {
                population_out << variant.id << ',' << index << ',' << point.ms << ',' << point.iterations << ','
                               << point.best << ',' << point.average << ',' << point.worst << ',' << point.common_edges
                               << ',' << point.common_nodes << '\n';
            }
        }
        std::ostringstream summary;
        summary << std::fixed << std::setprecision(2) << "  " << variant.id << ": avg " << stats.avg << " ("
                << stats.min << " - " << stats.max << "), offspring " << average(iterations) << " ("
                << minimum(iterations) << " - " << maximum(iterations) << ")\n";
        std::cout << summary.str();
    }
}

void writeSolutions(const Context& context, const Series& series, const std::string& id) {
    const fs::path results_dir = context.evaluation_dir / "results";
    const fs::path plots_dir = context.evaluation_dir / "plots";
    const std::string name = context.instance_name + "_" + id;
    const std::string title = context.instance_name + " " + series.variant.label;
    series.space.writeBestSolutionCsv((results_dir / (name + ".csv")).string());
    series.space.writeWorstSolutionCsv((results_dir / (name + "_worst.csv")).string());
    series.space.writeSvg((plots_dir / (name + ".svg")).string(), context.nodes, title);
    series.space.writeWorstSvg((plots_dir / (name + "_worst.svg")).string(), context.nodes, title + " (worst)");
    std::cout << "  best route of " << id << ": " << joinValues(series.space.bestSolution().route) << '\n';
}

// The operators applied to two members of a partly converged population (for the report). Of all ordered
// pairs of members whose difference graph has at most kExampleMaxComponents components and for which the
// partition crossover gives an offspring better than both parents, the pair with an infeasible component
// (if any), then the most components taken from the second parent, then the most feasible components, then
// the largest improvement is used.
void writeExample(const Context& context, OwnMethod& method, MoveListSearch& local_search, double time_limit_ms,
                  unsigned int seed, unsigned int instance_code) {
    std::mt19937 rng = makeRng(seed, instance_code, kExampleStream, 0);
    method.run(ownMethod(), kExampleFraction * time_limit_ms, rng);
    const std::vector<Result> population = method.populationSolutions();
    const auto count = [](const std::vector<char>& flags) {
        return static_cast<int>(std::count(flags.begin(), flags.end(), static_cast<char>(1)));
    };
    std::tuple<int, int, int, int> best_score{-1, -1, -1, 0};
    std::size_t first = 0;
    std::size_t second = 1;
    for (std::size_t one = 0; one < population.size(); ++one) {
        for (std::size_t other = 0; other < population.size(); ++other) {
            if (one == other) {
                continue;
            }
            bool improved = false;
            OwnMethod::PartitionLabels labels;
            const Result child =
                method.recombine(Operator::Partition, population[one], population[other], rng, &improved, &labels);
            const int components = static_cast<int>(labels.feasible.size());
            if (!improved || child.total_cost >= population[other].total_cost || components > kExampleMaxComponents) {
                continue;
            }
            const int feasible = count(labels.feasible);
            const std::tuple<int, int, int, int> score{
                feasible < components ? 1 : 0, count(labels.taken), feasible,
                std::min(population[one].total_cost, population[other].total_cost) - child.total_cost};
            if (score > best_score) {
                best_score = score;
                first = one;
                second = other;
            }
        }
    }
    if (std::get<0>(best_score) < 0) {
        std::cout << "  no pair of members for the example of the partition crossover\n";
    }

    std::ofstream out = openOutput(context.evaluation_dir / (context.instance_name + "_operators_example.csv"));
    out << "item,objective,nodes\n";
    const Result& x = population[first];
    const Result& z = population[second];
    out << "first_parent," << x.total_cost << ',' << joinValues(openRoute(x)) << '\n'
        << "second_parent," << z.total_cost << ',' << joinValues(openRoute(z)) << '\n';
    const auto write_offspring = [&](const std::string& name, const Result& child) {
        checkResult(child, context.distances, context.costs, context.solver, false, name);
        const Result improved = local_search.run(child, MoveListVariant::NewMoves);
        checkResult(improved, context.distances, context.costs, context.solver, true, name + " with local search");
        out << name << "_offspring," << child.total_cost << ',' << joinValues(openRoute(child)) << '\n'
            << name << "_local_optimum," << improved.total_cost << ',' << joinValues(openRoute(improved)) << '\n';
    };
    bool improved = false;
    OwnMethod::PartitionLabels labels;
    const Result partition_child = method.recombine(Operator::Partition, x, z, rng, &improved, &labels);
    std::vector<int> feasible;
    std::vector<int> taken;
    for (std::size_t component = 0; component < labels.feasible.size(); ++component) {
        if (labels.feasible[component] != 0) {
            feasible.push_back(static_cast<int>(component));
        }
        if (labels.taken[component] != 0) {
            taken.push_back(static_cast<int>(component));
        }
    }
    out << "partition_components," << labels.feasible.size() << ',' << joinValues(labels.component) << '\n'
        << "partition_feasible," << feasible.size() << ',' << joinValues(feasible) << '\n'
        << "partition_taken," << taken.size() << ',' << joinValues(taken) << '\n';
    if (improved) {
        write_offspring("partition", partition_child);
    }
    write_offspring("subpath_repair", method.recombine(Operator::SubpathRepair, x, z, rng));
    write_offspring("common_random", method.recombine(Operator::CommonRandom, x, z, rng));
    std::cout << "  operator example: parents " << x.total_cost << " and " << z.total_cost << ", "
              << labels.feasible.size() << " components, " << feasible.size() << " feasible, " << taken.size()
              << " taken, partition offspring " << partition_child.total_cost << '\n';
}

void runInstance(const std::string& instance_name, const Options& options, const fs::path& lab_dir) {
    const std::string data_path = findDataFile(instance_name, options.data_dir);
    const std::vector<Node> nodes = loadInstance(data_path);
    const DistanceMatrix distances(nodes);
    const std::vector<int> costs = nodeCosts(nodes);
    const TSPSolver solver(distances, costs, 1);  // random solutions and the local-optimum check
    MoveListSearch local_search(distances, costs);
    OwnMethod method(distances, costs, solver, local_search);
    const unsigned int instance_code = instance_name == "TSPB" ? 0xB00BU : 0xA11AU;
    const double time_limit_ms =
        options.time_limit_ms > 0 ? options.time_limit_ms : mslsMilliseconds(instance_name, lab_dir);

    const Context context{instance_name, nodes, distances, costs, solver, lab_dir / "evaluation"};
    fs::create_directories(context.evaluation_dir / "results");
    fs::create_directories(context.evaluation_dir / "plots");

    std::cout << "=== " << instance_name << " ===\n"
              << "Loaded " << nodes.size() << " nodes from " << data_path << "; " << solver.targetCount()
              << " selected; time limit " << time_limit_ms << " ms\n"
              << kRuns << " runs of the method\n";
    const std::vector<Series> main_series = runVariants({ownMethod()}, method, time_limit_ms, kRuns, options.seed,
                                                        instance_code, kStream);
    writeSeries(context, "", main_series, time_limit_ms);
    writeSolutions(context, main_series.front(), "own");
    writeExample(context, method, local_search, time_limit_ms, options.seed, instance_code);

    if (!options.experiments) {
        return;
    }
    std::cout << kExperimentRuns << " runs of every version of the comparison\n";
    writeSeries(context, "experiment_",
                runVariants(experimentVariants(), method, time_limit_ms, kExperimentRuns, options.seed, instance_code,
                            kExperimentStream),
                time_limit_ms);
    std::cout << kLongRuns << " runs of the method with " << kLongFactor << " times the time limit\n";
    std::vector<Series> long_series = runVariants({ownMethod()}, method, kLongFactor * time_limit_ms, kLongRuns,
                                                  options.seed, instance_code, kLongStream);
    long_series.front().variant.id = "own_long";
    long_series.front().variant.label = "Own method, 20 time limits";
    writeSeries(context, "long_", long_series, kLongFactor * time_limit_ms);
    writeSolutions(context, long_series.front(), "own_long");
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
            std::cout << "Usage: lab10 [--data-dir DIR] [--seed N] [--time-limit MS] [--experiments] [TSPA] [TSPB]\n";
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
