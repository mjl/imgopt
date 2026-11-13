"""imgopt — ImageOptim-style image optimizer built on current command-line tools."""

__version__ = "0.5.0.20261113"

from imgopt.api import Options, optimize, optimize_all  # noqa: E402
from imgopt.report import Result  # noqa: E402

__all__ = ["Options", "Result", "__version__", "optimize", "optimize_all"]
