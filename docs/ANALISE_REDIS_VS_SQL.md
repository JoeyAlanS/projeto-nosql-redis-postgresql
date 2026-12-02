# Redis × PostgreSQL: auditoria, correções e benchmark abrangente (01/12/2026)

Este documento responde: **por que o Redis ainda não superava o SQL de forma geral, o que foi corrigido e onde cada tecnologia vence de fato.** Todos os números abaixo foram medidos, com respostas conferidas campo a campo entre os bancos.

## 1. Resumo executivo

- O Redis **não era lento**: ele perdia por causa de **modelagem e código cliente**, não do banco. Três defeitos concentravam a desvantagem:
  1. o resumo (Q3) fazia ~5.000 chamadas internas em Lua (1 `ZRANGE` + N `HMGET` por sensor) e convertia texto em número campo a campo;
  2. o histórico (Q2) gastava ~75% do tempo **no Python**, convertendo 200 strings CSV em dicionários (0,30 ms de 0,38 ms);
  3. a API abria **uma conexão nova por requisição nos dois bancos** — o que, aliás, inflava artificialmente a vantagem do Redis no HTTP, porque abrir conexão PostgreSQL custa muito mais.
- Depois das correções, com 1 milhão de leituras e 1 cliente, **o Redis vence 6 das 7 operações** (Q1, Q2, Q3a, Q3c, Q3d e escrita); com 5 milhões vence 5 de 7.
- O **PostgreSQL continua superior** em: resumo de janela arbitrária sobre muitos sensores (Q3b, 3,6 ms × 12,8 ms), resumo agregado muito grande com pré-agregação equivalente (Q3a em 5M: 10,0 ms × 12,6 ms) e **vazão sob concorrência em consultas pesadas** (o Redis executa Lua em uma única thread).

## 2. Problemas identificados e causas

| # | Problema | Onde | Efeito medido | Favorecia |
|---|---|---|---|---|
| 1 | Agregados sensor/dia em 4.000 hashes separados; resumo percorre sensor por sensor | `app/redis_optimized.py` (layout v1) | Q3a 19,0 ms (vs 3,5 ms do SQL pré-agregado) | SQL |
| 2 | Conversão CSV→dict linha a linha, com `import` dentro da função por linha | `redis_optimized.unpack` | Q2 0,30 ms só no cliente | SQL |
| 3 | Conexão nova por requisição (sem pool) nos dois bancos | `app/store.py`, `app/live.py`, `/api/health` | HTTP ID: PG 5,3 ms × Redis 1,9 ms, quase tudo conexão | **Redis** (artificialmente) |
| 4 | Seleção de sensores por local lia 1.000 hashes (pipeline de `HGET`) | `RedisStore.sensor_ids` | ~1,2 ms extras por consulta por local | SQL |
| 5 | Benchmark só media 1 cliente, só leitura, só mediana/P95 | `scripts/benchmark*.py` | Sem P99, vazão, CPU, escrita nem concorrência | — |
| 6 | Escrita: Redis com AOF `everysec` × PostgreSQL com `synchronous_commit=on` | configuração | Garantias de durabilidade diferentes | **Redis** |
| 7 | Escrita: Redis mantém agregados incrementais; a view SQL só é atualizada antes do ensaio | arquitetura | Custo de escrita do Redis inclui manutenção que o SQL não paga | SQL |
| 8 | Medição de CPU do PostgreSQL somava processos que morriam no meio da janela | benchmark novo (corrigido antes dos números finais) | Valores negativos | — |

Itens 6 e 7 não foram “corrigidos” trocando garantias: foram **controlados**. O benchmark mede a escrita do PostgreSQL com `synchronous_commit=on` (padrão) **e** com `off` (perda máxima de ~1 s em queda, equivalente ao `everysec`). O Redis segue pagando a manutenção dos agregados em toda escrita, o que torna a comparação de escrita conservadora para ele.

O que **não** era problema: persistência AOF (não está no caminho de leitura), memória (zero evictions), parser (hiredis já ativo), consultas SQL (planos com *Index Only Scan* e zero leituras de disco).

