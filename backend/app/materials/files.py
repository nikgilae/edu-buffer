import hashlib
import subprocess
import re
import os
from io import BytesIO
from pathlib import PurePath
from zipfile import ZipFile
from xml.etree import ElementTree

from fastapi import HTTPException
from app.domain.office_archive import validate_archive

MAX_FILE = 20 * 1024 * 1024
MIMES = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def validate_file(name, content):
    name = PurePath((name or "").replace("\\", "/")).name
    extension = name.rsplit(".", 1)[-1].lower()
    if extension not in MIMES or not content or len(content) > MAX_FILE or len(name) > 250:
        raise HTTPException(422, "Выберите PDF или DOCX размером до 20 МиБ.")
    try:
        if extension == "pdf":
            checked = subprocess.run(["pdfinfo", "-"], input=content, capture_output=True, timeout=10,
                                     env={"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C"})
            if (not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF")
                    or checked.returncode or not re.search(rb"(?m)^Pages:\s*[1-9][0-9]*\s*$", checked.stdout)
                    or not re.search(rb"(?m)^Encrypted:\s*no\s*$", checked.stdout)
                    or re.search(rb"(?m)^JavaScript:\s*yes\s*$", checked.stdout)
                    or checked.stderr):
                raise ValueError("invalid PDF")
        else:
            with ZipFile(BytesIO(content)) as archive:
                validate_archive(archive, 60 * 1024 * 1024)
                if archive.testzip() is not None:
                    raise ValueError("CRC")
                types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
                document = ElementTree.fromstring(archive.read("word/document.xml"))
                if not any(item.attrib.get("ContentType") == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" for item in types):
                    raise ValueError("invalid content type")
                if document.tag != "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document":
                    raise ValueError("invalid Word document")
    except FileNotFoundError as exc:
        raise HTTPException(503, "Проверка PDF недоступна на сервере.") from exc
    except Exception as exc:
        raise HTTPException(422, "Файл повреждён или его содержимое не соответствует формату.") from exc
    return {"filename": name, "mime": MIMES[extension], "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
