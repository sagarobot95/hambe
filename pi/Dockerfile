# Hambe's orchestrator: Pi (pi.dev), pinned. Only Pi and ordinary build tools live here: no cloud CLIs and no logins.
# Built by bin/hambe. For a project that needs more tools, build on top of it and set HAMBE_PI_IMAGE.
FROM node:24-bookworm-slim AS node
ARG PI_VERSION
RUN npm install -g --ignore-scripts @earendil-works/pi-coding-agent@${PI_VERSION}

FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends \
      bash build-essential ca-certificates curl fd-find file git jq less patch procps python3 python3-pip \
      python3-pytest python3-venv python3-yaml ripgrep shellcheck unzip \
  && rm -rf /var/lib/apt/lists/* && ln -s /usr/bin/fdfind /usr/local/bin/fd
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN cd /usr/local/lib/node_modules \
  && ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
  && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
  && ln -s "/usr/local/lib/node_modules/@earendil-works/pi-coding-agent/$(node -p 'const b=require("./@earendil-works/pi-coding-agent/package.json").bin; typeof b==="string"?b:b.pi')" /usr/local/bin/pi \
  && chmod +x "$(readlink -f /usr/local/bin/pi)" && pi --version
ENTRYPOINT ["pi"]
