"""
Модуль для опроса устройств по Modbus.
Поддерживает: TCP (socket) и COM (pyserial) подключения.
"""
import struct
import binascii
import time
import logging
import threading
import socket
from typing import Union, Optional

try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False
    serial = None

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Константы протокола
FUNCTION_CODE = 203
PACKET_SIZE = 280
VALUES_PER_CELL = 32  # 128 bytes / 4 bytes per float
TOTAL_CELLS = 64
DEFAULT_TIMEOUT = 5
DEFAULT_BAUDRATE = 115200
DEFAULT_SLOW_CELL_MS = 500
DEVICE_SI_REGISTER = 27
MODBUS_FUNC_READ_HOLDING = 0x03

def hex_convert(value: int) -> str:
    """Конвертирует целое число в hex-строку (2 символа)."""
    return format(int(value), '02x')


def crc16_ccitt(data: bytes, poly: int = 0x1021) -> int:
    """Расчёт CRC16-CCITT (полином 0x1021, init 0xFFFF)."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ poly
            else:
                crc = crc << 1
            crc &= 0xFFFF
    return crc


def reverse_byte_order(data: Union[bytes, int]) -> bytes:
    """Меняет порядок байт в данных (big-endian ↔ little-endian)."""
    if isinstance(data, int):
        data = data.to_bytes(2, byteorder='big')
    ba = bytearray(data)
    ba.reverse()
    return bytes(ba)


def build_modbus_request(slave: int, memory_cell: int, packets: int = 1) -> bytes:
    """Формирует запрос: [Slave][Func][Addr][Count][CRC]."""
    slave_hex = hex_convert(slave)
    func_hex = hex_convert(FUNCTION_CODE)
    addr_hex = hex_convert(memory_cell)
    count_hex = hex_convert(packets)
    
    message = slave_hex + func_hex + addr_hex + count_hex
    data = bytes.fromhex(message)
    
    # Расчёт и добавление CRC
    checksum = crc16_ccitt(data)
    checksum_swapped = reverse_byte_order(checksum)
    checksum_hex = format(int.from_bytes(checksum_swapped, byteorder='big'), "04X")
    
    return binascii.unhexlify(message + checksum_hex)


def build_holding_register_request(slave: int, register_addr: int, count: int = 1) -> bytes:
    """Строит стандартный Modbus-RTU запрос чтения holding-регистров (0x03)."""
    frame = bytes([
        slave & 0xFF,
        MODBUS_FUNC_READ_HOLDING,
        (register_addr >> 8) & 0xFF,
        register_addr & 0xFF,
        (count >> 8) & 0xFF,
        count & 0xFF,
    ])
    checksum = crc16_ccitt(frame)
    return frame + reverse_byte_order(checksum)


def _read_exact(
    connection: Union[socket.socket, 'serial.Serial'],
    is_tcp: bool,
    size: int,
    timeout: float = DEFAULT_TIMEOUT
) -> bytes:
    """Читает ровно size байт или меньше по таймауту."""
    data = b""
    started = time.time()
    while len(data) < size and (time.time() - started) <= timeout:
        try:
            chunk = connection.recv(size - len(data)) if is_tcp else connection.read(size - len(data))
        except Exception:
            break
        if not chunk:
            break
        data += chunk
    return data


def read_device_si_register(
    connection: Union[socket.socket, 'serial.Serial'],
    is_tcp: bool,
    slave: int,
    register_addr: int = DEVICE_SI_REGISTER
) -> Optional[int]:
    """
    Пытается прочитать номер СИ из holding-регистра.
    Возвращает None, если устройство не поддерживает запрос.
    """
    request = build_holding_register_request(slave, register_addr, count=1)
    for _ in range(3):
        try:
            if is_tcp:
                connection.sendall(request)
            else:
                connection.reset_input_buffer()
                connection.write(request)

            header = _read_exact(connection, is_tcp, 3)
            if len(header) < 3:
                continue

            slave_rx, func_rx, count_or_exc = header[0], header[1], header[2]
            if slave_rx != (slave & 0xFF):
                continue

            # Exception response: [slave][0x83][exception_code][crc_lo][crc_hi]
            if func_rx == (MODBUS_FUNC_READ_HOLDING | 0x80):
                _read_exact(connection, is_tcp, 2)
                continue

            if func_rx != MODBUS_FUNC_READ_HOLDING or count_or_exc < 2:
                continue

            tail = _read_exact(connection, is_tcp, count_or_exc + 2)  # data + crc
            if len(tail) < count_or_exc + 2:
                continue

            data = tail[:count_or_exc]
            return struct.unpack(">H", data[:2])[0]
        except Exception:
            continue
    return None


def parse_modbus_response(response: bytes, expected_slave: int) -> Optional[dict]:
    """Парсит ответ устройства, возвращает данные или None при ошибке."""
    if len(response) < PACKET_SIZE + 2:  # +2 для заголовка Slave+Func
        return None
    
    # Проверка заголовка
    header = response[:2].hex()
    expected_header = hex_convert(expected_slave) + hex_convert(FUNCTION_CODE)
    if header != expected_header:
        return None
    
    # Пропускаем заголовок
    payload = response[2:2+PACKET_SIZE]
    if len(payload) < PACKET_SIZE:
        return None
    
    # Извлечение данных
    x_bytes = payload[0:128]   # 32 float по оси X
    y_bytes = payload[128:256] # 32 float по оси Y
    error_bytes = payload[268:270]
    
    # Декодирование float (little-endian)
    x_values = [struct.unpack('<f', x_bytes[i:i+4])[0] for i in range(0, len(x_bytes), 4)]
    y_values = [struct.unpack('<f', y_bytes[i:i+4])[0] for i in range(0, len(y_bytes), 4)]
    error_count = struct.unpack('<H', error_bytes)[0]
    
    return {
        "x": x_values,
        "y": y_values,
        "error_count": error_count,
        "timestamp": time.time()
    }


def connect_tcp(ip: str, port: int, timeout: float) -> Optional[socket.socket]:
    """Устанавливает TCP соединение."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((ip, port))
        logger.info(f"TCP подключено: {ip}:{port}")
        return sock
    except Exception as e:
        logger.error(f"TCP ошибка подключения: {e}")
        return None


