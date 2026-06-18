from pymodbus.client import ModbusTcpClient as ModbusClient
from pymodbus.client import ModbusSerialClient
from pymodbus.transaction import ModbusRtuFramer
from pymodbus.exceptions import ModbusException, ConnectionException
import struct
import math
import time
import logging
import threading
from checkers import modbus_checker

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def deg2rad(degrees: float) -> float:
    """Перевод градусов в радианы."""
    return degrees * math.pi / 180


def func_routed(f_x: float, f_y: float, angle: float = 0) -> tuple[float, float]:
    """Вращает вектор (f_x, f_y) на заданный угол против часовой стрелки."""
    rad_angle = deg2rad(angle)
    cos_a, sin_a = math.cos(rad_angle), math.sin(rad_angle)
    new_x = f_x * cos_a + f_y * sin_a
    new_y = f_y * cos_a - f_x * sin_a
    return new_x, new_y


def decode_inc_registers(registers: list[int]) -> tuple[int, int]:
    """Декодирует 4 регистра Modbus в значения X и Y (little-endian word order)."""
    # registers[0]=X_lo, [1]=X_hi, [2]=Y_lo, [3]=Y_hi
    x_bytes = struct.pack("<H", registers[0]) + struct.pack("<H", registers[1])
    y_bytes = struct.pack("<H", registers[2]) + struct.pack("<H", registers[3])
    return struct.unpack("<i", x_bytes)[0], struct.unpack("<i", y_bytes)[0]


def parse_slave_list(slave_input: str) -> list[int]:
    """Парсит строку Slave ID в список: '1,2,5-10' → [1,2,5,6,7,8,9,10]"""
    if not slave_input:
        return [1]
    
    slaves = set()
    parts = slave_input.replace(' ', '').split(',')
    
    for part in parts:
        if '-' in part:
            try:
                start, end = map(int, part.split('-'))
                slaves.update(range(start, end + 1))
            except ValueError:
                continue
        else:
            try:
                slaves.add(int(part))
            except ValueError:
                continue
    
    return sorted(slaves) if slaves else [1]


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
    return parity, stopbits, bytesize


def _create_client(connection_type: str, address: str, port: int, serial_settings: dict | None = None):
    if connection_type == "com":
        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        return ModbusSerialClient(
            port=address,
            baudrate=port,
            framer=ModbusRtuFramer,
            timeout=3,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
        )
    return ModbusClient(
        host=address,
        port=port,
        framer=ModbusRtuFramer,
        timeout=3,
        retries=1
    )


def _read_via_acc_raw_fallback(
    address: str,
    port: int,
    slave: int,
    angle: float,
    device_name: str,
    connection_type: str,
    serial_settings: dict | None = None,
    cancel_event: threading.Event = None,
) -> dict:
    """
    Fallback для ACC-совместимых устройств: чтение через raw Function 203 (ячейка 0).
    """
    raw_result = modbus_checker.check_modbus_raw(
        connection_type=connection_type,
        address=address,
        port=port,
        slave=slave,
        start_cell=0,
        end_cell=0,
        device_name=device_name,
        serial_settings=serial_settings,
        cancel_event=cancel_event,
        progress_callback=None,
    )
    if not raw_result.get("success"):
        fallback_errors = raw_result.get("errors", [])
        err_text = "; ".join(fallback_errors) if fallback_errors else "ACC raw fallback failed"
        return {
            "error": err_text,
            "success": False,
            "device": device_name,
        }

    values = raw_result.get("raw_values", {})
    x_vals = values.get("x", []) if isinstance(values, dict) else []
    y_vals = values.get("y", []) if isinstance(values, dict) else []
    if not x_vals or not y_vals:
        return {
            "error": "ACC raw fallback: пустые данные X/Y",
            "success": False,
            "device": device_name,
        }

    x_raw = float(x_vals[0])
    y_raw = float(y_vals[0])
    x_rot, y_rot = func_routed(x_raw, y_raw, angle=angle)

    return {
        "success": True,
        "device": device_name,
        "connection_type": connection_type,
        "address": address,
        "ip": f"{address}:{port}",
        "slave": slave,
        "device_si": raw_result.get("device_si"),
        "raw": {"x": round(x_raw, 6), "y": round(y_raw, 6)},
        "rotated": {"x": round(x_rot, 6), "y": round(y_rot, 6)},
        "measure": {"x": round(x_rot, 3), "y": round(y_rot, 3)},
        "angle": angle,
        "timestamp": int(time.time()),
        "source": "acc-raw203-fallback",
    }


