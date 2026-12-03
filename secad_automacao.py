#!/usr/bin/env python3
"""
Automação portátil para o sistema SECAD (PGUERJ).
Usa apenas a biblioteca padrão do Python 3 (sem dependências externas).

Exemplos:
  python secad_automacao.py consultar --processo 00000000020268190001
  python secad_automacao.py consultar --arquivo Lista_processos.txt --saida-csv resultados.csv
  python secad_automacao.py andamento --processo 00000000020268190001 --descricao "Texto" --dry-run
  python secad_automacao.py excluir-andamento --processo 00000000020268190001 --id 123456
"""

from __future__ import annotations

import argparse
import csv
import html
import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


DEFAULT_BASE_URL = "http://secad.pguerj.uerj.br"
ENCODING = "iso-8859-1"


def carregar_env(caminho: Path) -> None:
    """Carrega variáveis de um arquivo .env sem sobrescrever variáveis já definidas no SO."""
    if not caminho.exists():
        return
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        chave = chave.strip()
        valor = valor.strip().strip('"').strip("'")
        os.environ.setdefault(chave, valor)


def normalizar_numero(numero: str) -> str:
    """Remove pontuação/espaços do número do processo, mantendo apenas dígitos."""
    return re.sub(r"\D+", "", numero.strip())


_NOMES_FEMININOS_EXCECOES = {
    "alice", "aline", "beatriz", "berenice", "caroline", "clarice", "cleide",
    "cristiane", "danielle", "deborah", "denise", "diane", "eliane", "ester",
    "esther", "eunice", "fabiane", "gabrielle", "gisele", "gleice", "hannah",
    "helene", "ingrid", "iraci", "irene", "iris", "isabel", "ivone", "janaine",
    "janice", "josiane", "joyce", "juliane", "karine", "kelly", "lais", "laís",
    "lidiane", "lilian", "luciane", "luciene", "mariane", "marilene", "marlene",
    "michele", "mirelle", "monique", "nadine", "neide", "noemi", "rachel",
    "raquel", "regiane", "rosane", "rosilene", "rute", "ruth", "sarah",
    "selene", "simone", "solange", "sueli", "suely", "tatiane", "thais",
    "thaís", "valdirene", "viviane",
}

_NOMES_MASCULINOS_TERMINADOS_EM_A = {
    "djalma", "joshua", "luca", "mustafa", "ubirajara", "yuri",
}


def formatar_tratamento_procurador(nome_ou_titulo: str) -> tuple[str, str]:
    """
    Normaliza o nome de um procurador e retorna (artigo_com_crase_ou_ao, titulo_e_nome).
    Ex.:
      'Dr Gustavo' -> ('ao', 'Dr. Gustavo')
      'Drª Priscila de Paula Cabral' -> ('à', 'Dra. Priscila de Paula Cabral')
      'Priscila de Paula Cabral' -> ('à', 'Dra. Priscila de Paula Cabral')
    """
    nome = re.sub(r"\s+", " ", nome_ou_titulo or "").strip()
    if not nome:
        return ("", "")

    m_titulo = re.match(r"^(Dr(?:a|ª|º)?)\.?\s+(.+)$", nome, flags=re.IGNORECASE)
    if m_titulo:
        titulo_raw = m_titulo.group(1).lower()
        eh_dra = titulo_raw in ("dra", "drª")
        nome_limpo = m_titulo.group(2).strip().rstrip(".")
    else:
        primeiro_nome = nome.split()[0].lower()
        eh_dra = (
            primeiro_nome in _NOMES_FEMININOS_EXCECOES
            or (primeiro_nome.endswith("a") and primeiro_nome not in _NOMES_MASCULINOS_TERMINADOS_EM_A)
        )
        nome_limpo = nome.rstrip(".")

    if eh_dra:
        return ("à", f"Dra. {nome_limpo}")
    return ("ao", f"Dr. {nome_limpo}")


def montar_despacho_procurador(
    procurador: str,
    ferias_titular: str = "",
    tipo_expediente: str = "Publicação",
) -> str:
    """
    Monta o despacho padrão ('Publicação' ou 'Intimação'), incluindo aviso de férias quando informado.
    Ex.:
      'Publicação encaminhada por e-mail ao Dr. Leonardo Rocha.'
      'Intimação encaminhada por e-mail à Dra. Marcela.'
      'Intimação encaminhada por e-mail ao Dr. Leonardo Rocha. (Férias Dr. Gustavo)'
    """
    tipo_norm = (tipo_expediente or "Publicação").strip()
    if tipo_norm.lower() in ("intimacao", "intimação"):
        prefixo = "Intimação"
    else:
        prefixo = "Publicação"

    artigo, titulo_nome = formatar_tratamento_procurador(procurador)
    if not titulo_nome:
        base = f"{prefixo} encaminhada por e-mail."
    else:
        base = f"{prefixo} encaminhada por e-mail {artigo} {titulo_nome}."

    if ferias_titular and ferias_titular.strip():
        _, titular_fmt = formatar_tratamento_procurador(ferias_titular)
        if titular_fmt:
            return f"{base} (Férias {titular_fmt})"
    return base


