"""Read stored tokens from ordinary, trusted .xlsx data sheets. No evaluation."""

import posixpath
import re
from datetime import date
from fractions import Fraction
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def _text(node):
    return "".join(
        t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t")
    )


def cells(path, *, evidence=False):
    """Yield (date1904, sheet, row_no, {column: (type, value)}) in physical order.
    Missing cells have no key. Default returns expressions instead of caches.
    evidence=True replaces pairs with dicts that include stored XML metadata.
    """
    with ZipFile(path) as z:
        xml = lambda name: ET.fromstring(z.read(name))
        book = xml("xl/workbook.xml")
        props = book.find("{*}workbookPr")
        mac = props is not None and props.get("date1904", "0").lower() in ("1", "true")
        rels = {}
        strings = []
        for r in xml("xl/_rels/workbook.xml.rels"):
            if r.get("TargetMode") == "External":
                continue
            part = posixpath.normpath(posixpath.join("/xl", r.attrib["Target"])).lstrip(
                "/"
            )
            kind = r.attrib["Type"].split("/")[-1]
            rels[r.attrib["Id"]] = kind, part
            if kind == "sharedStrings":
                strings = [_text(x) for x in xml(part).findall("{*}si")]
        for tab in book.findall("{*}sheets/{*}sheet"):
            rid = next(k for k in tab.attrib if k.endswith("}id"))
            kind, part = rels[tab.attrib[rid]]
            if kind != "worksheet":
                continue
            with z.open(part) as src:
                for _, row in ET.iterparse(src):
                    if row.tag.split("}")[-1] != "row":
                        continue
                    out = {}
                    for c in row.findall("{*}c"):
                        ref = c.attrib["r"]
                        addr = re.fullmatch(r"([A-Z]+)([0-9]+)", ref)
                        if not addr or addr[2] != row.get("r"):
                            raise ValueError("cell address does not match row: " + ref)
                        key = addr[1]
                        if key in out:
                            raise ValueError(ref)
                        t, v = c.get("t", "n"), c.findtext("{*}v")
                        f = c.find("{*}f")
                        if f is not None:
                            t, v = "formula", f.text
                        elif t == "inlineStr" and c.find("{*}is") is not None:
                            t, v = "text", _text(c.find("{*}is"))
                        elif v is None or v == "":
                            t, v = "blank", None
                        elif t == "s":
                            if not v.isdecimal():
                                raise ValueError(ref)
                            t, v = "text", strings[int(v)]
                        elif t == "str":
                            t = "text"
                        if evidence:
                            cache = c.find("{*}v")
                            out[key] = dict(
                                kind=t,
                                value=v,
                                ref=ref,
                                style=c.get("s"),
                                sheet_state=tab.get("state", "visible"),
                                row_hidden=row.get("hidden", "0"),
                                xml_type=c.get("t", "n"),
                                formula_attrs=None if f is None else dict(f.attrib),
                                has_cache=f is not None and cache is not None,
                                cache=(
                                    None if f is None or cache is None else cache.text
                                ),
                            )
                        else:
                            out[key] = t, v
                    yield mac, tab.attrib["name"], int(row.attrib["r"]), out
                    row.clear()


def day_number(dt, mac):
    """Exact local datetime -> Excel serial days. Normalize time zone first."""
    if dt.tzinfo is not None:
        raise ValueError("use same clock, then remove timezone")
    epoch = date(1904, 1, 1) if mac else date(1899, 12, 31)
    days = (dt.date() - epoch).days
    if days < 0:
        raise ValueError("before epoch")
    if not mac and days >= 60:
        days += 1
    sec = 3600 * dt.hour + 60 * dt.minute + dt.second
    return days + Fraction(sec * 1000000 + dt.microsecond, 86400000000)
