-- MCP clients sign in with OAuth only (client ID metadata documents): static uck_ tokens and dynamically registered
-- clients are gone. Their secrets were stored only as hashes.
DROP TABLE IF EXISTS api_token_meta;
DROP TABLE IF EXISTS api_tokens;
DROP TABLE IF EXISTS oauth_clients;