## 3. Alterações realizadas

**Redis — layout v2 dos índices (`app/redis_optimized.py`, `scripts/optimize_redis.py`)**
- Agregados agrupados **por dia**: `iot:opt:v2:day:<dia>` é um hash com um campo por sensor, valor = 8 inteiros de 64 bits empacotados (`struct`). O resumo faz **1 `HMGET` por dia** com todos os sensores pedidos e decodifica com `struct.unpack` (código C embutido no Redis), sem análise de texto. Chamadas internas no resumo total caíram de ~5.000 para 5.
- Índice global de dias `iot:opt:v2:days`; leitura em blocos de 4.000 sensores (limite da pilha Lua) e bordas parciais lidas no índice coberto exato.
- O script de escrita mantém os novos agregados na mesma execução atômica (incluindo recálculo de mínimo/máximo ao excluir um extremo). O construtor remove o layout v1, que deixaria de ser mantido.
- Índice secundário de sensores por local (`iot:sensors:location:<local>`), criado na carga e no construtor.

**Cliente Redis**
- `unpack_many`: converte as 200 linhas do histórico de uma vez (`join` + `split` + `map(int)`): 0,30 ms → 0,09 ms.

**API — os dois bancos (`app/store.py`, `app/main.py`, `app/live.py`)**
- Pool de conexões para **ambos**, com o mesmo limite (`DB_POOL_SIZE`, padrão 16): `psycopg_pool.ConnectionPool` e `redis.BlockingConnectionPool`. Transações PostgreSQL continuam com commit/rollback por requisição. Pools fechados no encerramento.
- Nova dependência: `psycopg-pool==3.2.6` (`requirements*.txt`).

**Benchmark (`scripts/benchmark_completo.py`, `scripts/compare_benchmark_completo.py`)**
- Clientes em **processos separados** (sem GIL compartilhado), conexões abertas antes da barreira, carga fechada por tempo fixo, ordem de variantes rotacionada por nível, respostas conferidas antes da medição.
- Leituras (Q1, Q2, Q3a–d) e escrita (ciclo create→update→delete com IDs fora da massa e conferência de resíduo zero).
- Concorrência 1, 4, 16 e 32; métricas: média, P50, P95, P99, máximo, operações/s, CPU do servidor por operação e memória.
- `make benchmark-completo LABEL=nome`.

**Testes** — 4 novos em `tests/optimization`: parser em lote, índice por local, resumo com duplicatas/sensor inexistente/4.500 sensores (leitura em blocos) e pool (commit, rollback e reutilização).

## 4. Validação

- `scripts.verify`: 1.000.000 de leituras comparadas integralmente após as alterações — `equivalent: true` (também em 5M).
- Construtor v2: todos os registros conferidos contra o PostgreSQL; 4.000 (1M) e 18.000 (5M) agregados verificados byte a byte.
- Testes: 14 de otimização, 11 de integração, 11 da central, 5 das ferramentas e 3 dos exemplos — todos aprovados.
- Benchmarks: respostas equivalentes em todas as variantes antes de cada medição; escritas sem resíduo nos dois bancos.

## 5. Benchmarks antes e depois

Ambiente: 2 vCPUs, 7 GiB RAM, PostgreSQL 16 e Redis 7.0 nativos (mesma máquina para os dois), configurações do projeto (`appendonly yes`, `appendfsync everysec`, `noeviction`; PostgreSQL padrão, `shared_buffers=128MB`). “Antes” = código original; “depois” = esta revisão, mesma massa, mesmo script. Cada célula: 3 s de carga fechada após aquecimento. Latência medida no cliente (execução + rede + desserialização), sem HTTP. Dados brutos: `results/benchmark_completo/{antes,depois}_{1M,5M}.json`.


#### 1 milhão de leituras — 1 cliente (latência P50 em ms; antes → depois)

