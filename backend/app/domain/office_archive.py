"""Validate the container before handing office documents to XML parsers."""
from pathlib import PurePosixPath
from xml.etree import ElementTree


def validate_archive(archive, max_bytes):
    entries = archive.infolist()
    names = set()
    if len(entries) > 2000 or sum(item.file_size for item in entries) > max_bytes:
        raise ValueError("archive limits")
    for item in entries:
        name = item.filename
        path = PurePosixPath(name)
        if name in names or path.is_absolute() or ".." in path.parts or "\\" in name or item.flag_bits & 1:
            raise ValueError("unsafe archive member")
        names.add(name)
        if name.lower().endswith((".xml", ".rels")):
            content = archive.read(item)
            # Null removal also detects declarations in UTF-16/32 XML.
            if b"<!DOCTYPE" in content.replace(b"\0", b"").upper() or b"<!ENTITY" in content.replace(b"\0", b"").upper():
                raise ValueError("XML entities")
            if name.lower().endswith(".rels"):
                relationships = ElementTree.fromstring(content)
                if any(rel.attrib.get("TargetMode", "").lower() == "external" for rel in relationships):
                    raise ValueError("external relationship")
        if "vbaproject" in name.lower() or "/embeddings/" in name.lower() or "/activex/" in name.lower():
            raise ValueError("active office content")
