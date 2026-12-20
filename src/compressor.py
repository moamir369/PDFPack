import io
import threading
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

LEVELS = ("High", "Medium", "Strong", "Extreme")


class PDFCompressor:
    # High keeps PDF source pages unchanged. Other levels rasterize pages.
    # Values: (DPI, JPEG quality)
    PROFILES = {
        "High": (220, 92),
        "Medium": (130, 78),
        "Strong": (90, 65),
        "Extreme": (72, 45),
    }
    A4 = (595.28, 841.89)

    def __init__(self, target_mb=0.95):
        self.target_size = int(target_mb * 1_000_000)
        self._render_cache = {}
        self._size_cache = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _to_rgb(img):
        """Fix orientation and flatten transparency onto white."""
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info):
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, "white")
            bg.paste(img, mask=img.getchannel("A"))
            return bg
        return img.convert("RGB")

    def _profile(self, entry, level):
        """Return (dpi, jpeg_quality) for a level, or the custom values."""
        if level == "Custom":
            return (max(20, int(entry.get("dpi", 130))),
                    max(5, min(95, int(entry.get("jpeg", 60)))))
        return self.PROFILES[level]

    @staticmethod
    def _key(entry, level, gray=None):
        try:
            mtime = Path(entry["path"]).stat().st_mtime_ns
        except OSError:
            mtime = 0
        if gray is None:
            gray = bool(entry.get("gray"))
        custom = ((entry.get("dpi"), entry.get("jpeg"))
                  if level == "Custom" else None)
        return (str(entry["path"]), entry.get("page"), entry["type"],
                level, mtime, gray, custom)

    # ------------------------------------------------------------ rendering
    def _render(self, entry, level):
        """Return (jpeg_bytes, page_width_pt, page_height_pt)."""
        dpi, quality = self._profile(entry, level)

        if entry["type"] == "pdf":
            with pymupdf.open(str(entry["path"])) as src:
                page = src.load_page(entry["page"])
                w, h = page.rect.width, page.rect.height
                pix = page.get_pixmap(
                    matrix=pymupdf.Matrix(dpi / 72, dpi / 72),
                    colorspace=pymupdf.csRGB, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height),
                                      pix.samples)
        else:
            with Image.open(entry["path"]) as source:
                img = self._to_rgb(source)
            # Page orientation follows the image orientation.
            w, h = self.A4 if img.height >= img.width else self.A4[::-1]
            pw, ph = int(w / 72 * dpi), int(h / 72 * dpi)
            resampling = getattr(Image, "Resampling", Image)
            img.thumbnail((pw - 24, ph - 24), resampling.LANCZOS)
            canvas = Image.new("RGB", (pw, ph), "white")
            canvas.paste(img, ((pw - img.width) // 2,
                               (ph - img.height) // 2))
            img.close()
            img = canvas

        if entry.get("gray"):
            gray_img = img.convert("L")
            img.close()
            img = gray_img

        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True,
                 progressive=True)
        img.close()
        return buf.getvalue(), w, h

    def _render_cached(self, entry, level):
        key = self._key(entry, level)
        with self._lock:
            if key not in self._render_cache:
                self._render_cache[key] = self._render(entry, level)
            return self._render_cache[key]

    # ------------------------------------------------------------ building
    def _build(self, pages):
        with self._lock:
            out = pymupdf.open()
            sources = {}
            pending = None  # [path, first_page, last_page]

            def flush():
                nonlocal pending
                if pending:
                    path, first, last = pending
                    out.insert_pdf(sources[path], from_page=first,
                                   to_page=last)
                    pending = None

            try:
                for e in pages:
                    level = e.get("quality", "High")
                    if (e["type"] == "pdf" and level == "High"
                            and not e.get("gray")):
                        path = str(e["path"])
                        if path not in sources:
                            sources[path] = pymupdf.open(path)
                        # Group consecutive pages of the same file.
                        if (pending and pending[0] == path
                                and pending[2] + 1 == e["page"]):
                            pending[2] = e["page"]
                        else:
                            flush()
                            pending = [path, e["page"], e["page"]]
                        continue

                    flush()
                    data, w, h = self._render_cached(e, level)
                    page = out.new_page(width=w, height=h)
                    page.insert_image(page.rect, stream=data)
                flush()
                return out.tobytes(garbage=4, deflate=True, clean=True)
            finally:
                out.close()
                for doc in sources.values():
                    doc.close()

    def build_pdf(self, pages):
        return self._build(pages)

    # ------------------------------------------------------------ sizes
    def estimate(self, pages):
        """Exact size in bytes of the PDF that would be exported."""
        if not pages:
            raise ValueError("No pages to estimate.")
        return len(self._build(pages))

    def page_size(self, entry, level=None, gray=None):
        """Approximate size of one page on its own (shared fonts are
        counted per page, so the sum can be a bit above the real total)."""
        level = level or entry.get("quality", "High")
        if gray is None:
            gray = bool(entry.get("gray"))
        key = self._key(entry, level, gray)
        with self._lock:
            if key not in self._size_cache:
                tmp = dict(entry, quality=level, gray=gray)
                self._size_cache[key] = len(self._build([tmp]))
            return self._size_cache[key]

    # ------------------------------------------------------------ auto fit
    def auto_fit(self, pages):
        """Reach the target size in two phases:
        1) lower the quality of the biggest unlocked pages;
        2) if still over, convert unlocked pages to grayscale.
        Locked pages and Custom pages are never changed.

        Returns (qualities, grays, real_total_bytes, reached_target)."""
        quals = [e.get("quality", "High") for e in pages]
        grays = [bool(e.get("gray")) for e in pages]
        skip = set()

        def real_total():
            snapshot = [dict(e, quality=q, gray=g)
                        for e, q, g in zip(pages, quals, grays)]
            return len(self._build(snapshot))

        def free(i):
            return not pages[i].get("locked") and quals[i] != "Custom"

        total = real_total()

        # Phase 1: lower the quality level.
        while total > self.target_size:
            candidates = [i for i in range(len(pages))
                          if free(i) and quals[i] != LEVELS[-1]
                          and i not in skip]
            if not candidates:
                break

            sizes = {i: self.page_size(pages[i], quals[i], grays[i])
                     for i in candidates}
            i = max(candidates, key=sizes.get)

            new_level = None
            for level in LEVELS[LEVELS.index(quals[i]) + 1:]:
                if self.page_size(pages[i], level, grays[i]) < sizes[i]:
                    new_level = level
                    break

            if new_level is None:
                skip.add(i)
                continue

            quals[i] = new_level
            total = real_total()

        # Phase 2: grayscale, biggest pages first.
        if total > self.target_size:
            order = sorted(
                (i for i in range(len(pages)) if free(i) and not grays[i]),
                key=lambda k: self.page_size(pages[k], quals[k], False),
                reverse=True)
            for i in order:
                if total <= self.target_size:
                    break
                if (self.page_size(pages[i], quals[i], True)
                        < self.page_size(pages[i], quals[i], False)):
                    grays[i] = True
                    total = real_total()

        return quals, grays, total, total <= self.target_size

    # ------------------------------------------------------------ export
    def compress(self, pages, output_path):
        if not pages:
            raise ValueError("No pages to export.")
        data = self._build(pages)
        Path(output_path).write_bytes(data)
        size = len(data)
        return {
            "success": size <= self.target_size,
            "size_kb": size / 1024,
            "size_bytes": size,
            "size_mb": size / 1_000_000,
            "pages": len(pages),
            "target_kb": self.target_size / 1024,
            "target_mb": self.target_size / 1_000_000,
        }
