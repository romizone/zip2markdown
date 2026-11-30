"""Password-protected PDFs: asked for once, skipped without a (correct) password.

Needs PyMuPDF (skipped otherwise):

    PYTHONPATH=engine/src engine/.venv/bin/python -m unittest discover -s engine/tests
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    import pymupdf
except ImportError:          # the stdlib-only test run
    pymupdf = None

from zip2md.archive import Collection, SourceFile


def _pdf(path: Path, text: str, password: str | None = None) -> SourceFile:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), text)
    kw = dict(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password,
              owner_pw=password + "-owner") if password else {}
    doc.save(path, **kw)
    doc.close()
    return SourceFile(path, path.name, path.stat().st_size)


@unittest.skipUnless(pymupdf, "PyMuPDF not installed")
class UnlockPdfs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.col = Collection(files=[
            _pdf(self.dir / "biasa.pdf", "terbuka"),
            _pdf(self.dir / "satu.pdf", "rahasia satu", "pw1"),
            _pdf(self.dir / "dua.pdf", "rahasia dua", "pw2"),
        ])
        self.events: list[dict] = []
        self.asked: list[tuple[str, int, int, int]] = []

    def tearDown(self):
        self._tmp.cleanup()

    def unlock(self, answers: dict[str, list[str | None]] | None):
        from zip2md.pipeline import unlock_pdfs

        def ask(display, attempt, index, count):
            self.asked.append((display, attempt, index, count))
            return answers[display].pop(0)
        unlock_pdfs(self.col, self.dir / "work", ask if answers is not None else None,
                    self.events.append)

    def names(self) -> list[str]:
        return [f.display for f in self.col.files]

    def test_only_locked_pdfs_are_asked(self):
        self.unlock({"satu.pdf": ["pw1"], "dua.pdf": ["pw2"]})
        self.assertEqual([a[0] for a in self.asked], ["satu.pdf", "dua.pdf"])
        self.assertEqual([(a[2], a[3]) for a in self.asked], [(1, 2), (2, 2)])
        self.assertEqual(self.names(), ["biasa.pdf", "satu.pdf", "dua.pdf"])
        self.assertEqual(self.col.skipped, [])

    def test_unlocked_copy_opens_without_password(self):
        self.unlock({"satu.pdf": ["pw1"], "dua.pdf": [None]})
        f = next(f for f in self.col.files if f.display == "satu.pdf")
        self.assertEqual(f.path.parent, self.dir / "work")
        doc = pymupdf.open(f.path)
        self.assertFalse(doc.needs_pass)
        self.assertIn("rahasia satu", doc[0].get_text())
        doc.close()

    def test_no_password_skips_only_that_file(self):
        self.unlock({"satu.pdf": [None], "dua.pdf": ["pw2"]})
        self.assertEqual(self.names(), ["biasa.pdf", "dua.pdf"])
        self.assertEqual([(s.display, s.reason) for s in self.col.skipped],
                         [("satu.pdf", "PDF berpassword — password tidak diisi")])
        self.assertTrue(any(e["event"] == "warning" and "satu.pdf" in e["message"]
                            for e in self.events))

    def test_wrong_password_is_asked_again(self):
        self.unlock({"satu.pdf": ["salah", "pw1"], "dua.pdf": ["x", None]})
        self.assertEqual([a[:2] for a in self.asked],
                         [("satu.pdf", 1), ("satu.pdf", 2), ("dua.pdf", 1), ("dua.pdf", 2)])
        self.assertEqual(self.names(), ["biasa.pdf", "satu.pdf"])
        self.assertEqual(self.col.skipped[0].reason, "PDF berpassword — password salah")

    def test_gives_up_after_too_many_wrong_passwords(self):
        from zip2md.pipeline import MAX_PASSWORD_ATTEMPTS
        self.unlock({"satu.pdf": ["salah"] * MAX_PASSWORD_ATTEMPTS, "dua.pdf": [None]})
        self.assertEqual(sum(a[0] == "satu.pdf" for a in self.asked), MAX_PASSWORD_ATTEMPTS)
        self.assertEqual(self.names(), ["biasa.pdf"])

    def test_without_asker_every_locked_pdf_is_skipped(self):
        self.unlock(None)
        self.assertEqual(self.names(), ["biasa.pdf"])
        self.assertEqual(len(self.col.skipped), 2)


if __name__ == "__main__":
    unittest.main()
