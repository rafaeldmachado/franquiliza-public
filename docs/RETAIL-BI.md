# Gestão de varejo

A interface em `/gestao` organiza os indicadores por assunto e usa o BFF autenticado. A loja selecionada continua sendo o filtro inicial. A visão geral permite escolher **Lojas autorizadas desta rede** e abrir cada loja na comparação; nunca reúne negócios de tenants diferentes.

## Visões e acesso padrão

| Função | Visões |
| --- | --- |
| Proprietário | Todas; custos, margens e identificação de clientes |
| Financeiro | Vendas/equipe, capital de giro, caixa, contas a receber/pagar; custos e margens |
| Gerente | Vendas/equipe, estoque, clientes e previsão; sem caixa, títulos, capital de giro, custos ou margens |
| Coordenação | Vendas/equipe |
| Vendedor | Somente suas vendas, mediante vínculo explícito entre usuário e representante ERP |
| Operações | Estoque e disponibilidade; sem valores de venda ou custos |
| Compras | Estoque, compras, previsão em unidades e custos; sem receita ou margem da loja |
| Marketing | Clientes, segmentos e consentimento; sem financeiro |

Permissões adicionais são concessões explícitas do proprietário. As concessões são combinadas entre vínculos aplicáveis e limitadas ao módulo contratado. O BFF consulta esses vínculos em cada requisição; ocultar navegação não é a barreira de segurança. O catálogo retorna apenas assuntos e capacidades autorizados.

## Assuntos e medidas

| Assunto | Conteúdo |
| --- | --- |
| Visão geral | Resumo pertinente à função, prioridades de estoque/financeiro e atalhos autorizados |
| Vendas | Receita e comparação com período anterior, atendimentos, ticket, PA com unidade comum, cadastro, cancelamentos, margem autorizada, meta mensal, evolução diária/acumulada, ritmo intradiário, comparação mensal e Tabelão |
| Equipe de vendas | Representantes, receita, atendimentos, ticket, PA, identificação de clientes e evolução diária; escopo próprio para vendedores |
| Estoque | Físico, reservas, disponível, trânsito, mínimo, negativos, cobertura observada, data/local do saldo, custo referencial autorizado e idade estimada sob hipótese FIFO |
| Clientes | Primeira compra conhecida, recorrentes, coortes, dias distintos com compra, recência, intervalo mediano, representantes na última visita, consentimento e prioridade explicável |
| Compras | Pedidos e entradas físicas separados; valores apenas para quem pode consultar custos |
| Previsão | Receita ou demanda por unidade, baselines semanais, validação temporal, MAE/WAPE e envelope empírico de erro |
| Capital de giro | Caixa + saldos a receber − saldos a pagar; trajetória contratual e calendário de compromissos |
| Caixa | Menor saldo projetado em sete dias, movimentos efetivos e saldos escriturados por conta |
| Contas a receber | Saldo explícito, vencidos, faixas de atraso e agenda informada de cartões separada dos títulos |
| Contas a pagar | Saldo explícito, vencidos, faixas de atraso e documentos |
| Marketing | Base conhecida, recompra, consentimentos e segmentos; atribuição indisponível sem seus eventos |

Classificações e variantes vêm dos produtos do ERP. A análise de sortimento em Vendas/Estoque aceita dimensões como categoria, marca, material ou qualquer outra chave importada. Não existem pressupostos de tamanho, coleção, gênero ou indústria no núcleo.

### Definições que afetam decisões

