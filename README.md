# 🍲 Pantry Hunt

Pantry Hunt — учебный микросервисный прототип, который распознаёт продукты
на фотографии и подбирает рецепты на основании предпочтений пользователя.
Пользователь может добавить свои рецепты, ставить лайки и дизлайки,
а также калибровать рекомендации в специальном режиме.

## 🧩 Сервисы

- **Collector** — читает встроенный или загруженный JSON с рецептами.
- **Storage** — хранит рецепты и предпочтения в двух SQLite-таблицах.
- **ML Service** — запускает YOLO, фильтрует и ранжирует рецепты.
- **Web Master** — единая REST-точка входа и оркестратор пользовательских сценариев.
- **Visualization** — веб-интерфейс.

Каждый сервис запускается в отдельном Docker-контейнере. Постоянные данные и журналы
хранятся в `runtime/`.

## 🧠 Модели

Для детекции используется [YOLOv8s](https://docs.ultralytics.com/models/yolov8/), обученная на
[Global Gastronomic Culinary Dataset](https://huggingface.co/datasets/issai/Global_Gastronomic_Culinary_Dataset). Предобученный [checkpoint GFSD](https://issai.nu.edu.kz/wp-content/themes/issai-new/data/models/GFSD/yolov8s.pt)
должен лежать в `weights/yolov8s.pt`.

Ранжировщик — маленькая линейная online-модель. Она учит веса ингредиентов и предпочтение
по времени приготовления из лайков, дизлайков и парных выборов. Перед ранжированием
остаются рецепты хотя бы с одним совпадением и не более чем с двумя недостающими ингредиентами.

## 🚀 Быстрый запуск

Требуется Docker.

```bash
git clone https://github.com/pess-sander/pantry-hunt.git
cd pantry-hunt
docker compose up -d --build
```

После запуска откройте [http://localhost](http://localhost) в своём любимом браузере.