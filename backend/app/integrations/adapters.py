"""Only implemented providers may be activated; research is not a live connector."""

from sqlalchemy import or_

from . import varejonline
from .base import Page


class VarejonlineAdapter:
    provider = "varejonline"
    mapping_version = varejonline.MAPPING_VERSION
    default_resources = varejonline.DEFAULT_RESOURCES
    shareable_resources = ("parties", "products")
    resource_for = staticmethod(varejonline.resource_for)
    in_scope = staticmethod(varejonline.in_scope)
    external_key = staticmethod(varejonline.external_key)

    def client(self, connection_id):
        from .client import VarejonlineClient

        return VarejonlineClient(connection_id)

    def fetch_page(self, client, resource, branch_id, watermark, cursor, page_size):
        offset = cursor.get("offset", 0)
        params = varejonline.parameters(
            resource, branch_id, watermark, offset, page_size
        )
        items = client.fetch(resource, params)
        # Offset refers to the upstream database, before its ORM normalizes results.
        return Page(
            items, {"offset": offset + page_size}, not items or not resource.paginated
        )

    def map_record(self, resource, item):
        from .mapping import map_record

        return map_record(resource, item)

    def _enabled_child_prefixes(self, connection):
        enabled = connection.config.get("resources", self.default_resources)
        prefixes = []
        if "price_lists" in enabled:
            prefixes.append("prices:")
        if "goods_invoices" in enabled and connection.config.get(
            "fetch_invoice_xml", True
        ):
            prefixes.extend(("invoice_xml:", "invoice_cancel_xml:"))
        return tuple(prefixes)

    def is_enabled(self, connection, name):
        return name in connection.config.get(
            "resources", self.default_resources
        ) or name.startswith(self._enabled_child_prefixes(connection))

    def enabled_streams(self, connection, resource):
        return or_(
            resource.in_(connection.config.get("resources", self.default_resources)),
            *(
                resource.startswith(prefix, autoescape=True)
                for prefix in self._enabled_child_prefixes(connection)
            ),
        )

    def child_resources(self, connection, resource, records):
        names = []
        for record in records:
            if record["mapping_error"]:
                continue
            p = record["payload"]
            if resource.name == "price_lists":
                names.append("prices:" + str(p["id"]))
            elif resource.name == "goods_invoices" and connection.config.get(
                "fetch_invoice_xml", True
            ):
                if p.get("modeloDocumentoFiscal") in (
                    "NOTA_55",
                    "NOTA_59",
                    "NOTA_65",
                ) and p.get("status") in ("EMITIDO", "CANCELADO"):
                    names.append("invoice_xml:" + str(p["id"]))
                    if p.get("status") == "CANCELADO":
                        names.append("invoice_cancel_xml:" + str(p["id"]))
        return names

    def project(self, db, connection, resource, mapped):
        from .storage import project_records

        project_records(db, connection, resource, mapped)


ADAPTERS = {"varejonline": VarejonlineAdapter()}


def get_adapter(provider):
    try:
        return ADAPTERS[provider]
    except KeyError:
        from .client import ERPError

        raise ERPError("unsupported_provider") from None
