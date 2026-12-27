# Imagem de produção da F.R.I.D.A.Y. (spec 2026-10-18). Debian (glibc) porque o Pipecat e dependências nativas do
# OpenClaw (node-pty, sqlite-vec, onnxruntime...) não têm build para Alpine/musl.
# The System OTA (spec 2026-12-23 §9) builds the same release again with a new BASE digest and SYSTEM_SET; a release
# build gives neither.
ARG BASE=node:24-trixie-slim
FROM ${BASE}

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1

# SYSTEM_SET has no effect on the image: a new value only makes each apt layer run again.
ARG SYSTEM_SET=
RUN : "set ${SYSTEM_SET}" \
 && apt-get update \
 && apt-get -y upgrade \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv ca-certificates curl git jq openssl socat tini \
 && rm -rf /var/lib/apt/lists/*

# OpenClaw, mcporter e o summarize (CLI da skill bundled summarize: resumo de link, vídeo e PDF, com a GEMINI_API_KEY do
# gateway): versões exatas, com tudo o que cada um pede, em package.json + package-lock.json (o Dependabot lê esses dois;
# ele não enxerga versão dentro de um RUN). Instalados em /opt/oc, com links em /usr/local/bin.
COPY package.json package-lock.json /opt/oc/
RUN cd /opt/oc && npm ci --omit=dev --no-audit --no-fund && npm cache clean --force \
 && ln -s /opt/oc/node_modules/.bin/openclaw /usr/local/bin/openclaw \
 && ln -s /opt/oc/node_modules/.bin/mcporter /usr/local/bin/mcporter \
 && ln -s /opt/oc/node_modules/.bin/summarize /usr/local/bin/summarize

# The voice gateway venv installs under voice_gateway/requirements.lock (pip -c: every transitive version is pinned, so a
# rebuild cannot float google-genai, aiortc, websockets or protobuf). server/image/install.sh copies the lock into this
# context; a lock change rebuilds this layer.
# The LiveKit turn detector (voice_gateway/turn_model.py, v1-mini): the model is not in the repo, it is the weights inside
# the livekit-local-inference wheel (numpy is its only dependency), fetched here at build time (pinned in the lock). The
# second RUN loads it once while the network is still there, so a missing or broken model fails the build, not a call.
# requirements-ota.txt holds the pins of the ota items (pipecat among them), which only a release moves.
# The System OTA builds this with nobody there, so no install here takes "the newest" (scripts/check_third_party.py).
# requirements-build.txt pins pip itself (that of Debian refuses the lock of a system set, which has hashes) and what builds
# a library that has only source; without --no-build-isolation pip would fetch the newest setuptools for it.
COPY requirements.lock /opt/pc-requirements.lock
COPY requirements-ota.txt /opt/pc-requirements-ota.txt
COPY requirements-build.txt /opt/pc-requirements-build.txt
RUN python3 -m venv /opt/pc \
 && /opt/pc/bin/pip install --require-hashes -r /opt/pc-requirements-build.txt \
 && /opt/pc/bin/pip install -c /opt/pc-requirements.lock -r /opt/pc-requirements-ota.txt --no-build-isolation
# The gateway runs on Python 3.13 (Debian trixie). A base change that brings another Python fails here, not at a call.
RUN /opt/pc/bin/python -c "import sys; assert sys.version_info[:2] == (3, 13)"
RUN /opt/pc/bin/python -c "from livekit.local_inference import EOT, init_eot; init_eot(); EOT()"

# ffmpeg para o TTS do OpenClaw (01/10): o Gemini TTS devolve PCM, e a nota de voz do Telegram precisa
# de Opus. Antes a Sexta-feira instalava com apt-get dentro do container, e a instalação sumia a cada
# recriação. Camada própria, depois do npm e do pip, para o rebuild não refazer as anteriores.
RUN : "set ${SYSTEM_SET}" \
 && apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg chromium openssh-client \
 && rm -rf /var/lib/apt/lists/*

# SSH para o HAOS e o LXC media: o OpenSSH lê o known_hosts de /root (pasta do usuário), não do $HOME.
RUN printf 'Host *\n  UserKnownHostsFile /srv/friday/home/.ssh/known_hosts\n  IdentityFile /srv/friday/secrets/haos_ssh\n' \
      > /etc/ssh/ssh_config.d/friday.conf

COPY run.sh /run.sh
COPY gateway_loop.sh /gateway_loop.sh
COPY avulsos.sh /avulsos.sh
COPY remendo_pool.sh /remendo_pool.sh
COPY haos_links.sh /haos_links.sh
# Samba do HAOS só em /mnt/haos (desacoplamento de 19/10): /share é LOCAL, com o apelido do HOME (compose) e atalhos para
# /mnt/haos/share/<pasta>; os fixos abaixo são os que o bot e a memória usam, o run.sh acrescenta o resto a cada partida.
RUN mkdir -p /share && ln -s /mnt/haos/config /homeassistant \
 && for n in .claude CLAUDE.md claude-voice friday alexa-rotinas alexa-uso; do ln -s /mnt/haos/share/$n /share/$n; done
RUN chmod +x /run.sh

# onnxruntime >= 1.29 sends telemetry to Microsoft at import. Last, so the layers above stay in the cache.
ENV ORT_DISABLE_TELEMETRY=1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/run.sh"]
