"""KRE-28538: il rinnovo del token non deve far cadere i client gia' avviati."""
import asyncio
import json

import forward_anthropic as fa
import token_rotazione as tr

VECCHIO, NUOVO = "sk-ant-oat01-vecchio", "sk-ant-oat01-nuovo"


def _file(path, tok):
    path.write_text(json.dumps({"claudeAiOauth": {"accessToken": tok}}))


def _prepara(monkeypatch, tmp_path, valido, client, ruota_al_primo_invio=False):
    cred = tmp_path / ".credentials.json"
    _file(cred, VECCHIO)
    monkeypatch.setattr(tr, "_CREDS_PATH", cred)
    monkeypatch.setattr(tr, "_cache", {"firma": None, "token": ""})
    monkeypatch.setattr(tr, "_visti", set())
    monkeypatch.setattr(tr, "ATTESA_SCRITTURA_S", (0,))
    tr.token_attuale()
    inviati = []

    class Risposta:
        def __init__(self, status):
            self.status = status

        def release(self):
            pass

    async def finto(request, body, session, token=""):
        tok = token or request.headers["Authorization"][7:]
        inviati.append(tok)
        if ruota_al_primo_invio and len(inviati) == 1:
            _file(cred, NUOVO)
            return Risposta(401)
        return Risposta(200 if tok == valido else 401)

    monkeypatch.setattr(fa, "_forward_anthropic", finto)

    class Richiesta:
        headers = {"Authorization": f"Bearer {client}"}
        path = "/v1/messages"

    return cred, inviati, lambda: asyncio.run(fa.forward_anthropic(Richiesta(), b"{}", None))


def test_token_ruotato_sostituito_prima_dell_invio(monkeypatch, tmp_path):
    cred, inviati, invia = _prepara(monkeypatch, tmp_path, NUOVO, VECCHIO)
    _file(cred, NUOVO)
    assert invia().status == 200
    assert inviati == [NUOVO]


def test_rinnovo_mentre_la_richiesta_vola(monkeypatch, tmp_path):
    _, inviati, invia = _prepara(monkeypatch, tmp_path, NUOVO, VECCHIO, ruota_al_primo_invio=True)
    assert invia().status == 200
    assert inviati == [VECCHIO, NUOVO]


def test_token_sconosciuto_non_viene_sostituito(monkeypatch, tmp_path):
    _, inviati, invia = _prepara(monkeypatch, tmp_path, VECCHIO, "sk-ant-oat01-altro")
    assert invia().status == 401
    assert inviati == ["sk-ant-oat01-altro"]
