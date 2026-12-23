#!/usr/bin/env python3
"""Tracker de transições de estado MOBI.E — «em uso há X / última utilização».

O feed de estado da MOBI.E só diz o estado atual de cada ponto, sem
carimbos de tempo. Este script corre de 5 em 5 minutos (GitHub Actions),
compara cada snapshot com o estado guardado e deriva:

  - since:    quando o estado atual foi observado pela primeira vez
              (para um ponto a carregar, é o início aproximado da sessão:
              o início real está entre a sondagem anterior e esta);
  - last_end: quando foi observada a saída do estado «charging»
              (fim aproximado da última sessão).

Regras de honestidade (nunca fabricar precisão que não existe):
  - Ponto visto pela primeira vez: since=None («sem registo ainda»).
  - Falha de sondagem / intervalo > MAX_GAP entre sondagens: as
    transições nesse intervalo têm instante desconhecido — since=None
    e last_end não é atualizado com um valor inventado.
  - Saída de «charging» para um estado que não «available» (unknown,
    outOfOrder, blocked, inoperative): last_end é registado mas marcado
    uncertain=1, porque a sessão pode ter terminado antes ou o ponto
    pode só ter deixado de reportar.
  - Ponto que desaparece do feed: sai do output, fica no estado até
    30 dias sem ser visto (depois é podado).

Entradas/saídas:
  - Vai buscar o XML de estado à MOBI.E (GET condicional com ETag,
    retries, validação de bytes e de sanidade), ou lê um snapshot
    local com --input-status-json (formato do status.json do poller:
    {posto: {"points": {ponto: {"s": estado, "f": [kwh, min, flat]}}}}).
  - Estado persistente: state.json (guardado na branch `data` do repo,
    um único commit forçado — sem crescimento de histórico).
  - Output público: live.json compacto para a página ir buscar:
      {"meta": {...}, "points": {ponto: {"s": estado, "f": [...],
       "since": epoch|null, "last": epoch|null, "u": 1?}}}
    "u":1 = last_end incerto. "since"/"last" em segundos epoch UTC;
    a página formata «em uso há X» / «última utilização há Y» e mostra
    a ressalva de ±intervalo de sondagem.

Uso:
  python3 tracker.py --state state/state.json --out-dir _site
  python3 tracker.py --input-status-json status.json --now 1797260000 \
      --state state.json --out-dir _site     # offline/testes

Saída: 0 = ok (inclui 304); 1 = falhou (estado/output intactos).
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

STATUS_URL = "https://pgm.mobie.pt/integration/nap/evActualStatus"
UA = "ev-charging-pt-tracker/1.0 (+https://github.com/)"
CHUNK = 1024 * 1024
MAX_GAP_S = 20 * 60          # acima disto, transições são «instante desconhecido»
PRUNE_AFTER_S = 30 * 24 * 3600
MIN_SITES = 1000             # abaixo disto o parse é suspeito: abortar


def log(msg):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{ts}] {msg}", flush=True)


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ parsing

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_status_xml(path):
    """XML DATEX II de estado -> {posto: [{id, status, fees}]} (streaming)."""
    out = {}
    for _ev, elem in ET.iterparse(path, events=("end",)):
        if _local(elem.tag) == "energyInfrastructureSiteStatus":
            sid, pts = None, []
            for c in elem.iter():
                if _local(c.tag) == "reference" and sid is None:
                    sid = c.get("id")
                    break
            for rp in elem.iter():
                if _local(rp.tag) == "refillPointStatus":
                    pid = status = cur = None
                    fees = {}
                    for c in rp.iter():
                        name = _local(c.tag)
                        if name == "reference" and pid is None:
                            pid = c.get("id")
                        elif name == "status":
                            status = c.text
                        elif name == "pricingPolicy":
                            cur = c.text
                        elif name == "minimumDeliveryFee":
                            try:
                                fees[cur] = float(c.text)
                            except (TypeError, ValueError):
                                pass
                    pts.append({"id": pid, "status": status, "fees": fees})
            out[sid] = pts
            elem.clear()
    return out


def publication_time(path):
    with open(path, "rb") as f:
        head = f.read(4096).decode("utf-8", "replace")
    m = re.search(r"<publicationTime>([^<]+)</publicationTime>", head)
    return m.group(1) if m else None


def flatten(parsed):
    """{posto: [{id,status,fees}]} -> {ponto: {s, f:[kwh,min,flat], site}}"""
    points = {}
    for sid, pts in parsed.items():
        for pt in pts:
            fees = pt.get("fees", {})
            points[pt["id"]] = {
                "s": pt.get("status"),
                "f": [fees.get("pricePerDeliveryUnit"),
                      fees.get("pricePerChargingTime"),
                      fees.get("flatRate")],
                "site": sid,
            }
    return points


def flatten_status_json(data):
    """status.json do poller -> mesmo formato de flatten()."""
    points = {}
    for sid, site in data.items():
        for pid, entry in site.get("points", {}).items():
            points[pid] = {"s": entry.get("s"), "f": entry.get("f"),
                           "site": sid}
    return points


# ------------------------------------------------------------- transições

def update_state(state, points, now, max_gap_s=MAX_GAP_S):
    """Aplica um snapshot ao estado guardado. Função pura (testável).

    state: {"last_poll": epoch|None, "points": {pid: {s, since, last,
           u?, seen}}} — devolve (novo_estado, estatísticas).
    """
    prev_poll = state.get("last_poll")
    gap = prev_poll is not None and (now - prev_poll) > max_gap_s
    old = state.get("points", {})
    new_points = {}
    stats = {"new": 0, "changed": 0, "sessions_started": 0,
             "sessions_ended": 0, "gap": gap}

    for pid, cur in points.items():
        status = cur["s"]
        prev = old.get(pid)
        if prev is None:
            stats["new"] += 1
            entry = {"s": status, "since": None, "last": None, "seen": now}
        elif prev["s"] == status:
            entry = dict(prev)
            entry["seen"] = now
            if gap and status == "charging":
                # Pode ser a mesma sessão ou outra: não sabemos.
                entry["g"] = 1
        else:
            stats["changed"] += 1
            entry = {"s": status, "seen": now,
                     "since": None if gap else now,
                     "last": prev.get("last")}
            if prev.get("u"):
                entry["u"] = 1
            if status == "charging":
                stats["sessions_started"] += 1
            if prev["s"] == "charging":
                # Fim de sessão observado.
                if gap:
                    # Instante desconhecido: não inventar last_end.
                    entry["u"] = 1
                else:
                    stats["sessions_ended"] += 1
                    entry["last"] = now
                    if status == "available":
                        entry.pop("u", None)
                    else:
                        entry["u"] = 1
        new_points[pid] = entry

    # Pontos ausentes neste snapshot: manter no estado (podar aos 30 dias),
    # mas fora do output.
    for pid, prev in old.items():
        if pid not in new_points and now - prev.get("seen", 0) <= PRUNE_AFTER_S:
            new_points[pid] = prev

    new_state = dict(state)
    new_state["points"] = new_points
    new_state["last_poll"] = now
    return new_state, stats


def build_output(state, points, now, publication, poll_interval_s=300):
    """live.json compacto que a página vai buscar."""
    out_points = {}
    for pid, cur in points.items():
        rec = state["points"][pid]
        entry = {"s": cur["s"], "f": cur["f"],
                 "since": rec.get("since"), "last": rec.get("last")}
        if rec.get("u"):
            entry["u"] = 1
        if rec.get("g"):
            entry["g"] = 1
        out_points[pid] = entry
    return {
        "meta": {
            "generated": iso(now),
            "publicationTime": publication,
            "pollIntervalSeconds": poll_interval_s,
            "points": len(out_points),
            "source": "MOBI.E NAP (estado) + transições derivadas por sondagem",
        },
        "points": out_points,
    }


# ------------------------------------------------------------------- rede

def fetch(url, etag, timeout=120, deadline=None):
    # O timeout do socket e por leitura, nao total: um servidor a pingar
    # bytes devagar (medido 2026-12-23: iteracao de ~6,5 min, publicacoes
    # das 17:15/17:20 perdidas) nunca o dispara. Prazo total + aborto
    # cedo se o ritmo nao chegar para acabar a tempo: falhar depressa e
    # tentar outra vez ganha a esperar por um download condenado.
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/xml"})
    if etag:
        req.add_header("If-None-Match", etag)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            expected = resp.headers.get("Content-Length")
            expected = int(expected) if expected else None
            tmp = f"/tmp/mobie_status_{int(t0)}.xml"
            nbytes = 0
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    nbytes += len(chunk)
                    now = time.time()
                    if deadline is not None and now > deadline:
                        raise IOError(
                            f"prazo total excedido ({nbytes/1e6:.1f} MB)")
                    if expected and now - t0 > 45 and nbytes < expected * 0.25:
                        raise IOError(
                            f"download demasiado lento: {nbytes/1e6:.1f} de "
                            f"{expected/1e6:.1f} MB em {now-t0:.0f} s")
            if nbytes == 0:
                raise IOError("download vazio")
            if expected is not None and nbytes < expected:
                raise IOError(f"download incompleto: {nbytes} de {expected}")
            return "ok", resp.headers.get("ETag"), tmp, nbytes
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return "unchanged", etag, None, 0
        raise


# -------------------------------------------------------------------- IO

def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"), sort_keys=True)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Tracker de transições MOBI.E")
    ap.add_argument("--url", default=STATUS_URL)
    ap.add_argument("--state", default="state.json")
    ap.add_argument("--out-dir", default="_site")
    ap.add_argument("--input-status-json", default=None,
                    help="snapshot local (offline/testes); não vai à rede")
    ap.add_argument("--now", type=int, default=None,
                    help="epoch UTC a usar como agora (testes)")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=120,
                    help="timeout de cada GET ao feed (s)")
    ap.add_argument("--poll-interval", type=int, default=300,
                    help="intervalo de sondagem (s) declarado no live.json")
    args = ap.parse_args(argv)

    now = args.now or int(time.time())
    state = load_json(args.state, {"last_poll": None, "points": {}})
    publication = state.get("publication_time")

    if args.input_status_json:
        points = flatten_status_json(load_json(args.input_status_json, {}))
        if not points:
            log("snapshot local vazio — abortar sem tocar no estado")
            return 1
    else:
        last_err = None
        points = None
        budget_end = time.time() + 240  # iteracao nunca passa ~4 min
        for attempt in range(1, args.retries + 1):
            tmp_path = None
            fetch_t0 = time.time()
            try:
                kind, new_etag, tmp_path, nbytes = fetch(
                    args.url, state.get("etag"), timeout=args.timeout,
                    deadline=budget_end)
                if kind == "unchanged":
                    # Observámos: nada mudou. Atualiza last_poll (para a
                    # deteção de gaps) e regenera o output com o estado.
                    log("304 Not Modified — sem transições")
                    points = {pid: {"s": rec["s"], "f": rec.get("f")}
                              for pid, rec in state.get("points", {}).items()
                              if rec.get("seen") == state.get("last_poll")}
                    if not points:
                        log("304 sem snapshot anterior utilizável — abortar")
                        return 1
                    break
                log(f"descarregado: {nbytes/1e6:.1f} MB em "
                    f"{time.time()-fetch_t0:.0f} s")
                publication = publication_time(tmp_path) or publication
                parsed = parse_status_xml(tmp_path)
                if len(parsed) < MIN_SITES:
                    raise ValueError(f"parse suspeito: só {len(parsed)} postos")
                points = flatten(parsed)
                state["etag"] = new_etag
                break
            except Exception as e:  # rede/parse: registar e tentar de novo
                last_err = e
                log(f"tentativa {attempt}/{args.retries} falhou: {e}")
                if attempt < args.retries:
                    time.sleep(5 * attempt)
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.remove(tmp_path)
        if points is None:
            log(f"FALHOU após {args.retries} tentativas: {last_err} — "
                "estado/output intactos")
            return 1

    if not args.now:
        now = int(time.time())
    # Guardar as tarifas no estado para o caminho 304 conseguir
    # regenerar o output sem ir à rede outra vez.
    state, stats = update_state(state, points, now)
    for pid, cur in points.items():
        state["points"][pid]["f"] = cur["f"]
    state["publication_time"] = publication

    output = build_output(state, points, now, publication, args.poll_interval)
    write_json_atomic(os.path.join(args.out_dir, "live.json"), output)
    write_json_atomic(args.state, state)
    log(f"OK: {len(points)} pontos, {stats['new']} novos, "
        f"{stats['changed']} transições, {stats['sessions_started']} sessões "
        f"iniciadas, {stats['sessions_ended']} terminadas"
        + (" (GAP de sondagem)" if stats["gap"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
