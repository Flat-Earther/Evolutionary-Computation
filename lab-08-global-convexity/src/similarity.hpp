#pragma once

#include <cstdint>
#include <vector>

// A solution prepared for the two similarity measures: the set of its selected nodes as a bit set
// and the two neighbours of every node in the cycle.
class SolutionProfile {
public:
    // cycle: the selected nodes in the order of the cycle (open: the first node is not repeated),
    // at least 3 distinct nodes from 0, ..., node_count - 1.
    SolutionProfile(const std::vector<int>& cycle, int node_count);

    // The number of nodes selected in both solutions.
    int commonNodes(const SolutionProfile& other) const;
    // The number of edges that are in both cycles; edges are undirected, (u, v) = (v, u).
    int commonEdges(const SolutionProfile& other) const;

private:
    std::vector<std::uint64_t> selected_;  // bit v is set if node v is selected
    std::vector<int> cycle_;
    std::vector<int> neighbours_;          // 2v, 2v + 1: the neighbours of v in the cycle, -1 if not selected
};

// Pearson's correlation coefficient of the pairs (x[i], y[i]); NaN if either variable is constant.
double pearsonCorrelation(const std::vector<double>& x, const std::vector<double>& y);
