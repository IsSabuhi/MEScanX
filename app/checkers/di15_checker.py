import logging
import math
import struct
import threading
import time
from typing import Callable, Optional

from pymodbus.client import ModbusSerialClient
from pymodbus.client import ModbusTcpClient as ModbusClient
from pymodbus.exceptions import ConnectionException, ModbusException
from pymodbus.transaction import ModbusRtuFramer

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def deg2rad(degrees: float) -> float:
    return degrees * math.pi / 180


def func_routed(f_x: float, f_y: float, angle: float = 0) -> tuple[float, float]:
    rad_angle = deg2rad(angle)
    cos_a, sin_a = math.cos(rad_angle), math.sin(rad_angle)
    new_x = f_x * cos_a + f_y * sin_a
    new_y = f_y * cos_a - f_x * sin_a
    return new_x, new_y


def decode_di15_registers(registers: list[int]) -> tuple[int, int]:
    x_bytes = struct.pack("<H", registers[0]) + struct.pack("<H", registers[1])
    y_bytes = struct.pack("<H", registers[2]) + struct.pack("<H", registers[3])
    return struct.unpack("<i", x_bytes)[0], struct.unpack("<i", y_bytes)[0]


def parse_slave_list(slave_input: str) -> list[int]:
    if not slave_input:
        return [1]
    slaves = set()
    parts = slave_input.replace(" ", "").split(",")
    for part in parts:
        if "-" in part:
            try:
                start, end = map(int, part.split("-"))
                slaves.update(range(start, end + 1))
            except ValueError:
                continue
        else:
            try:
                slaves.add(int(part))
            except ValueError:
                continue
    return sorted(s for s in slaves if 1 <= s <= 247) or [1]


def _create_client(connection_type: str, address: str, port: int):
    if connection_type == "com":
        return ModbusSerialClient(
            port=address,
            baudrate=port,
            framer=ModbusRtuFramer,
            timeout=3,
        )
    return ModbusClient(
        host=address,
        port=port,
        framer=ModbusRtuFramer,
        timeout=3,
        retries=1,
    )


def read_di15_device_manual(
    address: str,
    port: int,
    slave: int,
    angle: float = 0,
    device_name: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    connection_type: str = "tcp",
) -> dict:
    if device_name is None:
        device_name = f"DI15@{connection_type.upper()}:{address}:{port}(S{slave})"
    try:
        if cancel_event and cancel_event.is_set():
            return {"error": "Операция отменена", "success": False, "device": device_name}

        client = _create_client(connection_type, address, port)
        if not client.connect():
            return {
                "error": f"Connection failed: {connection_type.upper()}:{address}:{port}",
                "success": False,
                "device": device_name,
            }

        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена", "success": False, "device": device_name}

        # Базовый каркас DI15: сейчас чтение как у инклинометра (4 регистра c 0 адреса).
        # Позже можно заменить на ваши реальные регистры/декодер.
        result = client.read_holding_registers(0, 4, slave=slave)
        client.close()
        if result.isError():
            return {"error": f"Read error: {result}", "success": False, "device": device_name}
        if len(result.registers) < 4:
            return {"error": f"Недостаточно регистров: {len(result.registers)}/4", "success": False, "device": device_name}

        x_raw, y_raw = decode_di15_registers(result.registers)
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
            "raw": {"x": x_raw, "y": y_raw},
            "rotated": {"x": round(x_rot, 2), "y": round(y_rot, 2)},
            "measure": {"x": round(measure_x, 3), "y": round(measure_y, 3)},
            "angle": angle,
            "timestamp": int(time.time()),
        }
    except (ConnectionException, ModbusException) as e:
        return {"error": f"Modbus error: {str(e)}", "success": False, "device": device_name}
    except Exception as e:
        logger.error(f"Критическая ошибка {device_name}: {str(e)}", exc_info=True)
        return {"error": str(e), "success": False, "device": device_name}


def check_di15_manual(
    ip: str,
    port: int,
    slaves: str | list[int] = "1",
    angle: float = 0,
    device_name: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str, float], None]] = None,
    connection_type: str = "tcp",
) -> list[dict]:
    if isinstance(slaves, str):
        slave_list = parse_slave_list(slaves)
    else:
        parsed = []
        for value in slaves:
            try:
                sid = int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= sid <= 247:
                parsed.append(sid)
        slave_list = sorted(set(parsed))

    if not ip or not port or not slave_list:
        return [{"error": "IP, Port и Slave ID обязательны", "success": False}]
    if device_name is None:
        device_name = f"DI15@{connection_type.upper()}:{ip}:{port}"

    results = []
    total = len(slave_list)
    for idx, slave in enumerate(slave_list):
        if cancel_event and cancel_event.is_set():
            logger.info("Операция DI15 отменена")
            break
        slave_name = f"{device_name} (Slave={slave})"
        result = read_di15_device_manual(
            address=ip,
            port=port,
            slave=slave,
            angle=angle,
            device_name=slave_name,
            cancel_event=cancel_event,
            connection_type=connection_type,
        )
        results.append(result)
        if progress_callback:
            status = "✓" if result.get("success") else "✗"
            progress_callback(f"{status} Slave {slave}", (idx + 1) / total * 100)
    return results if results else [{"error": "No results", "success": False}]


def format_di15_result(results: list[dict]) -> str:
    output = []
    success_count = sum(1 for r in results if r.get("success"))
    if len(results) > 1:
        output.append(f"📊 Всего устройств: {len(results)} | Успешно: {success_count}\n")
        output.append("=" * 60 + "\n")
    for res in results:
        if res.get("success"):
            m = res.get("measure", {})
            output.append(f"✅ {res.get('device', 'DI15')} ({res.get('ip', '—')})")
            output.append(f"   🎯 X: {m.get('x', '—')} | Y: {m.get('y', '—')}")
            output.append(f"   🕐 {time.strftime('%H:%M:%S', time.localtime(res.get('timestamp', time.time())))}")
        else:
            output.append(f"❌ {res.get('device', 'Unknown')}: {res.get('error', 'Unknown error')}")
        output.append("-" * 60)
    return "\n".join(output) if output else "⚠️ Нет данных"
