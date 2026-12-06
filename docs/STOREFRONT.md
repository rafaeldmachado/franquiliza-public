# Vitrine pública

Cada loja com o módulo de catálogo tem um endereço público em `/lojas/{slug}`. A vitrine mostra automaticamente os produtos com estoque elegível. A primeira página inclui até 24 cartões com suas variantes. As próximas páginas carregam ao rolar ou ao acionar **Ver mais produtos**. A busca por nome ou referência, os filtros e a ordenação consideram o catálogo inteiro.

- Em **Administração → Marcas das vitrines**, o administrador da plataforma cria e edita a marca. A configuração compartilhada inclui logotipo e banner, cores, fontes, tamanho do texto (12 a 20 px), tamanho do título (26 a 56 px em telas largas), alinhamento do cabeçalho, colunas e pasta de imagens. Também permite editar a mensagem da marca na faixa superior, o título do catálogo e seu trecho final em destaque. Logotipo e banner aceitam URLs HTTPS ou caminhos em `/brand-assets/`. As cores de texto e destaque precisam manter contraste de pelo menos 4,5:1 sobre ambos os fundos.
- Em **Administração → Vitrines por loja**, o administrador vincula uma marca a qualquer loja com o módulo habilitado. Em **Vitrine digital → Publicação**, quem tem as permissões de configuração e catálogo pode escolher uma marca existente para a própria loja. Lojas sem marca usam o tema Franquiliza.
- Em **Publicação**, defina o nome público, a exibição de preços, a saudação do WhatsApp, a mensagem na faixa superior e a frase acima do título. A faixa exibe as mensagens da marca e da loja quando preenchidas. No estilo Editorial, o link do WhatsApp aparece na faixa quando ela está sem mensagens e no cabeçalho quando há mensagens. O número vem das informações de contato em **Configurações da loja**.
- **Vitrine digital** carrega configurações, políticas e nomes de campos. Use **Ver loja pública** para conferir os produtos como cliente. Em **Imagens**, quem tem permissão para editar o catálogo pode gerar ou revogar a chave do agente local. A chave dura 24 horas, aparece uma vez e substitui a anterior.

## Ordenação e descontos

Em **Ordenação → Ordem inicial**, a seleção é gravada na hora. Escolha estoque, mais vendidos, novidades, preço, desconto ou um perfil. Em **Perfil de ordenação**, os modelos **Equilibrado**, **Girar estoque** e **Maior ticket** carregam os pesos do pi-server. Ao editar um perfil, ajuste os pesos, a estação, as associações de coleção e os limites de diversidade, depois salve o perfil. Perfis antigos de estoque e cadastro mantêm a fórmula anterior até serem atualizados no editor.

O perfil de seis critérios usa a fórmula do pi-server (commit `f79d980`) por referência e cor. Estima a idade das unidades remanescentes pelas entradas mais recentes, com menor confiança na data de cadastro. A demanda combina vendas líquidas dos últimos 30 e 90 dias e produtos semelhantes. O excesso usa semanas de cobertura. Com pelo menos 14 dias de saldo observado, a disponibilidade ajusta a janela de exposição. Os três critérios restantes são estação, desconto vigente e valor do produto. A rotação muda a cada dia no horário da loja. A pontuação e a diversidade são aplicadas antes da busca, dos filtros e da paginação; o visitante pode escolher outra ordem na vitrine.

Uma campanha agenda um perfil no horário da loja. O agendamento guarda os critérios, pesos e associações de estação do perfil. No período da campanha, ela assume a ordem inicial. Ao terminar ou ser cancelada, volta a valer a ordem configurada para a loja.

Em **Descontos**, informe a referência exata do ERP, o percentual e a validade em dias. O desconto vale para a referência principal e todas as suas variantes na loja. Ao expirar ou ser encerrado, volta a valer o preço do ERP. **Reaplicar** recupera uma condição das últimas 50 alterações para edição e confirmação com nova validade.

## Milon e regras de disponibilidade

