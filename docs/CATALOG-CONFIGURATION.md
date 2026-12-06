# Configuração de catálogo por marca e loja

A marca define vocabulário público, elegibilidade de estoque, mídia compartilhada e padrões de apresentação, planejamento sazonal e CRM. A loja herda cada seção da marca e pode substituir a seção inteira. Sem marca, a loja começa com estoque disponível, filtro de categoria quando houver dados e nenhuma preferência persistida.

## Escolher e agrupar filtros na loja

1. Abra **Vitrine digital → Publicação → Filtros e adição rápida**.
2. Escolha o filtro principal e os filtros adicionais. Ative **Seleção múltipla** para os filtros em que o visitante pode marcar mais de uma opção.
3. Abra **Grupos de opções** do filtro que deseja organizar. Cada filtro pode ter seu próprio campo de agrupamento e seus próprios grupos, com seleção simples ou múltipla. Em **Agrupar por**, escolha o campo que fornece os valores. Para agrupar **Tamanho** por **Grupo**, adicione grupos como **Calçados**, **Meias**, **Cintos** e **Roupas**. Em **Valores do grupo**, marque as classificações do catálogo que pertencem a cada grupo. A lista usa os rótulos normalizados pela marca e também inclui itens sem estoque.
4. Use **Subir** e **Descer** para ordenar os grupos e clique em **Salvar grupos**.

O mesmo tamanho pode aparecer em vários grupos. Por exemplo, selecionar `30` em **Calçados** encontra apenas os produtos daquele grupo com esse tamanho. Os produtos sem grupo definido ficam em **Outros**. Para agrupar pelos próprios valores do filtro, selecione **Valores do próprio filtro** e informe os rótulos separados por vírgulas ou quebras de linha.

Em regras avançadas, `presentation.filter_group_fields` mapeia o filtro para o campo de agrupamento. Por exemplo, `{"variant:TAMANHO": "classification:GRUPO"}`. Nesse caso, cada lista em `presentation.filter_groups` contém os rótulos normalizados de **Grupo**.

As opções aparecem recuadas abaixo do nome do grupo. A busca e os demais filtros ocultam valores incompatíveis e grupos vazios. Um valor já selecionado continua disponível para remoção. Se precisar lembrar a seleção, escolha um filtro estável em **Lembrar filtro neste navegador** e informe o prazo. Após mudar um rótulo, o navegador reaplica os valores salvos que ainda existem.

## Normalizar campos na marca

Em **Administração → Marcas das vitrines → Normalização dos campos do catálogo**, escolha a classificação que alimenta **Categoria** e use **Regras por campo (JSON)** para configurar quantos campos precisar. Use as chaves exibidas pela integração, como `classification:GRUPO`, `classification:CATEGORIA`, `classification:GENERO` ou `variant:TAMANHO`. Os nomes dos atributos variam entre ERPs. Salve a marca e confira os filtros da loja.

Este exemplo usa **GRUPO** como origem de **Categoria** e ajusta quatro campos:

```json
{
  "classification:GRUPO": {
    "rules": [
      { "contains": ["SHORT-SAIA", "SHORT SAIA"], "label": "Short-saia" },
      { "contains": ["SHORT"], "label": "Short" }
    ],
    "fallback": "Outros"
  },
  "classification:CATEGORIA": {
    "rules": [{ "equals": ["10 - VESTIDOS"], "label": "Vestidos" }]
  },
  "variant:TAMANHO": {
    "rules": [{ "equals": ["RN", "R.N."], "label": "Recém-nascido" }],
    "format": "age_in_months"
  },
  "classification:GENERO": { "format": "lowercase" }
}
```