- **Receita:** política explícita da loja em `Store.settings.bi_revenue_basis`, com `legacy_bi_net` como padrão do piloto: `valorLiquido − valorAdiantamento`. Preserva a troca externa descrita pelo operador. `commercial_net` é a alternativa comercial. Essa medida operacional não substitui uma apuração fiscal. A margem comercial utiliza valor comercial completo menos custo conhecido, sem descontar novamente o crédito de troca.
- **Cancelamento:** o pedido permanece rastreável, é contado separadamente e sai da receita/atendimentos. Devolução, entrada de estoque e crédito continuam fatos distintos; não há compensação fiscal presumida.
- **Quantidades:** PA e preço médio contam unidades comerciais de SKU: PC, CJ, PAR, CX e KIT são embalagens/unidades de venda, sem converter seu conteúdo em peças físicas. Misturas com KG/H continuam incompatíveis. A política de unidades contáveis é explícita no contrato analítico. Estoque, sortimento e previsão separam UN, KG, H etc.; não há conversão implícita.
- **Estoque:** o último saldo disponível até a data escolhida é materializado pelo ERP no núcleo e copiado para análise; saldo atual não preenche retrospectivamente uma data sem evidência. Reservas históricas desconhecidas permanecem desconhecidas. Cobertura usa vendas observadas do período. Idade FIFO é uma hipótese sobre recebimentos identificados, não rastreabilidade contábil; evidência insuficiente impede a idade completa.
- **Títulos:** principal, baixas, saldo devedor explícito e agenda de parcelas são distintos. Cartão D+30×n, débito ou Pix usam a data informada pelo ERP; não se inventam calendários a partir do nome do meio. A agenda esperada não é somada outra vez ao recebível. Baixa por crédito/renegociação não é automaticamente dinheiro em banco.
- **Caixa:** importações bancárias têm precedência sobre movimentos ERP, evitando somar duas observações do mesmo caixa. Versões do mesmo identificador externo por conta são deduplicadas. Isso não substitui conciliação: contas não importadas e períodos fora da cobertura não são inferidos. Sem saldo conciliado não existe saldo inicial zero fictício.
- **Datas financeiras:** vencimentos são filtrados pelo período; saldo de títulos é o último estado importado, não um saldo histórico fechado. Capital de giro usa caixa escriturado e saldos residuais explícitos. O estoque a custo referencial é uma medida adicional.
- **Clientes:** identidade qualificada pela origem, sem união por nome entre ERPs/lojas. Duas compras no mesmo dia são uma visita. Intervalo usa mediana individual, sinaliza uma única observação e recorre à mediana da base quando necessário. Prioridade é regra de revisão com consentimento, não probabilidade de conversão. Não dispara contatos.
- **Valores ausentes:** não viram zero. Totais incompletos, custos desconhecidos e comparações sem série completa aparecem indisponíveis. Um zero financeiro por ausência de títulos exige evidência de ciclo completo da origem.

### Consolidação

Cada loja passa pela autorização, vínculo de representante e seleção de origem separadamente. Totais financeiros incluem apenas lojas onde o usuário possui a permissão financeira correspondente. A tabela não recebe esses valores nas demais lojas. Falha/ambiguidade em uma loja elegível impede apresentar um total completo para aquele indicador; a cobertura é explícita.

Apenas fatos aditivos são somados. Ticket consolidado é receita total dividida por atendimentos totais; taxas e PA não são somados. Clientes e SKUs são identificados como observações **por loja**, sem deduplicação global. Bases de receita diferentes impedem somar receita e ticket até padronizar a política. A moeda permanece única por consulta.

Múltiplas conexões ERP de uma loja exigem seleção para evitar duplicar os mesmos fatos. Um administrador pode salvar a origem principal na interface; isso permite consultar essa loja na consolidação. Não há combinação automática de ERPs.

## Arquitetura e contrato

```mermaid
flowchart LR
    ERP[ERPs: webhook + reconciliação] --> PG[(PostgreSQL canônico)]
    PG -->|extração consistente por tenant/loja| Build[Escritor único: CSV em lotes]
    Build -->|publicação atômica| Duck[(DuckDB privado por loja)]
    UI[Interface por assunto] -->|sessão + filtro de loja| BFF[BFF: autorização atual e origem]
    BFF -->|escopo permitido + chave interna| Query[Consultas fixas e limitadas]
    Query --> Duck
    Query -->|valores exatos + cobertura| BFF
    BFF --> UI
```

