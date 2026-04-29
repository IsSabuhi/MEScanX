import time
import threading


def run_di15_check(
    cancel_event: threading.Event | None = None,
    progress_callback: callable | None = None,
) -> dict:
    """
    Базовый каркас проверки DI15.
    Здесь можно заменить шаги на вашу реальную логику опроса.
    """
    steps = [
        "Инициализация DI15",
        "Опрос устройства DI15",
        "Обработка данных DI15",
    ]
    started_at = int(time.time())

    for index, step in enumerate(steps, start=1):
        if cancel_event and cancel_event.is_set():
            return {
                "success": False,
                "error": "Операция DI15 отменена пользователем",
                "timestamp": int(time.time()),
            }
        if progress_callback:
            progress_callback(step, index / len(steps) * 100)
        # Небольшая пауза, чтобы в UI был виден прогресс каркаса.
        time.sleep(0.05)

    return {
        "success": True,
        "message": (
            "Каркас DI15 подключен. "
            "Редактируйте app/checkers/di15_checker.py и добавляйте вашу логику."
        ),
        "started_at": started_at,
        "timestamp": int(time.time()),
    }


def format_di15_result(result: dict) -> str:
    if not isinstance(result, dict):
        return "❌ Некорректный формат результата DI15"

    if result.get("success"):
        ts = time.strftime("%H:%M:%S", time.localtime(result.get("timestamp", time.time())))
        return (
            f"✅ DI15: {result.get('message', 'Готово')}\n"
            f"🕒 Время: {ts}"
        )

    return f"❌ DI15: {result.get('error', 'Неизвестная ошибка')}"
