"""Pure role routing for LLM proxy.

This module determines the routing of LLM requests to providers (Anthropic, MiniMax, GLM)
based on the active mode and the model role (THINK, ACT, or unknown).

DESIGN PHILOSOPHY:
The router is a transparent tunnel — it does not orchestrate phases or hold state.
The gerarchia THINK/ACT/VERIFY/escalation is configured globally on the client
(~/.claude/CLAUDE.md), not in this module. This function is a simple LOOKUP:
given the mode and the model name, return (provider, model_override).

A model_override of None means: do not rewrite the "model" field — forward the
original model name to the provider as-is (used for Anthropic, which handles
version negotiation server-side).
"""
import os

# ── Model role families ────────────────────────────────────────────────────────
# These are the prefixes that identify a model's role.
_THINK_MODELS = ("claude-opus", "claude-sonnet", "claude-fable")
_ACT_MODELS = ("claude-haiku",)

# GPT_MODE_THINK: l'UNICO modello locale della modalità `gpt` — serve sia il
# THINK sia l'ACT (decisione utente 2026-08-18). Deve essere un modello GIA'
# RESIDENTE in memoria: la modalità nasce per non pagare mai un carico/scarico.
# Default `code-max` = llama-qcnext.service su :8083 (persistente), l'unico
# residente stabile. `coder-abliterated` (:8085) e' stato escluso come THINK
# separato: 40 GB di GTT in piu' con la macchina al 99% di RAM.
# Per puntarla altrove senza toccare il codice:
#   AIROUTER_GPT_MODEL=<modello>
# Verifica cosa è servito davvero:
#   curl -s -H "Authorization: Bearer $KEY" http://127.0.0.1:4000/v1/models
GPT_MODE_THINK = os.environ.get("AIROUTER_GPT_MODEL", "coder-next-ablit")

# ── Provider model overrides ───────────────────────────────────────────────────
MINIMAX_THINK = "MiniMax-M3"
MINIMAX_ACT = "MiniMax-M2.7"
GLM_THINK = "glm-5.3"
GLM_ACT = "glm-4.7"
# qwen3.8-max: e' il piu' recente della linea max e il probe live del
# 2026-08-03 lo trova DISPONIBILE sull'account (HTTP 200), insieme a
# 3.7-max. Si usa il piu' nuovo.
QWEN_THINK = "qwen3.8-max"
QWEN_ACT = "deepseek-v4.1-flash"  # cascade policy §2.1 (file ~/.claude/prompts/qwen-hierarchy-policy-prompt.md); qwen3.8-flash VIETATO §2.4 (timeout)
# mixaq ACT: cascade della policy ~/.claude/prompts/qwen-hierarchy-policy-prompt.md
# §2.1 (stessa cascade di qwen pura): deepseek-v4.1-flash -> kimi-k2.7-code -> deepseek-v4-pro -> qwen3.8-max
# (scala di 1 livello dopo 2 fail; ogni task resetta al livello 1; se serve vision
# salta il livello 3). qwen3.8-flash NON è il default mixaq: §2.4 lo vieta (timeout).
# I 4 modelli della cascade sono SERVITI dal token-plan (probe 2026-10-09). Vale
# per qwen pura E mixaq: stesso esecutore, cambia solo il THINK (Qwen vs Anthropic).
MIXAQ_ACT = QWEN_ACT
# Unico modello locale (scelta utente 2026-10-04 "tieni solo coder-next-ablit"):
# Qwen3-Coder-Next 80B abliterato servito da Ollama (:11434), mappato in LiteLLM
# come `coder-next-ablit`. Usato da local, mix-al e gpt — una sola copia in
# memoria. Il provider 'local' NON ha un THINK: in mix-al/gpt il THINK resta su
# Anthropic. `code-max` (llama.cpp) dismesso per non tenere due copie dello
# stesso 80B (~55 GB l'una) su un APU a memoria unica.
LOCAL_ACT = "coder-next-ablit"
# LOCAL_ACT_FAST era code-fast (Laguna XS 2.1, 33B-A3B via Ollama), esecutore ACT
# di local e mix-al dal 2026-08-17. Rimosso il 2026-08-19 per decisione utente: in
# locale si usa solo code-max. Due modelli locali insieme si contendono la stessa
# memoria — su questo APU la GPU pesca dalla RAM di sistema — ed e' la coabitazione
# che ha causato i lockup da saturazione GTT. L'alias resta puntato a code-max
# perche' e' citato altrove; non introdurre un secondo modello locale senza motivo.
LOCAL_ACT_FAST = LOCAL_ACT
# Alias storico: era il modello della sola `local`, ora coincide con LOCAL_ACT
# (tutto il coding locale è su coder-next-ablit). Tenuto per i riferimenti esistenti.
# 2026-12-08 (Eros): la modalità `local` pura usa Qwen4-35B-A3B abliterated Q4 su Strata
# (on-demand :8123, LiteLLM `qwen4-strata`). mix-al/mixql/gpt restano su LOCAL_ACT.
LOCAL_PURE = "qwen4-strata"
# Modelli locali configurati: chiesti per nome restano quelli (KRE-29067). Ogni
# altro nome va sul modello ACT della modalità, per non caricarne un secondo.
LOCAL_MODELS = (LOCAL_PURE, LOCAL_ACT, "coder-abliterated")