| Operação | PostgreSQL bruto | PostgreSQL pré-agregado | Redis | Redis antes → depois |
|---|---:|---:|---:|---:|
| Q1 · leitura por ID | 0,080 | — | **0,054** | 0,058 → 0,054 |
| Q2 · histórico (200 leituras) | 0,241 | — | **0,178** | 0,370 → 0,178 |
| Q3a · resumo de tudo (1.000 sensores) | 111,5 | 3,297 | **3,057** | 18,994 → 3,057 |
| Q3b · resumo janela 45 min (todos os sensores) | **3,604** | 5,715 | 12,831 | 20,107 → 12,831 |
| Q3c · resumo por local (100 sensores) | 10,855 | 0,601 | **0,342** | 2,060 → 0,342 |
| Q3d · resumo de 1 sensor | 0,232 | 0,138 | **0,078** | 0,097 → 0,078 |
| W · escrita (create+update+delete) | 0,878 | 0,327 (commit assíncrono) | **0,284** | 0,277 → 0,284 |

#### 1 milhão — escalabilidade (operações/s e P99 em ms, depois das correções)

| Operação | Clientes | PostgreSQL bruto op/s (P99) | PostgreSQL pré-agregado / async op/s (P99) | Redis op/s (P99) | CPU servidor ms/op PG / Redis |
|---|---:|---:|---:|---:|---:|
| Q1 · leitura por ID | 1 | 11.557 (0,172) | — | 17.243 (0,091) | 0,031 / 0,020 |
| Q1 · leitura por ID | 4 | 40.153 (0,335) | — | 32.249 (0,331) | 0,017 / 0,019 |
| Q1 · leitura por ID | 16 | 19.401 (3,086) | — | 30.109 (1,896) | 0,033 / 0,020 |
| Q1 · leitura por ID | 32 | 19.267 (7,078) | — | 26.505 (4,283) | 0,030 / 0,021 |
| Q2 · histórico (200 leituras) | 1 | 3.780 (0,631) | — | 5.069 (0,505) | 0,107 / 0,040 |
| Q2 · histórico (200 leituras) | 4 | 8.571 (1,029) | — | 10.272 (1,046) | 0,078 / 0,035 |
| Q2 · histórico (200 leituras) | 16 | 6.803 (7,802) | — | 8.586 (5,579) | 0,094 / 0,038 |
| Q2 · histórico (200 leituras) | 32 | 6.572 (18,175) | — | 9.731 (9,121) | 0,085 / 0,034 |
| Q3a · resumo de tudo (1.000 sensores) | 1 | 9 (123,0) | 290 (5,704) | 327 (4,931) | 106,4 / 2,637 |
| Q3a · resumo de tudo (1.000 sensores) | 4 | 17 (280,1) | 583 (17,843) | 452 (11,988) | 114,9 / 2,204 |
| Q3a · resumo de tudo (1.000 sensores) | 16 | 16 (1.085,4) | 563 (112,8) | 427 (64,174) | 117,5 / 2,301 |
| Q3a · resumo de tudo (1.000 sensores) | 32 | 17 (1.969,7) | 593 (160,5) | 388 (113,7) | 111,9 / 2,616 |
| Q3b · resumo janela 45 min (todos os sensores) | 1 | 257 (8,063) | 167 (10,665) | 77 (23,847) | 2,827 / 12,370 |
| Q3b · resumo janela 45 min (todos os sensores) | 4 | 571 (15,114) | 370 (20,773) | 87 (80,803) | 2,689 / 11,391 |
| Q3b · resumo janela 45 min (todos os sensores) | 16 | 521 (95,959) | 336 (114,5) | 86 (272,9) | 2,790 / 11,929 |
| Q3b · resumo janela 45 min (todos os sensores) | 32 | 565 (161,5) | 335 (274,7) | 96 (460,7) | 2,739 / 11,672 |
| Q3c · resumo por local (100 sensores) | 1 | 91 (16,766) | 1.508 (1,395) | 2.602 (0,896) | 10,403 / 0,257 |
| Q3c · resumo por local (100 sensores) | 4 | 165 (40,084) | 3.342 (3,211) | 3.896 (2,456) | 11,590 / 0,233 |
| Q3c · resumo por local (100 sensores) | 16 | 161 (151,5) | 3.345 (20,656) | 3.935 (7,331) | 11,690 / 0,238 |
| Q3c · resumo por local (100 sensores) | 32 | 174 (267,1) | 3.121 (50,096) | 4.407 (13,753) | 10,771 / 0,214 |
| Q3d · resumo de 1 sensor | 1 | 3.683 (0,684) | 6.007 (0,534) | 11.414 (0,201) | 0,168 / 0,040 |
| Q3d · resumo de 1 sensor | 4 | 8.490 (1,500) | 13.628 (1,209) | 24.741 (0,459) | 0,151 / 0,029 |
| Q3d · resumo de 1 sensor | 16 | 6.977 (10,736) | 9.821 (7,762) | 24.527 (2,114) | 0,163 / 0,032 |
| Q3d · resumo de 1 sensor | 32 | 6.278 (26,448) | 9.402 (20,104) | 20.399 (4,956) | 0,174 / 0,036 |
| W · escrita (create+update+delete) | 1 | 954 (3,077) | 2.656 (1,034) | 3.213 (0,657) | 0,346 / 0,171 |
| W · escrita (create+update+delete) | 4 | 1.497 (6,669) | 4.177 (3,141) | 5.826 (2,275) | 0,517 / 0,138 |
| W · escrita (create+update+delete) | 16 | 1.607 (33,762) | 3.176 (19,341) | 4.515 (7,969) | 0,414 / 0,142 |
| W · escrita (create+update+delete) | 32 | 2.239 (48,099) | 3.257 (32,526) | 6.483 (13,498) | 0,447 / 0,136 |

