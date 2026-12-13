# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""imgopt — ImageOptim-style image optimizer built on current command-line tools."""

__version__ = "1.1.20261213"

from imgopt.api import Options, optimize, optimize_all
from imgopt.report import Result
from imgopt.tools import Cancel

__all__ = ["Cancel", "Options", "Result", "__version__", "optimize", "optimize_all"]
