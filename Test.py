# v1.0
from pymodbus.client import ModbusTcpClient as ModbusClient
from pymodbus.transaction import ModbusRtuFramer, ModbusBinaryFramer
import json
import platform
import struct
import math

with open(f"cfg/{str(platform.uname()[1])}/DeviceList.json", "r+") as f:
    DeviceList = json.load(f)


def deg2rad(degrees):
    """Переводит градусы в радианы."""
    return degrees * math.pi / 180

def func_routed(f_x, f_y, angle=0):
    """Вращает вектор (f_x, f_y) на заданный угол."""
    rad_angle = deg2rad(angle)
    new_f_x = f_x * math.cos(rad_angle) + f_y * math.sin(rad_angle)
    new_f_y = f_y * math.cos(rad_angle) - f_x * math.sin(rad_angle)
    return new_f_x, new_f_y

while True:
    for Device in DeviceList["devices"]:
        try:
            if Device["moxaip"] != "":
                client = ModbusClient(host=Device["moxaip"], port=Device["port"], framer=ModbusRtuFramer)
                DevName = Device["MqttName"]
                if Device["type"] != "TK":
                    if  client.connect():
                        x = bytearray()
                        y = bytearray()
                        read = client.read_holding_registers(0, 4, int(Device["slave"]))
                        fmw = client.read_holding_registers(27, 1, int(Device["slave"]))
                        for i in (struct.pack("<H",read.registers[1] )): #Старший
                            y.append(i)
                        for i in (struct.pack("<H",read.registers[0])): #Младший
                            y.append(i)
                        for i in (struct.pack("<H",read.registers[3] )): #Старший
                            x.append(i)
                        for i in (struct.pack("<H",read.registers[2] )): #Младший
                            x.append(i)
                        y_decoded = struct.unpack("i", y) 
                        x_decoded = struct.unpack("i", x)  
                        if len(str(Device["q_a"])) != 0:
                            decoded_mes = func_routed(float(x_decoded[0]), float(y_decoded[0]), angle=int(Device["q_a"]))
                        else:
                            decoded_mes = func_routed(float(x_decoded[0]), float(y_decoded[0]), angle=0)
                        messureX = decoded_mes[0] / 1000 / 3600
                        messureY = decoded_mes[1] / 1000 / 3600
                        print(f'{read} {fmw.registers} {DevName}  {Device["moxaip"]} X: {round(messureX, 3)} Y: {round(messureY, 3)}' if read else f'регистры модбас не прочитаны {DevName}')
                        client.close()
        except Exception as e:
            print(e, DevName)
            continue

