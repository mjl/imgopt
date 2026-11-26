"""imgopt — ImageOptim-style image optimizer built on current command-line tools."""

__version__ = "0.7.0.20261113"

from imgopt.api import Options, optimize, optimize_all
from imgopt.report import Result

__all__ = ["Options", "Result", "__version__", "optimize", "optimize_all"]
