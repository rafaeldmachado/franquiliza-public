import type { BiFormat } from "./bi-types";

export const numeric = new Set<BiFormat>([
  "money",
  "number",
  "integer",
  "percent",
]);
export function biNumber(value: unknown): number | null {
  if (value == null || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}
export function biValue(
  value: unknown,
  format: BiFormat,
  currency: string,
  timezone = "America/Sao_Paulo",
) {
  if (value == null || value === "") return "Indisponível";
  if (format === "boolean") return value ? "Sim" : "Não";
  if (format === "datetime")
    return new Intl.DateTimeFormat("pt-BR", {
      dateStyle: "short",
      timeStyle: "short",
      timeZone: timezone,
    }).format(new Date(String(value)));
  if (format === "date")
    return String(value).slice(0, 10).split("-").reverse().join("/");
  if (numeric.has(format)) {
    const number = biNumber(value);
    if (number === null) return "Indisponível";
    return new Intl.NumberFormat(
      "pt-BR",
      format === "money"
        ? { style: "currency", currency }
        : format === "percent"
          ? { style: "percent", maximumFractionDigits: 1 }
          : { maximumFractionDigits: format === "integer" ? 0 : 2 },
    ).format(number);
  }
  if (typeof value === "string" && value.startsWith("[")) {
    try {
      const contacts: unknown = JSON.parse(value);
      if (Array.isArray(contacts))
        return (
          contacts
            .map((contact) =>
              typeof contact === "object" && contact !== null
                ? `${contact.ddi ? `+${contact.ddi} ` : ""}${contact.ddd ? `(${contact.ddd}) ` : ""}${contact.numero || ""}`
                : String(contact),
            )
            .filter(Boolean)
            .join("; ") || "Não informado"
        );
    } catch {
      /* Legacy text remains readable when it is not JSON. */
    }
  }
  const labels: Record<string, string> = {
    whatsapp: "WhatsApp",
    phone: "Telefone",
    email: "Email",
    in_person: "Presencial",
    no_response: "Sem resposta",
    not_now: "Sem interesse agora",
    interested: "Interesse / pediu opções",
    callback: "Retorno combinado",
    purchase_reported: "Compra relatada",
    opt_out: "Não deseja contato",
    invalid_contact: "Contato inválido",
    consent_restored: "Autorizou retomar contato",
    incoming: "Entrada",
    outgoing: "Saída",
    purchase_order: "Pedido de compra",
    inbound_movement: "Entrada física",
    issued: "Registrado",
    open: "Em aberto",
    partial: "Parcial",
    settled: "Baixado",
    legacy_bi_net: "Receita ajustada",
    commercial_net: "Valor comercial",
    canceled: "Cancelado",
  };
  return labels[String(value)] || String(value);
}
