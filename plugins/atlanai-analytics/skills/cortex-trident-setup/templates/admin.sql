-- Snowflake admin: everything the admin creates (guide S1.2-S1.4, S2.1). One run, admin role.
-- Run in a Snowsight worksheet. Paste the Trident client id and secret into the S2.1 section
-- yourself (never into chat or a file you keep), run all, then close the worksheet unsaved.
USE ROLE ACCOUNTADMIN;
USE SECONDARY ROLES NONE;
SELECT CURRENT_ROLE(), 1/IFF(CURRENT_ROLE()='ACCOUNTADMIN',1,0) AS session_ok;

-- S1.2 Database for the agent (holds no data)
-- <%new agent_database%>
CREATE DATABASE <% agent_database %> COMMENT = 'Cortex agent on Atlan Trident: MCP server, SQL tool and agent';
-- <%end%>

-- S1.3 Agent builder role: builds and owns the agent objects, runs the analytics workflow
-- <%new builder_role%>
CREATE ROLE <% builder_role %> COMMENT = 'Builds and owns the Cortex agent objects';
GRANT ROLE <% builder_role %> TO ROLE SYSADMIN;
-- <%end%>
GRANT USAGE ON DATABASE <% agent_database %> TO ROLE <% builder_role %>;
GRANT CREATE SCHEMA ON DATABASE <% agent_database %> TO ROLE <% builder_role %>;
GRANT USAGE ON WAREHOUSE <% warehouse %> TO ROLE <% builder_role %>;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE <% builder_role %>;
GRANT ROLE <% builder_role %> TO USER <% builder_user %>;
-- Data access (SELECT on the tables the metrics read) is not granted here: the Atlan Analytics
-- plugin guides it for both roles when metrics are built.

-- S1.4 Agent user role: asks the agent; no data grants here, no query history
-- <%new user_role%>
CREATE ROLE <% user_role %> COMMENT = 'People who ask the Cortex agent';
GRANT ROLE <% user_role %> TO ROLE SYSADMIN;
-- <%end%>
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER TO ROLE <% user_role %>;
GRANT USAGE ON WAREHOUSE <% warehouse %> TO ROLE <% user_role %>;
GRANT USAGE ON DATABASE <% agent_database %> TO ROLE <% user_role %>;
GRANT ROLE <% user_role %> TO USER <% agent_user %>;
-- Per agent user, after telling them (changes all their sessions):
-- ALTER USER <user> SET DEFAULT_ROLE = <% user_role %> DEFAULT_WAREHOUSE = <% warehouse %> DEFAULT_SECONDARY_ROLES = ();

-- S2.1 API integration (once per account). Paste the client id and secret from Trident.
-- <%new integration%>
CREATE API INTEGRATION <% integration %>
  API_PROVIDER = external_mcp
  API_ALLOWED_PREFIXES = ('https://api.atlan.com/mcp')
  API_USER_AUTHENTICATION = (
    TYPE = OAUTH2
    OAUTH_CLIENT_ID = '<client id>'
    OAUTH_CLIENT_SECRET = '<client secret>'
    OAUTH_AUTHORIZATION_ENDPOINT = 'https://auth.atlan.com/oauth/authorize'
    OAUTH_TOKEN_ENDPOINT = 'https://auth.atlan.com/oauth/token'
    OAUTH_CLIENT_AUTH_METHOD = CLIENT_SECRET_BASIC
    OAUTH_ALLOWED_SCOPES = ('openid', 'profile', 'email', 'contextplane:read')
    OAUTH_RESOURCE = 'https://api.atlan.com/mcp/v1'
    OAUTH_REFRESH_TOKEN_VALIDITY = <% refresh_seconds %>
  )
  ENABLED = TRUE;
-- <%end%>
GRANT USAGE ON INTEGRATION <% integration %> TO ROLE <% builder_role %>;
GRANT USAGE ON INTEGRATION <% integration %> TO ROLE <% user_role %>;

-- Checks (no secrets): what was created, owners, grants
SHOW DATABASES LIKE '<% agent_database %>';
SHOW ROLES LIKE '<% builder_role %>';
SHOW ROLES LIKE '<% user_role %>';
SHOW GRANTS TO ROLE <% builder_role %>;
SHOW GRANTS TO ROLE <% user_role %>;
-- Integration settings: only these non-secret fields are read (never the client id or secret); every ok must be true
DESCRIBE API INTEGRATION <% integration %>
  ->> WITH d AS (SELECT "property" AS p, "property_value" AS v FROM $1),
     e AS (
       SELECT p AS property, v AS value FROM d WHERE p IN ('API_PROVIDER', 'API_ALLOWED_PREFIXES', 'ENABLED')
       UNION ALL
       SELECT k.key, REGEXP_SUBSTR(d.v, '(^|[{ ,])' || k.key || '=(\\[[^]]*\\]|[^,}]*)', 1, 1, 'e', 2)
       FROM d, (SELECT column1 AS key FROM VALUES ('TYPE'), ('OAUTH_GRANT'), ('OAUTH_ALLOWED_SCOPES'), ('OAUTH_RESOURCE'), ('OAUTH_REFRESH_TOKEN_VALIDITY')) k
       WHERE d.p = 'API_USER_AUTHENTICATION')
     SELECT property, value,
       CASE property
         WHEN 'ENABLED' THEN value = 'true'
         WHEN 'API_PROVIDER' THEN value = 'EXTERNAL_MCP'
         WHEN 'API_ALLOWED_PREFIXES' THEN CONTAINS(value, 'https://api.atlan.com/mcp')
         WHEN 'TYPE' THEN value = 'OAUTH2'
         WHEN 'OAUTH_GRANT' THEN value = 'AUTHORIZATION_CODE'
         WHEN 'OAUTH_ALLOWED_SCOPES' THEN CONTAINS(value, 'contextplane:read')
         WHEN 'OAUTH_RESOURCE' THEN value = 'https://api.atlan.com/mcp/v1'
         WHEN 'OAUTH_REFRESH_TOKEN_VALIDITY' THEN value = '<% refresh_seconds %>'
       END AS ok
     FROM e;
