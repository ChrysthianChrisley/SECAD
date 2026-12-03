# Mapa Técnico de Automação — SECAD (PGUERJ)

Este documento descreve o fluxo HTTP real do sistema **SECAD** (`http://secad.pguerj.uerj.br`) utilizado pela automação em `secad_automacao.py`. Serve como referência definitiva para replicação, manutenção e uso por agentes de IA sem necessidade de inspecionar HTMLs salvos manualmente.

---

## Características gerais do sistema

- **Tecnologia:** Classic ASP (`.asp`) server-rendered.
- **URL base:** `http://secad.pguerj.uerj.br` (definida em `SECAD_BASE_URL`).
- **Autenticação e estado:** Cookie de sessão HTTP (`ASPSESSIONID...`), mantido entre requisições na mesma sessão.
- **Codificação:** `ISO-8859-1` (`latin-1`). Enviar formulários em `ISO-8859-1` garante preservação correta de acentos em português no banco de dados.
- **Acesso de rede:** Intranet UERJ/PGUERJ (ou VPN autorizada).

---

## Fluxo de endpoints e formulários

### 1. Login
- **Endpoint:** `POST /AcessoRestrito/BDValidaAcesso.asp`
- **Campos (`application/x-www-form-urlencoded`):**
  - `varusuario`: usuário do SECAD (`SECAD_USERNAME`)
  - `varsenha`: senha do SECAD (`SECAD_PASSWORD`)
- **Resultado:** Inicializa a sessão autenticada e redireciona para a Área de trabalho (`/acessorestrito/BDMenuPrinc.asp`).

### 2. Módulo Judicial — Consulta por Número de Processo
- **Menu:** `GET /Processos/BDProcessoMenu.asp`
- **Tela inicial de consulta:** `GET /Processos/BDProcessoCon.asp`
- **Etapa 2 (critério):** `POST /Processos/BDProcessoConS2.asp`
  - `txtProcTipoTudo`: `Todos` | `Ativos` | `Findos`
  - `txtProcTipoCampo`: `Numero`
  - `btnConsultar`: `Ok`
- **Busca direta por número:** `POST /Processos/BDProcessoConRespNumeroProc.asp`
  - `txtNumero`: número do processo **sem pontuação** (apenas dígitos, ex.: `00000000020268190001`). Números com máscara CNJ (`0000000-00.2026.8.19.0001`) não retornam resultados.
  - `btnConsultar`: `Ok`
  - `txtProcTipoTudo`: `Todos` | `Ativos` | `Findos`
  - `txtProcTipoCampo`: `Numero`
- **Retorno:** Tabela com os processos correspondentes contendo `Autor`, `Número`, `Juízo`, `Setor`, `Responsável`, `Findo (S/N)` e o identificador interno `txtCODIGO_INSTANCIA_DG` (ex.: `000000000202681900011JEFazRJ`).
  - Se não houver resultado, o HTML contém `Nenhum item a ser mostrado!`.
  - Um mesmo número pode retornar mais de um registro caso exista em mais de um juízo/instância.

### 3. Consulta da Ficha Completa do Processo
- **Endpoint:** `POST /Processos/BDProcessoFicha.asp`
- **Campos:**
  - `txtCODIGO_INSTANCIA_DG`: identificador interno obtido na etapa 2
  - `Ficha`: `x`
- **Retorno:** Dados cadastrais completos (Código, Número do Processo, Juízo, Autor Principal, CGC/CPF Autor, Réu, CGC/CPF Réu, Data de Entrada, Tipo de Ação, Tombo, Findo, Setor, Responsável, Valor da Causa, Endereço COGER, Atualização) e tabela completa de **Andamentos** (Data, Descrição, Responsável, Relevante).

### 4. Selecionar Processo para Alteração (obrigatório antes de editar/inserir andamento)
- **Endpoint:** `POST /Processos/BDProcessoAlt.asp`
- **Campos:**
  - `txtCODIGO_INSTANCIA_DG`: identificador interno do processo
  - `Alterar`: `x`
