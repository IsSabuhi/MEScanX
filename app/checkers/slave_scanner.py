import binascii
import socket

from pymodbus.client import ModbusTcpClient, ModbusSerialClient
from pymodbus.transaction import ModbusRtuFramer
from pymodbus.exceptions import ModbusException, ConnectionException

try:
    import serial
    SERIAL_AVAILABLE = True
except ImportError:
    serial = None
    SERIAL_AVAILABLE = False


DI15_IDENTITY_BYTE = 119
DI15_PACKET_LEN = 4
DI15_RESPONSE_SIZE = 9


def _normalize_serial_port(port_name: str) -> str:
    if port_name.upper().startswith("COM") and not port_name.startswith("\\\\.\\"):
        return f"\\\\.\\{port_name}"
    return port_name


def _build_client(connection_type: str, address: str, port: int, timeout: float):
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        serial_port = _normalize_serial_port(address)
        return ModbusSerialClient(
            port=serial_port,
            framer=ModbusRtuFramer,
            baudrate=port,
            timeout=timeout,
            retries=0,
            parity="N",
            stopbits=1,
            bytesize=8,
        )
    return ModbusTcpClient(
        host=address,
        port=port,
        framer=ModbusRtuFramer,
        timeout=timeout,
        retries=0,
    )


def _hex_convert(value: int) -> str:
    return format(int(value) & 0xFF, "02x")


def _build_di15_request(slave_id: int, code_message: int = 1) -> bytes:
    summ = (slave_id + code_message + DI15_PACKET_LEN) & 0xFF
    message = (
        _hex_convert(DI15_IDENTITY_BYTE)
        + _hex_convert(DI15_PACKET_LEN)
        + _hex_convert(slave_id)
        + _hex_convert(code_message)
        + _hex_convert(summ)
    )
    return binascii.unhexlify(message)


def _probe_di15_tcp(address: str, port: int, slave_id: int, timeout: float) -> bool:
    request = _build_di15_request(slave_id, code_message=1)
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((address, port))
        sock.sendall(request)
        response = sock.recv(DI15_RESPONSE_SIZE)
        return bool(response and len(response) >= DI15_RESPONSE_SIZE and response[2] == slave_id and response[3] == 129)
    except Exception:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def _probe_di15_com(address: str, port: int, slave_id: int, timeout: float) -> bool:
    if not SERIAL_AVAILABLE:
        return False

    request = _build_di15_request(slave_id, code_message=1)
    serial_port = _normalize_serial_port(address)
    ser = None
    try:
        ser = serial.Serial(
            port=serial_port,
            baudrate=port,
            timeout=timeout,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            bytesize=serial.EIGHTBITS,
        )
        ser.reset_input_buffer()
        ser.write(request)
        response = ser.read(DI15_RESPONSE_SIZE)
        return bool(response and len(response) >= DI15_RESPONSE_SIZE and response[2] == slave_id and response[3] == 129)
    except Exception:
        return False
    finally:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


def _probe_di15_slave(connection_type: str, address: str, port: int, slave_id: int, timeout: float) -> bool:
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        return _probe_di15_com(address, port, slave_id, timeout)
    return _probe_di15_tcp(address, port, slave_id, timeout)


def _probe_slave(client, slave_id: int, probe_registers: tuple[int, ...]) -> bool:
    for register in probe_registers:
        try:
            response = client.read_holding_registers(register, 1, slave=slave_id)
            if response and not response.isError():
                return True
        except (ConnectionException, ModbusException, OSError):
            continue
        except Exception:
            continue
    return False


def scan_slave_availability(
    connection_type: str,
    address: str,
    port: int,
    slave_ids: list[int] | None = None,
    start_slave: int = 1,
    end_slave: int = 247,
    timeout: float = 0.35,
    probe_registers: tuple[int, ...] = (0x1000, 0x0000, 0x0001),
    cancel_event=None,
    progress_callback=None,
    protocol: str = "modbus",
) -> dict:
    if slave_ids is None:
        slave_ids = list(range(start_slave, end_slave + 1))

    if not slave_ids:
        return {
            "success": False,
            "error": "Список Slave пуст.",
            "occupied": [],
            "free": [],
            "total": 0,
        }

    occupied = []
    free = []
    total = len(slave_ids)

    if protocol == "di15":
        for idx, slave in enumerate(slave_ids, start=1):
            if cancel_event and cancel_event.is_set():
                return {
                    "success": False,
                    "error": "Операция отменена пользователем",
                    "occupied": occupied,
                    "free": free + slave_ids[idx - 1 :],
                    "total": total,
                }

            is_occupied = _probe_di15_slave(connection_type, address, port, slave, timeout)
            if is_occupied:
                occupied.append(slave)
            else:
                free.append(slave)

            if progress_callback:
                pct = idx / total * 100
                progress_callback(f"Проверка DI15 Slave {slave} ({idx}/{total})", pct)
    else:
        client = _build_client(connection_type, address, port, timeout)
        if not client.connect():
            return {
                "success": False,
                "error": f"Не удалось подключиться к {connection_type.upper()}:{address}:{port}",
                "occupied": [],
                "free": slave_ids,
                "total": len(slave_ids),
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
                    }

                is_occupied = _probe_slave(client, slave, probe_registers)
                if is_occupied:
                    occupied.append(slave)
                else:
                    free.append(slave)

                if progress_callback:
                    pct = idx / total * 100
                    progress_callback(f"Проверка Slave {slave} ({idx}/{total})", pct)
        finally:
            try:
                client.close()
            except Exception:
                pass

    return {
        "success": True,
        "occupied": occupied,
        "free": free,
        "total": total,
        "connection": f"{connection_type.upper()}:{address}:{port}",
    }
