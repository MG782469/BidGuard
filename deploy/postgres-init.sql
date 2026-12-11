-- Runs once when the Postgres volume is first created.
-- bidguard (owner, superuser in this image) runs migrations; the API and workers log in as bidguard_app,
-- which owns nothing and is not a superuser, so row-level security policies apply to every query it makes.
CREATE ROLE bidguard_app LOGIN PASSWORD 'bidguard_app_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
