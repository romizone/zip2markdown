"""Unit tests that need only the standard library:

    PYTHONPATH=engine/src python3 -m unittest discover -s engine/tests
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from zip2md import mdutil
from zip2md.converters import Context, convert_text
from zip2md.paths import free_output, input_size, largest_input, made_by_zip2markdown


class DemoteHeadings(unittest.TestCase):
    def demote(self, md: str) -> str:
        return mdutil.demote_headings(md, 2)

    def test_atx(self):
        self.assertEqual(self.demote("# A\n\n## B ##"), "### A\n\n#### B")

    def test_setext_h1_and_h2(self):
        md = "Judul Besar\n===========\n\nisi\n\nSub\n---\n"
        self.assertEqual(self.demote(md), "### Judul Besar\n\nisi\n\n#### Sub\n")

    def test_setext_multi_line_paragraph(self):
        self.assertEqual(self.demote("Baris satu\nbaris dua\n==="), "### Baris satu baris dua")

    def test_rule_after_blank_line_is_not_a_heading(self):
        md = "Paragraf\n\n---\n\nLain"
        self.assertEqual(self.demote(md), md)

    def test_rule_then_setext(self):
        self.assertEqual(self.demote("---\nJudul\n---"), "---\n#### Judul")

    def test_rule_under_list_item_stays_a_rule(self):
        for md in ("- butir\n---", "1. butir\nlanjutan\n---", "> kutipan\n---",
                   "| a | b |\n---", "Teks\n- butir\n---"):
            self.assertEqual(self.demote(md), md, md)

    def test_underline_inside_code_fence_untouched(self):
        md = "```\nJudul\n===\n```"
        self.assertEqual(self.demote(md), md)

    def test_beyond_h6_becomes_bold(self):
        self.assertEqual(mdutil.demote_headings("Judul\n---", 5), "**Judul**")


class EscapeInline(unittest.TestCase):
    def test_specials(self):
        self.assertEqual(mdutil.escape_inline("draf*final*[2].docx"), r"draf\*final\*\[2\].docx")
        self.assertEqual(mdutil.escape_inline("<isi>.txt"), r"\<isi\>.txt")

    def test_underscores(self):
        self.assertEqual(mdutil.escape_inline("laporan_akhir.pdf"), "laporan_akhir.pdf")
        self.assertEqual(mdutil.escape_inline("_draf_.pdf"), r"\_draf\_.pdf")


class MarkdownInput(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def convert(self, data: bytes) -> str:
        p = self.tmp / "catatan.md"
        p.write_bytes(data)
        return convert_text(p, Context(ocr=None, tmp=self.tmp)).markdown

    def test_front_matter_lf(self):
        md = self.convert(b"---\ntitle: Catatan\n---\nIsi\n")
        self.assertTrue(md.startswith("```yaml\ntitle: Catatan\n```"), md)

    def test_front_matter_crlf(self):
        md = self.convert(b"---\r\ntitle: Catatan\r\n---\r\nJudul\r\n=====\r\n")
        self.assertTrue(md.startswith("```yaml\ntitle: Catatan\n```"), md)
        self.assertNotIn("\r", md)
        self.assertEqual(mdutil.demote_headings(md, 2).split("\n\n")[-1].strip(), "### Judul")

    def test_front_matter_at_end_of_file(self):
        md = self.convert(b"---\ntitle: x\n---")
        self.assertEqual(md.strip(), "```yaml\ntitle: x\n```")


class FreeOutput(unittest.TestCase):
    OURS = '---\ntitle: "x"\ngenerator: "Zip2Markdown 1.3.0 (markitdown 0.1.9; OCR: Apple Vision)"\n---\n\n# x\n'

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)
        self.src = self.tmp / "laporan.txt"
        self.src.write_text("isi")

    def tearDown(self):
        self.dir.cleanup()

    def test_free_name_is_kept(self):
        self.assertEqual(free_output(self.tmp / "laporan.md", [self.src]), self.tmp / "laporan.md")

    def test_users_own_file_is_never_overwritten(self):
        (self.tmp / "laporan.md").write_text("catatan pribadi")
        out = free_output(self.tmp / "laporan.md", [self.src])
        self.assertEqual(out, self.tmp / "laporan (Markdown).md")

    def test_earlier_result_is_replaced(self):
        (self.tmp / "laporan.md").write_text(self.OURS)
        self.assertTrue(made_by_zip2markdown(self.tmp / "laporan.md"))
        self.assertEqual(free_output(self.tmp / "laporan.md", [self.src]), self.tmp / "laporan.md")

    def test_earlier_result_under_second_name_is_reused(self):
        (self.tmp / "laporan.md").write_text("catatan pribadi")
        (self.tmp / "laporan (Markdown).md").write_text(self.OURS)
        out = free_output(self.tmp / "laporan.md", [self.src])
        self.assertEqual(out, self.tmp / "laporan (Markdown).md")

    def test_input_itself_is_never_overwritten(self):
        md = self.tmp / "catatan.md"
        md.write_text(self.OURS)            # even a file we made, when it is the input
        self.assertEqual(free_output(md, [md]), self.tmp / "catatan (Markdown).md")

    def test_real_result_is_recognised(self):
        """The front matter ``assemble`` writes must carry the mark ``free_output`` looks
        for, or every new conversion would land in another "(Markdown n)" copy."""
        from zip2md.archive import SourceFile
        from zip2md.converters import Converted
        from zip2md.pipeline import Item, Options, assemble
        item = Item(SourceFile(self.src, "draf*[1].txt", 3), Converted("isi", "Teks", "teks"))
        opts = Options(inputs=[self.src], output=self.tmp / "laporan.md")
        md, _ = assemble("laporan", [item], [], opts, None)
        (self.tmp / "laporan.md").write_text(md, encoding="utf-8")
        self.assertTrue(made_by_zip2markdown(self.tmp / "laporan.md"))
        self.assertIn(r"## 1. draf\*\[1\].txt", md)
        self.assertIn(r"[draf\*\[1\].txt](#file-1)", md)

    def test_generator_outside_front_matter_does_not_count(self):
        (self.tmp / "laporan.md").write_text('# Judul\n\ngenerator: "Zip2Markdown 1.3.0"\n')
        self.assertFalse(made_by_zip2markdown(self.tmp / "laporan.md"))


class MergedName(unittest.TestCase):
    """Several inputs: the result is named after the largest (``cli`` default output)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.dir.name)

    def tearDown(self):
        self.dir.cleanup()

    def file(self, name: str, size: int) -> Path:
        p = self.tmp / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        return p

    def test_largest_file_wins(self):
        a, b, c = self.file("foto.jpg", 20), self.file("laporan.pdf", 90), self.file("memo.txt", 5)
        self.assertEqual(largest_input([a, b, c]), b)

    def test_tie_keeps_list_order(self):
        a, b = self.file("satu.txt", 10), self.file("dua.txt", 10)
        self.assertEqual(largest_input([a, b]), a)
        self.assertEqual(largest_input([b, a]), b)

    def test_folder_counts_everything_inside_but_hidden(self):
        self.file("berkas/a.pdf", 40)
        self.file("berkas/sub/b.pdf", 40)
        self.file("berkas/.DS_Store", 500)
        self.file("berkas/.git/pack", 500)
        folder = self.tmp / "berkas"
        self.assertEqual(input_size(folder), 80)
        self.assertEqual(largest_input([self.file("besar.zip", 60), folder]), folder)

    def test_missing_or_broken_input_counts_as_empty(self):
        (self.tmp / "rusak.pdf").symlink_to(self.tmp / "hilang.pdf")
        self.assertEqual(input_size(self.tmp / "rusak.pdf"), 0)
        self.assertEqual(input_size(self.tmp / "tidak-ada.pdf"), 0)

    def test_cli_names_merged_result_after_largest(self):
        from zip2md import cli
        a, b = self.file("kecil.txt", 5), self.file("docs/Laporan Akhir.pdf", 70)
        seen = {}
        orig = cli.run, cli._lower_priority
        cli.run, cli._lower_priority = (lambda opts, emit: seen.setdefault("out", opts.output)), (lambda: None)
        try:
            cli.main([str(a), str(b)])
        finally:
            cli.run, cli._lower_priority = orig
        self.assertEqual(seen["out"], (self.tmp / "docs" / "Laporan Akhir.md").resolve())


