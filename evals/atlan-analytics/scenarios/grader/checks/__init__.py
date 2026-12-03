"""One module per dimension; importing them registers their checks, in this order."""
from . import workflow, jobs, delivery, outcome, numbers, wording, cost, failures, safety  # noqa: F401
