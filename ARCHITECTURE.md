# Архитектура проекта `domru-face`

## 1. Железо и окружение
- **Целевая платформа:** ТВ-приставка X96Q (Allwinner H313, 4× ARM Cortex-A53 `CPU0–3`, 2 ГБ RAM), Armbian + Docker (порт `8080`).
- **Стек технологий:** Python 3.11, `aiohttp`, `aiomqtt`, `onnxruntime` (`CPUExecutionProvider`), `numpy`, `Pillow`, `ffmpeg` (внешний процесс с флагами `-skip_loop_filter noref` и `fast_bilinear`, вывод кадров `PPM P6` в нативном разрешении `≤640×640`).

## 2. Модули приложения

- **`app/main.py`** — точка входа: загрузка эталонных эмбеддингов (с дисковым кэшированием), запуск фонового MQTT-сервиса `DealgateMqttService`, веб-сервера `start_web_server`, цикла обработки видео `run_video_worker` и корректное закрытие общей HTTP-сессии при завершении.
- **`app/config.py`** — потокобезопасное чтение и запись настроек в `data/settings.json`:
  - *Поток и дверь:* `stream_source`, `stream_url`, `camera_id`, `door_id`, `auto_open`, `auto_open_cooldown`, `light_stream`, `idle_fps`, `fps`, `crop_x`.
  - *Распознавание:* `min_face_px`, `min_sharpness`, `similarity_threshold`, `det_threshold`.
  - *Яндекс Умный дом (MQTT):* `mqtt_enabled`, `mqtt_host`, `mqtt_port`, `mqtt_user`, `mqtt_pass`, `mqtt_client_id`, `mqtt_topic_power`, `mqtt_topic_open`, `mqtt_topic_motion`.
- **`app/domru_api.py`** — клиент API «Умный Дом.ру» с единой переиспользуемой сессией `aiohttp.ClientSession` (`get_http_session` / `close_http_session`), SMS-авторизацией, автообновлением токенов в `data/domru_tokens.json`, получением списка камер/дверей, открытием замка и получением ссылки на H.264 поток.
- **`app/mqtt_service.py`** — класс `DealgateMqttService` для интеграции с Яндекс Умным домом через облачный брокер `mqtt.dealgate.ru`:
  - Подписка на топик кнопки (`mqtt_topic_power`) для открытия двери от Алисы и автоматический сброс состояния в `"0"`.
  - Публикация импульсов (`"1"` на 30 сек → `"0"`, кулдаун 35 сек) в топик датчика открытия (`mqtt_topic_open`) при распознавании лица и в топик датчика движения (`mqtt_topic_motion`) при входящем вызове.
  - Фоновый опрос `/rest/v1/places/{pid}/events` (раз в 1.5 сек, проверка `eventTypeName.startswith("accessControlCall")` и `source.id`) активируется только при обнаружении человека в кадре (+10 сек после ухода).
- **`app/face_engine.py`** — пайплайн `YuNetSFacePipeline` с потокобезопасными многоразовыми буферами NumPy (`threading.local`) и дисковым кэшем эмбеддингов `data/known_faces/.emb_cache.json`:
  - Детектор: `models/face_detection_yunet_320_int8.onnx` (`320×320`, INT8, `threads=2`).
  - Распознаватель: `models/face_recognition_sface_2021dec_int8.onnx` (выравнивание по 5 точкам в `112×112`, INT8, `threads=3`, косинусное сходство).
- **`app/face_tracker.py`** — класс `FaceTracker`:
  - Фильтрация по размеру лица (`min_face_px` с учётом разрешения кадра), отсев профилей и наклонов головы по 5 ключевым точкам (`_is_frontal_face`), оценка резкости по градиенту (`min_sharpness`).
  - Мгновенное подтверждение при высоком сходстве (`≥ threshold + 0.07`) или по 2 кадрам подряд (`streaks`), адаптивный кэш неизвестных (первые 3 фронтальных кадра без TTL → затем кэш `2.0` с) и IoU-кэш известных (`5.0` с, IoU `> 0.25`).
- **`app/stream_reader.py`** — получение URL потока и запуск `ffmpeg` с квадратной обрезкой (`crop_x`), масштабированием `min(640, iw)` без апскейла лёгкого потока и выводом в `image2pipe` (`ppm`).
- **`app/door_service.py`** — логика автооткрытия двери с защитой от параллельных вызовов, кулдауном и записью в оперативную историю.
- **`app/video_worker.py`** — основной цикл чтения PPM-кадров с адаптивным «Турбо-режимом» FPS (`idle_fps` в покое → `fps` при появлении человека и +5 сек после), замером CPU-времени FFmpeg и бюджета кадра.
- **`app/telemetry.py`** — ленивая телеметрия (чтение `/proc` и датчиков только при наличии активных WebSocket-клиентов), хранение последнего кадра, очереди 6 последних лиц (`RECENT_FACES`), 5 последних открытий двери (`DOOR_HISTORY`) и рассылка по WebSocket.
- **`app/web/`** — веб-сервер `aiohttp` (`server.py`, `auth_routes.py`) и модульная статика (`static/index.html`, `style.css`, `app.js`):
  - **Камера:** видеотрансляция с процентными рамками лиц, HUD-метриками, кнопкой ручного открытия, интерактивным графиком производительности на Canvas (с переключаемой легендой и автоперестроением масштаба) и журналом открытий.
  - **База:** последние 6 распознанных лиц с сохранением эталона в один клик (атомарная запись через `os.replace`) и сетка сохранённых фото.
  - **Настройки:** 3 сворачиваемых блока (аккордеон), модальное окно пошаговой SMS-авторизации Дом.ру, раздельная настройка FPS в простое и при обнаружении, кнопки тестирования MQTT-топиков.
