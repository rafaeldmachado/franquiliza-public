# Escalas e presença no Brasil

Em **Escalas e presença**, a gerência configura horários semanais, exceções por data, equipe mínima, vínculos, carga contratual e referências de jornada. Pode planejar, publicar e cancelar turnos, registrar férias e indisponibilidades, trocar dois turnos futuros e comparar cenários com a escala atual. A apuração mostra horas de turnos publicados, intervalos efetivamente fechados por marcações e pendências. O terminal em `/registro/{storeId}` usa identificação pessoal e exibe uma confirmação operacional com o horário do servidor.

## Referências para planejar

A CLT trata de jornada e horas suplementares nos arts. 58–59, descanso e intervalos nos arts. 66–71, e registro de jornada no art. 74. Os alertas usam referências configuráveis para jornada diária, carga semanal, descanso, intervalo e acréscimo de jornada. As exceções e a referência de ACT/CCT ficam no histórico de configuração. A escala considera o fuso da loja, turnos noturnos que cruzam a meia-noite, vínculos, ausências e conflitos dentro da empresa. As horas são reais, sem conversão de hora noturna ou cálculo de adicionais. [CLT](https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452compilado.htm)

O alerta semanal usa a referência geral da EC 141/2026 na data final da semana. Aponta 44h e um repouso no período anterior a 16/12/2026, 42h e dois repousos a partir dessa data, e 40h a partir de 16/12/2027. Uma semana que cruza a transição usa o limite mais cauteloso. A verificação de repouso conta blocos livres de duração configurável e serve para triagem. Ela não classifica repouso remunerado, regimes compensatórios, feriados ou escalas especiais. A decisão cautelar nas ADIs 8041/8042 prevê condições transitórias, inclusive para distribuição diária das 42h e negociação coletiva. Confirme os instrumentos aplicáveis a cada estabelecimento e a situação dos processos antes de adotar a escala. [EC 141](https://www.planalto.gov.br/ccivil_03/constituicao/emendas/emc/emc141.htm) · [ADI 8041](https://portal.stf.jus.br/processos/listarProcessos.asp?classe=ADI&numeroProcesso=8041) · [Decisão cautelar](https://portal.stf.jus.br/processos/downloadPeca.asp?ext=.pdf&id=15392248509)

A cobertura é planejada. Cobre os horários cadastrados, desconta intervalos com início definido e sinaliza intervalos ainda sem posição. As sugestões propõem trechos de até quatro horas, priorizando menor carga planejada. O gerente revisa cada sugestão antes de criar um rascunho. Os cenários não alteram a escala. O vínculo operacional tem datas de admissão e término. A administração da conta e os registros formais de admissão, férias ou desligamento permanecem com os sistemas responsáveis.

## Terminal da loja

Em **Escalas e presença → Terminal**, cada colaborador gera um PIN aleatório de seis dígitos ou troca o próprio PIN com sua conta autenticada. O PIN gerado é exibido apenas na resposta de criação. A gerência habilita um navegador como terminal da loja e pode desabilitá-lo remotamente. O vínculo de dispositivo dura 90 dias. A chave **Terminal habilitado** desliga o terminal da loja inteira: os dispositivos, `/station` e as marcações com canal `kiosk` passam a recusar o acesso. A sessão gerencial é encerrada ao abrir o terminal.

No tablet, a pessoa seleciona seu nome na lista da equipe ativa, informa o PIN e escolhe **Registrar ponto**. A tela mostra hora, minuto e segundo no fuso da loja, sincronizados com a referência do servidor. Após a gravação, exibe a hora registrada e volta à lista. Cada tentativa requer identificação pessoal. A conta individual continua disponível quando a pessoa está sem PIN ou quando o dispositivo está desabilitado ou limitado por tentativas.

Quando a configuração da [Lista da vez](MANAGEMENT.md#lista-da-vez) ativa **Exibir no terminal de presença**, o terminal habilitado mostra as abas **Lista da vez** e **Presença**. A fila não pede PIN. Ela segue a regra da tela da loja: quem está no terminal atua pelo vendedor selecionado, e a auditoria registra o dispositivo.

O PIN e o terminal têm escopo de loja. O backend guarda um hash com sal e segredo do servidor, limita tentativas por dispositivo e por pessoa e grava o identificador do coletor na marcação. A rotação de `INTERNAL_API_KEY` exige gerar ou trocar os PINs existentes pela conta autenticada. A escala, as férias e o estado de uma marcação anterior não bloqueiam novos registros. A marcação do tablet é neutra e mantém o horário original. A apuração usa pares do mesmo dia e sinaliza pendências para revisão, incluindo viradas de data.

## Registro oficial

O art. 74, §2º, da CLT exige anotação de entrada e saída para estabelecimentos com mais de 20 trabalhadores. O produto atual é de planejamento e presença operacional. Para registro eletrônico oficial, use um REP aplicável ao estabelecimento. Para uma futura implementação própria de REP-P, a Portaria 671 exige, entre outros itens, registro do programa no INPI, requisitos técnicos do Anexo IX, NSR e comprovantes assinados no formato aplicável. Planeje também AFD, tratamento com AEJ e espelho, atestado e termo de responsabilidade, acesso aos documentos pelo empregado e fiscalização. REP-A depende da autorização coletiva aplicável. [Portaria 671, arts. 73–91 e anexos](https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/legislacao/portarias-1/portarias-vigentes-3/PDFPortarian671de8denovembrode2021compilada07.01.2026.pdf) · [Orientações do MTE](https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/inspecao-do-trabalho/fiscalizacao-do-trabalho/Perguntas%20e%20Respostas%20REP)

O caminho novo aceita toda ação pessoal válida, inclusive fora da escala ou em sequência inesperada. O servidor atribui data/hora e ator e confirma apenas após a gravação. A apuração trata marcações com eventos adicionais motivados e conserva os originais. A implementação não gera ponto automático, comprovação oficial, arquivo fiscal, folha ou banco de horas. Para um REP-P próprio, substitua a confirmação operacional por acesso ao comprovante oficial, vincule relógio e monitoramento à Hora Legal Brasileira, implemente ARP, NSR e AFD por estabelecimento e conclua o registro e a documentação previstos na Portaria. O relógio atual usa a referência do servidor e a coleta atual requer conexão. A apuração permanece separada dos originais.

O esquema reaproveita registros e eventos existentes com isolamento por loja e empresa. Acesso aos dados exige vínculo ativo e permissões de apuração. O terminal compartilhado exibe somente nomes da equipe. O caminho de conta individual renova a autenticação pessoal e encerra a sessão ao liberar o dispositivo. São armazenados identificador interno, horário, canal, coletor e tipo de marcação quando aplicável. Não há coleta de biometria, localização ou documentos pessoais. Categorias de ausência não pedem diagnóstico. Antes de uso oficial, valide base legal, avisos, retenção, acesso de ex-colaboradores aos registros, atendimento a titulares e responsabilidades entre empregador e plataforma. [LGPD, arts. 6º, 7º, 18 e 46](https://planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm)

## API

Use o Bearer token de identidade no prefixo `/api/v1/stores/{storeId}/workforce`. A identidade do token é a pessoa habilitada a registrar uma marcação pela rota individual. Integrações futuras podem usar o mesmo contrato com autenticação delegada à pessoa.

| Caminho | Operação e autorização |
| --- | --- |
| `GET /station` e `POST /marks` | Acesso de membro com módulo Escalas ativo. As marcações exigem `Idempotency-Key` e aceitam `action` e `channel`. |
| `GET/PUT /kiosk/pin` | Consulta existência, gera PIN aleatório com corpo vazio ou define um PIN. Acesso pessoal autenticado. |
| `GET/POST /kiosk/collectors`, `DELETE /kiosk/collectors/{id}` | Lista, habilita e revoga dispositivos. Acesso de gerência. A habilitação cria um cookie restrito à loja, com `HttpOnly` e `Secure`. |
| `GET /kiosk/roster`, `POST /kiosk/punch` | Lista do dispositivo habilitado e registro neutro com PIN pessoal. O registro exige `Idempotency-Key`. A lista informa em `queue` se a Lista da vez aparece no terminal. |
| `GET/POST /kiosk/queue`, `POST /kiosk/queue/revert` | Estado, ações e desfazer da Lista da vez no dispositivo habilitado, com o mesmo contrato da tela da loja. As ações exigem `Idempotency-Key`. |
| `GET /measurements?start&end` | Até 31 dias em datas locais. Totais, marcações originais e ajustes. Acesso pessoal ou de equipe conforme a permissão. |
| `POST /adjustments` | Correção gerencial motivada. Inclui, substitui na apuração, desconsidera ou restaura uma marcação. Exige `Idempotency-Key`. |
| `GET/PUT /configuration`, `PUT /people/{subject}` | Configuração gerencial. Atualizações usam a versão corrente. |
| `GET /planning?start&end`, `POST /scenarios` | Planejamento gerencial por até 31 dias. Cenários podem adicionar turnos, retirar turnos, simular ausências e substituir horários ou referências. |
| `POST /absences`, `DELETE /absences/{id}?version` | Cadastram ou cancelam uma ausência planejada. |
| `POST /swaps` | Troca gerencial atômica com motivo e versões dos turnos. Alertas de jornada exigem confirmação explícita. |

Os caminhos existentes de escala e presença continuam disponíveis. O terminal habilitado usa `/kiosk/punch` e o acesso pela conta usa `/marks`. O caminho legado mantém seu contrato anterior para clientes já integrados.
