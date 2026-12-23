#!/usr/bin/env python3
"""
Gera o feed.xml com as notícias do Palmeiras publicadas no ge.

Como funciona (uma execução por dia, via GitHub Actions ou manualmente):
1. Tenta ler o RSS oficial do ge, nesta ordem:
   - feed do time:      https://ge.globo.com/rss/ge/futebol/times/palmeiras/
   - feed de futebol:   https://ge.globo.com/rss/ge/futebol/   (filtrando Palmeiras)
   - feed geral do ge:  https://ge.globo.com/rss/ge/           (filtrando Palmeiras)
2. Se nenhum RSS responder com notícias do Palmeiras, lê os links de
   notícias da página https://ge.globo.com/futebol/times/palmeiras/
3. Junta as notícias novas com as que já estavam no feed.xml anterior
   (sem repetir, mantendo as 50 mais recentes) e grava o novo feed.xml.

Só entram título, link, data e resumo curto. O texto completo fica no ge,
para onde cada item aponta.

Se nada for encontrado (site fora do ar, bloqueio etc.), o feed.xml
anterior é mantido intacto e o script termina com erro, para a falha
ficar visível no GitHub Actions em vez de publicar um feed vazio.

Sem dependências: só a biblioteca padrão do Python 3.9+.
Uso:  python3 gerar_feed.py
"""

import html
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

PAGINA_FONTE = "https://ge.globo.com/futebol/times/palmeiras/"
FONTES_RSS = [
    # (url, é_feed_do_time)
    ("https://ge.globo.com/rss/ge/futebol/times/palmeiras/", True),
    ("https://ge.globo.com/rss/ge/futebol/", False),
    ("https://ge.globo.com/rss/ge/", False),
]
PALAVRAS_CHAVE = ("palmeiras", "verdão", "verdao", "alviverde")
MAX_ITENS = 50
GUID_ATIVACAO = "urn:rss-palmeiras-ge:ativacao"
ARQUIVO_FEED = Path(__file__).with_name("feed.xml")
FUSO = timezone(timedelta(hours=-3), "America/Fortaleza")


