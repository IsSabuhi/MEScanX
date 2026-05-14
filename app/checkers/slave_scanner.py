import binascii
import socket

from pymodbus.client import ModbusSerialClient, ModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusException
from pymodbus.transaction import ModbusRtuFramer

try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    serial = None
    SERIAL_AVAILABLE = False


DI15_IDENTITY_BYTE = 119
DI15_PACKET_LEN = 4
DI15_RESPONSE_SIZE = 9
ACC_FUNCTION_CODE = 203
ACC_RESPONSE_SIZE = 282


def _normalize_serial_port(port_name: str) -> str:
    if port_name.upper().startswith("COM") and not port_name.startswith("\\\\.\\"):
        return f"\\\\.\\{port_name}"
    return port_name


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


def _build_modbus_client(connection_type: str, address: str, port: int, timeout: float, serial_settings: dict | None = None):
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        serial_port = _normalize_serial_port(address)
        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        return ModbusSerialClient(
            port=serial_port,
            framer=ModbusRtuFramer,
            baudrate=port,
            timeout=timeout,
            retries=1,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
        )
    return ModbusTcpClient(
        host=address,
        port=port,
        framer=ModbusRtuFramer,
        timeout=timeout,
        retries=1,
    )


def _hex_convert(value: int) -> str:
    return format(int(value) & 0xFF, "02x")


def _probe_modbus_slave(client, slave_id: int, probe_registers: tuple[int, ...]) -> tuple[bool, str]:
    for register in probe_registers:
        for _ in range(2):
            try:
                response = client.read_holding_registers(register, 1, slave=slave_id)
                if response and not response.isError():
                    return True, f"holding@0x{register:04X}"
            except (ConnectionException, ModbusException, OSError):
                pass
            except Exception:
                pass
            try:
                response = client.read_input_registers(register, 1, slave=slave_id)
                if response and not response.isError():
                    return True, f"input@0x{register:04X}"
            except (ConnectionException, ModbusException, OSError):
                pass
            except Exception:
                pass
    return False, "нет ответа по Modbus probe"


def _build_di15_request(slave_id: int, code_message: int) -> bytes:
    summ = (slave_id + code_message + DI15_PACKET_LEN) & 0xFF
    message = (
        _hex_convert(DI15_IDENTITY_BYTE)
        + _hex_convert(DI15_PACKET_LEN)
        + _hex_convert(slave_id)
        + _hex_convert(code_message)
        + _hex_convert(summ)
    )
    return binascii.unhexlify(message)


def _probe_di15_tcp(address: str, port: int, slave_id: int, timeout: float) -> tuple[bool, str]:
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((address, port))
        for code_message, expected_code in ((1, 129), (2, 130)):
            sock.sendall(_build_di15_request(slave_id, code_message=code_message))
            response = sock.recv(DI15_RESPONSE_SIZE)
            if response and len(response) >= DI15_RESPONSE_SIZE and response[2] == slave_id and response[3] == expected_code:
                return True, f"di15-code{code_message}"
        return False, "нет валидного DI15 ответа"
    except Exception as e:
        return False, f"ошибка DI15 TCP: {e}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _probe_di15_com(address: str, port: int, slave_id: int, timeout: float, serial_settings: dict | None = None) -> tuple[bool, str]:
    if not SERIAL_AVAILABLE:
        return False, "pyserial не установлен"
    serial_port = _normalize_serial_port(address)
    ser = None
    try:
        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        ser = serial.Serial(
            port=serial_port,
            baudrate=port,
            timeout=timeout,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
        )
        for code_message, expected_code in ((1, 129), (2, 130)):
            ser.reset_input_buffer()
            ser.write(_build_di15_request(slave_id, code_message=code_message))
            response = ser.read(DI15_RESPONSE_SIZE)
            if response and len(response) >= DI15_RESPONSE_SIZE and response[2] == slave_id and response[3] == expected_code:
                return True, f"di15-code{code_message}"
        return False, "нет валидного DI15 ответа"
    except Exception as e:
        return False, f"ошибка DI15 COM: {e}"
    finally:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


def _probe_di15_slave(
    connection_type: str,
    address: str,
    port: int,
    slave_id: int,
    timeout: float,
    serial_settings: dict | None = None,
) -> tuple[bool, str]:
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        return _probe_di15_com(address, port, slave_id, timeout, serial_settings=serial_settings)
    return _probe_di15_tcp(address, port, slave_id, timeout)


def _crc16_ccitt(data: bytes, poly: int = 0x1021) -> int:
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


def _reverse_byte_order(two_bytes: bytes) -> bytes:
    ba = bytearray(two_bytes)
    ba.reverse()
    return bytes(ba)


def _build_acc_request(slave_id: int, memory_cell: int = 0, packets: int = 1) -> bytes:
    message = _hex_convert(slave_id) + _hex_convert(ACC_FUNCTION_CODE) + _hex_convert(memory_cell) + _hex_convert(packets)
    data = bytes.fromhex(message)
    checksum = _crc16_ccitt(data)
    checksum_swapped = _reverse_byte_order(checksum.to_bytes(2, byteorder="big"))
    checksum_hex = format(int.from_bytes(checksum_swapped, byteorder="big"), "04X")
    return binascii.unhexlify(message + checksum_hex)


