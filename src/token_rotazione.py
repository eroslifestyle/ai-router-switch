"""Rotazione del token OAuth sotto i piedi dei client (KRE-28538).

Un rinnovo (router o CLI) revoca subito il token precedente, che i processi
`claude` gia' avviati hanno ancora in memoria: la run muore con «OAuth token
revoked». Qui il router riconosce un token che ERA quello del file credenziali
ed e' stato sostituito, e lo rimpiazza con quello attuale. Un token mai visto
nel file non viene mai toccato. In memoria restano solo gli hash, nei log nulla.
"""
import asyncio
import hashlib
import json

import paths

_CREDS_PATH = paths.credentials_file()
_cache = {"firma": None, "token": ""}
_visti: set[str] = set()

# Fra la revoca lato server e la scrittura del file passa un attimo.
ATTESA_SCRITTURA_S = (0, 1, 2)


def _hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def token_attuale() -> str:
    """Token presente nel file credenziali; ogni valore letto entra nello storico."""
    try:
        st = _CREDS_PATH.stat()
        firma = (st.st_mtime_ns, st.st_ino, st.st_size)
        if firma != _cache["firma"]:
            with open(_CREDS_PATH) as f:
                tok = json.load(f).get("claudeAiOauth", {}).get("accessToken", "")
            _cache.update(firma=firma, token=tok)
            if tok:
                _visti.add(_hash(tok))
    except Exception:
        pass
    return _cache["token"]


def sostituto(auth: str) -> str:
    """Token nuovo se `auth` porta un token ormai ruotato, altrimenti stringa vuota."""
    attuale = token_attuale()
    if not auth.startswith("Bearer sk-ant-oat") or not attuale:
        return ""
    tok = auth[len("Bearer "):]
    if tok == attuale or _hash(tok) not in _visti:
        return ""
    return attuale


async def sostituto_dopo_rifiuto(auth: str, inviato: str) -> str:
    """Dopo un 401/403: token diverso da quello `inviato` con cui ritentare, o ""."""
    if not auth.startswith("Bearer sk-ant-oat"):
        return ""
    client = auth[len("Bearer "):]
    for attesa in ATTESA_SCRITTURA_S:
        await asyncio.sleep(attesa)
        attuale = token_attuale()
        if attuale and attuale != inviato and _hash(client) in _visti:
            return attuale
    return ""
