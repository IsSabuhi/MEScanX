import binascii
import logging
import socket
import threading
import time
from typing import Callable, Optional
try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    serial = None
    SERIAL_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


IDENTITY_BYTE = 119
PACKET_LEN = 4
SOCKET_TIMEOUT = 5
RETRY_COUNT = 3


def hex_convert(value: int) -> str:
    return format(int(value) & 0xFF, "02x")


def _try_connect(host: str, port: int, timeout: float) -> bool:
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _normalize_serial_port(port_name: str) -> str:
    if port_name.upper().startswith("COM") and not port_name.startswith("\\\\.\\"):
        return f"\\\\.\\{port_name}"
    return port_name


def _build_request(slave: int, code_message: int) -> bytes:
    summ = (slave + code_message + PACKET_LEN) & 0xFF
    message = (
        hex_convert(IDENTITY_BYTE)
        + hex_convert(PACKET_LEN)
        + hex_convert(slave)
        + hex_convert(code_message)
        + hex_convert(summ)
    )
    return binascii.unhexlify(message)


def _decode_angle_from_part(part: bytes) -> Optional[float]:
    if not part or len(part) < 9:
        return None
    hex_payload = part.hex()
    base_value = hex_payload[10:12] + "." + hex_payload[12:16]
    try:
        value = float(base_value)
    except ValueError:
        return None
    if part[4] == 16:
        value *= -1
    return value


def _query_value(connection, is_tcp: bool, request_bytes: bytes) -> bytes:
    part = b""
    for _ in range(RETRY_COUNT):
        try:
            if is_tcp:
                connection.sendall(request_bytes)
            else:
                connection.reset_input_buffer()
                connection.write(request_bytes)
            time.sleep(1)
            part = connection.recv(9) if is_tcp else connection.read(9)
            if part:
                return part
        except Exception:
            time.sleep(1)
            continue
    return part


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


def read_di15_device_manual(
    address: str,
    port: int,
    slave: int,
    device_name: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    connection_type: str = "tcp",
) -> dict:
    if device_name is None:
        device_name = f"DI15@{connection_type.upper()}:{address}:{port}(S{slave})"
    try:
        if cancel_event and cancel_event.is_set():
            return {"error": "Операция отменена", "success": False, "device": device_name}

        connection = None
        is_tcp = connection_type.lower() == "tcp"
        if is_tcp:
            if not _try_connect(address, port, SOCKET_TIMEOUT):
                return {
                    "error": f"Connection failed: {connection_type.upper()}:{address}:{port}",
                    "success": False,
                    "device": device_name,
                }
            connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            connection.settimeout(SOCKET_TIMEOUT)
            connection.connect((address, port))
        else:
            if not SERIAL_AVAILABLE:
                return {
                    "error": "pyserial не установлен для COM опроса DI15.",
                    "success": False,
                    "device": device_name,
                }
            serial_port = _normalize_serial_port(address)
            connection = serial.Serial(
                port=serial_port,
                baudrate=port,
                timeout=SOCKET_TIMEOUT,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                bytesize=serial.EIGHTBITS,
            )
        try:
            if cancel_event and cancel_event.is_set():
                return {"error": "Операция отменена", "success": False, "device": device_name}

            part_x = _query_value(connection, is_tcp, _build_request(slave, code_message=1))
            if not part_x or len(part_x) < 9 or part_x[3] != 129 or part_x[2] != slave:
                return {"error": "Некорректный ответ по X", "success": False, "device": device_name}

            x = _decode_angle_from_part(part_x)
            if x is None:
                return {"error": "Не удалось декодировать X", "success": False, "device": device_name}
            dx = x * 3600

            if cancel_event and cancel_event.is_set():
                return {"error": "Операция отменена", "success": False, "device": device_name}

            time.sleep(2)
            part_y = _query_value(connection, is_tcp, _build_request(slave, code_message=2))
            if not part_y or len(part_y) < 9 or part_y[3] != 130 or part_y[2] != slave:
                return {"error": "Некорректный ответ по Y", "success": False, "device": device_name}

            y = _decode_angle_from_part(part_y)
            if y is None:
                return {"error": "Не удалось декодировать Y", "success": False, "device": device_name}
            dy = y * 3600

            return {
                "success": True,
                "device": device_name,
                "connection_type": connection_type,
                "address": address,
                "ip": f"{address}:{port}",
                "slave": slave,
                "raw": {"x": round(x, 4), "y": round(y, 4)},
                "rotated": {"x": round(x, 4), "y": round(y, 4)},
                "measure": {"x": round(x, 4), "y": round(y, 4)},
                "dx_dy": {"dx": int(dx), "dy": int(dy)},
                "timestamp": int(time.time()),
            }
        finally:
            try:
                connection.close()
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Критическая ошибка {device_name}: {str(e)}", exc_info=True)
        return {"error": str(e), "success": False, "device": device_name}


def check_di15_manual(
    ip: str,
    port: int,
    slaves: str | list[int] = "1",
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
