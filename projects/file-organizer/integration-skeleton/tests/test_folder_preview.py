import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from folder_preview import ThumbnailError, load_thumbnail, preview_files


HAS_PILLOW = find_spec("PIL") is not None
HAS_PDFIUM = find_spec("pypdfium2") is not None


class FolderPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_lists_only_immediate_pdf_and_png_files(self):
        for name in ("보고서.PDF", "그림.PNG", "memo.txt", "notes.jpg"):
            (self.root / name).touch()
        (self.root / "folder.pdf").mkdir()
        (self.root / "folder.pdf" / "nested.pdf").touch()
        self.assertEqual(
            [path.name for path in preview_files(self.root)], ["그림.PNG", "보고서.PDF"]
        )

    def test_empty_folder_has_no_candidates(self):
        (self.root / "notes.txt").touch()
        self.assertEqual(preview_files(self.root), [])

    @unittest.skipUnless(HAS_PILLOW and HAS_PDFIUM, "Pillow and pypdfium2 are optional")
    def test_pdf_thumbnail_uses_only_first_page(self):
        import pypdfium2 as pdfium

        path = self.root / "보고서.PDF"
        with pdfium.PdfDocument.new() as document:
            document.new_page(200, 100).close()
            document.new_page(100, 200).close()
            document.save(path)
        original = path.read_bytes()
        image = load_thumbnail(path, (80, 80))
        self.assertEqual(image.size, (80, 40))
        self.assertEqual(path.read_bytes(), original)

    @unittest.skipUnless(HAS_PILLOW, "Pillow is optional")
    def test_png_thumbnail_uses_image_content_and_keeps_ratio(self):
        from PIL import Image

        path = self.root / "그림.PNG"
        Image.new("RGB", (60, 120), (0, 40, 230)).save(path)
        original = path.read_bytes()
        image = load_thumbnail(path, (80, 80))
        self.assertEqual(image.size, (40, 80))
        self.assertEqual(image.getpixel((20, 40)), (0, 40, 230))
        self.assertEqual(path.read_bytes(), original)

    @unittest.skipUnless(HAS_PILLOW and HAS_PDFIUM, "Pillow and pypdfium2 are optional")
    def test_damaged_files_are_reported_one_at_a_time(self):
        from PIL import Image

        for name in ("broken.PDF", "broken.PNG"):
            (self.root / name).write_bytes(b"invalid content")
        valid = self.root / "valid.PNG"
        Image.new("RGB", (8, 8)).save(valid)
        paths = preview_files(self.root)
        for path in paths[:2]:
            with self.subTest(path=path), self.assertRaises(ThumbnailError):
                load_thumbnail(path)
        self.assertEqual(load_thumbnail(paths[-1]).size, (8, 8))
        valid.unlink()
        with self.assertRaises(ThumbnailError):
            load_thumbnail(valid)


if __name__ == "__main__":
    unittest.main()
