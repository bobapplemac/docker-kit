\getenv app_password MINIFLUX_PASSWORD
CREATE ROLE miniflux LOGIN PASSWORD :'app_password';
CREATE DATABASE miniflux OWNER miniflux;