# ── Role constants ─────────────────────────────────────────────────────────────
ROLE_THINK = "think"
ROLE_ACT = "act"
ROLE_UNKNOWN = "unknown"

# Le fasi della gerarchia sono TRE (THINK, ACT, VERIFY) ma i ruoli di routing
# sono DUE. Non è una dimenticanza: il VERIFY lo esegue sempre lo stesso modello
# che ha fatto il THINK, quindi la richiesta di verifica arriva qui con lo stesso
# nome di modello (es. claude-opus-5) e ricade su ROLE_THINK — cioè esattamente
# sul provider giusto. Una terza riga in ROUTING_TABLE sarebbe un duplicato di
# quella del THINK, con il rischio che le due divergano nel tempo.
# ROLE_VERIFY esiste per rendere leggibile questa scelta nel codice chiamante.
ROLE_VERIFY = ROLE_THINK

# ── Routing table (data-driven, not if/elif) ──────────────────────────────────
# Keyed by (mode, role) → (provider, model_override)
ROUTING_TABLE = {
    ("anthropic", ROLE_THINK): ("anthropic", None),
    ("anthropic", ROLE_ACT): ("anthropic", None),
    ("minimax", ROLE_THINK): ("minimax", MINIMAX_THINK),
    ("minimax", ROLE_ACT): ("minimax", MINIMAX_ACT),
    ("glm", ROLE_THINK): ("glm", GLM_THINK),
    ("glm", ROLE_ACT): ("glm", GLM_ACT),
    ("qwen", ROLE_THINK): ("qwen", QWEN_THINK),
    ("qwen", ROLE_ACT): ("qwen", QWEN_ACT),
    ("mix-am", ROLE_THINK): ("anthropic", None),
    ("mix-am", ROLE_ACT): ("minimax", MINIMAX_ACT),
    # mix-am-2: routing IDENTICO a mix-am (THINK->Anthropic, ACT->MiniMax). La
    # differenza e' tutta in enforce_hierarchy (deny mode-specific, vedi ~/.claude/hooks/):
    # chiude Edit/Write/Bash-redirect/micro-edit per forzare la delega a m3-code.
    ("mix-am-2", ROLE_THINK): ("anthropic", None),
    ("mix-am-2", ROLE_ACT): ("minimax", MINIMAX_ACT),
    ("mix-ag", ROLE_THINK): ("anthropic", None),
    ("mix-ag", ROLE_ACT): ("glm", GLM_ACT),
    # ultra (14a modalita'): THINK/VERIFY su Anthropic per il contesto ampio (1M),
    # ACT su GLM-4.7 per esplorazione/analisi/leggere. Il codice NON passa dal router:
    # m3-code/m3x/m3-fanout saltano il proxy. E' il gap che mix-ag-2 non copre (là
    # il codice ricade su GLM, che non ha CLI di coding). GLM ha ~200k di contesto e
    # ci sbatterebbe contro per task immensi; il main gira a ~202k medi (misurato).
    # MiniMax codice via CLI perche' e' 9x piu' economico in input e il 67% del suo
    # costo NON e' cachato (contro l'83% recuperato da GLM). GLM oggi e' quasi
    # inutilizzato (970 richieste/7gg vs 11.449 MiniMax): la quota Anthropic si
    # esaurisce proprio sui task immensi, e qui GLM si prende l'ACT.
    ("ultra", ROLE_THINK): ("anthropic", None),
    ("ultra", ROLE_ACT): ("glm", GLM_ACT),
    ("mix-gm", ROLE_THINK): ("glm", GLM_THINK),
    ("mix-gm", ROLE_ACT): ("minimax", MINIMAX_ACT),
    # mix-gm-2: routing identico a mix-gm (THINK->GLM, ACT->MiniMax). Differenza
    # in enforce_hierarchy (deny mode-specific, delega a m3-code).
    ("mix-gm-2", ROLE_THINK): ("glm", GLM_THINK),
    ("mix-gm-2", ROLE_ACT): ("minimax", MINIMAX_ACT),
    ("mix-al", ROLE_THINK): ("anthropic", None),
    ("mix-al", ROLE_ACT): ("local", LOCAL_ACT_FAST),
    # mixaq (token-plan Qwen): THINK su Anthropic (scelta manuale /model), ACT su
    # Qwen con la cascade della policy §2.1 (default deepseek-v4.1-flash, ladder
    # agent-side scelta dal THINK). Mirror di mix-am/mix-ag/mix-al; deny-mode.
    ("mixaq", ROLE_THINK): ("anthropic", None),
    ("mixaq", ROLE_ACT): ("qwen", MIXAQ_ACT),
    # mixql: THINK su Qwen (qwen3.8-max, 1M finestra), ACT sul modello LOCALE.
    # VERIFY lo fa il THINK Qwen (ROLE_VERIFY=ROLE_THINK). Nessun fallback cloud
    # automatico sul locale giu': 502 esplicito, switch solo su decisione agente.
    ("mixql", ROLE_THINK): ("qwen", QWEN_THINK),
    ("mixql", ROLE_ACT): ("local", LOCAL_ACT),
    # local è una modalità pura: THINK/VERIFY e ACT vanno entrambi allo stesso
    # modello (2026-10-04: coder-next-ablit via Ollama/LiteLLM, al posto di
    # code-max; think==act mantiene invariata la logica di reroute).
    ("local", ROLE_THINK): ("local", LOCAL_PURE),
    ("local", ROLE_ACT): ("local", LOCAL_PURE),
    # gpt: MODELLO UNICO, quello gia' residente in memoria (decisione utente
    # 2026-08-18). Il THINK separato coder-abliterated e' stato escluso: teneva
    # 40 GB di GTT con la macchina al 99% di RAM, e col contesto pieno di Claude
    # Code il suo prefill (~250 tok/s su ~104k token di schemi MCP) sforava il
    # LOCAL_TIMEOUT_SEC di 240 s. Un solo modello = zero carico/scarico, zero
    # secondo residente. GPT_MODE_THINK resta configurabile via AIROUTER_GPT_MODEL.
    ("gpt", ROLE_THINK): ("local", GPT_MODE_THINK),
    ("gpt", ROLE_ACT): ("local", GPT_MODE_THINK),
}

