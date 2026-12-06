# Overlay the runtime compatibility fix and verifier on cached Mathlib layers.
# Never download or rebuild Mathlib merely to change a launcher.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER 0:0
COPY entrypoint.sh /usr/local/bin/lean
COPY exepath.c /tmp/codex-discord-lean-exepath.c
COPY probe.sh /usr/local/bin/codex-discord-lean-probe
RUN mkdir -p /usr/local/lib \
    && cc -O2 -Wall -Wextra -Werror -fPIC -shared \
         /tmp/codex-discord-lean-exepath.c -o /usr/local/lib/codex-discord-lean-exepath.so \
    && rm -f /tmp/codex-discord-lean-exepath.c \
    && chmod 755 /usr/local/bin/lean /usr/local/bin/codex-discord-lean-probe \
    && cp /usr/local/bin/lean /usr/local/bin/lake \
    && chmod 755 /usr/local/bin/lake /usr/local/lib/codex-discord-lean-exepath.so
LABEL io.codex.discord.lean-probe="2"
