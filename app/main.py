import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
import threading
import queue
import re
import time
import checkers.tk_checker as tk_checker
import checkers.inc_acc_checker as inc_checker
import checkers.modbus_checker as modbus_checker
import checkers.slave_scanner as slave_scanner
import checkers.di15_checker as di15_checker
import logging
import os
import sys
try:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False

if getattr(sys, 'frozen', False):
    application_path = os.path.dirname(sys.executable)
    os.environ['PATH'] = application_path + os.pathsep + os.environ['PATH']

class AsyncApp:
    def __init__(self, root):
        self.root = root
        self.root.title("MEScanX")
        self.root.geometry("750x650")
        self.root.minsize(600, 500)
        self.cancel_modbus_event = threading.Event() 

        self.tab_names = {
            'tk': '📊 Проверка TK',
            'inc': '📈 Проверка INC',
            'di15': '🧩 DI15'
        }

        self.queue = queue.Queue()
        self.cancel_tk_event = threading.Event()
        self.cancel_inc_event = threading.Event()
        
        self.status_tk = None
        self.status_inc = None
        self.status_modbus = None 
        self.status_di15 = None
        self.summary_labels = {}
        self.summary_state = {}
        self.last_tk_results = []
        self.last_inc_results = []
        self.last_modbus_result = None
        self.last_modbus_results = []
        self.last_di15_results = []
        self.cancel_di15_event = threading.Event()

        style = ttk.Style()
        style.theme_use('clam')
        self.colors = {
            "running": "#2196F3",
            "success": "#4CAF50",
            "error": "#F44336",
            "idle": "#9E9E9E"
        }
        self.common_baudrates = ("9600", "19200", "38400", "57600", "115200", "230400")
        self.serial_parity_options = ("N", "E", "O", "M", "S")
        self.serial_stopbits_options = ("1", "1.5", "2")
        self.serial_bytesize_options = ("5", "6", "7", "8")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill='both', expand=True, padx=10, pady=(8, 10))

        # Кнопка справки визуально на линии вкладок (справа сверху).
        style.configure("About.TButton", padding=(8, 2))
        self.btn_about = ttk.Button(
            self.notebook,
            text="ℹ О программе",
            command=self.open_about_window,
            style="About.TButton",
            takefocus=False
        )
        self.btn_about.place(relx=1.0, x=-8, y=2, anchor='ne')
        self.btn_about.lift()

        self.setup_tk_tab()
        self.setup_inc_tab()
        self.setup_modbus_tab()
        self.setup_di15_tab()
        self.process_queue()

    def _parse_slave_input(self, slave_input: str):
        """Парсит строку вида 1,2,5-10 в список slave и список невалидных токенов."""
        text = (slave_input or "").replace(" ", "")
        if not text:
            return [], []

        slaves = set()
        invalid = []
        for token in text.split(","):
            if not token:
                continue
            if "-" in token:
                try:
                    start, end = map(int, token.split("-", 1))
                    if start > end or start < 0:
                        raise ValueError
                    slaves.update(range(start, end + 1))
                except ValueError:
                    invalid.append(token)
            else:
                try:
                    value = int(token)
                    if value < 0:
                        raise ValueError
                    slaves.add(value)
                except ValueError:
                    invalid.append(token)

        return sorted(slaves), invalid

    def _parse_cells_input(self, cells_input: str):
        """Парсит диапазон ячеек в формате '0-63' или '10'."""
        text = (cells_input or "").strip()
        if not text:
            raise ValueError
        if "-" in text:
            start_cell, end_cell = map(int, text.split("-", 1))
        else:
            start_cell = end_cell = int(text)
        if not (0 <= start_cell <= end_cell < 64):
            raise ValueError
        return start_cell, end_cell

    def _set_summary(self, tab: str, total=None, success=None, errors=None, running=None, last_run=None):
        """Обновляет карточки сводки для вкладки."""
        default_state = {"total": 0, "success": 0, "errors": 0, "running": 0, "last_run": "—"}
        state = self.summary_state.setdefault(tab, default_state.copy())

        if total is not None:
            state["total"] = total
        if success is not None:
            state["success"] = success
        if errors is not None:
            state["errors"] = errors
        if running is not None:
            state["running"] = running
        if last_run is not None:
            state["last_run"] = last_run

        labels = self.summary_labels.get(tab)
        if labels:
            labels["total"].config(text=f"Всего: {state['total']}")
            labels["success"].config(text=f"Успешно: {state['success']}")
            labels["errors"].config(text=f"Ошибки: {state['errors']}")
            labels["running"].config(text=f"В работе: {state['running']}")
            labels["last_run"].config(text=f"Последний запуск: {state['last_run']}")

    def _create_summary_panel(self, parent, tab: str):
        frame = ttk.LabelFrame(parent, text="Сводка запуска")
        frame.pack(fill='x', padx=10, pady=4)

        labels = {
            "total": ttk.Label(frame, text="Всего: 0"),
            "success": ttk.Label(frame, text="Успешно: 0", foreground=self.colors["success"]),
            "errors": ttk.Label(frame, text="Ошибки: 0", foreground=self.colors["error"]),
            "running": ttk.Label(frame, text="В работе: 0", foreground=self.colors["running"]),
            "last_run": ttk.Label(frame, text="Последний запуск: —")
        }

        for idx, key in enumerate(["total", "success", "errors", "running", "last_run"]):
            labels[key].grid(row=0, column=idx, padx=8, pady=4, sticky='w')

        self.summary_labels[tab] = labels
        self._set_summary(tab, total=0, success=0, errors=0, running=0, last_run="—")

    def _update_slave_hint(self, entry_widget, label_widget):
        text = entry_widget.get().strip()
        if not text:
            label_widget.config(text="💡 Формат: 1,2,5-10", foreground="#666")
            return
        slaves, invalid = self._parse_slave_input(text)
        if not slaves:
            label_widget.config(text="❌ Не удалось распознать ни одного Slave ID", foreground=self.colors["error"])
            return

        preview = ",".join(map(str, slaves[:8]))
        suffix = "..." if len(slaves) > 8 else ""
        if invalid:
            label_widget.config(
                text=f"⚠️ Распознано {len(slaves)}: {preview}{suffix}; пропущено: {', '.join(invalid[:2])}",
                foreground="#d9822b"
            )
        else:
            label_widget.config(text=f"✅ Распознано {len(slaves)}: {preview}{suffix}", foreground=self.colors["success"])

    def _update_cells_hint(self):
        text = self.entry_modbus_cells.get().strip()
        if not text:
            self.lbl_modbus_cells_hint.config(text="💡 Пример: 0-63 или 10", foreground="#666")
            return
        try:
            start_cell, end_cell = self._parse_cells_input(text)
            cells_count = end_cell - start_cell + 1
            expected_values = cells_count * modbus_checker.VALUES_PER_CELL
            self.lbl_modbus_cells_hint.config(
                text=f"✅ Ячеек: {cells_count}, ожидаемо значений по оси: {expected_values}",
                foreground=self.colors["success"]
            )
        except ValueError:
            self.lbl_modbus_cells_hint.config(
                text="❌ Диапазон должен быть в пределах 0-63",
                foreground=self.colors["error"]
            )

    def _parse_serial_settings(self, conn_type: str, parity_widget, stopbits_widget, bytesize_widget):
        if (conn_type or "").lower() != "com":
            return None

        parity = (parity_widget.get().strip().upper() if parity_widget else "N") or "N"
        if parity not in self.serial_parity_options:
            raise ValueError(f"Parity должен быть одним из: {', '.join(self.serial_parity_options)}")

        stopbits_raw = (stopbits_widget.get().strip() if stopbits_widget else "1") or "1"
        try:
            stopbits = float(stopbits_raw.replace(",", "."))
        except ValueError:
            raise ValueError("StopBits должен быть числом: 1, 1.5 или 2")
        if stopbits not in (1.0, 1.5, 2.0):
            raise ValueError("StopBits должен быть одним из: 1, 1.5, 2")

        bytesize_raw = (bytesize_widget.get().strip() if bytesize_widget else "8") or "8"
        try:
            bytesize = int(bytesize_raw)
        except ValueError:
            raise ValueError("ByteSize должен быть целым числом: 5, 6, 7 или 8")
        if bytesize not in (5, 6, 7, 8):
            raise ValueError("ByteSize должен быть одним из: 5, 6, 7, 8")

        return {"parity": parity, "stopbits": stopbits, "bytesize": bytesize}

    def _set_serial_widgets_state(self, widgets: list, enabled: bool):
        state = "normal" if enabled else "disabled"
        for widget in widgets:
            widget.configure(state=state)

    def _set_serial_frame_visibility(self, frame, visible: bool, before_widget=None):
        if visible:
            if str(frame.winfo_manager()) != "pack":
                kwargs = {"fill": "x", "padx": 5, "pady": 2}
                if before_widget is not None:
                    kwargs["before"] = before_widget
                frame.pack(**kwargs)
        else:
            if str(frame.winfo_manager()) == "pack":
                frame.pack_forget()

    def _copy_text_report(self, text_widget, report_name: str):
        content = text_widget.get("1.0", tk.END).strip()
        if not content:
            messagebox.showinfo("Копирование", f"Отчёт {report_name} пуст.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self.root.update_idletasks()
        messagebox.showinfo("Копирование", f"Отчёт {report_name} скопирован в буфер обмена.")

    def _clear_text_report(self, text_widget):
        text_widget.config(state='normal')
        text_widget.delete("1.0", tk.END)
        text_widget.config(state='disabled')

    def _append_text(self, text_widget, text: str):
        text_widget.config(state='normal')
        text_widget.insert(tk.END, text + "\n")
        text_widget.see(tk.END)
        text_widget.config(state='disabled')

    def _build_run_device_name(self, base_name: str, default_prefix: str, slave_ids: list[int]) -> str:
        base = (base_name or "").strip() or default_prefix
        if not slave_ids:
            return base
        if len(slave_ids) == 1:
            return f"{base}_S{slave_ids[0]}"
        return f"{base}_S{min(slave_ids)}-{max(slave_ids)}_N{len(slave_ids)}"

    def _format_slave_ranges(self, slave_ids: list[int]) -> str:
        if not slave_ids:
            return "—"
        ranges = []
        start = prev = slave_ids[0]
        for value in slave_ids[1:]:
            if value == prev + 1:
                prev = value
                continue
            ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
            start = prev = value
        ranges.append(f"{start}-{prev}" if start != prev else f"{start}")
        return ",".join(ranges)

    def _start_slave_scan(self, tab: str):
        serial_widgets = None
        if tab == "tk":
            conn_type = self.tk_conn_type.get()
            address = self.entry_tk_addr.get().strip()
            port_str = self.entry_tk_port.get().strip()
            range_text = self.entry_tk_scan_range.get().strip()
            button = self.btn_tk_scan
            log_widget = self.result_tk
            progress_label = self.lbl_progress_tk
            serial_widgets = (self.entry_tk_parity, self.entry_tk_stopbits, self.entry_tk_bytesize)
        elif tab == "inc":
            conn_type = self.inc_conn_type.get()
            address = self.entry_inc_addr.get().strip()
            port_str = self.entry_inc_port.get().strip()
            range_text = self.entry_inc_scan_range.get().strip()
            button = self.btn_inc_scan
            log_widget = self.result_inc
            progress_label = self.lbl_progress_inc
            serial_widgets = (self.entry_inc_parity, self.entry_inc_stopbits, self.entry_inc_bytesize)
        elif tab == "di15":
            conn_type = self.di15_conn_type.get()
            address = self.entry_di15_addr.get().strip()
            port_str = self.entry_di15_port.get().strip()
            range_text = self.entry_di15_scan_range.get().strip()
            button = self.btn_di15_scan
            log_widget = self.result_di15
            progress_label = self.lbl_progress_di15
            serial_widgets = (self.entry_di15_parity, self.entry_di15_stopbits, self.entry_di15_bytesize)
        else:
            conn_type = self.conn_type.get()
            address = self.entry_modbus_addr.get().strip()
            port_str = self.entry_modbus_port.get().strip()
            range_text = self.entry_modbus_scan_range.get().strip()
            button = self.btn_modbus_scan
            log_widget = self.result_modbus
            progress_label = self.lbl_progress_modbus
            serial_widgets = (self.entry_modbus_parity, self.entry_modbus_stopbits, self.entry_modbus_bytesize)

        if not address:
            messagebox.showwarning("Внимание", "Введите адрес устройства для сканирования.")
            return

        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Port/Скорость должны быть числом.")
            return

        try:
            serial_settings = self._parse_serial_settings(conn_type, *serial_widgets)
        except ValueError as exc:
            messagebox.showerror("Ошибка COM параметров", str(exc))
            return

        scan_ids, invalid = self._parse_slave_input(range_text or "1-247")
        scan_ids = [sid for sid in scan_ids if 1 <= sid <= 247]
        if not scan_ids:
            messagebox.showerror("Ошибка", "Не удалось распознать диапазон Slave для сканирования.")
            return
        if invalid:
            messagebox.showwarning("Внимание", f"Некоторые значения диапазона пропущены: {', '.join(invalid[:5])}")

        button.config(state='disabled')
        progress_label.config(text="Сканирование slave...")
        self._append_text(
            log_widget,
            f"🔎 Сканирование {conn_type.upper()}:{address}:{port} | Slave={self._format_slave_ranges(scan_ids)}"
        )

        threading.Thread(
            target=self._run_slave_scan,
            args=(tab, conn_type, address, port, scan_ids, serial_settings),
            daemon=True,
            name=f"{tab.upper()}_SCAN_Thread"
        ).start()

    def _run_slave_scan(self, tab: str, conn_type: str, address: str, port: int, scan_ids: list[int], serial_settings=None):
        try:
            def on_progress(msg, pct):
                self.queue.put(("scan_progress", tab, msg, pct))

            if tab == "di15":
                protocol = "di15"
                probe_registers = ()
                scan_timeout = 1.0
            elif tab == "modbus":
                protocol = "acc_raw"
                probe_registers = ()
                scan_timeout = 1.0
            elif tab == "inc":
                # Для INC используем ту же raw-логику, что и для ACC (Function 203),
                # т.к. на вашей линии этот способ сканирования работает стабильнее.
                protocol = "acc_raw"
                probe_registers = ()
                scan_timeout = 1.0
            elif tab == "tk":
                # TK обычно доступен через служебные регистры статуса/типа/кол-ва датчиков.
                protocol = "modbus"
                probe_registers = (0x1000, 0x1002, 0x1004)
                scan_timeout = 2.0
            else:
                protocol = "modbus"
                probe_registers = (0x0000, 0x0001, 0x001B)
                scan_timeout = 2.0
            result = slave_scanner.scan_slave_availability(
                connection_type=conn_type,
                address=address,
                port=port,
                slave_ids=scan_ids,
                protocol=protocol,
                probe_registers=probe_registers,
                timeout=scan_timeout,
                serial_settings=serial_settings,
                progress_callback=on_progress,
            )
            self.queue.put(("scan_result", tab, result))
        except Exception as e:
            self.queue.put(("scan_result", tab, {"success": False, "error": str(e), "occupied": [], "free": []}))
        finally:
            self.queue.put(("scan_done", tab))

    def _autofit_sheet(self, sheet, min_width: int = 10, max_width: int = 100):
        for column_cells in sheet.columns:
            try:
                max_len = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column_cells)
            except ValueError:
                max_len = min_width
            width = min(max(max_len + 2, min_width), max_width)
            sheet.column_dimensions[get_column_letter(column_cells[0].column)].width = width

    def _build_base_export_workbook(self, tree, text_widget=None):
        columns = list(tree["columns"])
        headers = [tree.heading(col).get("text", col) for col in columns]
        rows = [tree.item(item_id, "values") for item_id in tree.get_children()]

        log_text = ""
        if text_widget is not None:
            log_text = text_widget.get("1.0", tk.END).strip()

        workbook = Workbook()
        summary_sheet = workbook.active
        summary_sheet.title = "Сводка"

        if headers:
            summary_sheet.append(headers)
            for cell in summary_sheet[1]:
                cell.font = Font(bold=True)
        for row in rows:
            summary_sheet.append(list(row))
        self._autofit_sheet(summary_sheet, max_width=60)

        if log_text:
            log_sheet = workbook.create_sheet("Лог")
            log_sheet["A1"] = "Подробный лог"
            log_sheet["A1"].font = Font(bold=True)
            for line_idx, line in enumerate(log_text.splitlines(), start=2):
                log_sheet.cell(row=line_idx, column=1, value=line)
            self._autofit_sheet(log_sheet, max_width=120)

        return workbook, rows, log_text

    def _select_export_path(self, report_name: str):
        default_name = f"{report_name}_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
        return filedialog.asksaveasfilename(
            title=f"Сохранить отчёт {report_name}",
            defaultextension=".xlsx",
            initialfile=default_name,
            filetypes=[("Excel Workbook", "*.xlsx")]
        )

    def _export_tree_to_excel(self, tree, report_name: str, text_widget=None):
        """Экспортирует сводную таблицу и лог в Excel."""
        if not OPENPYXL_AVAILABLE:
            messagebox.showerror(
                "Экспорт недоступен",
                "Модуль openpyxl не установлен. Установите зависимость и перезапустите приложение."
            )
            return

        workbook, rows, log_text = self._build_base_export_workbook(tree, text_widget)

        if not rows and not log_text:
            messagebox.showinfo("Экспорт", f"Нет данных для экспорта ({report_name}).")
            return

        file_path = self._select_export_path(report_name)
        if not file_path:
            return

        try:
            workbook.save(file_path)
            messagebox.showinfo("Экспорт", f"Отчёт сохранён:\n{file_path}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить Excel:\n{e}")

    def _export_tk_excel(self):
        if not OPENPYXL_AVAILABLE:
            self._export_tree_to_excel(self.tree_tk, "TK", self.result_tk)
            return
        if not self.last_tk_results:
            self._export_tree_to_excel(self.tree_tk, "TK", self.result_tk)
            return
        try:
            workbook, _, _ = self._build_base_export_workbook(self.tree_tk, self.result_tk)

            details = workbook.create_sheet("TK_Устройства")
            details_headers = ["Device", "Connection", "Slave", "Success", "Status", "SensorCount", "Time", "Error"]
            details.append(details_headers)
            for cell in details[1]:
                cell.font = Font(bold=True)

            sensors_sheet = workbook.create_sheet("TK_Датчики")
            sensors_headers = ["Device", "Slave", "Sensor", "Value"]
            sensors_sheet.append(sensors_headers)
            for cell in sensors_sheet[1]:
                cell.font = Font(bold=True)

            errors_sheet = workbook.create_sheet("TK_Ошибки")
            errors_headers = ["Device", "Slave", "Error"]
            errors_sheet.append(errors_headers)
            for cell in errors_sheet[1]:
                cell.font = Font(bold=True)

            for res in self.last_tk_results:
                device = res.get("Device") or res.get("device") or "Unknown"
                slave = self._extract_slave_from_name(device)
                ts = res.get("Time")
                details.append([
                    device,
                    res.get("Connection", res.get("IP", "—")),
                    slave,
                    "yes" if res.get("success") else "no",
                    res.get("Status", "—"),
                    res.get("SensorCount", 0),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "—",
                    res.get("error", "")
                ])

                sensors = res.get("Sensors", {}) if isinstance(res.get("Sensors"), dict) else {}
                for sensor_name, sensor_value in sensors.items():
                    sensors_sheet.append([device, slave, sensor_name, sensor_value])

                if res.get("error"):
                    errors_sheet.append([device, slave, res.get("error")])

            self._autofit_sheet(details, max_width=80)
            self._autofit_sheet(sensors_sheet, max_width=80)
            self._autofit_sheet(errors_sheet, max_width=120)

            file_path = self._select_export_path("TK_Detailed")
            if not file_path:
                return
            workbook.save(file_path)
            messagebox.showinfo("Экспорт", f"Подробный отчёт TK сохранён:\n{file_path}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить подробный отчёт TK:\n{e}")

    def _export_inc_excel(self):
        if not OPENPYXL_AVAILABLE:
            self._export_tree_to_excel(self.tree_inc, "INC", self.result_inc)
            return
        if not self.last_inc_results:
            self._export_tree_to_excel(self.tree_inc, "INC", self.result_inc)
            return
        try:
            workbook, _, _ = self._build_base_export_workbook(self.tree_inc, self.result_inc)

            details = workbook.create_sheet("INC_Устройства")
            headers = [
                "Device", "Connection", "Slave", "DeviceSI", "Success",
                "RawX", "RawY", "RotX", "RotY", "MeasureX", "MeasureY",
                "Angle", "Time", "Error"
            ]
            details.append(headers)
            for cell in details[1]:
                cell.font = Font(bold=True)

            for res in self.last_inc_results:
                raw = res.get("raw", {}) if isinstance(res.get("raw"), dict) else {}
                rot = res.get("rotated", {}) if isinstance(res.get("rotated"), dict) else {}
                measure = res.get("measure", {}) if isinstance(res.get("measure"), dict) else {}
                ts = res.get("timestamp")
                details.append([
                    res.get("device", "Unknown"),
                    f"{str(res.get('connection_type', 'tcp')).upper()}:{res.get('ip', '—')}",
                    res.get("slave", "—"),
                    res.get("device_si", "—") if res.get("device_si") is not None else "—",
                    "yes" if res.get("success") else "no",
                    raw.get("x", "—"),
                    raw.get("y", "—"),
                    rot.get("x", "—"),
                    rot.get("y", "—"),
                    measure.get("x", "—"),
                    measure.get("y", "—"),
                    res.get("angle", 0),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "—",
                    res.get("error", "")
                ])

            self._autofit_sheet(details, max_width=80)
            file_path = self._select_export_path("INC_Detailed")
            if not file_path:
                return
            workbook.save(file_path)
            messagebox.showinfo("Экспорт", f"Подробный отчёт INC сохранён:\n{file_path}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить подробный отчёт INC:\n{e}")

    def _export_modbus_excel(self):
        if not OPENPYXL_AVAILABLE:
            self._export_tree_to_excel(self.tree_modbus, "Modbus", self.result_modbus)
            return
        results = []
        if isinstance(getattr(self, "last_modbus_results", None), list):
            results = [item for item in self.last_modbus_results if isinstance(item, dict)]
        if not results and isinstance(self.last_modbus_result, dict):
            results = [self.last_modbus_result]
        if not results:
            self._export_tree_to_excel(self.tree_modbus, "Modbus", self.result_modbus)
            return
        try:
            workbook, _, _ = self._build_base_export_workbook(self.tree_modbus, self.result_modbus)

            details = workbook.create_sheet("Modbus_Детали")
            details_headers = [
                "Device", "Connection", "Slave", "DeviceSI", "Success",
                "StartCell", "EndCell", "ExpectedValues",
                "ReadX", "ReadY", "X_min", "X_max", "X_avg", "Y_min", "Y_max", "Y_avg",
                "AvgCellMs", "MaxCellMs", "SlowCellsCount", "SlowThresholdMs",
                "Timestamp"
            ]
            details.append(details_headers)
            for cell in details[1]:
                cell.font = Font(bold=True)
            for result in results:
                stats = result.get("statistics", {}) if isinstance(result.get("statistics"), dict) else {}
                x_stats = stats.get("x", {}) if isinstance(stats.get("x"), dict) else {}
                y_stats = stats.get("y", {}) if isinstance(stats.get("y"), dict) else {}
                read_range = result.get("read_range", {}) if isinstance(result.get("read_range"), dict) else {}
                timing = result.get("timing", {}) if isinstance(result.get("timing"), dict) else {}
                details.append([
                    result.get("device", "Unknown"),
                    result.get("connection", "—"),
                    result.get("slave", "—"),
                    result.get("device_si", "—") if result.get("device_si") is not None else "—",
                    "yes" if result.get("success") else "no",
                    read_range.get("start_cell", "—"),
                    read_range.get("end_cell", "—"),
                    result.get("expected_values", "—"),
                    x_stats.get("count", 0),
                    y_stats.get("count", 0),
                    x_stats.get("min", "—"),
                    x_stats.get("max", "—"),
                    x_stats.get("avg", "—"),
                    y_stats.get("min", "—"),
                    y_stats.get("max", "—"),
                    y_stats.get("avg", "—"),
                    timing.get("avg_ms", "—"),
                    timing.get("max_ms", "—"),
                    len(result.get("slow_cells", [])) if isinstance(result.get("slow_cells"), list) else "—",
                    timing.get("threshold_ms", "—"),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(result.get("timestamp", time.time())))
                ])
            self._autofit_sheet(details, max_width=80)

            errors_sheet = workbook.create_sheet("Modbus_Ошибки")
            errors_sheet.append(["Slave", "Error"])
            errors_sheet["A1"].font = Font(bold=True)
            errors_sheet["B1"].font = Font(bold=True)
            for result in results:
                slave = result.get("slave", "—")
                errors = result.get("errors", [])
                if isinstance(errors, list) and errors:
                    for err in errors:
                        errors_sheet.append([slave, err])
                    continue
                if result.get("error"):
                    errors_sheet.append([slave, result.get("error")])
            self._autofit_sheet(errors_sheet, max_width=120)

            values_sheet = workbook.create_sheet("Modbus_Значения")
            values_sheet.append(["Slave", "Index", "X", "Y"])
            for cell in values_sheet[1]:
                cell.font = Font(bold=True)
            for result in results:
                raw_values = result.get("raw_values", {}) if isinstance(result.get("raw_values"), dict) else {}
                x_vals = raw_values.get("x", []) if isinstance(raw_values.get("x"), list) else []
                y_vals = raw_values.get("y", []) if isinstance(raw_values.get("y"), list) else []
                max_len = max(len(x_vals), len(y_vals))
                for idx in range(max_len):
                    x_val = x_vals[idx] if idx < len(x_vals) else None
                    y_val = y_vals[idx] if idx < len(y_vals) else None
                    values_sheet.append([result.get("slave", "—"), idx, x_val, y_val])
            self._autofit_sheet(values_sheet, max_width=30)

            timings_sheet = workbook.create_sheet("Modbus_Тайминги")
            timings_sheet.append(["Slave", "Cell", "DurationMs", "IsSlow", "Status"])
            for cell in timings_sheet[1]:
                cell.font = Font(bold=True)
            for result in results:
                timing = result.get("timing", {}) if isinstance(result.get("timing"), dict) else {}
                slow_threshold = timing.get("threshold_ms", modbus_checker.DEFAULT_SLOW_CELL_MS)
                for entry in result.get("cell_timings", []):
                    if not isinstance(entry, dict):
                        continue
                    elapsed_ms = entry.get("elapsed_ms", "—")
                    is_slow = "no"
                    if isinstance(elapsed_ms, (int, float)):
                        is_slow = "yes" if elapsed_ms >= slow_threshold else "no"
                    timings_sheet.append([
                        result.get("slave", "—"),
                        entry.get("cell", "—"),
                        elapsed_ms,
                        is_slow,
                        entry.get("status", "")
                    ])
            self._autofit_sheet(timings_sheet, max_width=40)

            file_path = self._select_export_path("Modbus_Detailed")
            if not file_path:
                return
            workbook.save(file_path)
            messagebox.showinfo("Экспорт", f"Подробный отчёт Modbus сохранён:\n{file_path}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить подробный отчёт Modbus:\n{e}")

    def _export_di15_excel(self):
        if not OPENPYXL_AVAILABLE:
            self._export_tree_to_excel(self.tree_di15, "DI15", self.result_di15)
            return
        if not self.last_di15_results:
            self._export_tree_to_excel(self.tree_di15, "DI15", self.result_di15)
            return
        try:
            workbook, _, _ = self._build_base_export_workbook(self.tree_di15, self.result_di15)

            details = workbook.create_sheet("DI15_Устройства")
            headers = [
                "Device", "Connection", "Slave", "Success",
                "RawX", "RawY", "RotX", "RotY", "MeasureX", "MeasureY",
                "Angle", "Time", "Error"
            ]
            details.append(headers)
            for cell in details[1]:
                cell.font = Font(bold=True)

            for res in self.last_di15_results:
                timestamp = res.get("timestamp")
                raw = res.get("raw", {}) if isinstance(res.get("raw"), dict) else {}
                rot = res.get("rotated", {}) if isinstance(res.get("rotated"), dict) else {}
                measure = res.get("measure", {}) if isinstance(res.get("measure"), dict) else {}
                details.append([
                    res.get("device", "Unknown"),
                    f"{str(res.get('connection_type', 'tcp')).upper()}:{res.get('ip', '—')}",
                    res.get("slave", "—"),
                    "yes" if res.get("success") else "no",
                    raw.get("x", "—"),
                    raw.get("y", "—"),
                    rot.get("x", "—"),
                    rot.get("y", "—"),
                    measure.get("x", "—"),
                    measure.get("y", "—"),
                    res.get("angle", 0),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(timestamp)) if timestamp else "—",
                    res.get("error", "")
                ])

            self._autofit_sheet(details, max_width=100)
            file_path = self._select_export_path("DI15_Detailed")
            if not file_path:
                return
            workbook.save(file_path)
            messagebox.showinfo("Экспорт", f"Подробный отчёт DI15 сохранён:\n{file_path}")
        except Exception as e:
            messagebox.showerror("Ошибка экспорта", f"Не удалось сохранить подробный отчёт DI15:\n{e}")

    def _clear_tree(self, tree):
        for item in tree.get_children():
            tree.delete(item)

    def _extract_slave_from_name(self, name: str) -> str:
        match = re.search(r"Slave=(\d+)", name or "")
        return match.group(1) if match else "—"

    def _populate_tk_tree(self, results):
        self._clear_tree(self.tree_tk)
        for res in results:
            success = bool(res.get("success"))
            device_name = res.get("Device") or res.get("device") or "Unknown"
            connection = res.get("Connection") or res.get("IP") or "—"
            sensors = res.get("Sensors", {})
            error_text = res.get("error", "")
            event_time = res.get("Time")
            display_time = time.strftime("%H:%M:%S", time.localtime(event_time)) if event_time else "—"
            self.tree_tk.insert(
                "",
                tk.END,
                values=(
                    self._extract_slave_from_name(device_name),
                    connection,
                    "✅" if success else "❌",
                    len(sensors) if isinstance(sensors, dict) else 0,
                    error_text if error_text else "—",
                    display_time
                )
            )

    def _populate_inc_tree(self, results):
        self._clear_tree(self.tree_inc)
        for res in results:
            success = bool(res.get("success"))
            measure = res.get("measure", {})
            connection = f"{(res.get('connection_type') or 'tcp').upper()}:{res.get('ip', '—')}"
            self.tree_inc.insert(
                "",
                tk.END,
                values=(
                    res.get("slave", "—"),
                    res.get("device_si", "—") if res.get("device_si") is not None else "—",
                    connection,
                    "✅" if success else "❌",
                    measure.get("x", "—"),
                    measure.get("y", "—"),
                    res.get("error", "—"),
                    time.strftime("%H:%M:%S", time.localtime(res.get("timestamp", time.time())))
                )
            )

    def _populate_modbus_tree(self, result):
        self._clear_tree(self.tree_modbus)
        results = result if isinstance(result, list) else [result]
        for item in results:
            if not isinstance(item, dict):
                continue
            stats = item.get("statistics", {})
            x_count = stats.get("x", {}).get("count", 0) if isinstance(stats.get("x"), dict) else 0
            self.tree_modbus.insert(
                "",
                tk.END,
                values=(
                    item.get("slave", "—"),
                    item.get("device_si", "—") if item.get("device_si") is not None else "—",
                    "✅" if item.get("success") else "❌",
                    x_count,
                    len(item.get("errors", [])),
                    time.strftime("%H:%M:%S", time.localtime(item.get("timestamp", time.time())))
                )
            )

    def _populate_di15_tree(self, results):
        self._clear_tree(self.tree_di15)
        if not isinstance(results, list):
            return
        for res in results:
            if not isinstance(res, dict):
                continue
            connection = f"{str(res.get('connection_type', 'tcp')).upper()}:{res.get('address', '—')}:{res.get('port', '—')}"
            self.tree_di15.insert(
                "",
                tk.END,
                values=(
                    res.get("slave", "—"),
                    connection,
                    "✅" if res.get("success") else "❌",
                    res.get("measure", {}).get("x", "—") if isinstance(res.get("measure"), dict) else "—",
                    res.get("measure", {}).get("y", "—") if isinstance(res.get("measure"), dict) else "—",
                    res.get("error", "—"),
                    time.strftime("%H:%M:%S", time.localtime(res.get("timestamp", time.time())))
                )
            )

    # ==================== ОКНО "О ПРОГРАММЕ" ====================
    def open_about_window(self):
        """Открывает отдельное окно-справку (кнопка справа сверху)."""
        existing = getattr(self, "_about_window", None)
        if existing and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return

        about_win = tk.Toplevel(self.root)
        about_win.title("О программе")
        about_win.geometry("760x560")
        about_win.minsize(600, 420)
        about_win.transient(self.root)
        self._about_window = about_win

        title = ttk.Label(
            about_win,
            text="MEScanX",
            font=("Segoe UI", 12, "bold")
        )
        title.pack(anchor='w', padx=12, pady=(10, 4))

        info = scrolledtext.ScrolledText(about_win, height=22, font=("Consolas", 10), wrap='word')
        info.pack(fill='both', expand=True, padx=12, pady=6)

        help_text = (
            "Назначение:\n"
            "  Приложение предназначено для ручной проверки устройств по Modbus.\n"
            "  Опрос выполняется по параметрам, которые оператор вводит в интерфейсе.\n\n"
            "Вкладки:\n"
            "  1) Проверка TK\n"
            "     - чтение статуса и датчиков температуры;\n"
            "     - поддержка списка Slave ID (например: 1,2,5-10);\n"
            "     - сканирование занятых/свободных Slave.\n\n"
            "  2) Проверка INC\n"
            "     - чтение X/Y из 4 регистров;\n"
            "     - поддержка нескольких Slave ID;\n"
            "     - сканирование занятых/свободных Slave.\n\n"
            "  3) Проверка DI15\n"
            "     - бинарный DI15-протокол (запросы code=1/code=2 для X/Y);\n"
            "     - поддержка TCP и COM;\n"
            "     - мульти-Slave, таблица, прогресс и экспорт.\n\n"
            "  4) ACC\n"
            "     - raw-опрос по TCP или COM;\n"
            "     - диапазон ячеек 0-63;\n"
            "     - вывод статистики, ошибок и таймингов по ячейкам;\n"
            "     - сканирование занятых/свободных Slave.\n\n"
            "Как пользоваться:\n"
            "  - заполните IP/Port (или COM/baudrate);\n"
            "  - введите Slave ID (формат: 1,2,5-10);\n"
            "  - нажмите кнопку запуска и дождитесь завершения.\n\n"
            "COM-параметры порта:\n"
            "  - Baudrate: скорость обмена (бит/с), например 9600/115200;\n"
            "  - Parity: контроль чётности:\n"
            "      N = None (без бита чётности)\n"
            "      E = Even (чётная)\n"
            "      O = Odd (нечётная)\n"
            "      M = Mark (бит чётности всегда 1)\n"
            "      S = Space (бит чётности всегда 0)\n"
            "  - StopBits: стоп-биты (1 / 1.5 / 2);\n"
            "  - ByteSize: число информационных бит (5 / 6 / 7 / 8).\n"
            "  Для большинства Modbus RTU устройств обычно используют 8N1.\n\n"
            "Подсказки:\n"
            "  - ✅: данные получены корректно;\n"
            "  - ⚠️: частичные данные или предупреждение;\n"
            "  - ❌: ошибка подключения/чтения.\n\n"
            "Полезно:\n"
            "  - таблица показывает краткую сводку по устройствам;\n"
            "  - кнопка \"Копировать отчёт\" копирует подробный лог в буфер;\n"
            "  - кнопка \"Экспорт Excel\" сохраняет сводку и детальные листы.\n"
        )
        info.insert(tk.END, help_text)
        info.config(state='disabled')

        actions = ttk.Frame(about_win)
        actions.pack(fill='x', padx=12, pady=(0, 10))
        ttk.Button(
            actions,
            text="📋 Копировать справку",
            command=lambda: self._copy_text_report(info, "О программе")
        ).pack(side='left')

    # ==================== ВКЛАДКА TK ====================
    def setup_tk_tab(self):
        frame = ttk.Frame(self.notebook)
        self.frame_tk = frame
        self.notebook.add(frame, text='📋 Проверка TK')

        # Выбор типа подключения
        conn_frame = ttk.LabelFrame(frame, text="Тип подключения")
        conn_frame.pack(fill='x', padx=10, pady=5)

        self.tk_conn_type = tk.StringVar(value="tcp")
        ttk.Radiobutton(
            conn_frame,
            text="🌐 TCP/IP",
            variable=self.tk_conn_type,
            value="tcp",
            command=self._toggle_tk_fields
        ).pack(side='left', padx=20)
        ttk.Radiobutton(
            conn_frame,
            text="🔌 COM-порт",
            variable=self.tk_conn_type,
            value="com",
            command=self._toggle_tk_fields
        ).pack(side='left', padx=20)

        # Панель параметров подключения
        params_frame = ttk.LabelFrame(frame, text="Параметры подключения")
        params_frame.pack(fill='x', padx=10, pady=5)

        # Адрес и порт/скорость
        addr_frame = ttk.Frame(params_frame)
        addr_frame.pack(fill='x', padx=5, pady=2)
        self.lbl_tk_addr = ttk.Label(addr_frame, text="IP адрес:", width=12)
        self.lbl_tk_addr.pack(side='left')
        self.entry_tk_addr = ttk.Entry(addr_frame, width=20)
        self.entry_tk_addr.pack(side='left', padx=5)
        self.entry_tk_addr.insert(0, "127.0.0.1")

        self.lbl_tk_port = ttk.Label(addr_frame, text="Port:", width=12)
        self.lbl_tk_port.pack(side='left', padx=(15, 0))
        self.entry_tk_port = ttk.Entry(addr_frame, width=10)
        self.entry_tk_port.pack(side='left', padx=5)
        self.entry_tk_port.insert(0, "502")

        tk_serial_frame = ttk.Frame(params_frame)
        tk_serial_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(tk_serial_frame, text="Parity:", width=12).pack(side='left')
        self.entry_tk_parity = ttk.Combobox(tk_serial_frame, width=6, state="normal", values=self.serial_parity_options)
        self.entry_tk_parity.pack(side='left', padx=5)
        self.entry_tk_parity.set("N")
        ttk.Label(tk_serial_frame, text="StopBits:", width=10).pack(side='left', padx=(10, 0))
        self.entry_tk_stopbits = ttk.Combobox(tk_serial_frame, width=6, state="normal", values=self.serial_stopbits_options)
        self.entry_tk_stopbits.pack(side='left', padx=5)
        self.entry_tk_stopbits.set("1")
        ttk.Label(tk_serial_frame, text="ByteSize:", width=9).pack(side='left', padx=(10, 0))
        self.entry_tk_bytesize = ttk.Combobox(tk_serial_frame, width=6, state="normal", values=self.serial_bytesize_options)
        self.entry_tk_bytesize.pack(side='left', padx=5)
        self.entry_tk_bytesize.set("8")
        self.tk_serial_frame = tk_serial_frame

        # Slave ID 
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        self.tk_slave_frame = slave_frame
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_tk_slave = ttk.Entry(slave_frame, width=30)
        self.entry_tk_slave.pack(side='left', padx=5)
        self.entry_tk_slave.insert(0, "1,2,3") 
        
        # Подсказка под полем
        self.lbl_tk_slave_hint = ttk.Label(slave_frame, text="💡 Формат: 1,2,5-10,15", font=("Segoe UI", 8), foreground="#666")
        self.lbl_tk_slave_hint.pack(side='left', padx=(10, 0))
        self.entry_tk_slave.bind("<KeyRelease>", lambda _e: self._update_slave_hint(self.entry_tk_slave, self.lbl_tk_slave_hint))

        # Имя устройства (опционально)
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_tk_name = ttk.Entry(name_frame, width=20)
        self.entry_tk_name.pack(side='left', padx=5)
        self.entry_tk_name.insert(0, "TK_Line")

        # Сканирование slave
        scan_frame = ttk.Frame(params_frame)
        scan_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(scan_frame, text="Scan slave:", width=12).pack(side='left')
        self.entry_tk_scan_range = ttk.Entry(scan_frame, width=20)
        self.entry_tk_scan_range.pack(side='left', padx=5)
        self.entry_tk_scan_range.insert(0, "1-32")
        self.btn_tk_scan = ttk.Button(
            scan_frame,
            text="🔎 Сканировать",
            command=lambda: self._start_slave_scan("tk")
        )
        self.btn_tk_scan.pack(side='left', padx=5)
        ttk.Label(
            scan_frame,
            text="Покажет занятые и свободные slave",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))

        # Кнопка запуска и статус
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_tk = ttk.Button(control_frame, text="🔍 Запустить проверку TK", 
                                command=self.start_tk_check)
        self.btn_tk.pack(side='left', padx=5)

        self.btn_tk_copy = ttk.Button(
            control_frame,
            text="📋 Копировать отчёт",
            command=lambda: self._copy_text_report(self.result_tk, "TK")
        )
        self.btn_tk_copy.pack(side='left', padx=5)
        self.btn_tk_clear = ttk.Button(
            control_frame,
            text="🧹 Очистить лог",
            command=lambda: self._clear_text_report(self.result_tk)
        )
        self.btn_tk_clear.pack(side='left', padx=5)
        self.btn_tk_export = ttk.Button(
            control_frame,
            text="📊 Экспорт Excel",
            command=self._export_tk_excel
        )
        self.btn_tk_export.pack(side='left', padx=5)
        
        self.status_lbl_tk = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_tk.pack(side='left', padx=10)

        # Прогресс
        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_tk = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_tk.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_tk = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_tk.pack(side='left')

        self._create_summary_panel(frame, "tk")

        # Результаты (таблица + лог)
        table_frame = ttk.LabelFrame(frame, text="Сводка по устройствам")
        table_frame.pack(fill='x', padx=10, pady=5)
        self.tree_tk = ttk.Treeview(
            table_frame,
            columns=("slave", "connection", "status", "sensors", "errors", "time"),
            show="headings",
            height=6
        )
        for col, title, width in [
            ("slave", "Slave", 80),
            ("connection", "Подключение", 170),
            ("status", "Статус", 80),
            ("sensors", "Датчики", 90),
            ("errors", "Ошибка", 280),
            ("time", "Время", 100),
        ]:
            self.tree_tk.heading(col, text=title)
            self.tree_tk.column(col, width=width, anchor='center')
        self.tree_tk.pack(fill='x', padx=5, pady=5)

        self.result_tk = scrolledtext.ScrolledText(frame, height=10, font=("Consolas", 9))
        self.result_tk.pack(fill='both', expand=True, padx=10, pady=(0, 5))
        self.result_tk.config(state='disabled')

        self._update_slave_hint(self.entry_tk_slave, self.lbl_tk_slave_hint)
        self._toggle_tk_fields()
        self._update_status_indicator('tk', 'idle')

    # ==================== ВКЛАДКА INC ====================
    def setup_inc_tab(self):
        frame = ttk.Frame(self.notebook)
        self.frame_inc = frame
        self.notebook.add(frame, text='📋 Проверка INC')

        # Выбор типа подключения
        conn_frame = ttk.LabelFrame(frame, text="Тип подключения")
        conn_frame.pack(fill='x', padx=10, pady=5)

        self.inc_conn_type = tk.StringVar(value="tcp")
        ttk.Radiobutton(
            conn_frame,
            text="🌐 TCP/IP",
            variable=self.inc_conn_type,
            value="tcp",
            command=self._toggle_inc_fields
        ).pack(side='left', padx=20)
        ttk.Radiobutton(
            conn_frame,
            text="🔌 COM-порт",
            variable=self.inc_conn_type,
            value="com",
            command=self._toggle_inc_fields
        ).pack(side='left', padx=20)

        # Панель параметров
        params_frame = ttk.LabelFrame(frame, text="Параметры подключения")
        params_frame.pack(fill='x', padx=10, pady=5)

        # Адрес и порт/скорость
        addr_frame = ttk.Frame(params_frame)
        addr_frame.pack(fill='x', padx=5, pady=2)
        self.lbl_inc_addr = ttk.Label(addr_frame, text="IP адрес:", width=12)
        self.lbl_inc_addr.pack(side='left')
        self.entry_inc_addr = ttk.Entry(addr_frame, width=20)
        self.entry_inc_addr.pack(side='left', padx=5)
        self.entry_inc_addr.insert(0, "127.0.0.1")

        self.lbl_inc_port = ttk.Label(addr_frame, text="Port:", width=12)
        self.lbl_inc_port.pack(side='left', padx=(15, 0))
        self.entry_inc_port = ttk.Combobox(addr_frame, width=10, state="normal")
        self.entry_inc_port.pack(side='left', padx=5)
        self.entry_inc_port.insert(0, "8081")
        self._inc_conn_defaults = {
            "tcp": {"addr": "127.0.0.1", "port": "8081"},
            "com": {"addr": "COM3", "port": "115200"},
        }
        self._inc_conn_values = {
            mode: values.copy() for mode, values in self._inc_conn_defaults.items()
        }
        self._inc_mode_applied = None

        inc_serial_frame = ttk.Frame(params_frame)
        inc_serial_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(inc_serial_frame, text="Parity:", width=12).pack(side='left')
        self.entry_inc_parity = ttk.Combobox(inc_serial_frame, width=6, state="normal", values=self.serial_parity_options)
        self.entry_inc_parity.pack(side='left', padx=5)
        self.entry_inc_parity.set("N")
        ttk.Label(inc_serial_frame, text="StopBits:", width=10).pack(side='left', padx=(10, 0))
        self.entry_inc_stopbits = ttk.Combobox(inc_serial_frame, width=6, state="normal", values=self.serial_stopbits_options)
        self.entry_inc_stopbits.pack(side='left', padx=5)
        self.entry_inc_stopbits.set("1")
        ttk.Label(inc_serial_frame, text="ByteSize:", width=9).pack(side='left', padx=(10, 0))
        self.entry_inc_bytesize = ttk.Combobox(inc_serial_frame, width=6, state="normal", values=self.serial_bytesize_options)
        self.entry_inc_bytesize.pack(side='left', padx=5)
        self.entry_inc_bytesize.set("8")
        self.inc_serial_frame = inc_serial_frame

        # Slave ID с поддержкой диапазонов
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        self.inc_slave_frame = slave_frame
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_inc_slave = ttk.Entry(slave_frame, width=30)
        self.entry_inc_slave.pack(side='left', padx=5)
        self.entry_inc_slave.insert(0, "1,2,3")
        self.lbl_inc_slave_hint = ttk.Label(slave_frame, text="💡 Формат: 1,2,5-10", font=("Segoe UI", 8), foreground="#666")
        self.lbl_inc_slave_hint.pack(side='left', padx=(10, 0))
        self.entry_inc_slave.bind("<KeyRelease>", lambda _e: self._update_slave_hint(self.entry_inc_slave, self.lbl_inc_slave_hint))

        # Имя устройства
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_inc_name = ttk.Entry(name_frame, width=20)
        self.entry_inc_name.pack(side='left', padx=5)
        self.entry_inc_name.insert(0, "INC_Line")
        ttk.Label(
            name_frame,
            text="COM скорость: можно выбрать из списка или ввести вручную",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))

        # Сканирование slave
        scan_frame = ttk.Frame(params_frame)
        scan_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(scan_frame, text="Scan slave:", width=12).pack(side='left')
        self.entry_inc_scan_range = ttk.Entry(scan_frame, width=20)
        self.entry_inc_scan_range.pack(side='left', padx=5)
        self.entry_inc_scan_range.insert(0, "1-32")
        self.btn_inc_scan = ttk.Button(
            scan_frame,
            text="🔎 Сканировать",
            command=lambda: self._start_slave_scan("inc")
        )
        self.btn_inc_scan.pack(side='left', padx=5)
        ttk.Label(
            scan_frame,
            text="Покажет занятые и свободные slave",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))

        # Кнопка и статус
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_inc = ttk.Button(control_frame, text="🔍 Запустить опрос", 
                                 command=self.start_inc_check)
        self.btn_inc.pack(side='left', padx=5)

        self.btn_inc_copy = ttk.Button(
            control_frame,
            text="📋 Копировать отчёт",
            command=lambda: self._copy_text_report(self.result_inc, "INC")
        )
        self.btn_inc_copy.pack(side='left', padx=5)
        self.btn_inc_clear = ttk.Button(
            control_frame,
            text="🧹 Очистить лог",
            command=lambda: self._clear_text_report(self.result_inc)
        )
        self.btn_inc_clear.pack(side='left', padx=5)
        self.btn_inc_export = ttk.Button(
            control_frame,
            text="📊 Экспорт Excel",
            command=self._export_inc_excel
        )
        self.btn_inc_export.pack(side='left', padx=5)
        
        self.status_lbl_inc = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_inc.pack(side='left', padx=10)

        # Прогресс
        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_inc = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_inc.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_inc = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_inc.pack(side='left')

        self._create_summary_panel(frame, "inc")

        # Результаты (таблица + лог)
        table_frame = ttk.LabelFrame(frame, text="Сводка по устройствам")
        table_frame.pack(fill='x', padx=10, pady=5)
        self.tree_inc = ttk.Treeview(
            table_frame,
            columns=("slave", "device_si", "connection", "status", "x", "y", "error", "time"),
            show="headings",
            height=6
        )
        for col, title, width in [
            ("slave", "Slave", 80),
            ("device_si", "Номер СИ", 100),
            ("connection", "Подключение", 170),
            ("status", "Статус", 80),
            ("x", "X", 90),
            ("y", "Y", 90),
            ("error", "Ошибка", 250),
            ("time", "Время", 100),
        ]:
            self.tree_inc.heading(col, text=title)
            self.tree_inc.column(col, width=width, anchor='center')
        self.tree_inc.pack(fill='x', padx=5, pady=5)

        self.result_inc = scrolledtext.ScrolledText(frame, height=10, font=("Consolas", 9))
        self.result_inc.pack(fill='both', expand=True, padx=10, pady=(0, 5))
        self.result_inc.config(state='disabled')

        self._update_slave_hint(self.entry_inc_slave, self.lbl_inc_slave_hint)
        self._toggle_inc_fields()
        self._update_status_indicator('inc', 'idle')

    def _toggle_tk_fields(self):
        """Переключает подписи полей TK для TCP/COM."""
        conn = self.tk_conn_type.get()
        if conn == "tcp":
            self.lbl_tk_addr.config(text="IP адрес:")
            self.lbl_tk_port.config(text="Port:")
            self.entry_tk_addr.delete(0, tk.END)
            self.entry_tk_addr.insert(0, "127.0.0.1")
            self.entry_tk_port.delete(0, tk.END)
            self.entry_tk_port.insert(0, "502")
        else:
            self.lbl_tk_addr.config(text="COM-порт:")
            self.lbl_tk_port.config(text="Скорость:")
            self.entry_tk_addr.delete(0, tk.END)
            self.entry_tk_addr.insert(0, "COM3")
            self.entry_tk_port.delete(0, tk.END)
            self.entry_tk_port.insert(0, "115200")
        self._set_serial_widgets_state(
            [self.entry_tk_parity, self.entry_tk_stopbits, self.entry_tk_bytesize],
            enabled=(conn == "com")
        )
        self._set_serial_frame_visibility(self.tk_serial_frame, conn == "com", before_widget=self.tk_slave_frame)

    def _toggle_inc_fields(self):
        """Переключает подписи полей INC для TCP/COM."""
        conn = self.inc_conn_type.get()
        prev_mode = getattr(self, "_inc_mode_applied", None)
        if prev_mode in getattr(self, "_inc_conn_values", {}):
            self._inc_conn_values[prev_mode]["addr"] = self.entry_inc_addr.get().strip()
            self._inc_conn_values[prev_mode]["port"] = self.entry_inc_port.get().strip()

        if conn == "tcp":
            self.lbl_inc_addr.config(text="IP адрес:")
            self.lbl_inc_port.config(text="Port:")
            self.entry_inc_port.configure(values=())
        else:
            self.lbl_inc_addr.config(text="COM-порт:")
            self.lbl_inc_port.config(text="Скорость:")
            self.entry_inc_port.configure(values=self.common_baudrates)
        self._set_serial_widgets_state(
            [self.entry_inc_parity, self.entry_inc_stopbits, self.entry_inc_bytesize],
            enabled=(conn == "com")
        )
        self._set_serial_frame_visibility(self.inc_serial_frame, conn == "com", before_widget=self.inc_slave_frame)

        current = self._inc_conn_values.get(conn, {})
        defaults = self._inc_conn_defaults.get(conn, {})
        addr_value = current.get("addr") or defaults.get("addr", "")
        port_value = current.get("port") or defaults.get("port", "")

        self.entry_inc_addr.delete(0, tk.END)
        self.entry_inc_addr.insert(0, addr_value)
        self.entry_inc_port.delete(0, tk.END)
        self.entry_inc_port.insert(0, port_value)
        self._inc_mode_applied = conn

    # ==================== ВКЛАДКА DI15 ====================
    def setup_di15_tab(self):
        frame = ttk.Frame(self.notebook)
        self.frame_di15 = frame
        self.notebook.add(frame, text='🧩 DI15')

        params_frame = ttk.LabelFrame(frame, text="Параметры подключения")
        params_frame.pack(fill='x', padx=10, pady=5)

        conn_frame = ttk.Frame(params_frame)
        conn_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(conn_frame, text="Тип:", width=12).pack(side='left')
        self.di15_conn_type = tk.StringVar(value="tcp")
        ttk.Radiobutton(
            conn_frame,
            text="🌐 TCP/IP",
            variable=self.di15_conn_type,
            value="tcp",
            command=self._toggle_di15_fields
        ).pack(side='left', padx=8)
        ttk.Radiobutton(
            conn_frame,
            text="🔌 COM-порт",
            variable=self.di15_conn_type,
            value="com",
            command=self._toggle_di15_fields
        ).pack(side='left', padx=8)

        addr_frame = ttk.Frame(params_frame)
        addr_frame.pack(fill='x', padx=5, pady=2)
        self.lbl_di15_addr = ttk.Label(addr_frame, text="IP адрес:", width=12)
        self.lbl_di15_addr.pack(side='left')
        self.entry_di15_addr = ttk.Entry(addr_frame, width=20)
        self.entry_di15_addr.pack(side='left', padx=5)
        self.entry_di15_addr.insert(0, "127.0.0.1")
        self.lbl_di15_port = ttk.Label(addr_frame, text="Port:", width=12)
        self.lbl_di15_port.pack(side='left', padx=(15, 0))
        self.entry_di15_port = ttk.Entry(addr_frame, width=10)
        self.entry_di15_port.pack(side='left', padx=5)
        self.entry_di15_port.insert(0, "502")

        di15_serial_frame = ttk.Frame(params_frame)
        di15_serial_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(di15_serial_frame, text="Parity:", width=12).pack(side='left')
        self.entry_di15_parity = ttk.Combobox(di15_serial_frame, width=6, state="normal", values=self.serial_parity_options)
        self.entry_di15_parity.pack(side='left', padx=5)
        self.entry_di15_parity.set("N")
        ttk.Label(di15_serial_frame, text="StopBits:", width=10).pack(side='left', padx=(10, 0))
        self.entry_di15_stopbits = ttk.Combobox(di15_serial_frame, width=6, state="normal", values=self.serial_stopbits_options)
        self.entry_di15_stopbits.pack(side='left', padx=5)
        self.entry_di15_stopbits.set("1")
        ttk.Label(di15_serial_frame, text="ByteSize:", width=9).pack(side='left', padx=(10, 0))
        self.entry_di15_bytesize = ttk.Combobox(di15_serial_frame, width=6, state="normal", values=self.serial_bytesize_options)
        self.entry_di15_bytesize.pack(side='left', padx=5)
        self.entry_di15_bytesize.set("8")
        self.di15_serial_frame = di15_serial_frame

        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        self.di15_slave_frame = slave_frame
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_di15_slave = ttk.Entry(slave_frame, width=30)
        self.entry_di15_slave.pack(side='left', padx=5)
        self.entry_di15_slave.insert(0, "1,2,3")
        self.lbl_di15_slave_hint = ttk.Label(
            slave_frame,
            text="💡 Формат: 1,2,5-10",
            font=("Segoe UI", 8),
            foreground="#666"
        )
        self.lbl_di15_slave_hint.pack(side='left', padx=(10, 0))
        self.entry_di15_slave.bind("<KeyRelease>", lambda _e: self._update_slave_hint(self.entry_di15_slave, self.lbl_di15_slave_hint))
        ttk.Label(slave_frame, text="Имя (опц.):", width=12).pack(side='left', padx=(15, 0))
        self.entry_di15_name = ttk.Entry(slave_frame, width=20)
        self.entry_di15_name.pack(side='left', padx=5)
        self.entry_di15_name.insert(0, "DI15_Line")

        # Сканирование slave
        scan_frame = ttk.Frame(params_frame)
        scan_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(scan_frame, text="Scan slave:", width=12).pack(side='left')
        self.entry_di15_scan_range = ttk.Entry(scan_frame, width=20)
        self.entry_di15_scan_range.pack(side='left', padx=5)
        self.entry_di15_scan_range.insert(0, "1-32")
        self.btn_di15_scan = ttk.Button(
            scan_frame,
            text="🔎 Сканировать",
            command=lambda: self._start_slave_scan("di15")
        )
        self.btn_di15_scan.pack(side='left', padx=5)
        ttk.Label(
            scan_frame,
            text="Покажет занятые и свободные slave",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))

        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        self.btn_di15_start = ttk.Button(control_frame, text="🔍 Запустить опрос", command=self.start_di15_check)
        self.btn_di15_start.pack(side='left', padx=5)
        self.btn_di15_copy = ttk.Button(
            control_frame,
            text="📋 Копировать отчёт",
            command=lambda: self._copy_text_report(self.result_di15, "DI15")
        )
        self.btn_di15_copy.pack(side='left', padx=5)
        self.btn_di15_clear = ttk.Button(
            control_frame,
            text="🧹 Очистить лог",
            command=lambda: self._clear_text_report(self.result_di15)
        )
        self.btn_di15_clear.pack(side='left', padx=5)
        self.btn_di15_export = ttk.Button(
            control_frame,
            text="📊 Экспорт Excel",
            command=self._export_di15_excel
        )
        self.btn_di15_export.pack(side='left', padx=5)
        self.btn_di15_stop = ttk.Button(control_frame, text="⏹ Остановить", command=self.stop_di15_check, state='disabled')
        self.btn_di15_stop.pack(side='left', padx=5)
        self.status_lbl_di15 = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_di15.pack(side='left', padx=10)

        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_di15 = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_di15.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_di15 = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_di15.pack(side='left')

        self._create_summary_panel(frame, "di15")

        table_frame = ttk.LabelFrame(frame, text="Сводка DI15")
        table_frame.pack(fill='x', padx=10, pady=5)
        self.tree_di15 = ttk.Treeview(
            table_frame,
            columns=("slave", "connection", "status", "x", "y", "error", "time"),
            show="headings",
            height=6
        )
        for col, title, width in [
            ("slave", "Slave", 80),
            ("connection", "Подключение", 170),
            ("status", "Статус", 80),
            ("x", "X", 90),
            ("y", "Y", 90),
            ("error", "Ошибка", 250),
            ("time", "Время", 100),
        ]:
            self.tree_di15.heading(col, text=title)
            self.tree_di15.column(col, width=width, anchor='center')
        self.tree_di15.pack(fill='x', padx=5, pady=5)

        self.result_di15 = scrolledtext.ScrolledText(frame, height=10, font=("Consolas", 9))
        self.result_di15.pack(fill='both', expand=True, padx=10, pady=(0, 5))
        self.result_di15.config(state='disabled')

        self._update_slave_hint(self.entry_di15_slave, self.lbl_di15_slave_hint)
        self._toggle_di15_fields()
        self._update_status_indicator('di15', 'idle')

    def _toggle_di15_fields(self):
        """Переключает подписи полей DI15 для TCP/COM."""
        conn = self.di15_conn_type.get()
        if conn == "tcp":
            self.lbl_di15_addr.config(text="IP адрес:")
            self.lbl_di15_port.config(text="Port:")
            self.entry_di15_addr.delete(0, tk.END)
            self.entry_di15_addr.insert(0, "127.0.0.1")
            self.entry_di15_port.delete(0, tk.END)
            self.entry_di15_port.insert(0, "502")
        else:
            self.lbl_di15_addr.config(text="COM-порт:")
            self.lbl_di15_port.config(text="Скорость:")
            self.entry_di15_addr.delete(0, tk.END)
            self.entry_di15_addr.insert(0, "COM3")
            self.entry_di15_port.delete(0, tk.END)
            self.entry_di15_port.insert(0, "115200")
        self._set_serial_widgets_state(
            [self.entry_di15_parity, self.entry_di15_stopbits, self.entry_di15_bytesize],
            enabled=(conn == "com")
        )
        self._set_serial_frame_visibility(self.di15_serial_frame, conn == "com", before_widget=self.di15_slave_frame)

    # ==================== ВКЛАДКА MODBUS RAW ====================
    def setup_modbus_tab(self):
        """Вкладка для универсального Modbus-опроса (TCP/COM)."""
        frame = ttk.Frame(self.notebook)
        self.frame_modbus = frame
        self.notebook.add(frame, text='🔌 ACC')
        
        # Выбор типа подключения
        conn_frame = ttk.LabelFrame(frame, text="Тип подключения")
        conn_frame.pack(fill='x', padx=10, pady=5)
        
        self.conn_type = tk.StringVar(value="tcp")
        ttk.Radiobutton(conn_frame, text="🌐 TCP/IP", variable=self.conn_type, 
                    value="tcp", command=self._toggle_modbus_fields).pack(side='left', padx=20)
        ttk.Radiobutton(conn_frame, text="🔌 COM-порт", variable=self.conn_type, 
                    value="com", command=self._toggle_modbus_fields).pack(side='left', padx=20)
        
        # Параметры подключения (динамические)
        params_frame = ttk.LabelFrame(frame, text="Параметры")
        params_frame.pack(fill='x', padx=10, pady=5)
        
        # Адрес / Порт
        addr_frame = ttk.Frame(params_frame)
        addr_frame.pack(fill='x', padx=5, pady=2)
        
        self.lbl_modbus_addr = ttk.Label(addr_frame, text="IP адрес:", width=12)
        self.lbl_modbus_addr.pack(side='left')
        self.entry_modbus_addr = ttk.Entry(addr_frame, width=20)
        self.entry_modbus_addr.pack(side='left', padx=5)
        self.entry_modbus_addr.insert(0, "127.0.0.1")
        
        self.lbl_modbus_port = ttk.Label(addr_frame, text="Port:", width=12)
        self.lbl_modbus_port.pack(side='left', padx=(15, 0))
        self.entry_modbus_port = ttk.Combobox(addr_frame, width=10, state="normal")
        self.entry_modbus_port.pack(side='left', padx=5)
        self.entry_modbus_port.insert(0, "502")
        self._modbus_conn_defaults = {
            "tcp": {"addr": "127.0.0.1", "port": "502"},
            "com": {"addr": "COM3", "port": "115200"},
        }
        self._modbus_conn_values = {
            mode: values.copy() for mode, values in self._modbus_conn_defaults.items()
        }
        self._modbus_mode_applied = None

        modbus_serial_frame = ttk.Frame(params_frame)
        modbus_serial_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(modbus_serial_frame, text="Parity:", width=12).pack(side='left')
        self.entry_modbus_parity = ttk.Combobox(modbus_serial_frame, width=6, state="normal", values=self.serial_parity_options)
        self.entry_modbus_parity.pack(side='left', padx=5)
        self.entry_modbus_parity.set("N")
        ttk.Label(modbus_serial_frame, text="StopBits:", width=10).pack(side='left', padx=(10, 0))
        self.entry_modbus_stopbits = ttk.Combobox(modbus_serial_frame, width=6, state="normal", values=self.serial_stopbits_options)
        self.entry_modbus_stopbits.pack(side='left', padx=5)
        self.entry_modbus_stopbits.set("1")
        ttk.Label(modbus_serial_frame, text="ByteSize:", width=9).pack(side='left', padx=(10, 0))
        self.entry_modbus_bytesize = ttk.Combobox(modbus_serial_frame, width=6, state="normal", values=self.serial_bytesize_options)
        self.entry_modbus_bytesize.pack(side='left', padx=5)
        self.entry_modbus_bytesize.set("8")
        self.modbus_serial_frame = modbus_serial_frame
        
        # Slave и диапазон ячеек
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        self.modbus_slave_frame = slave_frame
        
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_modbus_slave = ttk.Entry(slave_frame, width=22)
        self.entry_modbus_slave.pack(side='left', padx=5)
        self.entry_modbus_slave.insert(0, "1")
        self.lbl_modbus_slave_hint = ttk.Label(
            slave_frame,
            text="💡 Формат: 1,2,5-10",
            font=("Segoe UI", 8),
            foreground="#666",
        )
        self.lbl_modbus_slave_hint.pack(side='left', padx=(8, 0))
        self.entry_modbus_slave.bind(
            "<KeyRelease>",
            lambda _e: self._update_slave_hint(self.entry_modbus_slave, self.lbl_modbus_slave_hint)
        )
        
        ttk.Label(slave_frame, text="Ячейки:", width=12).pack(side='left', padx=(15, 0))
        self.entry_modbus_cells = ttk.Entry(slave_frame, width=15)
        self.entry_modbus_cells.pack(side='left', padx=5)
        self.entry_modbus_cells.insert(0, "0-63")
        self.lbl_modbus_cells_hint = ttk.Label(slave_frame, text="💡 Пример: 0-63 или 10", font=("Segoe UI", 8), foreground="#666")
        self.lbl_modbus_cells_hint.pack(side='left', padx=5)
        self.entry_modbus_cells.bind("<KeyRelease>", lambda _e: self._update_cells_hint())
        
        # Имя устройства
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_modbus_name = ttk.Entry(name_frame, width=20)
        self.entry_modbus_name.pack(side='left', padx=5)
        self.entry_modbus_name.insert(0, "Modbus_Device_01")
        ttk.Label(
            name_frame,
            text="COM скорость: можно выбрать из списка или ввести вручную",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))

        # Сканирование slave
        scan_frame = ttk.Frame(params_frame)
        scan_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(scan_frame, text="Scan slave:", width=12).pack(side='left')
        self.entry_modbus_scan_range = ttk.Entry(scan_frame, width=20)
        self.entry_modbus_scan_range.pack(side='left', padx=5)
        self.entry_modbus_scan_range.insert(0, "1-32")
        self.btn_modbus_scan = ttk.Button(
            scan_frame,
            text="🔎 Сканировать",
            command=lambda: self._start_slave_scan("modbus")
        )
        self.btn_modbus_scan.pack(side='left', padx=5)
        ttk.Label(
            scan_frame,
            text="Покажет занятые и свободные slave",
            foreground="#666"
        ).pack(side='left', padx=(8, 0))
        
        # Кнопки управления
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_modbus_start = ttk.Button(control_frame, text="🔍 Запустить опрос", 
                                        command=self.start_modbus_check)
        self.btn_modbus_start.pack(side='left', padx=5)

        self.btn_modbus_copy = ttk.Button(
            control_frame,
            text="📋 Копировать отчёт",
            command=lambda: self._copy_text_report(self.result_modbus, "Modbus")
        )
        self.btn_modbus_copy.pack(side='left', padx=5)
        self.btn_modbus_clear = ttk.Button(
            control_frame,
            text="🧹 Очистить лог",
            command=lambda: self._clear_text_report(self.result_modbus)
        )
        self.btn_modbus_clear.pack(side='left', padx=5)
        self.btn_modbus_export = ttk.Button(
            control_frame,
            text="📊 Экспорт Excel",
            command=self._export_modbus_excel
        )
        self.btn_modbus_export.pack(side='left', padx=5)
        
        self.btn_modbus_stop = ttk.Button(control_frame, text="⏹ Остановить", 
                                        command=self.stop_modbus_check, state='disabled')
        self.btn_modbus_stop.pack(side='left', padx=5)
        
        self.status_lbl_modbus = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_modbus.pack(side='left', padx=20)
        
        # Прогресс
        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_modbus = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_modbus.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_modbus = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_modbus.pack(side='left')
        
        self._create_summary_panel(frame, "modbus")

        # Результаты (таблица + лог)
        table_frame = ttk.LabelFrame(frame, text="Сводка опроса")
        table_frame.pack(fill='x', padx=10, pady=5)
        self.tree_modbus = ttk.Treeview(
            table_frame,
            columns=("slave", "device_si", "status", "read", "errors", "time"),
            show="headings",
            height=4
        )
        for col, title, width in [
            ("slave", "Slave", 80),
            ("device_si", "Номер СИ", 110),
            ("status", "Статус", 80),
            ("read", "Прочитано", 120),
            ("errors", "Ошибок", 100),
            ("time", "Время", 100),
        ]:
            self.tree_modbus.heading(col, text=title)
            self.tree_modbus.column(col, width=width, anchor='center')
        self.tree_modbus.pack(fill='x', padx=5, pady=5)

        self.result_modbus = scrolledtext.ScrolledText(frame, height=9, font=("Consolas", 9))
        self.result_modbus.pack(fill='both', expand=True, padx=10, pady=(0, 5))
        self.result_modbus.config(state='disabled')
        
        self._update_cells_hint()
        self._update_slave_hint(self.entry_modbus_slave, self.lbl_modbus_slave_hint)
        self._update_status_indicator('modbus', 'idle')
        self._toggle_modbus_fields()  # Инициализация видимости полей

    def _toggle_modbus_fields(self):
        """Переключает подписи полей в зависимости от типа подключения."""
        conn = self.conn_type.get()
        prev_mode = getattr(self, "_modbus_mode_applied", None)
        if prev_mode in getattr(self, "_modbus_conn_values", {}):
            self._modbus_conn_values[prev_mode]["addr"] = self.entry_modbus_addr.get().strip()
            self._modbus_conn_values[prev_mode]["port"] = self.entry_modbus_port.get().strip()

        if conn == "tcp":
            self.lbl_modbus_addr.config(text="IP адрес:")
            self.lbl_modbus_port.config(text="Port:")
            self.entry_modbus_port.configure(values=())
        else:
            self.lbl_modbus_addr.config(text="COM-порт:")
            self.lbl_modbus_port.config(text="Скорость:")
            self.entry_modbus_port.configure(values=self.common_baudrates)
        self._set_serial_widgets_state(
            [self.entry_modbus_parity, self.entry_modbus_stopbits, self.entry_modbus_bytesize],
            enabled=(conn == "com")
        )
        self._set_serial_frame_visibility(self.modbus_serial_frame, conn == "com", before_widget=self.modbus_slave_frame)

        current = self._modbus_conn_values.get(conn, {})
        defaults = self._modbus_conn_defaults.get(conn, {})
        addr_value = current.get("addr") or defaults.get("addr", "")
        port_value = current.get("port") or defaults.get("port", "")

        self.entry_modbus_addr.delete(0, tk.END)
        self.entry_modbus_addr.insert(0, addr_value)
        self.entry_modbus_port.delete(0, tk.END)
        self.entry_modbus_port.insert(0, port_value)
        self._modbus_mode_applied = conn

    def start_modbus_check(self):
        """Запуск проверки Modbus устройства."""
        conn_type = self.conn_type.get()
        address = self.entry_modbus_addr.get().strip()
        port_str = self.entry_modbus_port.get().strip()
        if conn_type in getattr(self, "_modbus_conn_values", {}):
            self._modbus_conn_values[conn_type]["addr"] = address
            self._modbus_conn_values[conn_type]["port"] = port_str
        slave_str = self.entry_modbus_slave.get().strip()
        cells_str = self.entry_modbus_cells.get().strip()
        base_name = self.entry_modbus_name.get().strip()
        slave_ids, invalid_tokens = self._parse_slave_input(slave_str)
        
        # Валидация
        if not address:
            messagebox.showwarning("Внимание", "Введите адрес устройства!")
            return
        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Port/Скорость должны быть числом!")
            return
        try:
            serial_settings = self._parse_serial_settings(
                conn_type,
                self.entry_modbus_parity,
                self.entry_modbus_stopbits,
                self.entry_modbus_bytesize,
            )
        except ValueError as exc:
            messagebox.showerror("Ошибка COM параметров", str(exc))
            return

        if not slave_str:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID!")
            return
        if not slave_ids:
            messagebox.showerror("Ошибка", "Не удалось распознать ни одного корректного Slave ID.")
            return
        if invalid_tokens:
            messagebox.showwarning("Внимание", f"Некоторые значения проигнорированы: {', '.join(invalid_tokens[:5])}")

        device_name = self._build_run_device_name(base_name, "ACC_Line", slave_ids)
        
        # Парсинг диапазона ячеек
        try:
            start_cell, end_cell = self._parse_cells_input(cells_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Диапазон ячеек: 0-63 (например, '0-63' или '10')")
            return
        
        # Запуск
        self.cancel_modbus_event = threading.Event()
        self.cancel_modbus_event.clear()
        
        self._update_status_indicator('modbus', 'running')
        self._set_summary(
            "modbus",
            total=len(slave_ids),
            success=0,
            errors=0,
            running=len(slave_ids),
            last_run=time.strftime("%H:%M:%S")
        )
        self.btn_modbus_start.config(state='disabled')
        self.btn_modbus_stop.config(state='normal')
        self.progress_modbus['value'] = 0
        self.last_modbus_result = None
        self.last_modbus_results = []
        self._clear_tree(self.tree_modbus)
        self.result_modbus.config(state='normal')
        self.result_modbus.delete('1.0', tk.END)
        self.result_modbus.insert(
            tk.END,
            f"🔄 {conn_type.upper()} подключение к {address}:{port} "
            f"(Slave: {','.join(map(str, slave_ids))}) | Name={device_name}\n"
        )
        self.result_modbus.config(state='disabled')
        
        threading.Thread(
            target=self._run_modbus_check,
            args=(conn_type, address, port, slave_ids, start_cell, end_cell, device_name, serial_settings),
            daemon=True, name="Modbus_Thread"
        ).start()

    def stop_modbus_check(self):
        """Остановка проверки."""
        if messagebox.askyesno("Подтверждение", "Остановить опрос?"):
            if hasattr(self, 'cancel_modbus_event'):
                self.cancel_modbus_event.set()
            self.result_modbus.config(state='normal')
            self.result_modbus.insert(tk.END, "\n⚠️ Отправка сигнала остановки...\n")
            self.result_modbus.config(state='disabled')

    def _run_modbus_check(self, conn_type, address, port, slave_ids, start_cell, end_cell, device_name, serial_settings=None):
        """Фоновая задача опроса."""
        try:
            results = []
            total_slaves = max(len(slave_ids), 1)
            for idx, slave in enumerate(slave_ids):
                if self.cancel_modbus_event and self.cancel_modbus_event.is_set():
                    break

                slave_name = f"{device_name} (Slave={slave})"

                def on_progress(msg, pct, idx=idx, slave=slave):
                    local_pct = pct / 100 if isinstance(pct, (int, float)) else 0
                    overall_pct = ((idx + local_pct) / total_slaves) * 100
                    self.queue.put(('modbus_progress', f"Slave {slave}: {msg}", overall_pct))

                result = modbus_checker.check_modbus_raw(
                    connection_type=conn_type,
                    address=address,
                    port=port,
                    slave=slave,
                    start_cell=start_cell,
                    end_cell=end_cell,
                    device_name=slave_name,
                    serial_settings=serial_settings,
                    cancel_event=self.cancel_modbus_event,
                    progress_callback=on_progress
                )
                results.append(result)
                self.queue.put(('modbus_progress', f"Slave {slave} завершён", ((idx + 1) / total_slaves) * 100))

            self.queue.put(('modbus_data', results))
            if len(results) > 1:
                success_count = sum(1 for item in results if isinstance(item, dict) and item.get("success"))
                text_parts = [f"📊 Всего устройств: {len(results)} | Успешно: {success_count}\n" + "=" * 60 + "\n"]
                for item in results:
                    if isinstance(item, dict):
                        text_parts.append(modbus_checker.format_modbus_result(item))
                self.queue.put(('modbus_result', "\n".join(text_parts)))
            elif len(results) == 1 and isinstance(results[0], dict):
                self.queue.put(('modbus_result', modbus_checker.format_modbus_result(results[0])))
            else:
                self.queue.put(('modbus_result', "⚠️ Опрос не вернул результатов."))
            
        except Exception as e:
            self.queue.put(('modbus_result', f"❌ Ошибка: {str(e)}"))
            self.queue.put(('modbus_error', None))
        finally:
            self.queue.put(('modbus_done', None))

    # ==================== DI15: Запуск ====================
    def start_di15_check(self):
        conn_type = self.di15_conn_type.get()
        address = self.entry_di15_addr.get().strip()
        port_str = self.entry_di15_port.get().strip()
        slaves_input = self.entry_di15_slave.get().strip()
        slave_ids, invalid_tokens = self._parse_slave_input(slaves_input)
        base_name = self.entry_di15_name.get().strip()

        if not address:
            messagebox.showwarning("Внимание", "Введите адрес/COM-порт для DI15.")
            return
        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Port/Скорость должны быть числом.")
            return
        try:
            serial_settings = self._parse_serial_settings(
                conn_type,
                self.entry_di15_parity,
                self.entry_di15_stopbits,
                self.entry_di15_bytesize,
            )
        except ValueError as exc:
            messagebox.showerror("Ошибка COM параметров", str(exc))
            return
        if not slaves_input:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID для DI15.")
            return
        if not slave_ids:
            messagebox.showerror("Ошибка", "Не удалось распознать ни одного корректного Slave ID.")
            return
        if invalid_tokens:
            messagebox.showwarning("Внимание", f"Некоторые значения проигнорированы: {', '.join(invalid_tokens[:5])}")

        device_name = self._build_run_device_name(base_name, "DI15_Line", slave_ids)

        self.cancel_di15_event.clear()
        self._update_status_indicator('di15', 'running')
        self._set_summary("di15", total=len(slave_ids), success=0, errors=0, running=len(slave_ids), last_run=time.strftime("%H:%M:%S"))
        self.btn_di15_start.config(state='disabled')
        self.btn_di15_stop.config(state='normal')
        self.progress_di15['value'] = 0
        self.last_di15_results = []
        self._clear_tree(self.tree_di15)
        self.result_di15.config(state='normal')
        self.result_di15.delete('1.0', tk.END)
        self.result_di15.insert(
            tk.END,
            f"🔄 DI15 {conn_type.upper()}:{address}:{port} (Slave: {','.join(map(str, slave_ids))}) | Name={device_name}\n"
        )
        self.result_di15.config(state='disabled')

        threading.Thread(
            target=self._run_di15_check,
            args=(conn_type, address, port, slave_ids, device_name, serial_settings),
            daemon=True,
            name="DI15_Thread"
        ).start()

    def stop_di15_check(self):
        if messagebox.askyesno("Подтверждение", "Остановить опрос?"):
            self.cancel_di15_event.set()
            self._append_text(self.result_di15, "⚠️ Отправка сигнала остановки DI15...")

    def _run_di15_check(self, conn_type, address, port, slave_ids, device_name, serial_settings=None):
        started = time.time()
        try:
            def on_progress(msg, pct):
                self.queue.put(('di15_progress', msg, pct))

            results = di15_checker.check_di15_manual(
                connection_type=conn_type,
                address=address,
                port=port,
                slaves=slave_ids,
                device_name=device_name,
                serial_settings=serial_settings,
                cancel_event=self.cancel_di15_event,
                progress_callback=on_progress,
            )
            elapsed = round(max(time.time() - started, 0), 3)
            if isinstance(results, list):
                for res in results:
                    if isinstance(res, dict):
                        res["duration_sec"] = elapsed
            self.queue.put(('di15_data', results))
            self.queue.put(('di15_result', di15_checker.format_di15_result(results)))
        except Exception as e:
            self.queue.put(('di15_result', f"❌ DI15 ошибка: {str(e)}"))
            self.queue.put(('di15_error', None))
        finally:
            self.queue.put(('di15_done', None))


    # ==================== УТИЛИТЫ СТАТУСА ====================
    def _update_status_indicator(self, tab: str, status: str):
        indicators = {
            "idle": ("⚪", "Ожидание..."),
            "running": ("🔄", "Выполняется..."),
            "success": ("✅", "Готово ✓"),
            "error": ("❌", "Ошибка!"),
        }
        emoji, tooltip = indicators.get(status, indicators["idle"])
        color = self.colors.get(status, self.colors["idle"])
        
        if tab == 'tk':
            self.status_tk = status
            if hasattr(self, 'status_lbl_tk'):
                self.status_lbl_tk.config(text=emoji)
                self.status_lbl_tk.configure(foreground=color)
            if hasattr(self, 'lbl_progress_tk'):
                self.lbl_progress_tk.config(text=tooltip)
            if hasattr(self, 'frame_tk'):
                self.notebook.tab(self.frame_tk, text=f"{'🔄' if status=='running' else '📋'} TK")
                
        elif tab == 'inc':
            self.status_inc = status
            if hasattr(self, 'status_lbl_inc'):
                self.status_lbl_inc.config(text=emoji)
                self.status_lbl_inc.configure(foreground=color)
            if hasattr(self, 'lbl_progress_inc'):
                self.lbl_progress_inc.config(text=tooltip)
            if hasattr(self, 'frame_inc'):
                self.notebook.tab(self.frame_inc, text=f"{'🔄' if status=='running' else '📋'} INC")
                
        elif tab == 'modbus':  
            self.status_modbus = status
            if hasattr(self, 'status_lbl_modbus'):
                self.status_lbl_modbus.config(text=emoji)
                self.status_lbl_modbus.configure(foreground=color)
            if hasattr(self, 'lbl_progress_modbus'):
                self.lbl_progress_modbus.config(text=tooltip)
            if hasattr(self, 'frame_modbus'):
                self.notebook.tab(self.frame_modbus, text=f"{'🔄' if status=='running' else '🔌'} ACC")

        elif tab == 'di15':
            self.status_di15 = status
            if hasattr(self, 'status_lbl_di15'):
                self.status_lbl_di15.config(text=emoji)
                self.status_lbl_di15.configure(foreground=color)
            if hasattr(self, 'lbl_progress_di15'):
                self.lbl_progress_di15.config(text=tooltip)
            if hasattr(self, 'frame_di15'):
                self.notebook.tab(self.frame_di15, text=f"{'🔄' if status=='running' else '🧩'} DI15")

    # ==================== TK: Запуск ====================
    def start_tk_check(self):
        # Получаем параметры
        conn_type = self.tk_conn_type.get()
        address = self.entry_tk_addr.get().strip()
        port_str = self.entry_tk_port.get().strip()
        slaves_input = self.entry_tk_slave.get().strip()  # Теперь строка "1,2,5-10"
        base_name = self.entry_tk_name.get().strip()
        slave_ids, invalid_tokens = self._parse_slave_input(slaves_input)
        
        # Валидация
        if not address:
            messagebox.showwarning("Внимание", "Введите адрес устройства!")
            return
        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Port должен быть числом!")
            return
        try:
            serial_settings = self._parse_serial_settings(
                conn_type,
                self.entry_tk_parity,
                self.entry_tk_stopbits,
                self.entry_tk_bytesize,
            )
        except ValueError as exc:
            messagebox.showerror("Ошибка COM параметров", str(exc))
            return
        
        if not slaves_input:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID!")
            return
        if not slave_ids:
            messagebox.showerror("Ошибка", "Не удалось распознать ни одного корректного Slave ID.")
            return
        if invalid_tokens:
            messagebox.showwarning("Внимание", f"Некоторые значения проигнорированы: {', '.join(invalid_tokens[:5])}")
        
        device_name = self._build_run_device_name(base_name, "TK_Line", slave_ids)

        self.cancel_tk_event.clear()
        self._update_status_indicator('tk', 'running')
        self._set_summary(
            "tk",
            total=len(slave_ids),
            success=0,
            errors=0,
            running=len(slave_ids),
            last_run=time.strftime("%H:%M:%S")
        )
        self.btn_tk.config(state='disabled')
        self.progress_tk['value'] = 0
        self.last_tk_results = []
        self._clear_tree(self.tree_tk)
        self.result_tk.config(state='normal')
        self.result_tk.delete('1.0', tk.END)
        self.result_tk.insert(
            tk.END,
            f"🔄 {conn_type.upper()} подключение к {address}:{port} (Slave: {','.join(map(str, slave_ids))}) | Name={device_name}\n"
        )
        self.result_tk.config(state='disabled')
        
        threading.Thread(
            target=self._run_tk_check, 
            args=(conn_type, address, port, slave_ids, device_name, serial_settings), 
            daemon=True, 
            name="TK_Thread"
        ).start()

    def _run_tk_check(self, conn_type, address, port, slave_ids, device_name, serial_settings=None):
        try:
            def on_progress(msg, pct):
                self.queue.put(('tk_progress', msg, pct))
            results = tk_checker.check_tk_manual(
                ip=address,
                address=address,
                port=port,
                slaves=slave_ids,
                device_name=device_name,
                cancel_event=self.cancel_tk_event,
                progress_callback=on_progress,
                connection_type=conn_type,
                serial_settings=serial_settings
            )
            self.queue.put(('tk_data', results))
            self.queue.put(('tk_result', tk_checker.format_result_for_display(results)))
        except Exception as e:
            self.queue.put(('tk_result', f"❌ Ошибка: {str(e)}"))
            self.queue.put(('tk_error', None))
        finally:
            self.queue.put(('tk_done', None))

    # ==================== INC: Запуск ====================
    def start_inc_check(self):
        conn_type = self.inc_conn_type.get()
        address = self.entry_inc_addr.get().strip()
        port_str = self.entry_inc_port.get().strip()
        if conn_type in getattr(self, "_inc_conn_values", {}):
            self._inc_conn_values[conn_type]["addr"] = address
            self._inc_conn_values[conn_type]["port"] = port_str
        slaves_input = self.entry_inc_slave.get().strip()
        slave_ids, invalid_tokens = self._parse_slave_input(slaves_input)
        # angle_str = self.entry_inc_angle.get().strip()
        base_name = self.entry_inc_name.get().strip()
        
        if not address:
            messagebox.showwarning("Внимание", "Введите адрес устройства!")
            return
        try:
            port = int(port_str)
            # angle = float(angle_str) if angle_str else 0
        except ValueError:
            messagebox.showerror("Ошибка", "Port и Угол должны быть числами!")
            return
        try:
            serial_settings = self._parse_serial_settings(
                conn_type,
                self.entry_inc_parity,
                self.entry_inc_stopbits,
                self.entry_inc_bytesize,
            )
        except ValueError as exc:
            messagebox.showerror("Ошибка COM параметров", str(exc))
            return
        if not slaves_input:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID!")
            return
        if not slave_ids:
            messagebox.showerror("Ошибка", "Не удалось распознать ни одного корректного Slave ID.")
            return
        if invalid_tokens:
            messagebox.showwarning("Внимание", f"Некоторые значения проигнорированы: {', '.join(invalid_tokens[:5])}")
        
        device_name = self._build_run_device_name(base_name, "INC_Line", slave_ids)

        self.cancel_inc_event.clear()
        self._update_status_indicator('inc', 'running')
        self._set_summary(
            "inc",
            total=len(slave_ids),
            success=0,
            errors=0,
            running=len(slave_ids),
            last_run=time.strftime("%H:%M:%S")
        )
        self.btn_inc.config(state='disabled')
        self.progress_inc['value'] = 0
        self.last_inc_results = []
        self._clear_tree(self.tree_inc)
        self.result_inc.config(state='normal')
        self.result_inc.delete('1.0', tk.END)
        self.result_inc.insert(
            tk.END,
            f"🔄 {conn_type.upper()} подключение к {address}:{port} (Slave: {','.join(map(str, slave_ids))}) | Name={device_name}\n"
        )
        self.result_inc.config(state='disabled')
        
        threading.Thread(
            target=self._run_inc_check,
            args=(conn_type, address, port, slave_ids, device_name, serial_settings),
            daemon=True, name="INC_Thread"
        ).start()

    def _run_inc_check(self, conn_type, address, port, slave_ids, device_name, serial_settings=None):
        try:
            def on_progress(msg, pct):
                self.queue.put(('inc_progress', msg, pct))
            results = inc_checker.check_inc_manual(
                ip=address, port=port, slaves=slave_ids,
                device_name=device_name, cancel_event=self.cancel_inc_event,
                progress_callback=on_progress,
                connection_type=conn_type,
                serial_settings=serial_settings
            )
            self.queue.put(('inc_data', results))
            self.queue.put(('inc_result', inc_checker.format_inc_result(results)))
        except Exception as e:
            self.queue.put(('inc_result', f"❌ Ошибка: {str(e)}"))
            self.queue.put(('inc_error', None))
        finally:
            self.queue.put(('inc_done', None))

    # ==================== ОБРАБОТКА ОЧЕРЕДИ ====================
    def process_queue(self):
        try:
            while True:
                event = self.queue.get_nowait()
                etype = event[0]
                
                # === TK события ===
                if etype == 'tk_result':
                    self.result_tk.config(state='normal')
                    self.result_tk.insert(tk.END, event[1] + "\n")
                    self.result_tk.see(tk.END)
                    self.result_tk.config(state='disabled')
                elif etype == 'tk_data':
                    results = event[1]
                    self.last_tk_results = results
                    self._populate_tk_tree(results)
                    total = len(results)
                    success = sum(1 for r in results if r.get("success"))
                    self._set_summary('tk', total=total, success=success, errors=max(total - success, 0), running=0)
                elif etype == 'tk_progress':
                    if hasattr(self, 'progress_tk'):
                        self.progress_tk['value'] = event[2]
                    if hasattr(self, 'lbl_progress_tk'):
                        self.lbl_progress_tk.config(text=f"{event[1]} ({int(event[2])}%)")
                elif etype == 'tk_error':
                    self._update_status_indicator('tk', 'error')
                elif etype == 'tk_done':
                    if hasattr(self, 'frame_tk'):
                        self.notebook.tab(self.frame_tk, text=self.tab_names['tk'])
                    if self.status_tk != 'error':
                        self._update_status_indicator('tk', 'success')
                    self.btn_tk.config(state='normal')
                
                # === INC события ===
                elif etype == 'inc_result':
                    self.result_inc.config(state='normal')
                    self.result_inc.insert(tk.END, event[1] + "\n")
                    self.result_inc.see(tk.END)
                    self.result_inc.config(state='disabled')
                elif etype == 'inc_data':
                    results = event[1]
                    self.last_inc_results = results
                    self._populate_inc_tree(results)
                    total = len(results)
                    success = sum(1 for r in results if r.get("success"))
                    self._set_summary('inc', total=total, success=success, errors=max(total - success, 0), running=0)
                elif etype == 'inc_progress':
                    if hasattr(self, 'progress_inc'):
                        self.progress_inc['value'] = event[2]
                    if hasattr(self, 'lbl_progress_inc'):
                        self.lbl_progress_inc.config(text=f"{event[1]} ({int(event[2])}%)")
                elif etype == 'inc_error':
                    self._update_status_indicator('inc', 'error')
                elif etype == 'inc_done':
                    if hasattr(self, 'frame_inc'):
                        self.notebook.tab(self.frame_inc, text=self.tab_names['inc'])
                    if self.status_inc != 'error':
                        self._update_status_indicator('inc', 'success')
                    self.btn_inc.config(state='normal')

                # === DI15 события ===
                elif etype == 'di15_result':
                    self.result_di15.config(state='normal')
                    self.result_di15.insert(tk.END, event[1] + "\n")
                    self.result_di15.see(tk.END)
                    self.result_di15.config(state='disabled')
                elif etype == 'di15_data':
                    results = event[1] if isinstance(event[1], list) else []
                    self.last_di15_results = results
                    self._populate_di15_tree(results)
                    total = len(results)
                    success = sum(1 for r in results if isinstance(r, dict) and r.get("success"))
                    self._set_summary('di15', total=total, success=success, errors=max(total - success, 0), running=0)
                elif etype == 'di15_progress':
                    if hasattr(self, 'progress_di15'):
                        self.progress_di15['value'] = event[2]
                    if hasattr(self, 'lbl_progress_di15'):
                        self.lbl_progress_di15.config(text=f"{event[1]} ({int(event[2])}%)")
                elif etype == 'di15_error':
                    self._update_status_indicator('di15', 'error')
                elif etype == 'di15_done':
                    if hasattr(self, 'frame_di15'):
                        self.notebook.tab(self.frame_di15, text=self.tab_names['di15'])
                    if self.status_di15 != 'error':
                        self._update_status_indicator('di15', 'success')
                    if hasattr(self, 'btn_di15_start'):
                        self.btn_di15_start.config(state='normal')
                    if hasattr(self, 'btn_di15_stop'):
                        self.btn_di15_stop.config(state='disabled')

                # === Сканирование slave ===
                elif etype == "scan_progress":
                    _, tab, msg, pct = event
                    if tab == "tk":
                        if hasattr(self, "progress_tk"):
                            self.progress_tk["value"] = pct
                        if hasattr(self, "lbl_progress_tk"):
                            self.lbl_progress_tk.config(text=f"{msg} ({int(pct)}%)")
                    elif tab == "inc":
                        if hasattr(self, "progress_inc"):
                            self.progress_inc["value"] = pct
                        if hasattr(self, "lbl_progress_inc"):
                            self.lbl_progress_inc.config(text=f"{msg} ({int(pct)}%)")
                    elif tab == "di15":
                        if hasattr(self, "progress_di15"):
                            self.progress_di15["value"] = pct
                        if hasattr(self, "lbl_progress_di15"):
                            self.lbl_progress_di15.config(text=f"{msg} ({int(pct)}%)")
                    elif tab == "modbus":
                        if hasattr(self, "progress_modbus"):
                            self.progress_modbus["value"] = pct
                        if hasattr(self, "lbl_progress_modbus"):
                            self.lbl_progress_modbus.config(text=f"{msg} ({int(pct)}%)")
                elif etype == "scan_result":
                    _, tab, result = event
                    if tab == "tk":
                        log_widget = self.result_tk
                    elif tab == "inc":
                        log_widget = self.result_inc
                    elif tab == "di15":
                        log_widget = self.result_di15
                    else:
                        log_widget = self.result_modbus
                    occupied = result.get("occupied", []) if isinstance(result, dict) else []
                    free = result.get("free", []) if isinstance(result, dict) else []
                    details = []
                    if isinstance(result, dict):
                        details = result.get("details", [])
                        if not details:
                            details = result.get("responses", [])
                    if result.get("success"):
                        self._append_text(
                            log_widget,
                            f"✅ Скан завершён | Занятые: {self._format_slave_ranges(occupied)} | "
                            f"Свободные: {self._format_slave_ranges(free)}"
                        )
                        if details:
                            self._append_text(log_widget, "📡 Детали по slave:")
                            for item in details:
                                if not isinstance(item, dict):
                                    continue
                                is_occupied = bool(item.get("occupied"))
                                status_text = "занят" if is_occupied else "свободен"
                                self._append_text(
                                    log_widget,
                                    f"   • Slave {item.get('slave', '—')}: "
                                    f"{status_text}; source={item.get('source', '—')}"
                                )
                    else:
                        self._append_text(
                            log_widget,
                            f"❌ Ошибка сканирования: {result.get('error', 'Неизвестная ошибка')}"
                        )
                elif etype == "scan_done":
                    _, tab = event
                    if tab == "tk":
                        if hasattr(self, "btn_tk_scan"):
                            self.btn_tk_scan.config(state="normal")
                        if hasattr(self, "lbl_progress_tk"):
                            self.lbl_progress_tk.config(text="Сканирование завершено")
                    elif tab == "inc":
                        if hasattr(self, "btn_inc_scan"):
                            self.btn_inc_scan.config(state="normal")
                        if hasattr(self, "lbl_progress_inc"):
                            self.lbl_progress_inc.config(text="Сканирование завершено")
                    elif tab == "di15":
                        if hasattr(self, "btn_di15_scan"):
                            self.btn_di15_scan.config(state="normal")
                        if hasattr(self, "lbl_progress_di15"):
                            self.lbl_progress_di15.config(text="Сканирование завершено")
                    elif tab == "modbus":
                        if hasattr(self, "btn_modbus_scan"):
                            self.btn_modbus_scan.config(state="normal")
                        if hasattr(self, "lbl_progress_modbus"):
                            self.lbl_progress_modbus.config(text="Сканирование завершено")

                # === MODBUS события ===
                elif etype == 'modbus_result':
                    self.result_modbus.config(state='normal')
                    self.result_modbus.insert(tk.END, event[1] + "\n")
                    self.result_modbus.see(tk.END)
                    self.result_modbus.config(state='disabled')
                elif etype == 'modbus_data':
                    raw_result = event[1]
                    results = raw_result if isinstance(raw_result, list) else [raw_result]
                    results = [item for item in results if isinstance(item, dict)]
                    self.last_modbus_results = results
                    self.last_modbus_result = results[0] if results else None
                    self._populate_modbus_tree(results)
                    success_count = sum(1 for item in results if item.get("success"))
                    total_count = len(results)
                    self._set_summary(
                        'modbus',
                        total=total_count,
                        success=success_count,
                        errors=max(total_count - success_count, 0),
                        running=0
                    )
                elif etype == 'modbus_progress':
                    if hasattr(self, 'progress_modbus'):
                        self.progress_modbus['value'] = event[2]
                    if hasattr(self, 'lbl_progress_modbus'):
                        self.lbl_progress_modbus.config(text=f"{event[1]} ({int(event[2])}%)")
                elif etype == 'modbus_error':
                    self._update_status_indicator('modbus', 'error')
                elif etype == 'modbus_done':
                    if hasattr(self, 'frame_modbus'):
                        self.notebook.tab(self.frame_modbus, text='🔌 ACC')
                    if self.status_modbus != 'error':
                        self._update_status_indicator('modbus', 'success')
                    self.btn_modbus_start.config(state='normal')
                    self.btn_modbus_stop.config(state='disabled')
                                    
        except queue.Empty:
            pass
        except Exception as e:
            logger = logging.getLogger(__name__)
            logger.error(f"Ошибка в process_queue: {e}", exc_info=True)
        finally:
            self.root.after(100, self.process_queue)

    def on_closing(self):
        if messagebox.askokcancel("Выход", "Завершить приложение?"):
            self.cancel_tk_event.set()
            self.cancel_inc_event.set()
            if hasattr(self, 'cancel_di15_event'):
                self.cancel_di15_event.set()
            if hasattr(self, 'cancel_modbus_event'): 
                self.cancel_modbus_event.set()
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = AsyncApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()