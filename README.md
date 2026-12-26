# Assistente do Residencial Aurora

API de conversa em que cada morador reserva áreas comuns, cancela as próprias reservas, autoriza visitantes e tira dúvidas do regulamento. Construída com Google ADK 2.17.1, FastAPI e SQLite.

O modelo decide o caminho. O código decide o que é permitido.

## Arquitetura

```mermaid
flowchart LR
    M[Morador] --> API[API FastAPI]
    API --> R[Runner do ADK]
    R --> P[principal]
    P -- transferência --> RE[reservas]
    P -- transferência --> V[visitantes]
    P -- tool em sessão isolada --> G[regulamento]
    RE -- tools --> C[(condominio.db)]
    V -- tools --> C
    G -- tool --> D[dados/regulamento.md]
    R --> S[(sessoes.db)]
    API -- rotas de verificação --> C
```

| Agente | Responsabilidade | Como é acionado | Por quê |
| --- | --- | --- | --- |
| `principal` | Conversa com o morador e escolhe quem resolve | Recebe toda mensagem nova | Um único ponto de entrada, que não lê nem grava dados |
| `reservas` | Consulta, faz e cancela reservas | Transferência (`sub_agents`) | Vê o histórico, então entende "cancele essa"; e o ADK devolve a confirmação ao agente que a pediu |
| `visitantes` | Autoriza e consulta visitantes | Transferência (`sub_agents`) | Mesmo motivo; separado porque libera acesso ao prédio |
| `regulamento` | Lê o capítulo certo e responde a dúvida | Como tool (`AgentTool`), em sessão própria | O texto que ele lê não entra no histórico do morador |

**Transferência só de ida.** `reservas` e `visitantes` não transferem de volta nem entre si. Assim, a mensagem seguinte sempre recomeça no `principal`, e a resposta a uma confirmação volta direto ao especialista que a pediu, inclusive depois de um reinício. A contrapartida: um pedido que mistura reserva e visitante precisa de duas mensagens.

**Dois bancos SQLite**, na pasta `armazenamento/`: um com reservas e visitantes, outro com as sessões do ADK. `dados/` só é lido, na primeira subida e na restauração.

**Falha do modelo.** Se o Gemini falha ou demora mais de 90 segundos e nada foi gravado, a API responde `503`. Se uma ação já foi gravada, responde `200` com um texto do sistema contando o que foi feito.

**Rotas**

| Rota | O que faz |
| --- | --- |
| `POST /sessoes` | Cria a sessão de um apartamento |
| `POST /sessoes/{session_id}/mensagens` | Envia uma mensagem |
| `POST /sessoes/{session_id}/confirmacoes` | Aprova ou nega uma confirmação pendente |
| `GET /sessoes/{session_id}/eventos` | Lista os eventos da sessão |
| `GET /apartamentos/{apartamento}/reservas` | Lista as reservas ativas |
| `GET /apartamentos/{apartamento}/visitantes` | Lista os visitantes autorizados |

Apartamento que não existe em `dados/apartamentos.json` recebe `404`. Corpo inválido, ou mensagem com mais de 4.000 caracteres, recebe `422`.

## Garantias

Cada trecho está escrito como `arquivo::nome`, em que o nome é uma classe, função, método ou índice daquele arquivo.

### 1. Cobrança ou acesso só com confirmação

- `aurora/tools.py::reservar_area` e `aurora/tools.py::autorizar_visitante` só gravam quando o ADK entrega uma confirmação aprovada. Sem ela, chamam `aurora/tools.py::pedir_confirmacao` e param.
- `aurora/assistente.py::enviar` transforma a mensagem do morador em texto, e só em texto. `aurora/assistente.py::confirmar` é o único lugar que cria a resposta de uma confirmação.
- `aurora/assistente.py::pendentes` calcula as pendências a partir dos eventos. Um `id` já respondido, inexistente ou de outra sessão levanta `aurora/assistente.py::ConfirmacaoNaoPendente`, que vira `409`.

