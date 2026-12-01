# Inventário de TI (ITAM)

[![CI](https://github.com/JuniorTakaki/inventory-TI/actions/workflows/ci.yml/badge.svg)](https://github.com/JuniorTakaki/inventory-TI/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![Docker](https://img.shields.io/badge/docker-pronto-2496ED)

Gestão de ativos de TI para equipes de suporte. Um **agente** coleta hardware e sistema de cada máquina
(Windows via WMI, Linux via `/sys` e utilitários do sistema) e envia para uma **API** Flask protegida por token,
que guarda tudo em SQLite. Um **painel web** permite ao suporte consultar os ativos, tratar **tickets
vinculados a cada device** e acompanhar o **histórico de alterações** de cada máquina (troca de
componentes, rodízio de usuários, softwares instalados e removidos). Os **usuários comuns** têm um
portal próprio para abrir e acompanhar os seus chamados.

![Painel web: lista de ativos](docs/painel.png)

> 🎥 **Demo em vídeo:** [lab.takakis.dev](https://lab.takakis.dev)

## Arquitetura

```mermaid
flowchart LR
    A["Agente<br/>python -m agent"] -- "POST /api/inventory<br/>Bearer token" --> B["API Flask<br/>(gunicorn no Docker)"]
    B --> C[("SQLite")]
    D["Painel web<br/>navegador"] -- "login + sessão" --> B
```

## O que é coletado

Modelo e número de série, SO e arquitetura, CPU, memória e slots ocupados, discos e uso, saúde do
armazenamento, GPU, monitores conectados, IP e MAC, usuário logado, softwares instalados e atualizações
do Windows.

Campos administrativos (patrimônio, fornecedor, custo, garantia, local, status) são da equipe de TI,
editados pelo painel: **a coleta automática nunca sobrescreve esses campos**.

## Agente como executável

O agente é empacotado com o **PyInstaller** num único `inventory-agent.exe`, que roda sem Python.

**Gerar o executável** (no Windows, na raiz do projeto, com o `.venv` ativado):

```powershell
.\scripts\build-agent.ps1        # gera dist\inventory-agent.exe
```

O GitHub Actions também gera o executável a cada push (artefato `inventory-agent-windows`) e, ao
enviar uma tag `agente-vX.Y.Z`, publica uma **release** com o `.exe` e o checksum SHA-256.

**Instalar numa máquina** (terminal como administrador):

```powershell
mkdir "C:\Program Files\InventarioTI"
# copie inventory-agent.exe para essa pasta e crie o agent.env a partir do agent.env.example
cd "C:\Program Files\InventarioTI"
.\inventory-agent.exe --dry-run                          # confere a coleta
.\inventory-agent.exe --instalar-agendamento --intervalo 4
```

O `--instalar-agendamento`:
- cria a tarefa `\InventarioTI\Agente` no Agendador do Windows, rodando como **SYSTEM** a cada N horas
- restringe as permissões do `agent.env` (que guarda o token) a SYSTEM e administradores
- dispara a primeira coleta na hora; o resultado fica em `agent.log`, na mesma pasta

Para desinstalar: `.\inventory-agent.exe --remover-agendamento`.

Mesmo rodando como SYSTEM, o agente registra **quem está usando a máquina** (usuário da sessão, via
WMI), para o histórico de rodízio de usuários continuar correto.

> Executáveis gerados pelo PyInstaller às vezes são marcados por antivírus (falso positivo). Em
> produção, o ideal é assinar o `.exe` com um certificado de assinatura de código.

## Painel web

- Métricas: total de ativos, em manutenção, disco acima de 90% e máquinas sem coleta há 7+ dias
- Busca por hostname, usuário ou IP e filtro por status
- Página do ativo com hardware, armazenamento, monitores e softwares (com filtro)
- Formulário de status com relatório de manutenção e histórico
- Edição dos dados administrativos (patrimônio, compra, garantia, localização)

## Perfis de acesso

| Perfil | O que vê |
|---|---|
| **Suporte** | Painel completo: ativos, todos os tickets, histórico, usuários |
| **Usuário** | Só o portal: abre chamados, acompanha e responde os próprios, reabre se o problema voltar |

- Login individual (usuário e senha), senhas guardadas como hash e troca de senha em "Minha conta"
- O autor de cada comentário e alteração é sempre o usuário logado (auditoria de verdade)
- **Notas internas**: o suporte pode comentar algo que o solicitante não vê
- No portal, o usuário só consegue vincular ao chamado os computadores que são dele (designados a ele
  ou com ele logado na última coleta). Por isso, cadastre o usuário com o mesmo login do Windows.
- Usuário desativado perde o acesso na hora

![Portal do usuário](docs/portal.png)

## Tickets

Cada ticket pode ser vinculado a um device, e a página do device lista os tickets dele.

- Categoria, prioridade (Baixa a Crítica), status (Aberto, Em andamento, Aguardando, Resolvido, Fechado),
  técnico e solicitante
- Linha do tempo com comentários e cada alteração de status, prioridade e técnico
- Lista com busca por título, device, solicitante ou número, e filtros por status e prioridade
- Abertura também pela API (`POST /api/tickets`), útil para automações e alertas
- Interface no estilo do Linear: lista agrupada por status, IDs `TK-12`, ícones de prioridade,
  painel de propriedades que salva ao alterar, ações rápidas (Assumir, Resolver, Reabrir) e atalhos
  de teclado (`C` abre um ticket, `/` vai para a busca)

![Lista de tickets agrupada por status](docs/tickets.png)

![Ticket com atividade e propriedades](docs/ticket.png)

## Histórico de alterações

A cada coleta, o servidor compara com a coleta anterior e registra o que mudou:

| Categoria | Exemplos |
|---|---|
| Hardware | upgrade de RAM, troca ou novo disco, CPU, GPU, número de série, monitor conectado ou removido |
| Usuário | usuário logado diferente (máquinas rotativas) e mudança do usuário designado |
| Software | programas instalados e removidos entre uma coleta e outra |
| Rede e sistema | IP, MAC, versão do Windows e quantidade de atualizações |
| Administrativo e tickets | mudança de status, dados de patrimônio e eventos dos tickets do device |

Para evitar ruído, valores não coletados ("Desconhecido"), variações mínimas de memória, uso de disco,
pendrives e CD/DVD não geram eventos. Na página do device, o histórico pode ser filtrado por categoria.

![Tickets e histórico de alterações na página do device](docs/ativo.png)

## Como rodar

### 1. Configuração

```bash
cp .env.example .env
# gere um token e coloque em INVENTORY_API_TOKEN:
python -c "import secrets; print(secrets.token_urlsafe(32))"
# defina também INVENTORY_WEB_PASSWORD (senha do painel)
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

Nas máquinas, use o **executável** (não precisa de Python instalado). Veja
[Agente como executável](#agente-como-executável). Para desenvolvimento:

```bash
pip install -r requirements-agent.txt
python -m agent --dry-run   # só mostra o que foi coletado
python -m agent             # coleta e envia para a API
```

### 4. Painel web

Abra **http://localhost:5000** e entre com o usuário `admin` e a senha de `INVENTORY_WEB_PASSWORD`
(esse usuário de suporte é criado no primeiro acesso). Troque a senha em "Minha conta" e cadastre a
equipe e os usuários na tela **Usuários**.

Relatório rápido no terminal: `python -m server.report`

## API

Todas as rotas `/api/*` exigem o header `Authorization: Bearer <token>`.

Rotas do painel (`/`, `/tickets`, `/usuarios`) e do portal (`/portal`) usam login com sessão.

| Método | Rota | Descrição |
|---|---|---|
| `GET` | `/health` | Status da API (sem token, usado pelo healthcheck) |
| `POST` | `/api/inventory` | Recebe a coleta de uma máquina (201 se nova, 200 se atualizada) |
| `GET` | `/api/assets?q=` | Lista resumida, com filtro por hostname |
| `GET` | `/api/assets/<hostname>` | Detalhes do ativo, manutenções, tickets e histórico de alterações |
| `GET` | `/api/tickets?status=&hostname=` | Lista tickets (padrão: abertos) |
| `POST` | `/api/tickets` | Abre um ticket (`title`, `description`, `hostname`, `priority`, `category`) |
| `GET` | `/api/support_status?serial=` | Consulta de garantia **simulada** (mock) |

## Design

O visual segue um design system escuro inspirado no Linear: superfícies quase pretas, bordas finas,
tipografia leve (Inter, com fonte do sistema como alternativa) e um único destaque verde-limão
reservado à ação principal de cada tela. Os tokens (cores, raios, espaçamentos) ficam no topo de
`server/static/style.css`.

## Segurança

- Autenticação por token com comparação em tempo constante (`hmac.compare_digest`)
- Validação de tipo e tamanho de cada campo recebido; campos desconhecidos são descartados
- Limite de tamanho da requisição (padrão 2 MB)
- Consultas SQL parametrizadas
- Erros detalhados só no log; o cliente recebe mensagem genérica
- API escuta só em `127.0.0.1` por padrão; debug desligado
- Painel: usuários com perfis, senhas com hash (Werkzeug), bloqueio após 5 tentativas de login e nova
  sessão a cada login
- Permissões checadas no servidor: usuário comum recebe 403 em ações do suporte e 404 em chamados de
  outras pessoas
- Cookie de sessão `HttpOnly` e `SameSite=Lax` (`Secure` com HTTPS) e proteção CSRF em todos os formulários
- Headers de segurança: Content-Security-Policy sem scripts inline, `X-Frame-Options`, `nosniff`
- Conteúdo coletado sempre escapado no HTML (sem XSS) e redirecionamento só para o próprio site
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
4. **pytest**: testes da API, do painel, dos tickets, do histórico, do banco e do agente
5. **Coleta real no Windows** com WMI, rodando como script e como **executável** gerado pelo PyInstaller
6. **Build da imagem Docker** e smoke test (`/health`, recusa sem token e página de login)

## Estrutura

```
agent/      coletor, envio para a API, configuração e agendamento do executável
scripts/    build do executável (build-agent.ps1)
server/     API, painel web, tickets, histórico (history.py), banco, validação e relatório
tests/      pytest
docs/       imagens do README
```

## Próximos passos

- Agendamento da coleta (Agendador de Tarefas / cron)
- Usuários com perfis diferentes (leitura e edição)
- Exportação do inventário em CSV