# ── Default provider per mode (used for unknown roles) ────────────────────────
# The default is the provider from the ACT column (the executor), with model=None.
_MODE_DEFAULT_PROVIDER = {
    "anthropic": "anthropic",
    "minimax": "minimax",
    "glm": "glm",
    "qwen": "qwen",
    "mix-am": "minimax",
    "mix-am-2": "minimax",
    "mix-ag": "glm",
    "mix-gm": "minimax",
    "mix-gm-2": "minimax",
    "ultra": "glm",
    "mix-al": "local",
    "mixaq": "qwen",
    "mixql": "local",
    "local": "local",
    "gpt": "local",
}

VALID_MODES = ("anthropic", "minimax", "glm", "qwen", "mix-am", "mix-am-2", "mix-ag", "mix-gm", "mix-gm-2", "mix-al", "mixaq", "mixql", "local", "gpt", "ultra")

# Nomi assorbiti in un'altra modalità: accettati in ingresso, mai in VALID_MODES.
MODE_ALIASES = {"mix-ag-2": "mix-ag"}

# ponytail: stima semplice len(body)/4, nessun tokenizer vero
CHARS_PER_TOKEN_ESTIMATE = 4


def reroute_if_oversized(
    mode: str,
    provider: str,
    act_model: str | None,
    body_len: int,
    max_output: int | None = None,
) -> tuple[str, str] | None:
    """Reindirizza su THINK se il body supera la finestra dell'ACT.

    Si applica automaticamente a qualunque modalita' il cui THINK abbia un
    modello esplicito (non None, cioe' non pass-through Anthropic scelto
    dall'utente via /model) CON finestra realmente piu' grande dell'ACT.
    Nessuna whitelist da mantenere: la sicurezza viene dal confronto reale
    delle finestre via get_safe_input_limit, non da un elenco di modalita'.

    Esclude automaticamente: mix-am*/mix-ag* (THINK None, pass-through
    utente), qwen (THINK ha finestra <= ACT, nessun beneficio), local/gpt
    (stesso modello per THINK e ACT), ultra (esclusa esplicitamente: e' a 3
    provider e il reroute li' va valutato a parte, non tramite questa
    funzione generica).

    Restituisce None se non serve reroute, altrimenti (provider, model_think).
    """
    if mode == "ultra" or not act_model:
        return None

    think_provider, think_model = ROUTING_TABLE.get((mode, ROLE_THINK), (None, None))
    if not think_model or think_model == act_model:
        return None  # Anthropic pass-through, o nessuna alternativa reale

    from model_context_map import get_safe_input_limit

    act_limit = get_safe_input_limit(act_model, max_output=max_output)
    think_limit = get_safe_input_limit(think_model, max_output=max_output)
    if think_limit <= act_limit:
        return None  # il THINK non offre piu' spazio, non serve rerouted

    est_tokens = body_len // CHARS_PER_TOKEN_ESTIMATE
    if est_tokens > act_limit:
        return (think_provider, think_model)

    return None