def _normalize_serial_settings(serial_settings: dict | None):
    settings = serial_settings or {}
    parity = str(settings.get("parity", "N")).strip().upper() or "N"
    stopbits = settings.get("stopbits", 1)
    bytesize = settings.get("bytesize", 8)
    try:
        stopbits = float(stopbits)
    except (TypeError, ValueError):
        stopbits = 1
    try:
        bytesize = int(bytesize)
    except (TypeError, ValueError):
        bytesize = 8
    if not SERIAL_AVAILABLE:
        return parity, stopbits, bytesize
    parity_map = {
        "N": serial.PARITY_NONE,
        "E": serial.PARITY_EVEN,
        "O": serial.PARITY_ODD,
        "M": serial.PARITY_MARK,
        "S": serial.PARITY_SPACE,
    }
    stopbits_map = {
        1.0: serial.STOPBITS_ONE,
        1.5: serial.STOPBITS_ONE_POINT_FIVE,
        2.0: serial.STOPBITS_TWO,
    }
    bytesize_map = {
        5: serial.FIVEBITS,
        6: serial.SIXBITS,
        7: serial.SEVENBITS,
        8: serial.EIGHTBITS,
    }
    return (
        parity_map.get(parity, serial.PARITY_NONE),
        stopbits_map.get(stopbits, serial.STOPBITS_ONE),
        bytesize_map.get(bytesize, serial.EIGHTBITS),
    )