def read_inc_device_manual(
    address: str,
    port: int,
    slave: int,
    angle: float = 0,
    device_name: str = None,
    cancel_event: threading.Event = None,
    connection_type: str = "tcp",
    serial_settings: dict | None = None,
) -> dict:
    """Чтение данных с одного INC_ACC устройства по заданным параметрам."""
    if device_name is None:
        device_name = f"INC@{connection_type.upper()}:{address}:{port}(S{slave})"
    
    try:
        if cancel_event and cancel_event.is_set():
            return {"error": "Операция отменена", "success": False, "device": device_name}
        
        client = _create_client(connection_type, address, port, serial_settings=serial_settings)
        
        if not client.connect():
            return {
                "error": f"Connection failed: {connection_type.upper()}:{address}:{port}",
                "success": False,
                "device": device_name
            }
        
        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена", "success": False, "device": device_name}
        
        # Чтение измерений (регистры 0..3) и номера СИ (регистр 27)
        result = client.read_holding_registers(0, 4, slave=slave)
        fmw_result = client.read_holding_registers(27, 1, slave=slave)
        client.close()

        device_si = None
        if fmw_result is not None and not fmw_result.isError() and getattr(fmw_result, "registers", None):
            device_si = fmw_result.registers[0]

        # Если прямой INC read не удался, пробуем ACC raw203 fallback.
        if result.isError() or len(getattr(result, "registers", [])) < 4:
            fallback = _read_via_acc_raw_fallback(
                address=address,
                port=port,
                slave=slave,
                angle=angle,
                device_name=device_name,
                connection_type=connection_type,
                serial_settings=serial_settings,
                cancel_event=cancel_event,
            )
            if fallback.get("success"):
                if fallback.get("device_si") is None and device_si is not None:
                    fallback["device_si"] = device_si
                return fallback
            root_error = f"Read error: {result}" if result.isError() else f"Недостаточно регистров: {len(getattr(result, 'registers', []))}/4"
            return {
                "error": f"{root_error}; fallback: {fallback.get('error', 'unknown')}",
                "success": False,
                "device": device_name,
            }

        # Декодирование и расчёт
        x_raw, y_raw = decode_inc_registers(result.registers)
        x_rot, y_rot = func_routed(float(x_raw), float(y_raw), angle=angle)
        
        measure_x = x_rot / 1000 / 3600
        measure_y = y_rot / 1000 / 3600
        
        return {
            "success": True,
            "device": device_name,
            "connection_type": connection_type,
            "address": address,
            "ip": f"{address}:{port}",
            "slave": slave,
            "device_si": device_si,
            "raw": {"x": x_raw, "y": y_raw},
            "rotated": {"x": round(x_rot, 2), "y": round(y_rot, 2)},
            "measure": {"x": round(measure_x, 3), "y": round(measure_y, 3)},
            "angle": angle,
            "timestamp": int(time.time()),
            "source": "inc-holding-registers",
        }
        
    except (ConnectionException, ModbusException) as e:
        return {"error": f"Modbus error: {str(e)}", "success": False, "device": device_name}
    except Exception as e:
        logger.error(f"Критическая ошибка {device_name}: {str(e)}", exc_info=True)
        return {"error": str(e), "success": False, "device": device_name}


def check_inc_manual(
    ip: str,
    port: int,
    slaves: str | list[int] = "1",
    angle: float = 0,
    device_name: str = None,
    cancel_event: threading.Event = None,
    progress_callback: callable = None,
    connection_type: str = "tcp",
    serial_settings: dict | None = None,
) -> list[dict]:
    """
    Проверка INC_ACC устройств с ручными параметрами.
    slaves: строка "1,2,5-10" или список [1,2,5,6,7,8,9,10]
    """
    slave_list = parse_slave_list(slaves) if isinstance(slaves, str) else list(slaves)
    
    if not ip or not port or not slave_list:
        return [{"error": "IP, Port и Slave ID обязательны", "success": False}]
    
    if device_name is None:
        device_name = f"INC@{connection_type.upper()}:{ip}:{port}"
    
    results = []
    total = len(slave_list)
    
    for idx, slave in enumerate(slave_list):
        if cancel_event and cancel_event.is_set():
            logger.info("Операция INC_ACC отменена")
            break
        
        slave_name = f"{device_name} (Slave={slave})"
        logger.info(f"[{idx+1}/{total}] Опрос {slave_name}...")
        
        result = read_inc_device_manual(
            address=ip,
            port=port,
            slave=slave,
            angle=angle,
            device_name=slave_name,
            cancel_event=cancel_event,
            connection_type=connection_type,
            serial_settings=serial_settings,
        )
        results.append(result)
        
        if progress_callback:
            status = "✓" if result.get("success") else "✗"
            pct = (idx + 1) / total * 100
            progress_callback(f"{status} Slave {slave}", pct)
    
    return results if results else [{"error": "No results", "success": False}]


def format_inc_result(results: list[dict]) -> str:
    """Форматирование результатов для GUI."""
    output = []
    success_count = sum(1 for r in results if r.get("success"))
    
    if len(results) > 1:
        output.append(f"📊 Всего устройств: {len(results)} | Успешно: {success_count}\n")
        output.append("=" * 60 + "\n")
    
    for res in results:
        if res.get("success"):
            m = res["measure"]
            output.append(f"✅ {res['device']} ({res['ip']})")
            source = res.get("source")
            if source:
                output.append(f"   🔎 Source: {source}")
            si_text = res.get("device_si")
            output.append(f"   🏷️ Номер СИ: {si_text if si_text is not None else '—'}")
            output.append(f"   🎯 X: {m['x']:.3f} | Y: {m['y']:.3f}")
            if res.get("angle") and res["angle"] != 0:
                output.append(f"   🔄 Угол: {res['angle']}°")
            output.append(f"   🕐 {time.strftime('%H:%M:%S', time.localtime(res['timestamp']))}")
        else:
            output.append(f"❌ {res.get('device', 'Unknown')}: {res.get('error', 'Unknown error')}")
        output.append("-" * 60)
    
    return "\n".join(output) if output else "⚠️ Нет данных"