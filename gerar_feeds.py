#!/usr/bin/env python3
"""
Gera todos os feeds RSS listados em feeds.json.

Para cada feed, nesta ordem:
1. Tenta as fontes RSS oficiais da configuração (com o filtro indicado:
   "todas", "palavras" = só itens com as palavras-chave, ou
   "maioria" = aceita tudo se a maioria mencionar as palavras-chave).
2. Se nenhum RSS responder, lê os links de tópicos/notícias da página.
3. Junta os itens novos com os do arquivo anterior (sem repetir),
   e só regrava o arquivo se algo mudou de verdade.

Se um feed falhar, os outros continuam e a falha vira um aviso
(::warning::) no GitHub Actions. O script só termina com erro se
TODOS os feeds falharem. Feed que falha mantém o arquivo anterior.

Só entram título, link, data e resumo curto. O conteúdo completo
fica na fonte, para onde cada item aponta.

Sem dependências: só a biblioteca padrão do Python 3.9+.
Uso:  python3 gerar_feeds.py
"""

import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

PASTA = Path(__file__).parent
FUSO = timezone(timedelta(hours=-3), "America/Fortaleza")


def baixar(url):
    pedido = urllib.request.Request(
        url,
        headers={
            "User-Agent": "rss-multi/1.0 (feeds pessoais; leitura periódica)",
            "Accept": "application/rss+xml, application/xml, text/html;q=0.9",
            "Accept-Language": "pt-BR,pt;q=0.9",
        },
    )
    with urllib.request.urlopen(pedido, timeout=30) as resposta:
        return resposta.read()


def limpar_texto(texto):
    texto = re.sub(r"<[^>]+>", " ", texto or "")
    return re.sub(r"\s+", " ", html.unescape(texto)).strip()


def resumir(texto, limite=300):
    texto = limpar_texto(texto)
    if len(texto) <= limite:
        return texto
    return texto[:limite].rsplit(" ", 1)[0] + "…"


def link_canonico(url):
    partes = urlsplit(url.strip())
    return urlunsplit((partes.scheme, partes.netloc, partes.path, "", ""))


def ler_data(texto):
    try:
        data = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        return None
    if data is not None and data.tzinfo is None:
        data = data.replace(tzinfo=timezone.utc)
    return data


def ler_rss(conteudo):
    raiz = ET.fromstring(conteudo)
    itens = []
    for no in raiz.iter("item"):
        titulo = limpar_texto(no.findtext("title"))
        link = link_canonico(no.findtext("link") or "")
        if not titulo or not link.startswith("http"):
            continue
        itens.append(
            {
                "titulo": titulo,
                "link": link,
                "resumo": resumir(no.findtext("description")),
                "data": ler_data(no.findtext("pubDate")),
                "guid": (no.findtext("guid") or "").strip(),
            }
        )
    return itens


class ColetorDeLinks(HTMLParser):
    """Coleta links cujo endereço contém o padrão do feed (ex.: /threads/)."""

    def __init__(self, pagina, padrao):
        super().__init__(convert_charrefs=True)
        self.pagina = pagina
        self.padrao = padrao
        self.itens = []
        self._href = None
        self._texto = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            atributos = dict(attrs)
            self._href = atributos.get("href") or ""
            self._texto = [atributos.get("title") or atributos.get("aria-label") or ""]

    def handle_data(self, dados):
        if self._href is not None:
            self._texto.append(dados)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            href, texto = self._href, limpar_texto(" ".join(self._texto))
            self._href, self._texto = None, []
            casa = self.padrao in href or href.startswith(self.padrao.lstrip("/"))
            if casa and len(texto) >= 15:
                self.itens.append(
                    {
                        "titulo": texto,
                        "link": link_canonico(urljoin(self.pagina, href)),
                        "resumo": "",
                        "data": None,
                        "guid": "",
                    }
                )


def ler_telegram(conteudo):
    """Lê a página pública de um canal do Telegram (t.me/s/<canal>).

    Cada mensagem vira um item: primeira linha é o título, o restante
    (preço, condições) vira o resumo, e o link é o do tópico citado.
    Serve de reserva quando o site de origem bloqueia a leitura
    automática (ex.: 403 para o servidor do GitHub Actions).
    """
    texto_html = conteudo.decode("utf-8", errors="replace")
    itens = []
    for bloco in texto_html.split("tgme_widget_message_wrap")[1:]:
        casamento = re.search(
            r'tgme_widget_message_text[^>]*>(.*?)</div>', bloco, re.DOTALL
        )
        if not casamento:
            continue
        bruto = re.sub(r"<br\s*/?>", "\n", casamento.group(1))
        links = re.findall(r'href="(https?://[^"]+)"', bruto)
        linhas = [
            limpar_texto(linha)
            for linha in re.sub(r"<[^>]+>", " ", bruto).splitlines()
        ]
        linhas = [linha for linha in linhas if linha and not linha.startswith("http")]
        if not linhas:
            continue
        link = next(
            (u for u in links if "/threads/" in u),
            next((u for u in links if "t.me/" not in u), ""),
        )
        if not link:
            continue
        data = None
        casamento_data = re.search(r'datetime="([^"]+)"', bloco)
        if casamento_data:
            try:
                data = datetime.fromisoformat(casamento_data.group(1))
            except ValueError:
                data = None
        itens.append(
            {
                "titulo": linhas[0],
                "link": link_canonico(link),
                "resumo": resumir(" ".join(linhas[1:])),
                "data": data,
                "guid": "",
            }
        )
    return itens


