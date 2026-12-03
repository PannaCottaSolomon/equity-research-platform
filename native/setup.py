"""Build the optional C++ extension: `pip install ./native` (needs a C++17 compiler).

OpenMP is used where the compiler supports it (GCC/Clang `-fopenmp`, MSVC `/openmp`);
without it the kernel still builds and runs on one core.
"""

import sys

from pybind11.setup_helpers import Pybind11Extension, build_ext
from setuptools import setup

if sys.platform.startswith("win"):
    compile_args, link_args = ["/O2", "/openmp"], []
elif sys.platform == "darwin":  # Apple Clang ships without OpenMP by default
    compile_args, link_args = ["-O3"], []
else:
    compile_args, link_args = ["-O3", "-fopenmp"], ["-fopenmp"]

setup(
    ext_modules=[
        Pybind11Extension(
            "qrp_native",
            ["src/kernels.cpp"],
            cxx_std=17,
            extra_compile_args=compile_args,
            extra_link_args=link_args,
        )
    ],
    cmdclass={"build_ext": build_ext},
)
