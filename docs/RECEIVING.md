# Conferência de compras

Selecione a loja no menu e abra **Compras → Conferência de compras → Nova conferência**. Escolha um pedido de compra sincronizado do Varejonline ou importe a planilha do fornecedor. Na loja com Catálogo ativo, proprietários, gerentes, Operações e Compras podem registrar conferências. Proprietários e Compras têm por padrão a permissão **Consultar e definir condições de pagamento da compra**.

1. Para uma planilha CSV ou XLSX, selecione a aba e mapeie as colunas de produto, quantidade e unidade. O modelo CSV usa cabeçalhos na primeira linha. Preserve identificadores com zeros à esquerda como texto e use quantidades sem separador de milhar. A prévia mostra linhas inválidas, códigos ausentes ou ambíguos e unidades conflitantes para um produto. Corrija essas linhas antes de importar.
2. Importe o XML de cada NF-e recebida por e-mail. Cada chave identifica uma nota por loja. Os volumes que acompanham a mesma nota usam a mesma NF-e e identificadores próprios. O conteúdo importado fica disponível como dados da conferência. Guarde o XML original para o lançamento habitual no Varejonline.
3. Confira o vínculo de produto. O vínculo automático requer um GTIN comercial único no catálogo e a mesma unidade comercial, de catálogo e de conferência. Use o código interno, código de sistema, código de barras ou ID do ERP para escolher um item manualmente. Quando as unidades forem diferentes, informe quantas unidades de conferência correspondem a uma unidade da nota. A tela aceita uma unidade por produto no pedido.
4. Digite a contagem de cada volume na unidade de conferência e salve. Aceite, sinalize ou recuse cada volume separadamente. Sinalizações e recusas guardam o motivo. Uma recontagem pode corrigir um volume ainda sem decisão final. O total contado inclui recusas, enquanto o total aceito alimenta o saldo a receber. A conferência da NF-e continua aberta até a equipe decidir os volumes. Encerre o pedido quando não houver novas remessas esperadas. A tela mostra faltas, excessos e saldo pendente.
5. Lance o XML no Varejonline pelo fluxo já usado pela equipe. Depois da sincronização, use **Atualizar evidências**. A tela mostra a entrada atribuível, a quantidade por produto e o resultado. Uma entrada ausente, ambígua ou com unidade incompatível deixa a comparação **Não verificado**.
6. Em **Condições de pagamento**, informe as parcelas acordadas em ordem cronológica para cada NF-e. São aceitas datas exatas, prazos em dias corridos após a emissão, valores individuais e total das parcelas. A comparação usa somente os termos informados. Um calendário ausente ou uma condição ausente fica **Não verificado**. Uma condição contradita pelo XML fica **Divergente**.

## Dados e cobertura

- **Pedidos de compra** usa o recurso `purchase_orders` da filial e copia as quantidades e unidades dos itens do pedido. `/pedidos` é o fluxo de venda. A planilha é uma segunda origem para o pedido. [Pedidos de compra do Varejonline](https://github.com/Varejonline/api/wiki/GET-Pedidos-Compra) · [Pedidos de venda do Varejonline](https://github.com/Varejonline/api/wiki/GET-Pedidos)
- **NF-e** usa o leiaute 4.00 do modelo 55, a chave de acesso com verificador, os campos comerciais `cProd`, `cEAN`, `uCom` e `qCom` e as duplicatas de `cobr/dup`. O protocolo é conferido quando presente. A leitura é para conferência operacional e usa o protocolo informado no arquivo. [Manual de Orientação do Contribuinte, Anexo I](https://www.nfe.fazenda.gov.br/portal/exibirArquivo.aspx?AspxAutoDetectCookieSupport=1&conteudo=J+I+v4eN00E%3D) · [CNPJ alfanumérico](https://www.nfe.fazenda.gov.br/POrtal/exibirArquivo.aspx?AspxAutoDetectCookieSupport=1&conteudo=5ZkvIZt10mQ%3D) · [Catálogo do Varejonline](https://github.com/Varejonline/api/wiki/GET-Produtos)
- **Lançamento no estoque** liga a chave de uma NF-e de entrada válida do recurso `goods_invoices` ao ID fiscal em `inbound_movements.notasFiscais`. A entrada de compra tem de pertencer à mesma filial e referenciar exclusivamente aquela nota. A quantidade vem dos itens estocáveis disponíveis e indisponíveis da entrada. O saldo de estoque e o número da nota isolado ficam fora dessa comparação. [Entradas do Varejonline](https://github.com/Varejonline/api/wiki/GET-Entradas) · [Notas de mercadoria do Varejonline](https://github.com/Varejonline/api/wiki/GET-Notas-Mercadoria) · [Estados fiscais do Varejonline](https://github.com/Varejonline/api/wiki/Status-Documentos-Fiscais)
- O conjunto mascarado do repositório contém 34.257 linhas de entrada com produto, unidade e quantidade, sem vínculo fiscal por chave. O banco local anterior não tinha conexões ERP. A verificação usa a documentação primária e o conjunto sintético. A cobertura da filial real depende da autorização e do conteúdo sincronizado em **Produtos**, **Pedidos de compra**, **Entradas** e **Notas de mercadoria**. Para homologar, a loja precisa fornecer uma planilha representativa e as condições acordadas, além de confirmar que uma entrada real sincronizada traz a referência à NF-e.
- Os registros locais e eventos de auditoria reutilizam as tabelas com isolamento de tenant e filtros de loja. A integração Varejonline é somente leitura. Não há migração.

## Verificação

Com as dependências locais instaladas, execute os testes BFF e de contrato no PostgreSQL 17 descartável e os cenários de navegador com o ambiente de teste padrão. O teste de navegador cria seu próprio banco, autentica via Keycloak e usa a função de API restrita.

```sh
cd backend
.venv/bin/python -m pytest -q tests/test_reconciliation*.py
cd ..
WORKFORCE_PYTHON="$PWD/backend/.venv/bin/python" npm --prefix frontend run test:workforce -- reconciliation.spec.ts navigation.spec.ts
```

- [ ] Entre como gerente, selecione **Recebimento QA** e abra **Compras → Conferência de compras**. Selecione `QA-141`, carregue o mesmo XML duas vezes, conte e aceite dois volumes e conclua a NF-e. Confira a entrada atribuível `124578` e o total de quatro unidades.
- [ ] Importe o CSV com uma ordem de colunas diferente do modelo. Confira a prévia, sinalize e recuse um volume e verifique o saldo pendente e a evidência de estoque ausente.
- [ ] A 390 px, entre como Operações e abra o mesmo caminho pelo menu. Confira a contagem e o aceite sem acesso a valores e condições de pagamento.
- [ ] Compare datas, intervalos e valores acordados com a NF-e. Confira a divergência com prazo de 61 dias na segunda parcela e a ausência de verificação quando faltarem condições ou parcelas.
- [ ] Revise os testes de vínculo ambíguo, conversão de caixa, excesso faturado, falta física, remessa parcial, entrada de outra filial, recontagem, tentativas simultâneas e escopo por loja.