def connect_com(port: str, baudrate: int, timeout: float, serial_settings: dict | None = None) -> Optional['serial.Serial']:
    """Устанавливает COM-соединение."""
    if not SERIAL_AVAILABLE:
        logger.error("Библиотека pyserial не установлена. Выполните: pip install pyserial")
        return None
    try:
        # Нормализация имени порта для Windows
        if port.startswith("COM") and not port.startswith("\\\\.\\"):
            port = f"\\\\.\\{port}"

        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        
        ser = serial.Serial(
            port=port,
            baudrate=baudrate,
            timeout=timeout,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize
        )
        logger.info(f"COM подключено: {port} @ {baudrate}")
        return ser
    except Exception as e:
        logger.error(f"COM ошибка подключения: {e}")
        return None


def read_memory_cells(
    connection: Union[socket.socket, 'serial.Serial'],
    is_tcp: bool,
    slave: int,
    start_cell: int,
    end_cell: int,
    slow_threshold_ms: int,
    cancel_event: threading.Event,
    progress_callback: Optional[callable] = None
) -> dict:
    """
    Читает ячейки памяти устройства.
    Возвращает агрегированные результаты.
    """
    x_all = []
    y_all = []
    errors = []
    cell_timings = []
    slow_cells = []
    total_cells = end_cell - start_cell + 1
    
    for cell_idx in range(start_cell, end_cell + 1):
        cell_start_ts = time.perf_counter()
        if cancel_event and cancel_event.is_set():
            return {"error": "Операция отменена", "success": False}
        
        # Формирование и отправка запроса
        request = build_modbus_request(slave, cell_idx)
        
        # Попытка обмена (до 3 раз)
        response = None
        for attempt in range(3):
            try:
                if is_tcp:
                    connection.sendall(request)
                else:
                    connection.reset_input_buffer()
                    connection.write(request)
                
                # Чтение ответа
                response = b''
                start_read = time.time()
                while len(response) < PACKET_SIZE + 2:
                    if cancel_event and cancel_event.is_set():
                        return {"error": "Операция отменена", "success": False}
                    if time.time() - start_read > DEFAULT_TIMEOUT:
                        break
                    
                    if is_tcp:
                        part = connection.recv(PACKET_SIZE + 2)
                    else:
                        part = connection.read(PACKET_SIZE + 2)
                    
                    if not part:
                        break
                    response += part
                
                if len(response) >= PACKET_SIZE + 2:
                    break
                    
            except Exception as e:
                logger.warning(f"Попытка {attempt+1} failed: {e}")
                time.sleep(5)
                continue
        
        if not response or len(response) < PACKET_SIZE + 2:
            elapsed_ms = round((time.perf_counter() - cell_start_ts) * 1000, 2)
            errors.append(f"Cell {cell_idx}: No response ({elapsed_ms} ms)")
            cell_timings.append({"cell": cell_idx, "elapsed_ms": elapsed_ms, "status": "no_response"})
            if elapsed_ms >= slow_threshold_ms:
                slow_cells.append({"cell": cell_idx, "elapsed_ms": elapsed_ms, "status": "no_response"})
            continue
        
        # Парсинг ответа
        parsed = parse_modbus_response(response, slave)
        elapsed_ms = round((time.perf_counter() - cell_start_ts) * 1000, 2)
        if parsed:
            x_all.extend(parsed["x"])
            y_all.extend(parsed["y"])
            timing_status = "ok"
            if parsed["error_count"] > 0:
                errors.append(f"Cell {cell_idx}: device errors={parsed['error_count']}")
                timing_status = "device_error"
        else:
            errors.append(f"Cell {cell_idx}: Parse error")
            timing_status = "parse_error"

        cell_timings.append({"cell": cell_idx, "elapsed_ms": elapsed_ms, "status": timing_status})
        if elapsed_ms >= slow_threshold_ms:
            slow_cells.append({"cell": cell_idx, "elapsed_ms": elapsed_ms, "status": timing_status})
        
        # Обновление прогресса
        if progress_callback:
            pct = (cell_idx - start_cell + 1) / total_cells * 100
            progress_callback(f"Ячейка {cell_idx}/{end_cell} ({elapsed_ms:.1f} ms)", pct)
    
    expected_values = total_cells * VALUES_PER_CELL
    min_success_values = int(expected_values * 0.9)  # Допускаем 10% потерь

    return {
        "x": x_all,
        "y": y_all,
        "errors": errors,
        "cell_timings": cell_timings,
        "slow_cells": slow_cells,
        "slow_threshold_ms": slow_threshold_ms,
        "expected_values": expected_values,
        "success": len(x_all) >= min_success_values and len(y_all) >= min_success_values
    }


