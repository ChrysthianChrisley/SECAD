# Automação SECAD — PGUERJ

Ferramenta de linha de comando em Python para automatizar operações no módulo **Judicial** do sistema **SECAD** (Sistema de Controle de Documentos da Procuradoria-Geral da UERJ), hospedado em `http://secad.pguerj.uerj.br`.

A automação comunica-se diretamente com o servidor por sessão HTTP autenticada (cookies), utilizando apenas a biblioteca padrão do Python 3. Não exige instalação de bibliotecas externas (`pip`) nem controle de navegador.

---

## Sumário

1. [Funcionalidades](#funcionalidades)
2. [Estrutura do Projeto](#estrutura-do-projeto)
3. [Requisitos](#requisitos)
4. [Instalação e Configuração](#instalação-e-configuração)
5. [Arquivo de Entrada em Lote](#arquivo-de-entrada-em-lote)
6. [Uso da Linha de Comando](#uso-da-linha-de-comando)
7. [Formato das Saídas (CSV e JSON)](#formato-das-saídas-csv-e-json)
8. [Arquitetura e Fluxo Técnico](#arquitetura-e-fluxo-técnico)
9. [Segurança e Boas Práticas](#segurança-e-boas-práticas)
10. [Uso com Agentes de IA em Outro Computador](#uso-com-agentes-de-ia-em-outro-computador)
11. [Solução de Problemas](#solução-de-problemas)

---

## Funcionalidades

- Autenticação automática no SECAD com manutenção de cookie de sessão e encerramento seguro via logout ao final da execução.
- Consulta de processos judiciais por número (individual ou em lote), com normalização automática de números com ou sem pontuação CNJ.
- Extração da ficha cadastral completa do processo e da lista integral de andamentos.
- Exportação dos resultados de consulta para **JSON** (estrutura completa com todos os andamentos) e **CSV** (resumo tabular compatível com Excel, separado por ponto e vírgula em UTF-8 com BOM).
- Registro de novos andamentos em um ou mais processos, com suporte a simulação prévia (`--dry-run`), definição opcional de data e proteção contra processos presentes em múltiplos juízos.
- Exclusão de andamentos por identificador interno (`txtProcAndamentoAuto`) com validação da senha específica de exclusão e verificação posterior na listagem.

---

## Estrutura do Projeto

```text
SECAD/
|-- secad_automacao.py       # Script principal da automação (Python 3 stdlib)
|-- secad_config.py          # Armazenamento seguro de credenciais (Windows DPAPI + .env)
|-- secad_painel.py          # Servidor local do painel HTML para rotina diária de PDFs
|-- painel_pdf.html          # Interface web no tema SECAD Judicial
|-- iniciar_painel.bat       # Atalho de duplo clique no Windows para abrir o painel via Python
|-- build_exe.bat            # Script para gerar o executável portátil SECAD_Andamentos.exe
|-- SECAD_MAPA_AUTOMACAO.md  # Especificação técnica de endpoints, formulários e fluxos
|-- README.md                # Documentação completa do projeto
|-- .env.example             # Modelo de variáveis de ambiente (versionável)
|-- .gitignore               # Regras para evitar envio de segredos, PDFs, build e temporários
|-- .env                     # Credenciais reais locais (NÃO enviar ao GitHub)
|-- Lista_processos.txt      # Lista local de processos para operações em lote via CLI
`-- Documentos_PDF/          # Pasta local onde são colocados os PDFs diários
```

### Controle de versionamento (GitHub vs. Local)

| Arquivo | Versionar no GitHub | Finalidade |
| :--- | :---: | :--- |
| `secad_automacao.py` | Sim | Código executável da automação CLI e cliente HTTP do SECAD. |
| `secad_config.py` | Sim | Persistência criptografada de credenciais por perfil de usuário (Windows DPAPI). |
| `secad_painel.py` | Sim | Servidor HTTP local que lê `Documentos_PDF` e aciona o SECAD. |
| `painel_pdf.html` | Sim | Painel HTML com esquema de cores do SECAD Judicial e tela de Dados de Acesso. |
| `iniciar_painel.bat` | Sim | Inicializador rápido no Windows para a rotina diária via Python. |
| `build_exe.bat` | Sim | Gera o executável portátil único `dist\SECAD_Andamentos.exe` via PyInstaller. |
| `SECAD_MAPA_AUTOMACAO.md` | Sim | Mapa técnico completo do SECAD para manutenção e agentes de IA. |
| `README.md` | Sim | Guia de instalação, uso e referência de comandos. |
| `.env.example` | Sim | Modelo sem credenciais para configuração em outras máquinas. |
| `.gitignore` | Sim | Protege `.env`, PDFs de `Documentos_PDF/`, `build/`, `dist/` e arquivos temporários. |
| `.env` | Não | Contém usuário e senhas reais. Ignorado pelo `.gitignore`. |
| `Documentos_PDF/*.pdf` | Não | Arquivos PDF diários de publicações. Ignorados pelo `.gitignore`. |
| `dist/SECAD_Andamentos.exe` | Não | Binário portátil gerado localmente para distribuição no setor. |
| `Lista_processos.txt` | Opcional | Lista de processos de entrada via CLI; ajuste conforme a necessidade local. |

> **Nota sobre HTMLs salvos manualmente:** Páginas salvas do navegador usadas no mapeamento inicial (`SECAD _ PGUERJ.html`, `SECAD _ Área de trabalho.html` e suas pastas `*_files`) não são utilizadas pela automação e não devem ser enviadas ao GitHub, pois podem conter nome completo do usuário ou dados de sessão.

---

## Requisitos

- **Python 3.8 ou superior** instalado e disponível no `PATH`.
- **Acesso de rede ao SECAD** (`http://secad.pguerj.uerj.br`), por meio da rede interna da UERJ/PGUERJ ou VPN institucional.
- **Credenciais ativas** de acesso ao SECAD (e senha de exclusão, caso utilize o comando `excluir-andamento`).

Para verificar a versão do Python instalada:

```powershell
python --version
```

---

## Instalação e Configuração

Para replicar o projeto em outro computador:

### 1. Clonar o repositório

```powershell
git clone <URL_DO_REPOSITORIO>
cd SECAD
```

### 2. Criar o arquivo `.env`

No Windows (PowerShell ou CMD):

```powershell
copy .env.example .env
```

No Linux ou macOS:

```bash
cp .env.example .env
```

### 3. Preencher as variáveis no `.env`

```dotenv
SECAD_BASE_URL=http://secad.pguerj.uerj.br
SECAD_USERNAME=seu.usuario
SECAD_PASSWORD=sua_senha
SECAD_DELETE_PASSWORD=
```

| Variável | Obrigatória | Descrição |
| :--- | :---: | :--- |
| `SECAD_BASE_URL` | Não | URL base do SECAD. Padrão: `http://secad.pguerj.uerj.br`. |
| `SECAD_USERNAME` | Sim | Nome de usuário para login no SECAD. |
| `SECAD_PASSWORD` | Sim | Senha de login no SECAD. |
| `SECAD_DELETE_PASSWORD` | Não | Senha específica de confirmação para exclusão de andamentos. |

> Variáveis já definidas no ambiente do sistema operacional têm precedência sobre o arquivo `.env`. Também é possível informar um arquivo alternativo com a opção global `--env`.

---

## Arquivo de Entrada em Lote

Para consultar ou registrar andamentos em vários processos, crie ou edite um arquivo texto (por exemplo, `Lista_processos.txt`) com um número de processo por linha:

```text
# Comentários iniciados com # e linhas em branco são ignorados
00000000020268190001
0000002-00.2026.5.01.0001
00000030020264025101
00000040020268190001
```

Pontuação (`.`, `-`, `/`) e espaços são removidos automaticamente antes da busca no SECAD.

---

## Distribuição como Executável Portátil (`SECAD_Andamentos_vX.Y.Z.exe`)

O projeto segue o padrão **Semantic Versioning (`MAJOR.MINOR.PATCH`)** centralizado em `secad_version.py` (atualmente `0.5.0`, fase pré-`1.0.0`):
- `0.x.y`: versões em validação interna antes da versão estável `1.0.0`.
- Alterações pequenas / correções: incrementar `PATCH` (`0.5.1`, `0.5.2`).
- Novas funcionalidades: incrementar `MINOR` (`0.6.0`).
- Versão estável homologada no setor: `1.0.0`.

Para distribuir a ferramenta para outros usuários do setor sem necessidade de instalar Python ou criar arquivos `.env`:

1. Gere o executável único executando `build_exe.bat` (requer `python -m pip install pyinstaller` apenas na máquina que gera o build). O script lê automaticamente a versão de `secad_version.py`.
2. Distribua somente o arquivo `dist\SECAD_Andamentos_v0.5.0.exe`.
3. Na máquina do usuário:
   - Coloque `SECAD_Andamentos_v0.5.0.exe` na pasta desejada e dê duplo clique.
   - A pasta `Documentos_PDF` é criada automaticamente ao lado do executável.
   - No primeiro acesso, o painel solicita **Usuário** e **Senha** do SECAD, testa a autenticação e salva as credenciais em `%APPDATA%\SECAD_Automacao\config.json` com criptografia nativa do Windows (**DPAPI**), vinculada exclusivamente ao usuário logado naquele Windows.
   - Para alterar usuário, senha ou URL posteriormente (ou limpar credenciais salvas), basta clicar em **DADOS DE ACESSO** na barra superior do painel.
   - A versão instalada aparece no cabeçalho e no rodapé do painel para conferência rápida de atualizações.
   - Para encerrar o servidor local, clique em **ENCERRAR PAINEL** ou feche a janela de console.

---

## Rotina Diária por Pasta `Documentos_PDF` (Painel HTML)

Para atualizar andamentos diariamente a partir de arquivos PDF colocados na pasta `Documentos_PDF`:

1. Coloque os arquivos `.pdf` na pasta `Documentos_PDF`. Formatos de nome suportados:
   - `0000001-00.2026.8.19.0001.pdf`
   - `00000010020268190001.pdf`
   - `0000001-00.2026.8.19.0001 - PG-03.pdf`
   - `Dr. Leonardo - 20260010000001 - PARTE EXEMPLO.pdf`
   - `Dra. Priscila - 0000000-00.2026.8.19.0001 - Autor.pdf`
2. Inicie o painel dando duplo clique em `iniciar_painel.bat` ou executando:
   ```powershell
   python secad_painel.py
   ```
3. O navegador abrirá automaticamente no painel HTML (`http://127.0.0.1:8765/`):
   - O sistema extrai o número do processo sem pontuação e sugere o despacho (`Publicação encaminhada por e-mail ao Dr. <Nome>.` ou `Publicação encaminhada por e-mail à Dra. <Nome>.`). Caso o nome do PDF não contenha o nome do Procurador (`Dr.`/`Dra.`), a rotina utiliza automaticamente o nome cadastrado no campo **Responsável** do SECAD (permitindo também edição manual antes de gravar).
   - Clique em **Verificar no SECAD** para checar quais processos existem e visualizar o último andamento sem gravar.
   - Clique em **Atualizar andamentos** para executar a gravação no SECAD. Ao lado de cada processo será exibida a última atualização (data e despacho) ou a mensagem de erro / "Não consta no sistema".
   - Quando um processo não constar no sistema, o painel exibe o botão **Criar processo**, que abre um único formulário reunindo a inclusão (`BDProcessoInc.asp`: **Número Processo** corrido, **Número Juízo**, **Juízo** e **Comarca**), os **Dados Gerais** (`BDProcessoAltDadosGerais.asp`: **Autor**, **Réu**, **Setor**, **Procurador Responsável** e **Entrada na UERJ** pré-preenchida com a data do dia) e o texto do andamento. Ao confirmar em **Incluir e registrar andamento**, o sistema executa sequencialmente a inclusão do processo, a gravação dos Dados Gerais e o registro do andamento, retornando o status completo com data e despacho na tabela.
   - A opção **Evitar duplicidade no mesmo dia** (marcada por padrão) impede gravar o mesmo despacho duas vezes na mesma data.
   - Utilize **Exportar relatório CSV** para baixar o resumo da rotina diária.

---

## Uso da Linha de Comando

Sintaxe geral:

```powershell
python secad_automacao.py [--env CAMINHO_ENV] <comando> [opcoes]
```

### 1. Comando `consultar`

Consulta a ficha cadastral completa e o histórico de andamentos de um ou mais processos.

| Parâmetro | Descrição |
| :--- | :--- |
| `--processo NUMERO` | Número de um processo judicial específico. |
| `--arquivo CAMINHO` | Arquivo texto com lista de processos (um por linha). |
| `--filtro {Todos,Ativos,Findos}` | Filtro de situação do processo. Padrão: `Todos`. |
| `--saida-json CAMINHO` | Exporta o resultado completo (ficha e todos os andamentos) em JSON. |
| `--saida-csv CAMINHO` | Exporta um resumo tabular em CSV separado por `;`. |

Exemplos:

```powershell
# Consultar um processo único
python secad_automacao.py consultar --processo 00000000020268190001

# Consultar processos em lote a partir de Lista_processos.txt
python secad_automacao.py consultar --arquivo Lista_processos.txt

# Consultar em lote filtrando apenas ativos e exportando CSV e JSON
python secad_automacao.py consultar --arquivo Lista_processos.txt --filtro Ativos --saida-csv resultados.csv --saida-json resultados.json
```

### 2. Comando `andamento`

Registra um novo andamento no(s) processo(s) informado(s).

| Parâmetro | Descrição |
| :--- | :--- |
| `--processo NUMERO` | Número do processo judicial. |
| `--codigo CODIGO` | Código interno exato (`txtCODIGO_INSTANCIA_DG`), útil quando há múltiplos juízos. |
| `--arquivo CAMINHO` | Arquivo texto com lista de processos para aplicação em lote. |
| `--descricao TEXTO` | Texto do andamento a registrar (obrigatório; limite do formulário: 255 caracteres). |
| `--data DD/MM/AAAA` | Data do andamento. Se omitida, utiliza a data padrão retornada pelo servidor. |
| `--todos-juizos` | Permite registrar em todos os juízos caso um número retorne mais de um registro. |
| `--dry-run` | Executa a busca e mostra os alvos sem gravar nada no SECAD. |

Exemplos:

```powershell
# Simular antes de gravar (recomendado)
python secad_automacao.py andamento --processo 00000000020268190001 --descricao "Ciência registrada." --dry-run

# Gravar andamento com a data atual do servidor
python secad_automacao.py andamento --processo 00000000020268190001 --descricao "Ciência registrada."

# Gravar andamento com data específica
python secad_automacao.py andamento --processo 00000000020268190001 --data 26/11/2026 --descricao "Ciência registrada."

# Simular gravação em lote para todos os processos de Lista_processos.txt
python secad_automacao.py andamento --arquivo Lista_processos.txt --descricao "Verificação periódica." --dry-run
```

> **Segurança contra duplicidade de juízos:** Se um número de processo retornar mais de um registro (instâncias/juízos distintos), o comando pula esse processo por segurança, exibindo os códigos encontrados. Para atuar sobre um registro específico, informe `--codigo`; para atuar em todos, adicione `--todos-juizos`.

### 3. Comando `excluir-andamento`

Exclui um andamento específico pelo seu identificador interno (`txtProcAndamentoAuto`), exibido no retorno do comando `andamento` ou na tela de andamentos do SECAD.

| Parâmetro | Descrição |
| :--- | :--- |
| `--processo NUMERO` | Número do processo judicial. |
| `--codigo CODIGO` | Código interno exato (`txtCODIGO_INSTANCIA_DG`). |
| `--id ID` | ID numérico do andamento (`txtProcAndamentoAuto`) a excluir (obrigatório). |
| `--senha-exclusao SENHA` | Senha de exclusão. Se omitida, lê `SECAD_DELETE_PASSWORD` do `.env`. |

Exemplo:

```powershell
python secad_automacao.py excluir-andamento --processo 00000000020268190001 --id 123456
```

---

## Formato das Saídas (CSV e JSON)

### CSV (`--saida-csv`)

Codificação `UTF-8 com BOM` (`utf-8-sig`) e delimitador `;` para abertura direta no Microsoft Excel sem corromper acentos. Colunas geradas:

- `processo_consultado`
- `encontrado` (`Sim` ou `Não`)
- `codigo_instancia`
- `numero`
- `juizo`
- `autor`
- `reu`
- `tipo_acao`
- `data_entrada`
- `findo`
- `setor`
- `responsavel`
- `valor_causa`
- `atualizacao`
- `qtd_andamentos`
- `ultimo_andamento_data`
- `ultimo_andamento_descricao`

### JSON (`--saida-json`)

Lista de objetos em UTF-8 contendo, para cada processo consultado:
- `processo_consultado`
- `encontrado` (booleano)
- `registros`: lista de instâncias encontradas, cada uma com os dados da listagem, o dicionário `ficha` (todos os campos cadastrais) e a lista completa `andamentos` (`data`, `descricao`, `responsavel`, `relevante`).

---

## Arquitetura e Fluxo Técnico

O SECAD é uma aplicação Classic ASP que mantém o estado da navegação na sessão do servidor por cookie (`ASPSESSIONID...`) e utiliza codificação `ISO-8859-1`.

Resumo do fluxo executado por `secad_automacao.py`:

1. `POST /AcessoRestrito/BDValidaAcesso.asp` — autentica a sessão com `varusuario` e `varsenha`.
2. `GET /Processos/BDProcessoMenu.asp` — confirma que a sessão autenticada tem acesso ao módulo Judicial.
3. `POST /Processos/BDProcessoConRespNumeroProc.asp` — pesquisa pelo número sem pontuação e extrai `txtCODIGO_INSTANCIA_DG`.
4. `POST /Processos/BDProcessoFicha.asp` — obtém a ficha cadastral e o histórico completo de andamentos.
5. `POST /Processos/BDProcessoAlt.asp` — seleciona o processo ativo na sessão ASP antes de qualquer operação de escrita ou exclusão.
6. `GET /Processos/BDProcessoAltAndamento.asp` e `POST /Processos/BDProcessoAltAndamentoGrv.asp` — lê a data padrão, grava o novo andamento e valida o indicador `RegSalvoOk.png`.
7. `POST /Processos/BDProcessoAltAndamentoExcConf.asp` — confirma a exclusão com `txtPermissaoExclusao`, verifica ausência de `RegExcNaoOk.png` e revalida a listagem.
8. `GET /BDLogout.asp` — encerra a sessão automaticamente ao sair do bloco `with SecadClient(...)`.

Para detalhes completos de todos os campos HTML, formulários e comportamento do servidor, consulte `SECAD_MAPA_AUTOMACAO.md`.

---

## Segurança e Boas Práticas

- Nunca faça commit do arquivo `.env` nem compartilhe senhas em código, logs ou capturas de tela.
- Execute sempre `--dry-run` antes de registrar andamentos em lote.
- Mantenha a variável `SECAD_DELETE_PASSWORD` vazia no `.env` se não precisar realizar exclusões automatizadas.
- Antes de publicar no GitHub, verifique `git status` para confirmar que apenas arquivos seguros estão rastreados.

---

## Uso com Agentes de IA em Outro Computador

Para operar ou expandir esta automação usando um agente de IA em outra máquina:

1. Clone o repositório e configure o `.env` local.
2. Indique ao agente os três arquivos de referência do projeto:
   - `README.md`
   - `SECAD_MAPA_AUTOMACAO.md`
   - `secad_automacao.py`

Com esses arquivos, o agente consegue executar consultas, operações em lote ou criar novas rotinas sem precisar repetir o mapeamento manual das páginas do SECAD.

---

## Solução de Problemas

| Sintoma | Causa provável | Ação recomendada |
| :--- | :--- | :--- |
| `Falha de conexão com http://secad.pguerj.uerj.br...` | Máquina fora da rede UERJ/PGUERJ ou VPN desconectada. | Conecte-se à rede interna ou VPN e teste o acesso ao endereço. |
| `Não foi possível autenticar no SECAD` | Usuário ou senha incorretos no `.env`. | Revise `SECAD_USERNAME` e `SECAD_PASSWORD` no `.env`. |
| `[NÃO ENCONTRADO]` para processo existente | Número não cadastrado no SECAD ou filtro restritivo (`Ativos`/`Findos`). | Tente `--filtro Todos` e confira os dígitos do número. |
| `[PULADO - MÚLTIPLOS JUÍZOS]` | O mesmo número existe em mais de uma instância/juízo no SECAD. | Rode `consultar` para identificar o `codigo_instancia` desejado e use `--codigo` (ou `--todos-juizos`). |
| `Exclusão recusada pelo SECAD (RegExcNaoOk.png)` | Senha de exclusão incorreta (é diferente da senha de login). | Configure a senha correta de exclusão em `SECAD_DELETE_PASSWORD` ou passe via `--senha-exclusao`. |
