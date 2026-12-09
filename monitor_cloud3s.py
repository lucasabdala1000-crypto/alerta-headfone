import json
import os
import re
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

# ================= CONFIGURAÇÕES =================
PRECO_ALVO = 650.00
PRECO_MIN_SANIDADE = 300.00

DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK", "")
GMAIL_EMAIL = os.environ.get("GMAIL_EMAIL", "")
GMAIL_SENHA_APP = os.environ.get("GMAIL_SENHA_APP", "")

ARQUIVO_HISTORICO = Path("alertas_enviados.json")

URLS_KABUM = [
    (
        "KaBuM! (Preto e Vermelho - A59Z0AA)",
        "https://www.kabum.com.br/produto/1023164/headset-gamer-sem-fio-hyperx-cloud-iii-s-dts-headphone-x-bateria-ate-120h-preto-e-vermelho-a59z0aa",
    ),
    (
        "KaBuM! (Preto - A59YZAA)",
        "https://www.kabum.com.br/produto/1023163/headset-gamer-sem-fio-hyperx-cloud-iii-s-dts-headphone-x-bateria-ate-120h-preto-a59yzaa",
    ),
]

URL_AMAZON_BUSCA = "https://www.amazon.com.br/s?k=HyperX+Cloud+III+S+Wireless"
URL_PELANDO_BUSCA = "https://www.pelando.com.br/busca/cloud%20iii%20s"

PALAVRAS_BLOQUEADAS = [
    "almofada", "earpad", "espuma", "case", "estojo",
    "suporte", "reposição", "reposicao", "substituição",
    "substituicao", "com fio", "wired",
]

PALAVRAS_EXPIRADA = [
    "expirada", "encerrada", "esgotada", "finalizada", "acabou",
]
# =================================================


def log(msg: str):
    agora = datetime.now().strftime("%H:%M:%S")
    print(f"[{agora}] {msg}")


def formatar_reais(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def parse_preco_br(texto: str, exigir_rs: bool = False) -> float | None:
    if not texto:
        return None
    match_rs_dec = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})", texto)
    if match_rs_dec:
        return float(match_rs_dec.group(1).replace(".", "").replace(",", "."))
    match_rs_int = re.search(r"R\$\s*(\d{1,3}(?:\.\d{3})+|\d{3,4})\b", texto)
    if match_rs_int:
        return float(match_rs_int.group(1).replace(".", ""))
    if exigir_rs:
        return None
    match = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})", texto)
    if match:
        return float(match.group(1).replace(".", "").replace(",", "."))
    match_en = re.search(r"\b(\d{3,4}(?:\.\d{1,2})?)\b", texto)
    if match_en:
        return float(match_en.group(1))
    return None


def titulo_valido_cloud_3s(titulo: str) -> bool:
    t = titulo.lower()
    if any(p in t for p in PALAVRAS_BLOQUEADAS):
        return False
    return bool(re.search(r"(cloud\s*(iii|3)\s*-?\s*s\b|a59z0aa|a59yzaa)", t))