O modelo canônico permanece o de [DATA-MODEL.md](DATA-MODEL.md): `Product`, `Party`, `Document`, `DocumentLine`, `InventoryBalance`, `Obligation`, `Payment`, `PaymentComponent`, `Settlement` e `FinanceEntry`, sempre qualificados por tenant/loja/origem. Não é necessária migração de esquema. As projeções analíticas são reconstruíveis e não são uma nova fonte transacional.

- `GET /api/v1/stores/{store}/bi/catalog`: assuntos, capacidades e metadados seguros das origens.
- `GET /api/v1/stores/{store}/bi/{topic}`: datas obrigatórias; moeda, origem, busca de tabela, dimensão, unidade/horizonte e paginação limitados.
- `GET /api/v1/stores/{store}/bi/portfolio`: visão geral consolidada, até 50 lojas autorizadas da mesma rede.
- `PUT /api/v1/stores/{store}/bi/primary-source`: origem principal validada e auditada; exige `connections:write`.
- `POST /report`: contrato interno, protegido por chave; recebe somente o escopo calculado pelo BFF. Não é um endpoint público nem aceita SQL.

Valores `Decimal` de dinheiro/quantidade são strings JSON; a interface converte apenas para apresentação. Buscas e filtros são vinculados pelo driver. Não existe endpoint de SQL arbitrário. Respostas BFF usam `Cache-Control: private, no-store`. A seleção de representantes próprios é consultada no PostgreSQL a cada requisição, sem depender da idade do DuckDB; ausência de vínculo retorna nenhum pedido. A base privada copia os campos de contato necessários à ficha e à busca de CRM; documentos/contatos/nomes só saem nos campos autorizados por `bi_customer_identity:read`. Documentos fiscais completos e credenciais não são copiados. Histórico de abordagens exige identidade; escritores exigem também `bi_customers:write`.

### Limites e operação

| Controle | Configuração |
| --- | --- |
| Atualização | Loop de 180 s; atualização da origem é exibida separadamente da reconstrução do arquivo |
| Extração | PostgreSQL read-only/repeatable-read, cursor de 500 linhas, timeout de 30 s por comando |
| Terceiros | Somente os terceiros referenciados por pedidos, títulos e contatos de CRM da loja. O cadastro completo da rede (1,29 milhão de terceiros Varejonline em produção) não entra no snapshot |
| Orçamento | `ANALYTICS_MAX_SOURCE_ROWS`, padrão 2 milhões de linhas somando as tabelas da loja; exceder recusa a geração inteira |
| Memória/CPU | 128 MB e uma thread por conexão DuckDB; um escritor e até dois leitores por processo |
| Concorrência | Construção fora do bloqueio de leitura; troca atômica aguarda leitores da mesma loja; lojas diferentes podem ser consultadas em paralelo |
| Consulta | Interrupção após 5 s; espera por vaga de leitor até 2 s; BFF usa pool HTTP limitado |
| Rede consolidada | Fan-out máximo de duas consultas simultâneas; até 50 lojas e prazo de 15 s para o fan-out analítico; pendências viram lacunas explícitas |
| Resultados | Página padrão 50/máximo 100, offset até 10 mil; ordenação da página claramente identificada na interface |
| Arquivos | Diretório 0700, snapshots/temporários 0600, caminho derivado de hash de tenant/loja, acesso externo do DuckDB desabilitado nas consultas |
| Falhas | Geração anterior preservada com sua data original; erro de uma loja não interrompe as demais atualizações |

O deployment existente usa **um processo analítico por volume**. Escalar réplicas exige volumes independentes ou um serviço escritor separado; não compartilhe o arquivo entre múltiplos escritores. A memória configurada por conexão não é um limite completo do processo. O volume também retém a geração anterior enquanto a nova é construída; monitore uso de disco e orçamento de extração antes de ampliar clientes.