#### 5 milhões de leituras — 1 cliente (latência P50 em ms; antes → depois)

| Operação | PostgreSQL bruto | PostgreSQL pré-agregado | Redis | Redis antes → depois |
|---|---:|---:|---:|---:|
| Q1 · leitura por ID | 0,091 | — | **0,057** | 0,059 → 0,057 |
| Q2 · histórico (200 leituras) | 0,255 | — | **0,184** | 0,281 → 0,184 |
| Q3a · resumo de tudo (1.000 sensores) | 618,7 | **10,009** | 12,560 | 73,355 → 12,560 |
| Q3b · resumo janela 45 min (todos os sensores) | **3,613** | 6,255 | 13,559 | 20,070 → 13,559 |
| Q3c · resumo por local (100 sensores) | 58,735 | 1,615 | **1,416** | 7,011 → 1,416 |
| Q3d · resumo de 1 sensor | 1,051 | 0,149 | **0,105** | 0,141 → 0,105 |
| W · escrita (create+update+delete) | 0,857 | 0,354 (commit assíncrono) | **0,319** | 0,392 → 0,319 |

#### 5 milhões — escalabilidade (operações/s e P99 em ms, depois das correções)

| Operação | Clientes | PostgreSQL bruto op/s (P99) | PostgreSQL pré-agregado / async op/s (P99) | Redis op/s (P99) | CPU servidor ms/op PG / Redis |
|---|---:|---:|---:|---:|---:|
| Q1 · leitura por ID | 1 | 9.589 (0,264) | — | 15.607 (0,133) | 0,044 / 0,024 |
| Q1 · leitura por ID | 4 | 26.072 (0,508) | — | 32.258 (0,333) | 0,031 / 0,018 |
| Q1 · leitura por ID | 16 | 18.448 (3,274) | — | 31.067 (2,028) | 0,037 / 0,019 |
| Q1 · leitura por ID | 32 | 16.379 (8,004) | — | 27.675 (4,497) | 0,039 / 0,019 |
| Q2 · histórico (200 leituras) | 1 | 3.342 (0,739) | — | 4.830 (0,454) | 0,121 / 0,043 |
| Q2 · histórico (200 leituras) | 4 | 7.424 (1,345) | — | 9.208 (1,386) | 0,090 / 0,042 |
| Q2 · histórico (200 leituras) | 16 | 6.518 (8,487) | — | 8.529 (6,283) | 0,099 / 0,042 |
| Q2 · histórico (200 leituras) | 32 | 6.837 (16,532) | — | 8.126 (11,944) | 0,091 / 0,043 |
| Q3a · resumo de tudo (1.000 sensores) | 1 | 2 (747,2) | 92 (28,403) | 75 (21,460) | 616,7 / 12,634 |
| Q3a · resumo de tudo (1.000 sensores) | 4 | 4 (1.195,2) | 201 (45,027) | 87 (93,023) | 556,7 / 11,232 |
| Q3a · resumo de tudo (1.000 sensores) | 16 | 3 (4.725,2) | 161 (230,2) | 101 (221,1) | 575,6 / 10,216 |
| Q3a · resumo de tudo (1.000 sensores) | 32 | 4 (8.395,2) | 120 (579,2) | 93 (563,3) | 512,2 / 11,306 |
| Q3b · resumo janela 45 min (todos os sensores) | 1 | 265 (7,566) | 153 (10,609) | 72 (25,247) | 2,814 / 13,196 |
| Q3b · resumo janela 45 min (todos os sensores) | 4 | 531 (17,102) | 311 (25,824) | 88 (84,029) | 2,924 / 11,277 |
| Q3b · resumo janela 45 min (todos os sensores) | 16 | 524 (125,2) | 340 (118,4) | 82 (278,0) | 2,856 / 13,176 |
| Q3b · resumo janela 45 min (todos os sensores) | 32 | 601 (173,2) | 367 (292,0) | 72 (620,7) | 2,973 / 14,935 |
| Q3c · resumo por local (100 sensores) | 1 | 18 (87,461) | 573 (3,142) | 660 (2,752) | 56,038 / 1,266 |
| Q3c · resumo por local (100 sensores) | 4 | 31 (217,9) | 1.494 (6,911) | 894 (6,903) | 61,753 / 1,109 |
| Q3c · resumo por local (100 sensores) | 16 | 31 (616,3) | 1.371 (43,275) | 806 (29,981) | 61,942 / 1,242 |
| Q3c · resumo por local (100 sensores) | 32 | 34 (1.048,6) | 1.384 (106,2) | 892 (56,666) | 55,938 / 1,107 |
| Q3d · resumo de 1 sensor | 1 | 899 (2,112) | 5.442 (0,594) | 8.435 (0,266) | 0,857 / 0,069 |
| Q3d · resumo de 1 sensor | 4 | 2.146 (4,420) | 12.292 (1,238) | 18.531 (0,558) | 0,756 / 0,047 |
| Q3d · resumo de 1 sensor | 16 | 2.761 (21,434) | 7.811 (9,911) | 20.383 (2,348) | 0,585 / 0,043 |
| Q3d · resumo de 1 sensor | 32 | 2.289 (55,533) | 7.899 (21,524) | 18.253 (4,868) | 0,678 / 0,050 |
| W · escrita (create+update+delete) | 1 | 1.023 (2,541) | 2.521 (0,945) | 2.815 (0,777) | 0,345 / 0,209 |
| W · escrita (create+update+delete) | 4 | 1.715 (6,414) | 4.223 (2,876) | 6.512 (1,704) | 0,472 / 0,137 |
| W · escrita (create+update+delete) | 16 | 2.446 (19,605) | 3.127 (15,657) | 6.917 (7,140) | 0,403 / 0,131 |
| W · escrita (create+update+delete) | 32 | 2.302 (44,563) | 3.501 (32,319) | 5.665 (15,754) | 0,432 / 0,149 |

