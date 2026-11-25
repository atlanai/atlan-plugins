-- Align the Snowflake agent with its Trident entry (S3.5): display name and the instructions' opening.
-- Run as the builder role only: snow sql -c <builder connection> -f <this file>
-- Keeps the agent, its grants and its history; the whole live specification is replaced by the one rendered here.

USE ROLE <% builder_role %>;
USE SECONDARY ROLES NONE;
-- session check: stops (division by zero) unless primary = builder role, no secondary roles, no ACCOUNTADMIN
SELECT CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(), IS_ROLE_IN_SESSION('ACCOUNTADMIN'),
       1/IFF(CURRENT_ROLE()='<% builder_role %>' AND NOT IS_ROLE_IN_SESSION('ACCOUNTADMIN'),1,0) AS session_ok;

ALTER AGENT <% agent_schema %>.<% agent %> SET PROFILE = '{"display_name": "<% agent_display_text %>"}';
ALTER AGENT <% agent_schema %>.<% agent %> MODIFY LIVE VERSION SET SPECIFICATION = $$
<%include agent-spec.yaml%>
  $$;

-- Check: the profile shows the new display name
SHOW AGENTS LIKE '<% agent %>' IN SCHEMA <% agent_schema %>;
