"use client";

import { useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import {
  AnalysisGrid,
  ContextHelp,
  DataPanel,
} from "@/components/system/blocks";
import {
  brl,
  day,
  fmt,
  gradeLabel,
  monthLabel,
  percent,
  type Cohorts,
  type ForecastGrade,
  type Plan,
} from "./seasonal-types";
import s from "./seasonal.module.css";

const cohortNames = {
  new: "Novos observados",
  returning: "Recorrentes",
  indeterminate: "Primeira compra inconclusiva",
  anonymous: "Anônimos",
};

function CohortTable({ cohorts }: { cohorts: Cohorts }) {
  return (
    <SortableDataTable
      minWidth={990}
      rowKey="label"
      rows={Object.entries(cohorts).map(([key, row]) => ({
        ...row,
        label: cohortNames[key as keyof Cohorts],
      }))}
      columns={[
        { key: "label", label: "Grupo", width: 155 },
        {
          key: "customers",
          label: "Clientes",
          width: 75,
          render: (_, row) => fmt(row.customers),
        },
        {
          key: "projected_customers",
          label: "Clientes previstos",
          width: 127,
          render: (_, row) => fmt(row.projected_customers),
        },
        { key: "orders", label: "Compras", width: 80 },
        {
          key: "frequency",
          label: "Compras por cliente",
          width: 141,
          render: (_, row) => fmt(row.frequency),
        },
        {
          key: "basket",
          label: "Unid. por compra",
          width: 123,
          render: (_, row) => fmt(row.basket),
        },
        {
          key: "pieces",
          label: "Unid. vendidas",
          width: 111,
          render: (_, row) => fmt(row.pieces),
        },
        {
          key: "gross_unit",
          label: "Preço bruto médio",
          width: 133,
          render: (_, row) => brl(row.gross_unit),
        },
        {
          key: "discount",
          label: "Desconto aplicado",
          width: 135,
          render: (_, row) => percent(row.discount),
        },
      ]}
    />
  );
}

function HistoryTable({ plan }: { plan: Plan }) {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const term = search.trim().toLocaleLowerCase("pt-BR");
  const rows = plan.history.rows.filter((row) =>
    [
      row.collection,
      monthLabel(row.month),
      row.model,
      ...row.grade,
      ...row.skus,
    ].some((label) => label.toLocaleLowerCase("pt-BR").includes(term)),
  );
  const size = 30;
  return (
    <>
      <DataPanel
        title="Vendas por mês de calendário"
        span="full"
        help={
          <p>
            Venda pela data do pedido e coleção pelo cadastro do SKU. A grade
            preserva categoria, tamanho, gênero e unidade de venda.{" "}
            {plan.classification_source}.
          </p>
        }
      >
        <div className={s.stack}>
          <Input
            label="Filtrar por mês, coleção, grade, modelo ou SKU"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
          />
          <SortableDataTable
            minWidth={690}
            rows={rows.slice(page * size, (page + 1) * size)}
            rowKey={(row) =>
              JSON.stringify([row.month, row.collection, row.grade, row.model])
            }
            columns={[
              {
                key: "month",
                label: "Mês da venda",
                render: (_, row) => monthLabel(row.month),
              },
              { key: "collection", label: "Coleção do produto" },
              {
                key: "grade",
                label: "Grade",
                render: (_, row) => gradeLabel(row.grade),
              },
              {
                key: "model",
                label: "Modelo e SKUs",
                render: (_, row) => (
                  <span className={s.rowHelp}>
                    {row.model || "—"}{" "}
                    {row.skus.length > 0 && (
                      <ContextHelp label={`SKUs do modelo ${row.model}`}>
                        <p>{row.skus.join(", ")}</p>
                      </ContextHelp>
                    )}
                  </span>
                ),
              },
              {
                key: "pieces",
                label: "Unidades",
                render: (_, row) => fmt(row.pieces),
              },
            ]}
            emptyMessage="Nenhuma venda encontrada para este filtro."
          />
          {(rows.length > size ||
            plan.history.count > plan.history.rows.length) && (
            <div className={s.actions}>
              <span>
                {fmt(rows.length)} combinações
                {plan.history.count > plan.history.rows.length &&
                  ` · ${fmt(plan.history.count)} na origem; recorte pelos meses mais recentes`}
              </span>
              <Button
                type="button"
                variant="secondary"
                disabled={!page}
                onClick={() => setPage(page - 1)}
              >
                Anterior
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={(page + 1) * size >= rows.length}
                onClick={() => setPage(page + 1)}
              >
                Próxima
              </Button>
            </div>
          )}
        </div>
      </DataPanel>
      <DataPanel
        title="Coleções observadas"
        detail="Rótulos e anos do cadastro do produto"
        span="full"
      >
        <SortableDataTable
          minWidth={550}
          rowKey="raw"
          rows={plan.history.labels}
          columns={[
            {
              key: "raw",
              label: "Rótulo",
              render: (_, row) => row.raw || "Sem coleção",
            },
            {
              key: "family",
              label: "Família",
              render: (_, row) => row.family || "Não mapeada",
            },
            {
              key: "year",
              label: "Ano",
              render: (_, row) => row.year ?? "Em aberto",
            },
            { key: "products", label: "Produtos" },
            {
              key: "sales",
              label: "Unidades vendidas",
              render: (_, row) => fmt(row.sales),
            },
          ]}
        />
      </DataPanel>
    </>
  );
}

function GradeEvidence({ row }: { row: ForecastGrade }) {
  const baseline = {
    exact_grade: "Grade exata no período comparável",
    sparse_exact_grade:
      "Poucas compras na grade exata. Preço agrupado na própria grade.",
    blended_exact_grade:
      "Poucas compras. Média do período comparável e da mesma grade na temporada anterior.",
  }[row.baseline];
  return (
    <ContextHelp
      label={`Evidências da grade ${gradeLabel(row.grade)}`}
      summary={baseline}
    >
      <p>{baseline}</p>
      <p>
        {fmt(row.historical)} unidades em {fmt(row.orders)} compras no
        comparável.
      </p>
      <p>
        {brl(row.gross)} brutos e {brl(row.net)} líquidos previstos.
      </p>
      {row.fit.length > 0 && (
        <ul>
          {row.fit.map((fit) => (
            <li key={fit.from}>
              {monthLabel(fit.from)} · {fmt(fit.predicted)} unid. previstas,{" "}
              {fmt(fit.actual)} realizadas
            </li>
          ))}
        </ul>
      )}
      <p>
        {row.rmse !== null
          ? `Raiz do erro quadrático médio de ${fmt(row.rmse)} unid.`
          : "Reserva final por premissa do cenário."}
      </p>
      {row.carryover.length > 0 && (
        <ul>
          {row.carryover.map((item) => (
            <li key={item.model}>
              {item.model} · {item.skus.join(", ")} · saldo compatível de{" "}
              {fmt(item.remaining)} unid. e {item.units} aprovada(s) pela taxa
            </li>
          ))}
        </ul>
      )}
    </ContextHelp>
  );
}

export function ForecastResults({ plan }: { plan: Plan }) {
  const report = plan.forecast;
  return (
    <AnalysisGrid inset={false}>
      <DataPanel
        title="Demanda prevista"
        metric={fmt(report.pieces)}
        detail="Unidades comerciais"
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Vendas líquidas previstas"
        metric={brl(report.net)}
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Vendas brutas previstas"
        metric={brl(report.gross)}
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Coortes observadas"
        span="full"
        detail={`${day(report.from)} a ${day(report.through)} · Identificação de ${percent(report.identity_coverage)} das unidades · Preço observado para ${percent(report.priced_coverage)}`}
        help={
          <>
            <p>
              Compradores identificados × compras por comprador × unidades por
              compra × preço bruto médio, ajustado por inflação e desconto.
              Compras anônimas usam o número observado de pedidos. Totais de
              clientes são únicos por loja.
            </p>
            <p>
              Uma compra anterior ao período identifica um recorrente. Para
              classificar a primeira compra observada como nova, a origem
              precisa abranger pelo menos {report.required_lookback_days} dias
              antes do comparável. A janela visível tem{" "}
              {fmt(report.lookback_days)} dias.
            </p>
            <p>
              O valor usa a base comercial do pedido, com desconto de linha,
              rateio e devoluções vinculadas. Ajustes fiscais e trocas são
              contabilizados separadamente nos relatórios operacionais.
            </p>
          </>
        }
      >
        {!report.covered ? (
          <Alert
            tone="warning"
            title="Período comparável sem cobertura completa"
          >
            Histórico observado de {day(report.history_start)} a{" "}
            {day(report.history_through)}.
          </Alert>
        ) : report.pieces === null ? (
          <Alert
            tone="info"
            title="Nenhuma venda da coleção nos meses comparáveis"
          />
        ) : (
          <CohortTable cohorts={report.cohorts} />
        )}
        {report.unlinked_returns > 0 && (
          <Alert tone="warning" title="Devoluções sem vínculo suficiente">
            {fmt(report.unlinked_returns)} linhas de devolução permanecem fora
            do ajuste. {fmt(report.returned_units)} unidades vinculadas foram
            deduzidas no histórico consultado.
          </Alert>
        )}
      </DataPanel>
      <DataPanel
        title="Previsão por grade"
        span="full"
        help="Grades com menos de cinco compras podem usar a mesma grade da temporada anterior. A reserva final usa dois pares históricos completos quando disponíveis."
      >
        <SortableDataTable
          minWidth={725}
          rows={plan.grades}
          rowKey={(row) => JSON.stringify(row.grade)}
          columns={[
            {
              key: "grade",
              label: "Grade",
              render: (_, row) => (
                <span className={s.rowHelp}>
                  {gradeLabel(row.grade)} <GradeEvidence row={row} />
                </span>
              ),
            },
            {
              key: "historical",
              label: "Histórico",
              render: (_, row) => fmt(row.historical),
            },
            {
              key: "pieces",
              label: "Unid. previstas",
              render: (_, row) => fmt(row.pieces),
            },
            {
              key: "net",
              label: "Vendas líquidas",
              render: (_, row) => brl(row.net),
            },
            {
              key: "buffer_basis",
              label: "Base da reserva",
              render: (_, row) =>
                row.buffer_basis === "rmse" ? "Erro histórico" : "Premissa",
            },
          ]}
          emptyMessage="As grades aparecem quando há vendas no período comparável."
        />
      </DataPanel>
      <DataPanel title="Janelas históricas" span="full">
        <SortableDataTable
          minWidth={480}
          rows={report.periods}
          rowKey="from"
          columns={[
            { key: "from", label: "Início", render: (_, row) => day(row.from) },
            {
              key: "through",
              label: "Fim",
              render: (_, row) => day(row.through),
            },
            {
              key: "pieces",
              label: "Unidades",
              render: (_, row) => fmt(row.pieces),
            },
            {
              key: "covered",
              label: "Histórico",
              render: (_, row) => (row.covered ? "Coberto" : "Incompleto"),
            },
          ]}
        />
      </DataPanel>
      <HistoryTable plan={plan} />
    </AnalysisGrid>
  );
}

export function StockResults({ plan }: { plan: Plan }) {
  const stock = plan.inventory;
  return (
    <AnalysisGrid inset={false}>
      <DataPanel
        title="Meta com reserva final"
        metric={plan.forecast.covered ? fmt(stock.target) : "—"}
        detail="Unidades comerciais"
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Saldo reaproveitado"
        metric={stock.stock_date ? fmt(stock.usable) : "—"}
        detail={
          stock.stock_date ? day(stock.stock_date) : "Sem posição na data-base"
        }
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Meta de compra"
        metric={plan.forecast.covered ? fmt(stock.gap) : "—"}
        detail="Unidades comerciais"
        span="third"
      >
        {null}
      </DataPanel>
      <DataPanel
        title="Consumo até a temporada"
        span="full"
        help={
          <p>
            O mesmo mês no ano anterior estima consumo ordinário. O evento usa
            demanda adicional sobre as vendas daquele mês. No primeiro mês a
            projeção cobre os dias após a data-base. As baixas são limitadas
            pelo estoque disponível do SKU ou modelo e da grade.
          </p>
        }
      >
        {!stock.stock_date && (
          <Alert title="Estoque da data-base indisponível" tone="warning">
            A meta está sem crédito de reaproveitamento.
          </Alert>
        )}
        {stock.reservations_unknown > 0 && (
          <Alert title="Reservas incompletas" tone="warning">
            {fmt(stock.reservations_unknown)} posições usam saldo físico sem
            reserva registrada.
          </Alert>
        )}
        {stock.unverified_consumption && (
          <Alert title="Consumo histórico incompleto" tone="warning">
            O saldo fica sem crédito de reaproveitamento.
          </Alert>
        )}
        <SortableDataTable
          minWidth={760}
          rowKey="month"
          rows={stock.months}
          columns={[
            {
              key: "month",
              label: "Mês previsto",
              render: (_, row) => monthLabel(row.month),
            },
            {
              key: "historical_month",
              label: "Mês de referência",
              render: (_, row) => monthLabel(row.historical_month),
            },
            {
              key: "regular",
              label: "Demanda ordinária",
              render: (_, row) => (row.covered ? fmt(row.regular) : "—"),
            },
            {
              key: "deep_discount_history",
              label: "Desconto alto histórico",
              render: (_, row) =>
                row.covered ? fmt(row.deep_discount_history) : "—",
            },
            {
              key: "event",
              label: "Demanda de evento",
              render: (_, row) => (row.covered ? fmt(row.event) : "—"),
            },
            {
              key: "regular_consumed",
              label: "Baixa ordinária",
              render: (_, row) =>
                row.covered ? fmt(row.regular_consumed) : "—",
            },
            {
              key: "event_consumed",
              label: "Baixa no evento",
              render: (_, row) => (row.covered ? fmt(row.event_consumed) : "—"),
            },
          ]}
          emptyMessage="Sem meses entre a data-base e o início da temporada."
        />
      </DataPanel>
      <DataPanel
        title="Necessidades por grade"
        span="full"
        help="Meta igual à demanda mais a reserva final, arredondada para unidade inteira. A compra deduz o saldo reaproveitável. O valor de varejo da compra usa o preço líquido previsto."
      >
        <SortableDataTable
          minWidth={850}
          rowKey={(row) => JSON.stringify(row.grade)}
          rows={plan.grades}
          columns={[
            {
              key: "grade",
              label: "Grade",
              render: (_, row) => (
                <span className={s.rowHelp}>
                  {gradeLabel(row.grade)} <GradeEvidence row={row} />
                </span>
              ),
            },
            {
              key: "pieces",
              label: "Demanda",
              render: (_, row) => fmt(row.pieces),
            },
            {
              key: "safety_units",
              label: "Reserva final",
              render: (_, row) => fmt(row.safety_units),
            },
            {
              key: "stock",
              label: "Saldo após reserva",
              render: (_, row) => fmt(row.stock),
            },
            { key: "usable", label: "Reaproveitado" },
            { key: "gap", label: "Comprar" },
            {
              key: "gap_retail",
              label: "Varejo estimado",
              render: (_, row) => brl(row.gap_retail),
            },
          ]}
        />
      </DataPanel>
    </AnalysisGrid>
  );
}
