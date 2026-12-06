"use client";

import type { CSSProperties } from "react";
import { MessageCircle } from "lucide-react";
import { ExternalAction } from "@/components/workspace/ui";
import { StorefrontCatalog } from "./storefront-catalog";
import {
  defaultTheme,
  storefrontFontSizes,
  storefrontFonts,
  type PublicStore,
} from "@/lib/storefront";
import s from "./storefront.module.css";

export function Storefront({ shop }: { shop: PublicStore }) {
  const theme = shop.brand?.theme ?? defaultTheme;
  const editorial = theme.catalog_style === "editorial";
  const brandStyle = {
    "--background": theme.background,
    "--surface": theme.surface,
    "--surface-raised": theme.surface,
    "--foreground": theme.foreground,
    "--accent": theme.accent,
    "--font-body": storefrontFonts[theme.body_font].family,
    "--font-display": storefrontFonts[theme.heading_font].family,
    "--store-body-size": `${(theme.body_font_size ?? storefrontFontSizes.body_font_size.default) / 16}rem`,
    "--store-heading-size": `${(theme.heading_font_size ?? storefrontFontSizes.heading_font_size.default) / 16}rem`,
    "--store-columns": theme.product_columns,
  } as CSSProperties;
  const contact = shop.details.whatsapp.trim();
  const digits = contact.replace(/\D/g, "");
  const phone = !contact.startsWith("+") && /^\d{10,11}$/.test(digits) ? `55${digits}` : digits;
  const whatsapp = /^[1-9]\d{11,14}$/.test(phone)
    ? (message: string) => `https://wa.me/${phone}?text=${encodeURIComponent(message)}`
    : undefined;
  const contactHref = whatsapp?.(`Olá! Gostaria de falar com a ${shop.name}.`);
  const hasAnnouncement = Boolean(theme.announcement || shop.copy?.announcement);
  const headerContact = !editorial || hasAnnouncement ? contactHref : undefined;
  const hasStoreInfo =
    shop.details.address || shop.details.hours || shop.details.instagram;

  return (
    <div
      className={s.storefront}
      data-fq-storefront-ready="true"
      data-catalog-style={theme.catalog_style ?? "standard"}
      style={brandStyle}
    >
      <a className={s.skipLink} href="#catalog">Ir para os produtos</a>
      {hasAnnouncement ? (
        <div className={s.contactBar}>
          <p className={s.announcement}>
            {theme.announcement && <strong>{theme.announcement}</strong>}
            {shop.copy?.announcement && <span>{shop.copy.announcement}</span>}
          </p>
        </div>
      ) : editorial && contactHref && (
        <div className={s.contactBar}>
          <a href={contactHref} target="_blank" rel="noreferrer">
            <MessageCircle size={15} strokeWidth={1.7} aria-hidden="true" />
            Fale com a loja pelo WhatsApp
          </a>
        </div>
      )}
      <div className={s.page}>
        <StorefrontCatalog
          key={shop.slug}
          shop={shop}
          style={brandStyle}
          whatsapp={whatsapp}
          header={(controls) => (
            <header className={s.header} data-align={theme.header_alignment}>
              <div className={s.identity} data-has-logo={Boolean(theme.logo_url)}>
                {theme.logo_url && (
                  <img
                    className={s.logo}
                    src={theme.logo_url}
                    alt={shop.brand?.name ?? ""}
                    referrerPolicy="no-referrer"
                  />
                )}
                <h1>{shop.name}</h1>
              </div>
              {(headerContact || controls) && (
                <div className={s.headerActions}>
                  {headerContact && (
                    <a
                      className={s.headerContact}
                      aria-label="Falar com a loja"
                      href={headerContact}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <MessageCircle
                        size={18}
                        strokeWidth={1.7}
                        aria-hidden="true"
                      />
                      <span>Contato</span>
                    </a>
                  )}
                  {controls}
                </div>
              )}
            </header>
          )}
          banner={
            theme.banner_url && (
              <img
                className={s.banner}
                src={theme.banner_url}
                alt=""
                referrerPolicy="no-referrer"
              />
            )
          }
        />
        {hasStoreInfo && (
          <footer className={s.contact}>
            <div>
              <h2>Sobre a loja</h2>
              {shop.details.address && <p>{shop.details.address}</p>}
              {shop.details.hours && <p>{shop.details.hours}</p>}
            </div>
            <div className={s.contactActions}>
              {shop.details.address && (
                <ExternalAction
                  href={
                    "https://www.google.com/maps/search/?api=1&query=" +
                    encodeURIComponent(shop.details.address)
                  }
                >
                  Como chegar
                </ExternalAction>
              )}
              {shop.details.instagram && (
                <ExternalAction
                  href={
                    "https://www.instagram.com/" +
                    encodeURIComponent(shop.details.instagram)
                  }
                >
                  Instagram
                </ExternalAction>
              )}
            </div>
          </footer>
        )}
      </div>
    </div>
  );
}
