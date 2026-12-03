// qrp_native: C++ kernels for numeric hot paths, exposed to Python with pybind11.
//
// Python stays the orchestration and research language; C++ is used only where a
// tight per-element loop is the cost. Every kernel here has a pure-Python twin in
// qrp/, and tests/test_native.py checks the two agree to 1e-12 on random panels.

#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace py = pybind11;

namespace {

// numpy's "linear" interpolation, written the way numpy writes it, so the kernel
// reproduces pandas.DataFrame.quantile to the last few bits.
inline double lerp(double a, double b, double t) {
    const double diff = b - a;
    return t >= 0.5 ? b - diff * (1.0 - t) : a + diff * t;
}

// q-th quantile of the finite values in v (v is reordered, not sorted: O(n)).
double quantile_select(std::vector<double>& v, double q) {
    const std::size_t n = v.size();
    const double virtual_index = static_cast<double>(n) * q + (1.0 - q) - 1.0;
    const double floor_index = std::floor(virtual_index);
    const std::size_t i = static_cast<std::size_t>(std::max(0.0, floor_index));
    if (i >= n - 1) {
        return *std::max_element(v.begin(), v.end());
    }
    std::nth_element(v.begin(), v.begin() + static_cast<std::ptrdiff_t>(i), v.end());
    const double a = v[i];
    const double b = *std::min_element(v.begin() + static_cast<std::ptrdiff_t>(i) + 1, v.end());
    return lerp(a, b, virtual_index - floor_index);
}

// Cross-sectional winsorisation: each row (date) is clipped at its own lower and
// upper quantiles. NaN stays NaN and is ignored when computing the quantiles.
py::tuple winsorise_rows(
    py::array_t<double, py::array::c_style | py::array::forcecast> x, double lower, double upper) {
    if (x.ndim() != 2) {
        throw std::invalid_argument("winsorise_rows expects a 2-D array (dates x securities)");
    }
    if (!(lower >= 0.0 && lower <= upper && upper <= 1.0)) {
        throw std::invalid_argument("need 0 <= lower <= upper <= 1");
    }
    const auto rows = x.shape(0);
    const auto cols = x.shape(1);
    py::array_t<double> out({rows, cols});
    const double* in = x.data();
    double* dst = out.mutable_data();
    std::int64_t clipped = 0;

    {
        py::gil_scoped_release release;  // other Python threads keep running
        // Dates are independent, so rows run in parallel across cores (OpenMP).
        // This is what pure Python cannot do inside one process because of the GIL.
#pragma omp parallel reduction(+ : clipped)
        {
        std::vector<double> buffer;
        buffer.reserve(static_cast<std::size_t>(cols));
#pragma omp for schedule(static)
        for (py::ssize_t r = 0; r < rows; ++r) {
            const double* row = in + r * cols;
            double* out_row = dst + r * cols;
            buffer.clear();
            for (py::ssize_t c = 0; c < cols; ++c) {
                if (!std::isnan(row[c])) buffer.push_back(row[c]);
            }
            if (buffer.empty()) {
                std::copy(row, row + cols, out_row);
                continue;
            }
            const double lo = quantile_select(buffer, lower);
            const double hi = quantile_select(buffer, upper);
            for (py::ssize_t c = 0; c < cols; ++c) {
                const double value = row[c];
                if (std::isnan(value)) {
                    out_row[c] = value;
                    continue;
                }
                const double bounded = value < lo ? lo : (value > hi ? hi : value);
                clipped += bounded != value;
                out_row[c] = bounded;
            }
        }
        }  // omp parallel
    }
    return py::make_tuple(out, clipped);
}

}  // namespace

PYBIND11_MODULE(qrp_native, m) {
    m.doc() = "C++ kernels for the QRP research platform (optional accelerators).";
    m.attr("__version__") = "0.1.0";
    m.def("winsorise_rows", &winsorise_rows, py::arg("values"), py::arg("lower"),
          py::arg("upper"),
          "Clip each row at its own [lower, upper] quantiles; returns (array, n_clipped).");
}