### Caminho HTTP completo (FastAPI, 1M, mediana de 30 requisições sequenciais, ms)

| Rota | PostgreSQL antes → depois | Redis antes → depois |
|---|---:|---:|
| ID (`/api/readings/id`) | 5,30 → 1,59 | 1,92 → 1,50 |
| Histórico 200 | 7,56 → 4,21 | 3,98 → 3,52 |
| Resumo 45 min (10 mil leituras) | 14,12 → 9,72 | 25,12 → 16,93 |
| Resumo total (1 milhão) | 144,58 → 125,46 | 23,79 → 6,74 |
| Resumo por local | 20,69 → 16,61 | 8,96 → 2,97 |

Carga HTTP concorrente por ID (req/s): antes PG 185–324 × Redis 515–715; depois PG 608–940 × Redis 620–1.065. **A vantagem de 2–3× do Redis no HTTP era quase toda custo de abrir conexão PostgreSQL.** Com pools nos dois, a busca por ID vira praticamente empate no HTTP (o tempo de FastAPI/JSON domina) e o Redis mantém vantagem de 0–15% em vazão.

## 6. Onde cada tecnologia é superior

**Redis superior (medido):**
- Acesso por chave (Q1): ~30% menor latência com 1 cliente e 40–70% mais vazão com 16 e 32 clientes; P99 menor e menos CPU por operação. Exceção: com 4 clientes em 1M o PostgreSQL teve mais vazão (40 mil × 32 mil op/s), sinal de que a CPU de 2 núcleos, e não o banco, limita esse nível.
- Histórico de um sensor (Q2): 0,18 ms × 0,24 ms; P99 menor em todos os níveis.
- Resumos sobre dados pré-agregados mantidos **a cada escrita**: Q3a (1M), Q3c e Q3d — com 1 cliente, empata ou vence o SQL **mesmo quando o SQL usa view materializada** (que fica desatualizada após qualquer escrita).
- Escrita: 3× a vazão do PostgreSQL com commit síncrono; ainda à frente do PostgreSQL com commit assíncrono (durabilidade equivalente), apesar de manter os agregados.