def menciona(item, palavras):
    junto = f"{item['titulo']} {item['resumo']} {item['link']}".lower()
    return any(palavra in junto for palavra in palavras)


def buscar_itens(config):
    erros = []
    palavras = config.get("palavras_chave") or []
    for fonte in config.get("fontes_rss") or []:
        url, filtro = fonte["url"], fonte.get("filtro", "todas")
        try:
            itens = ler_rss(baixar(url))
        except Exception as erro:
            erros.append(f"{url}: {erro}")
            continue
        if filtro == "todas" or not palavras:
            if itens:
                return itens, f"RSS ({url})"
        else:
            filtrados = [item for item in itens if menciona(item, palavras)]
            if filtro == "maioria" and itens and len(filtrados) * 2 >= len(itens):
                return itens, f"RSS da seção ({url})"
            if filtrados:
                return filtrados, f"RSS filtrado ({url})"
        erros.append(f"{url}: nenhum item aproveitável")

    pagina = config.get("pagina_fallback")
    if pagina:
        try:
            coletor = ColetorDeLinks(pagina, config.get("padrao_link", "/"))
            coletor.feed(baixar(pagina).decode("utf-8", errors="replace"))
            if coletor.itens:
                return coletor.itens, f"página ({pagina})"
            erros.append(f"{pagina}: nenhum link encontrado")
        except Exception as erro:
            erros.append(f"{pagina}: {erro}")

    canal = config.get("telegram_canal")
    if canal:
        try:
            itens = ler_telegram(baixar(canal))
            if itens:
                return itens, f"canal do Telegram ({canal})"
            erros.append(f"{canal}: nenhuma mensagem aproveitável")
        except Exception as erro:
            erros.append(f"{canal}: {erro}")

    raise RuntimeError("nenhuma fonte respondeu:\n- " + "\n- ".join(erros))


def ler_anterior(arquivo):
    if not arquivo.exists():
        return []
    try:
        itens = ler_rss(arquivo.read_bytes())
    except ET.ParseError:
        return []
    # Itens de ativação saem assim que chegam itens de verdade.
    return [item for item in itens if "ativacao" not in item.get("guid", "")]


def juntar(novos, antigos, agora, max_itens):
    por_link = {item["link"]: item for item in antigos}
    for item in novos:
        anterior = por_link.get(item["link"])
        if item["data"] is None:
            item["data"] = (anterior or {}).get("data") or agora
        if not item["resumo"] and anterior:
            item["resumo"] = anterior["resumo"]
        por_link[item["link"]] = item
    itens = sorted(
        por_link.values(), key=lambda item: item["data"] or agora, reverse=True
    )
    return itens[:max_itens]


def montar_feed(config, itens, agora):
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    rss = ET.Element("rss", {"version": "2.0"})
    canal = ET.SubElement(rss, "channel")

    def campo(pai, nome, texto):
        no = ET.SubElement(pai, nome)
        no.text = texto
        return no

    campo(canal, "title", config["titulo"])
    campo(canal, "link", config["pagina"])
    campo(canal, "description", config["descricao"])
    campo(canal, "language", "pt-BR")
    campo(canal, "lastBuildDate", format_datetime(agora))
    campo(canal, "ttl", "60")  # leitores: reler a cada hora

    for item in itens:
        no = ET.SubElement(canal, "item")
        campo(no, "title", item["titulo"])
        campo(no, "link", item["link"])
        guid = campo(no, "guid", item["link"])
        guid.set("isPermaLink", "true")
        if item["resumo"]:
            campo(no, "description", item["resumo"])
        campo(no, "pubDate", format_datetime(item["data"] or agora))
        if config.get("categoria"):
            campo(no, "category", config["categoria"])

    arvore = ET.ElementTree(rss)
    ET.indent(arvore, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True) + b"\n"


def sem_data_de_geracao(conteudo):
    return re.sub(rb"<lastBuildDate>[^<]*</lastBuildDate>", b"", conteudo)


def processar(config, agora):
    arquivo = PASTA / config["arquivo"]
    novos, fonte = buscar_itens(config)
    itens = juntar(
        novos, ler_anterior(arquivo), agora, config.get("max_itens", 50)
    )
    conteudo = montar_feed(config, itens, agora)
    if arquivo.exists() and sem_data_de_geracao(
        arquivo.read_bytes()
    ) == sem_data_de_geracao(conteudo):
        print(f"[{config['slug']}] sem mudanças ({len(itens)} itens).")
        return
    arquivo.write_bytes(conteudo)
    print(
        f"[{config['slug']}] fonte: {fonte} | "
        f"encontrados agora: {len(novos)} | arquivo com {len(itens)} itens."
    )


def main():
    agora = datetime.now(FUSO)
    configs = json.loads((PASTA / "feeds.json").read_text(encoding="utf-8"))["feeds"]
    falhas = 0
    for config in configs:
        try:
            processar(config, agora)
        except Exception as erro:
            falhas += 1
            print(f"::warning::Feed {config['slug']} falhou: {erro}")
            print(f"[{config['slug']}] arquivo anterior mantido.")
    if falhas == len(configs):
        print("ERRO: todos os feeds falharam.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
