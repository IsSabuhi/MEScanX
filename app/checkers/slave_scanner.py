from pymodbus.client import ModbusTcpClient, ModbusSerialClient
from pymodbus.transaction import ModbusRtuFramer
from pymodbus.exceptions import ModbusException, ConnectionException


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

    client = _build_client(connection_type, address, port, timeout)
    if not client.connect():
        return {
            "success": False,
            "error": f"Не удалось подключиться к {connection_type.upper()}:{address}:{port}",
            "occupied": [],
            "free": slave_ids,
            "total": len(slave_ids),
        }

    occupied = []
    free = []
    total = len(slave_ids)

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