- **Importante:** Esta chamada grava o processo ativo na **sessão do servidor ASP**. As telas seguintes (`BDProcessoAltAndamento.asp`, `BDProcessoAltAndamentoGrv.asp`, `BDProcessoAltAndamentoExc.asp`, `BDProcessoAltAndamentoExcConf.asp`) operam sobre o último processo selecionado via `BDProcessoAlt.asp`.

### 5. Listar e Registrar Andamento
- **Tela de Andamento:** `GET /Processos/BDProcessoAltAndamento.asp`
  - Retorna a data padrão sugerida pelo servidor no campo `txtProcAndamentoData` (`DD/MM/AAAA`).
  - Lista os andamentos cadastrados com o ID interno `txtProcAndamentoAuto` de cada linha.
- **Gravar novo andamento:** `POST /Processos/BDProcessoAltAndamentoGrv.asp`
  - `Redireciona`: `Salvar`
  - `txtProcAndamentoData`: data no formato `DD/MM/AAAA`
  - `txtProcAndamentoDescricao`: texto do andamento (máx. 255 caracteres no formulário)
- **Confirmação de sucesso:** O HTML retornado contém a imagem `/img/RegSalvoOk.png` e faz `<META HTTP-EQUIV="REFRESH" CONTENT="1; URL=BDProcessoAltAndamento.asp">`.

### 6. Excluir Andamento
- **Tela de confirmação (opcional no fluxo HTTP, usada para inspecionar):** `POST /Processos/BDProcessoAltAndamentoExc.asp`
  - `txtProcAndamentoAuto`: ID numérico do andamento
  - `Apagar`: `x`
- **Confirmação efetiva da exclusão:** `POST /Processos/BDProcessoAltAndamentoExcConf.asp`
  - `txtProcAndamentoAuto`: ID numérico do andamento
  - `txtPermissaoExclusao`: **senha específica de exclusão** (`SECAD_DELETE_PASSWORD` — diferente da senha de login comum)
  - `btnExcluir`: `Excluir`
- **Validação:** Em caso de senha inválida, o sistema retorna `/img/RegExcNaoOk.png` e mantém o registro. Sempre confirmar relendo `BDProcessoAltAndamento.asp`.

### 7. Incluir Novo Processo Judicial
- **Tela de inclusão:** `GET /Processos/BDProcessoInc.asp`
  - Fornece as opções dinâmicas dos selects `txtProcNumJuizo` (Número Juízo), `txtProcJuizo` (Juízo) e `txtProcComarca` (Comarca).
- **Gravar inclusão:** `POST /Processos/BDProcessoInicialIncGrv.asp`
  - `txtProcNumero`: número corrido do processo (apenas dígitos, sem pontos e sem hífen)
  - `txtProcNumJuizo`: valor selecionado de Número Juízo
  - `txtProcJuizo`: sigla/valor selecionado de Juízo
  - `txtProcComarca`: sigla/valor selecionado de Comarca
  - `Redireciona`: `Incluir`
- **Validação:** Após o POST, consultar `BDProcessoConRespNumeroProc.asp` para confirmar que o processo foi cadastrado e obter o `txtCODIGO_INSTANCIA_DG`.
- **Preenchimento dos Dados Gerais (`BDProcessoAltDadosGeraisGrv.asp`):**
  - Selecionar o processo recém-criado via `POST /Processos/BDProcessoAlt.asp` (`txtCODIGO_INSTANCIA_DG`, `Alterar=x`).
  - Enviar `POST /Processos/BDProcessoAltDadosGeraisGrv.asp` com:
    - `Redireciona`: `Salvar`
    - `txtProcDataEntrada`: data de entrada na UERJ (`DD/MM/AAAA`, data do dia)
    - `txtProcAutorPrincipal`: Autor
    - `txtProcReu`: Réu
    - `txtProcTipoSetor`: ID do Setor
    - `txtProcResponsavel`: ID do Procurador Responsável
    - Demais campos padrão do formulário (`txtProcOutrosAutores=0`, `txtProcOutrosReus=0`, `txtProcTipoAcao=0`, `txtProcAdvogadoAtual=0`, `txtProcValorCausa=0`).

### 8. Logout
- **Endpoint:** `GET /BDLogout.asp`
- **Boa prática:** Sempre encerrar a sessão ao término da execução (o `SecadClient` faz isso automaticamente em `finally`/`__exit__`).