A escolha de conexões independentes e escritor controlado segue as [restrições de concorrência do DuckDB](https://duckdb.org/docs/stable/connect/concurrency). A carga usa [COPY/CSV](https://duckdb.org/docs/stable/sql/statements/copy), sem adicionar pandas/Arrow nem reconstruir dados a cada leitura.

### Atendimentos por semana

Em **Vendas**, o gráfico **Atendimentos por semana** acompanha os pedidos válidos agrupados a partir da segunda-feira. **Por hora** é a medida inicial e divide a contagem pelas horas de funcionamento cobertas pelo período. **Total semanal** mostra a contagem de pedidos. A semana atual inclui o horário decorrido de hoje até o momento da consulta, limitado à abertura e ao fechamento no fuso da loja. Em períodos históricos, o último dia selecionado conta até o fechamento.

Em **Configurações da loja**, ajuste **Horários por dia da semana** para definir uma faixa própria ou fechar um dia. **Horário padrão** usa **Abertura para indicadores** e **Fechamento para indicadores**, ou uma faixa diária publicada em horas inteiras, como `10:00–22:00`.

**Exceções por data** substitui o horário daquele dia. Escolha **Fechado** ou informe uma faixa de abertura e fechamento. Para funcionar até meia-noite em 23/12, informe a data completa e use `24:00` no fechamento. Os horários usam o fuso da loja e os dias fechados somam zero horas. Se faltarem horários para calcular uma semana, o painel mantém a contagem em **Total semanal**.

### Fechamento mensal de vendas

**Mês até agora e previsão de fechamento** projeta a receita acumulada para cada dia restante. **Ano anterior ajustado** parte do mês equivalente do ano anterior. Pondera o padrão por dia da semana e faixa do mês, ajusta o nível pela variação de vendas das oito semanas recentes em relação à mesma janela um ano antes e aprende o efeito de eventos configurados em relação a dias próximos equivalentes. No dia em aberto, combina a estimativa sazonal com o ritmo intradiário observado. Em dias de evento, usa a estimativa do calendário e respeita o valor já realizado. Nos dias restantes, a curva também incorpora picos e quedas que apareceram perto da mesma data nos dois anos anteriores, após o ajuste por dia da semana. Uma parte da previsão diária usa o mesmo dia da semana mais próximo do ano anterior, suavizado pelas semanas vizinhas. Feriados e eventos configurados mantêm suas estimativas próprias. A redistribuição mantém o valor de fechamento. Em consultas históricas, a curva parte do realizado do dia selecionado.

A previsão usa a data de corte e a medida de receita da loja. A inferência sazonal exige carga de vendas íntegra, um mês comparável conhecido e janelas recentes suficientes. Quando falta evidência, a série **Previsão por dia da semana** usa o baseline semanal. O calendário é configurado por marca ou loja. [Configuração e exemplo](CATALOG-CONFIGURATION.md#calendário-da-previsão-de-vendas).

No teste histórico de Loja Demo, cinco datas de corte por mês de junho a novembro de 2026 produziram 30 previsões. O erro ponderado de fechamento caiu de 11,6% para 8,1%. Ao longo da curva acumulada, em 465 pontos antes do fechamento, caiu de 10,7% para 8,0%. O teste usa os lançamentos finais com a data das vendas e pode superestimar a qualidade frente a atrasos de lançamento.

### Previsão

Compara baseline semanal ingênuo e média das últimas oito observações do mesmo dia da semana. Exige ciclo de vendas sem quarentena, datas válidas, 84 dias de extensão e pelo menos 28 dias com vendas conhecidas. Usa somente dias fechados, limitados pelo sucesso da carga; ausências dentro do histórico conhecido contam como zero. Seleciona por MAE em 28 origens temporais; expõe MAE/WAPE e um envelope pelo percentil 80 dos erros absolutos observados. Não é um intervalo calibrado de cobertura futura, tampouco incorpora promoções, clima, feriados ou rupturas. Essa avaliação segue os princípios de [validação temporal de previsões](https://otexts.com/fpp3/tscv.html).

## Auditoria do Grafana

Foram exportadas as configurações atuais dos seis dashboards indicados pelo operador, pelo navegador autenticado, sem extrair resultados comerciais. O [inventário sanitizado](../backend/tests/fixtures/grafana_dashboard_audit.json) registra 72 painéis, versões, UIDs e hashes de consulta. Os JSONs originais, variáveis atuais e SQL privado não estão no repositório.

| Dashboard | Painéis | Continuidade nesta implementação |
| --- | ---: | --- |
| Vendas | 32 | Vendas, equipe, clientes e previsão; pacing, comparações mensais, detalhes e metas |
| Working Capital | 1 | Trajetória contratual e posição de caixa com evidência bancária datada |
| Tabelão | 21 | Vendas detalhadas, disponibilidade, sortimento e idade FIFO estimada |
| aaaaa | 4 | Desempenho de sortimento por classificações/variantes genéricas |
| Milon · Recorrência e prioridade de clientes | 4 | Clientes/coortes, intervalos e prioridade com consentimento; heurística sem falsa probabilidade |
| Vendedoras | 10 | Equipe e visão própria, ticket/PA/cadastro e evolução |

Isso é continuidade dos casos de decisão, não reprodução de cada painel/pivot legado. Histogramas específicos, matrizes mensais largas e a antiga probabilidade suavizada de recompra não são copiados. O serviço Grafana existente não é modificado nem recebe credenciais amplas do banco; os novos consumidores devem usar o BFF com sua identidade autorizada. Paridade numérica de produção depende de conciliar dados ERP reais após a aprovação da aplicação.

## Verificação e limites de entrega

Os testes de integração usam PostgreSQL descartável e a extração real para DuckDB: todos os assuntos, exatidão decimal/troca externa, cancelamentos, unidades, saldo desconhecido, ausência de caixa inventado, deduplicação bancária, vínculo próprio alterado sem reconstrução, permissões/módulo, isolamento, consolidação com lacunas/bases diferentes, atualização concorrente e preservação da geração anterior. Há consulta de escala com 100 mil pedidos sintéticos e backtests sem informação futura. Build, tipos e interações desktop/mobile são verificados separadamente.

O preview autenticado recebe uma origem **Demonstração — dados fictícios**, pausada e sem credenciais, com produtos de várias categorias/unidades e histórico sintético. Não agenda chamadas ERP, não serve como fallback de lojas reais e recusa execução fora de preview com autenticação real. A API de seed não é exposta.

Continuam indisponíveis sem novos dados/fluxos: CAC/ROAS/conversão atribuída, campanhas e atribuição causal, saldo de todas as contas sem importação/conciliação, valorização contábil FIFO, ciclo tipado completo do crédito de troca, lucro fiscal fechado e otimização de compras. Esses limites aparecem como dados necessários; não há números demonstrativos no fluxo de produção.

### Validação anterior, antes da fixture real — 2026-11-18

- Backend completo: **154 testes aprovados**, PostgreSQL 17 descartável e DuckDB 1.5.6; aviso preexistente de depreciação do TestClient/httpx.
- Frontend: três testes existentes, build otimizado e TypeScript aprovados; revisão dos componentes por hooks, autorização, estados de erro, controles Arc e limites de renderização.
- Consulta quente de vendas com **100.002 pedidos sintéticos: 83,1 ms** nesta máquina. Mede a consulta DuckDB, sem extração PostgreSQL/rede; não é capacidade de produção nem benchmark de toda a ingestão.
- Navegador isolado, fluxo real UI → BFF → serviço privado → DuckDB: filtro inicial de uma loja, consolidação de duas lojas, drill-down que preserva datas e restaura escopo de loja, Vendas, drawer de critérios, previsão de 90 dias e mudança para KG, persistência dos filtros na URL, recarga com papel gerente e bloqueio de link direto para Caixa.
- Viewports 1440×1000 e 390×844: árvore acessível, controles, limites do documento e tabelas com rolagem interna verificados; largura do documento igual à viewport. Nenhum erro de execução da aplicação. A captura de screenshot do CLI falhou por erro de validação da ferramenta; a verificação registrada é de interação/DOM, sem afirmar revisão por imagem.

Não houve merge, ativação de produção, mudança no Grafana existente ou acesso a resultados financeiros reais nesta verificação.


## Fixture real e preservação dos dashboards

A revisão usa fatos reais mascarados (private fixtures, omitted from this snapshot), detalhe de 18/09–18/11/2026 com contexto histórico. Consulte [pesquisa visual e matriz completa de painéis](BI-DESIGN.md). O preview exibe origem e relógio congelado; não apresenta essa base como sincronização ERP atual. Não foram inventadas abordagens para preencher o histórico vazio exportado.

Vendas preserva intradiário, três gauges, previsão mensal, resultados/cadastros por vendedor, composição bruta, recebíveis por prazo, preço/ticket/PA e histogramas. Coleção/estação e coleção/ano são projeções opcionais das classificações importadas. Gráficos mantêm lacunas de realizado/projeção; tabelas de dados permitem verificar os valores.

Capital de giro acrescenta a trajetória contratual do New panel: cartões entre emissão e liquidação prevista, pagamentos entre emissão e vencimento e movimento bancário acumulado. Não é reconstrução do saldo devedor ou bancário; a posição operacional com saldos explícitos continua separada. A extração original não inclui estoque; o suplemento pi-server abaixo acrescenta posições físicas. Saldos devedores explícitos ausentes continuam desconhecidos.

## Relacionamento compartilhado

A visão Clientes contém Fila para contato, Próximas ações, Buscar cliente, Histórico e Retorno às compras. Usa dias distintos, medianas de intervalo, seis cortes mensais de treino e taxa histórica suavizada por coorte; mantém responsável ativo ou redistribui por hash estável. Dimensões de perfil vêm de `Store.settings.bi_customer_profile_dimensions`, sem colunas setoriais no núcleo. A fixture configura gênero/tamanho porque esses atributos existem na origem.

- `POST /api/v1/stores/{store}/bi/customers/contacts`: abordagem idempotente, com canal/resultado/ação/data/nota e referências qualificadas.
- `POST /api/v1/stores/{store}/bi/customers/contacts/{contact}/revisions`: nova versão, exige `previous_event_id`; anulação exige motivo. O original permanece em `events`.
- A consulta Clientes aceita `customer_view`, `customer_channel`, `customer_seller`, `cooldown`, `contact_pause` e `include_revisions`, todos limitados. A UI abre a fila WhatsApp com pausas de 30 dias após compra e 14 após abordagem.

Pausas e opt-out são comuns à equipe; agenda mantém retornos combinados. O BFF fornece a projeção atual de contatos por requisição, sem aguardar o snapshot. A interface não envia mensagens. Consumo financeiro continua restrito a proprietário/Financeiro; histórico de contato exige identidade. Concessões adicionais de CRM a vendedor preservam o vínculo ERP e escopo próprio.

Resultados mostram associação à última abordagem real anterior ao pedido, no máximo 30 dias antes, uma vez por pedido. Uma abordagem posterior fora do período do relatório impede a anterior de reclamar a mesma venda. Sem horário da venda, exige dia posterior; compra relatada não vira venda. Taxas de retorno em 30/60/90 dias só incluem coortes maduras e não afirmam causalidade. O valor de relacionamento usa `valorLiquido` para manter a definição Milon; receita ajustada aparece separadamente.

O envio ao serviço privado limita-se a 10.000 projeções de clientes e 5.000 eventos por consulta; exceder recusa a resposta em vez de omitir abordagens silenciosamente. Histórico inspecionado tem teto de 50.000 registros/eventos por loja; bases acima desse limite requerem evolução da consulta/retensão antes de uso. Não se trata de um subsistema ilimitado de campanhas.

### Validação da revisão com dados reais mascarados

- 160 testes backend passaram em PostgreSQL 17 descartável/DuckDB; a comparação independente executou os 24 frames SQL originais. Regressão adicional confirmou deduplicação de revisões bancárias também na trajetória contratual.
- Três testes frontend existentes, build otimizado e TypeScript passaram. Três testes Playwright passaram contra o servidor standalone real, UI → BFF → DuckDB: Vendas, histogramas contagem/valor, tabela de vendedores, cinco abas de Clientes, ficha, registro/anulação compartilhados, navegação móvel e Capital de giro.
- Viewports 1512×1050 e 390×844 sem overflow do documento ou erros de execução; capturas foram inspecionadas visualmente e estão em [BI-DESIGN](BI-DESIGN.md#capturas-verificadas).
- 70 testes de deploy passaram, com duas exclusões próprias do macOS. A imagem backend foi construída e importou a fixture/CRM como usuário sem privilégios.

Os testes de contato escrevem somente no banco local descartável e anulam a abordagem de teste. O arquivo de fixture mantém zero abordagens reais. Nenhum contato foi enviado; não houve escrita no Grafana, merge ou ativação de produção.

## Banco e estoque reais · suplemento 19/11/2026

Fixture/proveniência (private fixtures, omitted from this snapshot) e [UML 0004](DATA-MODEL.md) acrescentam contas, extratos imutáveis, transações, tipos de saldo, alocação por loja e vínculos de conciliação. DuckDB recebe somente fatos tipados no escopo autorizado; contas compartilhadas usam frações explícitas. A base bancária completa declarada permite reconstruir R$30.982,07 escriturados em 18/11, sem afirmar saldo disponível. Os antigos agregados da mesma conta são excluídos por alias explícito, sem duplicar caixa.

Saúde do estoque é materializada por geração a partir das 15.530 posições físicas de 19/11: 33,23% do valor positivo a custo referencial atende à política documentada. Máximos históricos agregados não são fechamentos SKU; reservado/disponível sem fonte não viram zero. Gerentes recebem percentuais/contagens autorizados, sem colunas de custo.

`working-capital` acrescenta **Caixa + AR − AP**, distinto do capital operacional baseado em estoque e da trajetória contratual original. Saldo residual ausente torna o total indisponível; o workbench sinaliza carteira parcial, mantendo estimativas contratuais separadas. Projeção de sete dias é cenário não conciliado; usa liquidação líquida e prazos observados, sem transformar venda a crédito em caixa imediato.

A [composição 1.1](DESIGN.md) já enquadra as páginas autenticadas; o workbench exemplifica a composição completa de cinco KPI-abas. Filtros da aba não alteram os KPI globais. Não houve ativação em produção.

### Preview bulk-load readiness

The `retail-v3` cache namespace invalidates older files that lack the new bank/stock tables. The expanded fixture makes a cold DuckDB build larger than the ordinary BFF report timeout. After the committed preview seed, the deployment hook calls the private analytics `POST /refresh?tenant_id=preview&store_id=preview-store` with the service credential and a separate 120-second administrative budget. It uses the existing single writer, forces an atomic new generation and fails readiness if the previous file was merely retained after an error. Normal dashboard queries retain the 15-second HTTP / 5-second SQL budgets. The unchanged 24-frame legacy oracle can opt out of unrelated supplemental imports; the dedicated bank/stock test still imports the entire real fixture.


## Reconciliação do Dashboard

Os cards de Financeiro, Vendas, Estoques, Capital de giro e Relacionamento usam `GET /api/v1/stores/{store}/bi/headlines`. O BFF revalida tenant, loja, módulo, origem e escopo próprio do vendedor. As datas dos cards vêm do relógio da loja ou da referência congelada da fixture. Filtros, busca e paginação afetam apenas o detalhe. O gráfico do card de Vendas mostra receita por dia do mês. Relacionamento acompanha o retorno acumulado da coorte conhecida. Financeiro usa o caixa previsto quando disponível e o movimento bancário diário como série de apoio. Estoques usa o número observado de grupos com saldo pelos máximos diários e Capital de giro usa a trajetória contratual estimada. Cada série tem legenda própria, e dias ou séries sem evidência ficam indisponíveis. O seletor abre também as visões especializadas autorizadas, inclusive a consolidação.

| Medida | Reconciliação e escolha |
| --- | --- |
| Vendas | **777 pedidos válidos e R$ 305.616,96** de 18/09 a 18/11/2026. Novembro até dia 18 soma **R$ 94.670,84**, incluindo **R$ 2.462,32** no dia 18. Usa `valorLiquido − valorAdiantamento` com a política padrão do piloto. As séries de comparação carregam acumulados nos dias sem venda e janeiro compara com dezembro do ano anterior. Sem meta observada, o card é neutro. Com meta, prioriza queda anual e depois compara à meta proporcional aos dias de calendário decorridos. |
| Capital de giro | A trajetória contratual preserva o cálculo do Grafana com cartões previstos, pagamentos ainda não vencidos e movimento bancário acumulado. Ela pode ser reproduzida a partir de emissão, vencimento e agenda. A posição **Caixa + receber − pagar** exige saldos devedores explícitos. A fixture tem **R$ 30.982,07** de saldo escriturado reconstruído pelo histórico integral declarado e saldos de títulos incompletos. O card mostra **Carteira parcial**. Quando extrato e agregado diário cobrem a mesma conta no mesmo dia, a trajetória usa o extrato uma vez. |
| Financeiro | Os cenários acumulam sete fechamentos a partir de saldo bancário datado de hoje e compromissos verificáveis. Cartões usam a agenda líquida quando seu bruto cobre o saldo residual. O cenário com vendas usa a mediana de oito dias da semana comparáveis já encerrados e o perfil líquido de liquidação observado. Títulos vencidos, sem data ou com residual desconhecido tornam a projeção indisponível. A base mascarada contém essas lacunas. O estimador ilustrativo do workbench usa principal e agenda contratual como hipótese explícita. |
| Estoques | **33,23%** por valor positivo de referência na posição de 19/11. O contrato retorna a fração `0,3323…` e a formatação aplica a escala percentual uma vez. A série histórica de grupos contém máximos diários e não sustenta o mesmo indicador por SKU. |
| Relacionamento | No mês até 18/11, voltaram **78 de 5.228** clientes com compra anterior conhecida (**1,49%**) e **112** tiveram a primeira compra conhecida. A medida de coorte e a taxa histórica suavizada da fila Milon respondem a perguntas diferentes. A fila do mesmo recorte original mantém **947** contatos elegíveis nas condições do oracle. |

A verificação usa fatos mascarados, a SQL exportada do Grafana em PostgreSQL 17 e o mesmo material convertido para o DuckDB. Cobre os 24 frames exportados e a composição selecionada. A conferência do Grafana de produção com a sincronização atual continua pendente.

### Teste de navegador

Com as dependências do frontend e do backend instaladas, execute a suíte em um **cluster PostgreSQL 17 descartável local**. O runner aplica as migrações, prepara a fixture mascarada e inicia Next.js, API com a função restrita e DuckDB em loopback. Ele encerra os processos ao terminar. A base deve terminar em `_test`.

```sh
export DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:55438/fq_dashboard_pr_test
backend/.venv/bin/python backend/tests/run_bi_browser.py
```

Use PostgreSQL com acesso local via `DATABASE_URL` e deixe as portas 3002, 3800 e 3801 livres. Em Linux, instale o Chromium do Playwright com `npm --prefix frontend exec -- playwright install chromium`. Em macOS, a suíte usa o Chrome do sistema. As opções do Playwright podem ser passadas ao runner, como `--grep "manager"`.
