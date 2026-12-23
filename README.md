# Meus feeds RSS

Central pessoal de feeds RSS, atualizada automaticamente pelo GitHub Actions
**de hora em hora**. Cada feed é um arquivo `.xml` neste repositório:

| Feed | Arquivo | Fonte |
| --- | --- | --- |
| Palmeiras no ge — notícias | `feed.xml` | RSS oficial do ge |
| Promoções hardMOB | `hardmob-promocoes.xml` | RSS do fórum hardMOB (`external.php`, sala 407) |

Endereços para assinar no leitor (Feedbro, Feedly, Telegram etc.):

- `https://maxogladiador.github.io/rss-palmeiras/feed.xml`
- `https://maxogladiador.github.io/rss-palmeiras/hardmob-promocoes.xml`

## Como atualizar este repositório para a versão multi-feed

Envie os arquivos deste pacote para a raiz do repositório, substituindo os
de mesmo nome — **inclusive a pasta `.github`** (se o upload pela web não a
levar, edite `.github/workflows/atualizar-feed.yml` na mão e cole o conteúdo
novo). O `feed.xml` atual **não** está no pacote de propósito: ele já tem as
manchetes e continua intacto, no mesmo endereço de sempre. O antigo
`gerar_feed.py` pode ser apagado; quem trabalha agora é o `gerar_feeds.py`.

Depois, rode uma vez na mão: **Actions → Atualizar feeds RSS → Run workflow**.
O item “Feed ativado” das promoções some e entram os tópicos recentes.

## Como funciona

- `feeds.json` é a lista de configuração: nome, arquivo, título, fontes RSS
  e página de reserva de cada feed. **Feed novo = um bloco a mais nessa lista**
  (e um arquivo `.xml` inicial, que pode ser cópia do das promoções trocando
  título e link).
- `gerar_feeds.py` lê a lista e gera todos os feeds. Para cada um, tenta as
  fontes RSS oficiais e, se nenhuma responder, os links da página. Itens
  novos se juntam aos anteriores sem repetir (até 50 por feed), e o arquivo
  só é regravado se algo mudou — por isso rodar de hora em hora não gera
  commit à toa.
- Se um site falhar num dia, aquele feed mantém o arquivo anterior e a falha
  aparece como aviso amarelo na aba **Actions**; os outros atualizam normal.
- Só entram título, link, data e resumo curto. O conteúdo completo fica na
  fonte, para onde cada item aponta. Uso pessoal.

## Ajustes comuns

- **Frequência:** em `.github/workflows/atualizar-feed.yml`, `cron: "5 * * * *"`
  é de hora em hora. Para voltar a 1x por dia às 08:00 de Fortaleza, use
  `"0 11 * * *"` (o horário do cron é UTC). Promoções vencem rápido, por
  isso o padrão aqui é de hora em hora.
- **Repositório público:** no plano gratuito do GitHub, o Pages só publica a
  partir de repositório público. Não há segredo nenhum nestes arquivos.
