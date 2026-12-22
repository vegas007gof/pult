from __future__ import annotations

import ctypes
import ipaddress
import queue
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Optional

from .address import decode_address, encode_address, pretty_address
from .auth import create_password_record
from .client import ClientSession
from .config import ConfigStore
from .host import ApprovalRequest, HostServer
from .netutil import detect_local_ip, find_free_port, is_private_ip
from .remote import RemoteWindow

BG = "#070b14"
CARD = "#111a2e"
BORDER = "#1e2b45"
TEXT = "#f4f7fb"
MUTED = "#90a0bb"
MUTED_2 = "#63738f"
ACCENT = "#ff6b3d"
ACCENT_2 = "#ff8a63"
GREEN = "#5ee2a0"


def set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class PultApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Pult — удалённое управление")
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.geometry("560x480")
        self.root.resizable(False, False)

        self.config = ConfigStore()
        self.current_view = "start"
        self.closing = False

        self.host_server: Optional[HostServer] = None
        self.host_events: Optional[queue.Queue] = None
        self.host_port: Optional[int] = None
        self.pending_request: Optional[ApprovalRequest] = None
        self.host_address_plain = ""

        self.client_session: Optional[ClientSession] = None
        self.client_events: Optional[queue.Queue] = None
        self.client_last_error = ""
        self.remote_window: Optional[RemoteWindow] = None

        self.host_ip_var = tk.StringVar(value=detect_local_ip())
        self.host_port_var = tk.StringVar(value="—")
        self.host_address_var = tk.StringVar(value="—")
        self.host_status_var = tk.StringVar(value="")
        self.host_network_note_var = tk.StringVar(value="")
        self.host_password_status_var = tk.StringVar(value="")

        self.client_address_var = tk.StringVar()
        self.client_password_var = tk.StringVar()
        self.client_status_var = tk.StringVar(value="")

        self._build_start_view()
        self._build_host_view()
        self._build_client_view()
        self.host_ip_var.trace_add("write", lambda *_args: self._refresh_host_address())

        self._show_start()
        self.root.after(50, self._poll)

    # ------------------------------------------------------------------
    # UI helpers

    def _button(
        self,
        parent,
        text: str,
        command,
        primary: bool = False,
        small: bool = False,
        danger: bool = False,
        **kwargs,
    ) -> tk.Button:
        if primary:
            bg, fg, active_bg, active_fg = ACCENT, "#1a0d07", ACCENT_2, "#1a0d07"
        elif danger:
            bg, fg, active_bg, active_fg = "#3a1a1a", "#ffb49b", "#4a2020", "#ffd0c0"
        else:
            bg, fg, active_bg, active_fg = "#1f2a44", TEXT, "#2b3a5c", TEXT

        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=active_fg,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI", 10 if small else 11, "bold" if primary else "normal"),
            cursor="hand2",
            **kwargs,
        )
        return button

    def _card(self, parent) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            bd=0,
        )

    @staticmethod
    def _label(parent, text: str, size: int = 10, color: str = TEXT, **kwargs) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            bg=kwargs.pop("bg", CARD),
            fg=color,
            font=("Segoe UI", size),
            **kwargs,
        )

    def _beep(self) -> None:
        try:
            import winsound

            winsound.MessageBeep()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Start view

    def _build_start_view(self) -> None:
        self.start_frame = tk.Frame(self.root, bg=BG)
        self.start_frame.pack(fill="both", expand=True)

        tk.Label(
            self.start_frame,
            text="Pult",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 34, "bold"),
        ).pack(anchor="w", padx=36, pady=(34, 0))
        tk.Label(
            self.start_frame,
            text="Удалённое управление компьютером",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 13),
        ).pack(anchor="w", padx=36, pady=(2, 26))

        self._button(
            self.start_frame,
            "Принимать подключение\nПоказывать свой экран",
            self._open_host,
            primary=True,
        ).pack(fill="x", padx=36, pady=(0, 12), ipady=12)

        self._button(
            self.start_frame,
            "Подключиться\nУправлять другим компьютером",
            self._open_client,
        ).pack(fill="x", padx=36, pady=(0, 26), ipady=12)

        tk.Label(
            self.start_frame,
            text=(
                "Прямое соединение без сервера. Оба компьютера должны видеть "
                "друг друга по сети: одна сеть, VPN или доступный IP с пробросом порта."
            ),
            bg=BG,
            fg=MUTED_2,
            font=("Segoe UI", 9),
            justify="left",
            wraplength=470,
        ).pack(anchor="w", padx=36, pady=(0, 20))

    # ------------------------------------------------------------------
    # Host view

    def _build_host_view(self) -> None:
        self.host_frame = tk.Frame(self.root, bg=BG)

        header = tk.Frame(self.host_frame, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 0))
        tk.Label(
            header,
            text="Принимать подключение",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Передайте адрес тому, кто помогает",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 0))

        address_card = self._card(self.host_frame)
        address_card.pack(fill="x", padx=28, pady=(18, 0))
        tk.Label(
            address_card,
            text="АДРЕС ДЛЯ ПОДКЛЮЧЕНИЯ",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=18, pady=(14, 0))
        self.host_address_label = tk.Label(
            address_card,
            textvariable=self.host_address_var,
            bg=CARD,
            fg=TEXT,
            font=("Consolas", 25, "bold"),
        )
        self.host_address_label.pack(anchor="w", padx=18, pady=(2, 4))

        self.copy_address_button = self._button(
            address_card,
            "Скопировать адрес",
            self._copy_host_address,
            small=True,
        )
        self.copy_address_button.pack(anchor="w", padx=18, pady=(0, 12))

        ip_row = tk.Frame(address_card, bg=CARD)
        ip_row.pack(fill="x", padx=18, pady=(0, 8))
        tk.Label(
            ip_row,
            text="IP в адресе",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left")
        self.host_ip_entry = tk.Entry(
            ip_row,
            textvariable=self.host_ip_var,
            bg="#0a1221",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            width=16,
            font=("Consolas", 10),
        )
        self.host_ip_entry.pack(side="left", padx=(8, 6), ipady=4)
        self._button(
            ip_row,
            "Локальный",
            self._set_local_ip,
            small=True,
        ).pack(side="left")
        tk.Label(
            ip_row,
            textvariable=self.host_port_var,
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="right")

        tk.Label(
            address_card,
            textvariable=self.host_network_note_var,
            bg=CARD,
            fg=MUTED_2,
            font=("Segoe UI", 8),
            wraplength=475,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 14))

        password_card = self._card(self.host_frame)
        password_card.pack(fill="x", padx=28, pady=(12, 0))
        password_row = tk.Frame(password_card, bg=CARD)
        password_row.pack(fill="x", padx=18, pady=12)
        tk.Label(
            password_row,
            textvariable=self.host_password_status_var,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI", 10),
        ).pack(side="left")
        self._button(
            password_row,
            "Настроить пароль",
            self._open_password_dialog,
            small=True,
        ).pack(side="right")

        status_card = self._card(self.host_frame)
        status_card.pack(fill="x", padx=28, pady=(12, 0))
        tk.Label(
            status_card,
            textvariable=self.host_status_var,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI", 10),
            wraplength=475,
            justify="left",
        ).pack(anchor="w", padx=18, pady=14)

        self.request_frame = tk.Frame(
            self.host_frame,
            bg=CARD,
            highlightbackground=ACCENT,
            highlightthickness=1,
        )
        tk.Label(
            self.request_frame,
            text="ЗАПРОС НА ПОДКЛЮЧЕНИЕ",
            bg=CARD,
            fg="#ffb49b",
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", padx=18, pady=(12, 0))
        self.request_label = tk.Label(
            self.request_frame,
            text="",
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI", 9),
            wraplength=475,
            justify="left",
        )
        self.request_label.pack(anchor="w", padx=18, pady=(4, 8))
        request_buttons = tk.Frame(self.request_frame, bg=CARD)
        request_buttons.pack(anchor="w", padx=18, pady=(0, 12))
        self._button(
            request_buttons,
            "Отклонить",
            lambda: self._answer_request(False),
            small=True,
        ).pack(side="left")
        self._button(
            request_buttons,
            "Разрешить",
            lambda: self._answer_request(True),
            primary=True,
            small=True,
        ).pack(side="left", padx=(8, 0))

        self.host_end_button = self._button(
            self.host_frame,
            "Завершить сеанс",
            self._end_host_session,
            primary=True,
            state="disabled",
        )
        self.host_end_button.pack(fill="x", padx=28, pady=(18, 0), ipady=8)

        self._button(
            self.host_frame,
            "Назад",
            self._leave_host,
            small=True,
        ).pack(fill="x", padx=28, pady=(8, 0), ipady=6)

        tk.Label(
            self.host_frame,
            text="Работает, пока открыто это окно. Постоянной службы нет.",
            bg=BG,
            fg=MUTED_2,
            font=("Segoe UI", 8),
        ).pack(side="bottom", pady=(0, 14))

    def _set_local_ip(self) -> None:
        self.host_ip_var.set(detect_local_ip())

    def _refresh_host_address(self) -> None:
        ip = self.host_ip_var.get().strip()
        if self.host_port is None:
            self.host_address_var.set("—")
            self.host_network_note_var.set("")
            self.copy_address_button.configure(state="disabled")
            return

        try:
            ipaddress.IPv4Address(ip)
            code = encode_address(ip, self.host_port)
            self.host_address_plain = code
            self.host_address_var.set(pretty_address(code))
            self.host_address_label.configure(fg=TEXT)
            self.copy_address_button.configure(state="normal")
            if is_private_ip(ip):
                self.host_network_note_var.set(
                    "Локальная сеть. Для интернета нужен публичный IP и проброшенный порт."
                )
            else:
                self.host_network_note_var.set(
                    "Для подключения из интернета порт должен быть доступен."
                )
        except ValueError:
            self.host_address_plain = ""
            self.host_address_var.set("—")
            self.host_address_label.configure(fg="#ff9a8a")
            self.host_network_note_var.set("Некорректный IPv4-адрес")
            self.copy_address_button.configure(state="disabled")

    def _copy_host_address(self) -> None:
        if not self.host_address_plain:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.host_address_plain)
        self.root.update_idletasks()
        self.copy_address_button.configure(text="Скопировано")
        self.root.after(
            1600,
            lambda: self.copy_address_button.configure(text="Скопировать адрес"),
        )

    def _update_password_label(self) -> None:
        enabled, salt, key = self.config.password_state()
        if enabled:
            self.host_password_status_var.set("Вход по паролю: включён")
        elif salt and key:
            self.host_password_status_var.set("Вход по паролю: выключен")
        else:
            self.host_password_status_var.set("Вход по паролю: не задан")

    def _open_password_dialog(self) -> None:
        enabled, salt, key = self.config.password_state()
        dialog = tk.Toplevel(self.root)
        dialog.title("Пароль")
        dialog.configure(bg=BG)
        dialog.geometry("450x390")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        tk.Label(
            dialog,
            text="Пароль для подключения",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w", padx=24, pady=(22, 0))

        enabled_var = tk.BooleanVar(value=enabled)
        tk.Checkbutton(
            dialog,
            text="Разрешать подключение по паролю без запроса",
            variable=enabled_var,
            bg=BG,
            fg=TEXT,
            activebackground=BG,
            activeforeground=TEXT,
            selectcolor="#0a1221",
            font=("Segoe UI", 10),
        ).pack(anchor="w", padx=24, pady=(14, 0))

        tk.Label(
            dialog,
            text="Новый пароль",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=24, pady=(16, 0))
        password_entry = tk.Entry(
            dialog,
            bg="#0a1221",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            show="*",
            font=("Segoe UI", 11),
        )
        password_entry.pack(fill="x", padx=24, pady=(4, 0), ipady=6)

        tk.Label(
            dialog,
            text="Повторите пароль",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=24, pady=(10, 0))
        confirm_entry = tk.Entry(
            dialog,
            bg="#0a1221",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            show="*",
            font=("Segoe UI", 11),
        )
        confirm_entry.pack(fill="x", padx=24, pady=(4, 0), ipady=6)

        note = (
            "Пароль уже задан. Оставьте поля пустыми, чтобы оставить текущий."
            if (salt and key)
            else "Пароль хранится не открытым текстом, а в виде ключа."
        )
        tk.Label(
            dialog,
            text=note,
            bg=BG,
            fg=MUTED_2,
            font=("Segoe UI", 8),
            wraplength=400,
            justify="left",
        ).pack(anchor="w", padx=24, pady=(10, 0))

        def save() -> None:
            new_enabled = bool(enabled_var.get())
            password = password_entry.get()
            confirm = confirm_entry.get()

            if new_enabled:
                if password or confirm:
                    if password != confirm:
                        messagebox.showerror(
                            "Пароль",
                            "Пароли не совпадают",
                            parent=dialog,
                        )
                        return
                    if len(password) < 4:
                        messagebox.showerror(
                            "Пароль",
                            "Пароль должен быть не короче 4 символов",
                            parent=dialog,
                        )
                        return
                    salt_b64, key_b64 = create_password_record(password)
                    self.config.set_password(True, salt_b64, key_b64)
                else:
                    if not (salt and key):
                        messagebox.showerror(
                            "Пароль",
                            "Введите пароль",
                            parent=dialog,
                        )
                        return
                    self.config.set_password(True, None, None)
            else:
                self.config.set_password(False, None, None)

            self._update_password_label()
            dialog.destroy()

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill="x", padx=24, pady=(20, 0))
        self._button(
            buttons,
            "Отмена",
            dialog.destroy,
            small=True,
        ).pack(side="left")
        self._button(
            buttons,
            "Сохранить",
            save,
            primary=True,
            small=True,
        ).pack(side="right")

    def _open_host(self) -> None:
        self._hide_all_views()
        self.host_ip_var.set(detect_local_ip())
        self.host_port = find_free_port()
        self.host_events = queue.Queue()
        self.host_server = HostServer(self.host_events, self.config.password_state)
        try:
            self.host_server.start(self.host_port)
        except Exception as exc:
            messagebox.showerror(
                "Pult",
                f"Не удалось начать принимать подключения: {exc}",
                parent=self.root,
            )
            self.host_server = None
            self.host_events = None
            self.host_port = None
            self._show_start()
            return

        self.host_port_var.set(f"Порт: {self.host_port}")
        self._refresh_host_address()
        self._update_password_label()
        self.host_status_var.set("Ожидаем подключение…")
        self.host_end_button.configure(state="disabled")
        self._hide_request_panel()
        self.pending_request = None

        self.host_frame.pack(fill="both", expand=True)
        self.current_view = "host"
        self.root.geometry("560x790")

    def _leave_host(self) -> None:
        if self.pending_request is not None:
            self.pending_request.approved = False
            self.pending_request.event.set()
            self.pending_request = None
        if self.host_server is not None:
            self.host_server.stop()
        self.host_server = None
        self.host_events = None
        self.host_port = None
        self._hide_request_panel()
        self._show_start()

    def _show_request_panel(self, request: ApprovalRequest) -> None:
        self.request_label.configure(
            text=(
                f"Пользователь {request.client_name} ({request.client_ip}) "
                "просит доступ к экрану и управлению."
            )
        )
        if not self.request_frame.winfo_ismapped():
            self.request_frame.pack(
                fill="x",
                padx=28,
                pady=(12, 0),
                before=self.host_end_button,
            )
        self.host_status_var.set("Есть запрос на подключение")
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.focus_force()
        self.root.after(2500, self._drop_topmost)
        self._beep()

    def _drop_topmost(self) -> None:
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _hide_request_panel(self) -> None:
        self.request_frame.pack_forget()

    def _answer_request(self, approved: bool) -> None:
        request = self.pending_request
        if request is None:
            return
        request.approved = approved
        request.event.set()
        self.pending_request = None
        self._hide_request_panel()
        if approved:
            self.host_status_var.set("Подключаем…")
        else:
            self.host_status_var.set("Запрос отклонён. Ожидаем подключение…")

    def _end_host_session(self) -> None:
        if self.host_server is not None:
            self.host_server.disconnect_client()
            self.host_status_var.set("Завершаем сеанс…")

    def _handle_host_event(self, event) -> None:
        if not isinstance(event, tuple) or len(event) < 2:
            return
        kind, payload = event[0], event[1]

        if kind == "request":
            self.pending_request = payload
            self._show_request_panel(payload)
        elif kind == "request_closed":
            if payload is self.pending_request:
                self.pending_request = None
                self._hide_request_panel()
                if self.current_view == "host":
                    self.host_status_var.set("Запрос закрыт. Ожидаем подключение…")
        elif kind == "session_started":
            self.pending_request = None
            self._hide_request_panel()
            mode = " по паролю" if payload.get("mode") == "password" else ""
            self.host_status_var.set(
                f"К вам подключились{mode}: {payload.get('name')} "
                f"({payload.get('ip')}). Управление разрешено."
            )
            self.host_end_button.configure(state="normal")
        elif kind == "session_ended":
            self.host_status_var.set("Сеанс завершён. Ожидаем подключение…")
            self.host_end_button.configure(state="disabled")
            self._hide_request_panel()
            self.pending_request = None
        elif kind == "auth_failed":
            self.host_status_var.set(
                f"Неверный пароль: {payload.get('name')} ({payload.get('ip')})"
            )
            self._beep()
        elif kind == "error":
            self.host_status_var.set(f"Ошибка: {payload}")

    # ------------------------------------------------------------------
    # Client view

    def _build_client_view(self) -> None:
        self.client_frame = tk.Frame(self.root, bg=BG)

        header = tk.Frame(self.client_frame, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 0))
        tk.Label(
            header,
            text="Подключиться",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Введите адрес компьютера, к которому подключаетесь",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(2, 0))

        form = self._card(self.client_frame)
        form.pack(fill="x", padx=28, pady=(18, 0))

        tk.Label(
            form,
            text="Адрес из 16 символов",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=18, pady=(14, 0))
        self.client_address_entry = tk.Entry(
            form,
            textvariable=self.client_address_var,
            bg="#0a1221",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            font=("Consolas", 15),
        )
        self.client_address_entry.pack(fill="x", padx=18, pady=(4, 0), ipady=7)

        tk.Label(
            form,
            text="Пароль (если включён на том компьютере)",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=18, pady=(12, 0))
        self.client_password_entry = tk.Entry(
            form,
            textvariable=self.client_password_var,
            bg="#0a1221",
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            show="*",
            font=("Segoe UI", 11),
        )
        self.client_password_entry.pack(fill="x", padx=18, pady=(4, 0), ipady=7)

        self.client_connect_button = self._button(
            form,
            "Подключиться",
            self._client_connect,
            primary=True,
        )
        self.client_connect_button.pack(fill="x", padx=18, pady=(18, 0), ipady=8)

        self.client_cancel_button = self._button(
            form,
            "Отменить подключение",
            self._client_cancel,
            small=True,
        )
        self.client_cancel_button.pack_forget()

        status_card = self._card(self.client_frame)
        status_card.pack(fill="x", padx=28, pady=(12, 0))
        tk.Label(
            status_card,
            textvariable=self.client_status_var,
            bg=CARD,
            fg=TEXT,
            font=("Segoe UI", 10),
            wraplength=475,
            justify="left",
        ).pack(anchor="w", padx=18, pady=14)

        self._button(
            self.client_frame,
            "Назад",
            self._client_back,
            small=True,
        ).pack(fill="x", padx=28, pady=(12, 0), ipady=6)

        tk.Label(
            self.client_frame,
            text=(
                "Если компьютер не в вашей сети, он должен быть доступен по IP: "
                "белый IP или проброс порта."
            ),
            bg=BG,
            fg=MUTED_2,
            font=("Segoe UI", 8),
            wraplength=475,
            justify="left",
        ).pack(anchor="w", padx=28, pady=(12, 14))

    def _open_client(self) -> None:
        self._hide_all_views()
        self.client_frame.pack(fill="both", expand=True)
        self.current_view = "client"
        self.root.geometry("560x560")
        self._reset_client_form("Введите адрес и нажмите «Подключиться».")
        self.client_address_entry.focus_set()

    def _reset_client_form(self, status: str = "") -> None:
        self.client_address_entry.configure(state="normal")
        self.client_password_entry.configure(state="normal")
        self.client_connect_button.pack(fill="x", padx=18, pady=(18, 0), ipady=8)
        self.client_cancel_button.pack_forget()
        self.client_password_var.set("")
        if status is not None:
            self.client_status_var.set(status)

    def _client_connect(self) -> None:
        address = self.client_address_var.get().strip()
        try:
            ip, port = decode_address(address)
        except ValueError as exc:
            self.client_status_var.set(f"Ошибка адреса: {exc}")
            return

        self.client_last_error = ""
        self.client_address_entry.configure(state="disabled")
        self.client_password_entry.configure(state="disabled")
        self.client_connect_button.pack_forget()
        self.client_cancel_button.pack(fill="x", padx=18, pady=(18, 0), ipady=8)
        self.client_status_var.set(f"Подключение к {ip}:{port}…")

        self.client_events = queue.Queue()
        session = ClientSession(
            self.client_events,
            ip,
            port,
            self.client_password_var.get(),
        )
        self.client_session = session
        session.start()

    def _client_cancel(self) -> None:
        if self.client_session is not None:
            self.client_session.close()
        self.client_session = None
        self.client_events = None
        self._reset_client_form("Подключение отменено.")
        self.root.deiconify()

    def _client_back(self) -> None:
        if self.client_session is not None:
            self.client_session.close()
            self.client_session = None
            self.client_events = None
        self._reset_client_form("")
        self._show_start()

    def _open_remote(self, host: str) -> None:
        if self.remote_window is not None:
            return
        self.root.withdraw()
        session = self.client_session
        if session is None:
            self.root.deiconify()
            return
        self.remote_window = RemoteWindow(
            self.root,
            session,
            host or session.host_name or "Компьютер",
            self._end_remote,
        )

    def _destroy_remote(self) -> None:
        if self.remote_window is not None:
            self.remote_window.destroy()
            self.remote_window = None

    def _show_client_after_session(self, status: str) -> None:
        self._destroy_remote()
        self.client_session = None
        self.client_events = None
        self.client_last_error = ""
        self.root.deiconify()
        self._reset_client_form(status)

    def _end_remote(self) -> None:
        session = self.client_session
        if session is not None:
            session.send_json({"type": "end_session"})
            session.close()
        self._show_client_after_session("Сеанс завершён.")

    def _handle_client_event(self, event) -> None:
        if not isinstance(event, tuple) or len(event) != 4:
            return
        tag, session, kind, payload = event
        if tag != "client_event" or session is not self.client_session:
            return

        if kind == "waiting":
            host = payload.get("host") or "компьютере"
            self.client_status_var.set(f"Ожидаем подтверждения на {host}…")
        elif kind == "accepted":
            self.client_status_var.set("Подключено")
            self._open_remote(payload.get("host", ""))
        elif kind == "error":
            self.client_last_error = payload.get("message") or "Ошибка подключения"
            self.client_status_var.set(f"Ошибка: {self.client_last_error}")
        elif kind == "ended":
            self.client_status_var.set("Сеанс завершён.")
        elif kind == "closed":
            if payload.get("accepted"):
                self._show_client_after_session("Сеанс завершён.")
            else:
                message = self.client_last_error or "Не удалось подключиться."
                self.client_session = None
                self.client_events = None
                self._reset_client_form(message)
                self.client_last_error = ""

    # ------------------------------------------------------------------
    # View switching and polling

    def _hide_all_views(self) -> None:
        for frame in (self.start_frame, self.host_frame, self.client_frame):
            frame.pack_forget()

    def _show_start(self) -> None:
        self._hide_all_views()
        self.start_frame.pack(fill="both", expand=True)
        self.current_view = "start"
        self.root.geometry("560x480")
        try:
            self.root.deiconify()
        except tk.TclError:
            pass

    def _poll(self) -> None:
        if self.closing:
            return

        host_queue = self.host_events
        if host_queue is not None:
            while self.host_events is host_queue:
                try:
                    event = host_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_host_event(event)
                except Exception as exc:
                    if self.current_view == "host":
                        self.host_status_var.set(f"Ошибка: {exc}")

        client_queue = self.client_events
        if client_queue is not None:
            while self.client_events is client_queue:
                try:
                    event = client_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_client_event(event)
                except Exception as exc:
                    if self.current_view == "client":
                        self.client_status_var.set(f"Ошибка: {exc}")

        if not self.closing:
            self.root.after(50, self._poll)

    def close(self) -> None:
        self.closing = True
        self._destroy_remote()
        if self.client_session is not None:
            self.client_session.close()
            self.client_session = None
        if self.host_server is not None:
            self.host_server.stop()
            self.host_server = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    set_dpi_awareness()
    app = PultApp()
    app.run()
