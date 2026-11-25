-- Optional (guide S1.3o), Snowflake admin: let the agent builder role read trace content (questions,
-- answers, tool arguments and results) in the agent's observability events. Account-level: the role reads
-- every conversation of every agent it can monitor. Never grant it to PUBLIC.
USE ROLE ACCOUNTADMIN;
GRANT READ UNREDACTED AI OBSERVABILITY EVENTS TABLE ON ACCOUNT TO ROLE <% builder_role %>;
SHOW GRANTS TO ROLE <% builder_role %>;
