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


def _data_da_vaga(textos, agora):
    """Data de publicação a partir dos textos do card da vaga.

    O Vagas.com.br mostra data relativa nos primeiros dias
    ("Há 2 dias", "Há 5 horas") e depois DD/MM/AAAA. Data relativa
    vira aproximação a partir do momento da coleta; sem data
    reconhecível, devolve None e vale a data da primeira coleta.
    """
    junto = " ".join(textos)
    casamento = re.search(r"\b(\d{2})/(\d{2})/(\d{4})\b", junto)
    if casamento:
        dia, mes, ano = (int(parte) for parte in casamento.groups())
        try:
            return datetime(ano, mes, dia, tzinfo=FUSO)
        except ValueError:
            return None
    casamento = re.search(
        r"h[áa]\s+(\d+)\s+(hora|horas|dia|dias|semana|semanas|m[êe]s|meses)",
        junto,
        re.IGNORECASE,
    )
    if casamento and agora is not None:
        quantidade, unidade = int(casamento.group(1)), casamento.group(2).lower()
        if unidade.startswith("hora"):
            return agora - timedelta(hours=quantidade)
        if unidade.startswith("dia"):
            return agora - timedelta(days=quantidade)
        if unidade.startswith("semana"):
            return agora - timedelta(weeks=quantidade)
        return agora - timedelta(days=30 * quantidade)
    if agora is not None and re.search(r"\bhoje\b", junto, re.IGNORECASE):
        return agora
    if agora is not None and re.search(r"\bontem\b", junto, re.IGNORECASE):
        return agora - timedelta(days=1)
    return None


class ColetorDeVagas(HTMLParser):
    """Coleta vagas de uma página de listagem do Vagas.com.br.

    Estrutura observada na página pública (2026-12-30): cada vaga é
    um <h2> com link /vagas/v<número>/<slug> contendo só o título;
    em seguida, como textos do mesmo card e nesta ordem, vêm
    empresa, nível, trecho da descrição, local e data. O coletor
    não depende de classes CSS: ancora no link da vaga e lê os
    textos seguintes até a data ou até a próxima vaga.
    """

    def __init__(self, pagina, agora=None):
        super().__init__(convert_charrefs=True)
        self.pagina = pagina
        self.agora = agora
        self.itens = []
        self._em_h2 = False
        self._href = None
        self._titulo = []
        self._atual = None
        self._ignorar = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._ignorar += 1
        elif tag == "h2":
            self._em_h2 = True
        elif tag == "a" and self._em_h2:
            href = dict(attrs).get("href") or ""
            if re.search(r"/vagas/v\d+/", href):
                self._href = href
                self._titulo = []

    def handle_data(self, dados):
        if self._ignorar:
            return
        if self._href is not None:
            self._titulo.append(dados)
        elif self._atual is not None and not self._atual["_fechado"]:
            texto = limpar_texto(dados)
            if texto and texto not in self._atual["_textos"][-1:]:
                self._atual["_textos"].append(texto)
                if _data_da_vaga([texto], self.agora) is not None:
                    self._atual["_fechado"] = True
                elif len(self._atual["_textos"]) >= 14:
                    self._atual["_fechado"] = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._ignorar:
            self._ignorar -= 1
        elif tag == "a" and self._href is not None:
            titulo = limpar_texto(" ".join(self._titulo))
            link = link_canonico(urljoin(self.pagina, self._href))
            self._href, self._titulo = None, []
            if titulo and all(item["link"] != link for item in self.itens):
                self._atual = {
                    "titulo": titulo,
                    "link": link,
                    "resumo": "",
                    "data": None,
                    "guid": "",
                    "_textos": [],
                    "_fechado": False,
                }
                self.itens.append(self._atual)
        elif tag == "h2":
            self._em_h2 = False

    def finalizar(self):
        for item in self.itens:
            textos = item.pop("_textos")
            item.pop("_fechado")
            item["data"] = _data_da_vaga(textos, self.agora)
            # A data não entra no resumo; o resto (empresa, nível,
            # descrição, local) entra, sem repetir trechos.
            uteis = []
            for texto in textos:
                if _data_da_vaga([texto], self.agora) is not None:
                    continue
                if texto not in uteis:
                    uteis.append(texto)
            if uteis and len(uteis[0]) <= 60:
                # Primeiro texto do card é a empresa: vai para o
                # título, para o leitor mostrar "Cargo — Empresa".
                item["titulo"] = f"{item['titulo']} — {uteis[0]}"
            # O local vem fragmentado ("Fortaleza" + "/ CE"): junta
            # fragmentos que começam com "/" ao trecho anterior.
            partes = []
            for texto in uteis:
                if partes and texto.startswith("/"):
                    partes[-1] = f"{partes[-1]} {texto}"
                else:
                    partes.append(texto)
            item["resumo"] = resumir(" • ".join(partes))
        return self.itens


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


def buscar_itens(config, agora=None):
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
            conteudo = baixar(pagina).decode("utf-8", errors="replace")
            if config.get("tipo") == "vagas":
                coletor = ColetorDeVagas(pagina, agora)
                coletor.feed(conteudo)
                itens = coletor.finalizar()
                if itens:
                    return itens, f"página de vagas ({pagina})"
                erros.append(f"{pagina}: nenhuma vaga encontrada")
            else:
                coletor = ColetorDeLinks(pagina, config.get("padrao_link", "/"))
                coletor.feed(conteudo)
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
    novos, fonte = buscar_itens(config, agora)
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
