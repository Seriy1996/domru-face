# Архитектура проекта `domru-face`

## 1. Железо и окружение
- **Целевая платформа:** ТВ-приставка X96Q (Allwinner H313, 4× ARM Cortex-A53 `CPU0–3`, 2 ГБ RAM), Armbian + Docker (порт `8080`).
- **Стек технологий:** Python 3.11, `aiohttp`, `aiomqtt`, `onnxruntime` (`CPUExecutionProvider`), `numpy`, `Pillow`, `ffmpeg` / `ffprobe` (внешний процесс с флагами `-skip_loop_filter noref`, `-timeout 5000000` и `fast_bilinear`, вывод кадров в `rawvideo` `rgb24` с настраиваемым разрешением анализа).

## 2. Модули приложения

- **`app/main.py`** — точка входа: загрузка эталонных эмбеддингов, запуск фонового MQTT-сервиса `DealgateMqttService`, веб-сервера `start_web_server`, цикла обработки видео `run_video_worker` и корректное закрытие общей HTTP-сессии при завершении.
- **`app/config.py`** — потокобезопасное чтение и запись настроек в `data/settings.json` с автоматическим ограничением лимитов под параметры потока:
  - *Поток и дверь:* `stream_source`, `stream_url`, `camera_id`, `door_id`, `auto_open`, `auto_open_cooldown`, `light_stream`, `stream_width`, `stream_height`, `stream_fps`, `stream_bitrate`, `analysis_size`, `idle_fps`, `fps`, `crop_x`.
  - *Распознавание:* `min_face_px`, `min_sharpness`, `similarity_threshold`, `det_threshold`.
  - *Яндекс Умный дом (MQTT):* `mqtt_enabled`, `mqtt_host`, `mqtt_port`, `mqtt_user`, `mqtt_pass`, `mqtt_client_id`, `mqtt_topic_power`, `mqtt_topic_open`, `mqtt_topic_motion`.
- **`app/domru_api.py`** — клиент API «Умный Дом.ру» с единой переиспользуемой сессией `aiohttp.ClientSession` (`get_http_session` / `close_http_session`), SMS-авторизацией, автообновлением токенов в `data/domru_tokens.json`, получением списка камер/дверей, открытием замка и получением ссылки на H.264 поток.
- **`app/mqtt_service.py`** — класс `DealgateMqttService` для интеграции с Яндекс Умным домом через облачный брокер `mqtt.dealgate.ru`:
  - Подписка на топик кнопки (`mqtt_topic_power`) для открытия двери от Алисы и автоматический сброс состояния в `"0"`.
  - Публикация импульсов (`"1"` на 30 сек → `"0"`, кулдаун 35 сек) в топик датчика открытия (`mqtt_topic_open`) при распознавании лица и в топик датчика движения (`mqtt_topic_motion`) при входящем вызове.
  - Фоновый опрос `/rest/v1/places/{pid}/events` (раз в 1.5 сек, проверка `eventTypeName.startswith("accessControlCall")` и `source.id`) активируется только при обнаружении человека в кадре (+10 сек после ухода).
- **`app/face_engine.py`** — пайплайн `YuNetSFacePipeline` с потокобезопасными многоразовыми буферами NumPy (`threading.local`) и быстрым препроцессингом `Image.BOX`:
  - Детектор: `models/face_detection_yunet_320_int8.onnx` (`320×320`, INT8, `threads=2`).
  - Распознаватель: `models/face_recognition_sface_2021dec_int8.onnx` (выравнивание по 5 точкам в `112×112`, INT8, `threads=3`, косинусное сходство).
- **`app/face_tracker.py`** — класс `FaceTracker`:
  - Фильтрация по размеру лица (`min_face_px` с учётом разрешения кадра), отсев профилей и наклонов головы по 5 ключевым точкам (`_is_frontal_face`), оценка резкости по градиенту (`min_sharpness`).
  - Мгновенное подтверждение при высоком сходстве (`≥ threshold + 0.07`) или по 2 кадрам подряд (`streaks`), адаптивный кэш неизвестных (первые 3 фронтальных кадра без TTL → затем кэш `2.0` с), IoU-кэш известных (`5.0` с, IoU `> 0.25`) и замер времени от появления человека в кадре до распознавания.
- **`app/stream_reader.py`** — получение URL потока, диагностика параметров видео через `ffprobe` (`probe_stream_info`: разрешение, FPS, битрейт) и запуск `ffmpeg` с квадратной обрезкой (`crop_x`), масштабированием без апскейла до `analysis_size` и выводом в `rawvideo` (`rgb24`).
- **`app/door_service.py`** — логика автооткрытия двери с защитой от параллельных вызовов, кулдауном и записью в оперативную историю.
- **`app/video_worker.py`** — основной цикл чтения сырых кадров с адаптивным «Турбо-режимом» FPS (`idle_fps` в покое → `fps` при появлении человека и +5 сек после), неблокирующим кодированием JPEG в потоке, защитой от зависаний при перезапуске FFmpeg (`_kill_ffmpeg` с таймаутом) и замером бюджета кадра.
- **`app/telemetry.py`** — ленивая телеметрия (чтение `/proc` и датчиков только при наличии активных WebSocket-клиентов), хранение последнего кадра, очереди 6 последних лиц (`RECENT_FACES`), 5 последних открытий двери (`DOOR_HISTORY`) и рассылка по WebSocket с таймаутами отправки.
- **`app/web/`** — модульный веб-сервер `aiohttp` и фронтенд на нативных ES-модулях:
  - *Бэкенд-роутеры:* `server.py` (точка сборки, WebSocket, статика и настройки), `auth_routes.py` (SMS-авторизация Дом.ру), `domru_routes.py` (камеры, двери, открытие замка, `ffprobe`-проверка потока и тест MQTT), `faces_routes.py` (список, миниатюры, атомарное сохранение и удаление эталонов).
  - *Фронтенд (`static/`):* `index.html`, `style.css` (современный тёмный интерфейс с адаптацией под мобильные и ПК) и ES-модули `js/` (`main.js`, `utils.js`, `ui-builder.js`, `chart.js`, `tab-camera.js`, `tab-base.js`, `tab-settings.js`, `auth-modal.js`).
