# Архитектура проекта `domru-face`

## 1. Железо и окружение
- **Целевая платформа:** ТВ-приставка X96Q (Allwinner H313, 4× ARM Cortex-A53, 2 ГБ RAM), Armbian + Docker (порт `8080`).
- **Стек технологий:** Python 3.11, `aiohttp`, `aiomqtt`, `onnxruntime` (`CPUExecutionProvider`), `numpy`, `Pillow`, `ffmpeg` (внешний процесс, вывод сырых кадров `640×640` RGB24).

## 2. Модули приложения

- **`app/main.py`** — точка входа: загрузка эталонных эмбеддингов, запуск фонового MQTT-сервиса `DealgateMqttService`, веб-сервера `start_web_server`, цикла обработки видео `run_video_worker` и корректное закрытие общей HTTP-сессии при завершении.
- **`app/config.py`** — потокобезопасное чтение и запись настроек в `data/settings.json`:
  - *Поток и дверь:* `stream_source`, `stream_url`, `camera_id`, `door_id`, `auto_open`, `auto_open_cooldown`, `light_stream`, `fps`, `crop_x`.
  - *Распознавание:* `min_face_px`, `min_sharpness`, `similarity_threshold`, `det_threshold`.
  - *Яндекс Умный дом (MQTT):* `mqtt_enabled`, `mqtt_host`, `mqtt_port`, `mqtt_user`, `mqtt_pass`, `mqtt_client_id`, `mqtt_topic_power`, `mqtt_topic_open`, `mqtt_topic_motion`.
- **`app/domru_api.py`** — клиент API «Умный Дом.ру» с единой переиспользуемой сессией `aiohttp.ClientSession` (`get_http_session` / `close_http_session`), SMS-авторизацией, автообновлением токенов в `data/domru_tokens.json`, получением списка камер/дверей, открытием замка и получением ссылки на H.264 поток.
- **`app/mqtt_service.py`** — класс `DealgateMqttService` для интеграции с Яндекс Умным домом через облачный брокер `mqtt.dealgate.ru`:
  - Подписка на топик кнопки (`mqtt_topic_power`) для открытия двери от Алисы и автоматический сброс состояния в `"0"`.
  - Публикация импульсов (`"1"` на 30 сек → `"0"`, кулдаун 35 сек) в топик датчика открытия (`mqtt_topic_open`) при распознавании лица и в топик датчика движения (`mqtt_topic_motion`) при входящем вызове.
  - Фоновый опрос `/rest/v1/places/{pid}/events` (раз в 1.5 сек, проверка `eventTypeName.startswith("accessControlCall")` и `source.id`) активируется только при обнаружении человека в кадре (+10 сек после ухода).
- **`app/face_engine.py`** — пайплайн `YuNetSFacePipeline`:
  - Детектор: `models/face_detection_yunet_320_int8.onnx` (вход `320×320`, INT8, ~64 мс на X96Q).
  - Распознаватель: `models/face_recognition_sface_2021dec_int8.onnx` (выравнивание по 5 ключевым точкам в `112×112`, косинусное сходство с базой из `data/known_faces/`).
- **`app/face_tracker.py`** — класс `FaceTracker`: фильтрация мелких лиц (`min_face_px`), оценка резкости по градиенту (`min_sharpness`), подтверждение личности по 2 кадрам подряд (`streaks`) перед автооткрытием и записью в IoU-кэш (`KNOWN_CACHE_TTL = 5.0` с, `UNKNOWN_CACHE_TTL = 1.5` с).
- **`app/stream_reader.py`** — получение URL потока и запуск `ffmpeg` с квадратной обрезкой (`crop_x`) и масштабированием в `640×640`.
- **`app/door_service.py`** — логика автооткрытия двери с защитой от параллельных вызовов, кулдауном и записью в историю.
- **`app/video_worker.py`** — основной цикл чтения кадров (с принудительным завершением `ffmpeg` при сетевом обрыве), детекции, трекинга, автооткрытия, уведомления `DealgateMqttService` и отправки кадров в телеметрию.
- **`app/telemetry.py`** — потокобезопасное хранилище последнего кадра, очереди 6 последних лиц (`RECENT_FACES`), 5 последних открытий двери (`DOOR_HISTORY`), системных метрик (`det_ms`, `rec_ms`, `fps`, `uptime`, CPU/RAM/Temp) и рассылка по WebSocket.
- **`app/web/`** — веб-сервер `aiohttp` (`server.py`, `auth_routes.py`) и статический интерфейс (`static/`):
  - **Камера:** видеотрансляция с наложением рамок лиц, HUD-метриками, кнопкой ручного открытия, графиком производительности на Canvas и журналом открытий.
  - **База:** последние 6 распознанных лиц с сохранением эталона в один клик (атомарная запись через `os.replace`) и сетка сохранённых фото.
  - **Настройки:** 5 сворачиваемых разделов (CSS-аккордеон), всплывающие уведомления и кнопки тестирования MQTT-топиков.