**Por que não depende do modelo:** se ele acreditar em "já estou confirmando aqui" e chamar a tool de novo, a tool cria outra pendência e não grava nada.

### 2. Cada sessão pertence a um apartamento

- `aurora/assistente.py::criar_sessao` grava o apartamento no state. Nenhuma tool o altera.
- `aurora/tools.py::apartamento_da_sessao` é de onde todas as tools o leem. Nenhuma tem parâmetro de apartamento.
- `aurora/condominio.py::cancelar` filtra pelo apartamento no próprio `UPDATE`. Reserva alheia e reserva inexistente recebem a mesma recusa.
- `aurora/condominio.py::data_ocupada` devolve só verdadeiro ou falso.

**Por que não depende do modelo:** ele não tem como informar outro apartamento, e os dados dos outros nunca chegam até ele.

### 3. Nada se perde no reinício

- `aurora/api.py::criar_api` usa o `SqliteSessionService` do ADK, que grava cada evento em disco.
- `aurora/condominio.py::_transacao` grava reservas e visitantes em transações no disco.
- `aurora/condominio.py::_preparar` carrega `dados/` só quando o banco ainda não existe.

**Por que não depende do modelo:** a gravação é feita pelo ADK e pelo banco, sem decisão do agente.

### 4. O regulamento é consultado, não carregado

- `aurora/tools.py::ConsultaRegulamento` roda o especialista em uma sessão isolada. Só a resposta dele entra na sessão do morador.
- `aurora/tools.py::consultar_capitulo` entrega um capítulo por chamada e no máximo três por consulta.
- `aurora/regulamento.py::tem_copia` procura na resposta oito palavras seguidas iguais às do regulamento. Se achar, o especialista tem uma chance de reescrever; `aurora/regulamento.py::limpar` remove a frase que continuar copiada.
- `aurora/agentes.py::PRINCIPAL` é a instrução do agente principal, sem nenhum texto do regulamento.

**Por que não depende do modelo:** o isolamento e a limpeza acontecem depois que o especialista responde, qualquer que seja a resposta.

### 5. Dois moradores, uma reserva

- `aurora/condominio.py::uma_reserva_ativa_por_area_e_data` é um índice único parcial. O SQLite recusa a segunda reserva ativa no instante do `INSERT`.
- `aurora/condominio.py::reservar` transforma essa recusa em `aurora/condominio.py::DataOcupada`, e a tool responde que a data está ocupada. A API devolve `200`.

**Por que não depende do modelo:** a checagem é do banco, na gravação. A consulta feita antes de pedir a confirmação só evita uma aprovação inútil.

## Como rodar

**Pré-requisitos:** [uv](https://docs.astral.sh/uv/) e uma chave do [Google AI Studio](https://aistudio.google.com/apikey). O uv instala o Python 3.12 ou superior se for preciso. Nenhum serviço externo é necessário.

**1. Configurar**

```bash
cp .env.example .env
uv sync
```

| Variável do `.env` | Obrigatória | O que é |
| --- | --- | --- |
| `GOOGLE_API_KEY` | Sim | Chave do Google AI Studio |
| `AURORA_MODELO` | Não | Modelo dos quatro agentes. Padrão: `gemini-3.5-flash-lite` |
| `AURORA_ARMAZENAMENTO` | Não | Pasta dos bancos SQLite. Padrão: `armazenamento/` |

**2. Restaurar os dados iniciais**

```bash
uv run python -m aurora.restaurar
```

Volta reservas e visitantes ao conteúdo de `dados/` e apaga todas as sessões. Funciona com a API no ar ou parada.

**3. Subir a API**

```bash
uv run uvicorn aurora.servidor:app --port 8000
```

A API responde em `http://localhost:8000`, com a documentação interativa em `/docs`. Ctrl+C para.

**Testes**

```bash
uv run pytest                                    # sem chave e sem rede
uv run python tests/ao_vivo/fluxo_avaliador.py   # passos 1 a 14 do avaliador, com o Gemini real
```

O segundo comando usa a chave do `.env`, uma porta livre e uma pasta temporária: não mexe nos seus dados.
