# Mobilidade elétrica em Portugal

Site estático (sem backend) com os postos de carregamento da rede MOBI.E
em Portugal: preços totais estimados por sessão, mapa, estradas rápidas
com portagens por lanço e planeador de viagem A → B com paragens de
carregamento e portagens incluídas no custo.

## Publicar (GitHub Pages, grátis)

1. Criar repositório **público** e fazer push deste conteúdo para `main`.
2. Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. Settings → Actions → General → Workflow permissions:
   **Read and write permissions** (o poller guarda estado na branch `data`).
4. Actions → «Poll MOBI.E status» → Run workflow (primeira execução).
   O site fica em `https://<utilizador>.github.io/<repo>/` e o estado
   ao vivo em `.../live.json`, sondado de 60 em 60 segundos e republicado a cada publicação nova do feed MOBI.E (de 5 em 5 minutos).

Sem segredos: o feed MOBI.E é público e o `GITHUB_TOKEN` automático chega.

## Estrutura

- `index.html` + `assets/` — o site (dados MOBI.E embutidos por snapshot).
- `assets/map_helpers.js` — adaptador de mapas sobre MapLibre GL JS com
  tiles OpenFreeMap/OpenStreetMap (sem chaves de API).
- `tracker.py` + `poll_loop.sh` — sondagem do estado MOBI.E de 60 em 60 s
  em loop no GitHub Actions (GET condicional; o feed publica de 5 em 5 min),
  gera `live.json`; estado persistente na branch `data` (1 commit forçado).
- `.github/workflows/pages.yml` — deploy do site a cada push.
- `.github/workflows/poll.yml` — loop de sondagem (schedule = watchdog) e
  disparo do deploy quando há publicação nova.

## Fontes e licenças

- Postos/estado: feed público MOBI.E (NAP).
- Estradas/geometria: © OpenStreetMap contributors (ODbL).
- Mapa: MapLibre GL JS (BSD-3-Clause), tiles OpenFreeMap.
- Fontes: Archivo e IBM Plex Mono (SIL OFL), via Google Fonts.
- Preços: estimativas editáveis (CEME + operador + TAR/IEC/EGME + IVA);
  confirmar sempre na app do operador antes de carregar.