def modes_with_act_provider(provider: str) -> frozenset:
    """Modalita' il cui ESECUTORE (ACT) e' ``provider``.

    Esiste perche' l'elenco a mano si dimentica le modalita' nuove. Il proxy
    teneva ``{"minimax", "mix-am", "mix-gm"}`` scritto a mano per decidere se
    applicare lo shrink proattivo verso il collo di bottiglia MiniMax: quando
    sono arrivate ``mix-am-2`` e ``mix-gm-2`` — stesso routing delle basi —
    nessuno ha aggiornato il set, e mix-am-2 (il 47% del traffico, misurato il
    2026-08-16) e' rimasta senza shrink. Derivandolo da qui, una modalita' nuova
    e' coperta il giorno stesso in cui entra in ``_MODE_DEFAULT_PROVIDER``.
    """
    return frozenset(m for m, p in _MODE_DEFAULT_PROVIDER.items() if p == provider)


# ── Native executor per provider ─────────────────────────────────────────────
# It's the NATIVE EXECUTOR of the provider, never the THINK (the THINK is
# chosen manually by the user, it should never be decided by code).
_NATIVE_EXECUTOR = {
    # ponytail: local ACT = code-max, unico modello locale dal 2026-08-19

    "anthropic": "claude-haiku-5-5",
    "minimax": MINIMAX_ACT,
    "glm": GLM_ACT,
    "qwen": QWEN_ACT,
    "local": LOCAL_ACT_FAST,
}


def model_role(model_name: str | None) -> str:
    """Determine the role of a model based on its name.

    Args:
        model_name: The model name from the client request (e.g., "claude-opus-5").
                   Can be None or empty.

    Returns:
        ROLE_THINK, ROLE_ACT, or ROLE_UNKNOWN.

    Model families are matched case-insensitively on the prefix, allowing for
    version suffixes (e.g., "claude-opus-5", "claude-haiku-4-5-20251001").
    """
    if not model_name:
        return ROLE_UNKNOWN

    model_lower = model_name.lower()

    if any(model_lower.startswith(prefix) for prefix in _THINK_MODELS):
        return ROLE_THINK

    if any(model_lower.startswith(prefix) for prefix in _ACT_MODELS):
        return ROLE_ACT

    return ROLE_UNKNOWN



def model_provider(model_name: str | None) -> str | None:
    """Distinguish a FOREIGN model from an unclassified name.

    A foreign model is one that clearly belongs to a different provider
    (e.g., "MiniMax-M3" belongs to minimax, "claude-opus-5" belongs to anthropic).

    An unclassified name should NEVER be rewritten: this is the case of
    legacy Claude names like "claude-3-5-sonnet-20241022", which Anthropic
    also knows even if they don't match the role prefixes.

    Args:
        model_name: The model name to classify.

    Returns:
        "anthropic", "minimax", "glm", "qwen" or None if unclassified.
    """
    if not model_name:
        return None

    model_lower = model_name.lower()

    if model_lower.startswith("claude"):
        return "anthropic"
    if "minimax" in model_lower:
        return "minimax"
    if model_lower.startswith("glm"):
        return "glm"

    # Prima dei prefissi remoti: `qwen4-strata` inizia per "qwen" ma è locale.
    if model_lower in LOCAL_MODELS:
        return "local"

    # qwen* = LLM, qwq/qvq = legacy reasoning/visione, wan* = immagini,
    # happyhorse* = video (modelli dei servizi nativi Model Studio).
    if model_lower.startswith(("qwen", "qwq", "qvq", "wan", "happyhorse")):
        return "qwen"

    # Modelli locali (LiteLLM/llama.cpp su questa macchina): confronto ESATTO o
    # startswith, mai `in`, per non catturare per sbaglio altri nomi. Serve
    # all'isolamento fra modalita': un modello locale non va mai a un provider remoto.
    if model_lower in ("code-max", "code-max-ollama") or model_lower.startswith("qcnext"):
        return "local"

    return None