def montar_despacho_responsavel(responsavel: str, tipo_expediente: str = "Publicação") -> str:
    """Monta o texto do despacho usando o nome encontrado em 'Responsável:' no SECAD."""
    return montar_despacho_procurador(responsavel, tipo_expediente=tipo_expediente)


def extrair_dados_nome_pdf(nome_arquivo: str) -> dict[str, Any]:
    """
    Extrai número do processo e destinatário (Dr./Dra. ou setor) a partir do nome do PDF.

    Exemplos suportados:
      - 0000001-00.2026.8.19.0001.pdf
      - 00000010020268190001.pdf
      - 0000001-00.2026.8.19.0001 - PG-03.pdf
      - Dr. Leonardo - 20260010000001 - PARTE EXEMPLO.pdf
      - Dra. Priscila Silva - 0000000-00.2026.8.19.0001 - Autor.pdf
    """
    base = Path(nome_arquivo).stem.strip()

    numero_original = ""
    numero_limpo = ""

    # 1. Formato CNJ com pontuação (20 dígitos)
    m_cnj = re.search(r"\b\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b", base)
    if m_cnj:
        numero_original = m_cnj.group(0)
        numero_limpo = normalizar_numero(numero_original)
    else:
        # 2. Formato antigo com pontuação (ex.: 2002.001.009804-8) ou bloco numérico pontuado (>= 10 dígitos)
        for m_pont in re.finditer(r"\b\d[\d.\-/]{9,}\d\b", base):
            digitos = normalizar_numero(m_pont.group(0))
            if len(digitos) >= 10:
                numero_original = m_pont.group(0)
                numero_limpo = digitos
                break

    if not numero_limpo:
        # 3. Sequência contínua de dígitos (prioriza 20 dígitos, depois 14+, depois >= 8)
        candidatos = re.findall(r"\b\d{8,25}\b", base)
        if candidatos:
            candidatos.sort(key=lambda s: (len(s) == 20, len(s) >= 14, len(s)), reverse=True)
            numero_original = candidatos[0]
            numero_limpo = candidatos[0]

    # Extração do Procurador (Dr./Dra.) no nome do arquivo
    destinatario = ""
    tipo_destinatario = ""
    tem_procurador_no_nome = False

    m_dr = re.search(
        r"(?<!\w)(Dr(?:a|ª|º)?\.?)\s+([A-Za-zÀ-ÖØ-öø-ÿ]+(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ]+\.?){0,3})",
        base,
        flags=re.IGNORECASE,
    )
    if m_dr:
        titulo_raw = m_dr.group(1).rstrip(".").lower()
        titulo = "Dra." if titulo_raw in ("dra", "drª") else "Dr."
        nome = re.sub(r"\s+", " ", m_dr.group(2)).strip(" -_")
        destinatario = f"{titulo} {nome}".strip()
        tipo_destinatario = "dra" if titulo == "Dra." else "dr"
        tem_procurador_no_nome = True
    else:
        m_pg = re.search(r"\b(PG(?:-[A-Za-z0-9]+)+)\b", base, flags=re.IGNORECASE)
        if m_pg:
            destinatario = m_pg.group(1).upper()
            tipo_destinatario = "setor"

    tipo_expediente = "Intimação" if re.search(r"intima[cç][aã]o", base, flags=re.IGNORECASE) else "Publicação"

    if tipo_destinatario == "dra":
        despacho = f"{tipo_expediente} encaminhada por e-mail à {destinatario.rstrip('.')}."
    elif tipo_destinatario == "dr":
        despacho = f"{tipo_expediente} encaminhada por e-mail ao {destinatario.rstrip('.')}."
    else:
        despacho = f"{tipo_expediente} encaminhada por e-mail."

    # Identificação TRT (Justiça do Trabalho = dígito J=5 no padrão CNJ 20 dígitos ou menção "TRT" no nome)
    eh_trt = bool(re.search(r"\bTRT\b", base, flags=re.IGNORECASE))
    trt_final: int | None = None
    trt_final_str = ""
    trt_segmento = ""

    if len(numero_limpo) == 20 and numero_limpo[13] == "5":
        eh_trt = True
        trt_final_str = numero_limpo[-4:]
        trt_final = int(trt_final_str)
        trt_segmento = f"{numero_limpo[13]}.{numero_limpo[14:16]}.{trt_final_str}"
    elif eh_trt and len(numero_limpo) >= 4:
        m_trt_seg = re.search(r"\b5\.(\d{2})\.(\d{4})\b", base)
        if m_trt_seg:
            trt_final_str = m_trt_seg.group(2)
            trt_final = int(trt_final_str)
            trt_segmento = f"5.{m_trt_seg.group(1)}.{trt_final_str}"

    return {
        "arquivo": Path(nome_arquivo).name,
        "numero_original": numero_original,
        "numero": numero_limpo,
        "destinatario": destinatario,
        "tipo_destinatario": tipo_destinatario,
        "tem_procurador_no_nome": tem_procurador_no_nome,
        "tipo_expediente": tipo_expediente,
        "despacho_sugerido": despacho,
        "eh_trt": eh_trt,
        "trt_final": trt_final,
        "trt_final_str": trt_final_str,
        "trt_segmento": trt_segmento,
    }


