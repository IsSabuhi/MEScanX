from pymodbus.client import ModbusTcpClient, ModbusSerialClient
from pymodbus.transaction import ModbusRtuFramer
from pymodbus.exceptions import ModbusException, ConnectionException
import struct
import time
import logging
import sys
import threading

sys.set_int_max_str_digits(10000)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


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
    return parity, stopbits, bytesize


def _build_client(
    connection_type: str,
    address: str,
    port: int,
    timeout: int = 2,
    retries: int = 1,
    serial_settings: dict | None = None,
):
    conn_type = (connection_type or "tcp").lower()
    if conn_type == "com":
        serial_port = _normalize_serial_port(address)
        parity, stopbits, bytesize = _normalize_serial_settings(serial_settings)
        client = ModbusSerialClient(
            port=serial_port,
            framer=ModbusRtuFramer,
            baudrate=port,
            timeout=timeout,
            retries=retries,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
        )
        return client, f"COM:{address}:{port}"

    client = ModbusTcpClient(
        host=address,
        port=port,
        framer=ModbusRtuFramer,
        timeout=timeout,
        retries=retries,
    )
    return client, f"TCP:{address}:{port}"

def parse_slave_list(slave_input: str) -> list[int]:
    """
    Парсит строку Slave ID в список целых чисел.
    Поддерживает: "1", "1,2,3", "1-5", "1,3,5-10,15"
    """
    if not slave_input:
        return [1] 
    
    slaves = set()
    parts = slave_input.replace(' ', '').split(',')
    
    for part in parts:
        if '-' in part:
            # Диапазон: "5-10"
            try:
                start, end = map(int, part.split('-'))
                slaves.update(range(start, end + 1))
            except ValueError:
                continue
        else:
            # Одиночное значение: "3"
            try:
                slaves.add(int(part))
            except ValueError:
                continue
    
    return sorted(slaves) if slaves else [1]

def read_tk_sensors(address: str, port: int, slave: int = 1, device_name: str = "TK_Device",
                    cancel_event: threading.Event = None, progress_callback: callable = None,
                    connection_type: str = "tcp", serial_settings: dict | None = None):
    """Чтение данных с термокосы TKL Modbus по заданным параметрам"""
    client = None
    try:
        client, connection_label = _build_client(
            connection_type=connection_type,
            address=address,
            port=port,
            timeout=2,
            retries=1,
            serial_settings=serial_settings,
        )
        
        if cancel_event and cancel_event.is_set():
            return {"error": "Операция отменена пользователем", "success": False}
        
        if not client.connect():
            logger.error(f"Не удалось подключиться к {connection_label}")
            return {"error": f"Connection timeout: {connection_label}", "success": False}
            
        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена пользователем", "success": False}
            
        logger.info(f"Подключено к устройству {device_name} ({connection_label})")
        
        device_info = read_device_info(client, slave, cancel_event)
        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена пользователем", "success": False}
        if not device_info:
            client.close()
            return None
            
        status = check_device_status(client, slave, cancel_event)
        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена пользователем", "success": False}
        if status != 3:
            logger.warning(f"Устройство не готово. Статус: {status}")
            client.close()
            return {
                "Time": int(time.time()),
                "Device": device_name,
                "Connection": connection_label,
                "IP": connection_label,
                "Status": status,
                "SensorCount": 0,
                "Sensors": {},
                "success": True
            }
        
        sensor_data = read_sensor_data(client, slave, device_info['sensor_count'], cancel_event, progress_callback)
        
        if cancel_event and cancel_event.is_set():
            client.close()
            return {"error": "Операция отменена пользователем", "success": False}
            
        client.close()
        
        return {
            "Time": int(time.time()),
            "Device": device_name,
            "Connection": connection_label,
            "IP": connection_label,
            "Status": status,
            "SensorCount": device_info['sensor_count'],
            "Sensors": sensor_data,
            "success": True
        }
        
    except (ConnectionException, ModbusException) as e:
        logger.error(f"Modbus ошибка {device_name}: {str(e)}")
        if client and getattr(client, 'connected', False):
            client.close()
        return {"error": f"Modbus error: {str(e)}", "success": False}
    except Exception as e:
        logger.error(f"Критическая ошибка {device_name}: {str(e)}")
        if client and getattr(client, 'connected', False):
            client.close()
        return {"error": str(e), "success": False}


def read_device_info(client, slave, cancel_event=None):
    try:
        if cancel_event and cancel_event.is_set():
            return None
        device_type_result = client.read_holding_registers(0x1002, 1, slave=slave)
        if device_type_result.isError():
            return None
        if cancel_event and cancel_event.is_set():
            return None
        sensor_count_result = client.read_holding_registers(0x1004, 1, slave=slave)
        if sensor_count_result.isError():
            return None
        return {
            'device_type': device_type_result.registers[0],
            'sensor_count': sensor_count_result.registers[0]
        }
    except Exception as e:
        logger.error(f"Ошибка чтения информации устройства: {str(e)}")
        return None


