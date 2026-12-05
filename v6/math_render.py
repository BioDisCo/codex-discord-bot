"""Existing v3.1 Discord math presentation, reused unchanged."""
import asyncio, io, re, secrets, json, os, pathlib, signal, logging
import discord
BASE = pathlib.Path(__file__).resolve().parent.parent
CHILD_ENV = {k: os.environ[k] for k in ('HOME','USER','LOGNAME','PATH','LANG','LC_ALL','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XDG_CONFIG_HOME','XDG_DATA_HOME') if k in os.environ}
async def send_text(destination, text):
    # Slice conservatively for Discord's character limit, including astral Unicode.
    while text:
        cut = min(len(text), 900)
        if len(text) > 900:
            boundary = text.rfind("\n", 350, 900)
            if boundary < 0:
                boundary = text.rfind(" ", 350, 900)
            if boundary >= 0:
                cut = boundary + 1
        chunk, text = text[:cut], text[cut:]
        if not chunk.strip():
            continue
        await destination.send(chunk, allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True)


# Math extraction skips inline and fenced code (including unmatched opening fences).
# Prefer explicit TeX delimiters. Also accept conventional dollar delimiters.
_CODE_OR_MATH = re.compile(
    r"(?P<code>`+)(?:(?!\1)[\s\S])*?(?:\1(?!`)|\Z)"
    r"|(?P<display>(?<!\\)\\\[(?P<display_body>[\s\S]*?)(?<!\\)\\\])"
    r"|(?P<inline>(?<!\\)\\\((?P<inline_body>[^\n]*?)(?<!\\)\\\))"
    r"|(?P<dollars>(?<![\\$])\$\$(?P<dollars_body>[\s\S]*?)(?<!\\)\$\$)"
    r"|(?P<dollar>(?<![\\$])\$(?![\s$])(?P<dollar_body>[^$\n]+?)(?<![\\\s])\$(?![$\d]))"
)
MAX_FORMULAS = 10
MAX_PNG = 2_500_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def extract_math(text):
    formulas = []
    for match in _CODE_OR_MATH.finditer(text):
        if match.group("code") is not None:
            continue
        for key in ("display_body", "inline_body", "dollars_body", "dollar_body"):
            expr = match.group(key)
            if expr is not None:
                expr = expr.strip()
                if expr and len(expr) <= 700:
                    formulas.append(expr)
                break
        if len(formulas) >= MAX_FORMULAS:
            break
    return formulas