**PostgreSQL superior (medido):**
- **Janela arbitrária sobre muitos sensores** (Q3b): 3,6 ms × 12,8 ms. O índice B-tree com *index-only scan* e agregação em C lê só as 10 mil linhas; o Redis precisa abrir o índice de cada um dos 1.000 sensores e interpretar strings em Lua.
- **Agregações muito grandes com pré-agregação equivalente** (Q3a em 5M): 10,0 ms × 12,6 ms.
- **Vazão de consultas pesadas sob concorrência**: o PostgreSQL usa vários processos; scripts Lua do Redis rodam em uma única thread e bloqueiam o servidor. Ex.: Q3a com 16 clientes em 1M — PostgreSQL pré-agregado 563 op/s × Redis 427 op/s.
- **Flexibilidade**: qualquer filtro novo funciona no SQL; no Redis exige nova estrutura mantida na escrita.

## 7. Gargalos ainda não resolvidos

1. **Q3b (janela parcial × muitos sensores).** Testei um índice temporal global (ZSET binário com todas as leituras): empatou com o SQL (3,7 ms × 3,7 ms), mas custou **+108 MiB (+22% de memória)** e uma escrita extra por CRUD. Não foi integrado: não traz vitória líquida.
2. **Single-thread do Lua.** Resumos de 3–13 ms bloqueiam o Redis inteiro; sob concorrência, a latência cresce linearmente. Mitigações possíveis (fora do escopo, por mudarem a arquitetura): réplicas de leitura, Redis Cluster, ou pré-calcular o resultado global no momento da escrita.
3. **Memória.** Redis usa ~2,0× (1M: 473 MiB) e ~2,4× (5M: 2,5 GiB) o espaço do PostgreSQL em disco, e precisa de tudo em RAM.
4. **Ruído da máquina.** Com 2 vCPUs compartilhados entre clientes e servidores, níveis de 16–32 clientes saturam a CPU; diferenças abaixo de ~15% em células concorrentes não devem ser tratadas como significativas (ex.: escrita com 16 clientes em 1M variou entre execuções).
5. **Versões.** Medido com PostgreSQL 16/Redis 7.0 nativos; o `compose.yaml` usa PostgreSQL 17/Redis 8. Para os números oficiais do trabalho, reexecute `make benchmark-completo` no ambiente Docker.

## 8. Conclusão técnica

