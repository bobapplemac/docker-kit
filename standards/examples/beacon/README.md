# Beacon

A BusyBox initializer copies the starter page only when it is absent. The dependent web server reads the persistent site through a read-only bind. Both containers use the official busybox:1.37 image. Use a regular Docker host with Compose and an available loopback port.

```bash
mkdir -p site
docker compose config --quiet
docker compose up -d --wait
curl -fsS http://127.0.0.1:8080/
docker compose ps --all
```

Expect “Beacon is online.” and a completed seed task. To change the port, copy .env.example to .env before startup and adjust the URL. Edit site/index.html to replace the page. The initializer runs as root and preserves an existing page. Keep the site readable by the server. Use `docker compose down` to remove the containers and default network while retaining the site.

The project uses a private default network for this isolated example. The seed task needs no network, and neither service needs to reach the host. For a separate containerized proxy on a regular host, consider attaching the web service to `docker-internal` with the alias `beacon.docker.internal` and dropping the host publication.
