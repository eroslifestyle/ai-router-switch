"""Le modalita' con ACT su un provider si derivano dal routing, non si scrivono a mano (F3).

Il proxy teneva `{"minimax","mix-am","mix-gm"}` letterale per decidere se applicare
lo shrink preventivo verso il collo di bottiglia MiniMax. Quando sono nate mix-am-2
e mix-gm-2 — routing identico alle basi — il set non e' stato aggiornato, e la
modalita' con il 47% del traffico e' rimasta scoperta.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from role_routing import modes_with_act_provider, VALID_MODES, resolve_route, ROUTING_TABLE, ROLE_ACT, LOCAL_PURE

PROXY = Path(__file__).resolve().parents[2] / "src" / "ai-router-proxy.py"


def test_le_varianti_2_sono_incluse():
    minimax = modes_with_act_provider("minimax")
    assert {"minimax", "mix-am", "mix-am-2", "mix-gm", "mix-gm-2"} <= minimax


def test_non_include_chi_non_esegue_su_minimax():
    minimax = modes_with_act_provider("minimax")
    for m in ("anthropic", "glm", "qwen", "local", "mix-al", "mix-ag"):
        assert m not in minimax, m


def test_coerente_con_resolve_route():
    """Controprova indipendente: per ogni modalita' dichiarata ACT-su-X, la rotta
    del modello esecutore deve davvero finire su X."""
    for provider in ("minimax", "glm", "anthropic", "local"):
        for mode in modes_with_act_provider(provider):
            got, _ = resolve_route(mode, "claude-haiku-4-5-20251001")
            assert got == provider, f"{mode}: atteso {provider}, ottenuto {got}"


def test_ogni_modalita_valida_ha_un_provider_act():
    coperte = set()
    for p in ("anthropic", "minimax", "glm", "qwen", "local"):
        coperte |= modes_with_act_provider(p)
    assert coperte == set(VALID_MODES)


def test_il_proxy_non_riscrive_il_set_a_mano():
    """Se qualcuno rimette l'elenco letterale, il buco si riapre in silenzio."""
    src = PROXY.read_text()
    assert "_MINIMAX_BACKEND_MODES = modes_with_act_provider(\"minimax\")" in src
    assert not re.search(r'_MINIMAX_BACKEND_MODES\s*=\s*\{', src)


def test_import_a_livello_di_modulo():
    """Dentro handle() il nome diventerebbe locale e il primo uso, piu' in alto,
    solleverebbe UnboundLocalError: e' gia' successo con get_safe_input_limit."""
    src = PROXY.read_text()
    riga_import = src.index("from role_routing import modes_with_act_provider")
    riga_uso = src.index("_MINIMAX_BACKEND_MODES = modes_with_act_provider")
    assert riga_import < riga_uso
    # l'import non deve stare rientrato (cioe' dentro una funzione)
    inizio = src.rfind("\n", 0, riga_import) + 1
    assert src[inizio:riga_import] == ""


def test_local_alias_morto_rimappato_su_coder_next():
    """code-max (llama.cpp :8083, dismesso 2026-10-04) e qcnext* non devono essere
    inoltrati tal quali: senza rimappa il router manda un modello morto -> 500.
    Vanno riscritti sul modello usato dall'ACT della modalità."""
    for mode in ("mix-al", "local", "gpt"):
        for dead in ("code-max", "code-max-ollama", "qcnext-mxfp4", "QCNext-MXFP4"):
            provider, override = resolve_route(mode, dead)
            assert provider == "local", (mode, dead, provider)
            assert override == ROUTING_TABLE[(mode, ROLE_ACT)][1], (mode, dead, override)


def test_local_modello_configurato_chiesto_per_nome_resta():
    """KRE-29067: nessuna sostituzione silenziosa di un modello locale configurato."""
    for mode in ("local", "mix-al", "mixql", "gpt"):
        for nome in ("qwen4-strata", "coder-next-ablit", "coder-abliterated", "Qwen4-Strata"):
            assert resolve_route(mode, nome) == ("local", None), (mode, nome)


def test_local_nome_sconosciuto_va_sul_modello_think_act():
    for nome in ("un-modello-mai-visto", "MiniMax-M3", "qwen3.8-max", "", None):
        assert resolve_route("local", nome) == ("local", LOCAL_PURE), nome
