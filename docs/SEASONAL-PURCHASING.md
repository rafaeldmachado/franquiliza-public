# Compras sazonais

Selecione a loja no menu e abra **Compras → Compras sazonais**. Selecione a origem, a data-base, as duas coleções e os meses inteiros de venda. **Previsão** estima demanda e valor de varejo. **Planejamento** deduz o estoque reaproveitável e calcula a meta de compra por grade. **Seleção** distribui a meta entre SKUs do catálogo ou da lista de compra. **Pedido** salva o cenário com os números usados, permite reabri-lo e baixa um CSV.

O módulo Catálogo habilita as permissões de leitura e gravação. Proprietários e Compras recebem ambas por padrão. Leitura inclui custos e margens estimados. A origem é uma conexão da loja, sem combinar estoque, pedidos ou identidades de outras filiais. Um rascunho grava a origem, as premissas, os resultados e as quantidades revisadas em uma transação auditada. Uma requisição com a mesma chave e conteúdo devolve o mesmo rascunho. Use **Duplicar cenário** para revisar com dados atualizados. O fluxo não envia pedidos a fornecedores e só lê dados ERP.

## Coleções e evidências

A loja herda os campos de coleção, dimensões da grade e famílias da configuração da marca. Pode substituir a seção sazonal pela [configuração de catálogo](CATALOG-CONFIGURATION.md). Com famílias configuradas, o código pode carregar um ano e o cenário aceita aliases explícitos. Com a lista de famílias vazia, cada rótulo do ERP identifica uma coleção. A grade inclui as dimensões configuradas e a unidade de comercialização.

O perfil migrado preserva a classificação do dashboard **Tabelão** (UID `adpmsjl`, painel 20, consulta A, versão 69) e os códigos de coleção usados naquele catálogo. Os registros de origem estão no [inventário versionado](../backend/tests/fixtures/grafana_dashboard_audit.json). Grades incompletas entram no histórico e na demanda. A correspondência automática de estoque e compra exige o preenchimento das dimensões da loja e da unidade comercial.

O histórico mostra os meses efetivos de venda por coleção, grade, referência e SKU da loja. Uma coleção pode vender em vários meses e anos. O comparável usa a coleção escolhida na janela de calendário informada. Uma janela fora dos limites observados fica indisponível.

## Previsão e recomposição

- A primeira compra usa todo o histórico de pedidos válidos disponível até a data-base. Compra anterior ao comparável identifica um recorrente. Uma primeira compra só entra em **Novos observados** com pelo menos 365 dias de histórico antes do comparável. Caso contrário fica inconclusiva. O tratamento de `DIVERSOS` acompanha Tabelão, painel 5. Ausência de identidade observável também entra em **Anônimos**, com previsão pelo número de pedidos. A tela mostra cobertura de identificação, preço e janela de histórico.
- Demanda por grade e grupo usa clientes × frequência × unidades por compra. As taxas de crescimento, frequência e cesta são premissas editáveis. O faturamento comercial de cada pedido é distribuído entre as mercadorias e somado aos descontos de linha para reconstruir o bruto. Primeiro aplica-se inflação ao bruto unitário e depois o desconto histórico ou informado, uma única vez. Pedidos cancelados ficam fora. Devoluções válidas vinculadas ao pedido e SKU reduzem quantidade e valor proporcionalmente. Linhas sem correspondência ficam sinalizadas. O valor comercial segue a venda, com ajustes fiscais e trocas tratados separadamente.
- Com menos de cinco compras em uma grade, o cálculo pode usar a média com a temporada imediatamente anterior da mesma grade e emprestar preços entre coortes daquela grade. Com menos evidência, mantém a base observada e mostra que é escassa. O teste retrospectivo usa a temporada anterior para prever a posterior em até dois pares completos. Com dois erros medidos, a reserva final usa a raiz do erro quadrático médio em unidades. Caso contrário vale a porcentagem editável de reserva final. A cobertura é inferida dos limites observados e da sincronização, com possíveis lacunas dentro do intervalo.
- O estoque é a posição por SKU da data-base, de preferência o disponível. Se só houver físico, deduz a reserva registrada, sinaliza reservas ausentes e aplica a reserva adicional do cenário. Os dias após a data-base usam a demanda ordinária do mesmo mês no ano anterior. Vendas com desconto alto são separadas pela taxa configurada. Cada evento informado adiciona uma parcela da demanda total histórica daquele mês. As baixas são limitadas pela posição da grade e da referência ou do SKU. A falta de posição na data-base ou de histórico de consumo impede crédito de reaproveitamento.
- A parcela reaproveitável incide após consumo e reserva. O crédito exige a grade completa, a família planejada e o mesmo SKU ou uma referência comparável. O crédito fica limitado à meta da grade. A meta soma demanda e reserva final e arredonda para unidades inteiras. A compra deduz o saldo aproveitado. O valor de varejo estimado usa o preço líquido previsto da grade. Compras, custo e vendas líquidas aparecem separadamente.