- `equals` procura o valor completo. `contains` procura um trecho. A correspondência ignora maiúsculas e acentos. A primeira regra que encontrar um termo de qualquer uma das listas aplica o `label`. Coloque regras específicas antes das mais amplas.
- Sem correspondência, `fallback` fornece um único rótulo. Se não houver fallback, `format` permite escolher `lowercase`, `uppercase` ou `age_in_months`. Esse último converte `03A06M` em **3 a 6 meses** e `1M` em **1 mês**. Um número sem indicação de meses, como `28`, continua igual. Sem regra, fallback ou formato, o valor mantém a forma original.
- **Categoria** herda as regras da classificação escolhida. Use uma entrada `category` apenas se **Categoria** precisar de rótulos diferentes do filtro da classificação de origem.
- **Vocabulário da vitrine** troca termos literais em textos públicos e na busca. Use essa opção quando a mudança vale para todo o catálogo. Use **Regras por campo** quando a mudança se aplica a uma coluna específica.

As regras antigas de categoria aparecem nesse mesmo editor como regras da classificação de origem. Se a origem já tinha uma regra própria, a antiga aparece em `category`. Os valores armazenados no ERP são preservados. A API de marcas recebe `catalog_normalization` com `category_source`, `field_rules` e `replacements` em `PUT /api/v1/admin/storefront/brands/{id}`. Use a versão atual da marca.

## O que as regras avançadas configuram

**Regras avançadas da marca** edita `catalog_behavior`, o JSON dos padrões operacionais do catálogo. Cole um objeto JSON com as seções que a marca precisa implantar. Campos omitidos usam os padrões do sistema. Para alterar uma única seção, preserve as outras seções do documento atual.

| Chave | Quando usar |
| --- | --- |
| `presentation` | Definir filtros, grupos de opções, seleção múltipla, adição rápida e preferência lembrada por padrão. |
| `derived_facets` | Criar um filtro a partir do nome ou de outros campos. Cada regra tem `label`, `fields` e uma condição `equals`, `contains` ou `value_format: "age_in_months"`. Use `$name` para o nome do produto. |
| `field_labels` | Alterar o nome de um filtro. O valor da opção usa as regras de normalização da marca. |
| `variant_defaults` | Dar um valor de exibição a um atributo ausente em uma variante. Use o nome do atributo, sem o prefixo `variant:`. |
| `stock` | Escolher saldo disponível ou físico, quantidade mínima, unidades inteiras, serviços sem estoque e classificação de elegibilidade. |
| `media` | Autorizar origens de imagens, excluir fotos externas confirmadas como indisponíveis, interpretar separadores do SKU e reconhecer marcadores de foto. |
| `projection` | Escolher dados adicionais projetados na API. Cada saída aponta para uma lista de `fields` e pode ter `fallback`. |
| `seasonal` | Configurar campos da coleção, famílias e dimensões da grade em compras sazonais. |
| `forecast_calendar` | Configurar feriados, datas comerciais e janelas de efeito da previsão de fechamento de vendas. |
| `customer_traits` | Escolher os atributos exibidos no histórico de compras no CRM. |
| `recommendation_fields` | Escolher os campos usados como sinais nas recomendações de ofertas. |
| `customer_preferences` | Definir quais dimensões de compra permanecem relevantes para uma oferta e por quantos dias. |
| `legacy_variant` | Manter o campo de variante em integrações antigas que ainda leem esse formato. |

Exemplo de configuração de apresentação:

```json
{
  "presentation": {
    "secondary_filters": ["category", "variant:EMBALAGEM"],
    "multi_select": ["variant:EMBALAGEM"],
    "filter_groups": {
      "variant:EMBALAGEM": [
        { "label": "Recicláveis", "values": ["Papel", "Vidro"] },
        { "label": "Reutilizáveis", "values": ["Tecido"] }
      ]
    },
    "remembered_filter": "variant:EMBALAGEM",
    "retention_months": 3
  },
  "field_labels": { "variant:EMBALAGEM": "Embalagem" }
}
```

Em `media.excluded_image_paths`, informe as URLs HTTPS exatas das imagens que retornam erro permanente, com o caminho completo e sem parâmetros. Por exemplo, `["https://cdn.example.com/catalogo/antiga.jpg"]`. A exclusão compara o host e o caminho e continua funcionando quando a assinatura na URL muda. A vitrine calcula a prioridade de fotos e a paginação já com essa exclusão. Preserve as outras opções de `media` ao salvar. Remova o caminho da lista se a fonte voltar a servir a imagem. Use o escopo da loja para um problema local e o da marca para uma origem compartilhada.

