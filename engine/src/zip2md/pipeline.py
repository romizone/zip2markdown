"""Orchestration: collect -> convert (parallel) -> assemble one Markdown file."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import __version__, mdutil
from .archive import ArchiveError, Collection, Skipped, SourceFile, collect
from .converters import (LEGACY_EXT, Context, ConversionError, Converted, LegacyBatch,
                         Unsupported, convert, kill_children)
from .ocr import make_ocr
from .paths import same_file

Emit = Callable[[dict], None]
# (shown name, attempt, which locked PDF, how many) -> password, or None to skip the file
AskPassword = Callable[[str, int, int, int], "str | None"]

MAX_PASSWORD_ATTEMPTS = 5


@dataclass
class Options:
    inputs: list[Path]
    output: Path
    langs: list[str] = field(default_factory=lambda: ["id", "en"])
    fast: bool = False
    force_ocr: bool = False
    ocr_embedded: bool = True
    workers: int = 4
    ocr_workers: int = 0          # 0 = one per performance core
    title: str | None = None
    # resolved input path -> name shown for it (text pasted in the app has no real file name)
    labels: dict[str, str] = field(default_factory=dict)
    # asked once per PDF that needs a password; None = skip every such PDF
    ask_password: AskPassword | None = None

    def name_of(self, p: Path) -> str:
        return self.labels.get(str(p.expanduser().resolve()), p.name)


def _sysctl_int(name: str) -> int | None:
    import subprocess
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", name],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        return int(out) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def default_ocr_workers() -> int:
    """One Vision worker per performance core (measured on M3: 1 worker 174 ms/page,
    4 workers 71 ms/page; each worker only needs ~80 MB).

    Intel Macs have no ``hw.perflevel0``: there it is one per physical core. (Half the
    logical CPUs, the old fallback, gave a 4-core i5 without Hyper-Threading only 2.)"""
    n = (_sysctl_int("hw.perflevel0.physicalcpu") or _sysctl_int("hw.physicalcpu")
         or (os.cpu_count() or 4) // 2)
    return max(2, min(6, n))


@dataclass
class Item:
    src: SourceFile
    result: Converted | None = None
    error: str | None = None
    unsupported: bool = False
    seconds: float = 0.0


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            s = f"{size:.0f}" if unit == "B" else f"{size:.1f}"
            return s.replace(".", ",") + " " + unit
        size /= 1024
    return f"{n} B"


def _is_pdf(path: Path) -> bool:
    if path.suffix.lower() == ".pdf":
        return True
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def unlock_pdfs(col: Collection, workdir: Path, ask: AskPassword | None, emit: Emit) -> None:
    """PDFs that cannot be opened without a password: ask for it before anything is
    converted, so the user answers once at the start instead of watching the whole run.

    An unlocked PDF is replaced by a decrypted copy in the (private, temporary) work
    folder, so every later step — the OCR helper renders pages itself — just works.
    A PDF without a (correct) password is skipped and named in the report."""
    import pymupdf
    locked: list[tuple[SourceFile, object]] = []
    for f in col.files:
        if not _is_pdf(f.path):
            continue
        try:
            doc = pymupdf.open(f.path)
        except Exception:
            continue                    # damaged: convert_pdf reports it
        if doc.needs_pass and not doc.authenticate(""):
            locked.append((f, doc))
        else:
            doc.close()
    if not locked:
        return

    workdir.mkdir(parents=True, exist_ok=True)
    emit({"event": "stage", "stage": "password",
          "message": f"Menunggu password untuk {len(locked)} PDF…"})
    dropped: set[int] = set()
    for n, (f, doc) in enumerate(locked, 1):
        reason = "PDF berpassword — password tidak diisi"
        try:
            for attempt in range(1, MAX_PASSWORD_ATTEMPTS + 1):
                pw = ask(f.display, attempt, n, len(locked)) if ask else None
                if not pw:
                    break
                if doc.authenticate(pw):
                    out = workdir / f"{uuid.uuid4().hex}.pdf"
                    try:
                        doc.save(out, encryption=pymupdf.PDF_ENCRYPT_NONE)
                    except Exception as e:
                        reason = f"PDF berpassword — tidak bisa dibuka ({type(e).__name__})"
                        break
                    f.path = out
                    reason = ""
                    break
                reason = "PDF berpassword — password salah"
        finally:
            doc.close()
        if reason:
            dropped.add(id(f))
            col.skipped.append(Skipped(f.display, reason))
            emit({"event": "warning", "message": f"{f.display}: dilewati ({reason})"})
    col.files = [f for f in col.files if id(f) not in dropped]


_ACTIVE: dict = {}


def emergency_cleanup() -> None:
    """Called on SIGTERM / cancel from the GUI."""
    ocr = _ACTIVE.get("ocr")
    if ocr:
        try:
            ocr.close()
        except Exception:
            pass
    kill_children()                     # LibreOffice; nothing new is started after this
    tmp = _ACTIVE.get("tmp")
    for _ in range(20):                 # worker threads may still be writing for a moment
        if not tmp or not os.path.exists(tmp):
            break
        shutil.rmtree(tmp, ignore_errors=True)
        time.sleep(0.05)


def run(opts: Options, emit: Emit) -> dict:
    clash = next((p for p in opts.inputs if same_file(p, opts.output)), None)
    if clash is not None:       # an explicit -o (or a save panel) pointing at an input
        raise SystemExit(f"File hasil tidak boleh sama dengan file input: {clash.name}"
                         " — pilih nama lain untuk hasilnya")
    started = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="zip2md_"))
    _ACTIVE["tmp"] = tmp
    ocr = None
    try:
        emit({"event": "stage", "stage": "extract", "message": "Mengekstrak arsip…"})
        try:
            col = collect(opts.inputs, tmp / "src", opts.labels)
        except ArchiveError as e:
            raise SystemExit(f"Gagal membaca input: {e}")
        unlock_pdfs(col, tmp / "unlocked", opts.ask_password, emit)

        ocr_workers = opts.ocr_workers or default_ocr_workers()
        ocr = make_ocr(opts.langs, opts.fast, ocr_workers)
        _ACTIVE["ocr"] = ocr
        ocr_name = getattr(ocr, "name", None)
        if ocr is None:
            emit({"event": "warning", "message": "OCR tidak tersedia — gambar & PDF scan tidak akan terbaca"})

        ctx = Context(ocr=ocr, tmp=tmp / "work", force_ocr=opts.force_ocr,
                      ocr_embedded=opts.ocr_embedded, ocr_threads=ocr_workers)
        ctx.tmp.mkdir(parents=True, exist_ok=True)

        items = [Item(f) for f in col.files]
        # Old Office formats: one LibreOffice session for all of them, started now so it
        # runs while everything else converts.
        is_legacy = lambda it: it.src.path.suffix.lower() in LEGACY_EXT
        ctx.legacy = LegacyBatch(ctx)
        ctx.legacy.start([it.src.path for it in items if is_legacy(it)])
        total = len(items)
        emit({"event": "start", "total": total, "skipped": len(col.skipped), "ocr": ocr_name})
        if hasattr(ocr, "on_status"):       # "waiting for the OCR engine" and back
            ocr.on_status = lambda m: emit({"event": "stage", "stage": "ocr",
                                            "message": m or f"Mengonversi {total} file…"})

        def work(item: Item) -> Item:
            t0 = time.time()
            try:
                item.result = convert(item.src.path, ctx)
            except Unsupported as e:
                item.error, item.unsupported = str(e), True
            except ConversionError as e:
                item.error = str(e)
            except Exception as e:  # never let one file kill the whole run
                item.error = f"{type(e).__name__}: {str(e)[:300]}"
            if item.error:  # one line, no temp-folder paths
                item.error = " ".join(item.error.replace(str(tmp), "…").split())
            item.seconds = time.time() - t0
            return item

        done = 0
        # at least one file thread per OCR process, or a folder of photos could
        # not keep all of them busy
        with ThreadPoolExecutor(max(1, opts.workers, ocr_workers if ocr else 1)) as ex:
            futures = []
            # legacy files go last: they wait for the LibreOffice batch anyway
            for it in sorted(items, key=is_legacy):
                futures.append(ex.submit(work, it))
            for fut in as_completed(futures):
                it = fut.result()
                done += 1
                status = "skipped" if it.unsupported else "error" if it.error else (
                    "ocr" if it.result and it.result.ocr_used else "ok")
                emit({"event": "file", "done": done, "total": total, "path": it.src.display,
                      "status": status, "seconds": round(it.seconds, 2),
                      "method": it.result.method if it.result else None,
                      "message": it.error or ", ".join(it.result.warnings) if (it.error or (it.result and it.result.warnings)) else None})

        retries = getattr(ocr, "retries", 0)
        if retries:
            emit({"event": "warning",
                  "message": f"{retries} permintaan OCR diulang karena worker macet/berhenti"})
        notes: list[str] = []
        unstable, suspect = getattr(ocr, "unstable", 0), getattr(ocr, "suspect_pages", 0)
        if getattr(ocr, "untrusted", False):
            msg = ("OCR di Mac ini tidak lolos uji-diri — teks hasil OCR mungkin tidak lengkap."
                   " Restart Mac, lalu konversi ulang")
            notes.append(msg)
            emit({"event": "warning", "message": msg})
        elif unstable:
            msg = f"Mesin OCR bermasalah {unstable}× dan dimulai ulang otomatis"
            if suspect:
                msg += (f"; hingga {suspect} halaman yang dibaca sebelum itu mungkin tidak lengkap"
                        " — sebaiknya konversi ulang")
                notes.append(msg)
            emit({"event": "warning", "message": msg})
        emit({"event": "stage", "stage": "assemble", "message": "Menyusun Markdown…"})
        title = opts.title or (opts.name_of(opts.inputs[0]) if len(opts.inputs) == 1 else "Gabungan dokumen")
        md, stats = assemble(title, items, col.skipped, opts, ocr_name, notes)
        stats["seconds"] = round(time.time() - started, 1)

        opts.output.parent.mkdir(parents=True, exist_ok=True)
        partial = opts.output.with_name(opts.output.name + ".part")
        partial.write_text(md, encoding="utf-8")
        os.replace(partial, opts.output)          # atomic: never leave a half-written file
        stats["output"] = str(opts.output)
        stats["bytes"] = opts.output.stat().st_size
        emit({"event": "done", **stats})
        return stats
    finally:
        if ocr:
            ocr.close()
        _ACTIVE.clear()
        shutil.rmtree(tmp, ignore_errors=True)


def _yaml(v) -> str:
    return json.dumps(v, ensure_ascii=False) if isinstance(v, str) else str(v)


def assemble(title: str, items: list[Item], skipped: list[Skipped], opts: Options,
             ocr_name: str | None, notes: list[str] | None = None) -> tuple[str, dict]:
    ok = [it for it in items if it.result is not None]
    failed = [it for it in items if it.error and not it.unsupported]
    unsupported = [it for it in items if it.unsupported]
    ocr_count = sum(1 for it in ok if it.result.ocr_used)

    stats = {"files_total": len(items) + len(skipped), "files_converted": len(ok),
             "files_ocr": ocr_count, "files_failed": len(failed),
             "files_skipped": len(unsupported) + len(skipped)}

    from importlib.metadata import PackageNotFoundError, version
    try:
        mid_ver = version("markitdown")
    except PackageNotFoundError:
        mid_ver = "?"

    now = datetime.now().astimezone()
    front = {
        "title": title,
        "source": [opts.name_of(p) for p in opts.inputs] if len(opts.inputs) > 1 else opts.name_of(opts.inputs[0]),
        "generated": now.isoformat(timespec="seconds"),
        # this line marks the file as ours: paths.made_by_zip2markdown (and the app)
        # only ever overwrite a file that carries it
        "generator": f"Zip2Markdown {__version__} (markitdown {mid_ver}; OCR: {ocr_name or 'tidak ada'})",
        "ocr_languages": ",".join(opts.langs),
        **stats,
    }
    out: list[str] = ["---"]
    for k, v in front.items():
        if isinstance(v, list):
            out.append(f"{k}:")
            out += [f"  - {_yaml(x)}" for x in v]
        else:
            out.append(f"{k}: {_yaml(v)}")
    out += ["---", "", f"# {title}", ""]

    out.append(
        f"> Dokumen ini menggabungkan **{len(ok)} file** dari `{front['source'] if isinstance(front['source'], str) else ', '.join(front['source'])}`"
        f" menjadi satu Markdown. **{ocr_count} file** dibaca dengan OCR ({ocr_name or '—'});"
        " teks hasil OCR dibuat otomatis dan bisa mengandung kesalahan."
        " Setiap file berada di bagian `##` sendiri; batas halaman PDF ditandai dengan komentar `<!-- Halaman N -->`."
    )
    for note in notes or []:
        out += ["", f"> ⚠️ {note}"]
    out.append("")

    # ---- table of contents
    out += ["## Daftar Isi", ""]
    for n, it in enumerate(ok, 1):
        r = it.result
        tag = " · OCR" if r.ocr_used else ""
        out.append(f"{n}. [{mdutil.escape_inline(it.src.display)}](#file-{n}) — {r.kind}{tag}")
    if failed or unsupported or skipped:
        out.append(f"{len(ok) + 1}. [Laporan pemrosesan](#laporan-pemrosesan)")
    out.append("")

    # ---- one section per file
    for n, it in enumerate(ok, 1):
        r = it.result
        meta = [f"**Jenis:** {r.kind}", f"**Ukuran:** {human_size(it.src.size)}", *r.details,
                f"**Metode:** {r.method}"]
        pct = [c for c in r.ocr_conf if c > 0]
        if pct:
            meta.append(f"**Keyakinan OCR:** {round(100 * sum(pct) / len(pct))}%")
        body = mdutil.close_fences(mdutil.normalize(mdutil.demote_headings(r.markdown, 2)))
        if not body.strip():
            body = "*(Tidak ada teks yang dapat diekstrak dari file ini.)*"
        out += ["---", "", f'<a id="file-{n}"></a>', "", f"## {n}. {mdutil.escape_inline(it.src.display)}", "",
                "> " + " · ".join(meta)]
        for w in r.warnings:
            out.append(f">\n> ⚠️ {w}")
        out += ["", body, ""]

    # ---- processing report
    if failed or unsupported or skipped:
        out += ["---", "", '<a id="laporan-pemrosesan"></a>', "", "## Laporan pemrosesan", ""]
        rows = [["File", "Status", "Keterangan"]]
        rows += [[f"`{it.src.display}`", "Gagal", it.error] for it in failed]
        rows += [[f"`{it.src.display}`", "Dilewati", it.error] for it in unsupported]
        rows += [[f"`{s.display}`", "Dilewati", s.reason] for s in skipped]
        out += [mdutil.table(rows), ""]

    return mdutil.normalize("\n".join(out)) + "\n", stats