### Validação aos 6–12 meses

Em Loja Demo, um teste preliminar em unidades comerciais comparou o mesmo mês do ano anterior com a fórmula de curto prazo ajustada por calendário e ritmo recente. Para peças (`PC`), o erro ponderado a seis meses foi 10,0% para o comparável e 18,9% para a fórmula ajustada, em cinco meses de teste. A nove meses foi 3,4% e 16,5% em dois meses. O comparável do ano anterior ainda não havia encerrado em origens com antecedência de 12 meses. O teste usa unidades agregadas de vendas em vez de previsões de coleção, grade e devoluções, por isso mantém o comparável e as premissas de demanda no planejamento.

## Seleção e exportação

Use o código interno do catálogo ou cole a lista do fornecedor. Um item de lista ainda não sincronizado exige descrição e SKU comparável observado na grade. A comparação automática procura primeiro o mesmo SKU e depois a mesma referência na grade exata. A ficha informa os SKUs usados. A pontuação combina unidades observadas, margem estimada, preço líquido e variedade de referências, com pesos editáveis. A primeira unidade de um modelo recebe o peso de variedade. A distribuição e as edições respeitam o saldo por grade, o limite por SKU e o orçamento quando informado. Custos cotados prevalecem sobre custos referenciais do ERP. Com orçamento, SKUs sem custo ficam fora da alocação. A meta pode ficar parcialmente preenchida.

**Baixar pedido CSV** exporta `Produto;Quantidade;Unidade`. Na conferência de compras, use o modo **SKU** e mapeie as três colunas correspondentes. Preserve o código como texto caso abra a planilha em um editor. Candidatos de lista precisam existir no catálogo da loja ao conferir pelo SKU. A planilha e o rascunho ficam disponíveis independentemente da conferência.

## Verificação

A base mascarada do Grafana reproduziu 1.564 unidades na previsão de MI27 usando abril a julho de 2026 da MI26. A projeção teve 192 grades, cobertura identificada de 96,6% das unidades e 40 pedidos anônimos. O cenário reconheceu 27 unidades reaproveitáveis na posição de 19/11/2026. Os testes exercitam o cálculo com números controlados e o navegador usa uma loja sintética independente.

~~~sh
cd backend
python -m pytest -q tests/test_seasonal.py tests/test_seasonal_forecast.py -p no:cacheprovider
cd ..
npm --prefix frontend run test:workforce -- seasonal.spec.ts navigation.spec.ts
~~~

Use PostgreSQL 17 descartável com nome terminado em `_test` para os testes de backend. O teste de navegador prepara PostgreSQL, Keycloak e a função restrita de API em loopback.

- [ ] Entre como Compras e abra **Compras → Compras sazonais** na loja Compras QA. Calcule MI26 com MI25 em setembro. Verifique 20 unidades e as vendas de agosto da mesma coleção.
- [ ] Como proprietário, confira os dois links em **Compras** no desktop e no celular. Troque para **Filial Compras QA** e verifique que a tela aponta para a nova filial. Em **Loja sem Catálogo**, confira o aviso de módulo desativado. Como vendedor, confira que o menu de compras fica oculto.
- [ ] Confira os meses de consumo e as 3 unidades reaproveitadas. Nos testes de backend, confira o cenário com descontos separados, 9 unidades reaproveitáveis e meta de compra de 21.
- [ ] Inclua o SKU 00026 com custo unitário de R$ 35,00 e ajuste o pedido para 4 unidades. Salve, recarregue, reabra e baixe o CSV. Confira zeros à esquerda, quantidade e unidade na planilha.
- [ ] Alterações no histórico devem invalidar uma simulação que ainda vai ser salva. Reabra o rascunho anterior e confira a preservação da grade, dos valores e da exportação.