def calculate_statistics(values: list[float]) -> dict:
    """Вычисляет статистику для списка значений."""
    if not values:
        return {"min": None, "max": None, "avg": None, "count": 0}
    return {
        "min": round(min(values), 6),
        "max": round(max(values), 6),
        "avg": round(sum(values) / len(values), 6),
        "count": len(values)
    }


def check_modbus_raw(
    connection_type: str,  # "tcp" или "com"
    address: str,          # IP или COM-порт
    port: int,             # TCP-порт или baudrate
    slave: int,
    start_cell: int = 0,
    end_cell: int = TOTAL_CELLS - 1,
    slow_threshold_ms: int = DEFAULT_SLOW_CELL_MS,
    device_name: str = None,
    serial_settings: dict | None = None,
    cancel_event: threading.Event = None,
    progress_callback: callable = None
) -> dict:
    """
    Основная функция проверки устройства.
    """
    if device_name is None:
        device_name = f"MODBUS@{address}"
    
    expected_values = (end_cell - start_cell + 1) * VALUES_PER_CELL
    result = {
        "device": device_name,
        "connection": f"{connection_type.upper()}:{address}:{port}",
        "slave": slave,
        "device_si": None,
        "success": False,
        "errors": [],
        "statistics": {},
        "read_range": {
            "start_cell": start_cell,
            "end_cell": end_cell
        },
        "expected_values": expected_values,
        "raw_values": {"x": [], "y": []},
        "timing": {},
        "slow_cells": [],
        "cell_timings": [],
        "timestamp": time.time()
    }
    
    # Подключение
    if connection_type.lower() == "tcp":
        conn = connect_tcp(address, port, DEFAULT_TIMEOUT)
        is_tcp = True
    else:
        conn = connect_com(address, port, DEFAULT_TIMEOUT, serial_settings=serial_settings)
        is_tcp = False
    
    if not conn:
        result["errors"].append(f"Connection failed: {address}:{port}")
        return result
    
    try:
        if cancel_event and cancel_event.is_set():
            result["errors"].append("Отменено перед прочтением")
            return result

        # Доп. идентификация устройства (не влияет на успешность основного опроса)
        result["device_si"] = read_device_si_register(conn, is_tcp, slave, DEVICE_SI_REGISTER)
        
        # Чтение данных
        logger.info(f"Чтение ячеек {start_cell}-{end_cell} (Slave={slave})...")
        read_result = read_memory_cells(
            connection=conn,
            is_tcp=is_tcp,
            slave=slave,
            start_cell=start_cell,
            end_cell=end_cell,
            slow_threshold_ms=slow_threshold_ms,
            cancel_event=cancel_event,
            progress_callback=progress_callback
        )
        
        if cancel_event and cancel_event.is_set():
            result["errors"].append("Отменено во время чтения")
            return result
        
        # Обработка результатов
        if read_result.get("success"):
            result["success"] = True
            result["statistics"] = {
                "x": calculate_statistics(read_result["x"]),
                "y": calculate_statistics(read_result["y"]),
                "total_read": len(read_result["x"])
            }
            result["raw_values"] = {
                "x": read_result.get("x", []),
                "y": read_result.get("y", [])
            }
        else:
            result["errors"].extend(read_result.get("errors", []))
            result["statistics"] = {
                "x": calculate_statistics(read_result.get("x", [])),
                "y": calculate_statistics(read_result.get("y", [])),
                "total_read": len(read_result.get("x", []))
            }
            result["raw_values"] = {
                "x": read_result.get("x", []),
                "y": read_result.get("y", [])
            }
        
        cell_timings = read_result.get("cell_timings", [])
        if isinstance(cell_timings, list):
            timing_values = [entry.get("elapsed_ms", 0.0) for entry in cell_timings if isinstance(entry, dict)]
            timing_stats = calculate_statistics(timing_values)
            result["timing"] = {
                "threshold_ms": read_result.get("slow_threshold_ms", slow_threshold_ms),
                "count": timing_stats.get("count", 0),
                "min_ms": timing_stats.get("min"),
                "max_ms": timing_stats.get("max"),
                "avg_ms": timing_stats.get("avg"),
            }
            result["cell_timings"] = cell_timings
            result["slow_cells"] = read_result.get("slow_cells", [])

        if read_result.get("errors"):
            result["errors"].extend(read_result["errors"])
            
    except Exception as e:
        logger.error(f"Ошибка при чтении: {e}", exc_info=True)
        result["errors"].append(f"Runtime error: {str(e)}")
    finally:
        # Закрытие соединения
        try:
            if is_tcp:
                conn.close()
            else:
                if conn.is_open:
                    conn.close()
        except:
            pass
    
    return result


