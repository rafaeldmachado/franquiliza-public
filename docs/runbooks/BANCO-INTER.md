# Banco Inter Empresas

A Franquiliza consulta diretamente o saldo disponível da conta corrente Inter Empresas PJ a cada 24 horas após a última coleta bem-sucedida. O Inter publica a API Banking para contas PJ elegíveis e informa validade de um ano para o certificado. [API Banking](https://inter.co/empresas/api-banking/) · [Disponibilidade e validade](https://ajuda.inter.co/conta-digital-pessoa-juridica/o-que-e-uma-api/)

## Conectar uma conta

1. No Internet Banking do Inter Empresas, abra **Integrar → Nova Integração**. Selecione **Consulta de saldo e extrato** (`extrato.read`), confirme no Inter e aguarde a liberação. Na lista de integrações, baixe a chave e o certificado e guarde o Client ID e o Client Secret. Confirme que a integração está ativa. [Cadastro no Inter](https://ajuda.inter.co/conta-digital-pessoa-juridica/como-cadastrar-uma-api/) · [Download de credenciais](https://ajuda.inter.co/conta-digital-pessoa-juridica/como-faco-o-download-do-certificado-e-credenciais-da-minha-api/)
2. Na Franquiliza, selecione a loja e abra **Integrações → Bancos → Conectar Banco Inter**. Informe a conta corrente com dígito, Client ID e Client Secret. Anexe os arquivos `.crt` e `.key` emitidos pelo Inter. A Franquiliza confere o par e a validade antes de salvar. O acesso pede as permissões de gerenciamento de integrações e leitura de Caixa.
3. Confira **Conectado** em Bancos e compare **Dashboard → Financeiro → Saldos bancários** com o Inter depois da primeira coleta. O painel usa o saldo disponível e preserva a data de referência quando o Inter informa o último dia útil.

## Renovação e operação

- Emita o novo par no Inter e use **Renovar certificado** na conta vinculada. Envie o mesmo número de conta e as credenciais atuais da integração. A renovação preserva as observações anteriores. [Ajuda sobre certificado](https://ajuda.inter.co/conta-digital-pessoa-juridica/o-que-e-uma-api/)
- **Desconectar** apaga as credenciais da Franquiliza, para a coleta e preserva os saldos já consultados. O cancelamento no Inter encerra o acesso bancário. [Cancelar no Inter](https://ajuda.inter.co/conta-digital-pessoa-juridica/como-cancelo-uma-api-na-minha-conta-digital-pj/)
- O certificado, a chave privada e as credenciais ficam criptografados com `CREDENTIAL_KEY`. Preserve a chave de instalação com o backup e mantenha as credenciais reais no ambiente autorizado. A revisão `0010` adiciona os metadados de provedor e certificado. Use o backup pré-release descrito em [Operações](../OPERATIONS.md). Se precisar reverter a aplicação após ativar contas Inter, desconecte-as primeiro ou use uma versão compatível com os vínculos Inter.
