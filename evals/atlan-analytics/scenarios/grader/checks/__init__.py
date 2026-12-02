"""One module per dimension, each with check(run, sheet). ORDER is the order rows are written in."""
from . import copy, cost, failures, outcome, setup, ui, workflow

ORDER = (workflow, setup, cost, failures, outcome, copy, ui, outcome.Judge)
