#!/usr/bin/env python3
"""
Armazenamento seguro de credenciais do SECAD por usuário do sistema operacional.
No Windows, criptografa senhas com DPAPI nativa (CryptProtectData / CryptUnprotectData)
via ctypes, sem dependências externas.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Any

from secad_automacao import DEFAULT_BASE_URL, SecadError, carregar_env


APP_CONFIG_DIR_NAME = "SECAD_Automacao"

TRT_REGRAS_PADRAO: list[dict[str, Any]] = [
    {
        "id": "faixa_1_24",
        "inicio": 1,
        "fim": 24,
        "procurador": "Dr. Gustavo",
        "em_ferias": False,
        "substituto": "",
    },
    {
        "id": "faixa_25_50",
        "inicio": 25,
        "fim": 50,
        "procurador": "Dr. Leonardo Rocha",
        "em_ferias": False,
        "substituto": "",
    },
    {
        "id": "faixa_51_82",
        "inicio": 51,
        "fim": 82,
        "procurador": "Dra. Priscila de Paula Cabral",
        "em_ferias": False,
        "substituto": "",
    },
]


def obter_caminho_trt_regras() -> Path:
    return obter_caminho_config().parent / "trt_regras.json"


def normalizar_trt_regras(regras: Any) -> list[dict[str, Any]]:
    if not isinstance(regras, list):
        return [dict(r) for r in TRT_REGRAS_PADRAO]
    saida: list[dict[str, Any]] = []
    for idx, item in enumerate(regras):
        if not isinstance(item, dict):
            continue
        try:
            inicio = int(item.get("inicio", 0))
            fim = int(item.get("fim", 0))
        except (TypeError, ValueError):
            continue
        if inicio < 0 or fim < inicio:
            continue
        procurador = str(item.get("procurador") or "").strip()
        if not procurador:
            continue
        em_ferias = bool(item.get("em_ferias", False))
        substituto = str(item.get("substituto") or "").strip()
        saida.append(
            {
                "id": str(item.get("id") or f"faixa_{idx + 1}"),
                "inicio": inicio,
                "fim": fim,
                "procurador": procurador,
                "em_ferias": em_ferias,
                "substituto": substituto,
            }
        )
    return saida if saida else [dict(r) for r in TRT_REGRAS_PADRAO]


def ler_trt_regras() -> list[dict[str, Any]]:
    caminho = obter_caminho_trt_regras()
    if not caminho.exists():
        return [dict(r) for r in TRT_REGRAS_PADRAO]
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return normalizar_trt_regras(dados)
    except Exception:
        return [dict(r) for r in TRT_REGRAS_PADRAO]


def salvar_trt_regras(regras: Any) -> list[dict[str, Any]]:
    limpas = normalizar_trt_regras(regras)
    caminho = obter_caminho_trt_regras()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(limpas, ensure_ascii=False, indent=2), encoding="utf-8")
    return limpas


def restaurar_trt_regras() -> list[dict[str, Any]]:
    caminho = obter_caminho_trt_regras()
    if caminho.exists():
        caminho.unlink()
    return [dict(r) for r in TRT_REGRAS_PADRAO]


def obter_caminho_config() -> Path:
    """Retorna o caminho do arquivo de configuração no perfil do usuário atual."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / APP_CONFIG_DIR_NAME / "config.json"


# --- Criptografia DPAPI nativa do Windows via ctypes ---

if sys.platform == "win32":

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_uint32),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = ctypes.c_int

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = ctypes.c_int

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


def _proteger_segredo(texto: str) -> str:
    if not texto:
        return ""
    raw = texto.encode("utf-8")
    if sys.platform != "win32":
        return "plain:" + base64.b64encode(raw).decode("ascii")

    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "SECAD_Automacao",
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecadError("Falha ao criptografar senha via Windows DPAPI.")
    try:
        protected = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)
    return "dpapi:" + base64.b64encode(protected).decode("ascii")