Uma loja herda cada seção da marca. **Regras avançadas da loja** substitui uma seção inteira. Para voltar a herdar todos os padrões, envie um objeto vazio. O formulário **Filtros e adição rápida** tem prioridade sobre a seção `presentation` para essa loja. Na API, `GET /api/v1/stores/{id}/catalog-configuration` mostra as regras efetivas, as substituições e a versão. O `PUT` recebe `{"rules": {}, "version": 0}` com a versão atual e as seções a substituir.

A publicação das tabelas continua nas configurações de datasets da integração ERP. Publique separadamente cada recurso suportado, como produtos ou terceiros. Estoque, vendas, preços e permissões seguem o escopo da loja.

Os rascunhos sazonais preservam a grade e a unidade gravadas. A revisão 0022 registra os padrões usados pela marca que originou a configuração anterior, preserva as regras de categoria editadas, registra a taxonomia em lojas com rascunhos daquele perfil e solicita a reconstrução dos catálogos de leitura. O perfil da migração contém dados da marca e do sistema legado. Faça backup verificado antes do release. Para reverter a revisão, restaure o backup conforme o procedimento de migração em [Operações](OPERATIONS.md).

### Calendário da previsão de vendas

Em `forecast_calendar.events`, use `group` para reunir datas com o mesmo efeito esperado. O efeito é estimado pelas vendas observadas em relação a dias próximos do mesmo dia da semana. Coloque as regras específicas antes das janelas amplas. A primeira regra que abrange um dia prevalece.

| Tipo em `anchor` | Campos da data |
| --- | --- |
| `fixed` | `month` e `day` para uma data anual. |
| `weekday` | `month`, `weekday` (segunda = 0, domingo = 6) e `week` (1 a 4) para uma ocorrência no mês. |
| `easter` | Data da Páscoa gregoriana. Use `offset` para deslocar o evento em dias. |
| `date` | `on` no formato ISO, como `2027-05-12`, para um evento pontual. |

`offset` desloca a data em dias em qualquer tipo. `before` e `after` estendem a regra a dias vizinhos. Grupos com poucas observações ficam perto do comportamento normal. O peso padrão equivale a 2,5 observações neutras. `prior_weights` permite alterar esse peso por grupo, por exemplo para datas de fechamento conhecido. Uma data no calendário é um sinal de demanda. Fechamentos e reduções de atividade dependem do histórico da loja.

O [exemplo de calendário para Barueri](examples/forecast-calendar-br-sp-barueri.json) reproduz as datas testadas. Mescle a seção no JSON atual da marca ou da loja. O calendário da loja substitui a seção da marca por inteiro. Com a seção vazia, a previsão usa sazonalidade mensal e semanal. [Calendário nacional](https://legis.sigepe.gov.br/sigepe-bgp-ws-legis/legis-service/download/?id=0026440285-ALPDF%2F2025#page=1) · [Calendário municipal](https://portal.barueri.sp.gov.br/cidadao/conheca-barueri/feriados-municipais-de-barueri).


## Verificação

Use PostgreSQL 17 descartável com sufixo `_test`. Execute o conjunto de backend em [Handoff](HANDOFF.md#checks) e os fluxos de navegador abaixo.

```sh
npm --prefix frontend run test:workforce -- tests/storefront tests/workforce/seasonal.spec.ts
```

- [ ] Na vitrine de presentes, selecione embalagem e categoria. Recarregue e confirme que a embalagem permanece selecionada e que o catálogo abre com todas as categorias dessa embalagem.
- [ ] Na vitrine de vestuário, confira grupos normalizados, filtros combinados, foto inicial, compartilhamento e curtidas. Confira a restauração de múltiplos valores válidos.
- [ ] Configure um campo diferente em uma filial. Confirme que a vitrine e as recomendações da outra loja continuam usando sua configuração.
- [ ] Execute um cenário sazonal, confirme o estoque e as sugestões por grade, salve e exporte o pedido.
