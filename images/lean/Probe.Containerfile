# Overlay the native launchers and immutable verifiers on cached Mathlib layers.
# Never download or rebuild Mathlib merely to change a launcher.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER 0:0
ARG INSTALL_LATEX=1
# Install TeX only when the selected parent lacks this package-set revision.
RUN if [ "$INSTALL_LATEX" = 1 ]; then \
        apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        texlive-latex-base texlive-latex-recommended texlive-latex-extra \
        texlive-science texlive-pictures texlive-bibtex-extra texlive-publishers \
        texlive-fonts-recommended texlive-xetex texlive-luatex lmodern \
        latexmk biber poppler-utils \
        && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    fi
# Copy the small source files together, then install explicit permissions.
COPY entrypoint.sh probe.sh latex-probe.sh isolation-probe.py /tmp/codex-discord-probes/
RUN rm -f /usr/local/lib/codex-discord-lean-exepath.so \
    && install -m 755 /tmp/codex-discord-probes/entrypoint.sh /usr/local/bin/lean \
    && install -m 755 /tmp/codex-discord-probes/entrypoint.sh /usr/local/bin/lake \
    && install -m 755 /tmp/codex-discord-probes/probe.sh /usr/local/bin/codex-discord-lean-probe \
    && install -m 755 /tmp/codex-discord-probes/latex-probe.sh /usr/local/bin/codex-discord-latex-probe \
    && install -m 644 /tmp/codex-discord-probes/isolation-probe.py /usr/local/lib/codex-discord-isolation-probe.py \
    && rm -rf /tmp/codex-discord-probes
LABEL io.codex.discord.lean-probe="3" io.codex.discord.latex="1"
