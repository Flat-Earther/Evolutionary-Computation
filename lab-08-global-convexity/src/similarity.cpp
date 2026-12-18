#include "similarity.hpp"

#include <bitset>
#include <cmath>
#include <limits>
#include <stdexcept>

SolutionProfile::SolutionProfile(const std::vector<int>& cycle, int node_count)
    : selected_(static_cast<std::size_t>((node_count + 63) / 64), 0),
      cycle_(cycle),
      neighbours_(2 * static_cast<std::size_t>(node_count), -1) {
    const std::size_t size = cycle.size();
    if (size < 3) {
        throw std::invalid_argument("a cycle needs at least 3 nodes");
    }
    for (std::size_t index = 0; index < size; ++index) {
        const int node = cycle[index];
        if (node < 0 || node >= node_count || neighbours_[2 * static_cast<std::size_t>(node)] != -1) {
            throw std::invalid_argument("a cycle must consist of distinct valid nodes");
        }
        selected_[static_cast<std::size_t>(node) / 64] |= std::uint64_t{1} << (node % 64);
        neighbours_[2 * static_cast<std::size_t>(node)] = cycle[(index + size - 1) % size];
        neighbours_[2 * static_cast<std::size_t>(node) + 1] = cycle[(index + 1) % size];
    }
}

int SolutionProfile::commonNodes(const SolutionProfile& other) const {
    if (other.selected_.size() != selected_.size()) {
        throw std::invalid_argument("solutions of different instances");
    }
    int common = 0;
    for (std::size_t word = 0; word < selected_.size(); ++word) {
        common += static_cast<int>(std::bitset<64>(selected_[word] & other.selected_[word]).count());
    }
    return common;
}

// Every edge (u, v) of the other cycle is looked up among the two edges of u in this cycle.
int SolutionProfile::commonEdges(const SolutionProfile& other) const {
    if (other.neighbours_.size() != neighbours_.size()) {
        throw std::invalid_argument("solutions of different instances");
    }
    const std::size_t size = other.cycle_.size();
    int common = 0;
    for (std::size_t index = 0; index < size; ++index) {
        const int u = other.cycle_[index];
        const int v = other.cycle_[index + 1 == size ? 0 : index + 1];
        common += static_cast<int>(neighbours_[2 * static_cast<std::size_t>(u)] == v ||
                                   neighbours_[2 * static_cast<std::size_t>(u) + 1] == v);
    }
    return common;
}

double pearsonCorrelation(const std::vector<double>& x, const std::vector<double>& y) {
    if (x.size() != y.size() || x.size() < 2) {
        throw std::invalid_argument("correlation needs two samples of the same size, at least 2");
    }
    const double count = static_cast<double>(x.size());
    double mean_x = 0.0;
    double mean_y = 0.0;
    for (std::size_t index = 0; index < x.size(); ++index) {
        mean_x += x[index];
        mean_y += y[index];
    }
    mean_x /= count;
    mean_y /= count;
    double covariance = 0.0;
    double variance_x = 0.0;
    double variance_y = 0.0;
    for (std::size_t index = 0; index < x.size(); ++index) {
        const double dx = x[index] - mean_x;
        const double dy = y[index] - mean_y;
        covariance += dx * dy;
        variance_x += dx * dx;
        variance_y += dy * dy;
    }
    if (variance_x == 0.0 || variance_y == 0.0) {
        return std::numeric_limits<double>::quiet_NaN();
    }
    return covariance / std::sqrt(variance_x * variance_y);
}
