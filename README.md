# Feed RSS — Palmeiras no ge

Feed RSS com as manchetes do Palmeiras publicadas em
<https://ge.globo.com/futebol/times/palmeiras/>, atualizado **uma vez por dia,
sozinho**, pelo GitHub Actions. Cada item traz título, data, resumo curto e o
link para a matéria completa no ge (o texto integral não é copiado).

## Como publicar (GitHub Pages)

1. Crie um repositório novo no GitHub (público), por exemplo `rss-palmeiras`.
2. Envie **todos os arquivos deste pacote** para a raiz do repositório,
   incluindo a pasta `.github` (é ela que faz a atualização diária).
   - Pela web: **Add file → Upload files** e arraste os arquivos.
     Atenção: no upload pela web a pasta `.github` às vezes não sobe;
     se não subir, crie o arquivo `.github/workflows/atualizar-feed.yml`
     pelo **Add file → Create new file** e cole o conteúdo dele.
3. Ative o site: **Settings → Pages → Source: Deploy from a branch →
   Branch: `main`, pasta `/ (root)` → Save**.
4. Rode a primeira atualização na mão: aba **Actions →
   Atualizar feed RSS → Run workflow**. Em 1–2 minutos o `feed.xml`
   do repositório passa a ter as notícias do dia (o item "Feed ativado"
   some nessa hora).
5. Assine no seu leitor de RSS (Feedly, Inoreader etc.) o endereço:

   `https://SEU-USUARIO.github.io/rss-palmeiras/feed.xml`

   (troque pelo seu usuário e pelo nome do repositório).

Daí em diante, todo dia às **08:00 (horário de Fortaleza)** o GitHub roda o
script, atualiza o `feed.xml` e republica. Você não precisa fazer nada.

## Como o script busca as notícias

O `gerar_feed.py` tenta, nesta ordem:

1. O RSS oficial do ge para o time:
   `https://ge.globo.com/rss/ge/futebol/times/palmeiras/`
2. O RSS de futebol e o RSS geral do ge, filtrando só itens do Palmeiras.
3. Os links de notícias da própria página do Palmeiras no ge.

As notícias novas se juntam às anteriores (sem repetir, até 50 itens).
Se um dia nenhuma fonte responder, o `feed.xml` anterior é mantido e a
execução aparece como falha na aba **Actions** — nunca sai feed vazio.

## Testar no seu computador (opcional)

Com Python 3.9+ instalado, na pasta do pacote:

```bash
python3 gerar_feed.py
```

Ele imprime qual fonte respondeu e quantas notícias encontrou, e regrava o
`feed.xml` ao lado dele.

## Ajustes comuns

- **Outro horário:** em `.github/workflows/atualizar-feed.yml`, a linha
  `cron: "0 11 * * *"` está em UTC. Para 07:00 de Fortaleza, use `"0 10 * * *"`;
  para 20:00, `"0 23 * * *"`.
- **Mais de uma vez por dia:** `"0 11,23 * * *"` roda às 08:00 e às 20:00
  de Fortaleza. (O padrão entregue é 1x por dia, como pedido.)
- **Avisos do GitHub:** execuções agendadas podem atrasar alguns minutos.
  Em repositórios sem nenhuma atividade por 60 dias, o GitHub pode pausar
  os agendamentos — como este repositório recebe um commit a cada dia com
  notícia nova, isso não deve acontecer; se pausar, basta rodar uma vez
  na mão em **Actions**.

## Observações

- Uso pessoal: são só manchetes, resumos curtos e links para a fonte.
- Se o ge bloquear o acesso vindo dos servidores do GitHub algum dia,
  a execução falha na aba **Actions** e o feed fica com as últimas notícias
  boas. Nesse caso, rode `python3 gerar_feed.py` no seu computador e envie
  o `feed.xml` atualizado — ou me mande o registro da falha que eu ajusto.