def format_modbus_result(result: dict) -> str:
    """Форматирует результат для вывода в GUI."""
    lines = []
    
    # Заголовок
    status = "✅" if result.get("success") else "❌"
    lines.append(f"{status} {result['device']} ({result['connection']})")
    lines.append(f"   Slave: {result['slave']} | 🕐 {time.strftime('%H:%M:%S', time.localtime(result['timestamp']))}")
    si_value = result.get("device_si")
    lines.append(f"   🏷️ Номер СИ: {si_value if si_value is not None else '—'}")
    
    # Статистика
    stats = result.get("statistics", {})
    if stats.get("x") and stats["x"]["count"] > 0:
        x = stats["x"]
        y = stats["y"]
        lines.append(f"   📊 Прочитано: {x['count']} значений")
        lines.append(f"   📈 X: min={x['min']}, max={x['max']}, avg={x['avg']}")
        lines.append(f"   📉 Y: min={y['min']}, max={y['max']}, avg={y['avg']}")
    else:
        lines.append(f"   ⚠️ Нет данных для статистики")

    timing = result.get("timing", {}) if isinstance(result.get("timing"), dict) else {}
    slow_cells = result.get("slow_cells", []) if isinstance(result.get("slow_cells"), list) else []
    if timing.get("count", 0):
        lines.append(
            "   ⏱ Тайминг: "
            f"avg={timing.get('avg_ms', '—')} ms, "
            f"max={timing.get('max_ms', '—')} ms, "
            f"min={timing.get('min_ms', '—')} ms"
        )
        lines.append(
            f"   🚦 Медленных ячеек (>{timing.get('threshold_ms', DEFAULT_SLOW_CELL_MS)} ms): {len(slow_cells)}"
        )
        for entry in slow_cells[:12]:
            if not isinstance(entry, dict):
                continue
            lines.append(
                f"      • Cell {entry.get('cell', '—')}: {entry.get('elapsed_ms', '—')} ms ({entry.get('status', '—')})"
            )
        if len(slow_cells) > 12:
            lines.append(f"      • ... ещё {len(slow_cells) - 12}")
    
    # Ошибки (если есть)
    if result.get("errors"):
        lines.append(f"   ⚠️ Ошибки ({len(result['errors'])}):")
        for err in result["errors"]:
            lines.append(f"      • {err}")
    
    lines.append("-" * 60)
    return "\n".join(lines)