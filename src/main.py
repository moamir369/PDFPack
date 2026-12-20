import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont
from pathlib import Path

import pymupdf
from PIL import Image, ImageTk, ImageOps

from compressor import PDFCompressor


QUALITY_OPTIONS = ("High", "Medium", "Strong", "Extreme", "Custom")
TARGET_MB = 0.95

# ---- colors ----
BG = "#f3f4f6"
CARD = "#ffffff"
HEADER = "#1e3a5f"
ACCENT = "#2563eb"
ACCENT_DARK = "#1d4ed8"
TEXT = "#111827"
MUTED = "#6b7280"
OK = "#16a34a"
BAD = "#dc2626"
LOCKED = "#b45309"

GREEN_BAR = "Green.Horizontal.TProgressbar"
RED_BAR = "Red.Horizontal.TProgressbar"


def fmt_size(num_bytes):
    if num_bytes >= 1_000_000:
        return f"{num_bytes / 1_000_000:.2f} MB"
    return f"{num_bytes / 1024:.0f} KB"


class PDFPackApp:
    def __init__(self, root):
        self.root = root
        self.root.title("PDFPack")
        self.root.geometry("1220x820")
        self.root.minsize(960, 660)
        self.root.configure(bg=BG)

        self.pages = []
        self.preview_image = None
        self.preview_entry_id = None
        self.compressor = PDFCompressor(target_mb=TARGET_MB)

        self.busy = False            # Auto Fit / Export running
        self.tasks = queue.Queue()   # callbacks coming from threads
        self.size_job = None         # pending "after" id for size update
        self.size_gen = 0            # invalidates stale size results
        self.last_total = None       # last exact total size in bytes
        self.action_buttons = []

        self.setup_style()
        self.setup_ui()
        self.show_size_panel()
        self.poll_tasks()

    # ------------------------------------------------------------ style
    def setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        base = tkfont.nametofont("TkDefaultFont")
        base.configure(size=10)
        self.font_bold = base.copy()
        self.font_bold.configure(weight="bold")
        self.font_title = base.copy()
        self.font_title.configure(size=18, weight="bold")
        self.font_big = base.copy()
        self.font_big.configure(size=26, weight="bold")

        style.configure(".", background=BG, foreground=TEXT)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Card.TFrame", background=CARD)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("Muted.Card.TLabel", background=CARD,
                        foreground=MUTED)
        style.configure("TLabelframe", background=BG, bordercolor="#d1d5db")
        style.configure("TLabelframe.Label", background=BG,
                        foreground=TEXT, font=self.font_bold)
        style.configure("TCheckbutton", background=BG)

        style.configure("TButton", padding=(12, 7), background="#e5e7eb",
                        borderwidth=0)
        style.map("TButton", background=[("active", "#d1d5db")])
        style.configure("Accent.TButton", background=ACCENT,
                        foreground="white", padding=(14, 7))
        style.map("Accent.TButton",
                  background=[("disabled", "#9ca3af"),
                              ("active", ACCENT_DARK)],
                  foreground=[("disabled", "white")])

        style.configure("Treeview", rowheight=27, background="white",
                        fieldbackground="white", bordercolor="#d1d5db")
        style.configure("Treeview.Heading", font=self.font_bold,
                        padding=6, background="#e5e7eb")
        style.map("Treeview", background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])

        for name, color in ((GREEN_BAR, OK), (RED_BAR, BAD)):
            style.configure(name, troughcolor="#e5e7eb", background=color,
                            bordercolor="#e5e7eb", thickness=16)

    # ------------------------------------------------------------ UI
    def setup_ui(self):
        # header
        header = tk.Frame(self.root, bg=HEADER)
        header.pack(fill="x")
        tk.Label(header, text="PDFPack", bg=HEADER,
                 fg="white", font=self.font_title).pack(
            side="left", padx=18, pady=12)
        tk.Label(header, text="Merge images and PDFs into one PDF that fits your size limit",
                 bg=HEADER, fg="#bfdbfe").pack(side="left", pady=12)

        # toolbar
        toolbar = ttk.Frame(self.root)
        toolbar.pack(fill="x", padx=15, pady=(12, 4))
        buttons = [
            ("Add Files", self.add_files, None),
            ("Remove", self.remove_selected, None),
            ("Move Up", lambda: self.move_item(-1), None),
            ("Move Down", lambda: self.move_item(1), None),
        ]
        for label, command, style in buttons:
            ttk.Button(toolbar, text=label, command=command).pack(
                side="left", padx=3)

        for label, command in (("Export PDF", self.export_pdf),
                               ("Auto Fit (< 1 MB)", self.auto_fit)):
            btn = ttk.Button(toolbar, text=label, command=command,
                             style="Accent.TButton")
            btn.pack(side="right", padx=3)
            self.action_buttons.append(btn)

        # main area
        main = ttk.PanedWindow(self.root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=15, pady=8)
        left = ttk.Frame(main, padding=(0, 0, 8, 0))
        right = ttk.Frame(main, padding=(8, 0, 0, 0))
        main.add(left, weight=3)
        main.add(right, weight=2)

        # ---- left: page table ----
        ttk.Label(left, text="Document Pages",
                  font=self.font_bold).pack(anchor="w", pady=(0, 6))
        table_frame = ttk.Frame(left)
        table_frame.pack(fill="both", expand=True)

        columns = ("no", "file", "page", "quality", "lock", "size")
        self.tree = ttk.Treeview(table_frame, columns=columns,
                                 show="headings", selectmode="browse")
        headings = {"no": ("#", 40), "file": ("File", 230),
                    "page": ("Page", 60), "quality": ("Quality", 150),
                    "lock": ("Lock", 50), "size": ("Size", 80)}
        for col, (title, width) in headings.items():
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, minwidth=40,
                             anchor="w" if col == "file" else "center",
                             stretch=(col == "file"))
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical",
                                  command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.tag_configure("locked", foreground=LOCKED)
        self.tree.bind("<<TreeviewSelect>>", self.show_preview)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())

        quality_box = ttk.LabelFrame(left, text="Selected page quality",
                                     padding=10)
        quality_box.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(quality_box)
        row.pack(fill="x")
        self.quality_var = tk.StringVar(value="High")
        self.quality_combo = ttk.Combobox(
            row, textvariable=self.quality_var, values=QUALITY_OPTIONS,
            state="readonly", width=12)
        self.quality_combo.pack(side="left", padx=(0, 8))
        self.quality_combo.bind("<<ComboboxSelected>>", self.apply_quality)
        ttk.Button(row, text="Apply to all pages",
                   command=self.apply_quality_to_all).pack(side="left")
        self.lock_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Lock quality", variable=self.lock_var,
                        command=self.toggle_lock).pack(side="left", padx=12)

        row2 = ttk.Frame(quality_box)
        row2.pack(fill="x", pady=(8, 0))
        self.gray_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="Grayscale (much smaller)",
                        variable=self.gray_var,
                        command=self.apply_quality).pack(side="left")
        ttk.Button(row2, text="Apply to this file",
                   command=self.apply_to_file).pack(side="left", padx=12)

        custom = ttk.Frame(quality_box)
        custom.pack(fill="x", pady=(8, 0))
        custom.columnconfigure(1, weight=1)
        self.dpi_var = tk.DoubleVar(value=130)
        self.jpeg_var = tk.DoubleVar(value=60)
        ttk.Label(custom, text="Resolution (DPI)").grid(
            row=0, column=0, sticky="w")
        self.dpi_scale = ttk.Scale(
            custom, from_=40, to=220, variable=self.dpi_var,
            command=lambda v: self.update_custom_state())
        self.dpi_scale.grid(row=0, column=1, sticky="ew", padx=8)
        self.dpi_label = ttk.Label(custom, width=5)
        self.dpi_label.grid(row=0, column=2)
        ttk.Label(custom, text="JPEG quality").grid(
            row=1, column=0, sticky="w")
        self.jpeg_scale = ttk.Scale(
            custom, from_=10, to=95, variable=self.jpeg_var,
            command=lambda v: self.update_custom_state())
        self.jpeg_scale.grid(row=1, column=1, sticky="ew", padx=8)
        self.jpeg_label = ttk.Label(custom, width=5)
        self.jpeg_label.grid(row=1, column=2)
        for scale in (self.dpi_scale, self.jpeg_scale):
            scale.bind("<ButtonRelease-1>", self.apply_quality)
            scale.bind("<KeyRelease>", self.apply_quality)

        ttk.Label(
            quality_box,
            text="Choose Custom to set DPI and JPEG quality yourself.\n"
                 "Locked and Custom pages are never changed by Auto Fit.",
            foreground=MUTED, wraplength=520, justify="left"
        ).pack(anchor="w", pady=(8, 0))
        self.update_custom_state()

        # ---- right: preview + size card ----
        ttk.Label(right, text="Page Preview",
                  font=self.font_bold).pack(anchor="w", pady=(0, 6))
        preview_card = tk.Frame(right, bg=CARD, highlightthickness=1,
                                highlightbackground="#d1d5db")
        preview_card.pack(fill="both", expand=True)
        self.preview = tk.Label(preview_card, text="Select a page to preview",
                                bg=CARD, fg=MUTED)
        self.preview.pack(fill="both", expand=True, padx=6, pady=6)

        size_card = tk.Frame(right, bg=CARD, highlightthickness=1,
                             highlightbackground="#d1d5db")
        size_card.pack(fill="x", pady=(10, 0))
        inner = ttk.Frame(size_card, style="Card.TFrame", padding=14)
        inner.pack(fill="x")

        ttk.Label(inner, text="FINAL PDF SIZE", style="Muted.Card.TLabel",
                  font=self.font_bold).pack(anchor="w")
        self.size_big = ttk.Label(inner, text="-", style="Card.TLabel",
                                  font=self.font_big)
        self.size_big.pack(anchor="w", pady=(2, 0))
        self.size_target = ttk.Label(inner, text="", style="Muted.Card.TLabel")
        self.size_target.pack(anchor="w")
        self.progress = ttk.Progressbar(inner, style=GREEN_BAR,
                                        maximum=100, value=0)
        self.progress.pack(fill="x", pady=(10, 6))
        self.size_info = ttk.Label(inner, text="", style="Card.TLabel",
                                   wraplength=380, justify="left")
        self.size_info.pack(anchor="w")

        # footer
        footer = tk.Frame(self.root, bg="#e5e7eb")
        footer.pack(fill="x", side="bottom")
        self.status = tk.Label(footer, text="0 pages added", bg="#e5e7eb",
                               fg=TEXT, anchor="w")
        self.status.pack(side="left", padx=15, pady=6)

    # ------------------------------------------------------------ threads
    def poll_tasks(self):
        """Run callbacks queued by worker threads, in the Tk thread."""
        try:
            while True:
                self.tasks.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(100, self.poll_tasks)

    def set_busy(self, busy):
        self.busy = busy
        self.root.config(cursor="watch" if busy else "")
        for btn in self.action_buttons:
            btn.state(["disabled"] if busy else ["!disabled"])

    def run_in_background(self, work, done, message):
        if self.busy:
            return
        self.set_busy(True)
        self.status.config(text=message)

        def target():
            result, error = None, None
            try:
                result = work()
            except Exception as exc:
                error = exc
            self.tasks.put(lambda: finish(result, error))

        def finish(result, error):
            self.set_busy(False)
            self.update_status()
            done(result, error)

        threading.Thread(target=target, daemon=True).start()

    # ------------------------------------------------------------ size panel
    def show_size_panel(self, total=None, sizes=None, calculating=False):
        target = self.compressor.target_size
        self.size_target.config(text=f"Target: {fmt_size(target)}")

        if not self.pages:
            self.size_big.config(text="-", foreground=MUTED)
            self.progress.config(value=0, style=GREEN_BAR)
            self.size_info.config(text="Add files to see the final size.")
            return
        if total is None:
            self.size_big.config(text="...", foreground=MUTED)
            self.size_info.config(
                text="Calculating the exact size of the final PDF..."
                if calculating else "")
            return

        ok = total <= target
        color = OK if ok else BAD
        self.size_big.config(text=fmt_size(total), foreground=color)
        self.progress.config(style=GREEN_BAR if ok else RED_BAR,
                             value=min(total / target * 100, 100))

        if ok:
            msg = f"Under the target by {fmt_size(target - total)}."
        else:
            msg = (f"Over the target by {fmt_size(total - target)}. "
                   f"Press Auto Fit or lower some pages.")
        if sizes:
            biggest = max(range(len(sizes)), key=sizes.__getitem__)
            name = self.pages[biggest]["path"].name
            msg += (f"\n{len(self.pages)} pages. Largest: "
                    f"#{biggest + 1} {name} ({fmt_size(sizes[biggest])}).")
        self.size_info.config(text=msg)

    def schedule_size_update(self):
        """Recalculate the exact PDF size shortly after the last change."""
        self.size_gen += 1
        self.last_total = None
        if self.size_job is not None:
            self.root.after_cancel(self.size_job)
            self.size_job = None
        if not self.pages:
            self.show_size_panel()
            return
        self.show_size_panel(calculating=True)
        self.size_job = self.root.after(500, self.start_size_calc)

    def start_size_calc(self):
        self.size_job = None
        gen = self.size_gen
        snapshot = [dict(e) for e in self.pages]
        comp = self.compressor

        def worker():
            sizes, total, error = None, None, None
            try:
                sizes = [comp.page_size(e) for e in snapshot]
                total = comp.estimate(snapshot)
            except Exception as exc:
                error = exc
            self.tasks.put(lambda: self.size_done(gen, sizes, total, error))

        threading.Thread(target=worker, daemon=True).start()

    def size_done(self, gen, sizes, total, error):
        if gen != self.size_gen:   # something changed meanwhile
            return
        if error:
            self.size_big.config(text="Error", foreground=BAD)
            self.size_info.config(text=str(error))
            return
        self.last_total = total
        for entry, size in zip(self.pages, sizes):
            entry["size"] = size
        self.redraw_tree()
        self.show_size_panel(total, sizes)

    # ------------------------------------------------------------ files
    def add_files(self):
        files = filedialog.askopenfilenames(
            title="Select Images and PDF Files",
            filetypes=[
                ("Supported Documents", "*.jpg *.jpeg *.png *.webp *.pdf"),
                ("Images", "*.jpg *.jpeg *.png *.webp"),
                ("PDF Files", "*.pdf"), ("All Files", "*.*")
            ])
        added = 0
        for file in files:
            path = Path(file)
            try:
                if path.suffix.lower() == ".pdf":
                    with pymupdf.open(str(path)) as doc:
                        if doc.needs_pass:
                            raise ValueError(
                                "Password-protected PDF is not supported.")
                        total = len(doc)
                        for page_number in range(total):
                            self.pages.append({
                                "path": path, "page": page_number,
                                "type": "pdf", "quality": "High",
                                "total": total, "locked": False})
                            added += 1
                else:
                    with Image.open(path) as img:
                        img.verify()
                    self.pages.append({
                        "path": path, "page": None, "type": "image",
                        "quality": "High", "locked": False})
                    added += 1
            except Exception as error:
                messagebox.showerror(
                    "File Error", f"Could not load:\n{path.name}\n\n{error}")

        if added:
            self.refresh_tree(len(self.pages) - 1)

    # ------------------------------------------------------------ table
    def row_values(self, index):
        e = self.pages[index]
        page = f"{e['page'] + 1}/{e['total']}" if e["type"] == "pdf" else "-"
        size = fmt_size(e["size"]) if e.get("size") else "..."
        quality = e.get("quality", "High")
        if quality == "Custom":
            quality = f"Custom {e.get('dpi', 130)}/{e.get('jpeg', 60)}"
        if e.get("gray"):
            quality += " + gray"
        return (f"{index + 1:02d}", e["path"].name, page, quality,
                "yes" if e.get("locked") else "", size)

    def redraw_tree(self):
        """Update the table. Edits rows in place when the count is the same,
        so the selection and the preview are not disturbed."""
        children = self.tree.get_children()
        if len(children) == len(self.pages):
            for index, iid in enumerate(children):
                self.tree.item(
                    iid, values=self.row_values(index),
                    tags=("locked",) if self.pages[index].get("locked")
                    else ())
            return
        self.tree.delete(*children)
        for index, e in enumerate(self.pages):
            self.tree.insert(
                "", "end", iid=str(index), values=self.row_values(index),
                tags=("locked",) if e.get("locked") else ())

    def refresh_tree(self, selected_index=None):
        self.redraw_tree()
        self.update_status()
        if selected_index is not None and self.pages:
            selected_index = max(0, min(selected_index, len(self.pages) - 1))
            iid = str(selected_index)
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self.show_preview()
        self.schedule_size_update()

    def selected_index(self):
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def show_preview(self, event=None):
        index = self.selected_index()
        if index is None or index >= len(self.pages):
            return
        entry = self.pages[index]
        self.quality_var.set(entry.get("quality", "High"))
        self.lock_var.set(entry.get("locked", False))
        self.gray_var.set(entry.get("gray", False))
        self.dpi_var.set(entry.get("dpi", 130))
        self.jpeg_var.set(entry.get("jpeg", 60))
        self.update_custom_state()
        if self.preview_entry_id == id(entry):
            return   # same page, image already shown
        try:
            if entry["type"] == "pdf":
                with pymupdf.open(str(entry["path"])) as doc:
                    page = doc.load_page(entry["page"])
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5),
                                          alpha=False)
                    img = Image.frombytes("RGB", (pix.width, pix.height),
                                          pix.samples)
            else:
                with Image.open(entry["path"]) as source:
                    img = ImageOps.exif_transpose(source).convert("RGB")
            img.thumbnail((520, 460))
            self.preview_image = ImageTk.PhotoImage(img)
            self.preview.config(image=self.preview_image, text="")
            self.preview_entry_id = id(entry)
            img.close()
        except Exception as error:
            messagebox.showerror("Preview Error", str(error))

    def clear_preview(self):
        self.preview.config(image="", text="Select a page to preview")
        self.preview_image = None
        self.preview_entry_id = None

    # ------------------------------------------------------------ quality
    def update_custom_state(self):
        custom = self.quality_var.get() == "Custom"
        for scale in (self.dpi_scale, self.jpeg_scale):
            scale.state(["!disabled"] if custom else ["disabled"])
        self.dpi_label.config(text=str(int(round(self.dpi_var.get()))))
        self.jpeg_label.config(text=str(int(round(self.jpeg_var.get()))))

    def apply_quality(self, event=None):
        index = self.selected_index()
        if index is None:
            return
        e = self.pages[index]
        e["quality"] = self.quality_var.get()
        e["gray"] = self.gray_var.get()
        e["dpi"] = int(round(self.dpi_var.get()))
        e["jpeg"] = int(round(self.jpeg_var.get()))
        e.pop("size", None)
        self.update_custom_state()
        self.refresh_tree(index)

    def copy_settings(self, entry):
        entry["quality"] = self.quality_var.get()
        entry["gray"] = self.gray_var.get()
        entry["dpi"] = int(round(self.dpi_var.get()))
        entry["jpeg"] = int(round(self.jpeg_var.get()))
        entry.pop("size", None)

    def apply_quality_to_all(self):
        if not self.pages:
            return
        for entry in self.pages:
            self.copy_settings(entry)
        self.refresh_tree(self.selected_index())

    def apply_to_file(self):
        index = self.selected_index()
        if index is None:
            return
        path = self.pages[index]["path"]
        for entry in self.pages:
            if entry["path"] == path:
                self.copy_settings(entry)
        self.refresh_tree(index)

    def toggle_lock(self):
        index = self.selected_index()
        if index is None:
            return
        self.pages[index]["locked"] = self.lock_var.get()
        self.refresh_tree(index)

    # ------------------------------------------------------------ edit
    def remove_selected(self):
        index = self.selected_index()
        if index is None:
            return
        del self.pages[index]
        self.clear_preview()
        next_index = min(index, len(self.pages) - 1) if self.pages else None
        self.refresh_tree(next_index)

    def move_item(self, direction):
        index = self.selected_index()
        if index is None:
            return
        new_index = index + direction
        if not 0 <= new_index < len(self.pages):
            return
        self.pages[index], self.pages[new_index] = (
            self.pages[new_index], self.pages[index])
        self.refresh_tree(new_index)

    def update_status(self):
        self.status.config(text=f"{len(self.pages)} pages added")

    # ------------------------------------------------------------ auto fit
    @staticmethod
    def apply_fit(pages, quals, grays):
        for entry, quality, gray in zip(pages, quals, grays):
            if (entry.get("quality") != quality
                    or bool(entry.get("gray")) != gray):
                entry["quality"] = quality
                entry["gray"] = gray
                entry.pop("size", None)

    def auto_fit(self):
        if self.busy:
            return
        if not self.pages:
            messagebox.showwarning("Warning", "Please add documents first.")
            return
        pages, comp = list(self.pages), self.compressor

        def done(result, error):
            if error:
                messagebox.showerror("Auto Fit Error", str(error))
                return
            quals, grays, total, reached = result
            self.apply_fit(pages, quals, grays)
            self.refresh_tree(self.selected_index())
            if reached:
                messagebox.showinfo(
                    "Auto Fit",
                    f"Done.\nFinal size: {fmt_size(total)} "
                    f"(under the target).")
            else:
                locked = sum(1 for e in pages if e.get("locked"))
                messagebox.showwarning(
                    "Auto Fit",
                    f"Could not reach the target.\n"
                    f"Best size: {fmt_size(total)}.\n"
                    f"Locked pages: {locked}\n\n"
                    "Unlock some pages or remove some of them.")

        self.run_in_background(lambda: comp.auto_fit(pages), done,
                               "Fitting to target size...")

    # ------------------------------------------------------------ export
    def export_pdf(self):
        if self.busy:
            return
        if not self.pages:
            messagebox.showwarning("Warning", "Please add documents first.")
            return

        pages, comp = list(self.pages), self.compressor
        fit_first = False

        # Size is already known: offer Auto Fit only if it is over target.
        if (self.last_total is not None
                and self.last_total > comp.target_size):
            answer = messagebox.askyesnocancel(
                "Size above target",
                f"The PDF will be {fmt_size(self.last_total)}.\n"
                f"Target: {fmt_size(comp.target_size)}\n\n"
                "Yes = run Auto Fit, then export\n"
                "No = export as it is\n"
                "Cancel = go back")
            if answer is None:
                return
            fit_first = answer

        output_path = filedialog.asksaveasfilename(
            title="Save Final PDF", defaultextension=".pdf",
            filetypes=[("PDF Files", "*.pdf")],
            initialfile="Final_Documents.pdf")
        if not output_path:
            return

        def work():
            fit = None
            to_export = pages
            if fit_first:
                quals, grays, _, _ = comp.auto_fit(pages)
                fit = (quals, grays)
                to_export = [dict(e, quality=q, gray=g)
                             for e, q, g in zip(pages, quals, grays)]
            return fit, comp.compress(to_export, output_path)

        def done(result, error):
            if error:
                messagebox.showerror("Export Error", str(error))
                return
            fit, res = result
            if fit is not None:
                self.apply_fit(pages, *fit)
                self.refresh_tree(self.selected_index())
            status = ("Success! PDF is below the target."
                      if res["success"] else
                      "Target not reached. Unlock some pages or remove some.")
            messagebox.showinfo(
                "PDF Export Result",
                f"{status}\n\nPages: {res['pages']}\n"
                f"Size: {fmt_size(res['size_bytes'])} "
                f"({res['size_kb']:.1f} KB)\n"
                f"Target: {fmt_size(comp.target_size)}\n\n"
                f"Saved to:\n{output_path}")

        self.run_in_background(work, done, "Exporting...")


if __name__ == "__main__":
    root = tk.Tk()
    app = PDFPackApp(root)
    root.mainloop()