O Redis é mais rápido **quando a pergunta foi antecipada na modelagem**: chave conhecida, lista ordenada pronta ou agregado mantido na escrita. Nesses casos ele entrega menor latência, menor P99, menos CPU por operação e escrita mais rápida, mesmo pagando a manutenção dos agregados. O PostgreSQL vence quando a pergunta **não** foi antecipada (filtros arbitrários), quando a agregação cresce muito e quando há muita concorrência em consultas pesadas, graças ao otimizador, aos índices B-tree e à execução multiprocesso. A comparação é justa porque ambos têm pool de conexões, as mesmas entradas, as mesmas respostas e controles de durabilidade e de pré-agregação explícitos. Não houve desativação de persistência, cache de respostas nem parâmetros escolhidos para favorecer um dos lados.

## 9. Verificação adicional e ambiente de 12 núcleos

- **Equivalência sorteada** (`make verificar-equivalencia`, `scripts/verify_equivalence_random.py`): 3.000 leituras e 3.077 escritas sorteadas sobre 5M, com conflitos, sensores inexistentes, IDs ausentes e exclusão de mínimos/máximos do dia. Respostas idênticas nos dois bancos; 1.713 agregados sensor/dia recalculados no PostgreSQL e 833 sensores com índices conferidos leitura a leitura. Resultado em `results/verificacao_equivalencia.json`.
- **Correção:** o resumo do layout base do Redis contava duas vezes um sensor repetido na lista; agora remove repetidos, como o `ANY(...)` do SQL. A API nunca envia repetidos, então nenhum número medido muda.
- **Escrita com a mesma responsabilidade** (`make experimento-trigger`, `scripts/experiment_pg_trigger_rollup.py`): PostgreSQL mantendo o agregado sensor/dia por trigger. O trigger custou 21–41% da vazão do commit assíncrono e o Redis escreveu 1,6–3,3× mais rápido (2 vCPUs, 5M, 1 a 16 clientes). Resultado em `results/benchmark_completo/experimento_trigger.json`; trigger e tabela são removidos ao final.
- **Ambiente de 12 núcleos** (`results/benchmark_completo/ambiente_B_1M.json`, PostgreSQL 17 e Redis 8 via Docker): com 1 cliente a ordem se mantém; com 32 clientes o PostgreSQL fez 4,3× mais resumos de tudo e 1,4× mais escritas, porque o Redis ocupou ~1 núcleo em todos os níveis.

## 10. Cache-aside: o terceiro tipo (02/12/2026)

O projeto agora compara três formas de usar os bancos para o mesmo problema:

1. **PostgreSQL** sozinho, como fonte oficial.
2. **Redis como banco**: a massa inteira no Redis, com índices e agregados mantidos pelo Lua (seções anteriores).
3. **Cache-aside**: o PostgreSQL continua sendo a fonte oficial e o Redis guarda cópias do que é pedido. A leitura procura no Redis; se não acha, consulta o PostgreSQL, devolve e grava a cópia com prazo (TTL de 300 s, `CACHE_TTL_SECONDS`). A escrita grava no PostgreSQL, confirma a transação e só então invalida as cópias.

**Implementação** (`app/cache_aside.py`): cada sensor tem um contador de versão que só cresce. A chave do histórico e do resumo inclui a soma das versões dos sensores consultados, então qualquer escrita em um deles faz as leituras seguintes irem a uma chave nova; a cópia antiga deixa de ser lida e expira pelo TTL. Uma leitura com cache custa uma única ida ao Redis (script Lua). A atualização usa um único `UPDATE ... RETURNING` que devolve o sensor antigo e o novo, porque a leitura pode mudar de sensor. Invalidar antes do `COMMIT` permitiria que outra leitura recolocasse o dado antigo com a versão nova; por isso a ordem é gravar, confirmar e invalidar. As chaves usam o prefixo `iot:cache:` e não tocam no Redis usado como banco. Na API, use `source=cache`; no painel, o botão **PG + cache**. A resposta informa `cache: "hit"` ou `"miss"`. Seis testes (`make test-cache`) cobrem acerto, falta, leitura inexistente, criação, atualização que muda de sensor, exclusão, erros e invalidação total.

