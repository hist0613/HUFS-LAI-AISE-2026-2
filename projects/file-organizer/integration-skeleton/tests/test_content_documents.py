import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

if __name__ == "__main__":
    # 파일을 직접 실행할 때 통합 스켈레톤의 모듈을 찾을 수 있게 한다.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from content import extract_excerpts
from scanner import scan_files


class DocumentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def excerpts(self, limit):
        files = [{**file, "selected": True} for file in scan_files(str(self.root))]
        return extract_excerpts(str(self.root), files, allowed_ids=[file["file_id"] for file in files], max_chars=limit)

    def test_reads_bounded_pdf_text_from_a_real_file(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 150 Td (Hello from PDF) Tj ET")
        page.replace_contents(stream)
        writer.write(self.root / "plain.pdf")
        (excerpt,) = self.excerpts(5)
        self.assertEqual(excerpt["text"], "Hello")
        self.assertIsNone(excerpt["error"])

    def test_reads_docx_paragraphs_and_tables_in_document_order(self):
        from docx import Document

        document = Document()
        document.add_paragraph("첫 문장")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "표 내용"
        document.add_paragraph("마지막 문장")
        document.save(self.root / "notes.docx")
        (excerpt,) = self.excerpts(12)
        self.assertEqual(excerpt["text"], "첫 문장\n표 내용\n마지")
        self.assertIsNone(excerpt["error"])

    def test_docx_without_body_reports_file_error_and_continues(self):
        from docx import Document

        template = self.root / ".template.docx"
        Document().save(template)
        with ZipFile(template) as original, ZipFile(self.root / "missing-body.docx", "w") as broken:
            for name in original.namelist():
                data = original.read(name)
                if name == "word/document.xml":
                    data = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
                broken.writestr(name, data)
        (self.root / "notes.txt").write_text("readable", encoding="utf-8")

        missing_body, notes = self.excerpts(10)

        self.assertEqual(missing_body["text"], "")
        self.assertTrue(missing_body["error"])
        self.assertEqual((notes["text"], notes["error"]), ("readable", None))

    def test_reports_encrypted_and_corrupt_documents(self):
        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt("secret")
        writer.write(self.root / "locked.pdf")
        (self.root / "broken.docx").write_bytes(b"wrong file type")
        broken, locked = self.excerpts(20)
        self.assertEqual((broken["text"], locked["text"]), ("", ""))
        self.assertTrue(broken["error"])
        self.assertIn("암호", locked["error"] or "")


if __name__ == "__main__":
    unittest.main()