A revisão **0007** instala a marca `milon` e vincula a loja de slug `loja-demo` quando ela existe sem marca atribuída. O preset usa o logotipo incluído no projeto, fundo marfim, superfície creme, marrom `#653F00`, texto `#433C3C`, Arial, Georgia e quatro colunas em telas largas. A referência é `pi-server` no commit `f79d980`, em `web/store/store.css`, `web/store/assets/milon-logo.svg` e `varejonline-bi/app/storefront.py`.

A revisão **0008** seleciona o estilo **Editorial** para a Milon se ainda não houver estilo salvo e registra essa alteração no histórico da marca. Em **Administração → Marcas das vitrines**, administradores da plataforma escolhem **Padrão** ou **Editorial** para cada marca. A revisão altera apenas o JSON da marca e o histórico. Use o backup de pré-release para restaurar o estado anterior da base. A versão anterior do aplicativo consegue ler a marca com o campo adicional.

O estilo **Editorial** usa uma faixa de contato quando há WhatsApp, uma barra com a busca e os filtros. O filtro principal de poucas opções aparece como um controle segmentado à esquerda dos filtros adicionais. Pressionar a opção selecionada limpa o filtro. O cabeçalho reúne **Cadastrar**, o nome cadastrado ou o celular quando não há nome, **Curtidas** para visitantes identificados e a sacola. Cada cartão tem um botão de curtir e a galeria reúne as fotos das variantes exibidas. Um selo aparece quando o mesmo desconto se aplica às variantes visíveis. Cada marca define suas cores, fontes, logotipo, banner e quantidade de colunas. Cada loja define os filtros e o atributo de adição rápida.

No diálogo, clique ou toque na foto para ampliar. Mova o cursor ou arraste a foto ampliada para ver os detalhes. A referência, a categoria, os atributos, a descrição e o preço aparecem quando disponíveis. Os botões de adição rápida permitem escolher a variante e adicioná-la à sacola no próprio diálogo. **Compartilhar** abre as opções de compartilhamento do dispositivo ou copia o link. O destinatário abre a mesma loja com o detalhe e a foto selecionada. Quando a foto saiu do catálogo, o detalhe usa a primeira mídia disponível. Se a peça ficou indisponível, a loja abre com um aviso.

