# BI: referência visual e critérios de aceitação

Esta página registra a iteração anterior. A direção aprovada na entrevista seguinte — Dashboard único, cards como abas, maior densidade e linguagem neutra — está em [DESIGN.md](DESIGN.md), com tokens, blocos e referências locais executáveis. O Dashboard de produto aplica essa composição e mantém os painéis analíticos documentados abaixo. Veja a [reconciliação das medidas](RETAIL-BI.md#reconciliação-do-dashboard).

Pesquisa e extração em 18/11/2026. A revisão substitui as listas genéricas de painéis por composições de vendas e relacionamento, usando fatos reais mascarados na validação.

## Referências

| Referência oficial | Escolha aplicada |
| --- | --- |
| [Tabler, demonstração pública](https://preview.tabler.io/) e [projeto](https://github.com/tabler/tabler) | Métricas compactas, navegação estável, bordas discretas, séries comparativas com poucos elementos decorativos. O projeto oferece um template aberto e uma demonstração verificável. |
| [Tremor](https://www.tremor.so/) | Hierarquia entre medida, série e detalhe; gráficos compostos e estados vazios explícitos. A documentação informa o uso de Recharts e Radix. |
| [shadcn, dashboard oficial](https://ui.shadcn.com/examples/dashboard) | Navegação lateral por assunto, filtros locais e detalhes em tabela; exemplos públicos e projeto aberto. |
| [Untitled UI, dashboards](https://www.untitledui.com/components/dashboards) | Separação entre ações, filtros e análise; tipografia e espaço consistentes. |
| [Metronic](https://keenthemes.com/metronic) | Organização de aplicações administrativas por domínio. O fornecedor informa 4,89/5 em 8.170 avaliações na página consultada; isso é uma alegação do fornecedor, não uma avaliação independente. |

As páginas públicas de Tabler, shadcn e Tremor foram abertas em Chromium isolado e capturadas para inspeção visual. Não houve compra ou cópia de código pago. As referências orientam composição; controles continuam Arc. Recharts cobre barras empilhadas/agrupadas, lacunas nas séries e eixo percentual secundário que o LineChart instalado não oferece. Ver [ARC.md](ARC.md).

## Composição

Vendas: seis medidas compactas; intradiário e fechamento lado a lado; três gauges com referência explícita; composição das vendas, equipe e recebíveis; preço/ticket/PA semanais; histograma com contagem ou valor e acumulado percentual; coleções disponíveis na origem; detalhes em abas. O botão **Dados** oferece valores exatos em tabela. Comparações mensais mostram mês/ano.

Clientes: cinco abas de trabalho, filtros de canal/responsável/pausas, fila ordenada, ficha de cliente com contexto RFM e registro de abordagem, histórico compartilhado com correções e retorno observado. A identidade do cliente abre a ficha na primeira coluna. A tabela preserva larguras legíveis e rolagem horizontal no desktop; Arc apresenta registros como fichas no celular.

Capital de giro: trajetória contratual do painel legado em destaque. Movimento bancário acumulado é identificado como movimento, sem afirmar saldo inicial ou conciliação. A posição operacional com saldos explícitos permanece separada.

O seletor superior mantém a loja como padrão. Navegação é produzida pelo catálogo autorizado do BFF. Proprietários/Financeiro recebem os assuntos financeiros; gerente não recebe recebíveis dentro de Vendas. A consolidação continua explícita, limitada às lojas autorizadas do mesmo tenant.

## Painéis preservados

| Origem/painel | Destino e validação |
| --- | --- |
| Vendas 6 e 3: cumulative intraday, gauge | Série horária com ponto parcial e gauge; mesmos dias da semana com vendas, janela de 59 dias. |
| Vendas 32 e 31: MTD/forecast, forecast gauge | Série realizada até hoje e projeção até o fim do mês; médias por dia da semana das últimas oito semanas e fração intradiária; comparação com ano anterior. |
| Vendas 5: month vs last month gauge | Mesmo dia do mês anterior, com mudança de ano correta. |
| Vendas 24: resultados por vendedor no mês | Vendas, unidades comerciais, atendimentos, PA, ticket, preço e qualidade de cadastro. |
| Vendas 23: vendas do dia | Hora, pedido, cliente autorizado, responsável, líquido, trocas, descontos, quantidade e contatos autorizados. |
| Vendas 9 e 15: gross / same day in month | Composição diária e mensal até o mesmo dia: líquido, trocas externa/interna, descontos de compra/itens. |
| Vendas 7: recebíveis por prazo | Agenda de cartão/dinheiro em faixas de 30 dias, sem adicionar parcelas à receita; exige autorização financeira. |
| Vendas 12: vendas por vendedora | Mês, últimos sete dias e hoje por responsável. |
| Vendas 20/21/22: preço, ticket, PA | Três séries semanais, preservando a base de quantidades comerciais. |
| Vendas 30/34: histogramas | Faixas de R$100, última faixa R$2.200+, contagem/valor e acumulado percentual. |
| aaaaa 1 e 3 | Coleção/estação e coleção/ano, somente quando essa classificação existe na origem. Não impõe atributos de vestuário ao modelo. |
| Working Capital 2: New panel | Emissão→liquidação de cartões, emissão→vencimento de pagamentos, movimento bancário acumulado e posição contratual diária. |
| Milon 7 completo | Fila, próximas ações, busca, histórico, retorno às compras; consentimento, pausas compartilhadas, revisão/anulação, associação temporal única. |
| Milon 2, 3 e 6 | Base/situações e ficha, atualização/referência e responsáveis pela base. |

Fixture e proveniência (private fixtures, omitted from this snapshot): 812 pedidos em 18/09–18/11/2026, mais contexto histórico necessário para todos os cálculos de recorrência e comparações. O histórico de contatos exportado tem apenas um registro de configuração e **zero abordagens**; a fixture não inventa atividade.

A auditoria sob demanda `tests/grafana_parity.py` carrega os fatos legados em PostgreSQL, executa os **24 frames SQL exportados** com relógio/macros congelados, importa os mesmos fatos pelo mapeador canônico e compara as consultas DuckDB. Trata arredondamento legado em ponto flutuante com tolerância explícita. Testes de CRM usam cenários sintéticos separados para correções, conflito, autorização e janelas de atribuição.

Diferenças deliberadas: acumulados comparativos continuam nos dias sem venda, em vez de quebrar pela junção esparsa; janeiro compara dezembro do ano anterior; a seleção de origem evita duplicação de provisões; quantidades incompatíveis continuam indisponíveis. A associação de retorno não é apresentada como efeito causal ou probabilidade calibrada.

## Capturas verificadas

Capturadas no build standalone local com a fixture, sem alterar Grafana ou produção: [Vendas](images/bi-sales-desktop.png), [intradiário e gauges](images/bi-sales-pacing.png), [Clientes](images/bi-customers-desktop.png), [Capital de giro](images/bi-working-capital-desktop.png) e [celular](images/bi-sales-mobile.png).
