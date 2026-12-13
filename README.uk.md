# ONVIF Device Scan

[English](README.md) · **Українська**

Власна версія застосунку для пошуку та керування камерами відеоспостереження
в локальній мережі. Написано з нуля (clean-room) на Python — жодного коду,
графіки чи текстів з оригінального ONVIF Device Manager.

> **Завантаження:** готова збірка для Windows — на сторінці
> [Releases](https://github.com/sheppard5/onvif-device-scan/releases/latest).

## Можливості (v1)

- 🔍 **Пошук камер** у LAN через WS-Discovery (multicast з усіх мережевих інтерфейсів)
- ➕ Ручне додавання камери за IP (для інших VLAN/підмереж)
- 🔐 Авторизація WS-Security UsernameToken (PasswordDigest) з автопоправкою
  на розсинхрон годинника камери
- ℹ️ Інформація про пристрій: виробник, модель, прошивка, серійний номер, сервіси
- 🎞 Профілі медіа: кодек, роздільність, кадри/с
- 📋 RTSP-адреса потоку одним кліком у буфер обміну (з логіном/паролем)
- ▶ Живе відео через зовнішній плеєр (ffplay або VLC, визначається автоматично)
- 📷 Знімок з камери (HTTP basic/digest) з показом у вікні
- 🕹 PTZ: стрілки та зум (утримуйте кнопку — рух, відпустіть — стоп)
- 🕒 Перевірка та синхронізація часу пристрою з ПК
- 🔄 Перезавантаження пристрою з підтвердженням
- 💾 Експорт списку камер у CSV (роздільник `;`, відкривається в Excel)
- 📜 Журнал усіх запитів для діагностики
- 🌐 **Веб-сканування підмережі** — знаходить камери, які не відповідають на ONVIF-discovery: перебір адрес .1–.254 за портами 80/443/554/8000/8080, з підказками за заголовками (Hikvision, Dahua тощо); відкриття у браузері або спроба підключити як ONVIF
- 🔌 **USB веб-камери цього ПК** — пошук перебором і кадр-прев'ю; якщо OpenCV немає, програма сама запропонує встановити його одним кліком

## Вимоги

- Python 3.9+ (Windows / Linux; tkinter входить у стандартний інсталятор Python для Windows)
- Опційно: `pip install pillow` — показ знімків у вікні (без Pillow знімок
  зберігається у файл і відкривається системним переглядачем)
- Опційно: ffplay (з пакета ffmpeg) або VLC — для живого відео

## Запуск

```bat
python app.py
```

1. Натисніть **«Сканувати мережу»** — камери з'являться у списку ліворуч.
2. Введіть логін/пароль камери вгорі та виберіть пристрій.
3. Вкладки праворуч: інформація, відео/знімки, PTZ, обслуговування.

Або завантажте готовий `ONVIF Device Scan.exe` зі сторінки
[Releases](https://github.com/sheppard5/onvif-device-scan/releases/latest) —
один файл, без інсталяції та без Python. Windows SmartScreen може попередити,
бо .exe не підписаний → **More info → Run anyway**.

## Файли

| файл | призначення |
| --- | --- |
| `app.py` | GUI (tkinter), потоки, журнал |
| `onvif_client.py` | двигун: WS-Discovery, SOAP, Device/Media/PTZ |
| `webscan.py` | сканування підмережі + USB-камери |
| `test_onvif_client.py` | офлайн-тести (`python -m unittest test_onvif_client`) |

## Android

Застосунок для Android (Kotlin + Jetpack Compose, ExoPlayer/RTSP) — у теці
[`onvif-android/`](onvif-android/): пошук, додавання за IP, інфо, Live RTSP
(відео + звук), знімок, PTZ і reboot. Збирається в Android Studio.

## Типові проблеми

- **«Відмовлено в доступі» при правильному паролі** — найчастіше збитий
  годинник камери (digest-авторизація чутлива до часу). Застосунок показує
  попередження в журналі; синхронізуйте час на вкладці «Обслуговування».
- **Камера не знаходиться скануванням** — вона в іншому VLAN або multicast
  заблоковано на комутаторі. Додайте її вручну за IP.
- **Знімок не завантажується, а RTSP працює** — деякі камери віддають знімок
  лише з інших прав користувача або взагалі не підтримують snapshot URI.

## План v2

PTZ-пресети, вкладка мережевих налаштувань, керування користувачами пристрою,
події (PullPoint), вбудований перегляд відео.

## Saved cameras, grid view & ordering (desktop)

- **Per-camera credentials** are saved automatically on a successful Connect and
  reused next time. Passwords are encrypted with Windows DPAPI (tied to your
  Windows account) in `%APPDATA%\OnvifDeviceScan\config.json`.
- The **camera list persists** across restarts. Right-click a camera to remove it.
- **Order:** select a camera and use the **▲ / ▼** buttons above the list.
- **All cameras** button opens a live mosaic (periodic snapshots). **Double-click**
  a tile to enlarge it full-screen; **← / →** switch cameras, **Esc** closes.
  The grid needs Pillow (`pip install pillow`).
