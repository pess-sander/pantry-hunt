"""Food detection and a tiny online ingredient preference model."""

import io
import json
import math
import threading
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import torch
from fastapi import File, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from ultralytics import YOLO

from common import (
    INGREDIENTS,
    ROOT,
    CalibrationChoice,
    Inventory,
    Reaction,
    remote,
    setup,
)

app, config, logger = setup('ml_service')
artifacts = Path(config['artifact_dir'])
if not artifacts.is_absolute():
    artifacts = ROOT / artifacts
artifacts.mkdir(parents=True, exist_ok=True)
weights_path = Path(config['weights_path'])
if not weights_path.is_absolute():
    weights_path = ROOT / weights_path
torch.set_num_threads(config['threads'])
Image.MAX_IMAGE_PIXELS = config['max_image_pixels']
detector = None
model_lock = threading.Lock()
predict_lock = threading.Lock()
TIME_FEATURE = '__cooking_time__'
DETECTOR_LABELS = {
    label: ingredient
    for ingredient, entry in INGREDIENTS.items()
    for label in entry.get('detector_labels', [])
}


def new_model(model_id=None):
    now = datetime.now(timezone.utc).isoformat()
    return {
        'id': model_id or uuid4().hex,
        'type': 'OnlineIngredientRanker',
        'status': 'active',
        'created_at': now,
        'updated_at': now,
        'weights': {},
        'updates': 0,
        'likes': 0,
        'dislikes': 0,
        'choices': 0,
    }


def load_model():
    path = artifacts / 'preferences.json'
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding='utf-8'))
            if loaded.get('type') == 'OnlineIngredientRanker':
                return loaded
        except (OSError, ValueError):
            logger.exception('Could not load preference model')
    return new_model()


model = load_model()


def recipe_features(recipe):
    ingredients = recipe['ingredients']
    value = 1 / len(ingredients)
    features = {ingredient: value for ingredient in ingredients}
    cooking_time = recipe.get('cooking_time', 30)
    features[TIME_FEATURE] = max(-1.0, min(1.0, (cooking_time - 30) / 30))
    return features


def score(recipe, current=None):
    current = current or model
    return sum(
        current['weights'].get(name, 0.0) * value
        for name, value in recipe_features(recipe).items()
    )


def update(features, current=None):
    current = current or model
    total = sum(
        current['weights'].get(name, 0.0) * value for name, value in features.items()
    )
    probability = 1 / (1 + math.exp(-max(-30, min(30, total))))
    error = 1 - probability
    learning_rate = config['learning_rate']
    shrink = 1 - learning_rate * config['l2']
    for name, value in features.items():
        previous = current['weights'].get(name, 0.0)
        current['weights'][name] = previous * shrink + learning_rate * error * value
    current['updates'] += 1
    current['updated_at'] = datetime.now(timezone.utc).isoformat()


def update_reaction(recipe, liked, current=None):
    current = current or model
    features = recipe_features(recipe)
    if not liked:
        features = {name: -value for name, value in features.items()}
    update(features, current)
    current['likes' if liked else 'dislikes'] += 1


def update_choice(preferred, rejected, current=None):
    current = current or model
    features = recipe_features(preferred)
    for name, value in recipe_features(rejected).items():
        features[name] = features.get(name, 0.0) - value
    features = {name: value for name, value in features.items() if value}
    update(features, current)
    current['choices'] += 1