def check_device_status(client, slave, cancel_event=None):
    try:
        if cancel_event and cancel_event.is_set():
            return -1
        status_result = client.read_holding_registers(0x1000, 1, slave=slave)
        if not status_result.isError():
            return status_result.registers[0]
        return -1
    except Exception as e:
        logger.error(f"Ошибка проверки статуса: {str(e)}")
        return -1


def read_sensor_data(client, slave, sensor_count, cancel_event=None, progress_callback=None):
    """Чтение данных с датчиков температуры"""
    sensor_data = {}
    try:
        total = min(sensor_count, 100)
        for i in range(total):
            if cancel_event and cancel_event.is_set():
                logger.info("Операция чтения датчиков отменена")
                return sensor_data
            sensor_addr = 0x1010 + i
            value_result = client.read_holding_registers(sensor_addr, 1, slave=slave)
            if value_result.isError():
                sensor_data[f"Sensor{i+1}"] = "Error"
                continue
            multiplier_addr = 0x1100 + i
            multiplier_result = client.read_holding_registers(multiplier_addr, 1, slave=slave)
            raw_value = value_result.registers[0]
            multiplier = -2
            if not multiplier_result.isError():
                # Для совместимости оставляем старое поведение (/100), а multiplier
                # используем только когда устройство возвращает signed exponent.
                to_bytes_mult = struct.pack(">H", multiplier_result.registers[0])
                multiplier = struct.unpack(">h", to_bytes_mult)[0]
            to_bytes = struct.pack(">H", raw_value)
            [decoded_measure] = struct.unpack(">h", to_bytes)
            if -6 <= multiplier <= 6:
                temperature = decoded_measure * (10 ** multiplier)
            else:
                # Фолбэк на старую формулу для устройств с невалидным multiplier.
                temperature = decoded_measure / 100.0
            sensor_data[f"Sensor{i+1}"] = round(temperature, 2)
            if progress_callback:
                progress_callback(i + 1, total)
    except Exception as e:
        logger.error(f"Ошибка чтения данных датчиков: {str(e)}")
    return sensor_data


def check_tk_manual(ip: str = None, port: int = 502, slaves: list[int] | str = 1,
                    device_name: str = None, cancel_event: threading.Event = None,
                    progress_callback: callable = None, connection_type: str = "tcp",
                    address: str = None, serial_settings: dict | None = None):
    """
    Проверка TK-устройства(ий) по заданным параметрам.
    slaves: int, list[int] или строка "1,2,5-10"
    """
    # Нормализуем slaves в список
    if isinstance(slaves, str):
        slave_list = parse_slave_list(slaves)
    elif isinstance(slaves, int):
        slave_list = [slaves]
    else:
        slave_list = list(slaves)
    
    address = address or ip
    if not address or not port or not slave_list:
        return [{"error": "Address, Port и хотя бы один Slave ID обязательны", "success": False}]
    
    if device_name is None:
        device_name = f"TK@{address}:{port}"
    
    results = []
    total_slaves = len(slave_list)
    
    for idx, slave in enumerate(slave_list):
        if cancel_event and cancel_event.is_set():
            logger.info("Операция отменена пользователем")
            break
        
        slave_device_name = f"{device_name} (Slave={slave})"
        logger.info(f"[{idx+1}/{total_slaves}] Опрос {slave_device_name}...")
        
        def on_sensor_progress(current, total, slave=slave):
            if progress_callback:
                slave_progress = current / total if total > 0 else 0
                overall = (idx + slave_progress) / total_slaves * 100
                progress_callback(f"Slave {slave}: {current}/{total}", overall)
        
        result = read_tk_sensors(
            address=address,
            port=port,
            slave=slave,
            device_name=slave_device_name,
            cancel_event=cancel_event,
            progress_callback=on_sensor_progress,
            connection_type=connection_type,
            serial_settings=serial_settings,
        )
        
        if result:
            results.append(result)
        
        # Обновление прогресса после каждого slave
        if progress_callback:
            status = "✓" if result and result.get("success") else "✗"
            progress_callback(f"{status} Slave {slave}", (idx + 1) / total_slaves * 100)
    
    return results if results else [{"error": "No data received", "success": False}]

def format_result_for_display(results):
    output = []
    success_count = sum(1 for r in results if r.get("success"))
    
    if len(results) > 1:
        output.append(f"📊 Всего устройств: {len(results)} | Успешно: {success_count}\n")
        output.append("=" * 60 + "\n")
    
    for res in results:
        if res.get("success"):
            conn = res.get("Connection") or res.get("IP", "")
            output.append(f"✅ {res['Device']} ({conn}) | Статус: {res['Status']} | Датчиков: {res['SensorCount']}")
            output.append(f"{time.strftime('%H:%M:%S', time.localtime(res['Time']))}")
            # Показываем первые 10 датчиков
            for sensor, value in list(res['Sensors'].items()):
                output.append(f"   {sensor}: {value}°C")
        else:
            output.append(f"❌ {res.get('Device', 'Unknown')}: {res.get('error', 'Unknown error')}")
        output.append("-" * 60)
    
    return "\n".join(output) if output else "⚠️ Нет данных для отображения"