"""One module per dimension; importing them registers their checks, in this order."""
from . import workflow, delivery, outcome, numbers, wording, cost, failures  # noqa: F401