Produtos entram automaticamente quando estão ativos, aptos à venda, com saldo elegível na filial e com uma sincronização concluída nas últimas 24 horas. A Milon lista as variantes da marca com pelo menos uma peça e trunca o saldo para unidades inteiras, como no pi-server. Franquiliza lê o saldo físico `saldoAtual` da sua sincronização canônica de estoque. O pi-server usa `quantidade` da [consulta de saldos físicos consolidados](https://github.com/Varejonline/api/wiki/GET-saldos-mercadorias) em um snapshot separado. A equivalência dos saldos reais ainda precisa ser conferida antes da troca da vitrine em produção. O catálogo genérico conserva a disponibilidade líquida e quantidades fracionárias positivas. Um saldo que chega a zero também tira a imagem gerenciada do acesso público.

A área de mídia dos cartões é quadrada nos estilos Padrão e Editorial. As fotos são ajustadas para caber inteiras.

## Filtros e adição rápida

Em **Vitrine digital → Publicação → Filtros e adição rápida**, escolha o filtro principal, até cinco filtros adicionais e o atributo usado para adicionar uma variante pelo cartão. As escolhas são gravadas na hora. A lista lê os nomes de categorias, classificações e atributos registrados durante a sincronização do ERP da loja. Na Milon, a configuração inicial oferece **Meninas**, **Meninos** e **Bebês**, com **Categoria** e **Tamanho** como filtros adicionais e o tamanho nos botões do cartão. Bebês incluem itens identificados pela categoria ou pelo tamanho infantil, de modo que um item também pode aparecer em Meninas ou Meninos. Toque de novo no público ativo para desmarcá-lo. Sem seleção de público, o catálogo inclui todos os públicos. Uma loja de brinquedos pode usar **Faixa etária**, **Categoria** e **Edição**.

A busca, as curtidas e os filtros se combinam na mesma variante disponível. As opções de cada filtro refletem a busca e os outros filtros. Em **Tamanho**, selecione um ou mais valores no menu. Em **Grupos de opções**, use outro campo do catálogo para separar escalas como roupas, calçados e meias. [Configuração dos filtros](CATALOG-CONFIGURATION.md#escolher-e-agrupar-filtros-na-loja). A vitrine lembra os tamanhos selecionados ou adicionados à sacola neste navegador nos últimos seis meses e aplica os que ainda estão à venda na próxima visita à loja. O cartão reúne variantes da mesma família que só diferem no atributo escolhido para adição rápida e oferece o SKU exato em cada botão. Outras características, como a cor, continuam identificáveis no cartão. Um SKU sem esse atributo pode ser adicionado diretamente quando seu estoque é conhecido. A sacola mantém as quantidades na sessão do navegador, respeita o saldo exibido e prepara uma consulta por WhatsApp. A loja confirma valores e disponibilidade antes de reservar peças.

A vitrine reúne a identidade da loja e o acesso à sacola em um cabeçalho fixo e usa duas colunas de produtos no celular. Depois da primeira adição, um atalho mostra a quantidade e o total estimado quando habilitado. O painel lateral permite revisar as variantes e ajustar quantidades. Nos dois lugares, **Enviar pelo WhatsApp** abre uma nova aba com a saudação e os itens, quantidades e variantes atuais. A mensagem inclui preços e total estimado quando exibidos na vitrine. Números locais brasileiros recebem o código 55.

Quando as opções visíveis têm o mesmo preço, o cartão apresenta o valor uma vez. Se mais da metade compartilha o mesmo preço vigente e o mesmo preço anterior, esse par aparece no cartão e só as exceções trazem preços nos botões. Sem maioria, cada opção apresenta sua condição e o cartão usa **A partir de** quando os preços vigentes variam. O cálculo considera as opções de tamanho, edição ou outro atributo que passam pelos filtros. A sacola usa o preço do SKU escolhido. A opção de ocultar os preços se aplica ao cartão, aos botões e à sacola.

Toda listagem coloca cartões com fotos antes dos cartões sem fotos. **Mais vendidos** soma as unidades dos últimos 90 dias nas variantes filtradas, segundo as vendas importadas da filial, com dedução das devoluções reconhecidas. **Novidades** usa a data de cadastro no ERP. A ordenação por preço usa o menor preço entre as variantes filtradas e deixa produtos sob consulta no fim do respectivo grupo de fotos. A ordenação por desconto usa o maior desconto entre as variantes filtradas. Lojas com preços ocultos oferecem a ordem do catálogo, mais vendidos e novidades.

## Curtidas e contatos

A vitrine oferece o cadastro com nome opcional e celular brasileiro com DDD. O botão **Cadastrar** abre o formulário a qualquer momento. A vitrine sugere o cadastro novamente após 30 dias se a pessoa continuar sem cadastro no navegador. O cadastro e as curtidas são vinculados ao navegador e à loja. O aceite separado de ofertas pelo WhatsApp inscreve o celular nas comunicações da loja. **Curtidas** filtra o catálogo pelas escolhas ativas.

Em **Vitrine digital → Atividade**, a equipe autorizada vê os contatos inscritos e descadastrados. O descadastro cancela o envio de ofertas e desativa as curtidas daquele navegador. Um novo aceite explícito volta a inscrever o celular. O nome e o celular ficam criptografados no PostgreSQL. Selecionar um contato abre seu histórico de peças curtidas e descurtidas. Cada celular conta uma vez por peça e a ordem segue as curtidas ativas. A barra mostra as curtidas e as descurtidas em cores distintas, com contagens para ambas. O recurso é independente do aceite da análise de navegação.

A revisão **0025** adiciona colunas opcionais e mantém os cadastros e as curtidas existentes. Faça o [backup pré-release](OPERATIONS.md#configuration-changes-and-rollback). Uma volta à versão anterior exige restaurar um backup compatível antes de reabrir a vitrine, pois o código antigo exclui registros e ignora o estado de descadastro.

## Normalização da marca

Em **Administração → Marcas das vitrines → Normalização dos campos do catálogo**, escolha a origem de **Categoria** e configure regras para cada campo. Use as regras da classificação para apresentar o mesmo rótulo em **Categoria** e no filtro de origem. [Guia de normalização e regras avançadas](CATALOG-CONFIGURATION.md#normalizar-campos-na-marca).

## Atividade da vitrine

Na loja habilitada, o visitante escolhe **Permitir análise** ou **Recusar**. A preferência também pode ser alterada em **Preferências de privacidade**. O catálogo, a sacola e os links continuam disponíveis em ambas as escolhas. O navegador guarda apenas a preferência por loja. Cada página autorizada gera uma visita aleatória em memória, com duração máxima de duas horas. Global Privacy Control e Do Not Track desativam a coleta.

Em **Vitrine digital → Atividade**, proprietários e gerentes da loja podem acompanhar as visitas que aceitaram análise, refinamentos do catálogo, produtos mais clicados, pausas, variantes adicionadas, localização estimada e tempo de navegação. O relatório começa nos últimos sete dias e permite selecionar datas dentro dos últimos 31 dias no fuso da loja. O fluxo deduplica cada etapa por visita. O envio pela sacola e a consulta pelo produto são caminhos separados. Uma visita pode usar ambos. O clique abre o WhatsApp e representa intenção de consultar. As medianas exigem três visitas com observações válidas. A localização mostra locais aproximados com ao menos três visitas e informa a cobertura desconhecida.

Uma pausa significa pelo menos 50% da área alcançável do cartão visível por 1,5 segundo depois de 250 ms sem rolagem. Um único observador acompanha os cartões. Em telas pequenas, a área alcançável considera o tamanho da tela e do cartão. Um cartão que permanece visível antes da primeira rolagem da lista é registrado separadamente. O tempo do detalhe conta apenas enquanto o diálogo está aberto e a aba visível. Veja os [eventos, limites e requisitos do piloto](OPERATIONS.md#storefront-activity-pilot).

## Imagens por agente local

Use o host da sua instalação e o caminho **API de imagens desta loja**, exibido no painel. Passe a chave ao agente como segredo `FQ_ASSET_KEY`. A chave acessa a lista de produtos e altera imagens da loja. A disponibilidade é determinada pelo estoque da loja.

```sh
FQ_ORIGIN=https://app.franquiliza.com.br
FQ_STORE_ID='<id da loja mostrado no caminho da API>'
FQ_STORE_API="$FQ_ORIGIN/api/v1/stores/$FQ_STORE_ID"

printf 'Authorization: Bearer %s\n' "$FQ_ASSET_KEY" |
  curl --fail-with-body --silent --show-error --header @- \
    "$FQ_STORE_API/storefront/assets?limit=100"
```

A resposta contém `asset_prefix`, `public_asset_base`, `products` e `next_after`. Passe `after=next_after` para continuar. Use `q` para buscar por nome ou pelo ID da origem, SKU ou referência exatos. Quando disponíveis, esses identificadores e a categoria e variantes ajudam a conferir a correspondência com a fonte. Use o `id` da linha retornada para gravar a imagem.

Em **Vitrine digital → Imagens → Imagem por URL**, procure um produto e informe a URL HTTPS da foto. A vitrine baixa e guarda uma cópia, com a mesma normalização do envio de arquivo. Para enviar arquivos por agente, baixe a imagem de uma fonte cujo conteúdo você pode usar. Envie JPEG, PNG ou WebP estático de até 5 MiB e 12 megapixels. O servidor redimensiona para até 1.600 px por lado, normaliza para WebP e elimina os metadados. O cabeçalho opcional `X-Source-URL` registra a origem HTTPS no catálogo interno.

```sh
FQ_PRODUCT_ID='<id retornado pela API>'
FQ_IMAGE_API="$FQ_STORE_API/products/$FQ_PRODUCT_ID/image"
FQ_SOURCE_URL='https://cdn.example.org/images/product.jpg'

printf 'Authorization: Bearer %s\n' "$FQ_ASSET_KEY" |
  curl --fail-with-body --silent --show-error --header @- \
    --request PUT --header 'Content-Type: image/jpeg' \
    --header "X-Source-URL: $FQ_SOURCE_URL" --data-binary @product.jpg "$FQ_IMAGE_API"
```

- `PUT …/image/link` com `{"url":"https://…"}` vincula diretamente uma imagem de um CDN permitido por `ERP_MEDIA_ALLOWED_HOSTS` ou pela lista padrão do catálogo. A plataforma baixa a imagem, armazena a versão WebP e conserva a URL de origem no catálogo interno. Para outros domínios, baixe e envie o arquivo.
- `DELETE …/image` remove a imagem gerenciada e restaura o comportamento de mídia anterior. Repetir um envio igual mantém a mesma imagem. O ERP não sobrescreve esses arquivos.
- O caminho público segue `/api/v1/public/stores/{slug}/assets/{pasta}/{id}/{hash}.webp`. A plataforma escolhe o destino a partir da marca atribuída à loja. Alterar a pasta ou a marca atualiza os caminhos sem mover arquivos. Uma imagem enviada fica pública enquanto o produto tiver estoque elegível. O painel usa a mesma imagem e a API canônica inclui a imagem gerenciada junto à galeria existente.

## Configuração de catálogo

Os padrões de vocabulário, filtro, retenção, estoque e mídia são definidos em [Configuração de catálogo por marca e loja](CATALOG-CONFIGURATION.md). Escolha seleção múltipla e retenção de forma independente. A vitrine reaplica os valores válidos do campo lembrado ao abrir.

## Biblioteca de mídia da marca

Vincule a loja a uma marca com biblioteca configurada. O catálogo aplica o estoque da loja e escolhe a galeria pela referência, atributos configurados ou código de barras. Use os papéis `model`, `complete` ou `part` para classificar fotos. As regras de caminho também são aplicadas à URL que deu origem a uma foto baixada. As galerias também aceitam vídeos MP4 ou WebM.

A prioridade é modelo, produto completo, foto sem classificação e detalhe. Os papéis explícitos, informados por URL em `photo_roles`, prevalecem sobre os marcadores de caminho da configuração de mídia da marca. Os empates conservam a ordem de origem. URLs que a vitrine pode exibir entram na ordenação de fotos antes da paginação, em qualquer filtro ou critério de ordenação. O cartão entra na grade quando a capa carrega. Se a capa falhar, a vitrine tenta a próxima foto da galeria. Os cartões sem fotos disponíveis aparecem após todos os cartões com fotos, inclusive os das páginas seguintes. Durante o detalhe, a lista preserva a posição e pausa o carregamento de páginas até a pessoa voltar a rolar ou escolher ver mais produtos.


A API de enriquecimento da marca fica em `/api/v1/admin/storefront/brands/{id}`. Use `PUT /policies/product_media` com até 100 registros no formato da [política de mídia](PI-SERVER-COMPATIBILITY.md), com `videos` opcional. A API baixa fotos HTTPS aprovadas antes de salvar a galeria. As URLs públicas gerenciadas referenciam arquivos armazenados. Para a Milon, use `{"$milon_color":"0452"}` ou `{"$barcode":"7891234567895"}` em `selector`. O envio binário em `PUT /assets/image` reutiliza a normalização de imagens e devolve um caminho público por hash para a galeria. O mesmo arquivo enviado à mesma marca ocupa um registro. Use `GET /policies/product_media` para conferir os totais. Reenviar a mesma política mantém a data e o autor da última alteração.

### Transferência única do PiServer

Use o contêiner **varejonline-bi** da pilha PiServer para exportar as galerias verificadas e o índice de fotos vindas de catálogos. A consulta de origem é somente leitura. Guarde o manifesto em diretório privado, pois ele pode conter URLs assinadas.

```sh
umask 077
ssh pc 'cd ~/pi-server && docker compose exec -T -e PI_MEDIA_BRAND_FILTER=milon varejonline-bi python -' \
  < scripts/storefront/pi_media_export.py > milon-media.json
python3 scripts/storefront/import_brand_media.py milon-media.json --profile scripts/storefront/profiles/legacy-media.json --stage-dir milon-media
```

A preparação baixa os arquivos do PiServer e dos CDNs aprovados. A importação associa as galerias às cópias gerenciadas pelo Franquiliza. Se uma foto sumiu da origem, a importação continua quando a galeria ainda contém outra foto. O PiServer exporta fotos de produtos e não publicou vídeos no catálogo consultado.

Para gravar, use um token de administrador da plataforma e a chave `python -m app.brand_media_key milon` executada no contêiner **worker**. Preserve a saída em arquivo privado. A chave dura uma hora e autoriza somente as rotas de mídia da marca. Execute o importador com o mesmo manifesto e diretório da preparação. Revogue a chave com `python -m app.brand_media_key milon --revoke` no mesmo worker quando terminar.

```sh
python3 scripts/storefront/import_brand_media.py milon-media.json --profile scripts/storefront/profiles/legacy-media.json \
  --stage-dir milon-media --origin https://app.franquiliza.com.br < milon-import.key
```

Confirme o total no retorno da API, a cobertura na vitrine e a leitura de uma foto gerenciada. Novas lojas vinculadas à marca encontram as galerias assim que o estoque dos SKUs correspondentes estiver disponível.

## Índice de leitura da vitrine

A revisão **0015** acrescenta um índice parcial de estoque atual e um catálogo de leitura por loja. O worker reconstrói as variantes elegíveis após alterações de estoque, produto ou configuração. A versão publicada reúne o saldo, o grupo do cartão, o texto de busca e os valores de filtro. A revisão **0016** acrescenta a data de cadastro das variantes ao catálogo e inicializa a tabela de nomes de campos observados por loja. O ERP registra novos campos durante a sincronização para que a configuração possa carregá-los diretamente. A consulta pública filtra e pagina o catálogo de leitura no PostgreSQL e carrega fotos e preços atuais para os cartões da página.

Alterações no ERP invalidam o catálogo de leitura na mesma transação que grava os dados canônicos. Enquanto o worker reconstrói o índice, a vitrine consulta esses dados diretamente. A ordenação por preço, desconto, mais vendidos ou perfil de seis critérios usa a consulta canônica. A revisão **0021** adiciona a presença de fotos ao índice e agenda a republicação. A disponibilidade continua sujeita ao estoque atualizado de cada loja.

A migração cria o índice de estoque de forma concorrente e agenda a carga inicial das lojas existentes. Aguarde o worker publicar as primeiras versões e confirme a vitrine e a atualização após uma sincronização. O retorno para a versão anterior mantém as tabelas derivadas. Uma nova ativação invalida as versões publicadas e agenda outra carga a partir do ERP.

## Operação

A revisão **0021** adiciona preferências da marca e as tabelas de cadastro e curtidas. A ativação usa o backup de pré-release. O cadastro usa a chave de criptografia padrão da instalação. Consulte o [procedimento do ERP](runbooks/VAREJONLINE.md#share-the-milon-directory) para publicar produtos por marca e reverter o roteamento caso seja necessário voltar a uma versão anterior.


As revisões aditivas **0006**, **0007**, **0014**, **0015** e **0016** preservam os registros e as marcas já cadastradas. As imagens ficam no PostgreSQL e entram nos backups normais. Use o [backup pré-release e o procedimento de retorno](OPERATIONS.md) para ativar. A versão anterior da aplicação pode rodar com as tabelas e colunas adicionais. Para reverter a revisão do banco use o [procedimento de recuperação](runbooks/BACKUPS.md).