def _desproteger_segredo(valor: str) -> str:
    if not valor:
        return ""
    if valor.startswith("plain:"):
        return base64.b64decode(valor[6:].encode("ascii")).decode("utf-8")
    if valor.startswith("dpapi:"):
        if sys.platform != "win32":
            return ""
        raw = base64.b64decode(valor[6:].encode("ascii"))
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), buf)
        blob_out = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            0x1,
            ctypes.byref(blob_out),
        )
        if not ok:
            return ""
        try:
            plain = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            _kernel32.LocalFree(blob_out.pbData)
        return plain.decode("utf-8", errors="replace")
    return valor


def ler_config_salva() -> dict[str, str] | None:
    """Lê a configuração salva no perfil do usuário (se existir)."""
    caminho = obter_caminho_config()
    if not caminho.exists():
        return None
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(dados, dict):
        return None
    return {
        "base_url": str(dados.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        "username": str(dados.get("username") or "").strip(),
        "password": _desproteger_segredo(str(dados.get("password_enc") or "")),
        "delete_password": _desproteger_segredo(str(dados.get("delete_password_enc") or "")),
        "github_token": _desproteger_segredo(str(dados.get("github_token_enc") or "")),
    }


def salvar_config(
    base_url: str,
    username: str,
    password: str,
    delete_password: str = "",
    github_token: str = "",
) -> Path:
    """Salva as credenciais criptografadas no perfil do usuário atual."""
    caminho = obter_caminho_config()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "base_url": (base_url or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        "username": username.strip(),
        "password_enc": _proteger_segredo(password),
        "delete_password_enc": _proteger_segredo(delete_password),
        "github_token_enc": _proteger_segredo(github_token),
    }
    caminho.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return caminho


def limpar_config_salva() -> bool:
    """Remove o arquivo de credenciais salvas no perfil do usuário."""
    caminho = obter_caminho_config()
    if caminho.exists():
        caminho.unlink()
        return True
    return False


def resolver_credenciais(env_path: Path | None = None) -> dict[str, Any]:
    """
    Resolve as credenciais ativas na ordem:
      1. Configuração criptografada salva pelo usuário em %APPDATA%\\SECAD_Automacao\\config.json
      2. Variáveis de ambiente / arquivo .env (se existir)
    """
    salva = ler_config_salva()
    if salva and salva.get("username") and salva.get("password"):
        return {
            **salva,
            "configurado": True,
            "fonte": "perfil_criptografado",
            "caminho_config": str(obter_caminho_config()),
        }

    if env_path and env_path.exists():
        carregar_env(env_path)

    base_url = os.environ.get("SECAD_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    username = os.environ.get("SECAD_USERNAME", "").strip()
    password = os.environ.get("SECAD_PASSWORD", "").strip()
    delete_password = os.environ.get("SECAD_DELETE_PASSWORD", "").strip()
    github_token = os.environ.get("SECAD_GITHUB_TOKEN", "").strip()

    if username and password:
        return {
            "base_url": base_url,
            "username": username,
            "password": password,
            "delete_password": delete_password,
            "github_token": (salva.get("github_token") if salva else "") or github_token,
            "configurado": True,
            "fonte": "env",
            "caminho_config": str(obter_caminho_config()),
        }

    return {
        "base_url": (salva.get("base_url") if salva else base_url) or DEFAULT_BASE_URL,
        "username": (salva.get("username") if salva else username) or "",
        "password": "",
        "delete_password": "",
        "github_token": (salva.get("github_token") if salva else "") or github_token,
        "configurado": False,
        "fonte": "nenhuma",
        "caminho_config": str(obter_caminho_config()),
    }


def obter_credenciais_ativas(env_path: Path | None = None) -> tuple[str, str, str]:
    info = resolver_credenciais(env_path)
    if not info["configurado"]:
        raise SecadError(
            "Acesso ao SECAD não configurado. Clique em 'Dados de acesso' e informe seu usuário e senha."
        )
    return info["base_url"], info["username"], info["password"]

