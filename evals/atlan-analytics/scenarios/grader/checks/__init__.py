"""One module per dimension; importing them registers their checks, in this order."""
from . import workflow, setup, cost, failures, outcome, wording, ui  # noqa: F401