def baixar(url):
    pedido = urllib.request.Request(
        url,
        headers={
            "User-Agent": "rss-palmeiras-ge/1.0 (feed pessoal; 1 acesso por dia)",
            "Accept": "application/rss+xml, application/xml, text/html;q=0.9",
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


def menciona_palmeiras(item):
    junto = f"{item['titulo']} {item['resumo']} {item['link']}".lower()
    return any(palavra in junto for palavra in PALAVRAS_CHAVE)


def ler_rss(conteudo):
    """Extrai os itens de um RSS 2.0. Devolve lista de dicionários."""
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
    """Coleta links de notícias (<a href=".../noticia/...">título</a>)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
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
            if "/noticia/" in href and len(texto) >= 20:
                self.itens.append(
                    {
                        "titulo": texto,
                        "link": link_canonico(urljoin(PAGINA_FONTE, href)),
                        "resumo": "Notícia do Palmeiras publicada no ge. "
                        "Leia a matéria completa na fonte.",
                        "data": None,
                    }
                )


def ler_pagina(conteudo):
    coletor = ColetorDeLinks()
    coletor.feed(conteudo.decode("utf-8", errors="replace"))
    return coletor.itens


def buscar_noticias():
    """Tenta cada fonte, na ordem. Devolve (itens, descrição da fonte)."""
    erros = []
    for url, eh_do_time in FONTES_RSS:
        try:
            itens = ler_rss(baixar(url))
        except Exception as erro:  # rede, HTTP, XML inválido...
            erros.append(f"{url}: {erro}")
            continue
        do_palmeiras = [item for item in itens if menciona_palmeiras(item)]
        # No feed do time, se a maioria menciona o Palmeiras, ele é mesmo
        # do time: aceita tudo (há manchetes sem a palavra "Palmeiras").
        if eh_do_time and itens and len(do_palmeiras) * 2 >= len(itens):
            return itens, f"RSS do time ({url})"
        if do_palmeiras:
            return do_palmeiras, f"RSS do ge filtrado ({url})"
        erros.append(f"{url}: nenhuma notícia do Palmeiras")

    try:
        itens = ler_pagina(baixar(PAGINA_FONTE))
        if itens:
            return itens, f"página do Palmeiras no ge ({PAGINA_FONTE})"
        erros.append(f"{PAGINA_FONTE}: nenhum link de notícia encontrado")
    except Exception as erro:
        erros.append(f"{PAGINA_FONTE}: {erro}")

    raise RuntimeError("Nenhuma fonte respondeu:\n- " + "\n- ".join(erros))


def ler_feed_anterior():
    if not ARQUIVO_FEED.exists():
        return []
    try:
        itens = ler_rss(ARQUIVO_FEED.read_bytes())
    except ET.ParseError:
        return []
    # O item de ativação sai assim que chegam notícias de verdade.
    return [item for item in itens if item.get("guid") != GUID_ATIVACAO]


def juntar(novos, antigos, agora):
    """Novos + antigos, sem repetir link, mais recentes primeiro."""
    por_link = {}
    for item in antigos:
        por_link[item["link"]] = item
    for item in novos:
        anterior = por_link.get(item["link"])
        if item["data"] is None:
            # Sem data na fonte: mantém a data da primeira vez que apareceu.
            item["data"] = (anterior or {}).get("data") or agora
        if not item["resumo"] and anterior:
            item["resumo"] = anterior["resumo"]
        por_link[item["link"]] = item
    itens = sorted(
        por_link.values(),
        key=lambda item: item["data"] or agora,
        reverse=True,
    )
    return itens[:MAX_ITENS]


def montar_feed(itens, agora):
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    rss = ET.Element("rss", {"version": "2.0"})
    canal = ET.SubElement(rss, "channel")

    def campo(pai, nome, texto):
        no = ET.SubElement(pai, nome)
        no.text = texto
        return no

    campo(canal, "title", "Palmeiras no ge — notícias")
    campo(canal, "link", PAGINA_FONTE)
    campo(
        canal,
        "description",
        "Manchetes do Palmeiras publicadas no ge, atualizadas diariamente. "
        "Cada item leva à matéria completa na fonte.",
    )
    campo(canal, "language", "pt-BR")
    campo(canal, "lastBuildDate", format_datetime(agora))
    # Leitores: reler a cada hora. O feed muda 1x por dia (08:00), e assim
    # eles pegam as manchetes novas logo depois, sem esperar um dia inteiro.
    campo(canal, "ttl", "60")

    endereco_feed = os.environ.get("FEED_URL", "").strip()
    if endereco_feed:
        ET.SubElement(
            canal,
            "{http://www.w3.org/2005/Atom}link",
            {
                "href": endereco_feed,
                "rel": "self",
                "type": "application/rss+xml",
            },
        )

    for item in itens:
        no = ET.SubElement(canal, "item")
        campo(no, "title", item["titulo"])
        campo(no, "link", item["link"])
        guid = campo(no, "guid", item["link"])
        guid.set("isPermaLink", "true")
        if item["resumo"]:
            campo(no, "description", item["resumo"])
        campo(no, "pubDate", format_datetime(item["data"] or agora))
        campo(no, "category", "Palmeiras")

    arvore = ET.ElementTree(rss)
    ET.indent(arvore, space="  ")
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True) + b"\n"


def main():
    agora = datetime.now(FUSO)
    try:
        novos, fonte = buscar_noticias()
    except RuntimeError as erro:
        print(f"ERRO: {erro}", file=sys.stderr)
        print("feed.xml anterior mantido, sem alterações.", file=sys.stderr)
        return 1

    itens = juntar(novos, ler_feed_anterior(), agora)
    ARQUIVO_FEED.write_bytes(montar_feed(itens, agora))
    print(f"Fonte usada: {fonte}")
    print(f"Notícias encontradas agora: {len(novos)}")
    print(f"feed.xml atualizado com {len(itens)} itens.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
