import ctypes
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import traceback
import uuid
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import parse_qs, unquote, urlsplit
import winreg

import requests
from PIL import Image, ImageTk
from mutagen import File as MutagenFile, MutagenError

from downloads import downloadAudio, fetchAssociatedMetadata, prepareAudioDownload
from ffmpeg_installer import (
    FFmpegInstallCancelled,
    FFmpegPathUpdateError,
    findFFmpeg,
    installFFmpeg,
    registerFFmpegPath,
    saveFFmpegPath,
)
from files import getMusicFiles, isMusicFile
from files import renameAudioToTitle
from metadata import (
    cropCoverArt,
    markProcessed,
    readCoverArt,
    readMetadata,
    writeMetadata,
)
from search import (
    MUSICBRAINZ,
    SEARCH_SOURCES,
    SOUNDCLOUD,
    SPOTIFY,
    YOUTUBE_MUSIC,
    searchMetadata,
)
from theme import COLORS, FONT, FONT_FAMILY, apply_theme

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:
    DND_FILES = None
    TkinterDnD = None


def create_root():
    return TkinterDnD.Tk() if TkinterDnD else tk.Tk()


class Application:
    def __init__(self, root, launch_uri=None):
        try:
            appId = "musica.kirisame.1.0"
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(appId)
        except Exception:
            pass

        icon_path = Path(__file__).resolve().parent / "Assets" / "IcoMono" / "64.png"
        musicaIcon = tk.PhotoImage(file=str(icon_path))
        self.root = root
        self.root.title("Musica Kirisame")
        self.root.iconphoto(True, musicaIcon)
        self.root.geometry("900x700")
        self.root.minsize(900, 700)
        self.root.state("zoomed")
        apply_theme(root)

        self.launch_uri = launch_uri
        self._winmm = ctypes.WinDLL("winmm")
        self._winmm.mciSendStringW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        self._winmm.mciSendStringW.restype = ctypes.c_uint
        self._winmm.mciGetErrorStringW.argtypes = [
            ctypes.c_uint,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        ]
        self._winmm.mciGetErrorStringW.restype = ctypes.c_int
        self.songs = []
        self.associated_pending = set()
        self._current_cover_record = None
        self._detail_content_height = None
        self._details_signature = None
        self._cover_preview_size = 300
        self._preview_path = None
        self._preview_duration = 0.0
        self._preview_position = 0.0
        self._preview_playing = False
        self._preview_paused = False
        self._preview_dragging = False
        self._preview_loaded_path = None
        self._preview_temp_path = None
        self._preview_device_open = False
        self.ffmpeg_install_pending = False
        self.ffmpeg_install_lock = threading.Lock()
        self.download_button_locks = set()
        self.progress_dialogs = {}
        self.ffmpeg_tasks = {}
        self.ffmpeg_prompt_open = False
        self.ffmpeg_ready_callbacks = []
        self.jobs = queue.Queue()
        self.download_jobs = queue.Queue()
        self.results = queue.Queue()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.download_coordinator = threading.Thread(
            target=self._download_coordinator,
            daemon=True,
        )
        self.worker.start()
        self.download_coordinator.start()
        self.closed = False

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.after(100, self._poll_results)
        self.root.after(0, self._startup)

    def _build_ui(self):
        container = ttk.Frame(self.root, padding=16)
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1, minsize=330)
        container.rowconfigure(1, weight=1, uniform="panes")
        container.rowconfigure(2, weight=1, uniform="panes")

        header = ttk.Frame(container)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(header, text="Song List", font=(FONT_FAMILY, 16, "bold")).pack(
            side="left", padx=(0, 20)
        )
        ttk.Button(header, text="Add Files", command=self._add_files).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(header, text="Add Folder", command=self._show_folder_options).pack(
            side="left", padx=(0, 8)
        )
        self.download_button = ttk.Button(
            header,
            text="Download",
            command=self._begin_download_flow,
        )
        self.download_button.pack(side="left")
        ttk.Label(
            header,
            text="Drop audio files here to add them",
            style="Muted.TLabel",
        ).pack(side="right")

        list_panel = ttk.Frame(container, style="Panel.TFrame", padding=10)
        list_panel.grid(row=1, column=0, sticky="nsew")
        list_panel.rowconfigure(0, weight=1)
        list_panel.columnconfigure(0, weight=1)

        self.song_list = tk.Listbox(
            list_panel,
            selectmode=tk.EXTENDED,
            activestyle="none",
            background=COLORS["list"],
            foreground=COLORS["foreground"],
            selectbackground=COLORS["selection"],
            selectforeground=COLORS["foreground"],
            exportselection=False,
            height=1,
            highlightthickness=0,
            relief="flat",
            borderwidth=0,
            font=FONT,
        )
        self.song_list.grid(row=0, column=0, sticky="nsew")
        self.song_scrollbar = ttk.Scrollbar(
            list_panel, orient="vertical", command=self.song_list.yview
        )
        self.song_scrollbar.grid(row=0, column=1, sticky="ns")
        self.song_scrollbar.grid_remove()
        self.song_list.configure(yscrollcommand=self._update_song_scrollbar)
        self.song_list.bind("<<ListboxSelect>>", self._selection_changed)
        self.song_list.bind("<Button-3>", self._show_selection_menu)
        self.song_list.bind("<Delete>", self._remove_selected_from_key)
        self.song_list.bind("<BackSpace>", self._remove_selected_from_key)
        if DND_FILES is not None and hasattr(self.root, "drop_target_register"):
            self.song_list.drop_target_register(DND_FILES)
            self.song_list.dnd_bind("<<Drop>>", self._drop_files)

        self.details_panel = ttk.Frame(container, style="Panel.TFrame", padding=14)
        self.details_panel.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        self.details_panel.columnconfigure(0, weight=1)
        self.details_panel.columnconfigure(1, weight=0)
        self.details_panel.rowconfigure(0, weight=1)
        self.detail_canvas = tk.Canvas(
            self.details_panel,
            background=COLORS["panel"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.detail_canvas.grid(row=0, column=0, sticky="nsew")
        self.detail_scrollbar = ttk.Scrollbar(
            self.details_panel,
            orient="vertical",
            command=self.detail_canvas.yview,
        )
        self.detail_scrollbar.grid(row=0, column=1, sticky="ns")
        self.detail_scrollbar.grid_remove()
        self.detail_canvas.configure(yscrollcommand=self.detail_scrollbar.set)
        self.detail_content = ttk.Frame(self.detail_canvas, style="Panel.TFrame")
        self._detail_window = self.detail_canvas.create_window(
            (0, 0), window=self.detail_content, anchor="nw"
        )
        self.detail_content.bind("<Configure>", self._update_details_scrollregion)
        self.detail_canvas.bind("<Configure>", self._resize_details_content)
        self.detail_content.columnconfigure(0, weight=1)
        self.detail_content.columnconfigure(1, weight=0)
        self.detail_content.rowconfigure(2, weight=1)
        self.selection_label = ttk.Label(
            self.detail_content, text="Select a song to see its options.",
            style="Panel.TLabel",
        )
        self.selection_label.grid(row=0, column=0, sticky="w", pady=(0, 10))

        self.search_form = ttk.Frame(self.detail_content, style="Panel.TFrame")
        self.search_form.grid(row=1, column=0, sticky="ew")
        self.search_form.columnconfigure(1, weight=1)

        self.query_label = ttk.Label(
            self.search_form, text="Search Query", style="Panel.TLabel"
        )
        self.query_label.grid(
            row=0, column=0, sticky="w", padx=(0, 10), pady=4
        )
        self.query_var = tk.StringVar()
        self.query_entry = ttk.Entry(self.search_form, textvariable=self.query_var)
        self.query_entry.grid(row=0, column=1, sticky="ew", pady=4)
        self.query_entry.bind("<Return>", self._commit_query)
        self.query_entry.bind("<FocusOut>", self._commit_query)

        ttk.Label(self.search_form, text="Search Suffix", style="Panel.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=4
        )
        self.suffix_var = tk.StringVar()
        self.suffix_entry = ttk.Entry(self.search_form, textvariable=self.suffix_var)
        self.suffix_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self.suffix_entry.bind("<Return>", self._commit_suffix)
        self.suffix_entry.bind("<FocusOut>", self._commit_suffix)

        ttk.Label(self.search_form, text="Search On", style="Panel.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=4
        )
        self.source_var = tk.StringVar()
        self.source_box = ttk.Combobox(
            self.search_form,
            textvariable=self.source_var,
            values=SEARCH_SOURCES,
            state="readonly",
        )
        self.source_box.grid(row=2, column=1, sticky="ew", pady=4)
        self.source_box.bind("<<ComboboxSelected>>", self._commit_source)

        self.metadata_form = ttk.Frame(self.detail_content, style="Panel.TFrame")
        self.metadata_form.columnconfigure(1, weight=1)
        self.metadata_form.rowconfigure(1, weight=1)
        self.candidate_label = ttk.Label(
            self.metadata_form, text="", style="Panel.TLabel"
        )
        self.candidate_label.grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(4, 8)
        )

        self.metadata_vars = {}
        self.metadata_entries = {}
        metadata_fields = ttk.Frame(self.metadata_form, style="Panel.TFrame")
        metadata_fields.columnconfigure(1, weight=1)
        metadata_fields.grid(row=1, column=1, rowspan=3, sticky="ew")
        for row, field in enumerate(("Title", "Artists", "Album"), start=1):
            ttk.Label(
                metadata_fields, text=field, style="Panel.TLabel"
            ).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
            variable = tk.StringVar()
            entry = ttk.Entry(metadata_fields, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            self.metadata_vars[field] = variable
            self.metadata_entries[field] = entry

        self.cover_preview = tk.Canvas(
            self.metadata_form,
            width=300,
            height=1,
            background=COLORS["panel"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.cover_preview.grid(
            row=1, column=0, rowspan=4, sticky="nsew", padx=(0, 18), pady=(4, 4)
        )
        self.cover_preview.bind("<Configure>", self._cover_preview_resized)
        result_controls = ttk.Frame(self.metadata_form, style="Panel.TFrame")
        result_controls.grid(row=4, column=1, sticky="ew", pady=4)
        self.prev_button = ttk.Button(
            result_controls,
            text="Prev",
            command=self._previous_result,
            style="Panel.TButton",
        )
        self.next_button = ttk.Button(
            result_controls,
            text="Next",
            command=self._next_result,
            style="Panel.TButton",
        )
        ttk.Button(
            result_controls,
            text="Crop Artwork...",
            command=self._open_crop_dialog,
            style="Panel.TButton",
        ).pack(side="right")
        self.cover_mode_var = tk.StringVar(value="source")
        ttk.Label(
            self.metadata_form, text="Cover Art", style="Panel.TLabel"
        ).grid(row=5, column=0, sticky="w", padx=(0, 10), pady=(4, 0))
        self.cover_mode_box = ttk.Combobox(
            self.metadata_form,
            textvariable=self.cover_mode_var,
            values=("Use source artwork", "Keep original", "Use local image"),
            state="readonly",
            width=22,
        )
        self.cover_mode_box.grid(row=5, column=1, sticky="w", pady=(4, 0))
        self.cover_mode_box.bind("<<ComboboxSelected>>", self._cover_mode_changed)
        self.rename_on_apply_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self.metadata_form,
            text="Rename file to title",
            variable=self.rename_on_apply_var,
            command=self._rename_on_apply_changed,
        ).grid(row=6, column=1, sticky="w", pady=(6, 0))

        self.original_preview = tk.Canvas(
            self.detail_content,
            width=190,
            height=190,
            background=COLORS["panel"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.original_preview.grid(
            row=0, column=1, rowspan=4, sticky="ne", padx=(14, 0)
        )
        self.original_preview.bind("<Configure>", self._display_selected_original)

        self.message_label = tk.Text(
            self.detail_content,
            height=1,
            wrap="word",
            background=COLORS["panel"],
            foreground=COLORS["muted"],
            selectbackground=COLORS["selection"],
            selectforeground=COLORS["foreground"],
            font=FONT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            exportselection=False,
            state="disabled",
        )
        self.message_label.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.message_label.bind("<Control-a>", self._select_message_text)
        self.message_label.bind("<Control-A>", self._select_message_text)
        self.message_label.bind("<Configure>", self._fit_message_text, add="+")
        footer = ttk.Frame(self.details_panel, style="Panel.TFrame")
        footer.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        self.actions = ttk.Frame(footer, style="Panel.TFrame")
        self.actions.grid(row=0, column=0, sticky="w")
        self._build_preview_player(footer)
        self._bind_details_mousewheel(self.detail_content)
        self._render_list()
        self._refresh_details()

    def _update_song_scrollbar(self, first, last):
        self.song_scrollbar.set(first, last)
        first_fraction = float(first)
        last_fraction = float(last)
        can_scroll = (
            last_fraction > first_fraction
            and (first_fraction > 0 or last_fraction < 1)
        )
        if can_scroll:
            self.song_scrollbar.grid(row=0, column=1, sticky="ns")
        else:
            self.song_scrollbar.grid_remove()

    def _build_preview_player(self, parent):
        self.preview_player = ttk.Frame(parent, style="Panel.TFrame")
        self.preview_player.grid(row=0, column=1, sticky="e")
        self.preview_back_button = ttk.Button(
            self.preview_player,
            text="<<",
            command=lambda: self._seek_preview(self._current_preview_position() - 10),
            style="Compact.Panel.TButton",
            width=3,
        )
        self.preview_back_button.pack(side="left")
        self.preview_toggle_button = ttk.Button(
            self.preview_player,
            text="Play",
            command=self._toggle_preview,
            style="Player.TButton",
            width=6,
        )
        self.preview_toggle_button.pack(side="left", padx=(4, 0))
        self.preview_forward_button = ttk.Button(
            self.preview_player,
            text=">>",
            command=lambda: self._seek_preview(self._current_preview_position() + 10),
            style="Compact.Panel.TButton",
            width=3,
        )
        self.preview_forward_button.pack(side="left", padx=(4, 8))
        self.preview_seek_var = tk.DoubleVar(value=0)
        self.preview_seek = tk.Canvas(
            self.preview_player,
            width=150,
            height=12,
            background=COLORS["panel"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.preview_seek.pack(side="left")
        self.preview_seek.bind("<Configure>", self._draw_preview_seek)
        self.preview_seek.bind("<ButtonPress-1>", self._preview_seek_started)
        self.preview_seek.bind("<B1-Motion>", self._preview_seek_dragged)
        self.preview_seek.bind("<ButtonRelease-1>", self._preview_seek_released)
        self.preview_time_label = ttk.Label(
            self.preview_player,
            text="00:00 / 00:00",
            style="Panel.Muted.TLabel",
            width=13,
            anchor="e",
        )
        self.preview_time_label.pack(side="left", padx=(8, 0))
        self.preview_player.grid_remove()

    def _resize_details_content(self, event):
        self.detail_canvas.itemconfigure(
            self._detail_window, width=max(1, event.width)
        )
        self._update_details_scrollregion()

    def _set_message_text(self, text):
        self.message_label.configure(state="normal")
        self.message_label.delete("1.0", "end")
        if text:
            self.message_label.insert("1.0", text)
        self.message_label.configure(state="disabled")
        self._fit_message_text()

    def _fit_message_text(self, _event=None):
        line_count = self.message_label.count(
            "1.0",
            "end-1c",
            "displaylines",
        )
        height = max(1, line_count[0] if line_count else 1)
        if int(self.message_label.cget("height")) != height:
            self.message_label.configure(height=height)

    def _select_message_text(self, _event=None):
        self.message_label.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _update_details_scrollregion(self, _event=None):
        bounds = self.detail_canvas.bbox("all")
        if not bounds:
            return
        content_height = bounds[3] - bounds[1]
        viewport_height = max(1, self.detail_canvas.winfo_height())
        can_scroll = content_height > viewport_height + 1
        content_changed = content_height != self._detail_content_height
        self._detail_content_height = content_height
        if can_scroll:
            self.detail_canvas.configure(scrollregion=bounds)
            if content_changed:
                self.detail_canvas.yview_moveto(0)
            self.detail_scrollbar.grid(row=0, column=1, sticky="ns")
        else:
            self.detail_canvas.yview_moveto(0)
            self.detail_canvas.configure(
                scrollregion=(
                    0,
                    0,
                    max(bounds[2], self.detail_canvas.winfo_width()),
                    viewport_height,
                )
            )
            self.detail_scrollbar.grid_remove()

    def _bind_details_mousewheel(self, widget):
        widget.bind("<MouseWheel>", self._scroll_details, add="+")
        for child in widget.winfo_children():
            self._bind_details_mousewheel(child)

    def _scroll_details(self, event):
        if self.detail_scrollbar.winfo_ismapped():
            self.detail_canvas.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _selected_records(self):
        return [
            self.songs[index]
            for index in self.song_list.curselection()
            if index < len(self.songs)
        ]

    @staticmethod
    def _canonical_path(path):
        return os.path.normcase(str(Path(path).expanduser().resolve()))

    @classmethod
    def _paths_represent_same_file(cls, first, second):
        try:
            if os.path.samefile(first, second):
                return True
        except (FileNotFoundError, OSError):
            pass
        return cls._canonical_path(first) == cls._canonical_path(second)

    def _render_list(self, selected_paths=None):
        if selected_paths is None:
            selected_paths = {record["path"] for record in self._selected_records()}
        scroll_position = self.song_list.yview()
        self.song_list.delete(0, tk.END)
        status_colors = {
            "ready": COLORS["ready"],
            "searching": COLORS["searching"],
            "downloading": COLORS["downloading"],
            "success": COLORS["success"],
            "failed": COLORS["failure"],
        }
        symbols = {
            "ready": "[Idle]",
            "searching": "[Fetching...]",
            "downloading": {
                "fetching_metadata": "[Fetching Metadata]",
                "downloading": "[Downloading]",
                "patching": "[Patching]",
            },
            "success": "[Success]",
            "failed": "[Failed]",
        }
        for index, record in enumerate(self.songs):
            if record.get("metadata_ready"):
                label = "[Ready]"
            elif record["status"] == "downloading":
                label = symbols["downloading"].get(
                    record.get("download_phase"),
                    "[Fetching Metadata]",
                )
            else:
                label = symbols[record["status"]]
            name = record.get("display_name") or Path(record["path"]).name
            text = f"{label}  {name}"
            self.song_list.insert(tk.END, text)
            self.song_list.itemconfigure(
                index,
                foreground=status_colors[record["status"]],
                background=COLORS["list"],
            )
            if record["path"] in selected_paths:
                self.song_list.selection_set(index)
        if self.songs and scroll_position:
            self.song_list.yview_moveto(scroll_position[0])
        self._refresh_details()

    def _selection_changed(self, _event=None):
        self._refresh_details()

    def _remove_selected_from_key(self, _event=None):
        if self.root.focus_get() is self.song_list and self._selected_records():
            self._remove_selected()
        return "break"

    def _refresh_details(self):
        selected = self._selected_records()
        signature = tuple(
            (
                id(record),
                record["status"],
                record.get("metadata_ready"),
                record.get("manual_edit"),
                record.get("result_index"),
                len(record.get("results", [])),
                tuple(
                    (field, record.get("metadata", {}).get(field, ""))
                    for field in ("Title", "Artists", "Album", "CoverArt")
                ),
                record.get("query", ""),
                record.get("suffix", ""),
                record.get("source", ""),
                record.get("error", ""),
                record.get("saving"),
            )
            for record in selected
        )
        if signature != self._details_signature:
            self.detail_canvas.yview_moveto(0)
            self._details_signature = signature
        self.selection_label.configure(
            text=(
                f"{len(selected)} song(s) selected."
                if selected else "Select a song to see its options."
            )
        )
        for button in self.actions.winfo_children():
            button.destroy()

        eligible = bool(selected) and all(
            record["status"] in ("ready", "failed")
            and not record.get("download_error")
            for record in selected
        )
        if eligible:
            self.search_form.grid()
            self._set_shared_value(
                self.suffix_var, [record["suffix"] for record in selected]
            )
            self._set_shared_value(
                self.source_var, [record["source"] for record in selected]
            )
            if len(selected) == 1:
                self.query_label.grid()
                self.query_entry.grid()
                self._set_shared_value(self.query_var, [selected[0]["query"]])
            else:
                self.query_label.grid_remove()
                self.query_entry.grid_remove()
                self.query_var.set("")
        else:
            self.search_form.grid_remove()

        single = len(selected) == 1
        record = selected[0] if single else None
        single_success = bool(single and record["status"] == "success")
        multiple_success = (
            len(selected) > 1
            and all(record["status"] == "success" for record in selected)
        )
        manual_edit = bool(single and record.get("manual_edit"))
        show_metadata = bool(single_success or manual_edit)
        self._current_cover_record = record if show_metadata else None
        if show_metadata:
            self.metadata_form.grid(
                row=2, column=0, sticky="nsew", pady=(12, 0)
            )
            self.candidate_label.configure(
                text=(
                    "Edit metadata"
                    if manual_edit
                    else (
                        f'Source metadata ({record["source"]})'
                        if record.get("metadata_ready")
                        else f'Result {record["result_index"] + 1} of {len(record["results"])}'
                    )
                )
            )
            for field, variable in self.metadata_vars.items():
                variable.set(record["metadata"].get(field, ""))
            if not manual_edit and len(record["results"]) > 1:
                self.prev_button.pack(side="left")
                self.next_button.pack(side="left", padx=6)
                self.prev_button.configure(
                    state="normal" if record["result_index"] > 0 else "disabled"
                )
                self.next_button.configure(
                    state=(
                        "normal"
                        if record["result_index"] + 1 < len(record["results"])
                        else "disabled"
                    )
                )
            else:
                self.prev_button.pack_forget()
                self.next_button.pack_forget()
            self.cover_mode_var.set(
                self._cover_mode_label(record.get("cover_mode", "source"))
            )
            self.rename_on_apply_var.set(bool(record.get("rename_on_apply", False)))
            self._display_cover(record)
            self._set_message_text(
                "Saving metadata..."
                if record.get("saving")
                else record.get("error", "")
            )
        else:
            self.metadata_form.grid_remove()
            errors = [record["error"] for record in selected if record.get("error")]
            self._set_message_text("; ".join(errors))
        self._display_selected_original()
        self._refresh_preview(selected)

        if selected:
            ttk.Button(
                self.actions,
                text="Remove",
                command=self._remove_selected,
                style="Panel.TButton",
                state=(
                    "disabled"
                    if any(record.get("saving") for record in selected)
                    else "normal"
                ),
            ).pack(side="left")
        if eligible:
            ttk.Button(
                self.actions,
                text="Start",
                command=self._start_selected,
                style="Accent.TButton",
            ).pack(side="left", padx=(8, 0))
        elif selected and all(record["status"] == "searching" for record in selected):
            ttk.Button(
                self.actions,
                text="Cancel",
                command=self._cancel_selected,
                style="Panel.TButton",
            ).pack(side="left", padx=(8, 0))
        if single_success or manual_edit:
            if single_success:
                ttk.Button(
                    self.actions,
                    text="Retry",
                    command=self._retry_selected,
                    style="Panel.TButton",
                    state="disabled" if record.get("saving") else "normal",
                ).pack(side="left", padx=(8, 0))
            ttk.Button(
                self.actions,
                text="Apply",
                command=self._apply_selected,
                style="Accent.TButton",
                state="disabled" if record.get("saving") else "normal",
            ).pack(side="left", padx=(8, 0))
        elif single and (
            record["status"] in ("ready", "failed")
            or (record.get("metadata_ready") and not single_success)
        ) and not record.get("download_error"):
            ttk.Button(
                self.actions,
                text="Edit",
                command=self._edit_selected,
                style="Panel.TButton",
                state="disabled" if record.get("saving") else "normal",
            ).pack(side="left", padx=(8, 0))
        elif single and record.get("download_error"):
            ttk.Button(
                self.actions,
                text="Retry Download",
                command=self._retry_download,
                style="Panel.TButton",
            ).pack(side="left", padx=(8, 0))
        elif selected and all(
            record["status"] == "failed" and record.get("download_error")
            for record in selected
        ):
            ttk.Button(
                self.actions,
                text="Retry Downloads",
                command=self._retry_download,
                style="Panel.TButton",
            ).pack(side="left", padx=(8, 0))
        elif multiple_success:
            ttk.Button(
                self.actions,
                text="Apply",
                command=self._apply_selected,
                style="Accent.TButton",
                state=(
                    "disabled"
                    if any(record.get("saving") for record in selected)
                    else "normal"
                ),
            ).pack(side="left", padx=(8, 0))

    @staticmethod
    def _set_shared_value(variable, values):
        variable.set(values[0] if all(value == values[0] for value in values) else "(Mixed)")

    @staticmethod
    def _cover_mode_label(mode):
        return {
            "source": "Use source artwork",
            "original": "Keep original",
            "local": "Use local image",
        }.get(mode, "Use source artwork")

    def _display_selected_original(self, _event=None):
        selected = self._selected_records()
        width = self.original_preview.winfo_width()
        height = self.original_preview.winfo_height()
        self.original_preview.delete("all")
        image = selected[0].get("original_cover") if len(selected) == 1 else None
        if image is None:
            if len(selected) == 1:
                self.original_preview.create_text(
                    width / 2,
                    height / 2,
                    text="No original artwork",
                    fill=COLORS["muted"],
                )
            self.original_preview.image = None
            return
        size = max(1, min(width, height, 190) - 8)
        preview = image.copy()
        preview.thumbnail((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(preview)
        self.original_preview.create_image(width / 2, height / 2, image=photo)
        self.original_preview.image = photo

    def _refresh_preview(self, selected):
        if (
            len(selected) != 1
            or not Path(selected[0]["path"]).is_file()
            or not isMusicFile(selected[0]["path"])
        ):
            self._reset_preview()
            self.preview_player.grid_remove()
            return

        self.preview_player.grid()
        path = str(Path(selected[0]["path"]).resolve())
        if path == self._preview_path:
            return

        self._reset_preview()
        self._preview_path = path
        try:
            audio = MutagenFile(path)
            duration = float(audio.info.length) if audio is not None else 0.0
        except (MutagenError, OSError, AttributeError, TypeError, ValueError):
            duration = 0.0
        self._preview_duration = max(0.0, duration)
        self._update_preview_display()

    def _reset_preview(self):
        self._close_preview_device()
        if self._preview_temp_path:
            Path(self._preview_temp_path).unlink(missing_ok=True)
        self._preview_path = None
        self._preview_duration = 0.0
        self._preview_position = 0.0
        self._preview_playing = False
        self._preview_paused = False
        self._preview_loaded_path = None
        self._preview_temp_path = None
        self.preview_seek_var.set(0)
        self._update_preview_display()

    def _mci_command(self, command, read_result=False):
        response = ctypes.create_unicode_buffer(256)
        result = self._winmm.mciSendStringW(
            command,
            ctypes.cast(response, ctypes.c_wchar_p) if read_result else None,
            len(response) if read_result else 0,
            None,
        )
        if result:
            error_text = ctypes.create_unicode_buffer(256)
            self._winmm.mciGetErrorStringW(
                result, ctypes.cast(error_text, ctypes.c_wchar_p), len(error_text)
            )
            raise RuntimeError(error_text.value or f"MCI error {result}")
        return response.value if read_result else ""

    def _close_preview_device(self):
        if not self._preview_device_open:
            return
        for action in ("stop", "close"):
            try:
                self._mci_command(f"{action} musicaPreview")
            except RuntimeError:
                pass
        self._preview_device_open = False

    def _convert_preview_audio(self):
        ffmpeg = findFFmpeg()
        if not ffmpeg:
            raise RuntimeError("FFmpeg is required to preview this audio format.")
        handle, temporary_path = tempfile.mkstemp(
            prefix="musica-preview-", suffix=".mp3"
        )
        os.close(handle)
        try:
            subprocess.run(
                [
                    ffmpeg,
                    "-v", "error",
                    "-y",
                    "-i", self._preview_path,
                    "-vn",
                    "-codec:a", "libmp3lame",
                    "-q:a", "4",
                    temporary_path,
                ],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as error:
            Path(temporary_path).unlink(missing_ok=True)
            details = (error.stderr or error.stdout or str(error)).strip()
            raise RuntimeError(f"FFmpeg could not prepare the preview: {details}") from error
        except OSError as error:
            Path(temporary_path).unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg could not prepare the preview: {error}") from error
        if self._preview_temp_path:
            Path(self._preview_temp_path).unlink(missing_ok=True)
        self._preview_temp_path = temporary_path

    def _open_preview_device(self):
        if (
            self._preview_device_open
            and self._preview_loaded_path == self._preview_path
        ):
            return
        if Path(self._preview_path).suffix.lower() != ".mp3":
            self._convert_preview_audio()
        playback_path = self._preview_temp_path or self._preview_path
        try:
            self._mci_command(
                f'open "{playback_path}" type mpegvideo alias musicaPreview'
            )
            self._mci_command("set musicaPreview time format milliseconds")
        except RuntimeError as error:
            if self._preview_temp_path:
                raise
            try:
                self._mci_command("close musicaPreview")
            except RuntimeError:
                pass
            self._convert_preview_audio()
            playback_path = self._preview_temp_path
            try:
                self._mci_command(
                    f'open "{playback_path}" type mpegvideo alias musicaPreview'
                )
                self._mci_command("set musicaPreview time format milliseconds")
            except RuntimeError as converted_error:
                raise RuntimeError(
                    f"The audio player could not open this file: {converted_error}"
                ) from error
        self._preview_device_open = True
        self._preview_loaded_path = self._preview_path

    def _queue_preview_ffmpeg_install(self):
        path = self._preview_path
        self._show_ffmpeg_prompt(
            on_ready=lambda: self._play_preview() if path == self._preview_path else None
        )
        return True

    def _start_preview_at(self, position):
        self._open_preview_device()
        position = max(0.0, min(position, self._preview_duration))
        self._mci_command(
            f"play musicaPreview from {round(position * 1000)}"
        )
        self._preview_position = position
        self._preview_playing = True
        self._preview_paused = False

    def _play_preview(self):
        if not self._preview_path or self._preview_duration <= 0:
            return
        if (
            Path(self._preview_path).suffix.lower() != ".mp3"
            and not findFFmpeg()
        ):
            self._queue_preview_ffmpeg_install()
            return
        try:
            if self._preview_paused and self._preview_device_open:
                try:
                    self._mci_command("resume musicaPreview")
                except RuntimeError:
                    self._start_preview_at(self._preview_position)
                self._preview_paused = False
                self._preview_playing = True
            else:
                position = (
                    0.0
                    if self._preview_position >= self._preview_duration
                    else self._preview_position
                )
                self._start_preview_at(position)
        except RuntimeError as error:
            if not findFFmpeg() and self._queue_preview_ffmpeg_install():
                return
            messagebox.showerror("Preview unavailable", str(error), parent=self.root)
        self._update_preview_display()

    def _toggle_preview(self):
        if self._preview_playing:
            self._pause_preview()
        else:
            self._play_preview()

    def _pause_preview(self):
        if not self._preview_playing:
            return
        self._preview_position = self._current_preview_position()
        try:
            self._mci_command("pause musicaPreview")
        except RuntimeError as error:
            messagebox.showerror("Preview unavailable", str(error), parent=self.root)
            return
        self._preview_playing = False
        self._preview_paused = True
        self._update_preview_display()

    def _current_preview_position(self):
        if self._preview_device_open:
            try:
                position = self._mci_command(
                    "status musicaPreview position", read_result=True
                )
                return max(0.0, min(int(position) / 1000, self._preview_duration))
            except (RuntimeError, ValueError):
                pass
        return self._preview_position

    def _seek_preview(self, position):
        if self._preview_duration <= 0:
            return
        was_playing = self._preview_playing
        self._preview_position = max(0.0, min(float(position), self._preview_duration))
        if self._preview_device_open:
            try:
                self._mci_command("stop musicaPreview")
                self._mci_command(
                    f"seek musicaPreview to {round(self._preview_position * 1000)}"
                )
                if was_playing:
                    self._mci_command(
                        f"play musicaPreview from {round(self._preview_position * 1000)}"
                    )
            except RuntimeError as error:
                messagebox.showerror(
                    "Preview unavailable", str(error), parent=self.root
                )
                return
        self._preview_playing = was_playing
        self._preview_paused = False
        self._update_preview_display()

    def _draw_preview_seek(self, _event=None):
        if not hasattr(self, "preview_seek"):
            return
        self.preview_seek.delete("all")
        width = max(1, self.preview_seek.winfo_width())
        height = max(1, self.preview_seek.winfo_height())
        y = height // 2
        self.preview_seek.create_rectangle(
            0, y - 1, width, y + 2,
            fill=COLORS["border"],
            outline="",
        )
        if self._preview_duration > 0:
            fraction = min(1.0, self.preview_seek_var.get() / self._preview_duration)
            self.preview_seek.create_rectangle(
                0, y - 1, round(width * fraction), y + 2,
                fill=COLORS["accent"],
                outline="",
            )

    def _preview_seek_started(self, event):
        if self._preview_duration <= 0:
            return
        self._preview_dragging = True
        self._update_preview_seek_from_event(event)

    def _preview_seek_dragged(self, event):
        if self._preview_dragging:
            self._update_preview_seek_from_event(event)

    def _update_preview_seek_from_event(self, event):
        width = max(1, self.preview_seek.winfo_width())
        position = max(0.0, min(1.0, event.x / width)) * self._preview_duration
        self.preview_seek_var.set(position)
        self.preview_time_label.configure(
            text=(
                f"{self._format_preview_time(position)} / "
                f"{self._format_preview_time(self._preview_duration)}"
            )
        )
        self._draw_preview_seek()

    def _preview_seek_released(self, event):
        if self._preview_duration <= 0:
            return
        self._update_preview_seek_from_event(event)
        self._preview_dragging = False
        self._seek_preview(self.preview_seek_var.get())

    @staticmethod
    def _format_preview_time(seconds):
        seconds = max(0, int(seconds))
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def _update_preview_display(self):
        if not hasattr(self, "preview_seek"):
            return
        if self._preview_playing:
            try:
                mode = self._mci_command(
                    "status musicaPreview mode", read_result=True
                )
                if mode.lower() == "stopped":
                    self._preview_position = self._preview_duration
                    self._preview_playing = False
                else:
                    self._preview_position = self._current_preview_position()
            except RuntimeError:
                self._preview_playing = False
        if not self._preview_dragging:
            self.preview_seek_var.set(self._preview_position)
        self._draw_preview_seek()
        self.preview_time_label.configure(
            text=(
                f"{self._format_preview_time(self._preview_position)} / "
                f"{self._format_preview_time(self._preview_duration)}"
                if self._preview_duration
                else "Preview unavailable"
            )
        )
        enabled = "normal" if self._preview_duration > 0 else "disabled"
        self.preview_back_button.configure(state=enabled)
        self.preview_forward_button.configure(state=enabled)
        self.preview_toggle_button.configure(
            text="Pause" if self._preview_playing else "Play",
            state=enabled,
        )

    def _edit_selected(self):
        selected = self._selected_records()
        if len(selected) != 1:
            return
        record = selected[0]
        if record["status"] not in ("ready", "failed") or record.get("download_error"):
            return
        try:
            metadata = readMetadata(record["path"])
        except (MutagenError, OSError) as error:
            messagebox.showerror(
                "Could not read metadata",
                str(error),
                parent=self.root,
            )
            return
        record["manual_edit"] = True
        record["metadata"] = metadata
        record["results"] = []
        record["result_index"] = 0
        record["cover_mode"] = "original"
        record["local_cover_path"] = ""
        record["local_cover_image"] = None
        record["error"] = ""
        self._refresh_details()

    def _cover_mode_changed(self, _event=None):
        selected = self._selected_records()
        if len(selected) != 1:
            return
        record = selected[0]
        label = self.cover_mode_var.get()
        mode = {
            "Use source artwork": "source",
            "Keep original": "original",
            "Use local image": "local",
        }.get(label)
        if mode == "local":
            path = filedialog.askopenfilename(
                parent=self.root,
                title="Choose cover artwork",
                filetypes=[
                    ("Image files", "*.jpg *.jpeg *.png *.webp *.bmp"),
                    ("All files", "*.*"),
                ],
            )
            if not path:
                mode = "original"
            else:
                try:
                    image = Image.open(path).convert("RGB")
                except (OSError, ValueError) as error:
                    messagebox.showerror(
                        "Could not open image",
                        str(error),
                        parent=self.root,
                    )
                    mode = "original"
                else:
                    record["local_cover_path"] = path
                    record["local_cover_image"] = image
        record["cover_mode"] = mode or "source"
        self.cover_mode_var.set(self._cover_mode_label(record["cover_mode"]))
        self._display_cover(record)

    def _rename_on_apply_changed(self):
        selected = self._selected_records()
        if len(selected) == 1:
            selected[0]["rename_on_apply"] = bool(self.rename_on_apply_var.get())

    def _update_download_button(self):
        self.download_button.configure(
            state="disabled" if self.download_button_locks else "normal"
        )

    def _lock_download_button(self, token):
        self.download_button_locks.add(token)
        self._update_download_button()

    def _unlock_download_button(self, token):
        self.download_button_locks.discard(token)
        self._update_download_button()

    def _begin_download_flow(self):
        if findFFmpeg():
            self._show_download_dialog()
            return
        self._show_ffmpeg_prompt(on_ready=self._show_download_dialog)

    def _show_ffmpeg_prompt(self, on_ready):
        if findFFmpeg():
            on_ready()
            return
        if self.ffmpeg_install_pending or self.ffmpeg_prompt_open:
            self.ffmpeg_ready_callbacks.append(on_ready)
            return

        self.ffmpeg_prompt_open = True
        self.ffmpeg_ready_callbacks = [on_ready]
        token = f"ffmpeg-{uuid.uuid4().hex}"
        self._lock_download_button(token)
        dialog = tk.Toplevel(self.root)
        dialog.title("FFmpeg Required")
        dialog.configure(bg=COLORS["panel"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="FFmpeg is required for audio downloads.",
            style="Panel.TLabel",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(
            frame,
            text=(
                "Install FFmpeg, or select ffmpeg.exe and choose whether to "
                "save it for Musica only or add it to your PATH."
            ),
            style="Panel.TLabel",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))
        executable_var = tk.StringVar()
        executable_entry = ttk.Entry(frame, textvariable=executable_var, width=48)
        executable_entry.grid(row=2, column=0, columnspan=3, sticky="ew")

        def browse_ffmpeg():
            selected = filedialog.askopenfilename(
                parent=dialog,
                title="Select ffmpeg.exe",
                filetypes=(("FFmpeg executable", "ffmpeg.exe"), ("All files", "*.*")),
            )
            if selected:
                executable_var.set(selected)

        def cancel_prompt():
            self.ffmpeg_prompt_open = False
            self.ffmpeg_ready_callbacks.clear()
            dialog.destroy()
            self._unlock_download_button(token)

        def install_ffmpeg():
            self.ffmpeg_prompt_open = False
            dialog.destroy()
            self._start_ffmpeg_task(token, install=True)

        def configure_path(add_to_environment):
            executable_path = executable_var.get().strip()
            if not executable_path:
                messagebox.showerror(
                    "FFmpeg path required",
                    "Browse to an existing ffmpeg.exe file.",
                    parent=dialog,
                )
                return
            self.ffmpeg_prompt_open = False
            dialog.destroy()
            self._start_ffmpeg_task(
                token,
                executable_path=executable_path,
                save_only=not add_to_environment,
            )

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.grid(row=3, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="Cancel", command=cancel_prompt).pack(side="right")
        ttk.Button(buttons, text="Browse...", command=browse_ffmpeg).pack(
            side="right", padx=(0, 8)
        )
        ttk.Button(
            buttons,
            text="Add to PATH",
            command=lambda: configure_path(True),
            style="Panel.TButton",
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            buttons,
            text="Use without PATH",
            command=lambda: configure_path(False),
            style="Panel.TButton",
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            buttons,
            text="Download and Install",
            command=install_ffmpeg,
            style="Accent.TButton",
        ).pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", cancel_prompt)

    def _create_progress_dialog(self, token, title, message):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.configure(bg=COLORS["panel"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=18)
        frame.pack(fill="both", expand=True)
        label = ttk.Label(frame, text=message, style="Panel.TLabel", width=48)
        label.pack(fill="x", pady=(0, 10))
        progress = ttk.Progressbar(frame, mode="indeterminate", length=320)
        progress.pack(fill="x")
        progress.start(12)
        cancel_button = ttk.Button(
            frame,
            text="Cancel",
            command=lambda: self._cancel_background_task(token),
        )
        cancel_button.pack(anchor="e", pady=(12, 0))
        dialog.protocol(
            "WM_DELETE_WINDOW",
            lambda: self._cancel_background_task(token),
        )
        self.progress_dialogs[token] = {
            "window": dialog,
            "label": label,
            "progress": progress,
            "cancel_button": cancel_button,
        }

    def _cancel_background_task(self, token):
        task = self.ffmpeg_tasks.get(token)
        if task is None:
            return
        task["cancel_event"].set()
        state = self.progress_dialogs.get(token)
        if state:
            state["label"].configure(text="Cancelling...")
            state["cancel_button"].configure(state="disabled")

    def _update_progress_dialog(self, token, phase, fraction=None):
        state = self.progress_dialogs.get(token)
        if not state:
            return
        task = self.ffmpeg_tasks.get(token)
        if task and task["cancel_event"].is_set():
            state["label"].configure(text="Cancelling...")
            return
        waiting_for_admin = phase == "Waiting for administrator permission"
        if waiting_for_admin:
            phase = "Waiting for administrator permission (cancel in UAC prompt)"
        state["label"].configure(text=phase)
        progress = state["progress"]
        if fraction is None:
            if str(progress.cget("mode")) != "indeterminate":
                progress.stop()
                progress.configure(mode="indeterminate")
                progress.start(12)
        else:
            progress.stop()
            progress.configure(
                mode="determinate",
                maximum=100,
                value=max(0, min(100, fraction * 100)),
            )
        if waiting_for_admin:
            state["cancel_button"].configure(state="disabled")
            state["window"].protocol("WM_DELETE_WINDOW", lambda: None)

    def _finish_progress_dialog(self, token):
        state = self.progress_dialogs.pop(token, None)
        if state:
            state["progress"].stop()
            if state["window"].winfo_exists():
                state["window"].destroy()
        self._unlock_download_button(token)

    def _start_ffmpeg_task(
        self,
        token,
        install=False,
        executable_path=None,
        save_only=False,
    ):
        self.ffmpeg_prompt_open = False
        self.ffmpeg_install_pending = True
        cancel_event = threading.Event()
        self.ffmpeg_tasks[token] = {
            "cancel_event": cancel_event,
            "on_ready": self.ffmpeg_ready_callbacks,
        }
        self.ffmpeg_ready_callbacks = []
        self._create_progress_dialog(
            token,
            "FFmpeg Setup",
            "Preparing FFmpeg installation...",
        )

        def report(phase, fraction=None):
            self.results.put({
                "kind": "ffmpeg_progress",
                "task_token": token,
                "phase": phase,
                "fraction": fraction,
            })

        def run():
            try:
                with self.ffmpeg_install_lock:
                    if install:
                        executable = installFFmpeg(report, cancel_event)
                    elif save_only:
                        if executable_path is None:
                            raise ValueError("Select the installed ffmpeg.exe path.")
                        executable = saveFFmpegPath(executable_path)
                    else:
                        if executable_path is None:
                            raise ValueError("Select the installed ffmpeg.exe path.")
                        executable = registerFFmpegPath(
                            executable_path,
                            report,
                            cancel_event,
                        )
                result = {
                    "executable": executable,
                    "error": None,
                    "cancelled": False,
                    "path_saved": True,
                    "restart_required": install or not save_only,
                }
            except FFmpegInstallCancelled:
                result = {
                    "executable": None,
                    "error": None,
                    "cancelled": True,
                    "path_saved": False,
                    "restart_required": False,
                }
            except FFmpegPathUpdateError as error:
                result = {
                    "executable": None,
                    "error": str(error),
                    "cancelled": False,
                    "path_saved": True,
                    "restart_required": install,
                }
            except Exception as error:
                result = {
                    "executable": None,
                    "error": str(error),
                    "cancelled": False,
                    "path_saved": False,
                    "restart_required": False,
                }
            self.results.put({
                "kind": "ffmpeg_setup",
                "task_token": token,
                **result,
            })

        threading.Thread(target=run, daemon=True).start()

    def _finish_ffmpeg_task(self, result):
        token = result["task_token"]
        task = self.ffmpeg_tasks.pop(token, None)
        self.ffmpeg_install_pending = False
        self._finish_progress_dialog(token)
        if result["error"]:
            if result.get("path_saved"):
                messagebox.showwarning(
                    "FFmpeg PATH update failed",
                    result["error"],
                    parent=self.root,
                )
            else:
                self.ffmpeg_ready_callbacks.clear()
                messagebox.showerror(
                    "FFmpeg setup failed",
                    result["error"],
                    parent=self.root,
                )
                return
        if not result["cancelled"]:
            callbacks = (task or {}).get("on_ready", []) + self.ffmpeg_ready_callbacks
            self.ffmpeg_ready_callbacks = []
            if result.get("restart_required") and messagebox.askyesno(
                "Restart Musica",
                "FFmpeg is set up. Restart Musica to refresh its environment? "
                "The current song list will not be retained.",
                parent=self.root,
            ):
                self._restart_application()
                return
            for callback in callbacks:
                callback()
        else:
            self.ffmpeg_ready_callbacks.clear()

    def _show_download_dialog(self, source=None, link=""):
        try:
            current_destination = self._get_download_destination()
        except OSError as error:
            messagebox.showerror(
                "Could not read download destination",
                str(error),
                parent=self.root,
            )
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Download Audio")
        dialog.configure(bg=COLORS["panel"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, style="Panel.TFrame", padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Download from", style="Panel.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        source_var = tk.StringVar(value=source or YOUTUBE_MUSIC)
        source_box = ttk.Combobox(
            frame,
            textvariable=source_var,
            values=(YOUTUBE_MUSIC, SPOTIFY, SOUNDCLOUD),
            state="readonly",
            width=22,
        )
        source_box.grid(row=0, column=1, sticky="ew", pady=5)

        ttk.Label(frame, text="Link", style="Panel.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=5
        )
        link_var = tk.StringVar(value=link)
        ttk.Entry(frame, textvariable=link_var, width=52).grid(
            row=1, column=1, sticky="ew", pady=5
        )

        ttk.Label(frame, text="Destination", style="Panel.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        destination_var = tk.StringVar(value=current_destination)
        ttk.Entry(frame, textvariable=destination_var, width=42).grid(
            row=2, column=1, sticky="ew", pady=5
        )

        def choose_destination():
            folder = filedialog.askdirectory(
                parent=dialog,
                title="Choose download destination",
                initialdir=destination_var.get() or str(Path.home()),
            )
            if folder:
                destination_var.set(folder)
                try:
                    self._save_download_destination(folder)
                except OSError as error:
                    messagebox.showerror(
                        "Could not save download destination",
                        str(error),
                        parent=dialog,
                    )

        ttk.Button(frame, text="Browse...", command=choose_destination).grid(
            row=2, column=2, padx=(8, 0), pady=5
        )

        def begin_download():
            selected_source = source_var.get()
            selected_link = link_var.get().strip()
            destination = destination_var.get().strip() or str(Path.home() / "Music")
            try:
                normalized_link = self._normalize_download_link(
                    selected_source, selected_link
                )
            except ValueError as error:
                messagebox.showerror("Invalid link", str(error), parent=dialog)
                return
            try:
                self._save_download_destination(destination)
            except OSError as error:
                messagebox.showerror(
                    "Could not save download destination",
                    str(error),
                    parent=dialog,
                )
                return
            self._queue_download(
                selected_source,
                normalized_link,
                destination,
                ffmpeg_preflighted=True,
            )
            dialog.destroy()

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.grid(row=3, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(
            buttons, text="Download", command=begin_download, style="Accent.TButton"
        ).pack(side="right", padx=(0, 8))

    @staticmethod
    def _normalize_download_link(source, link):
        if not link:
            raise ValueError("Enter a link or ID to download.")
        if source == YOUTUBE_MUSIC:
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", link):
                return f"https://music.youtube.com/watch?v={link}"
            parsed = urlsplit(link)
            host = (parsed.hostname or "").lower()
            if host not in ("music.youtube.com", "youtube.com", "www.youtube.com", "youtu.be"):
                raise ValueError("Enter a YouTube Music link or an 11-character video ID.")
            if host == "youtu.be":
                video_id = parsed.path.strip("/")
            else:
                video_id = dict(
                    part.split("=", 1) for part in parsed.query.split("&") if "=" in part
                ).get("v", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                raise ValueError("The YouTube link does not contain a valid video ID.")
            return f"https://music.youtube.com/watch?v={video_id}"
        if source == SPOTIFY:
            if re.fullmatch(r"[A-Za-z0-9]{22}", link):
                return f"https://open.spotify.com/track/{link}"
            parsed = urlsplit(link)
            if (parsed.hostname or "").lower() not in ("open.spotify.com", "spotify.com", "www.spotify.com"):
                raise ValueError("Enter a Spotify track link or a 22-character track ID.")
            match = re.fullmatch(r"/track/([A-Za-z0-9]{22})/?", parsed.path)
            if not match:
                raise ValueError("The Spotify link must point to a single track.")
            return f"https://open.spotify.com/track/{match.group(1)}"
        if source == SOUNDCLOUD:
            if "://" not in link:
                link = f"https://{link}"
            parsed = urlsplit(link)
            host = (parsed.hostname or "").lower()
            if host not in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com", "on.soundcloud.com"):
                raise ValueError("Enter a SoundCloud track link.")
            if not parsed.path.strip("/") and host != "on.soundcloud.com":
                raise ValueError("The SoundCloud link must point to a track.")
            return f"{parsed.scheme.lower()}://{parsed.netloc}{parsed.path}"
        raise ValueError("Choose YouTube Music, Spotify, or SoundCloud.")

    @staticmethod
    def _download_identity(source, link):
        if not source or not link:
            return None
        if source == YOUTUBE_MUSIC and link.startswith("ytmusic-search:"):
            query = " ".join(link.partition(":")[2].split()).casefold()
            return source, ("search", query)

        normalized_link = Application._normalize_download_link(source, link)
        if source == SPOTIFY:
            return source, urlsplit(normalized_link).path.rsplit("/", 1)[-1]
        if source == YOUTUBE_MUSIC:
            return source, parse_qs(urlsplit(normalized_link).query).get("v", [""])[0]
        parsed = urlsplit(normalized_link)
        return source, (
            (parsed.hostname or "").casefold(),
            parsed.path.rstrip("/").casefold(),
        )

    def _has_download_request(self, source, link):
        identity = self._download_identity(source, link)
        for record in self.songs:
            for record_source, record_link in (
                (record.get("download_source"), record.get("download_link")),
                (
                    record.get("download_source"),
                    record.get("download_request_link"),
                ),
                (record.get("associated_source"), record.get("associated_link")),
            ):
                if (
                    record_source
                    and record_link
                    and self._download_identity(record_source, record_link) == identity
                ):
                    return True
        return False

    @staticmethod
    def _get_download_destination():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
                destination, _ = winreg.QueryValueEx(key, "DownloadDestination")
                if destination:
                    return destination
        except FileNotFoundError:
            pass
        return str(Path.home() / "Music")

    @staticmethod
    def _save_download_destination(destination):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
            winreg.SetValueEx(
                key,
                "DownloadDestination",
                0,
                winreg.REG_SZ,
                str(Path(destination).expanduser()),
            )

    def _queue_download(
        self,
        source,
        link,
        destination,
        ffmpeg_preflighted=False,
        render=True,
    ):
        if self._has_download_request(source, link):
            return None
        if not findFFmpeg():
            if ffmpeg_preflighted:
                messagebox.showerror(
                    "FFmpeg unavailable",
                    "FFmpeg is no longer available on PATH. Click Download to "
                    "set it up before entering a link.",
                    parent=self.root,
                )
                return
            self._show_ffmpeg_prompt(
                on_ready=lambda: self._queue_download(
                    source,
                    link,
                    destination,
                    ffmpeg_preflighted=True,
                )
            )
            return
        temporary_path = f"download:{uuid.uuid4().hex}"
        task_token = f"download-{uuid.uuid4().hex}"
        record = {
            "path": temporary_path,
            "display_name": link,
            "status": "downloading",
            "query": "",
            "suffix": "",
            "source": source,
            "results": [],
            "result_index": 0,
            "metadata": {},
            "metadata_ready": False,
            "manual_edit": False,
            "crop": {"centerX": 0.5, "centerY": 0.5, "cropSize": 1.0},
            "cover_image": None,
            "original_cover": None,
            "local_cover_image": None,
            "cover_cache": {},
            "cover_token": 0,
            "cover_mode": "source",
            "error": "",
            "saving": False,
            "cancel": threading.Event(),
            "download_error": False,
            "download_source": source,
            "download_link": link,
            "download_request_link": link,
            "download_destination": destination,
            "download_task_token": task_token,
            "download_phase": "fetching_metadata",
        }
        self.songs.append(record)
        if render:
            self._render_list(selected_paths={temporary_path})
        self.download_jobs.put({
            "path": temporary_path,
            "token": id(record),
            "task_token": task_token,
            "cancel_event": record["cancel"],
            "source": source,
            "link": link,
            "destination": destination,
        })
        return temporary_path

    def _queue_bulk_download(
        self,
        source,
        links,
        destination,
        ffmpeg_preflighted=False,
    ):
        if not links:
            return
        if not findFFmpeg():
            if ffmpeg_preflighted:
                messagebox.showerror(
                    "FFmpeg unavailable",
                    "FFmpeg is no longer available on PATH. Click Download to "
                    "set it up before entering a link.",
                    parent=self.root,
                )
                return
            self._show_ffmpeg_prompt(
                on_ready=lambda: self._queue_bulk_download(
                    source,
                    links,
                    destination,
                    ffmpeg_preflighted=True,
                )
            )
            return
        paths = set()
        for link in links:
            path = self._queue_download(
                source,
                link,
                destination,
                ffmpeg_preflighted=True,
                render=False,
            )
            if path:
                paths.add(path)
        self._render_list(selected_paths=paths)

    def _retry_download(self):
        selected = self._selected_records()
        if not selected or any(
            record["status"] != "failed" or not record.get("download_error")
            for record in selected
        ):
            return
        if not findFFmpeg():
            self._show_ffmpeg_prompt(
                on_ready=lambda: self._queue_retry_downloads(selected)
            )
            return
        self._queue_retry_downloads(selected)

    def _queue_retry_downloads(self, records):
        for record in records:
            self._queue_retry_download(record, render=False)
        self._render_list()

    def _queue_retry_download(self, record, render=True):
        task_token = f"download-{uuid.uuid4().hex}"
        record["status"] = "downloading"
        record["download_phase"] = "fetching_metadata"
        record["download_error"] = False
        record["error"] = ""
        record["download_task_token"] = task_token
        record["cancel"] = threading.Event()
        self.download_jobs.put({
            "path": record["path"],
            "token": id(record),
            "task_token": task_token,
            "cancel_event": record["cancel"],
            "source": record["download_source"],
            "link": record["download_link"],
            "destination": record["download_destination"],
        })
        if render:
            self._render_list()

    def _startup(self):
        registered = self._protocol_is_registered()
        if not self._protocol_prompt_suppressed() and not registered:
            self._show_protocol_prompt()
        else:
            if registered:
                try:
                    self._register_protocol()
                except OSError as error:
                    messagebox.showwarning(
                        "Musica URI handler",
                        f"Could not update the link handler to hide its console: {error}",
                        parent=self.root,
                    )
            self._handle_launch_uri()

    @staticmethod
    def _protocol_is_registered():
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Classes\Musica\shell\open\command",
            ) as key:
                return bool(winreg.QueryValueEx(key, "")[0])
        except OSError:
            return False

    @staticmethod
    def _protocol_prompt_suppressed():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
                return winreg.QueryValueEx(key, "SuppressProtocolPrompt")[0] == 1
        except OSError:
            return False

    @staticmethod
    def _save_protocol_prompt_preference(suppress):
        if suppress:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
                winreg.SetValueEx(key, "SuppressProtocolPrompt", 0, winreg.REG_DWORD, 1)

    @staticmethod
    def _register_protocol():
        if getattr(sys, "frozen", False):
            command = f'"{sys.executable}" "%1"'
        else:
            interpreter = Path(sys.executable)
            pythonw = interpreter.with_name("pythonw.exe")
            if pythonw.is_file():
                interpreter = pythonw
            script = str(Path(__file__).resolve().with_name("main.py"))
            command = f'"{interpreter}" "{script}" "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\Musica") as key:
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Classes\Musica\shell\open\command",
        ) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)

    def _show_protocol_prompt(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Register Musica links")
        dialog.configure(bg=COLORS["background"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text='Allow Musica to handle "Musica://" links from other apps?',
            wraplength=380,
        ).pack(anchor="w", pady=(0, 12))
        suppress = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frame,
            text="Don't show again",
            variable=suppress,
        ).pack(anchor="w", pady=(0, 12))

        def finish(register):
            try:
                if register:
                    self._register_protocol()
                self._save_protocol_prompt_preference(suppress.get())
            except OSError as error:
                messagebox.showerror(
                    "Protocol registration failed",
                    str(error),
                    parent=dialog,
                )
            dialog.destroy()
            self._handle_launch_uri()

        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x")
        ttk.Button(
            buttons, text="Not now", command=lambda: finish(False)
        ).pack(side="right")
        ttk.Button(
            buttons,
            text="Allow",
            command=lambda: finish(True),
            style="Accent.TButton",
        ).pack(side="right", padx=(0, 8))

    def _handle_launch_uri(self):
        if not self.launch_uri:
            return
        try:
            parsed = urlsplit(self.launch_uri)
            if parsed.scheme.lower() != "musica":
                return
            parts = [parsed.netloc] + [part for part in parsed.path.split("/") if part]
            if len(parts) == 1 and parts[0].lower() == "addsong":
                self._handle_add_song_uri(parse_qs(parsed.query, keep_blank_values=True))
                return
            if len(parts) == 1 and parts[0].lower() == "addassociated":
                self._handle_add_associated_uri(
                    parse_qs(parsed.query, keep_blank_values=True)
                )
                return
            if (
                len(parts) == 3
                and parts[0].casefold() == "search"
                and parts[1].casefold() in ("youtube", "yt", "ytmusic")
            ):
                query = unquote(parts[2]).strip()
                if not query:
                    raise ValueError("Enter a song title to search on YouTube Music.")
                self._queue_download(
                    YOUTUBE_MUSIC,
                    f"ytmusic-search:{query}",
                    self._get_download_destination(),
                )
                return
            if len(parts) == 2 and parts[0].lower() == "bulkdl":
                provider = parts[1].lower()
                if provider == "youtube":
                    source = YOUTUBE_MUSIC
                elif provider == "spotify":
                    source = SPOTIFY
                elif provider in ("soundcloud", "sc"):
                    source = SOUNDCLOUD
                else:
                    raise ValueError(
                        "The bulk link must specify Youtube, Spotify, or SoundCloud."
                    )
                query = parse_qs(parsed.query, keep_blank_values=True)
                raw_ids = [
                    value
                    for key, values in query.items()
                    if key.lower() == "ids"
                    for value in values
                ]
                ids = [
                    item.strip()
                    for value in raw_ids
                    for item in value.split(",")
                    if item.strip()
                ]
                if not ids:
                    raise ValueError("The bulk link must include one or more Ids values.")
                links = [
                    self._normalize_download_link(source, item)
                    for item in ids
                ]
                self._queue_bulk_download(
                    source,
                    links,
                    self._get_download_destination(),
                )
                return
            if len(parts) < 3 or parts[0].casefold() != "download":
                raise ValueError("Unsupported Musica link.")
            provider = parts[1].casefold()
            if provider in ("youtube", "yt", "youtubemusic"):
                source = YOUTUBE_MUSIC
                if len(parts) != 3:
                    raise ValueError("The YouTube download link must contain one video ID.")
                link = self._normalize_download_link(source, unquote(parts[2]))
            elif provider == "spotify":
                source = SPOTIFY
                if len(parts) != 3:
                    raise ValueError("The Spotify download link must contain one track ID.")
                link = self._normalize_download_link(source, unquote(parts[2]))
            elif provider in ("soundcloud", "sc"):
                source = SOUNDCLOUD
                if len(parts) == 3:
                    link = self._normalize_download_link(source, unquote(parts[2]))
                elif len(parts) == 4:
                    artist = unquote(parts[2]).strip("/")
                    track = unquote(parts[3]).strip("/")
                    if not artist or not track:
                        raise ValueError(
                            "The SoundCloud link must include artist-name and track-name."
                        )
                    link = self._normalize_download_link(
                        source,
                        f"https://soundcloud.com/{artist}/{track}",
                    )
                else:
                    raise ValueError(
                        "Use a direct SoundCloud link or artist-name/track-name."
                    )
            else:
                raise ValueError(
                    "The Musica link must specify Youtube, Spotify, or SoundCloud."
                )
            self._queue_download(source, link, self._get_download_destination())
        except ValueError as error:
            messagebox.showerror("Invalid Musica link", str(error), parent=self.root)
        except OSError as error:
            messagebox.showerror(
                "Could not handle Musica link",
                str(error),
                parent=self.root,
            )

    @staticmethod
    def _uri_parameter(parameters, name):
        return next(
            (
                values[-1]
                for key, values in parameters.items()
                if key.lower() == name.lower() and values
            ),
            "",
        ).strip()

    @staticmethod
    def _source_from_platform(platform):
        normalized = re.sub(r"[\s_-]+", "", platform).casefold()
        if normalized in ("youtube", "youtubemusic"):
            return YOUTUBE_MUSIC
        if normalized == "spotify":
            return SPOTIFY
        if normalized == "soundcloud":
            return SOUNDCLOUD
        raise ValueError("Platform must be YouTube Music, Spotify, or SoundCloud.")

    @staticmethod
    def _source_from_search_on(value):
        if not value:
            return YOUTUBE_MUSIC
        normalized = re.sub(r"[\s_-]+", "", value).casefold()
        if normalized in ("youtube", "youtubemusic"):
            return YOUTUBE_MUSIC
        if normalized == "spotify":
            return SPOTIFY
        if normalized == "soundcloud":
            return SOUNDCLOUD
        if normalized == "musicbrainz":
            return MUSICBRAINZ
        raise ValueError(
            "SearchOn must be YouTube Music, Spotify, SoundCloud, or MusicBrainz."
        )

    def _handle_add_song_uri(self, parameters):
        file_path = self._uri_parameter(parameters, "FilePath")
        if not file_path:
            raise ValueError("AddSong requires a FilePath parameter.")
        path = Path(file_path).expanduser()
        if not path.is_file() or not isMusicFile(str(path)):
            raise ValueError("FilePath must refer to an existing supported audio file.")
        source = self._source_from_search_on(
            self._uri_parameter(parameters, "SearchOn")
        )
        resolved = str(path.resolve())
        self._add_paths([resolved])
        resolved_key = resolved.casefold()
        record = next(
            (song for song in self.songs if song["path"].casefold() == resolved_key),
            None,
        )
        if record is None:
            return
        record["query"] = self._uri_parameter(parameters, "Title") or path.stem
        record["source"] = source
        self._render_list(selected_paths={resolved})

    def _handle_add_associated_uri(self, parameters):
        file_path = self._uri_parameter(parameters, "FilePath")
        platform = self._uri_parameter(parameters, "Platform")
        identifier = self._uri_parameter(parameters, "Id")
        if not file_path or not platform or not identifier:
            raise ValueError(
                "AddAssociated requires FilePath, Platform, and Id parameters."
            )
        path = Path(file_path).expanduser()
        if not path.is_file() or not isMusicFile(str(path)):
            raise ValueError("FilePath must refer to an existing supported audio file.")
        source = self._source_from_platform(platform)
        link = self._normalize_download_link(source, identifier)
        resolved = str(path.resolve())
        path_key = self._canonical_path(resolved)
        if any(
            self._paths_represent_same_file(resolved, song["path"])
            for song in self.songs
        ):
            return
        if any(
            pending_path == path_key
            for pending_path in self.associated_pending
        ):
            return
        self.associated_pending.add(path_key)
        self.jobs.put({
            "kind": "associated",
            "path": resolved,
            "token": uuid.uuid4().hex,
            "source": source,
            "link": link,
        })

    def receive_launch_uri(self, uri):
        self.root.deiconify()
        self.root.lift()
        if uri:
            self.launch_uri = uri
            self._handle_launch_uri()

    def _add_files(self):
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Add music files",
            filetypes=[
                ("Supported music", "*.mp3 *.flac *.m4a *.mp4"),
                ("All files", "*.*"),
            ],
        )
        self._add_paths(paths)

    def _show_folder_options(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Add Music Folder")
        dialog.configure(bg=COLORS["background"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame, text="Choose what to include", font=(FONT_FAMILY, 12, "bold")
        ).pack(
            anchor="w", pady=(0, 10)
        )
        include_subfolders = tk.BooleanVar(value=False)
        processed_filter = tk.StringVar(value="any")
        ttk.Checkbutton(
            frame, text="Include Subfolder Files", variable=include_subfolders
        ).pack(anchor="w", pady=3)
        ttk.Label(frame, text="Processed files", style="Muted.TLabel").pack(
            anchor="w", pady=(8, 2)
        )
        for label, value in (
            ("Skip files marked by any version", "any"),
            ("Skip only files marked by this version", "current"),
            ("Include all files", "none"),
        ):
            ttk.Radiobutton(
                frame,
                text=label,
                variable=processed_filter,
                value=value,
            ).pack(anchor="w", pady=2)

        def choose_folder():
            folder = filedialog.askdirectory(
                parent=dialog, title="Select music folder"
            )
            if folder:
                paths = getMusicFiles(
                    folder,
                    recursive=include_subfolders.get(),
                    processedFilter=processed_filter.get(),
                )
                self._add_paths(paths)
                dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Choose Folder", command=choose_folder).pack(
            side="right", padx=(0, 8)
        )

    def _drop_files(self, event):
        self._add_paths(self.root.tk.splitlist(event.data))

    def _add_paths(self, paths):
        existing = {
            str(self._canonical_path(record["path"]))
            for record in self.songs
        }
        added = False
        for path in paths:
            candidate = Path(path)
            if not isMusicFile(str(candidate)):
                continue
            resolved = str(candidate.resolve())
            canonical = self._canonical_path(resolved)
            if canonical in existing or any(
                self._paths_represent_same_file(resolved, record["path"])
                for record in self.songs
            ):
                continue
            existing.add(canonical)
            self.songs.append({
                "path": resolved,
                "display_name": candidate.name,
                "status": "ready",
                "query": candidate.stem,
                "suffix": "",
                "source": YOUTUBE_MUSIC,
                "results": [],
                "result_index": 0,
                "metadata": {},
                "metadata_ready": False,
                "manual_edit": False,
                "crop": {"centerX": 0.5, "centerY": 0.5, "cropSize": 1.0},
                "cover_image": None,
                "original_cover": readCoverArt(resolved),
                "local_cover_image": None,
                "cover_cache": {},
                "cover_token": 0,
                "cover_mode": "source",
                "error": "",
                "saving": False,
                "cancel": None,
                "download_error": False,
            })
            added = True
        if added:
            self._render_list(selected_paths=set())

    def _commit_query(self, _event=None):
        selected = self._selected_records()
        if len(selected) == 1 and selected[0]["status"] in ("ready", "failed"):
            selected[0]["query"] = self.query_var.get()
            selected[0]["error"] = ""
        return "break"

    def _commit_suffix(self, _event=None):
        selected = self._selected_records()
        if selected and all(record["status"] in ("ready", "failed") for record in selected):
            for record in selected:
                record["suffix"] = self.suffix_var.get()
                record["error"] = ""
        return "break"

    def _commit_source(self, _event=None):
        selected = self._selected_records()
        source = self.source_var.get()
        if source in SEARCH_SOURCES:
            for record in selected:
                if record["status"] in ("ready", "failed"):
                    record["source"] = source
                    record["error"] = ""
        self._refresh_details()

    def _start_selected(self):
        selected = self._selected_records()
        if not selected or any(
            record["status"] not in ("ready", "failed") for record in selected
        ):
            return
        self._commit_query()
        self._commit_suffix()
        for record in selected:
            query = " ".join(
                part.strip() for part in (record["query"], record["suffix"]) if part.strip()
            )
            if not query:
                record["status"] = "failed"
                record["error"] = "Enter a search query before starting."
                continue
            record["status"] = "searching"
            record["error"] = ""
            record["manual_edit"] = False
            record["metadata_ready"] = False
            record["results"] = []
            record["result_index"] = 0
            record["cancel"] = threading.Event()
            self.jobs.put({
                "kind": "search",
                "path": record["path"],
                "token": id(record["cancel"]),
                "query": query,
                "source": record["source"],
                "cancel": record["cancel"],
            })
        self._render_list()

    def _cancel_selected(self):
        for record in self._selected_records():
            if record["status"] == "searching":
                if record["cancel"]:
                    record["cancel"].set()
                record["status"] = "failed"
                record["error"] = "Search cancelled."
                record["cancel"] = None
        self._render_list()

    def _remove_selected(self):
        selected = self._selected_records()
        if not selected:
            return
        if not messagebox.askyesno(
            "Remove songs",
            f"Remove {len(selected)} selected song(s) from the list?",
            parent=self.root,
        ):
            return
        paths_to_remove = {record["path"] for record in selected}
        for record in self.songs:
            if record["path"] in paths_to_remove and record["cancel"]:
                record["cancel"].set()
        neighbor_paths = self._remove_song_records(selected)
        self._render_list(selected_paths=neighbor_paths)

    def _remove_song_records(self, records):
        record_ids = {id(record) for record in records}
        indices = [
            index
            for index, record in enumerate(self.songs)
            if id(record) in record_ids
        ]
        if not indices:
            return set()
        neighbor_index = min(indices)
        self.songs = [
            record for record in self.songs if id(record) not in record_ids
        ]
        if not self.songs:
            return set()
        return {self.songs[min(neighbor_index, len(self.songs) - 1)]["path"]}

    def _retry_selected(self):
        for record in self._selected_records():
            if record["status"] == "success":
                file_title = Path(record["path"]).stem
                record["query"] = file_title
                if not record["metadata"].get("Title") or record["metadata"].get("Title") == "Unknown":
                    record["metadata"]["Title"] = file_title
                record["status"] = "failed"
                record["error"] = ""
                record["results"] = []
                record["cover_image"] = None
                record["cover_cache"] = {}
                record["metadata_ready"] = False
                record["manual_edit"] = False
        self._render_list()

    def _set_result(self, record, index):
        record["result_index"] = index
        result = record["results"][index]
        record["metadata"] = {
            field: result.get(field, "") or ""
            for field in ("Title", "Artists", "Album", "CoverArt")
        }
        record["cover_image"] = record["cover_cache"].get(index)
        record["cover_error"] = ""
        record["cover_loading"] = False
        record["cover_token"] += 1
        record["cover_mode"] = "source"
        record["local_cover_image"] = None
        self._render_list()

    def _previous_result(self):
        selected = self._selected_records()
        if selected and selected[0]["result_index"] > 0:
            self._set_result(selected[0], selected[0]["result_index"] - 1)

    def _next_result(self):
        selected = self._selected_records()
        if selected and selected[0]["result_index"] + 1 < len(selected[0]["results"]):
            self._set_result(selected[0], selected[0]["result_index"] + 1)

    def _cover_preview_resized(self, event):
        if event.width <= 1 or event.height <= 1:
            return
        size = min(300, event.width, event.height)
        if size == self._cover_preview_size:
            return
        self._cover_preview_size = size
        if self._current_cover_record is not None:
            self._display_cover(self._current_cover_record)

    def _display_cover(self, record):
        width = self.cover_preview.winfo_width()
        height = self.cover_preview.winfo_height()
        size = min(300, width, height)
        if width <= 1 or height <= 1:
            size = 300
        center_x, center_y = width / 2, height / 2
        mode = record.get("cover_mode", "source")
        if mode == "original":
            image = record.get("original_cover")
        elif mode == "local":
            image = record.get("local_cover_image")
        else:
            image = record.get("cover_image")
        if image is None:
            if mode != "source":
                text = (
                    "No original artwork available"
                    if mode == "original"
                    else "Choose a local image"
                )
            elif record.get("cover_error"):
                text = record["cover_error"]
            elif record["metadata"].get("CoverArt"):
                text = "Loading artwork..."
                if not record.get("cover_loading"):
                    record["cover_loading"] = True
                    self.jobs.put({
                        "kind": "cover",
                        "path": record["path"],
                        "token": record["cover_token"],
                        "url": record["metadata"]["CoverArt"],
                    })
            else:
                text = "No artwork available"
            self.cover_preview.delete("all")
            self.cover_preview.create_text(
                center_x,
                center_y,
                text=text,
                fill=COLORS["muted"],
                width=max(1, width - 24),
                justify="center",
            )
            self.cover_preview.image = None
            return

        preview = cropCoverArt(image, **record["crop"])
        preview = preview.resize((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(preview)
        self.cover_preview.delete("all")
        self.cover_preview.create_image(center_x, center_y, image=photo)
        self.cover_preview.image = photo

    def _open_crop_dialog(self):
        selected = self._selected_records()
        if not selected:
            return
        record = selected[0]
        mode = record.get("cover_mode", "source")
        image = (
            record.get("original_cover")
            if mode == "original"
            else (
                record.get("local_cover_image")
                if mode == "local"
                else record.get("cover_image")
            )
        )
        if image is None:
            messagebox.showinfo(
                "Artwork unavailable",
                "Wait for the artwork to load before adjusting its crop.",
                parent=self.root,
            )
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("Crop Cover Artwork")
        dialog.resizable(False, False)
        dialog.configure(bg=COLORS["background"])
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="Drag the artwork to position it, then adjust the zoom.",
            style="Muted.TLabel",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        canvas_width, canvas_height = 460, 380
        source_canvas = tk.Canvas(
            frame,
            width=canvas_width,
            height=canvas_height,
            background=COLORS["list"],
            highlightthickness=0,
            borderwidth=0,
        )
        source_canvas.grid(row=1, column=0, sticky="nsew", padx=(0, 20))
        preview_label = tk.Label(
            frame,
            width=240,
            height=240,
            background=COLORS["panel"],
            borderwidth=0,
            highlightthickness=0,
        )
        preview_label.grid(row=1, column=1, sticky="n", pady=(30, 0))
        ttk.Label(frame, text="Crop Preview", style="Panel.TLabel").grid(
            row=2, column=1, sticky="n", pady=(8, 0)
        )

        zoom_var = tk.DoubleVar(value=1 / record["crop"]["cropSize"])
        ttk.Label(frame, text="Zoom", style="Panel.TLabel").grid(
            row=3, column=0, sticky="w", pady=(12, 0)
        )
        zoom_scale = ttk.Scale(
            frame,
            from_=1.0,
            to=10.0,
            variable=zoom_var,
            command=lambda _value: redraw_crop(),
        )
        zoom_scale.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        zoom_label = ttk.Label(frame, style="Muted.TLabel")
        zoom_label.grid(row=3, column=1, sticky="e", pady=(12, 0))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        base_scale = min(
            canvas_width / image.width,
            canvas_height / image.height,
            1.0,
        )
        crop_center = (canvas_width / 2, canvas_height / 2)
        crop_display_side = min(image.size) * base_scale
        crop_state = {
            "centerX": record["crop"]["centerX"],
            "centerY": record["crop"]["centerY"],
            "drag_x": None,
            "drag_y": None,
            "source_scale": base_scale,
        }

        def clamp_center(center, dimension, crop_side):
            half_crop = crop_side / (2 * dimension)
            return max(half_crop, min(1 - half_crop, center))

        def redraw_crop():
            zoom = zoom_var.get()
            crop_size = 1 / zoom
            crop_side = min(image.size) * crop_size
            center_x = clamp_center(crop_state["centerX"], image.width, crop_side)
            center_y = clamp_center(crop_state["centerY"], image.height, crop_side)
            crop_state["centerX"] = center_x
            crop_state["centerY"] = center_y

            source_scale = base_scale * zoom
            crop_state["source_scale"] = source_scale
            display_size = (
                max(1, round(image.width * source_scale)),
                max(1, round(image.height * source_scale)),
            )
            source_photo = ImageTk.PhotoImage(
                image.resize(display_size, Image.Resampling.LANCZOS)
            )
            image_origin = (
                crop_center[0] - center_x * image.width * source_scale,
                crop_center[1] - center_y * image.height * source_scale,
            )
            left = crop_center[0] - crop_display_side / 2
            top = crop_center[1] - crop_display_side / 2
            right = crop_center[0] + crop_display_side / 2
            bottom = crop_center[1] + crop_display_side / 2

            source_canvas.delete("all")
            source_canvas.create_image(
                *image_origin, image=source_photo, anchor="nw"
            )
            source_canvas.create_rectangle(
                0,
                0,
                canvas_width,
                top,
                fill="#000000",
                outline="",
                stipple="gray50",
            )
            source_canvas.create_rectangle(
                0,
                bottom,
                canvas_width,
                canvas_height,
                fill="#000000",
                outline="",
                stipple="gray50",
            )
            source_canvas.create_rectangle(
                0,
                top,
                left,
                bottom,
                fill="#000000",
                outline="",
                stipple="gray50",
            )
            source_canvas.create_rectangle(
                right,
                top,
                canvas_width,
                bottom,
                fill="#000000",
                outline="",
                stipple="gray50",
            )
            source_canvas.create_rectangle(
                left,
                top,
                right,
                bottom,
                outline=COLORS["accent"],
                width=2,
            )

            cropped = cropCoverArt(
                image,
                centerX=center_x,
                centerY=center_y,
                cropSize=crop_size,
            ).resize((240, 240), Image.Resampling.LANCZOS)
            preview_photo = ImageTk.PhotoImage(cropped)
            preview_label.configure(image=preview_photo)
            preview_label.image = preview_photo
            zoom_label.configure(text=f"{zoom:.1f}x")
            source_canvas.image = source_photo

        def start_drag(event):
            crop_state["drag_x"] = event.x
            crop_state["drag_y"] = event.y

        def drag_image(event):
            if crop_state["drag_x"] is None:
                return
            crop_state["centerX"] -= (
                event.x - crop_state["drag_x"]
            ) / (crop_state["source_scale"] * image.width)
            crop_state["centerY"] -= (
                event.y - crop_state["drag_y"]
            ) / (crop_state["source_scale"] * image.height)
            crop_state["drag_x"] = event.x
            crop_state["drag_y"] = event.y
            redraw_crop()

        source_canvas.bind("<ButtonPress-1>", start_drag)
        source_canvas.bind("<B1-Motion>", drag_image)
        source_canvas.bind(
            "<ButtonRelease-1>",
            lambda _event: crop_state.update(drag_x=None, drag_y=None),
        )
        redraw_crop()

        def save_crop():
            record["crop"] = {
                "centerX": crop_state["centerX"],
                "centerY": crop_state["centerY"],
                "cropSize": 1 / zoom_var.get(),
            }
            dialog.destroy()
            self._refresh_details()

        buttons = ttk.Frame(frame, style="Panel.TFrame")
        buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
        ttk.Button(buttons, text="Apply Crop", command=save_crop).pack(
            side="right", padx=(0, 12)
        )

    def _apply_selected(self):
        selected = self._selected_records()
        if not selected or any(
            (record["status"] != "success" and not record.get("manual_edit"))
            or record.get("saving")
            for record in selected
        ):
            return
        if self._preview_path and any(
            str(Path(record["path"]).resolve()) == self._preview_path
            for record in selected
        ):
            self._reset_preview()
        for record in selected:
            if len(selected) == 1:
                record["metadata"] = {
                    field: variable.get().strip()
                    for field, variable in self.metadata_vars.items()
                }
            else:
                record["metadata"] = dict(record["metadata"])
            mode = record.get("cover_mode", "source")
            if mode == "source":
                if record.get("results"):
                    record["metadata"]["CoverArt"] = record["results"][
                        record["result_index"]
                    ].get("CoverArt", "")
            else:
                record["metadata"]["CoverArt"] = ""
            if mode == "local":
                cover_image = record.get("local_cover_image")
            elif mode == "original":
                cover_image = None
            else:
                cover_image = record.get("cover_image")
            record["saving"] = True
            record["error"] = ""
            rename_on_apply = bool(record.get("rename_on_apply", False))
            self.jobs.put({
                "kind": "save",
                "path": record["path"],
                "token": record["cover_token"],
                "metadata": dict(record["metadata"]),
                "crop": dict(record["crop"]),
                "rename_on_apply": rename_on_apply,
                "cover_image": (
                    cover_image.copy()
                    if cover_image is not None
                    else None
                ),
            })
        self._refresh_details()

    def _show_selection_menu(self, event):
        menu = tk.Menu(
            self.root,
            tearoff=False,
            borderwidth=0,
            relief="flat",
            background=COLORS["panel"],
            foreground=COLORS["foreground"],
            activebackground=COLORS["selection"],
            activeforeground=COLORS["foreground"],
        )
        for label, status in (
            ("Select all idle", "ready"),
            ("Select all searching", "searching"),
            ("Select all successful", "success"),
            ("Select all failed", "failed"),
        ):
            menu.add_command(
                label=label,
                command=lambda selected_status=status: self._select_status(selected_status),
            )
        menu.tk_popup(event.x_root, event.y_root)

    def _select_status(self, status):
        self.song_list.selection_clear(0, tk.END)
        for index, record in enumerate(self.songs):
            if record["status"] == status:
                self.song_list.selection_set(index)
        self._refresh_details()

    def _work(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            kind = job["kind"]
            if kind == "search":
                if job["cancel"].is_set():
                    continue
                try:
                    value = searchMetadata(job["query"], job["source"])
                    result = {"kind": kind, "value": value, "error": None}
                except Exception as error:
                    result = {"kind": kind, "value": [], "error": str(error)}
            elif kind == "associated":
                try:
                    value = fetchAssociatedMetadata(job["source"], job["link"])
                    result = {"kind": kind, "value": value, "error": None}
                except Exception as error:
                    result = {"kind": kind, "value": None, "error": str(error)}
            elif kind == "cover":
                try:
                    response = requests.get(job["url"], timeout=15)
                    response.raise_for_status()
                    result = {"kind": kind, "value": response.content, "error": None}
                except requests.RequestException as error:
                    result = {"kind": kind, "value": None, "error": str(error)}
            elif kind == "save":
                try:
                    if not writeMetadata(
                        job["path"],
                        job["metadata"],
                        job["crop"],
                        coverImage=job.get("cover_image"),
                    ):
                        raise RuntimeError("The metadata could not be written.")
                    renamed_path = job["path"]
                    if job.get("rename_on_apply"):
                        try:
                            renamed_path = renameAudioToTitle(
                                job["path"],
                                job["metadata"].get("Title") or "",
                            )
                        except Exception as error:
                            raise RuntimeError(str(error)) from error
                    if not markProcessed(renamed_path):
                        raise RuntimeError("Metadata was written, but the file could not be marked as processed.")
                    result = {
                        "kind": kind,
                        "value": True,
                        "error": None,
                        "renamed_path": renamed_path,
                    }
                except Exception as error:
                    result = {
                        "kind": kind,
                        "value": False,
                        "error": str(error),
                        "renamed_path": job["path"],
                    }
            else:
                continue
            result.update(path=job["path"], token=job["token"])
            if kind == "associated":
                result["source"] = job["source"]
                result["link"] = job["link"]
            self.results.put(result)

    def _download_coordinator(self):
        while True:
            first = self.download_jobs.get()
            if first is None:
                return
            batch = [first]
            self._collect_pending_downloads(batch)
            prepared_jobs = []
            reserved_stems = {}

            def download_prepared(job, prepared, report_phase):
                self.results.put({
                    "kind": "download_phase",
                    "phase": "downloading",
                    "path": job["path"],
                    "token": job["token"],
                    "task_token": job["task_token"],
                })
                try:
                    value = downloadAudio(
                        job["destination"],
                        prepared,
                        progress_callback=report_phase,
                        cancel_event=job["cancel_event"],
                    )
                    result = {"value": value, "error": None}
                except Exception as error:
                    result = {
                        "value": None,
                        "error": f"{error}\n{traceback.format_exc()}",
                    }
                result.update(
                    kind="download",
                    path=job["path"],
                    token=job["token"],
                    task_token=job["task_token"],
                )
                self.results.put(result)

            index = 0
            while index < len(batch):
                job = batch[index]
                index += 1
                try:
                    def report_phase(phase, _fraction=None, job=job):
                        phase_text = phase.lower()
                        if "patch" in phase_text or "finaliz" in phase_text:
                            phase_name = "patching"
                        elif "download" in phase_text or "running spotdl" in phase_text:
                            phase_name = "downloading"
                        else:
                            phase_name = "fetching_metadata"
                        self.results.put({
                            "kind": "download_phase",
                            "phase": phase_name,
                            "path": job["path"],
                            "token": job["token"],
                            "task_token": job["task_token"],
                        })

                    destination_key = str(Path(job["destination"]).expanduser().resolve())
                    reserved_for_destination = reserved_stems.setdefault(
                        destination_key,
                        set(),
                    )
                    prepared = prepareAudioDownload(
                        job["source"],
                        job["link"],
                        job["destination"],
                        progress_callback=report_phase,
                        cancel_event=job["cancel_event"],
                        reserved_stems=reserved_for_destination,
                    )
                except Exception as error:
                    self.results.put({
                        "kind": "download",
                        "value": None,
                        "error": f"{error}\n{traceback.format_exc()}",
                        "path": job["path"],
                        "token": job["token"],
                        "task_token": job["task_token"],
                    })
                else:
                    self.results.put({
                        "kind": "download_metadata",
                        "value": dict(prepared["metadata"]),
                        "download_link": prepared.get("download_link"),
                        "path": job["path"],
                        "token": job["token"],
                        "task_token": job["task_token"],
                    })
                    if job["source"] == SPOTIFY:
                        download_prepared(job, prepared, report_phase)
                    else:
                        prepared_jobs.append((job, prepared, report_phase))
                self._collect_pending_downloads(batch)

            for job, prepared, report_phase in prepared_jobs:
                download_prepared(job, prepared, report_phase)

    def _collect_pending_downloads(self, batch):
        while True:
            try:
                job = self.download_jobs.get_nowait()
            except queue.Empty:
                return
            if job is None:
                self.download_jobs.put(None)
                return
            batch.append(job)

    def _poll_results(self):
        if self.closed:
            return
        changed = False
        selected_paths = None
        download_finished = False
        while True:
            try:
                result = self.results.get_nowait()
            except queue.Empty:
                break
            if result["kind"] == "ffmpeg_progress":
                self._update_progress_dialog(
                    result["task_token"],
                    result["phase"],
                    result.get("fraction"),
                )
                continue
            if result["kind"] == "ffmpeg_setup":
                self._finish_ffmpeg_task(result)
                continue
            if result["kind"] == "associated":
                path = result["path"]
                self.associated_pending.discard(self._canonical_path(path))
                if result["error"]:
                    messagebox.showerror(
                        "Could not add associated song",
                        result["error"],
                        parent=self.root,
                    )
                    continue
                if not Path(path).is_file():
                    messagebox.showerror(
                        "Could not add associated song",
                        "The audio file no longer exists.",
                        parent=self.root,
                    )
                    continue
                if any(
                    self._paths_represent_same_file(path, song["path"])
                    for song in self.songs
                ):
                    continue
                metadata = {
                    field: result["value"].get(field, "") or ""
                    for field in ("Title", "Artists", "Album", "CoverArt")
                }
                self.songs.append({
                    "path": path,
                    "display_name": self._metadata_display_name(metadata),
                    "status": "success",
                    "query": metadata["Title"],
                    "suffix": "",
                    "source": result["source"],
                    "associated_source": result["source"],
                    "associated_link": result["link"],
                    "results": [dict(metadata)],
                    "result_index": 0,
                    "metadata": metadata,
                    "metadata_ready": True,
                    "manual_edit": False,
                    "crop": {"centerX": 0.5, "centerY": 0.5, "cropSize": 1.0},
                    "cover_image": None,
                    "original_cover": readCoverArt(path),
                    "local_cover_image": None,
                    "cover_cache": {},
                    "cover_token": 0,
                    "cover_mode": "source",
                    "error": "",
                    "saving": False,
                    "cancel": None,
                    "download_error": False,
                })
                selected_paths = {path}
                changed = True
                continue
            record = next(
                (song for song in self.songs if song["path"] == result["path"]),
                None,
            )
            if record is None:
                continue
            if result["kind"] == "download_metadata":
                if (
                    record["status"] != "downloading"
                    or id(record) != result["token"]
                    or record.get("download_task_token") != result["task_token"]
                ):
                    continue
                metadata = result["value"]
                if result.get("download_link"):
                    record["download_link"] = result["download_link"]
                record["metadata"] = {
                    field: metadata.get(field, "") or ""
                    for field in ("Title", "Artists", "Album", "CoverArt")
                }
                record["display_name"] = self._metadata_display_name(record["metadata"])
                changed = True
            elif result["kind"] == "download_phase":
                if (
                    record["status"] != "downloading"
                    or id(record) != result["token"]
                    or record.get("download_task_token") != result["task_token"]
                ):
                    continue
                record["download_phase"] = result["phase"]
                changed = True
            elif result["kind"] == "download":
                if (
                    record["status"] != "downloading"
                    or id(record) != result["token"]
                    or record.get("download_task_token") != result["task_token"]
                ):
                    continue
                if result["error"]:
                    record["status"] = "failed"
                    record["download_error"] = True
                    record["error"] = f'Download failed: {result["error"]}'
                    if not record["metadata"].get("Title"):
                        record["display_name"] = "Download failed"
                else:
                    downloaded = result["value"]
                    downloaded_path = downloaded["path"]
                    metadata = {
                        field: downloaded["metadata"].get(field, "") or ""
                        for field in ("Title", "Artists", "Album", "CoverArt")
                    }
                    duplicate = next(
                        (
                            song for song in self.songs
                            if song is not record
                            and self._paths_represent_same_file(
                                downloaded_path,
                                song["path"],
                            )
                        ),
                        None,
                    )
                    if duplicate is not None:
                        duplicate["path"] = str(Path(downloaded_path).resolve())
                        duplicate["status"] = "success"
                        duplicate["metadata_ready"] = True
                        duplicate["download_error"] = False
                        duplicate["metadata"] = metadata
                        duplicate["display_name"] = (
                            self._metadata_display_name(metadata)
                            or Path(downloaded_path).name
                        )
                        duplicate["results"] = [dict(metadata)]
                        duplicate["result_index"] = 0
                        duplicate["cover_image"] = downloaded.get("cover_image")
                        duplicate["cover_cache"] = (
                            {0: duplicate["cover_image"]}
                            if duplicate["cover_image"] is not None
                            else {}
                        )
                        duplicate["original_cover"] = None
                        duplicate["cover_mode"] = "source"
                        duplicate["manual_edit"] = False
                        duplicate["cover_token"] += 1
                        duplicate["cover_error"] = ""
                        duplicate["cover_loading"] = False
                        duplicate["error"] = ""
                        self.songs.remove(record)
                        selected_paths = {str(Path(downloaded_path).resolve())}
                    else:
                        record["path"] = downloaded_path
                        record["status"] = "success"
                        record["metadata_ready"] = True
                        record["download_error"] = False
                        record["metadata"] = metadata
                        record["display_name"] = (
                            self._metadata_display_name(metadata)
                            or Path(downloaded_path).name
                        )
                        record["results"] = [dict(metadata)]
                        record["result_index"] = 0
                        record["cover_image"] = downloaded.get("cover_image")
                        record["cover_cache"] = {
                            0: record["cover_image"]
                        } if record["cover_image"] is not None else {}
                        record["original_cover"] = None
                        record["cover_mode"] = "source"
                        record["manual_edit"] = False
                        record["cover_token"] += 1
                        record["cover_error"] = ""
                        record["cover_loading"] = False
                        record["error"] = ""
                download_finished = True
                changed = True
            elif result["kind"] == "search":
                if record["status"] != "searching" or id(record["cancel"]) != result["token"]:
                    continue
                record["cancel"] = None
                record["results"] = result["value"] or []
                record["error"] = result["error"] or ""
                if record["results"]:
                    record["status"] = "success"
                    record["metadata_ready"] = False
                    record["manual_edit"] = False
                    record["result_index"] = 0
                    record["metadata"] = {
                        field: record["results"][0].get(field, "") or ""
                        for field in ("Title", "Artists", "Album", "CoverArt")
                    }
                    record["cover_image"] = None
                    record["cover_cache"] = {}
                    record["cover_error"] = ""
                    record["cover_loading"] = False
                    record["cover_token"] += 1
                    record["cover_mode"] = "source"
                    record["local_cover_image"] = None
                else:
                    record["status"] = "failed"
                    if not record["error"]:
                        record["error"] = "No matching results were found."
                changed = True
            elif result["kind"] == "cover":
                if record["status"] != "success" or record["cover_token"] != result["token"]:
                    continue
                record["cover_loading"] = False
                if result["error"]:
                    record["cover_error"] = f"Could not load artwork: {result['error']}"
                else:
                    try:
                        record["cover_image"] = Image.open(BytesIO(result["value"])).convert("RGB")
                        record["cover_cache"][record["result_index"]] = record["cover_image"]
                        record["cover_error"] = ""
                    except (OSError, ValueError) as error:
                        record["cover_error"] = f"Could not read artwork: {error}"
                changed = True
            elif result["kind"] == "save":
                record["saving"] = False
                if result["value"]:
                    renamed_path = result.get("renamed_path")
                    if renamed_path:
                        record["path"] = str(Path(renamed_path).resolve())
                    selected_paths = self._remove_song_records([record])
                else:
                    record["error"] = f"Could not apply metadata: {result['error']}"
                changed = True
        if changed:
            self._render_list(selected_paths=selected_paths)
        if (
            download_finished
            and self.download_jobs.empty()
            and not any(song["status"] == "downloading" for song in self.songs)
        ):
            self._flash_taskbar()
        self._update_preview_display()
        self.root.after(100, self._poll_results)

    def _flash_taskbar(self):
        class FlashWindowInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("hwnd", ctypes.c_void_p),
                ("dwFlags", ctypes.c_uint),
                ("uCount", ctypes.c_uint),
                ("dwTimeout", ctypes.c_uint),
            ]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FlashWindowEx.argtypes = [ctypes.POINTER(FlashWindowInfo)]
        user32.FlashWindowEx.restype = ctypes.c_int
        info = FlashWindowInfo(
            ctypes.sizeof(FlashWindowInfo),
            self.root.winfo_id(),
            0x00000002 | 0x0000000C,
            0,
            0,
        )
        user32.FlashWindowEx(ctypes.byref(info))

    @staticmethod
    def _metadata_display_name(metadata):
        return " - ".join(
            value.strip()
            for value in (metadata.get("Artists", ""), metadata.get("Title", ""))
            if value and value.strip()
        )

    def _restart_application(self):
        if getattr(sys, "frozen", False):
            command = [sys.executable, *sys.argv[1:]]
            working_directory = str(Path(sys.executable).resolve().parent)
        else:
            command = [sys.executable, *sys.argv]
            working_directory = str(Path(__file__).resolve().parent)
        subprocess.Popen(command, cwd=working_directory)
        self._close()

    def _close(self):
        self.closed = True
        self._reset_preview()
        self.jobs.put(None)
        self.download_jobs.put(None)
        self.root.destroy()