def carregar_historico() -> dict:
    if ARQUIVO_HISTORICO.exists():
        try:
            return json.loads(ARQUIVO_HISTORICO.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def salvar_historico(dados: dict):
    ARQUIVO_HISTORICO.write_text(
        json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def enviar_alerta(fonte: str, titulo: str, preco: float, url: str):
    preco_fmt = formatar_reais(preco)
    log(f"🔥 ALERTA DISPARADO! {fonte} -> {preco_fmt}")

    # 1) Envio para o Discord
    if DISCORD_WEBHOOK:
        texto_discord = (
            f"🚨 **ALERTA DE PREÇO — HYPERX CLOUD III S WIRELESS**\n\n"
            f"💰 **Preço:** {preco_fmt}\n"
            f"🏪 **Fonte:** {fonte}\n"
            f"🎧 **Item:** {titulo}\n"
            f"🔗 {url}"
        )
        try:
            resp = requests.post(
                DISCORD_WEBHOOK,
                json={"content": texto_discord},
                timeout=15,
            )
            if resp.status_code in (200, 204):
                log("✅ Alerta enviado para o Discord!")
            else:
                log(f"Erro no Discord: {resp.status_code} - {resp.text}")
        except Exception as e:
            log(f"Falha ao enviar pro Discord: {e}")

    # 2) Envio para o Gmail
    if GMAIL_EMAIL and GMAIL_SENHA_APP:
        try:
            msg = EmailMessage()
            msg["Subject"] = f"🚨 Cloud III S por {preco_fmt} ({fonte})"
            msg["From"] = GMAIL_EMAIL
            msg["To"] = GMAIL_EMAIL
            msg.set_content(
                f"O HyperX Cloud III S Wireless baixou da sua meta!\n\n"
                f"Preço encontrado: {preco_fmt}\n"
                f"Fonte: {fonte}\n"
                f"Item: {titulo}\n"
                f"Link: {url}\n"
            )
            senha = GMAIL_SENHA_APP.replace(" ", "")
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
                smtp.login(GMAIL_EMAIL, senha)
                smtp.send_message(msg)
            log("✅ Alerta enviado para o Gmail!")
        except Exception as e:
            log(f"Falha ao enviar pro Gmail: {e}")


def checar_kabum(page) -> list[dict]:
    achados = []
    for nome, url in URLS_KABUM:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
            soup = BeautifulSoup(page.content(), "html.parser")

            preco = None
            h4 = soup.find("h4", string=re.compile(r"R\$"))
            if h4:
                preco = parse_preco_br(h4.get_text())

            if preco is None:
                for script in soup.find_all("script", type="application/ld+json"):
                    try:
                        data = json.loads(script.string or "")
                        if isinstance(data, dict) and "offers" in data:
                            offers = data["offers"]
                            if isinstance(offers, list):
                                offers = offers[0]
                            val = offers.get("price") or offers.get("lowPrice")
                            if val:
                                preco = float(val)
                                break
                    except Exception:
                        continue

            if preco and preco >= PRECO_MIN_SANIDADE:
                log(f"{nome}: {formatar_reais(preco)}")
                achados.append({"fonte": nome, "titulo": nome, "preco": preco, "url": url})
            else:
                log(f"{nome}: não consegui ler o preço (pode estar sem estoque).")
        except Exception as e:
            log(f"Erro ao checar {nome}: {e}")
    return achados


def checar_amazon(page) -> list[dict]:
    achados = []
    try:
        page.goto(URL_AMAZON_BUSCA, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3500)

        botao = page.locator("button:has-text('Continuar comprando')")
        if botao.count() > 0:
            botao.first.click()
            page.wait_for_timeout(3000)

        soup = BeautifulSoup(page.content(), "html.parser")
        cards = soup.select('div[data-component-type="s-search-result"]')
        menor = None

        for card in cards[:25]:
            h2 = card.select_one("h2")
            link_tag = (
                card.select_one('a[href*="/dp/"]')
                or card.select_one("h2 a")
                or card.select_one("a.a-link-normal")
            )
            preco_tag = card.select_one("span.a-price span.a-offscreen")

            if not (h2 and link_tag and preco_tag):
                continue

            titulo = h2.get_text(" ", strip=True)
            if not titulo_valido_cloud_3s(titulo):
                continue

            preco = parse_preco_br(preco_tag.get_text())
            if not preco or preco < PRECO_MIN_SANIDADE:
                continue

            href = link_tag.get("href", "")
            url = href if href.startswith("http") else f"https://www.amazon.com.br{href}"

            if menor is None or preco < menor["preco"]:
                menor = {
                    "fonte": "Amazon Brasil",
                    "titulo": titulo,
                    "preco": preco,
                    "url": url.split("?")[0],
                }

        if menor:
            log(f"Amazon Brasil (menor): {formatar_reais(menor['preco'])}")
            achados.append(menor)
        else:
            log(f"Amazon Brasil: nenhum Cloud III S Wireless válido encontrado (cards lidos: {len(cards)}).")
    except Exception as e:
        log(f"Erro ao checar Amazon: {e}")
    return achados


def checar_pelando(page) -> list[dict]:
    achados = []
    try:
        page.goto(URL_PELANDO_BUSCA, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3500)
        soup = BeautifulSoup(page.content(), "html.parser")

        vistos = set()
        for link in soup.select('a[href*="/d/"]'):
            href = link.get("href", "")
            if href in vistos:
                continue
            vistos.add(href)

            bloco = link.find_parent("li") or link.find_parent("article") or link.parent
            texto = bloco.get_text(" ", strip=True) if bloco else link.get_text(" ", strip=True)
            texto_lower = texto.lower()

            if any(p in texto_lower for p in PALAVRAS_EXPIRADA):
                continue

            if not titulo_valido_cloud_3s(texto):
                continue

            preco = parse_preco_br(texto, exigir_rs=True)
            if not preco or preco < PRECO_MIN_SANIDADE:
                continue

            url = href if href.startswith("http") else f"https://www.pelando.com.br{href}"
            achados.append(
                {
                    "fonte": "Pelando (Oferta/Cupom)",
                    "titulo": texto[:110],
                    "preco": preco,
                    "url": url,
                }
            )

        if achados:
            menor = min(achados, key=lambda x: x["preco"])
            log(f"Pelando (ativa mais barata): {formatar_reais(menor['preco'])}")
        else:
            log("Pelando: nenhuma oferta ativa do Cloud III S no momento.")
    except Exception as e:
        log(f"Erro ao checar Pelando: {e}")
    return achados


def executar_varredura():
    log(f"=== Varredura iniciada (meta: até {formatar_reais(PRECO_ALVO)}) ===")
    historico = carregar_historico()
    ofertas = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="pt-BR",
            extra_http_headers={"Accept-Language": "pt-BR,pt;q=0.9"},
        )
        page = context.new_page()

        ofertas.extend(checar_kabum(page))
        ofertas.extend(checar_amazon(page))
        ofertas.extend(checar_pelando(page))

        browser.close()

    for item in ofertas:
        preco = item["preco"]
        if PRECO_MIN_SANIDADE <= preco <= PRECO_ALVO:
            chave = f"{item['fonte']}|{item['url']}"
            ultimo_avisado = historico.get(chave)

            if ultimo_avisado is None or preco < ultimo_avisado:
                enviar_alerta(item["fonte"], item["titulo"], preco, item["url"])
                historico[chave] = preco
                salvar_historico(historico)

    log("=== Varredura concluída ===")


if __name__ == "__main__":
    executar_varredura()
