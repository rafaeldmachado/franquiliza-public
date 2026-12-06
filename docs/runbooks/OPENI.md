# Open Finance com a Openi

A Openi publica sete dias de teste comercial e um plano inicial de R$ 279,90/mês com cinco consentimentos ativos. O plano gratuito é pessoal. O programa de startups da Belvo oferece créditos mediante seleção. [Preços da Openi](https://openi4devs.com.br/precos) · [Belvo para Startups](https://belvo.com/pt-br/startups/)

## Ativar uma loja

1. Crie uma aplicação e uma chave no [console da Openi](https://of-console.openi.com.br/). Use uma aplicação de sandbox para testes isolados e uma aplicação comercial para contas reais. Confirme a cobertura PJ do banco no Connect e as condições de cobrança do teste. [Chaves e ambientes](https://developer.openi.com.br/docs/openfinance/autenticacao)
2. Em um terminal privado, execute `python -m app.bank_balance_sync connect` no ambiente do worker. Informe a chave no prompt oculto. Abra o link temporário e conclua a autorização no banco. No retorno a `http://localhost:3000/callback`, copie apenas o `itemId` da barra de endereço quando `status=success`. A URL funciona como retorno para copiar o identificador, mesmo sem um servidor nessa rota. Para autorizar em sandbox, siga o [quickstart oficial](https://developer.openi.com.br/docs/openfinance/quickstart).
3. No mesmo ambiente, execute `python -m app.bank_balance_sync register <slug-da-loja> <itemId> --label "Nome do banco"` e informe a mesma chave. O worker tenta a primeira coleta na próxima rodada. No ambiente local, use `docker compose exec worker` antes do comando. Na stack de produção, use `fq_compose exec worker` conforme [Operações](../OPERATIONS.md#paths-and-services). A chave fica criptografada com `CREDENTIAL_KEY`. Use apenas um vínculo por loja para a mesma conta e confirme que todas as contas correntes e poupanças retornadas pelo consentimento pertencem àquela loja.
4. Verifique **Dashboard → Financeiro → Saldos bancários** com acesso de Caixa. Compare valor, conta e data da fonte com o banco. A tabela mostra a última observação por conta mesmo quando há atraso ou falha na coleta.

## Operação

- O worker consulta cada vínculo a cada 24 horas após sucesso. Falhas de rede, indisponibilidade do provedor e sincronização pendente são tentadas novamente após uma hora. A Openi atualiza os dados na origem conforme o plano. A data exibida vem de `updatedAt` da conta. [Contrato de saldos](https://developer.openi.com.br/docs/openfinance/bank-account/list-accounts)
- A coleta usa `currentBalance` de contas correntes e poupanças. Preserva zero, valores negativos e a moeda informada. O painel exibe o saldo informado pela fonte por conta, com identificação mascarada.
- Para renovar a autorização, reconecte o mesmo item na Openi. Para trocar a chave, execute `register` novamente com o mesmo item. Para parar a coleta local e remover a chave armazenada, execute `python -m app.bank_balance_sync pause <slug-da-loja> <itemId>`. Revogue o consentimento na Openi ou no banco para interromper o compartilhamento na origem. [Reconexão](https://developer.openi.com.br/docs/openfinance/items/request-reconnect)
- A revisão `0009` adiciona a tabela de vínculos. Siga o backup pré-release em [Operações](../OPERATIONS.md) e preserve `CREDENTIAL_KEY` com o backup. Em rollback de aplicação, mantenha a tabela e os saldos armazenados. A versão anterior do worker deixa de coletar.
