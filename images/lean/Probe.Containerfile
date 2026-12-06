# Add the fixed verifier without rebuilding the cached Lean distribution.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER 0:0
COPY probe.sh /usr/local/bin/codex-discord-lean-probe
RUN chmod 755 /usr/local/bin/codex-discord-lean-probe
LABEL io.codex.discord.lean-probe="1"
