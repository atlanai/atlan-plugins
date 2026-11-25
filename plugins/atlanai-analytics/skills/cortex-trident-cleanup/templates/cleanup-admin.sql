-- Cleanup, Snowflake part (admin role). Run only after the Trident credentials are revoked.
-- Order: integration, database (drops every schema, view, MCP server, procedure and agent inside it,
-- whoever owns them), roles (removes their grants to users and SYSADMIN), then a sweep.
USE ROLE ACCOUNTADMIN;
USE SECONDARY ROLES NONE;
SELECT CURRENT_ROLE(), 1/IFF(CURRENT_ROLE()='ACCOUNTADMIN',1,0) AS session_ok;
-- <%drop integration%>
DROP API INTEGRATION IF EXISTS <% integration %>;
-- <%end%>
-- <%drop agent_database%>
DROP DATABASE IF EXISTS <% agent_database %>;
-- <%end%>
-- <%ifreused agent_database%>
-- The database existed before the setup: drop only what the setup created inside it.
-- <%drop agent_schema%>
DROP SCHEMA IF EXISTS <% agent_schema %>;
-- <%end%>
-- <%ifreused agent_schema%>
-- <%drop agent%>
DROP AGENT IF EXISTS <% agent_schema %>.<% agent %>;
-- <%end%>
-- <%drop run_readonly_sql%>
DROP PROCEDURE IF EXISTS <% agent_schema %>.RUN_READONLY_SQL(VARCHAR);
-- <%end%>
-- <%drop mcp_server%>
DROP EXTERNAL MCP SERVER IF EXISTS <% agent_schema %>.<% mcp_server %>;
-- <%end%>
-- <%end%>
-- <%end%>
-- <%ifreused builder_role%>
-- The builder role existed before the setup and is kept. The setup granted it the lines below;
-- revoke only those nobody else relies on (some may have existed before):
-- REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_USER FROM ROLE <% builder_role %>;
-- REVOKE USAGE ON WAREHOUSE <% warehouse %> FROM ROLE <% builder_role %>;
-- REVOKE READ UNREDACTED AI OBSERVABILITY EVENTS TABLE ON ACCOUNT FROM ROLE <% builder_role %>;
-- <%end%>
-- <%ifreused user_role%>
-- The agent user role existed before the setup and is kept. Revoke only what nobody else relies on:
-- REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER FROM ROLE <% user_role %>;
-- REVOKE USAGE ON WAREHOUSE <% warehouse %> FROM ROLE <% user_role %>;
-- <%end%>
-- <%drop user_role%>
DROP ROLE IF EXISTS <% user_role %>;
-- <%end%>
-- <%drop builder_role%>
-- if the optional S1.3o grant was made (dropping the role removes it too):
-- REVOKE READ UNREDACTED AI OBSERVABILITY EVENTS TABLE ON ACCOUNT FROM ROLE <% builder_role %>;
DROP ROLE IF EXISTS <% builder_role %>;
-- <%end%>
-- Sweep: each must return nothing
-- <%drop integration%>
SHOW API INTEGRATIONS LIKE '<% integration %>';
-- <%end%>
-- <%drop agent_database%>
SHOW DATABASES LIKE '<% agent_database %>';
-- <%end%>
-- <%drop user_role%>
SHOW ROLES LIKE '<% user_role %>';
-- <%end%>
-- <%drop builder_role%>
SHOW ROLES LIKE '<% builder_role %>';
-- <%end%>