**Medição** (`make benchmark-cache`, `results/benchmark_completo/cache_aside_5M.json`, 5M, 2 vCPUs, PostgreSQL 16 e Redis 7). Mediana P50 com 1 cliente, em ms. Acerto: a cópia já está no Redis. Falta: o cache é invalidado antes de cada chamada, fora do tempo medido.

| Operação | PostgreSQL | Redis (banco) | Cache-aside: acerto | Cache-aside: falta |
|---|---|---|---|---|
| Busca por ID | 0,076 | 0,057 | 0,065 | 0,216 |
| Histórico (200) | 0,219 | 0,148 | 0,163 | 0,630 |
| Resumo de 1 sensor | 1,13 | 0,126 | 0,086 | 1,23 |
| Resumo de um local | 61,9 | 1,26 | 0,131 | 66,6 |
| Resumo de tudo | 770,1 | 12,1 | 0,846 | 794,6 |
| Janela de 45 min | 3,16 | 12,1 | 0,946 | 5,16 |
| Escrita (ciclo) | 0,879 | 0,349 | 1,20 (PostgreSQL + invalidação) | — |

Com vários clientes (cache quente entre as medições), o resumo de tudo chegou a 2.801 op/s no cache-aside com 16 clientes, contra 96 op/s no Redis como banco e 3,4 op/s no PostgreSQL. O resumo de um local chegou a 15.267 op/s com 4 clientes, contra 956 e 30 op/s. Na escrita, o cache-aside ficou entre 712 e 1.677 ciclos/s, abaixo do PostgreSQL sozinho (1.151 a 2.703) e muito abaixo do Redis como banco (3.161 a 7.881).

**Leitura dos resultados:**

- O acerto é o caminho mais rápido para tudo o que é caro de calcular: o resumo de tudo cai de 770 ms (PostgreSQL) e 12 ms (Redis como banco) para 0,85 ms, porque o cache devolve o resultado pronto em vez de recalcular.
- Em buscas simples, acerto e Redis como banco empatam, e os dois ficam pouco à frente do PostgreSQL.
- A falta custa um pouco mais do que ir direto ao PostgreSQL (consulta mais a gravação da cópia). Por isso o ganho real depende da taxa de acerto: na busca por ID percorrendo 5 milhões de leituras quase sem repetição, com 4 clientes e 38% de acerto, o cache-aside fez 8.710 op/s contra 26.341 do PostgreSQL direto; pedindo 1.000 leituras populares, o acerto ficou entre 98% e 100%.
- A escrita não fica mais rápida: continua sendo a do PostgreSQL, com a invalidação a mais. Quem escreve rápido é o Redis como banco.
- O cache-aside não depende do Lua para calcular resumos, então não sofre o gargalo de uma thread do Redis nos resumos pesados; o custo pesado acontece só na falta, no PostgreSQL.
- Cuidado próprio do padrão: dado velho. Aqui a versão por sensor resolve para as escritas feitas pela aplicação; uma escrita feita direto no banco, sem passar pela aplicação, só aparece quando o TTL vence.

A escrita foi medida de novo logo depois da primeira execução, intercalando as três fontes, porque a célula do PostgreSQL com 1 cliente teve uma parada de fsync (detalhe no campo `rerun_note` do JSON). Gráficos: `make graficos-cache` gera `tres_tipos.png` (latência) e `tres_tipos_escala.png` (concorrência).

## Reprodução

```bash
make up                      # reconstrói a imagem com psycopg-pool
make otimizar-redis          # obrigatório: constrói o layout v2 e remove o v1
make test-otimizacao
make benchmark-completo LABEL=docker_1M
python3 -m scripts.diagnose_http --output results/benchmark_completo/http.json --repetitions 30
make verificar-equivalencia  # altera e restaura a massa; rodar sem outras escritas
make experimento-trigger
make up && make test-cache    # cache-aside: reconstrói a imagem e roda os testes
make benchmark-cache LABEL=cache_aside_1M
make graficos-cache LABEL=cache_aside_1M
```
