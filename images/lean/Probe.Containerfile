# Overlay the native launchers and immutable verifiers on cached Mathlib layers.
# Never download or rebuild Mathlib merely to change a launcher.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER 0:0
COPY entrypoint.sh /usr/local/bin/lean
COPY probe.sh /usr/local/bin/codex-discord-lean-probe
COPY isolation-probe.py /usr/local/lib/codex-discord-isolation-probe.py
RUN rm -f /usr/local/lib/codex-discord-lean-exepath.so \
    && chmod 755 /usr/local/bin/lean /usr/local/bin/codex-discord-lean-probe \
    && cp /usr/local/bin/lean /usr/local/bin/lake \
    && chmod 755 /usr/local/bin/lake \
    && chmod 644 /usr/local/lib/codex-discord-isolation-probe.py
LABEL io.codex.discord.lean-probe="3"
