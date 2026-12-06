"""Database definitions for indexed CRM reads of the routed ERP directory."""

NORMALIZED_PHONES = """
CREATE OR REPLACE FUNCTION public.crm_party_phones(attributes jsonb)
RETURNS text[] LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
SET search_path = pg_catalog AS $$
    SELECT COALESCE(array_agg(DISTINCT digits), ARRAY[]::text[])
    FROM (
        SELECT regexp_replace(raw, '[^0-9]', '', 'g') AS digits
        FROM (
            SELECT CASE
                WHEN jsonb_typeof(part)='object' AND coalesce(part->>'ddi','')<>''
                    THEN (part->>'ddi') || coalesce(part->>'ddd','') || coalesce(part->>'numero','')
                WHEN jsonb_typeof(part)='object' AND ltrim(part->>'numero') LIKE '+%' THEN part->>'numero'
                WHEN jsonb_typeof(part)='string' AND ltrim(part#>>'{}') LIKE '+%' THEN part#>>'{}'
            END AS raw
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(attributes->'phones')='array'
                 THEN attributes->'phones' ELSE '[]'::jsonb END) part
        ) phones
        WHERE raw ~ '^[+0-9 .()-]{8,30}$'
    ) validated
    WHERE digits ~ '^[1-9][0-9]{7,14}$'
$$
"""

# The publisher's canonical rows can be shared with the receiving store.
# Check the receiver explicitly before choosing its effective published source.
RECEIVER_DIRECTORY = """
    WITH directory AS (
        SELECT coalesce(route.source_connection_id, reader.id) AS id
        FROM public.connections reader
        LEFT JOIN public.erp_dataset_routes route
            ON route.connection_id=reader.id AND route.resource='parties'
        WHERE reader.id=source AND reader.branch_id<>''
          AND reader.tenant_id=current_setting('app.tenant_id', true)
          AND reader.store_id=current_setting('app.store_id', true)
    )
"""

PHONE_OWNERS = (
    """
CREATE OR REPLACE FUNCTION public.crm_phone_owners(source text, candidates text[])
RETURNS TABLE (phone text, owners bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
"""
    + RECEIVER_DIRECTORY
    + """
    SELECT number, count(DISTINCT p.id)
    FROM directory d
    JOIN public.erp_parties p ON p.connection_id=d.id
      AND coalesce(p.attributes->>'deleted','false')<>'true'
      AND public.crm_party_phones(p.attributes) && candidates
    JOIN public.erp_source_records src ON src.id=p.id AND src.connection_id=d.id
      AND src.resource='parties' AND src.mapping_error IS NULL
    CROSS JOIN LATERAL unnest(public.crm_party_phones(p.attributes)) number
    WHERE number=ANY(candidates)
    GROUP BY number
$$
"""
)

PHONE_INDEX = """
CREATE INDEX {concurrently} IF NOT EXISTS ix_crm_erp_party_phones
ON public.erp_parties USING gin (public.crm_party_phones(attributes))
WHERE coalesce(attributes->>'deleted','false')<>'true'
"""

REVOKE_PHONE_LOOKUP = (
    "REVOKE ALL ON FUNCTION public.crm_phone_owners(text,text[]) FROM PUBLIC"
)
