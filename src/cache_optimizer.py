"""Ottimizzazione del prompt caching verso Anthropic.

Anthropic ammette al massimo MAX_CACHE_BREAKPOINTS blocchi `cache_control`. Quando il
client ne usa meno e lascia la coda della conversazione scoperta, ogni turno riprocessa
l'intero contesto: il costo cresce, lo stream rallenta e il client lo dichiara stallato.
Qui si aggiunge un solo breakpoint sull'ultimo blocco utile, senza mai superare il tetto.
"""

import json

MAX_CACHE_BREAKPOINTS = 4
MIN_INPUT_CHARS_FOR_BREAKPOINT = 20000


def count_breakpoints(data: dict) -> int:
    """Conta i blocchi ``cache_control`` presenti nel payload.

    Include:
    - blocchi ``cache_control`` nel campo ``system`` se è una lista;
    - ``cache_control`` a livello di messaggio e nei suoi blocchi di contenuto;
    - ``cache_control`` negli strumenti (``tools``) se è una lista.

    Parametri
    ----------
    data : dict
        Payload JSON già decodificato.

    Restituisce
    -------
    int
        Numero totale di occorrenze di ``cache_control``.
    """
    if not isinstance(data, dict):
        return 0

    total = 0

    # System (potrebbe essere una lista di blocchi)
    system = data.get('system')
    if isinstance(system, list):
        for block in system:
            if isinstance(block, dict) and 'cache_control' in block:
                total += 1

    # Messages
    messages = data.get('messages')
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            if 'cache_control' in msg:
                total += 1
            content = msg.get('content')
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and 'cache_control' in block:
                        total += 1

    # Tools
    tools = data.get('tools')
    if isinstance(tools, list):
        for tool in tools:
            if isinstance(tool, dict) and 'cache_control' in tool:
                total += 1

    return total


def _last_content_block(messages: list):
    """Individua l'ultimo blocco di contenuto dell'ultimo messaggio.

    Parametri
    ----------
    messages : list
        Lista di messaggi (già deserializzata).

    Restituisce
    -------
    tuple
        ``(msg, block)`` dove ``msg`` è il dizionario del messaggio e ``block``
        è l'ultimo elemento di contenuto che sia un dict, oppure ``(None, None)``
        se non applicabile. Se il contenuto è una stringa restituisce
        ``(msg, None)`` per indicare che il chiamante dovrà convertirlo.
    """
    if not isinstance(messages, list):
        return None, None

    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        content = msg.get('content')
        if content is None:
            continue
        if isinstance(content, str):
            return msg, None
        if isinstance(content, list):
            for block in reversed(content):
                if isinstance(block, dict):
                    return msg, block
            return None, None
    return None, None


def ensure_tail_cache_breakpoint(body: bytes) -> bytes:
    """Aggiunge un breakpoint ``cache_control`` all'ultimo blocco utile,
    se non è già presente e se il numero totale di breakpoint resta
    sotto ``MAX_CACHE_BREAKPOINTS``.

    La funzione è sicura: qualsiasi errore restituisce il ``body`` originale
    senza modifiche.

    Parametri
    ----------
    body : bytes
        Payload JSON in forma di byte.

    Restituisce
    -------
    bytes
        Payload JSON modificato (o originale in caso di errore).
    """
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            return body

        if len(body) < MIN_INPUT_CHARS_FOR_BREAKPOINT:
            return body

        if count_breakpoints(data) >= MAX_CACHE_BREAKPOINTS:
            return body

        msg, block = _last_content_block(data.get('messages'))
        if msg is None:
            return body

        if block is not None:
            if not isinstance(block, dict) or 'cache_control' in block:
                return body
            block['cache_control'] = {'type': 'ephemeral'}
        else:
            original_content = msg.get('content')
            if not isinstance(original_content, str):
                return body
            msg['content'] = [
                {
                    'type': 'text',
                    'text': original_content,
                    'cache_control': {'type': 'ephemeral'}
                }
            ]

        return json.dumps(data, ensure_ascii=False).encode('utf-8')
    except Exception:
        return body


def _ttl_of(block) -> str:
    """ttl dichiarato dal client su un blocco con cache_control (default API: 5m)."""
    return str((block.get('cache_control') or {}).get('ttl') or '5m')


def _ttls_split(data: dict, pos: int) -> tuple:
    """ttl dei breakpoint prima e dopo il blocco `pos` del primo messaggio.
    Ordine di elaborazione API: tools, system, messages."""
    seq = [b for key in ('tools', 'system') if isinstance(data.get(key), list) for b in data[key]]
    first = data['messages'][0]['content']
    seq += first[:pos]
    cut = len(seq)
    seq += first[pos + 1:]
    for msg in data['messages'][1:]:
        content = msg.get('content') if isinstance(msg, dict) else None
        seq += [msg] if isinstance(msg, dict) and 'cache_control' in msg else []
        seq += content if isinstance(content, list) else []
    ttls = [_ttl_of(b) for b in seq if isinstance(b, dict) and 'cache_control' in b]
    n_before = sum(1 for b in seq[:cut] if isinstance(b, dict) and 'cache_control' in b)
    return ttls[:n_before], ttls[n_before:]


def ensure_stable_prefix_breakpoint(body: bytes) -> bytes:
    """Agenti Paperclip (sdk-ts): breakpoint dopo i promemoria fissi del primo messaggio
    (CLAUDE.md, memoria): identici tra run ma senza breakpoint, ogni run li riscriveva (audit 14/12/2026).
    Il ttl rispetta la regola API «1h mai dopo 5m»: 1h se esiste un 1h più avanti, e solo se prima
    non c'è alcun 5m; altrimenti non tocca nulla (14/12: 400 su tutti gli agenti col 5m fisso)."""
    try:
        data = json.loads(body)
        meta = json.loads((data.get('metadata') or {}).get('user_id') or '{}')
        content = (data.get('messages') or [{}])[0].get('content')
        if meta.get('cc_entrypoint') != 'sdk-ts' or not isinstance(content, list) or count_breakpoints(data) >= MAX_CACHE_BREAKPOINTS:
            return body
        fissi = [i for i, b in enumerate(content) if isinstance(b, dict) and str(b.get('text', '')).startswith('<system-reminder>')]
        if not fissi or fissi != list(range(len(fissi))) or fissi[-1] >= len(content) - 1 or 'cache_control' in content[fissi[-1]]:
            return body
        prima, dopo = _ttls_split(data, fissi[-1])
        if '1h' in dopo:
            if '5m' in prima:
                return body
            content[fissi[-1]]['cache_control'] = {'type': 'ephemeral', 'ttl': '1h'}
        else:
            content[fissi[-1]]['cache_control'] = {'type': 'ephemeral'}
        return json.dumps(data, ensure_ascii=False).encode('utf-8')
    except Exception:
        return body


def describe(body: bytes) -> str:
    """Restituisce una stringa diagnostica compatta che riporta
    il numero di breakpoint presenti, il tetto massimo e se l'ultimo
    blocco di contenuto è già coperto da un ``cache_control``.

    In caso di errore di parsing restituisce ``"bp=?"``.

    Parametri
    ----------
    body : bytes
        Payload JSON in forma di byte.

    Restituisce
    -------
    str
        Rappresentazione diagnostica.
    """
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            return "bp=?"

        count = count_breakpoints(data)

        msg, block = _last_content_block(data.get('messages'))
        tail_covered = isinstance(block, dict) and 'cache_control' in block

        return f"bp={count}/{MAX_CACHE_BREAKPOINTS} tail_covered={tail_covered}"
    except Exception:
        return "bp=?"
