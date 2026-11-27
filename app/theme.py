import tkinter as tk
from tkinter import ttk


COLORS = {
    "background": "#1E2329",
    "panel": "#2A2F35",
    "panel_button": "#3B4046",
    "list": "#2A2F35",
    "foreground": "#F0EEE9",
    "muted": "#A8A39B",
    "accent": "#F5A302",
    "accent_foreground": "#1E2329",
    "field": "#2A2F35",
    "border": "#3B4046",
    "ready": "#d7d4ce",
    "searching": "#F4B301",
    "downloading": "#6EA8FE",
    "success": "#80C783",
    "failure": "#ed7777",
    "selection": "#F5A302",
}

FONT_FAMILY = "Arial"
FONT = (FONT_FAMILY, 10)


def apply_theme(root):
    root.configure(bg=COLORS["background"])
    root.option_add("*font", FONT)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(
        ".",
        background=COLORS["background"],
        foreground=COLORS["foreground"],
        fieldbackground=COLORS["field"],
        font=FONT,
    )
    style.configure("TFrame", background=COLORS["background"])
    style.configure("Panel.TFrame", background=COLORS["panel"])
    style.configure(
        "TLabel",
        background=COLORS["background"],
        foreground=COLORS["foreground"],
    )
    style.configure(
        "Panel.TLabel",
        background=COLORS["panel"],
        foreground=COLORS["foreground"],
    )
    style.configure(
        "Muted.TLabel",
        background=COLORS["background"],
        foreground=COLORS["muted"],
    )
    style.configure(
        "Panel.Muted.TLabel",
        background=COLORS["panel"],
        foreground=COLORS["muted"],
    )
    style.configure(
        "TButton",
        background=COLORS["panel"],
        foreground=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
        focusthickness=0,
    )
    style.configure(
        "Accent.TButton",
        background=COLORS["accent"],
        foreground=COLORS["accent_foreground"],
        relief="flat",
        borderwidth=0,
        focusthickness=0,
    )
    style.configure(
        "Panel.TButton",
        background=COLORS["panel_button"],
        foreground=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
        focusthickness=0,
    )
    style.configure(
        "Compact.Panel.TButton",
        background=COLORS["panel_button"],
        foreground=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
        focusthickness=0,
        padding=(2, 5),
    )
    style.configure(
        "Player.TButton",
        background=COLORS["panel_button"],
        foreground=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
        focusthickness=0,
    )
    style.map(
        "TButton",
        background=[("active", COLORS["accent"]), ("pressed", COLORS["selection"])],
        foreground=[("active", COLORS["accent_foreground"])],
    )
    style.map(
        "Accent.TButton",
        background=[("active", COLORS["selection"]), ("pressed", COLORS["accent"])],
    )
    style.map(
        "Panel.TButton",
        background=[("active", COLORS["accent"]), ("pressed", COLORS["selection"])],
        foreground=[("active", COLORS["accent_foreground"])],
    )
    style.map(
        "Compact.Panel.TButton",
        background=[
            ("pressed", COLORS["panel_button"]),
            ("active", COLORS["panel_button"]),
            ("disabled", COLORS["panel_button"]),
        ],
        foreground=[
            ("disabled", COLORS["muted"]),
            ("!disabled", COLORS["foreground"]),
        ],
    )
    style.map(
        "Player.TButton",
        background=[
            ("pressed", COLORS["panel_button"]),
            ("active", COLORS["panel_button"]),
            ("disabled", COLORS["panel_button"]),
        ],
        foreground=[
            ("disabled", COLORS["muted"]),
            ("!disabled", COLORS["foreground"]),
        ],
    )
    style.configure(
        "TEntry",
        fieldbackground=COLORS["field"],
        foreground=COLORS["foreground"],
        insertcolor=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
    )
    style.configure(
        "TCombobox",
        fieldbackground=COLORS["field"],
        background=COLORS["panel"],
        foreground=COLORS["foreground"],
        arrowcolor=COLORS["accent"],
        relief="flat",
        borderwidth=0,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", COLORS["field"])],
        foreground=[("readonly", COLORS["foreground"])],
    )
    style.configure(
        "Vertical.TScrollbar",
        background=COLORS["panel"],
        troughcolor=COLORS["background"],
        arrowcolor=COLORS["foreground"],
        relief="flat",
        borderwidth=0,
    )
    style.configure(
        "Horizontal.TScale",
        background=COLORS["panel"],
        troughcolor=COLORS["field"],
        borderwidth=0,
    )
