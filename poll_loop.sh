#!/usr/bin/env bash
# Sondagem MOBI.E de 60 em 60 segundos dentro de um unico job.
#
# Porque: o schedule do GitHub Actions tem minimo de 5 min e pode atrasar
# ou descartar execucoes; o feed MOBI.E publica de 5 em 5 min (:00,:05,...,
# publicationTime verificado 2026-12-23). Sondar de minuto a minuto com
# GET condicional (ETag) custa um 304 entre publicacoes e apanha cada
# publicacao nova <=60 s depois de sair, em vez de esperar pelo proximo
# cron. So quando a publicationTime muda e que se publica: estado+live.json
# para a branch `data` (1 commit forcado) e deploy do Pages disparado
# (workflow_dispatch e a excecao que o GITHUB_TOKEN pode disparar).
#
# O job corre ~5h40 (limite 6h); o schedule de 5 em 5 min fica como
# watchdog: com a concorrencia do workflow, a execucao seguinte fica em
# fila e arranca quando esta termina.
set -u
cd "$(dirname "$0")"
mkdir -p state live_out
[ -f state/state.json ] || echo '{}' > state/state.json

END=$(( $(date +%s) + ${LOOP_SECONDS:-20400} ))
FIRST=1
pub_of() { python3 -c "import json,sys;print(json.load(open('state/state.json')).get('publication_time') or '')" 2>/dev/null || echo ""; }

publish() {
  # estado + live.json na branch data (um unico commit forcado)
  rm -rf .data_push && mkdir .data_push
  cp state/state.json .data_push/state.json
  cp live_out/live.json .data_push/live.json
  ( cd .data_push
    git init -q -b data
    git config user.name "ev-charging-pt tracker"
    git config user.email "tracker@users.noreply.github.com"
    git add state.json live.json
    git commit -q -m "state $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    git push -q --force \
      "https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" \
      HEAD:data ) || { echo "push data falhou"; return 1; }
  # deploy do Pages com o live.json novo (pages.yml le-o da branch data)
  curl -fsS -X POST \
    -H "Authorization: Bearer ${GITHUB_TOKEN}" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/workflows/pages.yml/dispatches" \
    -d '{"ref":"main"}' || { echo "dispatch pages falhou"; return 1; }
  echo "publicado $(date -u +%H:%M:%SZ)"
}

while [ "$(date +%s)" -lt "$END" ]; do
  T0=$(date +%s)
  BEFORE=$(pub_of)
  if python3 tracker.py --state state/state.json --out-dir live_out --poll-interval 60; then
    AFTER=$(pub_of)
    if [ "$FIRST" = 1 ] || [ "$AFTER" != "$BEFORE" ]; then
      publish || true
    fi
    FIRST=0
  else
    echo "sondagem falhou $(date -u +%H:%M:%SZ) — tenta outra vez no proximo minuto"
  fi
  # cadencia de 60 s desde o inicio da iteracao (sem acumular atraso)
  NOW=$(date +%s); WAIT=$(( T0 + 60 - NOW ))
  [ "$WAIT" -gt 0 ] && sleep "$WAIT"
done
echo "loop terminado $(date -u +%H:%M:%SZ) — watchdog arranca o proximo"