def save_model(current=None, path=None):
    current = current or model
    path = path or artifacts / 'preferences.json'
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(current, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def version_path(model_id):
    if not model_id.isalnum():
        raise HTTPException(422, 'Некорректный ID модели.')
    return artifacts / f'model-{model_id}.json'


def model_summary_data(current):
    return {
        key: value for key, value in current.items() if key != 'weights'
    } | {
        'ingredient_weights': len(
            [name for name in current['weights'] if name != TIME_FEATURE]
        )
    }


def replay_preferences(model_id=None, status='active'):
    recipes = {
        recipe['id']: recipe
        for recipe in remote('GET', f'{config["storage_url"]}/recipes')
    }
    trained = new_model(model_id)
    preferences = remote('GET', f'{config["storage_url"]}/preferences')
    preferences.sort(key=lambda record: record['created_at'])
    for record in preferences:
        if record['type'] == 'reaction' and record['recipe_id'] in recipes:
            update_reaction(recipes[record['recipe_id']], record['liked'], trained)
        elif (
            record['type'] == 'calibration'
            and record['preferred_recipe_id'] in recipes
            and record['rejected_recipe_id'] in recipes
        ):
            update_choice(
                recipes[record['preferred_recipe_id']],
                recipes[record['rejected_recipe_id']],
                trained,
            )
    trained['status'] = status
    return trained


@app.post('/models', status_code=201)
def create_model():
    definition = new_model()
    definition['status'] = 'created'
    save_model(definition, version_path(definition['id']))
    return model_summary_data(definition)


@app.get('/models')
def list_models():
    versions = []
    for path in sorted(artifacts.glob('model-*.json')):
        try:
            versions.append(
                model_summary_data(json.loads(path.read_text(encoding='utf-8')))
            )
        except (OSError, ValueError):
            logger.exception('Could not read model version %s', path.name)
    return versions


@app.get('/models/{model_id}/summary')
def model_summary(model_id: str):
    path = version_path(model_id)
    if not path.is_file():
        raise HTTPException(404, 'Версия модели не найдена.')
    return model_summary_data(json.loads(path.read_text(encoding='utf-8')))


@app.post('/models/{model_id}/train')
def train(model_id: str):
    global model
    path = version_path(model_id)
    if not path.is_file():
        raise HTTPException(404, 'Версия модели не найдена.')
    definition = json.loads(path.read_text(encoding='utf-8'))
    if definition.get('status') != 'created':
        raise HTTPException(409, 'Эта версия модели уже обучена.')
    trained = replay_preferences(model_id, 'trained')
    with model_lock:
        model = trained
        save_model(model, path)
        save_model(model)
    return model_summary_data(trained)


@app.get('/summary')
def summary():
    recipes = remote('GET', f'{config["storage_url"]}/recipes')
    ordered = sorted(
        (
            (name, weight)
            for name, weight in model['weights'].items()
            if name != TIME_FEATURE
        ),
        key=lambda item: item[1],
    )
    time_weight = model['weights'].get(TIME_FEATURE, 0.0)
    if time_weight < -0.05:
        time_direction = 'fast'
    elif time_weight > 0.05:
        time_direction = 'slow'
    else:
        time_direction = 'neutral'
    return {
        'preferences': {
            'id': model['id'],
            'type': model['type'],
            'updates': model['updates'],
            'likes': model['likes'],
            'dislikes': model['dislikes'],
            'choices': model['choices'],
            'ingredients': len(ordered),
            'updated_at': model['updated_at'],
            'liked_ingredients': [
                {'name': name, 'weight': value}
                for name, value in reversed(ordered[-8:])
                if value > 0
            ],
            'disliked_ingredients': [
                {'name': name, 'weight': value}
                for name, value in ordered[:8]
                if value < 0
            ],
            'cooking_time': {
                'weight': time_weight,
                'direction': time_direction,
            },
        },
        'recipe_count': len(recipes),
        'detector': {
            'architecture': 'YOLOv8s',
            'weights': weights_path.name,
            'available': weights_path.is_file(),
            'device': config['device'],
            'classes': len(detector.names) if detector else None,
        },
    }


@app.post('/recommend')
def recommend(inventory: Inventory):
    recipes = remote('GET', f'{config["storage_url"]}/recipes')
    reactions = {
        record['recipe_id']: record['liked']
        for record in remote('GET', f'{config["storage_url"]}/preferences')
        if record.get('type') == 'reaction'
    }
    available = set(inventory.ingredients)
    candidates = []
    for recipe in recipes:
        required = set(recipe['ingredients'])
        matched = sorted(required & available)
        missing = sorted(required - available)
        if matched and len(missing) <= 2:
            candidates.append((len(missing), -score(recipe), recipe, matched, missing))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]['id']))
    result = []
    for _, _, recipe, matched, missing in candidates[: inventory.top_k]:
        result.append(
            {
                **recipe,
                'score': float(score(recipe)),
                'liked': reactions.get(recipe['id']),
                'matched_ingredients': matched,
                'missing_ingredients': missing,
            }
        )
    return {'items': result, 'model_version': model['id']}


