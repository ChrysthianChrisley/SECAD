#!/usr/bin/env python3
"""
Servidor local para o Painel de Atualização de Andamentos por PDF (SECAD - PGUERJ).
Usa apenas a biblioteca padrão do Python 3.

Execução:
  python secad_painel.py
  python secad_painel.py --porta 8765 --pasta Documentos_PDF
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import socket
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from secad_automacao import (
    DEFAULT_BASE_URL,
    SecadClient,
    SecadError,
    carregar_env,
    extrair_dados_nome_pdf,
    montar_despacho_procurador,
    montar_despacho_responsavel,
    normalizar_numero,
)
from secad_config import (
    TRT_REGRAS_PADRAO,
    ler_trt_regras,
    limpar_config_salva,
    obter_credenciais_ativas,
    resolver_credenciais,
    restaurar_trt_regras,
    salvar_config,
    salvar_trt_regras,
)
from secad_version import APP_BUILD_DATE, APP_NAME, APP_VERSION, UPDATE_CHECK_URL


MODO_EXECUTAVEL = bool(getattr(sys, "frozen", False))
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DIR = Path(sys.executable).resolve().parent if MODO_EXECUTAVEL else Path(__file__).resolve().parent
PAINEL_HTML = RESOURCE_DIR / "painel_pdf.html"
LOGO_CANDIDATOS = [
    RESOURCE_DIR / "pguerj-uerj.png",
    APP_DIR / "assets" / "pguerj-uerj.png",
    APP_DIR / "pguerj-uerj.png",
    APP_DIR / "SECAD _ PGUERJ_files" / "pguerj-uerj.png",
    APP_DIR / "SECAD _ Área de trabalho_files" / "pguerj-uerj.png",
]


def localizar_logo() -> Path | None:
    for caminho in LOGO_CANDIDATOS:
        if caminho.exists():
            return caminho
    return None


def resolver_subpasta(pasta_raiz: Path, subpasta: str) -> tuple[Path, str]:
    """Resolve uma subpasta relativa dentro de Documentos_PDF com proteção contra path traversal."""
    pasta_raiz.mkdir(parents=True, exist_ok=True)
    sub_limpa = (subpasta or "").strip().replace("\\", "/").strip("/")
    if not sub_limpa:
        return pasta_raiz, ""
    alvo = (pasta_raiz / sub_limpa).resolve()
    raiz_res = pasta_raiz.resolve()
    try:
        alvo.relative_to(raiz_res)
    except ValueError as exc:
        raise SecadError("Subpasta inválida fora de Documentos_PDF.") from exc
    if not alvo.exists() or not alvo.is_dir():
        raise SecadError(f"Subpasta não encontrada: {sub_limpa}")
    rel = alvo.relative_to(raiz_res).as_posix()
    return alvo, rel


def listar_subpastas(pasta_raiz: Path) -> list[dict[str, Any]]:
    """Lista a raiz e todas as subpastas existentes em Documentos_PDF com contagem de PDFs."""
    pasta_raiz.mkdir(parents=True, exist_ok=True)
    raiz_res = pasta_raiz.resolve()
    resultado: list[dict[str, Any]] = []

    def contar_pdfs(p: Path) -> int:
        return sum(1 for arq in p.iterdir() if arq.is_file() and arq.suffix.lower() == ".pdf")

    resultado.append({"valor": "", "label": "Documentos_PDF (raiz)", "qtd_pdfs": contar_pdfs(raiz_res)})
    for sub in sorted((d for d in raiz_res.rglob("*") if d.is_dir()), key=lambda d: d.as_posix().lower()):
        rel = sub.relative_to(raiz_res).as_posix()
        resultado.append({"valor": rel, "label": f"Documentos_PDF/{rel}", "qtd_pdfs": contar_pdfs(sub)})
    return resultado


def listar_pdfs(pasta_pdf: Path, subpasta: str = "") -> tuple[list[dict[str, Any]], Path, str]:
    alvo, rel = resolver_subpasta(pasta_pdf, subpasta)
    arquivos = sorted(
        (p for p in alvo.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"),
        key=lambda p: p.name.lower(),
    )
    itens: list[dict[str, Any]] = []
    for arq in arquivos:
        dados = extrair_dados_nome_pdf(arq.name)
        dados["tamanho_bytes"] = arq.stat().st_size
        dados["subpasta"] = rel
        itens.append(dados)
    return itens, alvo, rel


def _aplicar_ferias_se_titular(
    responsavel: str,
    trt_regras: list[dict[str, Any]] | None,
    tipo_expediente: str = "Publicação",
) -> str:
    """
    Se o Responsável do SECAD corresponder a um procurador marcado como 'em férias' nas regras TRT
    (ex.: processo do interior como 5.01.0265), aplica a substituição e o aviso de férias.
    """
    if not responsavel:
        return montar_despacho_responsavel(responsavel, tipo_expediente=tipo_expediente)
    if trt_regras:
        resp_norm = normalizar_texto_comparacao(responsavel)
        for regra in trt_regras:
            if not regra.get("em_ferias") or not regra.get("substituto"):
                continue
            titular_raw = str(regra.get("procurador") or "").strip()
            titular_sem_titulo = re.sub(r"^Dr(?:a|ª|º)?\.?\s+", "", titular_raw, flags=re.IGNORECASE).strip()
            titular_norm = normalizar_texto_comparacao(titular_sem_titulo)
            if titular_norm and (titular_norm in resp_norm or resp_norm.startswith(titular_norm)):
                return montar_despacho_procurador(
                    regra["substituto"],
                    ferias_titular=titular_raw,
                    tipo_expediente=tipo_expediente,
                )
    return montar_despacho_responsavel(responsavel, tipo_expediente=tipo_expediente)


def _parse_semver(tag: str) -> tuple[int, int, int]:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def verificar_atualizacao_github(github_token: str = "") -> dict[str, Any]:
    """Consulta a última Release no GitHub (público ou privado com token) e compara SemVer."""
    if not UPDATE_CHECK_URL:
        return {
            "ok": False,
            "erro": "URL de atualização (UPDATE_CHECK_URL) não configurada em secad_version.py.",
        }

    headers = {
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        "Accept": "application/vnd.github+json",
    }
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    req = urllib.request.Request(UPDATE_CHECK_URL, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            dica = (
                "Para repositório privado no GitHub, informe um Token GitHub (Fine-Grained PAT com permissão Contents: Read-only) em 'Dados de acesso'."
                if not github_token
                else "Verifique se o Token GitHub informado tem permissão 'Contents: Read-only' no repositório e se já existe ao menos uma Release publicada."
            )
            return {
                "ok": True,
                "versao_atual": APP_VERSION,
                "versao_disponivel": "",
                "atualizacao_disponivel": False,
                "precisa_token": not bool(github_token),
                "mensagem": f"Não foi possível consultar Releases (HTTP {exc.code}). {dica}",
            }
        raise SecadError(f"Erro HTTP {exc.code} ao consultar atualizações no GitHub: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise SecadError(f"Falha de conexão ao verificar atualizações no GitHub: {exc}") from exc

    tag = str(data.get("tag_name") or "").strip()
    ver_remota = tag.lstrip("vV")
    atualizacao_disp = _parse_semver(ver_remota) > _parse_semver(APP_VERSION)

    assets = data.get("assets") or []
    exe_asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)

    return {
        "ok": True,
        "versao_atual": APP_VERSION,
        "versao_disponivel": ver_remota or tag,
        "tag_name": tag,
        "atualizacao_disponivel": atualizacao_disp,
        "nome_release": str(data.get("name") or tag),
        "notas": str(data.get("body") or "").strip()[:600],
        "html_url": str(data.get("html_url") or ""),
        "asset_nome": str(exe_asset.get("name") or "") if exe_asset else "",
        "asset_api_url": str(exe_asset.get("url") or "") if exe_asset else "",
        "asset_download_url": str(exe_asset.get("browser_download_url") or "") if exe_asset else "",
        "asset_tamanho": int(exe_asset.get("size") or 0) if exe_asset else 0,
        "precisa_token": False,
        "mensagem": (
            f"Nova versão disponível: v{ver_remota} (você está na v{APP_VERSION})."
            if atualizacao_disp
            else f"Você já está na versão mais recente (v{APP_VERSION})."
        ),
    }


def baixar_atualizacao_github(
    asset_api_url: str,
    asset_download_url: str,
    asset_nome: str,
    github_token: str = "",
) -> dict[str, Any]:
    """Baixa o executável da Release do GitHub (suporta repositório privado via API asset URL)."""
    nome_seguro = Path(asset_nome or "SECAD_Andamentos_novo.exe").name
    if not nome_seguro.lower().endswith(".exe"):
        nome_seguro += ".exe"

    url = asset_api_url if (github_token and asset_api_url) else (asset_download_url or asset_api_url)
    if not url:
        raise SecadError("URL de download do executável não informada na Release.")

    headers = {
        "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        "Accept": "application/octet-stream",
    }
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    destino = APP_DIR / nome_seguro
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            conteudo = resp.read()
    except urllib.error.HTTPError as exc:
        raise SecadError(f"Erro HTTP {exc.code} ao baixar executável do GitHub: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise SecadError(f"Falha de conexão ao baixar executável do GitHub: {exc}") from exc

    destino.write_bytes(conteudo)
    return {
        "ok": True,
        "arquivo_salvo": str(destino),
        "nome_arquivo": nome_seguro,
        "tamanho_bytes": len(conteudo),
        "mensagem": f"Nova versão salva em {destino}. Feche este painel e abra {nome_seguro}.",
    }


def normalizar_texto_comparacao(texto: str) -> str:
    return " ".join(texto.strip().lower().split())


def _processar_andamento_processo(
    client: SecadClient,
    proc: dict[str, str],
    despacho: str,
    modo: str,
    data_custom: str | None = None,
    evitar_duplicidade: bool = True,
    usar_responsavel_secad: bool = False,
    trt_regras: list[dict[str, Any]] | None = None,
    tipo_expediente: str = "Publicação",
) -> dict[str, Any]:
    """
    Executa verificação ou gravação de andamento em um processo já localizado/criado,
    garantindo comportamento idêntico para processos existentes e recém-criados.
    """
    codigo = proc["codigo_instancia"]
    despacho_final = despacho

    if usar_responsavel_secad and proc.get("responsavel"):
        despacho_final = _aplicar_ferias_se_titular(
            proc["responsavel"],
            trt_regras,
            tipo_expediente=tipo_expediente,
        )

    try:
        data_servidor, andamentos = client.listar_andamentos(codigo)
    except Exception as exc:
        return {
            "despacho": despacho_final,
            "status": "erro",
            "mensagem": f"Erro ao carregar andamentos do processo: {exc}",
            "ultima_atualizacao": None,
        }

    ultimo = andamentos[0] if andamentos else None

    if modo == "verificar":
        return {
            "despacho": despacho_final,
            "status": "encontrado",
            "mensagem": (
                f"Processo localizado ({proc['juizo']}). Pronto para atualizar."
                if proc.get("juizo")
                else "Processo localizado no SECAD. Pronto para atualizar."
            ),
            "ultima_atualizacao": ultimo,
        }

    if not despacho_final:
        return {
            "despacho": despacho_final,
            "status": "erro",
            "mensagem": "Texto do despacho está vazio.",
            "ultima_atualizacao": ultimo,
        }

    data_alvo = (data_custom or data_servidor).strip()

    if evitar_duplicidade and andamentos:
        despacho_norm = normalizar_texto_comparacao(despacho_final)
        ja_existe = next(
            (
                a
                for a in andamentos
                if a.get("data", "").strip() == data_alvo
                and normalizar_texto_comparacao(a.get("descricao", "")) == despacho_norm
            ),
            None,
        )
        if ja_existe:
            return {
                "despacho": despacho_final,
                "status": "ja_atualizado",
                "mensagem": f"Andamento idêntico já registrado em {data_alvo} (duplicidade evitada).",
                "ultima_atualizacao": ja_existe,
            }

    try:
        salvo = client.registrar_andamento(codigo, despacho_final, data=data_alvo)
        return {
            "despacho": despacho_final,
            "status": "atualizado",
            "mensagem": f"Andamento gravado com sucesso (ID {salvo.get('id', '-')}).",
            "ultima_atualizacao": salvo,
        }
    except Exception as exc:
        return {
            "despacho": despacho_final,
            "status": "erro",
            "mensagem": f"Erro ao salvar andamento: {exc}",
            "ultima_atualizacao": ultimo,
        }


def executar_lote_secad(
    itens: list[dict[str, Any]],
    modo: str,
    data_custom: str | None = None,
    evitar_duplicidade: bool = True,
    env_path: Path | None = None,
    trt_regras: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Executa verificação (modo='verificar') ou atualização (modo='atualizar') em lote no SECAD.
    Mantém uma única sessão autenticada e encerra com logout ao finalizar.
    """
    base_url, usuario, senha = obter_credenciais_ativas(env_path)
    resultados: list[dict[str, Any]] = []

    with SecadClient(base_url, usuario, senha) as client:
        for item in itens:
            arquivo = str(item.get("arquivo", "")).strip()
            numero_raw = str(item.get("numero", "")).strip()
            numero = normalizar_numero(numero_raw)
            despacho = str(item.get("despacho", "")).strip()
            codigo_forcado = str(item.get("codigo_instancia", "")).strip()
            usar_responsavel_secad = bool(item.get("usar_responsavel_secad", False))
            tipo_expediente = str(item.get("tipo_expediente") or "Publicação").strip()

            base_res: dict[str, Any] = {
                "arquivo": arquivo,
                "numero": numero,
                "despacho": despacho,
                "status": "",
                "mensagem": "",
                "processo": None,
                "ultima_atualizacao": None,
                "opcoes_instancia": [],
            }

            if len(numero) < 3 and not codigo_forcado:
                base_res["status"] = "erro"
                base_res["mensagem"] = "Número de processo não identificado no nome do arquivo."
                resultados.append(base_res)
                continue

            try:
                if codigo_forcado:
                    encontrados = [
                        {
                            "codigo_instancia": codigo_forcado,
                            "numero": numero,
                            "autor": str(item.get("autor", "")),
                            "juizo": str(item.get("juizo", "")),
                            "setor": str(item.get("setor", "")),
                            "responsavel": str(item.get("responsavel", "")),
                            "findo": str(item.get("findo", "")),
                        }
                    ]
                else:
                    encontrados = client.buscar_processo(numero, filtro="Todos")
            except Exception as exc:
                base_res["status"] = "erro"
                base_res["mensagem"] = f"Erro ao consultar SECAD: {exc}"
                resultados.append(base_res)
                continue

            if not encontrados:
                base_res["status"] = "nao_encontrado"
                base_res["mensagem"] = "Processo não consta no sistema SECAD."
                resultados.append(base_res)
                continue

            if len(encontrados) > 1:
                base_res["status"] = "multiplos"
                base_res["mensagem"] = (
                    f"Foram encontrados {len(encontrados)} registros/juízos para este número. "
                    "Selecione o juízo desejado antes de atualizar."
                )
                base_res["opcoes_instancia"] = encontrados
                resultados.append(base_res)
                continue

            proc = encontrados[0]
            base_res["processo"] = proc
            etapa = _processar_andamento_processo(
                client=client,
                proc=proc,
                despacho=despacho,
                modo=modo,
                data_custom=data_custom,
                evitar_duplicidade=evitar_duplicidade,
                usar_responsavel_secad=usar_responsavel_secad,
                trt_regras=trt_regras,
                tipo_expediente=tipo_expediente,
            )
            base_res.update(etapa)
            resultados.append(base_res)

    return {
        "ok": True,
        "modo": modo,
        "total": len(resultados),
        "resultados": resultados,
    }


