# Illustrative Compose patterns

These fragments demonstrate conventions, not tested complete deployments. Verify image-specific directories, ownership, ports and config before using. Create sources first, set actual host name, and ensure the regular external bridge exists.

Single service /opt/caddy/compose.yaml:
```yaml
name: caddy
services:
  caddy:
    image: caddy:latest
    hostname: "${DOCKER_HOSTNAME:?Set host name}-caddy"
    restart: unless-stopped
    ports:
      - "80:80/tcp"
      - "443:443/tcp"
      - "443:443/udp"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - ./data:/data
      - ./config:/config
    networks: { docker-internal: { aliases: ["caddy.docker.internal"] } }
networks:
  docker-internal:
    external: true
    name: docker-internal
```

Multi-service layout: /opt/litellm/compose.yaml, .env, litellm/config.yaml, postgres/data/. Primary alias litellm.docker.internal and hostname `${DOCKER_HOSTNAME}-litellm`; secondary alias litellm-postgres.docker.internal and hostname `${DOCKER_HOSTNAME}-litellm-postgres`. Expose 4000/tcp and 5432/tcp respectively; Caddy upstream `http://litellm.docker.internal:4000`. No host publication needed. Use verified postgres image version and data path/UID; do not assume the same data path for every major release.

Networkless fragment:
```yaml
name: example
services:
  app:
    image: example/app:latest # placeholder
    hostname: "${DOCKER_HOSTNAME:?Set host name}-example"
    network_mode: host
    restart: unless-stopped
    x-listen-ports: ["8080/tcp"]
    volumes:
      - ./config:/config
```

External application storage: /opt/plex/config -> /mnt/local-nvme/plex/config; /opt/plex/movies -> /mnt/moosefs/media/movies. Compose mounts ./config:/config and ./movies:/movies:ro. Verify mounts before start. Backup preserve archives links; include archives actual contents and restores ordinary paths.

Optional trusted setup fragment:
```yaml
x-setup: |
  set -euo pipefail
  install -d -m 0755 ./config ./data
```
Run only after review from stack root, e.g. `yq -r '.x-setup' compose.yaml | bash` (ensure correct yq implementation and extension exists). Image-specific permissions must be verified and documented; never blindly change existing data ownership.
