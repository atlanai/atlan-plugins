-- Fallback for S2.1 only: when the dynamic-registration CREATE in admin.sql fails, or the team wants
-- a Trident API key it controls (Kind Client secret, Act on behalf of users, Read only).
-- Run in a Snowsight worksheet as the admin role. Paste the client id and secret yourself
-- (never into chat or a file you keep), run all, then close the worksheet unsaved.
USE ROLE ACCOUNTADMIN;
USE SECONDARY ROLES NONE;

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
