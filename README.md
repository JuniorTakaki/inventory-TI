# Inventário de TI (ITAM)

[![CI](https://github.com/JuniorTakaki/inventory-TI/actions/workflows/ci.yml/badge.svg)](https://github.com/JuniorTakaki/inventory-TI/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![Docker](https://img.shields.io/badge/docker-pronto-2496ED)

Gestão de ativos de TI para equipes de suporte. Um **agente** coleta hardware e sistema de cada máquina
(Windows via WMI, Linux via `/sys` e utilitários do sistema) e envia para uma **API** Flask protegida por token,
que guarda tudo em SQLite. Uma **interface desktop** permite consultar os ativos e registrar manutenções.

> 🎥 **Demo em vídeo:** [lab.takakis.dev](https://lab.takakis.dev)

## Arquitetura

```mermaid
flowchart LR
    A["Agente<br/>python -m agent"] -- "POST /api/inventory<br/>Bearer token" --> B["API Flask<br/>(gunicorn no Docker)"]
    B --> C[("SQLite")]
    D["GUI Tkinter<br/>python -m gui"] --> C
    D -- "dispara a coleta" --> A
```

## O que é coletado

Modelo e número de série, SO e arquitetura, CPU, memória e slots ocupados, discos e uso, saúde do
armazenamento, GPU, monitores conectados, IP e MAC, usuário logado, softwares instalados e atualizações
do Windows.

Campos administrativos (patrimônio, fornecedor, custo, garantia, local, status) são da equipe de TI:
**a coleta automática nunca sobrescreve esses campos**.

## Como rodar

### 1. Configuração

```bash
cp .env.example .env
# gere um token e coloque em INVENTORY_API_TOKEN:
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 2. API com Docker (recomendado)

```bash
docker compose up -d --build
curl http://localhost:5000/health
```

### 2b. API sem Docker (desenvolvimento)

```bash
pip install -r requirements-server.txt
python -m server
```

### 3. Agente (em cada máquina)

```bash
pip install -r requirements-agent.txt
python -m agent --dry-run   # só mostra o que foi coletado
python -m agent             # coleta e envia para a API
```

### 4. Interface desktop

```bash
python -m gui
```

Relatório rápido no terminal: `python -m server.report`

## API

Todas as rotas `/api/*` exigem o header `Authorization: Bearer <token>`.

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/health` | Status da API (sem token, usado pelo healthcheck) |
| `POST` | `/api/inventory` | Recebe a coleta de uma máquina (201 se nova, 200 se atualizada) |
| `GET` | `/api/assets?q=` | Lista resumida, com filtro por hostname |
| `GET` | `/api/assets/<hostname>` | Detalhes do ativo e histórico de manutenções |
| `GET` | `/api/support_status?serial=` | Consulta de garantia **simulada** (mock) |

## Segurança

- Autenticação por token com comparação em tempo constante (`hmac.compare_digest`)
- Validação de tipo e tamanho de cada campo recebido; campos desconhecidos são descartados
- Limite de tamanho da requisição (padrão 2 MB)
- Consultas SQL parametrizadas
- Erros detalhados só no log; o cliente recebe mensagem genérica
- API escuta só em `127.0.0.1` por padrão; debug desligado
- Container roda com usuário sem privilégios e servidor de produção (gunicorn)
- Banco e `.env` fora do Git

## Testes e CI

```bash
pip install -r requirements-dev.txt
pytest -v
```

O pipeline do GitHub Actions roda a cada push e pull request:

1. **flake8**: padrão de código
2. **Bandit**: análise estática de segurança
3. **pip-audit**: vulnerabilidades conhecidas nas dependências
4. **pytest**: testes da API, do banco e do agente
5. **Coleta real no Windows** com WMI
6. **Build da imagem Docker** e smoke test (`/health` e recusa sem token)

## Estrutura

```
agent/      coletor e envio para a API
server/     API, banco (schema único), validação e relatório
gui/        interface Tkinter
tests/      pytest
```

## Próximos passos

- Edição dos campos administrativos pela GUI
- Painel web para consultar o inventário pelo navegador
- Agendamento da coleta (Agendador de Tarefas / cron)
