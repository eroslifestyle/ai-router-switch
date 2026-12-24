"""KRE-29097: in mix-al e mixql l'ACT va davvero su coder-next-ablit, mai insieme a code-max."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import local_backend
from role_routing import resolve_route


@pytest.mark.parametrize("mode", ["mix-al", "mixql"])
def test_act_su_coder_next(mode):
    provider, override = resolve_route(mode, "claude-haiku-4-5-20251001")
    assert provider == "local"
    assert local_backend.resolve_local_model(override) == "coder-next-ablit"


def test_gpt_invariata():
    assert local_backend.resolve_local_model("code-max") == "code-max"


def _fake_systemctl(monkeypatch, output):
    class Proc:
        async def communicate(self):
            return output, b""

    async def fake(*args, **kwargs):
        return Proc()

    monkeypatch.setattr(local_backend.asyncio, "create_subprocess_exec", fake)


@pytest.mark.parametrize("output,atteso", [
    (b"inactive\ninactive\n", False),
    (b"failed\ninactive\n", False),
    (b"active\ninactive\n", True),
    (b"inactive\nactivating\n", True),
    (b"deactivating\ninactive\n", True),
    (b"", True),  # stato illeggibile
])
def test_code_max_active(monkeypatch, output, atteso):
    _fake_systemctl(monkeypatch, output)
    assert asyncio.run(local_backend.code_max_active()) is atteso


def test_con_code_max_acceso_non_inoltra(monkeypatch):
    _fake_systemctl(monkeypatch, b"active\ninactive\n")

    async def key():
        return "k"

    monkeypatch.setattr(local_backend, "get_local_key", key)
    monkeypatch.setattr(local_backend.debug_catalog, "record_event", lambda **k: None)

    class Session:
        async def post(self, *a, **k):
            raise AssertionError("non deve inoltrare")

    resp = asyncio.run(local_backend.forward_local(
        None, b"{}", Session(), "claude-haiku", upstream_model="coder-next-ablit"))
    assert resp.status == 503