def criar_handler(pasta_pdf: Path, env_path: Path | None = None, shutdown_callback=None):
    operacao_lock = threading.Lock()
    opcoes_cache: dict[str, Any] = {"dados": None}

    def resumo_config_publico() -> dict[str, Any]:
        info = resolver_credenciais(env_path)
        return {
            "ok": True,
            "configurado": bool(info["configurado"]),
            "fonte": info["fonte"],
            "base_url": info["base_url"],
            "username": info["username"],
            "tem_senha": bool(info["password"]),
            "tem_senha_exclusao": bool(info["delete_password"]),
            "tem_github_token": bool(info.get("github_token")),
            "caminho_config": info["caminho_config"],
            "pasta_pdf": str(pasta_pdf),
            "modo_executavel": MODO_EXECUTAVEL,
            "versao": APP_VERSION,
            "data_build": APP_BUILD_DATE,
            "app_nome": APP_NAME,
        }

    class PainelHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Mantém log limpo no console
            pass

        def _send_bytes(self, status: int, content_type: str, payload: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", payload)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path in ("/", "/painel_pdf.html"):
                if not PAINEL_HTML.exists():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "erro": "painel_pdf.html não encontrado."})
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    "text/html; charset=utf-8",
                    PAINEL_HTML.read_bytes(),
                )
                return

            if path == "/assets/pguerj-uerj.png":
                logo = localizar_logo()
                if not logo:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.end_headers()
                    return
                ctype, _ = mimetypes.guess_type(str(logo))
                self._send_bytes(HTTPStatus.OK, ctype or "image/png", logo.read_bytes())
                return

            if path == "/api/arquivos":
                try:
                    qs = urllib.parse.parse_qs(parsed.query)
                    subpasta_req = (qs.get("subpasta") or [""])[0]
                    subpastas = listar_subpastas(pasta_pdf)

                    # Se não foi pedida subpasta específica e a raiz está vazia,
                    # seleciona automaticamente a primeira subpasta que possuir PDFs (ex.: DEZ).
                    if "subpasta" not in qs and subpastas and subpastas[0]["qtd_pdfs"] == 0:
                        com_pdfs = next((s for s in subpastas[1:] if s["qtd_pdfs"] > 0), None)
                        if com_pdfs:
                            subpasta_req = com_pdfs["valor"]

                    arquivos, alvo, sub_rel = listar_pdfs(pasta_pdf, subpasta_req)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "pasta": str(alvo),
                            "pasta_raiz": str(pasta_pdf),
                            "subpasta": sub_rel,
                            "subpastas": subpastas,
                            "total": len(arquivos),
                            "arquivos": arquivos,
                        },
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "erro": str(exc)})
                return

            if path == "/api/trt-regras":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "regras": ler_trt_regras(),
                        "padrao": TRT_REGRAS_PADRAO,
                    },
                )
                return

            if path == "/api/atualizacao/verificar":
                try:
                    info = resolver_credenciais(env_path)
                    res_upd = verificar_atualizacao_github(info.get("github_token", ""))
                    self._send_json(HTTPStatus.OK, res_upd)
                except SecadError as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "erro": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "erro": str(exc)})
                return

            if path == "/api/config":
                self._send_json(HTTPStatus.OK, resumo_config_publico())
                return

            if path == "/api/opcoes-inclusao":
                try:
                    if not opcoes_cache["dados"]:
                        base_url, usuario, senha = obter_credenciais_ativas(env_path)
                        with SecadClient(base_url, usuario, senha) as client:
                            opcoes_cache["dados"] = client.obter_opcoes_inclusao()
                    self._send_json(HTTPStatus.OK, {"ok": True, **opcoes_cache["dados"]})
                except SecadError as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "erro": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "erro": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "erro": "Rota não encontrada."})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path not in (
                "/api/config",
                "/api/config/limpar",
                "/api/trt-regras",
                "/api/trt-regras/restaurar",
                "/api/atualizacao/baixar",
                "/api/encerrar",
                "/api/verificar",
                "/api/atualizar",
                "/api/incluir-processo-inicial",
                "/api/salvar-dados-gerais",
                "/api/incluir-processo",
            ):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "erro": "Rota não encontrada."})
                return

            if path == "/api/encerrar":
                self._send_json(HTTPStatus.OK, {"ok": True, "mensagem": "Encerrando servidor local..."})
                if shutdown_callback:
                    threading.Timer(0.25, shutdown_callback).start()
                return

            if not operacao_lock.acquire(blocking=False):
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "erro": "Já existe uma execução em andamento. Aguarde a conclusão."},
                )
                return

            try:
                body = self._read_json()

                if path == "/api/trt-regras":
                    regras_salvas = salvar_trt_regras(body.get("regras"))
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "regras": regras_salvas,
                            "mensagem": "Regras do módulo TRT salvas com sucesso.",
                        },
                    )
                    return

                if path == "/api/trt-regras/restaurar":
                    regras_padrao = restaurar_trt_regras()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "regras": regras_padrao,
                            "mensagem": "Regras padrão do TRT restauradas.",
                        },
                    )
                    return

                if path == "/api/atualizacao/baixar":
                    info = resolver_credenciais(env_path)
                    res_dl = baixar_atualizacao_github(
                        asset_api_url=str(body.get("asset_api_url") or ""),
                        asset_download_url=str(body.get("asset_download_url") or ""),
                        asset_nome=str(body.get("asset_nome") or ""),
                        github_token=info.get("github_token", ""),
                    )
                    self._send_json(HTTPStatus.OK, res_dl)
                    return

                if path == "/api/config":
                    atual = resolver_credenciais(env_path)
                    base_url = (str(body.get("base_url") or "") or atual["base_url"] or DEFAULT_BASE_URL).strip()
                    username = str(body.get("username") or "").strip()
                    password = str(body.get("password") or "")
                    delete_password = str(body.get("delete_password") or "")
                    github_token = str(body.get("github_token") or "").strip()
                    manter_senha_atual = bool(body.get("manter_senha_atual", True))
                    manter_senha_exc_atual = bool(body.get("manter_senha_exclusao_atual", True))
                    manter_github_token_atual = bool(body.get("manter_github_token_atual", True))
                    testar_conexao = bool(body.get("testar_conexao", True))

                    if not username:
                        raise SecadError("Informe o usuário do SECAD.")
                    if not password:
                        if manter_senha_atual and atual.get("password"):
                            password = atual["password"]
                        else:
                            raise SecadError("Informe a senha do SECAD.")
                    if not delete_password and manter_senha_exc_atual and atual.get("delete_password"):
                        delete_password = atual["delete_password"]
                    if not github_token and manter_github_token_atual and atual.get("github_token"):
                        github_token = atual["github_token"]

                    if testar_conexao:
                        with SecadClient(base_url, username, password):
                            pass

                    salvar_config(
                        base_url=base_url,
                        username=username,
                        password=password,
                        delete_password=delete_password,
                        github_token=github_token,
                    )
                    opcoes_cache["dados"] = None
                    res = resumo_config_publico()
                    res["mensagem"] = "Credenciais validadas e salvas com criptografia no perfil do Windows."
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/config/limpar":
                    limpar_config_salva()
                    opcoes_cache["dados"] = None
                    res = resumo_config_publico()
                    res["mensagem"] = "Credenciais salvas no perfil foram removidas."
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/incluir-processo-inicial":
                    numero = normalizar_numero(str(body.get("numero", "")))
                    num_juizo = str(body.get("num_juizo", "")).strip()
                    juizo = str(body.get("juizo", "")).strip()
                    comarca = str(body.get("comarca", "")).strip()

                    base_url, usuario, senha = obter_credenciais_ativas(env_path)
                    with SecadClient(base_url, usuario, senha) as client:
                        proc = client.incluir_processo(numero, num_juizo, juizo, comarca)
                        data_srv, andamentos = client.listar_andamentos(proc["codigo_instancia"])
                        ultimo = andamentos[0] if andamentos else None

                    juizo_desc = proc.get("juizo") or f"{num_juizo} / {juizo} / {comarca}"
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "arquivo": str(body.get("arquivo", "")).strip(),
                            "numero": numero,
                            "data_servidor": data_srv,
                            "status": "encontrado",
                            "mensagem": f"Processo incluído no SECAD ({juizo_desc}). Preencha os Dados Gerais.",
                            "processo": proc,
                            "ultima_atualizacao": ultimo,
                        },
                    )
                    return

                if path == "/api/salvar-dados-gerais":
                    numero = normalizar_numero(str(body.get("numero", "")))
                    codigo_instancia = str(body.get("codigo_instancia", "")).strip()
                    autor = str(body.get("autor", "")).strip()
                    reu = str(body.get("reu", "")).strip()
                    setor = str(body.get("setor", "")).strip()
                    responsavel = str(body.get("responsavel", "")).strip()
                    data_entrada = str(body.get("data_entrada", "")).strip()
                    registrar_andamento = bool(body.get("registrar_andamento", False))
                    despacho = str(body.get("despacho", "")).strip()
                    data_custom = (body.get("data") or "").strip() or None
                    evitar_duplicidade = bool(body.get("evitar_duplicidade", True))
                    usar_responsavel_secad = bool(body.get("usar_responsavel_secad", False))

                    if not codigo_instancia:
                        raise SecadError("Código interno do processo não informado.")
                    if not autor:
                        raise SecadError("O campo Autor não pode ficar em branco.")
                    if not setor or setor == "0":
                        raise SecadError("O campo Setor não pode ficar em branco.")
                    if not responsavel or responsavel == "0":
                        raise SecadError("O campo Procurador Responsável não pode ficar em branco.")

                    base_url, usuario, senha = obter_credenciais_ativas(env_path)
                    with SecadClient(base_url, usuario, senha) as client:
                        if not data_entrada:
                            data_srv, _ = client.listar_andamentos(codigo_instancia)
                            data_entrada = data_srv

                        client.salvar_dados_gerais(
                            codigo_instancia=codigo_instancia,
                            autor=autor,
                            reu=reu,
                            setor=setor,
                            responsavel=responsavel,
                            data_entrada=data_entrada,
                        )
                        atualizados = client.buscar_processo(numero, filtro="Todos") if numero else []
                        proc = next(
                            (p for p in atualizados if p["codigo_instancia"].lower() == codigo_instancia.lower()),
                            {"codigo_instancia": codigo_instancia, "numero": numero, "autor": autor, "juizo": "", "setor": "", "responsavel": "", "findo": "N"},
                        )

                        if registrar_andamento:
                            etapa = _processar_andamento_processo(
                                client=client,
                                proc=proc,
                                despacho=despacho,
                                modo="atualizar",
                                data_custom=data_custom,
                                evitar_duplicidade=evitar_duplicidade,
                                usar_responsavel_secad=usar_responsavel_secad,
                            )
                            status_final = etapa["status"]
                            despacho_final = etapa["despacho"]
                            ultimo = etapa["ultima_atualizacao"]
                            if status_final in ("atualizado", "ja_atualizado"):
                                msg_final = f"Dados Gerais salvos (entrada {data_entrada}). {etapa['mensagem']}"
                            else:
                                msg_final = f"Dados Gerais salvos (entrada {data_entrada}), mas falhou o andamento: {etapa['mensagem']}"
                        else:
                            _, andamentos = client.listar_andamentos(codigo_instancia)
                            ultimo = andamentos[0] if andamentos else None
                            status_final = "encontrado"
                            despacho_final = despacho
                            msg_final = f"Dados Gerais salvos com sucesso (entrada {data_entrada})."

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "arquivo": str(body.get("arquivo", "")).strip(),
                            "numero": numero,
                            "despacho": despacho_final,
                            "status": status_final,
                            "mensagem": msg_final,
                            "processo": proc,
                            "ultima_atualizacao": ultimo,
                        },
                    )
                    return

                if path == "/api/incluir-processo":
                    numero = normalizar_numero(str(body.get("numero", "")))
                    num_juizo = str(body.get("num_juizo", "")).strip()
                    juizo = str(body.get("juizo", "")).strip()
                    comarca = str(body.get("comarca", "")).strip()
                    autor = str(body.get("autor", "")).strip()
                    reu = str(body.get("reu", "")).strip()
                    setor = str(body.get("setor", "")).strip()
                    responsavel = str(body.get("responsavel", "")).strip()
                    data_entrada = str(body.get("data_entrada", "")).strip()
                    despacho = str(body.get("despacho", "")).strip()
                    data_custom = (body.get("data") or "").strip() or None
                    evitar_duplicidade = bool(body.get("evitar_duplicidade", True))
                    usar_responsavel_secad = bool(body.get("usar_responsavel_secad", False))

                    if not autor:
                        raise SecadError("O campo Autor não pode ficar em branco.")
                    if not setor or setor == "0":
                        raise SecadError("O campo Setor não pode ficar em branco.")
                    if not responsavel or responsavel == "0":
                        raise SecadError("O campo Procurador Responsável não pode ficar em branco.")

                    base_url, usuario, senha = obter_credenciais_ativas(env_path)
                    with SecadClient(base_url, usuario, senha) as client:
                        # 1. Inclui o processo (BDProcessoInicialIncGrv.asp)
                        proc = client.incluir_processo(numero, num_juizo, juizo, comarca)

                        # Determina a data de entrada na UERJ (data do dia) caso não tenha sido enviada
                        if not data_entrada:
                            data_srv, _ = client.listar_andamentos(proc["codigo_instancia"])
                            data_entrada = data_srv

                        # 2. Salva Dados Gerais (BDProcessoAltDadosGeraisGrv.asp)
                        client.salvar_dados_gerais(
                            codigo_instancia=proc["codigo_instancia"],
                            autor=autor,
                            reu=reu,
                            setor=setor,
                            responsavel=responsavel,
                            data_entrada=data_entrada,
                        )

                        # Recarrega os metadados atualizados do processo (Autor, Setor, Responsável)
                        atualizados = client.buscar_processo(numero, filtro="Todos")
                        proc = next(
                            (p for p in atualizados if p["codigo_instancia"].lower() == proc["codigo_instancia"].lower()),
                            proc,
                        )

                        # 3. Registra o andamento da mesma forma que processos existentes
                        etapa = _processar_andamento_processo(
                            client=client,
                            proc=proc,
                            despacho=despacho,
                            modo="atualizar",
                            data_custom=data_custom,
                            evitar_duplicidade=evitar_duplicidade,
                            usar_responsavel_secad=usar_responsavel_secad,
                        )

                    juizo_desc = proc.get("juizo") or f"{num_juizo} / {juizo} / {comarca}"
                    if etapa["status"] in ("atualizado", "ja_atualizado"):
                        mensagem = f"Processo criado ({juizo_desc}), Dados Gerais salvos (entrada {data_entrada}). {etapa['mensagem']}"
                    else:
                        mensagem = f"Processo criado ({juizo_desc}) e Dados Gerais salvos, mas falhou o andamento: {etapa['mensagem']}"

                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "arquivo": str(body.get("arquivo", "")).strip(),
                            "numero": numero,
                            "despacho": etapa["despacho"],
                            "status": etapa["status"],
                            "mensagem": mensagem,
                            "processo": proc,
                            "ultima_atualizacao": etapa["ultima_atualizacao"],
                        },
                    )
                    return

                itens = body.get("itens")
                if not isinstance(itens, list) or not itens:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "erro": "Nenhum arquivo PDF selecionado para processamento."},
                    )
                    return

                data_custom = (body.get("data") or "").strip() or None
                evitar_duplicidade = bool(body.get("evitar_duplicidade", True))
                trt_regras_req = body.get("trt_regras") if isinstance(body.get("trt_regras"), list) else None
                modo = "verificar" if path == "/api/verificar" else "atualizar"

                resp = executar_lote_secad(
                    itens=itens,
                    modo=modo,
                    data_custom=data_custom,
                    evitar_duplicidade=evitar_duplicidade,
                    env_path=env_path,
                    trt_regras=trt_regras_req,
                )
                self._send_json(HTTPStatus.OK, resp)
            except SecadError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "erro": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "erro": str(exc)})
            finally:
                operacao_lock.release()

    return PainelHandler


