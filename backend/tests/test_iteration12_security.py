import asyncio
import unittest
from io import BytesIO
from zipfile import ZipFile

from app.api.protection import RequestGuard
from app.domain.office_archive import validate_archive


class RequestGuardTest(unittest.TestCase):
    def test_chunked_input_rejected_before_router(self):
        async def scenario():
            calls, messages = [], []

            async def app(scope, receive, send):
                calls.append(True)

            chunks = iter([{"type": "http.request", "body": b"a" * 3000, "more_body": True},
                           {"type": "http.request", "body": b"b" * 3000, "more_body": False}])

            async def receive():
                return next(chunks)

            async def send(message):
                messages.append(message)

            await RequestGuard(app)({"type": "http", "scheme": "http", "method": "POST", "path": "/api/auth/login",
                                     "headers": [(b"host", b"localhost")]}, receive, send)
            self.assertEqual(messages[0]["status"], 413)
            self.assertEqual(calls, [])

        asyncio.run(scenario())

    def test_office_archive_rejects_external_xml_and_traversal(self):
        for name, content in [
            ("../data.xml", b"<data/>"),
            ("word/document.xml", b"<!DOCTYPE x [<!ENTITY z 'x'>]><x>&z;</x>"),
            ("word/_rels/document.xml.rels", b'<Relationships><Relationship TargetMode="External" Target="https://unapproved.invalid"/></Relationships>'),
            ("word/embeddings/object.bin", b"test"),
        ]:
            with self.subTest(name=name):
                stream = BytesIO()
                with ZipFile(stream, "w") as archive:
                    archive.writestr(name, content)
                with ZipFile(stream) as archive, self.assertRaises(ValueError):
                    validate_archive(archive, 1024 * 1024)
