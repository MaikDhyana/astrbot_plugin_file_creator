"""OOXML 公共工具：XML 转义、包结构写入。

docx / xlsx 本质上都是 ZIP + XML，这里用标准库直接拼装，
避免在手机上安装 python-docx / openpyxl 才能出文件。
"""

from __future__ import annotations

import datetime as _dt
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
NS_DC = "http://purl.org/dc/elements/1.1/"
NS_DCTERMS = "http://purl.org/dc/terms/"
NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"
NS_SS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def esc(text: str) -> str:
    """XML 转义，并去掉 XML 1.0 非法控制字符。"""
    if not text:
        return ""
    cleaned = "".join(
        ch for ch in text if ch in "\t\n\r" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD
    )
    return escape(cleaned)


def now_w3cdtf() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def core_props_xml(title: str, creator: str = "AstrBot") -> str:
    """docProps/core.xml"""
    return (
        XML_DECL
        + f'<cp:coreProperties xmlns:cp="{NS_CP}" xmlns:dc="{NS_DC}" '
        + f'xmlns:dcterms="{NS_DCTERMS}" xmlns:xsi="{NS_XSI}">'
        + f"<dc:title>{esc(title)}</dc:title>"
        + f"<dc:creator>{esc(creator)}</dc:creator>"
        + f"<cp:lastModifiedBy>{esc(creator)}</cp:lastModifiedBy>"
        + f'<dcterms:created xsi:type="dcterms:W3CDTF">{now_w3cdtf()}</dcterms:created>'
        + f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now_w3cdtf()}</dcterms:modified>'
        + "</cp:coreProperties>"
    )


def app_props_xml(app_name: str) -> str:
    """docProps/app.xml"""
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
    vt = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
    return (
        XML_DECL
        + f'<Properties xmlns="{ns}" xmlns:vt="{vt}">'
        + f"<Application>{esc(app_name)}</Application>"
        + "<DocSecurity>0</DocSecurity>"
        + "<ScaleCrop>false</ScaleCrop>"
        + "<Company></Company>"
        + "<LinksUpToDate>false</LinksUpToDate>"
        + "<SharedDoc>false</SharedDoc>"
        + "<HyperlinksChanged>false</HyperlinksChanged>"
        + "<AppVersion>16.0000</AppVersion>"
        + "</Properties>"
    )


def write_package(path: Path, parts: dict[str, str | bytes]) -> None:
    """按给定顺序写入 OOXML 包。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            # 固定时间戳，便于复现
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)


def content_types_xml(overrides: dict[str, str]) -> str:
    """[Content_Types].xml"""
    defaults = (
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="jpeg" ContentType="image/jpeg"/>'
        '<Default Extension="jpg" ContentType="image/jpeg"/>'
    )
    ov = "".join(
        f'<Override PartName="{name}" ContentType="{ctype}"/>' for name, ctype in overrides.items()
    )
    return XML_DECL + f'<Types xmlns="{NS_CT}">{defaults}{ov}</Types>'


def rels_xml(rels: list[tuple[str, str, str]]) -> str:
    """通用 .rels，参数为 (id, type, target)。"""
    body = "".join(
        f'<Relationship Id="{rid}" Type="{rtype}" Target="{escape(target)}"/>'
        for rid, rtype, target in rels
    )
    return XML_DECL + f'<Relationships xmlns="{NS_PKG_REL}">{body}</Relationships>'


# 常用关系类型
REL_OFFICE_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
REL_CORE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
REL_APP = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties"
REL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
REL_NUMBERING = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
REL_SHEET = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
REL_SHARED_STRINGS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"


def col_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA"""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters
