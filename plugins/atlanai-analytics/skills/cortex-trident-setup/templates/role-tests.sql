-- Role tests (read-only). Each role runs alone, secondary roles off. Negative tests must report "refused".
-- Run: snow sql -c <builder connection> -f <this file>   (the user part switches to the agent user role)
USE ROLE <% builder_role %>;
USE SECONDARY ROLES NONE;
SELECT 'builder' AS persona, CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(),
       1/IFF(CURRENT_ROLE()='<% builder_role %>' AND NOT IS_ROLE_IN_SESSION('ACCOUNTADMIN'),1,0) AS session_ok;
EXECUTE IMMEDIATE $$
DECLARE r VARCHAR DEFAULT '';
BEGIN
  BEGIN CREATE API INTEGRATION NEG_TEST_INTEGRATION API_PROVIDER = external_mcp API_ALLOWED_PREFIXES = ('https://example.com') ENABLED = FALSE; r := r || 'create integration: ALLOWED | '; EXCEPTION WHEN OTHER THEN r := r || 'create integration: refused | '; END;
  BEGIN CREATE DATABASE NEG_TEST_DATABASE; r := r || 'create database: ALLOWED | '; EXCEPTION WHEN OTHER THEN r := r || 'create database: refused | '; END;
  BEGIN SELECT COUNT(*) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY; r := r || 'account_usage: ALLOWED'; EXCEPTION WHEN OTHER THEN r := r || 'account_usage: refused'; END;
  RETURN 'builder negatives -> ' || r;
END;
$$;

USE ROLE <% user_role %>;
USE SECONDARY ROLES NONE;
SELECT 'agent user' AS persona, CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(),
       1/IFF(CURRENT_ROLE()='<% user_role %>' AND NOT IS_ROLE_IN_SESSION('ACCOUNTADMIN'),1,0) AS session_ok;
SELECT COUNT(*) AS agent_traces_seen FROM TABLE(SNOWFLAKE.LOCAL.GET_AI_OBSERVABILITY_EVENTS(
  SPLIT_PART('<% agent_schema %>','.',1), SPLIT_PART('<% agent_schema %>','.',2), '<% agent %>', 'CORTEX AGENT'));  -- expect 0
EXECUTE IMMEDIATE $$
DECLARE r VARCHAR DEFAULT '';
BEGIN
  BEGIN CREATE SCHEMA <% agent_database %>.NEG_TEST_SCHEMA; r := r || 'create schema: ALLOWED | '; EXCEPTION WHEN OTHER THEN r := r || 'create schema: refused | '; END;
  BEGIN ALTER AGENT <% agent_schema %>.<% agent %> SET COMMENT = 'Answers questions about <% domain_text %>, using governed definitions in Atlan Trident'; r := r || 'alter agent: ALLOWED'; EXCEPTION WHEN OTHER THEN r := r || 'alter agent: refused'; END;
  RETURN 'agent user negatives -> ' || r;
END;
$$;
-- Both roles also get whatever PUBLIC can read. Review this list with the admin:
SHOW GRANTS TO ROLE PUBLIC;