def limpar_html(fragmento: str) -> str:
    """Remove tags HTML, decodifica entidades e normaliza espaços."""
    sem_tags = re.sub(r"<[^>]+>", " ", fragmento)
    texto = html.unescape(sem_tags).replace("\xa0", " ")
    return re.sub(r"\s+", " ", texto).strip()


def ler_lista_processos(caminho: Path) -> list[str]:
    """Lê números de processo de um arquivo texto (um por linha, ignorando vazios e comentários)."""
    processos: list[str] = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        item = linha.strip()
        if not item or item.startswith("#"):
            continue
        processos.append(item)
    return processos


class SecadError(RuntimeError):
    """Erro operacional ao interagir com o SECAD."""


class SecadClient:
    """Cliente HTTP com sessão (cookies) para o SECAD."""

    def __init__(self, base_url: str, usuario: str, senha: str, timeout: int = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.usuario = usuario
        self.senha = senha
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self._autenticado = False

    def __enter__(self) -> "SecadClient":
        self.login()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._autenticado:
            try:
                self.logout()
            except Exception:
                pass

    def _request(self, path: str, data: dict[str, str] | None = None) -> str:
        url = f"{self.base_url}{path}"
        headers = {"User-Agent": "SECAD-Automacao/1.0"}
        encoded_data: bytes | None = None
        if data is not None:
            encoded_data = urllib.parse.urlencode(data, encoding=ENCODING).encode("ascii")
            headers["Content-Type"] = f"application/x-www-form-urlencoded; charset={ENCODING}"
        req = urllib.request.Request(url, data=encoded_data, headers=headers)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detalhe = ""
            try:
                err_body = exc.read().decode(ENCODING, errors="replace")
                detalhe = limpar_html(err_body)
                if len(detalhe) > 320:
                    detalhe = detalhe[:320] + "..."
            except Exception:
                detalhe = ""
            msg = f"Erro HTTP {exc.code} em {url}: {exc.reason}"
            if detalhe:
                msg += f" | Detalhe SECAD: {detalhe}"
            raise SecadError(msg) from exc
        except urllib.error.URLError as exc:
            raise SecadError(f"Falha de conexão com {url}: {exc}") from exc
        return raw.decode(ENCODING, errors="replace")

    def login(self) -> None:
        resp_html = self._request(
            "/AcessoRestrito/BDValidaAcesso.asp",
            {"varusuario": self.usuario, "varsenha": self.senha},
        )
        # Valida acesso ao menu judicial para garantir que a sessão está autenticada.
        menu_html = self._request("/Processos/BDProcessoMenu.asp")
        if "BDProcessoCon.asp" not in menu_html:
            raise SecadError(
                "Não foi possível autenticar no SECAD. Verifique SECAD_USERNAME e SECAD_PASSWORD no .env."
            )
        self._autenticado = True
        _ = resp_html

    def logout(self) -> None:
        self._request("/BDLogout.asp")
        self._autenticado = False

    def buscar_processo(self, numero: str, filtro: str = "Todos") -> list[dict[str, str]]:
        termo = normalizar_numero(numero)
        if len(termo) < 3:
            raise SecadError(f"Número de processo inválido (menos de 3 dígitos): {numero!r}")

        page = self._request(
            "/Processos/BDProcessoConRespNumeroProc.asp",
            {
                "txtNumero": termo,
                "btnConsultar": "Ok",
                "txtProcTipoTudo": filtro,
                "txtProcTipoCampo": "Numero",
            },
        )
        if "Nenhum item a ser mostrado!" in page:
            return []

        resultados: list[dict[str, str]] = []
        blocos = re.findall(r"<tr\s+bgcolor=\"#(?:e5e5e5|c9c9c9)\"[^>]*>(.*?)</TR>", page, flags=re.I | re.S)
        for bloco in blocos:
            celulas = re.findall(r"<TD[^>]*Class=\"LetraPequena\"[^>]*>(.*?)</TD>", bloco, flags=re.I | re.S)
            codigo_match = re.search(
                r'Name="txtCODIGO_INSTANCIA_DG"\s+value="([^"]+)"', bloco, flags=re.I
            )
            if len(celulas) >= 6 and codigo_match:
                resultados.append(
                    {
                        "autor": limpar_html(celulas[0]),
                        "numero": limpar_html(celulas[1]),
                        "juizo": limpar_html(celulas[2]),
                        "setor": limpar_html(celulas[3]),
                        "responsavel": limpar_html(celulas[4]),
                        "findo": limpar_html(celulas[5]),
                        "codigo_instancia": html.unescape(codigo_match.group(1)).strip(),
                    }
                )
        return resultados

    def obter_ficha(self, codigo_instancia: str) -> dict[str, Any]:
        try:
            page = self._request(
                "/Processos/BDProcessoFicha.asp",
                {"txtCODIGO_INSTANCIA_DG": codigo_instancia, "Ficha": "x"},
            )
        except SecadError:
            # Alguns processos legados retornam HTTP 500 em BDProcessoFicha.asp;
            # nesse caso, usa a tela de Andamento como fallback confiável.
            _, andamentos_alt = self.listar_andamentos(codigo_instancia)
            andamentos_ordem_cron = list(reversed(andamentos_alt))
            return {
                "dados": {"Código": codigo_instancia},
                "andamentos": [
                    {
                        "data": a["data"],
                        "descricao": a["descricao"],
                        "responsavel": a["responsavel"],
                        "relevante": "",
                    }
                    for a in andamentos_ordem_cron
                ],
                "fallback_ficha": True,
            }

        dados: dict[str, str] = {}
        for chave_html, valor_html in re.findall(
            r'<TR>\s*<TD\s+width="200px">(.*?)</TD>\s*<TD\s+width="400px">(.*?)</TD>\s*</TR>',
            page,
            flags=re.I | re.S,
        ):
            chave = limpar_html(chave_html).rstrip(":").strip()
            valor = limpar_html(valor_html)
            if chave:
                dados[chave] = valor

        andamentos: list[dict[str, str]] = []
        secao_andamento = re.search(r"- ANDAMENTO -.*?<TABLE[^>]*>(.*?)</TABLE>", page, flags=re.I | re.S)
        if secao_andamento:
            linhas = re.findall(r"<TR[^>]*>(.*?)</TR>", secao_andamento.group(1), flags=re.I | re.S)
            for linha in linhas[1:]:  # pula cabeçalho
                cols = re.findall(r"<TD[^>]*>(.*?)</TD>", linha, flags=re.I | re.S)
                if len(cols) >= 4:
                    andamentos.append(
                        {
                            "data": limpar_html(cols[0]),
                            "descricao": limpar_html(cols[1]),
                            "responsavel": limpar_html(cols[2]),
                            "relevante": limpar_html(cols[3]),
                        }
                    )

        return {"dados": dados, "andamentos": andamentos}

    def abrir_alteracao(self, codigo_instancia: str) -> None:
        page = self._request(
            "/Processos/BDProcessoAlt.asp",
            {"txtCODIGO_INSTANCIA_DG": codigo_instancia, "Alterar": "x"},
        )
        if "BDProcessoAltAndamento.asp" not in page:
            raise SecadError(f"Falha ao abrir tela de alteração para o código {codigo_instancia}.")

    @staticmethod
    def _extrair_opcoes_select(page: str, select_name: str) -> list[dict[str, str]]:
        m_sel = re.search(
            rf'<SELECT[^>]*name=["\']?{re.escape(select_name)}["\']?[^>]*>(.*?)</SELECT>',
            page,
            flags=re.I | re.S,
        )
        if not m_sel:
            return []
        opcoes: list[dict[str, str]] = []
        for val_raw, label_raw in re.findall(
            r"<OPTION\s+Value=([^>]+)>\s*([^\r\n<]+)",
            m_sel.group(1),
            flags=re.I,
        ):
            val = html.unescape(val_raw.strip().strip('"').strip("'")).strip()
            label = limpar_html(label_raw)
            if not val or val == "0":
                continue
            opcoes.append({"value": val, "label": label})
        return opcoes

    def obter_opcoes_inclusao(self) -> dict[str, list[dict[str, str]]]:
        """
        Obtém do SECAD as listas dinâmicas usadas na inclusão e nos Dados Gerais:
        Número Juízo, Juízo, Comarca (BDProcessoInc.asp) e Setor, Procurador Responsável (BDProcessoConS2.asp).
        """
        page_inc = self._request("/Processos/BDProcessoInc.asp")
        page_setor = self._request(
            "/Processos/BDProcessoConS2.asp",
            {"txtProcTipoTudo": "Todos", "txtProcTipoCampo": "Setor", "btnConsultar": "Ok"},
        )
        page_resp = self._request(
            "/Processos/BDProcessoConS2.asp",
            {"txtProcTipoTudo": "Todos", "txtProcTipoCampo": "Responsavel", "btnConsultar": "Ok"},
        )
        return {
            "num_juizos": self._extrair_opcoes_select(page_inc, "txtProcNumJuizo"),
            "juizos": self._extrair_opcoes_select(page_inc, "txtProcJuizo"),
            "comarcas": self._extrair_opcoes_select(page_inc, "txtProcComarca"),
            "setores": self._extrair_opcoes_select(page_setor, "txtArgumentoSelec"),
            "responsaveis": self._extrair_opcoes_select(page_resp, "txtArgumentoSelec"),
        }

    def salvar_dados_gerais(
        self,
        codigo_instancia: str,
        autor: str,
        reu: str,
        setor: str,
        responsavel: str,
        data_entrada: str,
    ) -> dict[str, str]:
        """Preenche e salva a página de Dados Gerais (BDProcessoAltDadosGeraisGrv.asp)."""
        autor_limpo = (autor or "").strip()
        reu_limpo = (reu or "").strip()
        setor_limpo = (setor or "").strip()
        resp_limpo = (responsavel or "").strip()
        data_limpa = (data_entrada or "").strip()

        if not autor_limpo:
            raise SecadError("O campo Autor não pode ficar em branco.")
        if not setor_limpo or setor_limpo == "0":
            raise SecadError("O campo Setor não pode ficar em branco.")
        if not resp_limpo or resp_limpo == "0":
            raise SecadError("O campo Procurador Responsável não pode ficar em branco.")

        self.abrir_alteracao(codigo_instancia)
        resp_html = self._request(
            "/Processos/BDProcessoAltDadosGeraisGrv.asp",
            {
                "Redireciona": "Salvar",
                "txtProcDataEntrada": data_limpa,
                "txtProcAutorPrincipal": autor_limpo,
                "txtProcOutrosAutores": "0",
                "txtProcCPF_Autor": "",
                "txtProcReu": reu_limpo,
                "txtProcOutrosReus": "0",
                "txtProcCPF_Reu": "",
                "txtProcTipoAcao": "0",
                "txtProcTombo": "",
                "txtProcTipoSetor": setor_limpo,
                "txtProcAdvogadoAtual": "0",
                "txtProcResponsavel": resp_limpo,
                "txtProcMoedaValorCausa": "",
                "txtProcValorCausa": "0",
                "txtEnderecoCOGER": "",
                "txtProcNumeroAntigo": "",
            },
        )

        m_alert = re.search(r"alert\(\s*['\"]([^'\"]+)['\"]\s*\)", resp_html, flags=re.I)
        if m_alert and "direitos reservados" not in m_alert.group(1).lower():
            raise SecadError(f"SECAD retornou alerta nos Dados Gerais: {limpar_html(m_alert.group(1))}")

        if "RegSalvoOk.png" not in resp_html and "BDProcessoAltDadosGerais.asp" not in resp_html:
            raise SecadError("O SECAD não confirmou a gravação dos Dados Gerais.")

        return {
            "autor": autor_limpo,
            "reu": reu_limpo,
            "setor": setor_limpo,
            "responsavel": resp_limpo,
            "data_entrada": data_limpa,
        }

    def incluir_processo(
        self, numero: str, num_juizo: str, juizo: str, comarca: str
    ) -> dict[str, str]:
        """Inclui um novo processo judicial via BDProcessoInicialIncGrv.asp."""
        numero_limpo = normalizar_numero(numero)
        num_juizo_limpo = (num_juizo or "").strip()
        juizo_limpo = (juizo or "").strip()
        comarca_limpa = (comarca or "").strip()

        if not numero_limpo:
            raise SecadError("O número do processo não pode ser nulo.")
        if not num_juizo_limpo or num_juizo_limpo == "0":
            raise SecadError("Selecione o Número do Juízo.")
        if not juizo_limpo or juizo_limpo == "0":
            raise SecadError("Selecione o Juízo.")
        if not comarca_limpa or comarca_limpa == "0":
            raise SecadError("Selecione a Comarca.")

        codigo_esperado = f"{numero_limpo}{num_juizo_limpo}{juizo_limpo}{comarca_limpa}"

        # Se exatamente este código já existir no SECAD, evita duplicidade/HTTP 500 no INSERT
        existentes = self.buscar_processo(numero_limpo, filtro="Todos")
        ja_cadastrado = next(
            (p for p in existentes if p["codigo_instancia"].lower() == codigo_esperado.lower()),
            None,
        )
        if ja_cadastrado:
            return ja_cadastrado

        # Abre a tela de inclusão na mesma sessão antes do POST (fiel ao fluxo do navegador)
        self._request("/Processos/BDProcessoInc.asp")

        erro_inclusao: SecadError | None = None
        resp_html = ""
        try:
            resp_html = self._request(
                "/Processos/BDProcessoInicialIncGrv.asp",
                {
                    "txtProcNumero": numero_limpo,
                    "txtProcNumJuizo": num_juizo_limpo,
                    "txtProcJuizo": juizo_limpo,
                    "txtProcComarca": comarca_limpa,
                    "Redireciona": "Incluir",
                },
            )
        except SecadError as exc:
            erro_inclusao = exc

        if resp_html:
            # Verifica se o SECAD exibiu algum alerta de erro ou duplicidade
            m_alert = re.search(r"alert\(\s*['\"]([^'\"]+)['\"]\s*\)", resp_html, flags=re.I)
            if m_alert and "direitos reservados" not in m_alert.group(1).lower():
                raise SecadError(f"SECAD retornou alerta na inclusão: {limpar_html(m_alert.group(1))}")

        # Confirma a existência do processo recém-incluído na busca do SECAD
        # (mesmo se o servidor tiver dado HTTP 500 no redirecionamento após gravar)
        encontrados = self.buscar_processo(numero_limpo, filtro="Todos")
        correspondente = next(
            (p for p in encontrados if p["codigo_instancia"].lower() == codigo_esperado.lower()),
            encontrados[0] if encontrados else None,
        )
        if correspondente:
            return correspondente

        if erro_inclusao is not None:
            raise erro_inclusao

        raise SecadError(
            "A inclusão foi enviada, mas o processo não apareceu na consulta do SECAD. "
            "Verifique os dados informados."
        )

    def listar_andamentos(self, codigo_instancia: str) -> tuple[str, list[dict[str, str]]]:
        self.abrir_alteracao(codigo_instancia)
        page = self._request("/Processos/BDProcessoAltAndamento.asp")

        data_match = re.search(r'name="txtProcAndamentoData"\s+value="([^"]+)"', page, flags=re.I)
        data_padrao = data_match.group(1).strip() if data_match else ""

        itens: list[dict[str, str]] = []
        padrao_linha = re.compile(
            r'<tr\s+bgcolor="#(?:c9c9c9|e5e5e5)"[^>]*>'
            r'\s*<TD[^>]*>(.*?)</TD>'
            r'\s*<TD[^>]*>(.*?)</TD>'
            r'\s*<TD[^>]*>(.*?)</TD>'
            r'.*?Name="txtProcAndamentoAuto"\s+value="(\d+)"',
            flags=re.I | re.S,
        )
        for m in padrao_linha.finditer(page):
            itens.append(
                {
                    "id": m.group(4),
                    "data": limpar_html(m.group(1)),
                    "descricao": limpar_html(m.group(2)),
                    "responsavel": limpar_html(m.group(3)),
                }
            )
        return data_padrao, itens

    def registrar_andamento(
        self, codigo_instancia: str, descricao: str, data: str | None = None
    ) -> dict[str, str]:
        data_padrao, antes = self.listar_andamentos(codigo_instancia)
        data_final = (data or data_padrao).strip()
        if not data_final:
            raise SecadError("Não foi possível determinar a data do andamento; informe --data DD/MM/AAAA.")
        if not descricao.strip():
            raise SecadError("A descrição do andamento não pode ficar em branco.")

        grv_page = self._request(
            "/Processos/BDProcessoAltAndamentoGrv.asp",
            {
                "Redireciona": "Salvar",
                "txtProcAndamentoData": data_final,
                "txtProcAndamentoDescricao": descricao,
            },
        )
        if "RegSalvoOk.png" not in grv_page:
            raise SecadError("O SECAD não confirmou a gravação do andamento (RegSalvoOk.png ausente).")

        ids_antes = {item["id"] for item in antes}
        _, depois = self.listar_andamentos(codigo_instancia)
        novos = [item for item in depois if item["id"] not in ids_antes]
        if novos:
            return novos[0]
        return {"id": "", "data": data_final, "descricao": descricao, "responsavel": self.usuario}

    def excluir_andamento(
        self, codigo_instancia: str, andamento_id: str, senha_exclusao: str
    ) -> bool:
        if not senha_exclusao:
            raise SecadError(
                "Senha de exclusão não informada. Configure SECAD_DELETE_PASSWORD no .env ou use --senha-exclusao."
            )
        self.abrir_alteracao(codigo_instancia)
        conf_page = self._request(
            "/Processos/BDProcessoAltAndamentoExcConf.asp",
            {
                "txtProcAndamentoAuto": str(andamento_id),
                "txtPermissaoExclusao": senha_exclusao,
                "btnExcluir": "Excluir",
            },
        )
        if "RegExcNaoOk.png" in conf_page:
            raise SecadError("Exclusão recusada pelo SECAD: senha de exclusão incorreta (RegExcNaoOk.png).")

        _, depois = self.listar_andamentos(codigo_instancia)
        ainda_existe = any(item["id"] == str(andamento_id) for item in depois)
        if ainda_existe:
            raise SecadError(f"Andamento {andamento_id} ainda aparece na lista após tentativa de exclusão.")
        return True


def obter_credenciais() -> tuple[str, str, str]:
    base_url = os.environ.get("SECAD_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    usuario = os.environ.get("SECAD_USERNAME", "").strip()
    senha = os.environ.get("SECAD_PASSWORD", "").strip()
    if not usuario or not senha:
        raise SecadError(
            "Credenciais ausentes. Configure SECAD_USERNAME e SECAD_PASSWORD no arquivo .env."
        )
    return base_url, usuario, senha


def coletar_numeros(args: argparse.Namespace) -> list[str]:
    numeros: list[str] = []
    if getattr(args, "processo", None):
        numeros.append(args.processo)
    if getattr(args, "arquivo", None):
        numeros.extend(ler_lista_processos(Path(args.arquivo)))
    if not numeros:
        raise SecadError("Informe --processo ou --arquivo.")
    return numeros


def cmd_consultar(args: argparse.Namespace) -> int:
    base_url, usuario, senha = obter_credenciais()
    numeros = coletar_numeros(args)
    saida: list[dict[str, Any]] = []

    with SecadClient(base_url, usuario, senha) as client:
        for num in numeros:
            correspondencias = client.buscar_processo(num, filtro=args.filtro)
            if not correspondencias:
                print(f"[NÃO ENCONTRADO] {num}")
                saida.append({"processo_consultado": num, "encontrado": False, "registros": []})
                continue

            registros_completos: list[dict[str, Any]] = []
            for item in correspondencias:
                ficha = client.obter_ficha(item["codigo_instancia"])
                registro = {**item, "ficha": ficha["dados"], "andamentos": ficha["andamentos"]}
                registros_completos.append(registro)

                dados = ficha["dados"]
                ultimo = ficha["andamentos"][-1] if ficha["andamentos"] else None
                print(f"\n=== {dados.get('Número do Processo', item['numero'])} ({item['codigo_instancia']}) ===")
                print(f"  Juízo       : {dados.get('Juízo', item['juizo'])}")
                print(f"  Autor       : {dados.get('Autor Principal', item['autor'])}")
                print(f"  Réu         : {dados.get('Réu', '')}")
                print(f"  Tipo de Ação: {dados.get('Tipo de Ação', '')}")
                print(f"  Setor       : {dados.get('Setor', item['setor'])}")
                print(f"  Responsável : {dados.get('Responsável', item['responsavel'])}")
                print(f"  Entrada     : {dados.get('Data de Entrada', '')} | Findo: {dados.get('Findo', item['findo'])}")
                print(f"  Andamentos  : {len(ficha['andamentos'])}")
                if ultimo:
                    print(f"  Último      : [{ultimo['data']}] {ultimo['descricao']} ({ultimo['responsavel']})")

            saida.append({"processo_consultado": num, "encontrado": True, "registros": registros_completos})

    if args.saida_json:
        Path(args.saida_json).write_text(json.dumps(saida, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON salvo em: {args.saida_json}")

    if args.saida_csv:
        with Path(args.saida_csv).open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "processo_consultado",
                    "encontrado",
                    "codigo_instancia",
                    "numero",
                    "juizo",
                    "autor",
                    "reu",
                    "tipo_acao",
                    "data_entrada",
                    "findo",
                    "setor",
                    "responsavel",
                    "valor_causa",
                    "atualizacao",
                    "qtd_andamentos",
                    "ultimo_andamento_data",
                    "ultimo_andamento_descricao",
                ],
                delimiter=";",
            )
            writer.writeheader()
            for entry in saida:
                if not entry["registros"]:
                    writer.writerow({"processo_consultado": entry["processo_consultado"], "encontrado": "Não"})
                    continue
                for reg in entry["registros"]:
                    d = reg["ficha"]
                    ultimo = reg["andamentos"][-1] if reg["andamentos"] else {}
                    writer.writerow(
                        {
                            "processo_consultado": entry["processo_consultado"],
                            "encontrado": "Sim",
                            "codigo_instancia": reg["codigo_instancia"],
                            "numero": d.get("Número do Processo", reg["numero"]),
                            "juizo": d.get("Juízo", reg["juizo"]),
                            "autor": d.get("Autor Principal", reg["autor"]),
                            "reu": d.get("Réu", ""),
                            "tipo_acao": d.get("Tipo de Ação", ""),
                            "data_entrada": d.get("Data de Entrada", ""),
                            "findo": d.get("Findo", reg["findo"]),
                            "setor": d.get("Setor", reg["setor"]),
                            "responsavel": d.get("Responsável", reg["responsavel"]),
                            "valor_causa": d.get("Valor da Causa", ""),
                            "atualizacao": d.get("Atualização", ""),
                            "qtd_andamentos": len(reg["andamentos"]),
                            "ultimo_andamento_data": ultimo.get("data", ""),
                            "ultimo_andamento_descricao": ultimo.get("descricao", ""),
                        }
                    )
        print(f"CSV salvo em: {args.saida_csv}")

    return 0


def cmd_andamento(args: argparse.Namespace) -> int:
    base_url, usuario, senha = obter_credenciais()

    with SecadClient(base_url, usuario, senha) as client:
        alvos: list[tuple[str, str]] = []
        if args.codigo:
            alvos.append((args.codigo, args.codigo))
        else:
            for num in coletar_numeros(args):
                encontrados = client.buscar_processo(num, filtro="Todos")
                if not encontrados:
                    print(f"[PULADO - NÃO ENCONTRADO] {num}")
                    continue
                if len(encontrados) > 1 and not args.todos_juizos:
                    codigos = ", ".join(x["codigo_instancia"] for x in encontrados)
                    print(
                        f"[PULADO - MÚLTIPLOS JUÍZOS] {num} ({codigos}). "
                        "Use --codigo ou --todos-juizos para confirmar."
                    )
                    continue
                for item in encontrados:
                    alvos.append((item["numero"], item["codigo_instancia"]))

        for numero, codigo in alvos:
            if args.dry_run:
                print(
                    f"[DRY-RUN] Registraria andamento em {numero} ({codigo}) | "
                    f"data={args.data or 'data do servidor'} | descricao={args.descricao!r}"
                )
                continue
            salvo = client.registrar_andamento(codigo, args.descricao, data=args.data)
            print(
                f"[SALVO] {numero} ({codigo}) | id={salvo['id']} | "
                f"data={salvo['data']} | descricao={salvo['descricao']!r}"
            )
    return 0


def cmd_excluir_andamento(args: argparse.Namespace) -> int:
    base_url, usuario, senha = obter_credenciais()
    senha_exclusao = (args.senha_exclusao or os.environ.get("SECAD_DELETE_PASSWORD", "")).strip()

    with SecadClient(base_url, usuario, senha) as client:
        codigo = args.codigo
        if not codigo:
            if not args.processo:
                raise SecadError("Informe --processo ou --codigo.")
            encontrados = client.buscar_processo(args.processo, filtro="Todos")
            if not encontrados:
                raise SecadError(f"Processo não encontrado: {args.processo}")
            if len(encontrados) > 1:
                codigos = ", ".join(x["codigo_instancia"] for x in encontrados)
                raise SecadError(f"Múltiplos juízos encontrados ({codigos}); informe --codigo.")
            codigo = encontrados[0]["codigo_instancia"]

        client.excluir_andamento(codigo, args.id, senha_exclusao)
        print(f"[EXCLUÍDO] Andamento ID {args.id} removido de {codigo}.")
    return 0


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automação CLI do SECAD (PGUERJ).")
    parser.add_argument(
        "--env",
        default=str(Path(__file__).resolve().parent / ".env"),
        help="Caminho para o arquivo .env (padrão: .env na pasta do script).",
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p_con = sub.add_parser("consultar", help="Consulta ficha e andamentos de um ou mais processos.")
    p_con.add_argument("--processo", help="Número do processo judicial.")
    p_con.add_argument("--arquivo", help="Arquivo .txt com um número de processo por linha.")
    p_con.add_argument("--filtro", choices=["Todos", "Ativos", "Findos"], default="Todos")
    p_con.add_argument("--saida-json", help="Salva resultado completo em JSON.")
    p_con.add_argument("--saida-csv", help="Salva resumo tabular em CSV (separado por ponto e vírgula).")
    p_con.set_defaults(func=cmd_consultar)

    p_and = sub.add_parser("andamento", help="Registra um novo andamento em um ou mais processos.")
    p_and.add_argument("--processo", help="Número do processo judicial.")
    p_and.add_argument("--codigo", help="Código interno exato (txtCODIGO_INSTANCIA_DG).")
    p_and.add_argument("--arquivo", help="Arquivo .txt com um número de processo por linha.")
    p_and.add_argument("--descricao", required=True, help="Texto do andamento a registrar.")
    p_and.add_argument("--data", help="Data no formato DD/MM/AAAA (padrão: data do servidor).")
    p_and.add_argument("--todos-juizos", action="store_true", help="Aplica a todos os juízos se houver duplicidade.")
    p_and.add_argument("--dry-run", action="store_true", help="Simula sem gravar no SECAD.")
    p_and.set_defaults(func=cmd_andamento)

    p_exc = sub.add_parser("excluir-andamento", help="Exclui um andamento pelo ID interno.")
    p_exc.add_argument("--processo", help="Número do processo judicial.")
    p_exc.add_argument("--codigo", help="Código interno exato (txtCODIGO_INSTANCIA_DG).")
    p_exc.add_argument("--id", required=True, help="ID do andamento (txtProcAndamentoAuto).")
    p_exc.add_argument("--senha-exclusao", help="Senha de exclusão (padrão: SECAD_DELETE_PASSWORD no .env).")
    p_exc.set_defaults(func=cmd_excluir_andamento)

    return parser


def main() -> int:
    parser = criar_parser()
    args = parser.parse_args()
    carregar_env(Path(args.env))
    try:
        return args.func(args)
    except SecadError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