@app.post('/feedback')
def feedback(reaction: Reaction):
    global model
    recipe = remote('GET', f'{config["storage_url"]}/recipes/{reaction.recipe_id}')
    preferences = remote('GET', f'{config["storage_url"]}/preferences')
    previous = [
        record
        for record in preferences
        if record.get('type') == 'reaction'
        and record['recipe_id'] == reaction.recipe_id
    ]
    payload = {'type': 'reaction', **reaction.model_dump()}
    if previous:
        record = remote(
            'PUT',
            f'{config["storage_url"]}/preferences/{previous[-1]["id"]}',
            json=payload,
        )
        for duplicate in previous[:-1]:
            remote(
                'DELETE',
                f'{config["storage_url"]}/preferences/{duplicate["id"]}',
            )
    else:
        record = remote(
            'POST', f'{config["storage_url"]}/preferences', json=payload
        )
    with model_lock:
        model = replay_preferences()
        save_model()
    return {'preference': record, 'score': score(recipe)}


@app.get('/calibration')
def calibration():
    recipes = remote('GET', f'{config["storage_url"]}/recipes')
    if len(recipes) < 2:
        raise HTTPException(422, 'Для калибровки нужны хотя бы два рецепта.')
    used = {
        tuple(sorted([record['preferred_recipe_id'], record['rejected_recipe_id']]))
        for record in remote('GET', f'{config["storage_url"]}/preferences')
        if record.get('type') == 'calibration'
    }
    pairs = []
    for index, first in enumerate(recipes):
        for second in recipes[index + 1 :]:
            if set(first['ingredients']) == set(second['ingredients']):
                continue
            ingredients = sorted(set(first['ingredients']) | set(second['ingredients']))
            if len(ingredients) <= config['max_calibration_ingredients']:
                key = tuple(sorted([first['id'], second['id']]))
                pairs.append(
                    (
                        key in used,
                        abs(score(first) - score(second)),
                        len(ingredients),
                        key,
                        ingredients,
                        first,
                        second,
                    )
                )
    if not pairs:
        raise HTTPException(422, 'Не удалось составить пару для калибровки.')
    _, _, _, _, ingredients, first, second = min(pairs)
    return {'ingredients': ingredients, 'recipes': [first, second]}


@app.post('/calibration')
def choose(choice: CalibrationChoice):
    global model
    if choice.preferred_recipe_id == choice.rejected_recipe_id:
        raise HTTPException(422, 'Выберите один из двух разных рецептов.')
    remote(
        'GET', f'{config["storage_url"]}/recipes/{choice.preferred_recipe_id}'
    )
    remote(
        'GET', f'{config["storage_url"]}/recipes/{choice.rejected_recipe_id}'
    )
    record = remote(
        'POST',
        f'{config["storage_url"]}/preferences',
        json={'type': 'calibration', **choice.model_dump()},
    )
    with model_lock:
        model = replay_preferences()
        save_model()
    return {'preference': record}


@app.post('/reset')
def reset():
    global model
    remote('DELETE', f'{config["storage_url"]}/preferences')
    with model_lock:
        model = new_model()
        save_model()
    return model_summary_data(model)


@app.post('/predict')
def predict(file: UploadFile = File(...)):
    global detector
    raw = file.file.read(config['max_upload_mb'] * 1024 * 1024 + 1)
    if len(raw) > config['max_upload_mb'] * 1024 * 1024:
        raise HTTPException(413, 'Фото слишком большое.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(raw))
            if image.width * image.height > config['max_image_pixels']:
                raise HTTPException(413, 'Слишком большое разрешение фото.')
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.load()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise HTTPException(
            422, 'Файл не является поддерживаемым изображением.'
        ) from exc
    if not weights_path.is_file():
        raise HTTPException(503, 'Не найден checkpoint YOLOv8s.')
    started = time.perf_counter()
    with predict_lock:
        if detector is None:
            detector = YOLO(str(weights_path))
        result = detector.predict(
            image,
            imgsz=config['image_size'],
            conf=config['confidence'],
            device=config['device'],
            verbose=False,
        )[0]
    detections = []
    untranslated = set()
    for box in result.boxes:
        class_id = int(box.cls.item())
        label = result.names[class_id]
        ingredient = DETECTOR_LABELS.get(label, label)
        if label not in DETECTOR_LABELS:
            untranslated.add(label)
            logger.warning('Missing Russian translation for detector class %s', label)
        detections.append(
            {
                'class_id': class_id,
                'source_label': label,
                'label': ingredient,
                'confidence': float(box.conf.item()),
                'bbox': [round(value, 1) for value in box.xyxy[0].tolist()],
            }
        )
    return {
        'detections': detections,
        'ingredients': sorted({row['label'] for row in detections}),
        'untranslated_labels': sorted(untranslated),
        'elapsed_ms': round((time.perf_counter() - started) * 1000, 1),
        'image_size': list(image.size),
        'detector_version': weights_path.name,
    }
