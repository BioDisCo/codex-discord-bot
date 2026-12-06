# Overlay the native launchers and immutable verifiers on cached Mathlib layers.
# Never download or rebuild Mathlib merely to change a launcher.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER 0:0
# Install the document toolchain on the existing Mathlib image, without
# fetching another Mathlib cache or the enormous texlive-full distribution.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    texlive-latex-base texlive-latex-recommended texlive-latex-extra \
    texlive-science texlive-pictures texlive-bibtex-extra texlive-publishers \
    texlive-fonts-recommended texlive-xetex texlive-luatex lmodern \
    latexmk biber poppler-utils \
    && apt-get clean && rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /usr/local/bin/lean
COPY probe.sh /usr/local/bin/codex-discord-lean-probe
COPY latex-probe.sh /usr/local/bin/codex-discord-latex-probe
COPY isolation-probe.py /usr/local/lib/codex-discord-isolation-probe.py
RUN rm -f /usr/local/lib/codex-discord-lean-exepath.so \
    && chmod 755 /usr/local/bin/lean /usr/local/bin/codex-discord-lean-probe /usr/local/bin/codex-discord-latex-probe \
    && cp /usr/local/bin/lean /usr/local/bin/lake \
    && chmod 755 /usr/local/bin/lake \
    && chmod 644 /usr/local/lib/codex-discord-isolation-probe.py
LABEL io.codex.discord.lean-probe="3" io.codex.discord.latex="1"
