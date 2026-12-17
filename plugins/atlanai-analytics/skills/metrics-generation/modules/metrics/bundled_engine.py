"""Select the installed metrics connectors for the worker and its stages."""
import os

CONNECTORS = {"databricks", "postgres", "powerbi", "snowflake", "tableau"}


def activate(features):
    os.environ["METRICS_AGENT_FEATURES"] = ",".join(sorted(CONNECTORS.intersection(features)))
    os.environ["PYTHONSAFEPATH"] = "1"
