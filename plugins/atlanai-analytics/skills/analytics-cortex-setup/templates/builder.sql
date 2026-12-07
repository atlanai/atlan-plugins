-- Agent builder: schema, MCP server, SQL tool, agent, grants to agent users (guide S3.1-S3.4).
-- Run as the builder role only: snow sql -c <builder connection> -f <this file>
-- The first statements stop the run unless the session is the builder role with no secondary roles.

USE ROLE <% builder_role %>;
USE SECONDARY ROLES NONE;
-- session check: stops (division by zero) unless primary = builder role, no secondary roles, no ACCOUNTADMIN
SELECT CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(), IS_ROLE_IN_SESSION('ACCOUNTADMIN'),
       1/IFF(CURRENT_ROLE()='<% builder_role %>' AND NOT IS_ROLE_IN_SESSION('ACCOUNTADMIN'),1,0) AS session_ok;

-- S3.1 Schema and MCP server (search-and-read tools only)
-- <%new agent_schema%>
CREATE SCHEMA <% agent_schema %> COMMENT = 'Cortex agent on Atlan Trident: MCP server, SQL tool and agent';
-- <%end%>
-- <%new mcp_server%>
CREATE EXTERNAL MCP SERVER <% agent_schema %>.<% mcp_server %>
  WITH DISPLAY_NAME = '<% mcp_display_text %>'
  URL = 'https://api.atlan.com/mcp/v1?tools=search'
  API_INTEGRATION = <% integration %>;
-- <%end%>

-- S3.2 Read-only SQL tool: one SELECT/WITH, runs as the person asking, at most 1,000 rows
-- <%new run_readonly_sql%>
CREATE PROCEDURE <% agent_schema %>.RUN_READONLY_SQL(SQL_TEXT VARCHAR)
  RETURNS VARCHAR
  LANGUAGE PYTHON
  RUNTIME_VERSION = '3.11'
  PACKAGES = ('snowflake-snowpark-python')
  HANDLER = 'run'
  EXECUTE AS CALLER
AS
$$
import json
import re

MAX_ROWS = 1000

def run(session, sql_text):
    statement = (sql_text or '').strip().rstrip(';').strip()
    if ';' in statement:
        return json.dumps({'error': 'Send one statement at a time.'})
    if not re.match(r'(?is)^(select|with)\b', statement):
        return json.dumps({'error': 'Only SELECT or WITH statements are allowed.'})
    try:
        rows = session.sql(statement).limit(MAX_ROWS + 1).collect()
    except Exception as error:
        return json.dumps({'error': str(error)})
    truncated = len(rows) > MAX_ROWS
    rows = [row.as_dict() for row in rows[:MAX_ROWS]]
    return json.dumps({'row_count': len(rows), 'truncated': truncated, 'rows': rows}, default=str)
$$;
-- S3.2 check: one allowed, one refused
-- <%end%>
CALL <% agent_schema %>.RUN_READONLY_SQL('SELECT 1 AS ok');
CALL <% agent_schema %>.RUN_READONLY_SQL('DELETE FROM t');

-- S3.3 Instructions and agent. Model from model_text (auto = the account default).
-- <%new agent%>
CREATE AGENT <% agent_schema %>.<% agent %>
  COMMENT = 'Answers questions about <% domain_text %>, using governed definitions in Atlan Trident'
  PROFILE = '{"display_name": "<% agent_display_text %>"}'
  FROM SPECIFICATION
  $$
<%include agent-spec.yaml%>
  $$;
-- <%end%>

-- S3.4 Agent users get use of the agent's objects (data access comes later, through the Atlan Analytics plugin)
GRANT USAGE ON SCHEMA <% agent_schema %> TO ROLE <% user_role %>;
GRANT USAGE ON EXTERNAL MCP SERVER <% agent_schema %>.<% mcp_server %> TO ROLE <% user_role %>;
GRANT USAGE ON PROCEDURE <% agent_schema %>.RUN_READONLY_SQL(VARCHAR) TO ROLE <% user_role %>;
GRANT USAGE ON AGENT <% agent_schema %>.<% agent %> TO ROLE <% user_role %>;

-- Checks: everything in AGENTS owned by the builder role, and what the user role got
SHOW SCHEMAS IN DATABASE <% agent_database %>;
SHOW EXTERNAL MCP SERVERS IN SCHEMA <% agent_schema %>;
SHOW PROCEDURES LIKE 'RUN_READONLY_SQL' IN SCHEMA <% agent_schema %>;
SHOW AGENTS IN SCHEMA <% agent_schema %>;
SHOW GRANTS TO ROLE <% user_role %>;
