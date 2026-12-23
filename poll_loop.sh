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
# Todos os comandos de rede tem timeout global (tracker 300 s, git push
# 120 s, curl 30 s): a 2026-12-23 o estado ficou ~18 min sem atualizar
# (feed MOBI.E muito lento/pendurado) — nenhum comando pode bloquear o
# loop indefinidamente.
# O job corre ~5h40 (limite 6h); o schedule de 5 em 5 min fica como
# watchdog: com a concorrencia do workflow, a execucao seguinte fica em
# fila e arranca quando esta termina.
set -u
cd "$(dirname "$0")"
mkdir -p state live_out
[ -f state/state.json ] || echo '{}' > state/state.json

END=$(( $(date +%s) + ${LOOP_SECONDS:-20400} ))
FIRST=1
LAST_PUBLISHED=""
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
    timeout -k 10 120 git push -q --force \
      "https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" \
      HEAD:data ) || { echo "push data falhou"; return 1; }
  # deploy do Pages com o live.json novo (pages.yml le-o da branch data)
  curl -fsS --connect-timeout 10 --max-time 30 -X POST \
    -H "Authorization: Bearer ${GITHUB_TOKEN}" \
    -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/workflows/pages.yml/dispatches" \
    -d '{"ref":"main"}' || { echo "dispatch pages falhou"; return 1; }
  echo "publicado $(date -u +%H:%M:%SZ)"
}

while [ "$(date +%s)" -lt "$END" ]; do
  # Alinhar ao relogio: sondar ao segundo :04 de cada minuto. O feed
  # publica ao segundo ~03 dos minutos multiplos de 5 e o servidor
  # demora 12-80 s a responder (medido 2026-12-23); comecar logo apos
  # a publicacao apanha-a na primeira tentativa. Sem alinhamento, uma
  # iteracao lenta (download de 38 MB) deslocava a fase e a publicacao
  # seguinte so era vista 2-4 min depois.
  if [ "$FIRST" != 1 ]; then
    NOW=$(date +%s); WAIT=$(( 64 - NOW % 60 ))
    [ "$WAIT" -ge 60 ] && WAIT=$(( WAIT - 60 ))
    [ "$WAIT" -gt 0 ] && sleep "$WAIT"
  fi
  T0=$(date +%s)
  BEFORE=$(pub_of)
  if timeout -k 10 300 python3 tracker.py --state state/state.json --out-dir live_out --poll-interval 60 --retries 2 --timeout 60; then
    AFTER=$(pub_of)
    # Publicar sempre que a publicacao atual ainda nao foi publicada com
    # sucesso: se o push/dispatch falhar, tenta outra vez no minuto
    # seguinte em vez de esperar pela proxima publicacao (5 min).
    if [ "$FIRST" = 1 ] || [ "$AFTER" != "$LAST_PUBLISHED" ]; then
      if publish; then LAST_PUBLISHED="$AFTER"; fi
    fi
  else
    echo "sondagem falhou $(date -u +%H:%M:%SZ) — tenta outra vez no proximo minuto"
  fi
  FIRST=0
done
echo "loop terminado $(date -u +%H:%M:%SZ) — a redisparar o proximo"
# O schedule do Actions nunca disparou sozinho (verificado 2026-12-23,
# >1h30 sem execucao agendada); sem isto o estado parava ao fim de
# ~5h40. workflow_dispatch e a excecao que o GITHUB_TOKEN pode
# disparar; a concorrencia poll-loop poe o novo em fila ate este sair.
curl -fsS --connect-timeout 10 --max-time 30 -X POST \
  -H "Authorization: Bearer ${GITHUB_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/workflows/poll.yml/dispatches" \
  -d '{"ref":"main"}' || echo "redisparo falhou — schedule/manual necessario"
