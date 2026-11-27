---
title: "Network Egress Isolation (Docker)"
description: "Segment Docker networks so the agent sandbox can only reach allowlisted hosts"
---

# Network Egress Isolation for Docker Deployments

When running Hermes inside Docker, the default `network_mode: host` gives the
agent process unrestricted outbound network access. This guide shows how to
segment traffic so the agent core can only reach the services it needs, while
blocking arbitrary outbound connections.

This is primarily a defense against prompt injection attacks that attempt to
exfiltrate data via `curl`, `wget`, or raw HTTP from tool-generated shell
commands.

## Threat Model

The Hermes [SECURITY.md](https://github.com/NousResearch/hermes-agent/blob/main/SECURITY.md) §2 defines the trust model. The
terminal backend is the primary execution boundary. However, when running with
`network_mode: host`, any command the agent executes can reach any endpoint on
the network, including external ones.

Network egress isolation adds a second layer: even if a malicious command
executes inside the container, it cannot reach endpoints outside the
explicitly allowlisted set.

## Architecture

```
┌─────────────────────────────────────────────┐
│  Docker Network: internal (no internet)     │
│                                             │
│   ┌──────────────┐   ┌──────────────────┐   │
│   │ hermes-agent │   │ hermes-dashboard │   │
│   └──────┬───────┘   └────────┬─────────┘   │
│          │                    │              │
│          ▼                    │              │
│   ┌──────────────┐            │              │
│   │ hermes-gtw   │◄───────────┘              │
│   └──────┬───────┘                           │
│          │                                   │
└──────────┼───────────────────────────────────┘
           │
┌──────────┼───────────────────────────────────┐
│  Docker Network: egress (internet-capable)   │
│          │                                   │
│          ▼                                   │
│   ┌─────────────────┐                        │
│   │ egress-proxy     │──► allowlisted hosts  │
│   │ (squid / envoy)  │                       │
│   └─────────────────┘                        │
└──────────────────────────────────────────────┘
```

Two Docker networks:

- **`internal`** — no default route, no internet access. The agent, dashboard,
  and gateway run here.
- **`egress`** — has internet access. Only services that need to reach external
  APIs are attached to this network.

The gateway service is dual-homed (attached to both networks) so it can
receive inbound messages from Telegram/Slack/etc. and forward them to the
agent on the internal network.

## Compose Configuration

Override the default `docker-compose.yml` with a
`docker-compose.override.yml`:

```yaml
# docker-compose.override.yml
# Network egress isolation for production deployments.
#
# Usage:
#   HERMES_UID=$(id -u) HERMES_GID=$(id -g) docker compose up -d
#
# This overrides network_mode: host with isolated Docker networks.

networks:
  internal:
    driver: bridge
    internal: true          # no default route, no internet
  egress:
    driver: bridge

services:
  gateway:
    network_mode: ""        # clear the host-mode default
    networks:
      - internal
      - egress              # needs outbound for Telegram, LLM APIs
    ports:
      - "127.0.0.1:9119:9119"   # dashboard proxy, localhost only

  dashboard:
    network_mode: ""
    networks:
      - internal            # internal only, no egress needed
```

### With an Egress Proxy (Recommended)

For tighter control, route all outbound traffic through an HTTP proxy with
an explicit allowlist:

```yaml
# docker-compose.override.yml (with egress proxy)

networks:
  internal:
    driver: bridge
    internal: true
  egress:
    driver: bridge

services:
  gateway:
    network_mode: ""
    networks:
      - internal
      - egress
    environment:
      - HTTP_PROXY=http://egress-proxy:3128
      - HTTPS_PROXY=http://egress-proxy:3128
      - NO_PROXY=hermes,hermes-dashboard,localhost

  dashboard:
    network_mode: ""
    networks:
      - internal

  egress-proxy:
    image: ubuntu/squid:6.10-24.04_edge
    networks:
      - egress
    volumes:
      - ./config/squid-allowlist.conf:/etc/squid/conf.d/allowlist.conf:ro
    restart: unless-stopped
```

Example `config/squid-allowlist.conf`:

```
# Only allow HTTPS CONNECT to these hosts
acl allowed_hosts dstdomain api.openai.com
acl allowed_hosts dstdomain api.anthropic.com
acl allowed_hosts dstdomain openrouter.ai
acl allowed_hosts dstdomain generativelanguage.googleapis.com
acl allowed_hosts dstdomain api.telegram.org
acl allowed_hosts dstdomain api.github.com
acl allowed_hosts dstdomain discord.com

http_access allow CONNECT allowed_hosts
http_access deny all
```

Adjust the allowlist to match your LLM provider and messaging platform.

### RCC-AIS Hermes Chief pilot

The RCC-AIS Hermes Chief deployment keeps the agent on Docker `internal`
networks with no direct external DNS or internet route. A dual-homed Squid
container is the sole egress bridge. Its current Phase 1 policy permits
`.openrouter.ai`, `auth.openai.com`, and `chatgpt.com` only through HTTPS
CONNECT on TCP 443. OpenAI/Codex traffic is end-to-end TLS tunneled; TLS
interception and SSL bump are not used. `169.254.169.254` and other
non-allowlisted destinations remain denied.

This narrow policy supports OpenAI subscription OAuth, token refresh, Codex
inference, and the Codex model catalog without enabling general web access.
Broader research, GitHub, MCP, SaaS, and download access require separate
approval and policy work. The deployed policy is owned by the
`RCC-AIS/hermes-runtime` repository's `egress/squid.conf`; the runtime image
must not be treated as the source of truth.

Material AI Stack changes require reconciled Plane/GitHub tracking where the
project convention requires it, canonical documentation, validation evidence,
and commit references before they are considered complete. Emergency changes
may be implemented first but must be reconciled immediately afterward.

## Validating the Setup

After bringing up the stack, verify isolation:

```bash
# From the agent container: this should FAIL (no egress)
docker compose exec gateway \
  curl -sf --max-time 5 https://example.com && echo "FAIL: egress not blocked" || echo "OK: egress blocked"

# From the agent container: this should SUCCEED (internal network)
docker compose exec gateway \
  curl -sf --max-time 5 http://hermes-dashboard:9119/health && echo "OK: internal reachable" || echo "FAIL"

# If using egress proxy: this should SUCCEED (allowlisted)
docker compose exec gateway \
  curl -sf --max-time 5 --proxy http://egress-proxy:3128 https://api.openai.com/v1/models && echo "OK" || echo "FAIL"
```

## Limitations

- **DNS resolution:** The `internal` network can still resolve external DNS
  names unless you also run a local DNS resolver that blocks external queries.
  For most threat models this is acceptable since DNS resolution alone does not
  exfiltrate meaningful data.

- **Not a substitute for sandbox backends:** This guide isolates the agent
  *container's* network. If you use the default local terminal backend, tool
  commands execute inside the same container. For stronger isolation, combine
  network segmentation with a sandboxed terminal backend (Docker, Modal,
  Daytona).

- **Platform adapters need egress:** The gateway service needs outbound access
  to reach messaging platform APIs. If you add new platform adapters, add their
  API endpoints to the proxy allowlist.

## Related

- [SECURITY.md](https://github.com/NousResearch/hermes-agent/blob/main/SECURITY.md) — Hermes trust model and vulnerability reporting
- [Docker](../docker.md) — running Hermes in a container
- [Egress proxy](iron-proxy.md) — credential-injection firewall for the sandbox
- [docker-compose.yml](https://github.com/NousResearch/hermes-agent/blob/main/docker-compose.yml) — default compose configuration