class OCRWorkers(unittest.TestCase):
    def workers(self, sysctl: dict[str, int], cpus: int = 8) -> int:
        from unittest import mock
        from zip2md import pipeline
        with mock.patch.object(pipeline, "_sysctl_int", side_effect=sysctl.get), \
                mock.patch.object(pipeline.os, "cpu_count", return_value=cpus):
            return pipeline.default_ocr_workers()

    def test_apple_silicon_uses_performance_cores(self):
        self.assertEqual(self.workers({"hw.perflevel0.physicalcpu": 4, "hw.physicalcpu": 8}), 4)

    def test_intel_uses_physical_cores(self):
        # e.g. iMac 2017 i5: 4 cores, no Hyper-Threading, no hw.perflevel0
        self.assertEqual(self.workers({"hw.physicalcpu": 4}, cpus=4), 4)
        self.assertEqual(self.workers({"hw.physicalcpu": 8}, cpus=16), 6)     # capped
        self.assertEqual(self.workers({"hw.physicalcpu": 2}, cpus=4), 2)

    def test_no_sysctl_falls_back_to_half_the_cpus(self):
        self.assertEqual(self.workers({}, cpus=8), 4)


class Threads(unittest.TestCase):
    def test_openblas_limited_unless_set(self):
        import os
        import zip2md  # noqa: F401
        self.assertIn("OPENBLAS_NUM_THREADS", os.environ)

    def test_onnx_sessions_do_not_spin(self):
        try:
            import onnxruntime as ort
        except ImportError:
            self.skipTest("onnxruntime not installed")
        from zip2md.converters import tame_onnx
        seen = []
        original = ort.InferenceSession.__init__
        ort.InferenceSession.__init__ = lambda self, path, so=None, *a, **k: seen.append(so)
        import zip2md.converters as conv
        was_tamed, conv._ONNX_TAMED = conv._ONNX_TAMED, False
        try:
            tame_onnx()
            tame_onnx()                     # idempotent: wrapped once
            ort.InferenceSession("model.onnx", providers=["CPUExecutionProvider"])
        finally:
            ort.InferenceSession.__init__ = original
            conv._ONNX_TAMED = was_tamed
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].get_session_config_entry("session.intra_op.allow_spinning"), "0")


if __name__ == "__main__":
    unittest.main()