def escolher_porta(porta_preferida: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if sock.connect_ex(("127.0.0.1", porta_preferida)) != 0:
            return porta_preferida
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> int:
    parser = argparse.ArgumentParser(description="Inicia o painel HTML local de andamentos por PDF do SECAD.")
    parser.add_argument("--porta", type=int, default=8765, help="Porta local preferida (padrão: 8765).")
    parser.add_argument(
        "--pasta",
        default=str(APP_DIR / "Documentos_PDF"),
        help="Caminho da pasta Documentos_PDF.",
    )
    parser.add_argument(
        "--env",
        default=str(APP_DIR / ".env"),
        help="Caminho opcional do arquivo .env.",
    )
    parser.add_argument("--no-browser", action="store_true", help="Não abre o navegador automaticamente.")
    args = parser.parse_args()

    env_path = Path(args.env).resolve()
    if env_path.exists():
        carregar_env(env_path)
    pasta_pdf = Path(args.pasta).resolve()
    pasta_pdf.mkdir(parents=True, exist_ok=True)

    porta = escolher_porta(args.porta)
    url = f"http://127.0.0.1:{porta}/"
    server_holder: dict[str, ThreadingHTTPServer] = {}

    def encerrar_servidor() -> None:
        srv = server_holder.get("server")
        if srv:
            srv.shutdown()

    server = ThreadingHTTPServer(
        ("127.0.0.1", porta),
        criar_handler(pasta_pdf, env_path=env_path, shutdown_callback=encerrar_servidor),
    )
    server_holder["server"] = server

    print(f"Painel SECAD v{APP_VERSION} - Documentos PDF em execução: {url}")
    print(f"Pasta monitorada: {pasta_pdf}")
    print("Feche esta janela ou pressione Ctrl+C para encerrar.")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPainel encerrado.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

