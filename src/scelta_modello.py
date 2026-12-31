"""Scelta dinamica Sonnet → Opus per le sessioni Claude Code di Eros (14/12/2026).

Il hook UserPromptSubmit ~/.claude/hooks/scelta-modello.py scrive
~/.cache/scelta-modello/<session_id>.json con {"modello": "opus"|"sonnet"} quando un compito
è complesso. Qui, solo per richieste:
  - di Claude Code VS Code o terminale (metadata.user_id.cc_entrypoint in ENTRYPOINT),
  - che chiedono un modello Sonnet (il default; subagent intatti: li esclude il proxy con
    l'intestazione x-claude-code-agent-id),
si riscrive il modello in OPUS_MODEL se la sessione è segnata "opus".
Interruttore: AIROUTER_SCELTA_MODELLO=0 spegne tutto. Funzione pura + lettura file:
qualunque errore → nessuna modifica.
"""
import json
import os
import time

DIR = os.path.expanduser("~/.cache/scelta-modello")
OPUS_MODEL = os.environ.get("AIROUTER_SCELTA_MODELLO_OPUS", "claude-opus-5-5")
ENTRYPOINT = {"claude-vscode", "cli", "sdk-ts", "sdk-cli"}  # sdk-* = agenti Paperclip (14/12)
VALIDITA_S = 7 * 86400
_cache = {}


def _sessione(body):
    raw = ((body or {}).get("metadata") or {}).get("user_id")
    if not isinstance(raw, str) or not raw.startswith("{"):
        return None, None
    meta = json.loads(raw)
    return meta.get("session_id"), meta.get("cc_entrypoint")


def _scelta(session_id):
    path = os.path.join(DIR, f"{session_id}.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    hit = _cache.get(session_id)
    if hit and hit[0] == mtime:
        return hit[1]
    if time.time() - mtime > VALIDITA_S:
        return None
    with open(path, encoding="utf-8") as fh:
        modello = json.load(fh).get("modello")
    _cache[session_id] = (mtime, modello)
    return modello


def modello_scelto(body, req_model):
    """Ritorna il modello da usare al posto di req_model, oppure None se non cambia."""
    if os.environ.get("AIROUTER_SCELTA_MODELLO", "1") == "0":
        return None
    try:
        if "sonnet" not in (req_model or "").lower():
            return None
        sid, entry = _sessione(body)
        if not sid or entry not in ENTRYPOINT:
            return None
        return OPUS_MODEL if _scelta(sid) == "opus" else None
    except Exception:
        return None
