-- Connection check (guide S4.2), as the agent user role after sign-in. With an empty workspace a
-- healthy agent searches Trident, finds nothing and declines without SQL.
USE ROLE <% user_role %>;
USE SECONDARY ROLES NONE;
SELECT SNOWFLAKE.CORTEX.DATA_AGENT_RUN('<% agent_schema %>.<% agent %>',
  $${"messages": [{"role": "user", "content": [{"type": "text", "text": "What can you answer about <% domain_text %>?"}]}]}$$);
-- SQL tool, called directly as the same role: returns one row (n = 1), so the role can run the
-- procedure. Data access is checked later, when the Analytics plugin grants it for the metrics.
CALL <% agent_schema %>.RUN_READONLY_SQL('SELECT 1 AS n');
