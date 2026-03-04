import struct 
import binascii 
import time
import traceback
import serial as Serial1
import socket

# BAUDRATE = 115200
TIMEOUT = 5  # Таймаут в секундах


def hex_convert(data):
    hex_string = format(int(data), '02x')
    return hex_string

    
def crc16_ccitt(data, poly=0x1021):
    crc = 0xFFFF  # Начальное значение контрольной суммы.
    for byte in data:
        crc ^= byte << 8  # Сдвигаем байт влево на 8 бит
        for _ in range(8):  # далее делаем 8 итераций (по числу бит в байте)
            if crc & 0x8000:  # если старший бит равен 1 (побитовое "и" с маской 0x8000)
                crc = (crc << 1) ^ poly  # делаем сдвиг влево и xor с полиномом
            else:
                crc = crc << 1  # иначе просто сдвиг влево
            crc = crc & 0xFFFF  # убираем лишние биты, выходящие за пределы 16 бит
    return crc


X_mesueru = []
Y_mesueru = []
def reverse_byte_order(input):
    ba = bytearray(input)
    ba.reverse()
    return bytes(ba)
while True:
    try:
        Number_port = str(input("Введите номер порта: ")) 
        IP = str(input("Айпи")) # Арес сервера 
        PORT = int(Number_port)
        slave = (int(input("Введите slave/адрес устройства: ")))
        TIMEOUT = 5 
        error_check = 0
        for MemoryСell in range(0,64):
            ser = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ser.settimeout(TIMEOUT)
            function_num = hex_convert(203)
            Slave_Num = hex_convert(slave)
            response = b''
            MemoryСell = hex_convert(MemoryСell)
            num_of_packets = hex_convert(1)
            message = Slave_Num + function_num + MemoryСell + num_of_packets
            data = bytes.fromhex(message)
            checksum = crc16_ccitt(data)
            checksum_swapped = reverse_byte_order(checksum.to_bytes(2, byteorder='big'))
            checksum_hex = format(int.from_bytes(checksum_swapped, byteorder='big'), "04X")
            hex_data = message + checksum_hex
            byte_data = binascii.unhexlify(hex_data)  # Преобразуем hex-строку в байты
            connectcount = 0
            for i in range(0,10):
                try: 
                    # client_socket.connect((HOST, PORT)) 
                    ser.connect((IP, PORT))
                    ser.sendall(byte_data)
                    response = b''  # Перенесем объявление response сюда, чтобы очищать его перед каждой новой попыткой получения данных
                    while len(response) < 280:  # Ожидание полного пакета данных
                        time.sleep(0.1)
                        part = ser.recv(280)
                        if not part:  # Если от сервера нет ответа, завершить внутренний цикл
                            break
                        response += part
                    # Если полученный пакет соответствует требуемому размеру и начальным байтам
                    if len(response) >= 280 and response[:2].hex() == Slave_Num + function_num:
                        break 
                    else:
                        print("Получен некорректный пакет, очищаем буфер и пытаемся снова.")
                except Exception as e:  
                    connectcount += 1
                    traceback.print_exc()
                    print(f"Попытка подключения {connectcount}")
                    time.sleep(1)
                    if connectcount == 4:
                        break
                    continue
                else:
                    # Небольшая пауза перед следующей попыткой может быть полезна
                    time.sleep(1)  # Задержка в 1 секунду
                    break
            if len(response) >= 2 and response[:2].hex() == Slave_Num + function_num:
                response = response[2:]
                x_accel_bytes = response[0:128]
                y_accel_bytes = response[128:256]
                start_time_bytes = response[256:260]
                end_time_bytes = response[260:264]
                system_time_bytes = response[264:268]
                error_count_bytes = response[268:270]
                # Преобразование байт ускорений в массивы значений float
                x_accelerations = [struct.unpack('<f', x_accel_bytes[i:i+4])[0] for i in range(0, len(x_accel_bytes), 4)]
                y_accelerations = [struct.unpack('<f', y_accel_bytes[i:i+4])[0] for i in range(0, len(y_accel_bytes), 4)]
                error_count = struct.unpack('<H', error_count_bytes)[0]
                X_mesueru.extend(x_accelerations)
                Y_mesueru.extend(y_accelerations)
                ser.close()
                CompLen = len(X_mesueru)
                print(f"{CompLen}/2048", slave)
        if len(X_mesueru) >=  2048 - error_check and len(Y_mesueru) >=  2048 - error_check:
            print(len(X_mesueru))
            X_Max_not_turn = max(X_mesueru)
            X_Min_not_turn = min(X_mesueru)
            X_Mid_not_turn = sum(X_mesueru) / len(X_mesueru)
            Y_Max_not_turn = max(Y_mesueru)
            Y_Min_not_turn = min(Y_mesueru)
            Y_Mid_not_turn = sum(Y_mesueru) / len(Y_mesueru)
            print(f"Максимальное значение ускорения по оси X {X_Max_not_turn}")
            print(f"Минимальное значение ускорения по оси X{X_Min_not_turn}")
            print(f"Среднее значение ускорения по оси X {X_Mid_not_turn}")
            print(f"Максимальное значение ускорения по оси Y {Y_Max_not_turn}")
            print(f"Минимальное значение ускорения по оси Y{Y_Min_not_turn}")
            print(f"Среднее значение ускорения по оси Y {Y_Mid_not_turn}")
            X_mesueru.clear()
            Y_mesueru.clear()
        else:
            X_mesueru.clear()
            Y_mesueru.clear()
    except Exception as e:
        print(e)
        continue