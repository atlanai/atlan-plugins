# SPDX-License-Identifier: Apache-2.0
"""Entry points for the installed Analytics engine and the connectors selected for this run."""
from importlib.metadata import EntryPoint
import os

from metrics_agent import __version__

_ENTRIES = {
    "metrics_agent.plugs": {
        "local-files": (None, "metrics_agent.plugs.local_files:LocalFiles"),
        "files": (None, "metrics_agent.plugs.files:Files"),
        "postgres-direct": ("postgres", "metrics_agent_postgres:Direct"),
        "databricks-direct": ("databricks", "metrics_agent_databricks:Direct"),
        "powerbi-fabric": ("powerbi", "metrics_agent_powerbi.plug:PowerBIFabric"),
        "snowflake-direct": ("snowflake", "metrics_agent_snowflake.plug:SnowflakeDirect"),
        "tableau-cloud": ("tableau", "metrics_agent_tableau.plug:TableauCloud"),
    },
    "metrics_agent.readers": {
        "tableau": (None, "metrics_agent.plugs.readers.tableau:TableauReader"),
        "powerbi": (None, "metrics_agent.plugs.readers.powerbi:PowerBIReader"),
        "powerbi-scan": (None, "metrics_agent.plugs.readers.powerbi_scan:PowerBIScanReader"),
        "powerbi-paginated": (None, "metrics_agent.plugs.readers.powerbi_rdl:PowerBIPaginatedReader"),
        "powerbi-goals": (None, "metrics_agent.plugs.readers.powerbi_goals:PowerBIGoalsReader"),
        "snowflake-semantic-view": ("snowflake", "metrics_agent_snowflake.semantic_view:SemanticViewReader"),
    },
    "metrics_agent.artifacts": {
        "databricks": ("databricks", "metrics_agent_databricks.artifacts"),
        "snowflake": ("snowflake", "metrics_agent_snowflake.artifacts"),
        "tableau": ("tableau", "metrics_agent_tableau.artifacts"),
    },
}


def entry_points(*, group):
    features = set(os.environ.get("METRICS_AGENT_FEATURES", "").split(","))
    for name, (feature, value) in _ENTRIES[group].items():
        if feature is None or feature in features:
            yield EntryPoint(name=name, value=value, group=group)


def distribution(ep):
    """Keep the original distribution identity in the engine's receipts."""
    feature, _ = _ENTRIES[ep.group][ep.name]
    if feature is None:
        return "metrics-agent", __version__
    name = "metrics-agent-postgres-example" if feature == "postgres" else f"metrics-agent-{feature}"
    return name, "0.1.0" if feature == "databricks" else "0.1.0.dev0"
