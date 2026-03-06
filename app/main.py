import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import threading
import queue
import checkers.tk_checker as tk_checker
import checkers.inc_acc_checker as inc_checker
import checkers.modbus_checker as modbus_checker
import logging
import os
import sys

if getattr(sys, 'frozen', False):
    application_path = os.path.dirname(sys.executable)
    os.environ['PATH'] = application_path + os.pathsep + os.environ['PATH']

class AsyncApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Devices_Checker")
        self.root.geometry("750x650")
        self.root.minsize(600, 500)
        self.cancel_modbus_event = threading.Event() 

        self.tab_names = {
            'tk': '📊 Проверка TK',
            'inc': '📈 Проверка INC_ACC'
        }

        self.queue = queue.Queue()
        self.cancel_tk_event = threading.Event()
        self.cancel_inc_event = threading.Event()
        
        self.status_tk = None
        self.status_inc = None
        self.status_modbus = None 

        style = ttk.Style()
        style.theme_use('clam')
        self.colors = {
            "running": "#2196F3",
            "success": "#4CAF50",
            "error": "#F44336",
            "idle": "#9E9E9E"
        }

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill='both', expand=True, padx=10, pady=10)

        self.setup_tk_tab()
        self.setup_inc_tab()
        self.setup_modbus_tab()
        self.process_queue()

    # ==================== ВКЛАДКА TK ====================
    def setup_tk_tab(self):
        frame = ttk.Frame(self.notebook)
        self.frame_tk = frame
        self.notebook.add(frame, text='📋 Проверка TK')

        # Панель параметров подключения
        params_frame = ttk.LabelFrame(frame, text="Параметры подключения")
        params_frame.pack(fill='x', padx=10, pady=5)

        # IP адрес
        ip_frame = ttk.Frame(params_frame)
        ip_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(ip_frame, text="IP адрес:", width=12).pack(side='left')
        self.entry_tk_ip = ttk.Entry(ip_frame, width=20)
        self.entry_tk_ip.pack(side='left', padx=5)
        self.entry_tk_ip.insert(0, "127.0.0.1")

        # Порт
        port_frame = ttk.Frame(params_frame)
        port_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(port_frame, text="Port:", width=12).pack(side='left')
        self.entry_tk_port = ttk.Entry(port_frame, width=10)
        self.entry_tk_port.pack(side='left', padx=5)
        self.entry_tk_port.insert(0, "502")

        # Slave ID — теперь с поддержкой списка
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_tk_slave = ttk.Entry(slave_frame, width=30)
        self.entry_tk_slave.pack(side='left', padx=5)
        self.entry_tk_slave.insert(0, "1,2,3")  # Пример: несколько устройств
        
        # Подсказка под полем
        ttk.Label(slave_frame, text="💡 Формат: 1,2,5-10,15", font=("Segoe UI", 8), foreground="#666").pack(side='left', padx=(10, 0))

        # Имя устройства (опционально)
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_tk_name = ttk.Entry(name_frame, width=20)
        self.entry_tk_name.pack(side='left', padx=5)
        self.entry_tk_name.insert(0, "TK_Line_01")

        # Кнопка запуска и статус
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_tk = ttk.Button(control_frame, text="🔍 Запустить проверку TK", 
                                command=self.start_tk_check)
        self.btn_tk.pack(side='left', padx=5)
        
        self.status_lbl_tk = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_tk.pack(side='left', padx=10)

        # Прогресс
        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_tk = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_tk.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_tk = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_tk.pack(side='left')

        # Результаты
        self.result_tk = scrolledtext.ScrolledText(frame, height=15, font=("Consolas", 9))
        self.result_tk.pack(fill='both', expand=True, padx=10, pady=5)
        self.result_tk.config(state='disabled')

        self._update_status_indicator('tk', 'idle')

    # ==================== ВКЛАДКА INC_ACC ====================
    def setup_inc_tab(self):
        frame = ttk.Frame(self.notebook)
        self.frame_inc = frame
        self.notebook.add(frame, text='📋 Проверка INC_ACC')

        # Панель параметров (аналогично TK)
        params_frame = ttk.LabelFrame(frame, text="Параметры подключения")
        params_frame.pack(fill='x', padx=10, pady=5)

        # IP адрес
        ip_frame = ttk.Frame(params_frame)
        ip_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(ip_frame, text="IP адрес:", width=12).pack(side='left')
        self.entry_inc_ip = ttk.Entry(ip_frame, width=20)
        self.entry_inc_ip.pack(side='left', padx=5)
        self.entry_inc_ip.insert(0, "127.0.0.1")

        # Порт
        port_frame = ttk.Frame(params_frame)
        port_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(port_frame, text="Port:", width=12).pack(side='left')
        self.entry_inc_port = ttk.Entry(port_frame, width=10)
        self.entry_inc_port.pack(side='left', padx=5)
        self.entry_inc_port.insert(0, "8081")

        # Slave ID с поддержкой диапазонов
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_inc_slave = ttk.Entry(slave_frame, width=30)
        self.entry_inc_slave.pack(side='left', padx=5)
        self.entry_inc_slave.insert(0, "1,2,3")
        ttk.Label(slave_frame, text="💡 Формат: 1,2,5-10", font=("Segoe UI", 8), foreground="#666").pack(side='left', padx=(10, 0))

        # Имя устройства
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_inc_name = ttk.Entry(name_frame, width=20)
        self.entry_inc_name.pack(side='left', padx=5)
        self.entry_inc_name.insert(0, "INC_Line_01")

        # Кнопка и статус
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_inc = ttk.Button(control_frame, text="🔍 Запустить проверку INC_ACC", 
                                 command=self.start_inc_check)
        self.btn_inc.pack(side='left', padx=5)
        
        self.status_lbl_inc = ttk.Label(control_frame, text="⚪", font=("Segoe UI Emoji", 14))
        self.status_lbl_inc.pack(side='left', padx=10)

        # Прогресс
        progress_frame = ttk.Frame(frame)
        progress_frame.pack(fill='x', padx=10, pady=2)
        self.progress_inc = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_inc.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.lbl_progress_inc = ttk.Label(progress_frame, text="Ожидание...", width=40)
        self.lbl_progress_inc.pack(side='left')

        # Результаты
        self.result_inc = scrolledtext.ScrolledText(frame, height=15, font=("Consolas", 9))
        self.result_inc.pack(fill='both', expand=True, padx=10, pady=5)
        self.result_inc.config(state='disabled')

        self._update_status_indicator('inc', 'idle')

    # ==================== ВКЛАДКА MODBUS RAW ====================
    def setup_modbus_tab(self):
        """Вкладка для универсального Modbus-опроса (TCP/COM)."""
        frame = ttk.Frame(self.notebook)
        self.frame_modbus = frame
        self.notebook.add(frame, text='🔌 ACC - TCP/COM')
        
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
        self.entry_modbus_port = ttk.Entry(addr_frame, width=10)
        self.entry_modbus_port.pack(side='left', padx=5)
        self.entry_modbus_port.insert(0, "502")
        
        # Slave и диапазон ячеек
        slave_frame = ttk.Frame(params_frame)
        slave_frame.pack(fill='x', padx=5, pady=2)
        
        ttk.Label(slave_frame, text="Slave ID:", width=12).pack(side='left')
        self.entry_modbus_slave = ttk.Entry(slave_frame, width=8)
        self.entry_modbus_slave.pack(side='left', padx=5)
        self.entry_modbus_slave.insert(0, "1")
        
        ttk.Label(slave_frame, text="Ячейки:", width=12).pack(side='left', padx=(15, 0))
        self.entry_modbus_cells = ttk.Entry(slave_frame, width=15)
        self.entry_modbus_cells.pack(side='left', padx=5)
        self.entry_modbus_cells.insert(0, "0-63")
        ttk.Label(slave_frame, text="(0-63)", font=("Segoe UI", 8), foreground="#666").pack(side='left', padx=5)
        
        # Имя устройства
        name_frame = ttk.Frame(params_frame)
        name_frame.pack(fill='x', padx=5, pady=2)
        ttk.Label(name_frame, text="Имя (опц.):", width=12).pack(side='left')
        self.entry_modbus_name = ttk.Entry(name_frame, width=20)
        self.entry_modbus_name.pack(side='left', padx=5)
        self.entry_modbus_name.insert(0, "Modbus_Device_01")
        
        # Кнопки управления
        control_frame = ttk.Frame(frame)
        control_frame.pack(fill='x', padx=10, pady=5)
        
        self.btn_modbus_start = ttk.Button(control_frame, text="🔍 Запустить опрос", 
                                        command=self.start_modbus_check)
        self.btn_modbus_start.pack(side='left', padx=5)
        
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
        
        # Результаты
        self.result_modbus = scrolledtext.ScrolledText(frame, height=12, font=("Consolas", 9))
        self.result_modbus.pack(fill='both', expand=True, padx=10, pady=5)
        self.result_modbus.config(state='disabled')
        
        self._update_status_indicator('modbus', 'idle')
        self._toggle_modbus_fields()  # Инициализация видимости полей

    def _toggle_modbus_fields(self):
        """Переключает подписи полей в зависимости от типа подключения."""
        conn = self.conn_type.get()
        if conn == "tcp":
            self.lbl_modbus_addr.config(text="IP адрес:")
            self.lbl_modbus_port.config(text="Port:")
            self.entry_modbus_addr.delete(0, tk.END)
            self.entry_modbus_addr.insert(0, "127.0.0.1")
            self.entry_modbus_port.delete(0, tk.END)
            self.entry_modbus_port.insert(0, "502")
        else:
            self.lbl_modbus_addr.config(text="COM-порт:")
            self.lbl_modbus_port.config(text="Скорость:")
            self.entry_modbus_addr.delete(0, tk.END)
            self.entry_modbus_addr.insert(0, "COM3")
            self.entry_modbus_port.delete(0, tk.END)
            self.entry_modbus_port.insert(0, "115200")

    def start_modbus_check(self):
        """Запуск проверки Modbus устройства."""
        conn_type = self.conn_type.get()
        address = self.entry_modbus_addr.get().strip()
        port_str = self.entry_modbus_port.get().strip()
        slave_str = self.entry_modbus_slave.get().strip()
        cells_str = self.entry_modbus_cells.get().strip()
        device_name = self.entry_modbus_name.get().strip() or None
        
        # Валидация
        if not address:
            messagebox.showwarning("Внимание", "Введите адрес устройства!")
            return
        try:
            port = int(port_str)
            slave = int(slave_str) if slave_str else 1
        except ValueError:
            messagebox.showerror("Ошибка", "Port и Slave ID должны быть числами!")
            return
        
        # Парсинг диапазона ячеек
        try:
            if '-' in cells_str:
                start_cell, end_cell = map(int, cells_str.split('-'))
            else:
                start_cell = end_cell = int(cells_str)
            if not (0 <= start_cell <= end_cell < 64):
                raise ValueError
        except ValueError:
            messagebox.showerror("Ошибка", "Диапазон ячеек: 0-63 (например, '0-63' или '10')")
            return
        
        # Запуск
        self.cancel_modbus_event = threading.Event()
        self.cancel_modbus_event.clear()
        
        self._update_status_indicator('modbus', 'running')
        self.btn_modbus_start.config(state='disabled')
        self.btn_modbus_stop.config(state='normal')
        self.progress_modbus['value'] = 0
        self.result_modbus.config(state='normal')
        self.result_modbus.delete('1.0', tk.END)
        self.result_modbus.insert(tk.END, f"🔄 {conn_type.upper()} подключение к {address}:{port} (Slave={slave})...\n")
        self.result_modbus.config(state='disabled')
        
        threading.Thread(
            target=self._run_modbus_check,
            args=(conn_type, address, port, slave, start_cell, end_cell, device_name),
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

    def _run_modbus_check(self, conn_type, address, port, slave, start_cell, end_cell, device_name):
        """Фоновая задача опроса."""
        try:
            def on_progress(msg, pct):
                self.queue.put(('modbus_progress', msg, pct))
            
            result = modbus_checker.check_modbus_raw(
                connection_type=conn_type,
                address=address,
                port=port,
                slave=slave,
                start_cell=start_cell,
                end_cell=end_cell,
                device_name=device_name,
                cancel_event=self.cancel_modbus_event,
                progress_callback=on_progress
            )
            self.queue.put(('modbus_result', modbus_checker.format_modbus_result(result)))
            
        except Exception as e:
            self.queue.put(('modbus_result', f"❌ Ошибка: {str(e)}"))
            self.queue.put(('modbus_error', None))
        finally:
            self.queue.put(('modbus_done', None))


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
                self.notebook.tab(self.frame_inc, text=f"{'🔄' if status=='running' else '📋'} INC_ACC")
                
        elif tab == 'modbus':  
            self.status_modbus = status
            if hasattr(self, 'status_lbl_modbus'):
                self.status_lbl_modbus.config(text=emoji)
                self.status_lbl_modbus.configure(foreground=color)
            if hasattr(self, 'lbl_progress_modbus'):
                self.lbl_progress_modbus.config(text=tooltip)
            if hasattr(self, 'frame_modbus'):
                self.notebook.tab(self.frame_modbus, text=f"{'🔄' if status=='running' else '🔌'} ACC - TCP/COM")

    # ==================== TK: Запуск ====================
    def start_tk_check(self):
        # Получаем параметры
        ip = self.entry_tk_ip.get().strip()
        port_str = self.entry_tk_port.get().strip()
        slaves_input = self.entry_tk_slave.get().strip()  # Теперь строка "1,2,5-10"
        device_name = self.entry_tk_name.get().strip() or None
        
        # Валидация
        if not ip:
            messagebox.showwarning("Внимание", "Введите IP адрес!")
            return
        try:
            port = int(port_str)
        except ValueError:
            messagebox.showerror("Ошибка", "Port должен быть числом!")
            return
        
        if not slaves_input:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID!")
            return
        
        self.cancel_tk_event.clear()
        self._update_status_indicator('tk', 'running')
        self.btn_tk.config(state='disabled')
        self.progress_tk['value'] = 0
        self.result_tk.config(state='normal')
        self.result_tk.delete('1.0', tk.END)
        self.result_tk.insert(tk.END, f"🔄 Подключение к {ip}:{port} (Slave: {slaves_input})...\n")
        self.result_tk.config(state='disabled')
        
        threading.Thread(
            target=self._run_tk_check, 
            args=(ip, port, slaves_input, device_name), 
            daemon=True, 
            name="TK_Thread"
        ).start()

    def _run_tk_check(self, ip, port, slaves_input, device_name):
        try:
            def on_progress(msg, pct):
                self.queue.put(('tk_progress', msg, pct))
            results = tk_checker.check_tk_manual(
                ip=ip,
                port=port,
                slaves=slaves_input,
                device_name=device_name,
                cancel_event=self.cancel_tk_event,
                progress_callback=on_progress
            )
            self.queue.put(('tk_result', tk_checker.format_result_for_display(results)))
        except Exception as e:
            self.queue.put(('tk_result', f"❌ Ошибка: {str(e)}"))
            self.queue.put(('tk_error', None))
        finally:
            self.queue.put(('tk_done', None))

    # ==================== INC_ACC: Запуск ====================
    # (Оставляем как было — с конфигом, или тоже можно переделать на ручной ввод)
    def start_inc_check(self):
        ip = self.entry_inc_ip.get().strip()
        port_str = self.entry_inc_port.get().strip()
        slaves_input = self.entry_inc_slave.get().strip()
        # angle_str = self.entry_inc_angle.get().strip()
        device_name = self.entry_inc_name.get().strip() or None
        
        if not ip:
            messagebox.showwarning("Внимание", "Введите IP адрес!")
            return
        try:
            port = int(port_str)
            # angle = float(angle_str) if angle_str else 0
        except ValueError:
            messagebox.showerror("Ошибка", "Port и Угол должны быть числами!")
            return
        if not slaves_input:
            messagebox.showwarning("Внимание", "Введите хотя бы один Slave ID!")
            return
        
        self.cancel_inc_event.clear()
        self._update_status_indicator('inc', 'running')
        self.btn_inc.config(state='disabled')
        self.progress_inc['value'] = 0
        self.result_inc.config(state='normal')
        self.result_inc.delete('1.0', tk.END)
        self.result_inc.insert(tk.END, f"🔄 Подключение к {ip}:{port} (Slave: {slaves_input}) ...\n")
        self.result_inc.config(state='disabled')
        
        threading.Thread(
            target=self._run_inc_check,
            args=(ip, port, slaves_input, device_name),
            daemon=True, name="INC_Thread"
        ).start()

    def _run_inc_check(self, ip, port, slaves_input, device_name):
        try:
            def on_progress(msg, pct):
                self.queue.put(('inc_progress', msg, pct))
            results = inc_checker.check_inc_manual(
                ip=ip, port=port, slaves=slaves_input, 
                device_name=device_name, cancel_event=self.cancel_inc_event,
                progress_callback=on_progress
            )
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
                
                # === INC_ACC события ===
                elif etype == 'inc_result':
                    self.result_inc.config(state='normal')
                    self.result_inc.insert(tk.END, event[1] + "\n")
                    self.result_inc.see(tk.END)
                    self.result_inc.config(state='disabled')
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

                # === MODBUS события ===
                elif etype == 'modbus_result':
                    self.result_modbus.config(state='normal')
                    self.result_modbus.insert(tk.END, event[1] + "\n")
                    self.result_modbus.see(tk.END)
                    self.result_modbus.config(state='disabled')
                elif etype == 'modbus_progress':
                    if hasattr(self, 'progress_modbus'):
                        self.progress_modbus['value'] = event[2]
                    if hasattr(self, 'lbl_progress_modbus'):
                        self.lbl_progress_modbus.config(text=f"{event[1]} ({int(event[2])}%)")
                elif etype == 'modbus_error':
                    self._update_status_indicator('modbus', 'error')
                elif etype == 'modbus_done':
                    if hasattr(self, 'frame_modbus'):
                        self.notebook.tab(self.frame_modbus, text='🔌 ACC - TCP/COM')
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
            if hasattr(self, 'cancel_modbus_event'): 
                self.cancel_modbus_event.set()
            self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = AsyncApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()