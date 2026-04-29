import threading
import time
from typing import Callable, Optional


def run_di15_check(
    connection_type: str = "tcp",
    address: str = "127.0.0.1",
    port: int = 502,
    slave: int = 1,
    device_name: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str, float], None]] = None,
) -> dict:
    """
    Базовый каркас проверки DI15.
    Замените шаги ниже на реальную логику опроса вашего устройства.
    """
    if device_name is None:
        device_name = "DI15_Device"

    started_at = int(time.time())
    steps = [
        "Инициализация подключения",
        "Опрос DI15",
        "Постобработка результата",
    ]

    for index, step in enumerate(steps, start=1):
        if cancel_event and cancel_event.is_set():
            return {
                "success": False,
                "error": "Операция DI15 отменена пользователем",
                "device": device_name,
                "connection_type": connection_type,
                "address": address,
                "port": port,
                "slave": slave,
                "timestamp": int(time.time()),
            }
        if progress_callback:
            progress_callback(step, index / len(steps) * 100)
        time.sleep(0.08)

    return {
        "success": True,
        "message": (
            "Каркас DI15 подключен. "
            "Редактируйте app/checkers/di15_checker.py и добавляйте вашу логику."
        ),
        "device": device_name,
        "connection_type": connection_type,
        "address": address,
        "port": port,
        "slave": slave,
        "started_at": started_at,
        "timestamp": int(time.time()),
        # Пример поля для будущих данных DI15.
        "data": {},
    }


def format_di15_result(result: dict) -> str:
    if not isinstance(result, dict):
        return "❌ Некорректный формат результата DI15"

    if result.get("success"):
        ts = time.strftime("%H:%M:%S", time.localtime(result.get("timestamp", time.time())))
        conn = str(result.get("connection_type", "tcp")).upper()
        address = result.get("address", "—")
        port = result.get("port", "—")
        slave = result.get("slave", "—")
        return (
            f"✅ DI15: {result.get('message', 'Готово')}\n"
            f"🔌 {conn}:{address}:{port} | Slave={slave}\n"
            f"🕒 Время: {ts}"
        )

    return f"❌ DI15: {result.get('error', 'Неизвестная ошибка')}"
