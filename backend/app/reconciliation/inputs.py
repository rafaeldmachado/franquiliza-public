"""Bounded, deterministic parsing of NF-e 4.00 and supplier spreadsheets."""

import csv
import re
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from xml.etree.ElementTree import ParseError

MAX_UPLOAD = 4 * 1024 * 1024
MAX_ITEMS = 1000
MAX_COLUMNS = 80
NFE = "{http://www.portalfiscal.inf.br/nfe}"


def number(value, *, zero=False, scale=8):
    raw = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", raw):
        raise ValueError("Informe um número sem separador de milhar.")
    amount = Decimal(raw)
    if (not zero and not amount) or amount != round(amount, scale):
        raise ValueError("Confira o valor e as casas decimais.")
    return decimal_text(amount)


def decimal_text(value):
    fixed = format(Decimal(value), "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def unit(value):
    key = str(value or "").strip().upper()
    return {"UNIDADE": "UN", "PEÇA": "PC", "CONJUNTO": "CJ", "CAIXA": "CX"}.get(
        key, key
    )


def fiscal_key(value):
    if (
        not re.fullmatch(r"[0-9]{6}[A-Z0-9]{12}[0-9]{26}", value)
        or value[20:22] != "55"
    ):
        raise ValueError("A chave deve identificar uma NF-e modelo 55.")
    total = sum((ord(char) - 48) * (2 + i % 8) for i, char in enumerate(value[-2::-1]))
    if int(value[-1]) != (11 - total % 11) % 11 % 10:
        raise ValueError("O dígito verificador da chave da NF-e é inválido.")
    return value


def parse_nfe(content):
    try:
        root = fromstring(content, forbid_dtd=True)
    except (DefusedXmlException, ParseError, ValueError, LookupError) as exc:
        raise ValueError("Não foi possível ler o XML da NF-e.") from exc
    invoices = [root] if root.tag == NFE + "NFe" else root.findall(NFE + "NFe")
    if len(invoices) != 1 or root.tag not in (NFE + "NFe", NFE + "nfeProc"):
        raise ValueError("Use o XML de uma NF-e ou de uma NF-e processada.")
    infos = invoices[0].findall(NFE + "infNFe")
    if len(infos) != 1 or infos[0].get("versao") != "4.00":
        raise ValueError("Use uma NF-e no leiaute 4.00.")
    info = infos[0]

    def value(element, *path):
        return (element.findtext("/".join(NFE + tag for tag in path)) or "").strip()

    identifier = info.get("Id", "")
    if not identifier.startswith("NFe"):
        raise ValueError("A NF-e deve trazer a chave em infNFe.")
    key = fiscal_key(identifier[3:])
    protocol = value(root, "protNFe", "infProt", "chNFe")
    if (protocol and protocol != key) or value(info, "ide", "mod") != "55":
        raise ValueError("A identificação da NF-e é inconsistente.")
    status = value(root, "protNFe", "infProt", "cStat")
    if status and status not in ("100", "150"):
        raise ValueError("O protocolo do XML não indica uma NF-e autorizada.")
    items = []
    dets = info.findall(NFE + "det")
    if not 1 <= len(dets) <= 990:
        raise ValueError("A NF-e deve conter entre 1 e 990 itens.")
    for det in dets:
        index = det.get("nItem", "")
        code = value(det, "prod", "cProd")
        commercial_unit = unit(value(det, "prod", "uCom"))
        if (
            not re.fullmatch(r"[0-9]{1,3}", index)
            or not 1 <= int(index) <= 990
            or not code
            or not commercial_unit
        ):
            raise ValueError(
                "A NF-e tem um item sem número, código ou unidade comercial."
            )
        barcode = value(det, "prod", "cEAN")
        items.append(
            {
                "line": str(int(index)),
                "code": code,
                "barcode": barcode
                if re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", barcode)
                else None,
                "name": value(det, "prod", "xProd"),
                "unit": commercial_unit,
                "quantity": number(value(det, "prod", "qCom"), scale=4),
            }
        )
    if len({item["line"] for item in items}) != len(items):
        raise ValueError("A NF-e repete o número de um item.")

    installments = []
    duplicates = info.findall(NFE + "cobr/" + NFE + "dup")
    if len(duplicates) > 120:
        raise ValueError("A NF-e tem mais de 120 parcelas.")
    for duplicate in duplicates:
        due = value(duplicate, "dVenc")
        amount = value(duplicate, "vDup")
        installments.append(
            {
                "number": value(duplicate, "nDup") or None,
                "due": invoice_date(due) if due else None,
                "amount": number(amount, zero=True, scale=2) if amount else None,
            }
        )
    issued = value(info, "ide", "dhEmi")
    total = value(info, "total", "ICMSTot", "vNF")
    return {
        "key": key,
        "number": value(info, "ide", "nNF") or key[25:34],
        "issued": invoice_date(issued[:10]) if issued else None,
        "issuer": value(info, "emit", "CNPJ") or value(info, "emit", "CPF") or None,
        "recipient": value(info, "dest", "CNPJ") or value(info, "dest", "CPF") or None,
        "total": number(total, zero=True, scale=2) if total else None,
        "items": sorted(items, key=lambda item: int(item["line"])),
        "installments": installments,
    }


def invoice_date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError(
            "O XML contém uma data de emissão ou vencimento inválida."
        ) from exc


def cell_text(cell):
    value = cell.value
    if value is None or cell.data_type in ("f", "e"):
        return None
    if isinstance(value, int) and re.fullmatch("0{2,160}", cell.number_format):
        return str(value).zfill(len(cell.number_format))
    return str(value).strip()


def read_sheet(content, sheet):
    if content.startswith(b"PK\x03\x04"):
        try:
            with ZipFile(BytesIO(content)) as archive:
                entries = archive.infolist()
                if (
                    len(entries) > 2000
                    or sum(e.file_size for e in entries) > 32 * 1024**2
                ):
                    raise ValueError("A planilha excede o tamanho permitido.")
                if "xl/workbook.xml" not in archive.namelist():
                    raise ValueError("Use um arquivo .xlsx ou .csv.")
            book = load_workbook(BytesIO(content), read_only=True, keep_links=False)
            try:
                sheets = book.sheetnames
                if sheet >= len(sheets):
                    raise ValueError("Selecione uma aba da planilha.")
                tab = book[sheets[sheet]]
                if (tab.max_row or 0) > MAX_ITEMS + 1 or (
                    tab.max_column or 0
                ) > MAX_COLUMNS:
                    raise ValueError("Use até 1.000 linhas de itens e 80 colunas.")
                tab.reset_dimensions()
                rows = []
                for row in tab.iter_rows():
                    if len(rows) > MAX_ITEMS or len(row) > MAX_COLUMNS:
                        raise ValueError("Use até 1.000 linhas de itens e 80 colunas.")
                    rows.append([cell_text(cell) for cell in row])
            finally:
                book.close()
        except (
            BadZipFile,
            InvalidFileException,
            DefusedXmlException,
            ParseError,
            KeyError,
            OSError,
        ) as exc:
            raise ValueError("Não foi possível ler a planilha XLSX.") from exc
    else:
        sheets = ["CSV"]
        if sheet or b"\x00" in content:
            raise ValueError("Use um arquivo .xlsx ou .csv.")
        try:
            source = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            source = content.decode("cp1252", errors="replace")
        first_row = source.splitlines()[:1]
        if not first_row:
            raise ValueError("A planilha está vazia.")
        delimiter = max((";", ",", "\t"), key=first_row[0].count)
        try:
            reader = csv.reader(
                StringIO(source, newline=""), delimiter=delimiter, strict=True
            )
            rows = []
            for row in reader:
                if len(rows) > MAX_ITEMS or len(row) > MAX_COLUMNS:
                    raise ValueError("Use até 1.000 linhas de itens e 80 colunas.")
                rows.append([cell.strip() for cell in row])
        except csv.Error as exc:
            raise ValueError("Não foi possível ler a planilha CSV.") from exc

    return sheets, rows
