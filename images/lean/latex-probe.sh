#!/bin/sh
# Fixed offline PDF check. Invoked from the Lean probe's private workspace
# directory; no user source, network, or credential paths are needed.
set -eu
umask 077
export PATH=/usr/bin:/bin
# The system-generated formats must be visible but cannot be modified.
test -r /var/lib/texmf/ls-R
test ! -w /var/lib/texmf
d=$(mktemp -d "$PWD/latex_probe_XXXXXXXX")
trap 'rm -rf -- "$d"' EXIT
cd "$d"
mkdir tmp cache
export HOME="$d" TMPDIR="$d/tmp" XDG_CACHE_HOME="$d/cache"
export TEXMFVAR="$d/texmf-var" TEXMFCONFIG="$d/texmf-config" VARTEXFONTS="$d/fonts"
# Check the standard engines and package discovery.
for tool in pdflatex xelatex lualatex latexmk bibtex biber; do
    "$tool" --version >/dev/null
done
for package in beamer.cls acmart.cls IEEEtran.cls pgfplots.sty algorithm2e.sty; do
    kpsewhich "$package" >/dev/null
done
cat > Probe.tex <<'TEX'
\documentclass{article}
\usepackage{lmodern,amsmath,amsthm,tikz,pgfplots,algorithm2e}
\pgfplotsset{compat=1.18}
\usepackage[backend=biber]{biblatex}
\addbibresource{Probe.bib}
\newtheorem{theorem}{Theorem}
\begin{document}
\begin{theorem}For every integer $n$, $n+0=n$.\end{theorem}
\begin{proof}By the additive identity.\end{proof}
\begin{tikzpicture}
\begin{axis}[width=5cm,height=4cm]
\addplot[domain=0:2]{x^2};
\end{axis}
\end{tikzpicture}
\begin{algorithm}[H]
\KwIn{An integer $n$}
\KwOut{$n+0$}
return $n+0$\;
\end{algorithm}
See \cite{probe}.
\printbibliography
\end{document}
TEX
cat > Probe.bib <<'BIB'
@book{probe,
  author = {Example, Alice},
  title = {Reference Probe},
  year = {2025},
  publisher = {Example Press}
}
BIB
# No shell escape, user configuration, or downloads. latexmk runs the
# bibliography processor itself and repeats TeX until references resolve.
if ! latexmk -norc -pdf -pdflatex='pdflatex -no-shell-escape %O %S' \
    -interaction=nonstopmode -halt-on-error -file-line-error Probe.tex >build.log 2>&1; then
    tail -n 80 build.log >&2
    exit 1
fi
test -s Probe.pdf
test -s Probe.bbl
pdftotext Probe.pdf Probe.txt
grep -Fq 'Reference Probe' Probe.txt
printf '%s\n' 'LATEX_PASS: compiled mathematics, TikZ/PGFPlots, algorithm and Biber bibliography'
