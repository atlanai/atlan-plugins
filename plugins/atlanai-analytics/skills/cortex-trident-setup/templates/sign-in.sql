-- One-time Trident sign-in (guide S4.1). Each person, in ONE Snowsight worksheet, with the role they'll use the agent with.
USE ROLE <% user_role %>;
USE SECONDARY ROLES NONE;
SELECT SYSTEM$START_USER_OAUTH_FLOW('<% integration %>');
-- The SELECT returns a link: open it in your browser, sign in with your Trident account, keep
-- "Read your workspaces, assets and their content" ticked and click Allow.
-- If the browser shows "OAuth completed", you're done. Only if it lands on
-- https://identity.snowflake.com/oauth2/callback?... without that message, run in this worksheet:
-- SELECT SYSTEM$FINISH_OAUTH_FLOW('<everything after the ?>');
