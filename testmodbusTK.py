from pymodbus.client import ModbusTcpClient as ModbusClient
from pymodbus.transaction import ModbusRtuFramer
import json
import platform
import struct
import time
import logging
import os
import sys

# Увеличиваем лимит для преобразования больших целых чисел в строки
sys.set_int_max_str_digits(10000)

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def read_tk_sensors(device_config):
    """Чтение данных с термокосы TKL Modbus"""
    try:
        client = ModbusClient(
            host=device_config["moxaip"], 
            port=device_config["port"], 
            framer=ModbusRtuFramer
        )
        
        if client.connect():
            logger.info(f"Подключено к устройству {device_config['project_number']}")
            
            # Получаем slave адрес (должен быть integer)
            slave = int(device_config.get("slave", 1))
            
            # Чтение базовой информации об устройстве
            device_info = read_device_info(client, slave)
            if not device_info:
                client.close()
                return None
                
            # Проверка состояния устройства
            status = check_device_status(client, slave)
            if status != 3:  # 3 = данные готовы
                logger.warning(f"Устройство не готово. Статус: {status}")
                client.close()
                return None
            
            # Чтение данных датчиков
            sensor_data = read_sensor_data(client, slave, device_info['sensor_count'])
            
            client.close()
            return {
                "Time": int(time.time()),
                "Device": device_config["project_number"],
                "Status": status,
                "SensorCount": device_info['sensor_count'],
                "Sensors": sensor_data
            }
        else:
            logger.error(f"Не удалось подключиться к {device_config['project_number']}")
            return None
            
    except Exception as e:
        logger.error(f"Ошибка при работе с {device_config['project_number']}: {str(e)}")
        return None

def read_device_info(client, slave):
    """Чтение информации об устройстве"""
    try:
        # Чтение типа устройства (адрес 0x1002)
        device_type_result = client.read_holding_registers(0x1002, 1, slave=slave)
        if device_type_result.isError():
            logger.error("Ошибка чтения типа устройства")
            return None
            
        # Чтение количества датчиков (адрес 0x1004)  
        sensor_count_result = client.read_holding_registers(0x1004, 1, slave=slave)
        if sensor_count_result.isError():
            logger.error("Ошибка чтения количества датчиков")
            return None
            
        return {
            'device_type': device_type_result.registers[0],
            'sensor_count': sensor_count_result.registers[0]
        }
        
    except Exception as e:
        logger.error(f"Ошибка чтения информации устройства: {str(e)}")
        return None

def check_device_status(client, slave):
    """Проверка статуса устройства"""
    try:
        # Чтение статуса устройства (адрес 0x1000)
        status_result = client.read_holding_registers(0x1000, 1, slave=slave)
        if not status_result.isError():
            return status_result.registers[0]
        return -1
    except Exception as e:
        logger.error(f"Ошибка проверки статуса: {str(e)}")
        return -1

def read_sensor_data(client, slave, sensor_count):
    """Чтение данных с датчиков температуры"""
    sensor_data = {}
    
    try:
        # Чтение значений датчиков (адреса 0x1010-0x1073)
        for i in range(min(sensor_count, 100)):  # Ограничиваем 100 датчиками
            sensor_addr = 0x1010 + i
            
            # Чтение значения датчика
            value_result = client.read_holding_registers(sensor_addr, 1, slave=slave)
            if value_result.isError():
                sensor_data[f"Sensor{i+1}"] = "Error"
                continue
                
            # Чтение множителя (адреса 0x1100-0x1163)
            multiplier_addr = 0x1100 + i
            multiplier_result = client.read_holding_registers(multiplier_addr, 1, slave=slave)
            
            # Преобразование данных
            raw_value = value_result.registers[0]
            multiplier = -2  # По умолчанию для термокосы
            if not multiplier_result.isError():
                multiplier = multiplier_result.registers[0]
            
            # Преобразование в знаковое целое и применение множителя
            to_bytes = struct.pack(">H", raw_value)
            [decoded_measure] = struct.unpack(">h", to_bytes)
            temperature = decoded_measure // 100
            
            # Безопасное преобразование в строку
            if isinstance(temperature, int) and temperature > 10**100:
                sensor_data[f"Sensor{i+1}"] = "Very Large Value"
            else:
                sensor_data[f"Sensor{i+1}"] = round(temperature, 2)
            
    except Exception as e:
        logger.error(f"Ошибка чтения данных датчиков: {str(e)}")
        
    return sensor_data

def safe_value_display(value):
    """Безопасное отображение значения"""
    try:
        if isinstance(value, (int, float)):
            return f"{value}°C"
        else:
            return str(value)
    except Exception as e:
        return f"Error displaying: {str(e)}"

def main():
    """Основная функция"""
    try:
        # config_path = os.path.join("cfg", platform.uname()[1], "DeviceList.json")
        config_path = 'app/cfg/DeviceList.json'
        with open(config_path, "r") as device_config:
            DeviceList = json.load(device_config)
    except Exception as e:
        logger.error(f"Ошибка загрузки конфигурации: {str(e)}")
        return

    poll_interval = 10  # Интервал опроса в секундах
    
    while True:
        logger.info("Начало цикла опроса устройств...")
        
        for device in DeviceList["devices"]:
            if device["type"] == "TK":
                print(f"Опрашиваем устройство: {device['project_number']}")
                data = read_tk_sensors(device)
                if data:
                    print(f"Данные от {data['Device']}:")
                    print(f"  Время: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(data['Time']))}")
                    print(f"  Статус: {data['Status']}")
                    print(f"  Количество датчиков: {data['SensorCount']}")
                    
                    # Вывод первых 5 датчиков для примера
                    sensor_items = list(data['Sensors'].items())
                    for i, (sensor, value) in enumerate(sensor_items):
                        safe_display = safe_value_display(value)
                        print(f"  {sensor}: {safe_display}")
                else:
                    print(f"Не удалось получить данные от {device['project_number']}")
        
        print(f"Ожидание {poll_interval} секунд до следующего опроса...")
        time.sleep(poll_interval)

if __name__ == "__main__":
    main()