def _probe_acc_tcp(address: str, port: int, slave_id: int, timeout: float) -> tuple[bool, str]:
    sock = None
    try:
        request = _build_acc_request(slave_id, memory_cell=0, packets=1)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((address, port))
        sock.sendall(request)
        response = b""
        while len(response) < ACC_RESPONSE_SIZE:
            part = sock.recv(ACC_RESPONSE_SIZE)
            if not part:
                break
            response += part
        if len(response) >= ACC_RESPONSE_SIZE and response[:2].hex() == (_hex_convert(slave_id) + _hex_convert(ACC_FUNCTION_CODE)):
            return True, "acc-raw-cell0"
        return False, "нет валидного ACC raw ответа"
    except Exception as e:
        return False, f"ошибка ACC TCP: {e}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _probe_acc_com(address: str, port: int, slave_id: int, timeout: float, serial_settings: dict | None = None) -> tuple[bool, str]:
    if not SERIAL_AVAILABLE:
        return False, "pyserial не установлен"
    serial_port = _normalize_serial_port(address)
    ser = None
    try:
        request = _build_acc_request(slave_id, memory_cell=0, packets=1)
        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        ser = serial.Serial(
            port=serial_port,
            baudrate=port,
            timeout=timeout,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
        )
        ser.reset_input_buffer()
        ser.write(request)
        response = ser.read(ACC_RESPONSE_SIZE)
        if len(response) >= ACC_RESPONSE_SIZE and response[:2].hex() == (_hex_convert(slave_id) + _hex_convert(ACC_FUNCTION_CODE)):
            return True, "acc-raw-cell0"
        return False, "нет валидного ACC raw ответа"
    except Exception as e:
        return False, f"ошибка ACC COM: {e}"
    finally:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


def _probe_acc_slave(
    connection_type: str,
    address: str,
    port: int,
    slave_id: int,
    timeout: float,
    serial_settings: dict | None = None,
) -> tuple[bool, str]:
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        return _probe_acc_com(address, port, slave_id, timeout, serial_settings=serial_settings)
    return _probe_acc_tcp(address, port, slave_id, timeout)


def scan_slave_availability(
    connection_type: str,
    address: str,
    port: int,
    slave_ids: list[int] | None = None,
    start_slave: int = 1,
    end_slave: int = 247,
    timeout: float = 0.8,
    probe_registers: tuple[int, ...] = (0x1000, 0x0000, 0x0001),
    cancel_event=None,
    progress_callback=None,
    protocol: str = "modbus",
    serial_settings: dict | None = None,
) -> dict:
    if slave_ids is None:
        slave_ids = list(range(start_slave, end_slave + 1))
    if not slave_ids:
        return {"success": False, "error": "Список Slave пуст.", "occupied": [], "free": [], "total": 0, "details": []}

    occupied = []
    free = []
    details = []
    total = len(slave_ids)

    if protocol == "modbus":
        client = _build_modbus_client(connection_type, address, port, timeout, serial_settings=serial_settings)
        if not client.connect():
            return {
                "success": False,
                "error": f"Не удалось подключиться к {connection_type.upper()}:{address}:{port}",
                "occupied": [],
                "free": slave_ids,
                "total": len(slave_ids),
                "details": [],
            }
        try:
            for idx, slave in enumerate(slave_ids, start=1):
                if cancel_event and cancel_event.is_set():
                    return {
                        "success": False,
                        "error": "Операция отменена пользователем",
                        "occupied": occupied,
                        "free": free + slave_ids[idx - 1 :],
                        "total": total,
                        "details": details,
                    }
                is_occupied, source = _probe_modbus_slave(client, slave, probe_registers)
                if is_occupied:
                    occupied.append(slave)
                else:
                    free.append(slave)
                details.append({"slave": slave, "occupied": is_occupied, "source": source})
                if progress_callback:
                    pct = idx / total * 100
                    progress_callback(f"Проверка Slave {slave} ({idx}/{total})", pct)
        finally:
            try:
                client.close()
            except Exception:
                pass
    else:
        for idx, slave in enumerate(slave_ids, start=1):
            if cancel_event and cancel_event.is_set():
                return {
                    "success": False,
                    "error": "Операция отменена пользователем",
                    "occupied": occupied,
                    "free": free + slave_ids[idx - 1 :],
                    "total": total,
                    "details": details,
                }
            if protocol == "di15":
                is_occupied, source = _probe_di15_slave(
                    connection_type, address, port, slave, timeout, serial_settings=serial_settings
                )
            elif protocol == "acc_raw":
                is_occupied, source = _probe_acc_slave(
                    connection_type, address, port, slave, timeout, serial_settings=serial_settings
                )
            else:
                is_occupied, source = False, f"неизвестный протокол: {protocol}"

            if is_occupied:
                occupied.append(slave)
            else:
                free.append(slave)
            details.append({"slave": slave, "occupied": is_occupied, "source": source})
            if progress_callback:
                pct = idx / total * 100
                prefix = "DI15" if protocol == "di15" else ("RAW203" if protocol == "acc_raw" else "SCAN")
                progress_callback(f"Проверка {prefix} Slave {slave} ({idx}/{total})", pct)

    return {
        "success": True,
        "occupied": occupied,
        "free": free,
        "total": total,
        "connection": f"{connection_type.upper()}:{address}:{port}",
        "details": details,
        "protocol": protocol,
    }