async def render_math(formulas):
    if not formulas:
        return None
    name = "codex-math-" + secrets.token_hex(8)
    proc = await asyncio.create_subprocess_exec(
        str(BASE / "run-math"), name, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env=CHILD_ENV, cwd=BASE, start_new_session=True)
    try:
        data, _ = await asyncio.wait_for(
            proc.communicate(json.dumps(formulas, ensure_ascii=False).encode()), timeout=20)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await proc.wait()
        cleanup = await asyncio.create_subprocess_exec(
            "podman", "rm", "-f", "--ignore", name, env=CHILD_ENV,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await cleanup.wait()
        raise
    if proc.returncode != 0 or len(data) > MAX_PNG or not data.startswith(PNG_SIGNATURE):
        return None
    return data


# Conservative Unicode conversion for simple inline TeX emitted despite the prompt.
# Unsupported structures retain their exact TeX source; never silently approximate.
SYMBOLS = {
    "alpha":"α", "beta":"β", "gamma":"γ", "delta":"δ", "epsilon":"ε", "varepsilon":"ϵ",
    "zeta":"ζ", "eta":"η", "theta":"θ", "vartheta":"ϑ", "iota":"ι", "kappa":"κ",
    "lambda":"λ", "mu":"μ", "nu":"ν", "xi":"ξ", "pi":"π", "rho":"ρ", "varrho":"ϱ",
    "sigma":"σ", "tau":"τ", "upsilon":"υ", "phi":"ϕ", "varphi":"φ", "chi":"χ", "psi":"ψ",
    "omega":"ω", "Gamma":"Γ", "Delta":"Δ", "Theta":"Θ", "Lambda":"Λ", "Xi":"Ξ",
    "Pi":"Π", "Sigma":"Σ", "Upsilon":"Υ", "Phi":"Φ", "Psi":"Ψ", "Omega":"Ω",
    "le":"≤", "leq":"≤", "ge":"≥", "geq":"≥", "ne":"≠", "neq":"≠",
    "in":"∈", "notin":"∉", "subset":"⊂", "subseteq":"⊆", "supset":"⊃", "supseteq":"⊇",
    "cup":"∪", "cap":"∩", "setminus":"∖", "emptyset":"∅", "varnothing":"∅",
    "times":"×", "cdot":"·", "pm":"±", "mp":"∓", "div":"÷", "infty":"∞",
    "to":"→", "rightarrow":"→", "leftarrow":"←", "leftrightarrow":"↔", "mapsto":"↦",
    "Rightarrow":"⇒", "Leftarrow":"⇐", "Leftrightarrow":"⇔", "implies":"⇒", "iff":"⇔",
    "forall":"∀", "exists":"∃", "neg":"¬", "land":"∧", "lor":"∨", "wedge":"∧", "vee":"∨",
    "approx":"≈", "sim":"∼", "simeq":"≃", "equiv":"≡", "propto":"∝", "ll":"≪", "gg":"≫",
    "ldots":"…", "cdots":"⋯", "partial":"∂", "nabla":"∇", "circ":"∘",
    "mid":"∣", "vert":"|", "Vert":"‖", "lVert":"‖", "rVert":"‖", "lvert":"|", "rvert":"|",
    "oplus":"⊕", "otimes":"⊗", "perp":"⊥", "top":"⊤", "bot":"⊥",
    "sin":"sin", "cos":"cos", "log":"log", "ln":"ln", "exp":"exp", "min":"min", "max":"max",
    "lim":"lim", "det":"det", "gcd":"gcd",
}
BLACKBOARD = dict(zip("RNCZQHP", "ℝℕℂℤℚℍℙ"))
SUBSCRIPT = dict(zip("0123456789+-=()aeijoruvxhk lmn pst".replace(" ", ""),
                     "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑᵢⱼₒᵣᵤᵥₓₕₖₗₘₙₚₛₜ"))
SUPERSCRIPT = dict(zip("0123456789+-=()in", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁱⁿ"))
SUPERSCRIPT.update({"a":"ᵃ", "b":"ᵇ", "c":"ᶜ", "d":"ᵈ", "e":"ᵉ", "f":"ᶠ", "g":"ᵍ", "h":"ʰ", "j":"ʲ", "k":"ᵏ", "l":"ˡ", "m":"ᵐ", "o":"ᵒ", "p":"ᵖ", "r":"ʳ", "s":"ˢ", "t":"ᵗ", "u":"ᵘ", "v":"ᵛ", "w":"ʷ", "x":"ˣ", "y":"ʸ", "z":"ᶻ"})


def unicode_inline(expr):
    if not expr or len(expr) > 160:
        return None
    # These are genuine formatting commands, not arbitrary TeX macros.
    expr = re.sub(r"\\mathbb\s*(?:\{([RNCZQHP])\}|([RNCZQHP])(?![A-Za-z]))",
                  lambda m: BLACKBOARD[m.group(1) or m.group(2)], expr)
    expr = re.sub(r"\\(?:mathrm|operatorname|text)\{([A-Za-z][A-Za-z ]*)\}", r"\1", expr)
    expr = re.sub(r"\\(?:left|right)(?=\s*(?:[()\[\]|]|\\(?:[{}|]|lvert|rvert|lVert|rVert|vert|Vert)))", "", expr)
    expr = re.sub(r"\\([,;! ])", lambda m: "" if m.group(1) == "!" else " ", expr)
    # Use a space around operator commands so adjacent tokens stay distinct.
    operators = {"≤","≥","≠","∈","∉","⊂","⊆","⊃","⊇","∪","∩","∖","×","·","±","∓","÷","→","←","↔","↦","⇒","⇐","⇔","∧","∨","≈","∼","≃","≡","∝","≪","≫","∣","⊕","⊗","∘"}
    def symbol(m):
        value = SYMBOLS.get(m.group(1))
        if value is None:
            return m.group(0)
        return f" {value} " if value in operators else (value + " " if m.group(1) in {"forall", "exists", "sin", "cos", "log", "ln", "exp", "min", "max", "lim", "det", "gcd"} else value)
    expr = re.sub(r"\\([A-Za-z]+)(?:[ \t]+)?", symbol, expr)
    expr = expr.replace(r"\|", "‖").replace(r"\{", "⦃").replace(r"\}", "⦄")
    def index(m):
        table = SUPERSCRIPT if m.group(1) == "^" else SUBSCRIPT
        value = m.group(2) or m.group(3)
        return "".join(table[x] for x in value) if all(x in table for x in value) else m.group(0)
    expr = re.sub(r"([_^])(?:\{([^{}]+)\}|([A-Za-z0-9]))", index, expr)
    if re.search(r"[\\{}_^`$]", expr):
        return None
    # Escape Markdown-significant characters only when actually required.
    # '<' and '>' are safe inside prose except mention-like text, which remains
    # disabled at the API boundary via AllowedMentions.none().
    expr = expr.replace("⦃", "{").replace("⦄", "}")
    return re.sub(r"\s+", " ", expr).strip().replace("*", r"\*")


def inline_tex(expr, original):
    converted = unicode_inline(expr)
    if converted is not None:
        return converted
    # Preserve exact unsupported notation in code formatting, if possible.
    return "`" + original + "`" if "`" not in original else original


def math_parts(text):
    """Yield ('text', literal) or ('display', TeX) in original order."""
    pos = 0
    for match in _CODE_OR_MATH.finditer(text):
        if match.start() > pos:
            yield "text", text[pos:match.start()]
        pos = match.end()
        if match.group("code") is not None:
            yield "text", match.group(0)
            continue
        for key in ("display_body", "dollars_body", "inline_body", "dollar_body"):
            expr = match.group(key)
            if expr is not None:
                expr = expr.strip()
                if key in {"display_body", "dollars_body"} and expr and len(expr) <= 700:
                    yield "display", expr
                else:
                    yield "text", inline_tex(expr, match.group(0)) if key in {"inline_body", "dollar_body"} else match.group(0)
                break
    if pos < len(text):
        yield "text", text[pos:]


async def send_answer(destination, text, math_enabled):
    if not math_enabled:
        await send_text(destination, text)
        return
    # Post the prose preceding each display equation with its image attached.
    # Discord places the attachment immediately below that prose. The following
    # message resumes the argument. No equation appendix and no duplicate TeX.
    prose = ""
    count = 0
    for kind, value in math_parts(text):
        if kind == "text":
            prose += value
            continue
        raw = r"\[" + value + r"\]"
        if count >= MAX_FORMULAS:
            prose += "\n" + raw + "\n"
            continue
        count += 1
        try:
            data = await render_math([value])
        except Exception as e:
            logging.warning("Equation rendering failed (%s); source retained", type(e).__name__)
            data = None
        if data is None:
            prose += "\n" + raw + "\n"
            continue
        # Keep the text and image together when possible. For long prose,
        # post complete earlier chunks before the final attachment message.
        while len(prose) > 900:
            cut = prose.rfind("\n", 0, 900)
            if cut < 350:
                cut = prose.rfind(" ", 0, 900)
            if cut < 350:
                cut = 900
            chunk, prose = prose[:cut], prose[cut:]
            if chunk.strip():
                await send_text(destination, chunk)
        content = prose.strip() or None
        try:
            with io.BytesIO(data) as image:
                await destination.send(content, file=discord.File(image, filename=f"codex-equation-{count}.png",
                    description=raw), allowed_mentions=discord.AllowedMentions.none(), suppress_embeds=True)
        except discord.HTTPException as e:
            logging.warning("Equation attachment failed (%s); source retained", type(e).__name__)
            prose += "\n" + raw + "\n"
        else:
            prose = ""
    if prose.strip():
        await send_text(destination, prose.strip())