def _nativize(mode: str, provider: str, override: str | None, model_name: str | None) -> str | None:
    """Apply nativization: replace foreign model with provider's native executor if needed."""
    if override is not None:
        return override

    # Locale: resta solo un modello configurato chiesto per nome (None = non
    # riscrivere). Stranieri, dismessi (code-max, qcnext*) e sconosciuti vanno
    # sul modello usato dall'ACT della modalità.
    if provider == "local":
        if model_name and model_name.lower() in LOCAL_MODELS:
            return None
        return ROUTING_TABLE[(mode, ROLE_ACT)][1]

    foreign = model_provider(model_name)
    if foreign is not None and foreign != provider:
        return _NATIVE_EXECUTOR[provider]

    return override


def resolve_route(mode: str, model_name: str | None) -> tuple[str, str | None]:
    """Resolve the routing for a given mode and model.

    Args:
        mode: The active mode (must be one of VALID_MODES or MODE_ALIASES).
        model_name: The model name from the client request (e.g., "claude-opus-5").

    Returns:
        A tuple (provider, model_override):
        - provider: one of "anthropic", "minimax", "glm"
        - model_override: the model name to use (or None to keep the original)

    Raises:
        ValueError: if mode is not in VALID_MODES or MODE_ALIASES.

    Note:
        A pure mode should never call a model from another provider (user rule 2026-08-01).
        If the resolved model is foreign to the provider, it will be replaced with the
        provider's native executor model.
    """
    mode = MODE_ALIASES.get(mode, mode)
    if mode not in VALID_MODES:
        raise ValueError(
            f"Invalid mode: {mode!r}. Valid modes are: {', '.join(VALID_MODES)}"
        )

    role = model_role(model_name)

    # First try to lookup (mode, role) in the table
    if (mode, role) in ROUTING_TABLE:
        provider, override = ROUTING_TABLE[(mode, role)]
        return (provider, _nativize(mode, provider, override, model_name))

    # If role is unknown, use the mode's default provider with model=None
    if role == ROLE_UNKNOWN:
        provider = _MODE_DEFAULT_PROVIDER[mode]
        return (provider, _nativize(mode, provider, None, model_name))

    # Should never reach here if ROUTING_TABLE and _MODE_DEFAULT_PROVIDER are complete
    raise RuntimeError(
        f"Incomplete routing table: mode={mode!r}, role={role!r}"
    )


def resolve_effective_route(
    mode: str,
    model: str,
    body: bytes,
    max_output: int | None = None,
) -> tuple[str, str | None]:
    """Risoluzione UNICA del provider/modello che ricevera' DAVVERO la richiesta.

    Usata sia dal gate di contesto sia dal dispatch reale in ai-router-proxy.py,
    cosi' non possono mai divergere. Applica in ordine: risoluzione di ruolo,
    reroute per oversize (stessa famiglia di provider, mai un modello Anthropic
    scelto dal codice), poi le correzioni GLM a valle (vision routing, peak-cap)
    che il dispatch reale applica comunque — qui servono per far si' che il
    gate di contesto ragioni sulla finestra vera PRIMA di decidere se comprimere.
    """
    provider, override = resolve_route(mode, model)
    act_model = override or model

    reroute = reroute_if_oversized(mode, provider, act_model, len(body), max_output=max_output)
    if reroute:
        provider, override = reroute

    if provider == "glm":
        try:
            import glm_backend
            _model = override or model
            _model = glm_backend.route_image_to_vision(_model, body)
            _model, _ = glm_backend.apply_peak_cap(_model)
            override = _model
        except Exception:
            pass  # import difensivo, stesso stile del resto del file GLM

    return provider, override
