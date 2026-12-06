"use client";

import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import { useResource } from "@/hooks/use-resource";
import { storefrontPath } from "@/lib/storefront";
import { StorefrontAgent, StorefrontPhotoLink } from "./storefront-agent";
import { StorefrontAnalytics, StorefrontInterests } from "./storefront-analytics";
import { StorefrontDiscounts } from "./storefront-discounts";
import {
  DisplaySettings,
  MerchandisingSettings,
  type Merchandising,
} from "./storefront-merchandising";
import { StorefrontSettingsSection } from "./storefront-settings";
import { ExternalAction, LoadState, PageHeading } from "./ui";
import { can, type Store } from "./types";
import s from "./workspace.module.css";

export function Catalog({ store }: { store: Store }) {
  const storeSettings = can(store, "store:read");
  const editor = can(store, "catalog:write");
  const analytics = can(store, "storefront_analytics:read");
  const storeApi = `/stores/${encodeURIComponent(store.id)}`;
  const base = `${storeApi}/storefront`;
  const resource = useResource<Merchandising>(
    editor ? base + "/merchandising" : null,
  );

  return (
    <>
      <PageHeading
        title="Vitrine digital"
        action={
          <ExternalAction href={storefrontPath(store.slug)}>
            Ver loja pública
          </ExternalAction>
        }
      />
      {(storeSettings || editor || analytics) && (
        <Tabs defaultValue={storeSettings || editor ? "publishing" : "analytics"}>
          <TabsList aria-label="Vitrine digital">
            {(storeSettings || editor) && <TabsTrigger value="publishing">Publicação</TabsTrigger>}
            {analytics && <TabsTrigger value="analytics">Atividade</TabsTrigger>}
            {editor && <TabsTrigger value="ordering">Ordenação</TabsTrigger>}
            {editor && <TabsTrigger value="discounts">Descontos</TabsTrigger>}
            {editor && <TabsTrigger value="images">Imagens</TabsTrigger>}
          </TabsList>
          <TabsContent value="publishing" className={s.stack}>
            {editor && (
              <LoadState
                error={resource.error}
                loading={!resource.data && resource.loading}
                retry={resource.reload}
              >
                {resource.data && (
                  <DisplaySettings
                    display={resource.data.display}
                    endpoint={base + "/display"}
                    reload={resource.reload}
                  />
                )}
              </LoadState>
            )}
            {storeSettings && <StorefrontSettingsSection store={store} />}
          </TabsContent>
          {analytics && (
            <TabsContent value="analytics" className={s.stack}>
              <StorefrontInterests key={store.id} endpoint={base + "/interests"} />
              <StorefrontAnalytics key={store.id} endpoint={base + "/analytics"} />
            </TabsContent>
          )}
          {editor && (
            <>
              <TabsContent value="ordering" className={s.stack}>
                <LoadState
                  error={resource.error}
                  loading={!resource.data && resource.loading}
                  retry={resource.reload}
                >
                  {resource.data && (
                    <MerchandisingSettings
                      data={resource.data}
                      storeApi={storeApi}
                      timezone={store.timezone}
                      reload={resource.reload}
                    />
                  )}
                </LoadState>
              </TabsContent>
              <TabsContent value="discounts" className={s.stack}>
                <StorefrontDiscounts
                  endpoint={base + "/discounts"}
                  timezone={store.timezone}
                />
              </TabsContent>
              <TabsContent value="images" className={s.stack}>
                <StorefrontPhotoLink key={store.id} store={store} />
                <StorefrontAgent store={store} />
              </TabsContent>
            </>
          )}
        </Tabs>
      )}
    </>
  );
}
