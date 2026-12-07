'use strict';
const selected = new Set();
const el = (id) => document.getElementById(id);
let photoImage = null;
let recipePage = 1;
let currentCalibration = null;
const recipesPerPage = 10;

function message(text, error = false) {
  const target = document.querySelector('.panel:not([hidden]) .inline-message');
  if (!target) return;
  target.textContent = text;
  target.classList.toggle('error', error);
  target.hidden = false;
}

async function api(path, options = {}) {
  const response = await fetch('/api/' + path, options);
  if (!response.ok) {
    let detail = 'Сервис недоступен. Повторите попытку.';
    try {
      const body = await response.json();
      detail = typeof body.detail === 'string' ? body.detail : 'Проверьте заполнение полей.';
    } catch (_) { /* Keep the readable fallback. */ }
    if (response.status === 401 && !path.startsWith('auth/')) {
      window.location.reload();
    }
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

function jsonPost(body) {
  return {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
}

el('logout').onclick = () => action(el('logout'), async () => {
  await api('auth/logout', {method: 'POST'});
  window.location.assign('/');
});

async function action(button, task) {
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  try { await task(); } catch (error) { message(error.message, true); }
  finally { button.disabled = false; button.removeAttribute('aria-busy'); }
}

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function countText(value, forms) {
  const lastTwo = value % 100;
  const last = value % 10;
  let form = forms[2];
  if (lastTwo < 11 || lastTwo > 14) {
    if (last === 1) form = forms[0];
    else if (last >= 2 && last <= 4) form = forms[1];
  }
  return value + ' ' + form;
}

function chips() {
  el('chips').replaceChildren();
  for (const ingredient of selected) {
    const button = node('button', ingredient + ' ×', 'chip');
    button.type = 'button';
    button.setAttribute('aria-label', 'Убрать ' + ingredient);
    button.onclick = () => { selected.delete(ingredient); chips(); };
    el('chips').append(button);
  }
}

function recipeCard(recipe, ranked = true) {
  const card = node('article', undefined, 'recipe');
  const meta = '#' + recipe.id + ' · ' + countText(recipe.cooking_time, ['минута', 'минуты', 'минут']);
  card.append(node('h3', recipe.name), node('p', meta, 'recipe-meta'));
  if (ranked) {
    card.append(node('p', 'Есть: ' + recipe.matched_ingredients.join(', '), 'matched'));
    card.append(node('p', recipe.missing_ingredients.length ? 'Не хватает: ' + recipe.missing_ingredients.join(', ') : 'Все ингредиенты есть', 'missing'));
  } else {
    card.append(node('p', recipe.ingredients.join(', ')));
  }
  const details = node('details');
  details.append(node('summary', 'Как приготовить'), node('p', recipe.instructions, 'instructions'));
  card.append(details);
  if (ranked) {
    const controls = node('div', undefined, 'feedback-actions');
    const like = node('button', '👍', 'feedback-button');
    const dislike = node('button', '👎', 'feedback-button');
    like.type = 'button'; dislike.type = 'button';
    like.title = 'Нравится'; dislike.title = 'Не нравится';
    like.setAttribute('aria-label', 'Нравится');
    dislike.setAttribute('aria-label', 'Не нравится');
    like.dataset.value = 'true'; dislike.dataset.value = 'false';
    like.classList.toggle('active', recipe.liked === true);
    dislike.classList.toggle('active', recipe.liked === false);
    like.setAttribute('aria-pressed', String(recipe.liked === true));
    dislike.setAttribute('aria-pressed', String(recipe.liked === false));
    like.onclick = () => sendFeedback(recipe, true, controls);
    dislike.onclick = () => sendFeedback(recipe, false, controls);
    controls.append(like, dislike);
    card.append(controls);
  }
  return card;
}

async function sendFeedback(recipe, liked, controls) {
  for (const button of controls.querySelectorAll('button')) button.disabled = true;
  try {
    await api('feedback', jsonPost({recipe_id: recipe.id, liked}));
    recipe.liked = liked;
    for (const button of controls.querySelectorAll('button')) {
      const selected = button.dataset.value === String(liked);
      button.classList.toggle('active', selected);
      button.setAttribute('aria-pressed', String(selected));
    }
    message('Ваш выбор учтён. Его можно изменить.');
  } catch (error) {
    message(error.message, true);
  } finally {
    for (const button of controls.querySelectorAll('button')) button.disabled = false;
  }
}

async function loadRecipes() {
  const recipes = await api('recipes');
  const pages = Math.max(1, Math.ceil(recipes.length / recipesPerPage));
  recipePage = Math.min(recipePage, pages);
  const start = (recipePage - 1) * recipesPerPage;
  el('recipe-list').replaceChildren(
    ...recipes.slice(start, start + recipesPerPage).map((recipe) => recipeCard(recipe, false))
  );
  if (!recipes.length) {
    el('recipe-list').append(node('p', 'Коллекция пуста. Добавьте рецепт или загрузите учебные данные.'));
  }
  const pagination = el('recipe-pagination');
  pagination.replaceChildren();
  if (pages > 1) {
    for (let page = 1; page <= pages; page += 1) {
      const button = node('button', String(page), page === recipePage ? 'active' : undefined);
      button.type = 'button';
      if (page === recipePage) button.setAttribute('aria-current', 'page');
      button.onclick = () => { recipePage = page; loadRecipes(); };
      pagination.append(button);
    }
  }
}

async function loadSummary() {
  const summary = await api('models');
  const preferences = summary.preferences;
  const grid = node('div', undefined, 'metric-grid');
  for (const [value, label] of [
    [summary.recipe_count, 'Рецептов'],
    [preferences.likes, 'Лайков'],
    [preferences.dislikes, 'Дизлайков'],
    [preferences.choices, 'Выборов в калибровке'],
    [preferences.ingredients, 'Ингредиентов с весом'],
    [preferences.updates, 'Всего обновлений модели']
  ]) {
    const metric = node('div', undefined, 'metric');
    metric.append(node('strong', String(value)), node('span', label));
    grid.append(metric);
  }
  const details = node('div', undefined, 'preference-details');
  details.append(node('h2', 'Веса ингредиентов'));
  const chart = node('div', undefined, 'weight-chart');
  for (const [title, items, kind] of [
    ['Нравятся', preferences.liked_ingredients, 'positive'],
    ['Не нравятся', preferences.disliked_ingredients, 'negative']
  ]) {
    const group = node('div', undefined, 'weight-group');
    group.append(node('h3', title));
    const maximum = Math.max(...items.map((item) => Math.abs(item.weight)), 0);
    if (!items.length) group.append(node('p', 'Пока нет данных', 'hint'));
    for (const item of items) {
      const row = node('div', undefined, 'weight-row');
      const track = node('div', undefined, 'weight-track');
      const bar = node('span', undefined, 'weight-bar ' + kind);
      bar.style.width = (Math.abs(item.weight) / maximum * 100) + '%';
      track.append(bar);
      row.append(node('span', item.name), track, node('strong', item.weight.toFixed(2)));
      group.append(row);
    }
    chart.append(group);
  }
  details.append(chart);

  const time = preferences.cooking_time;
  const timeLabels = {
    fast: 'Скорее нравятся быстрые блюда',
    slow: 'Скорее нравятся более долгие блюда',
    neutral: 'Предпочтение по времени пока не определено'
  };
  const timePanel = node('div', undefined, 'time-preference');
  timePanel.append(node('h2', 'Время приготовления'));
  timePanel.append(node('p', timeLabels[time.direction]));
  const timeTrack = node('div', undefined, 'time-track');
  const marker = node('span', undefined, 'time-marker');
  const position = 50 + Math.max(-1, Math.min(1, time.weight)) * 50;
  marker.style.left = position + '%';
  timeTrack.append(marker);
  const timeScale = node('div', undefined, 'time-scale');
  timeScale.append(node('span', 'Быстрые'), node('span', 'Нейтрально'), node('span', 'Долгие'));
  timePanel.append(timeTrack, timeScale);
  el('preference-summary').replaceChildren(grid, details);
  el('preference-summary').append(timePanel);
}

async function loadCalibration() {
  currentCalibration = await api('calibration');
  const content = el('calibration-content');
  const inventory = node('p', 'Продукты: ' + currentCalibration.ingredients.join(', '), 'calibration-inventory');
  const choices = node('div', undefined, 'calibration-grid');
  for (const recipe of currentCalibration.recipes) {
    const card = recipeCard(recipe, false);
    const button = node('button', 'Выбрать этот рецепт', 'primary');
    button.type = 'button';
    button.onclick = () => action(button, async () => {
      const rejected = currentCalibration.recipes.find((item) => item.id !== recipe.id);
      await api('calibration', jsonPost({
        preferred_recipe_id: recipe.id,
        rejected_recipe_id: rejected.id
      }));
      message('Выбор учтён. Показываем следующую пару.');
      await loadCalibration();
    });
    card.append(button);
    choices.append(card);
  }
  content.replaceChildren(inventory, choices);
}

for (const button of document.querySelectorAll('[data-tab]')) {
  button.onclick = () => action(button, async () => {
    for (const panel of document.querySelectorAll('.panel')) panel.hidden = panel.id !== button.dataset.tab;
    for (const tab of document.querySelectorAll('[data-tab]')) tab.classList.toggle('active', tab === button);
    if (button.dataset.tab === 'recipes') await loadRecipes();
    if (button.dataset.tab === 'calibration') await loadCalibration();
    if (button.dataset.tab === 'stats') await loadSummary();
  });
}

el('ingredient-form').onsubmit = (event) => {
  event.preventDefault();
  const value = el('ingredient').value.trim().toLowerCase();
  if (value) selected.add(value);
  el('ingredient').value = ''; chips();
};

el('photo').onchange = () => {
  selected.clear();
  chips();
  el('results-area').hidden = true;
  el('results').replaceChildren();
  el('detect').disabled = true;
  photoImage = null;
  el('preview-wrap').hidden = true;
  document.querySelector('.upload').hidden = false;
  const file = el('photo').files[0];
  if (!file) return;
  if (file.size > 10 * 1024 * 1024) {
    el('photo').value = '';
    return message('Выберите фото меньше 10 МБ.', true);
  }
  const image = new Image();
  const url = URL.createObjectURL(file);
  image.onload = () => {
    URL.revokeObjectURL(url); photoImage = image;
    const canvas = el('preview');
    const stageWidth = document.querySelector('.upload-stage').clientWidth;
    const heightLimit = parseFloat(getComputedStyle(canvas).maxHeight);
    const scale = Math.min(
      stageWidth * 0.8 / image.width,
      heightLimit / image.height
    );
    canvas.width = Math.round(image.width * scale); canvas.height = Math.round(image.height * scale);
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
    document.querySelector('.upload').hidden = true;
    el('preview-wrap').hidden = false; el('detect').disabled = false;
  };
  image.onerror = () => {
    URL.revokeObjectURL(url);
    el('photo').value = '';
    message('Не удалось открыть изображение.', true);
  };
  image.src = url;
};

el('remove-photo').onclick = () => {
  el('photo').value = '';
  photoImage = null;
  el('preview-wrap').hidden = true;
  document.querySelector('.upload').hidden = false;
  el('detect').disabled = true;
};

el('detect').onclick = () => action(el('detect'), async () => {
  const body = new FormData(); body.append('file', el('photo').files[0]);
  message('Распознаём продукты… Первый запуск может занять больше времени.');
  const result = await api('detect', {method: 'POST', body});
  for (const ingredient of result.ingredients) selected.add(ingredient);
  chips();
  const canvas = el('preview'), context = canvas.getContext('2d');
  context.drawImage(photoImage, 0, 0, canvas.width, canvas.height);
  const sx = canvas.width / result.image_size[0], sy = canvas.height / result.image_size[1];
  context.font = '14px Arial'; context.lineWidth = 2;
  for (const detection of result.detections) {
    const [x1, y1, x2, y2] = detection.bbox;
    context.strokeStyle = '#ffd85b'; context.fillStyle = '#423124';
    context.strokeRect(x1*sx, y1*sy, (x2-x1)*sx, (y2-y1)*sy);
    const label = detection.label + ' ' + Math.round(detection.confidence*100) + '%';
    const y = Math.max(18, y1*sy);
    context.fillRect(x1*sx, y-18, context.measureText(label).width+8, 20);
    context.fillStyle = '#fff'; context.fillText(label, x1*sx+4, y-3);
  }
  message(result.ingredients.length ? 'Продукты добавлены. Проверьте список перед подбором.' : 'Подходящие продукты не найдены. Добавьте их вручную.');
});

el('recommend').onclick = () => action(el('recommend'), async () => {
  if (!selected.size) throw new Error('Сначала добавьте хотя бы один продукт.');
  const result = await api('recommend', jsonPost({ingredients: [...selected], top_k: 5}));
  el('results-area').hidden = false;
  el('results').replaceChildren(...result.items.map((recipe) => recipeCard(recipe)));
  el('result-count').textContent = countText(result.items.length, ['рецепт', 'рецепта', 'рецептов']);
  if (!result.items.length) el('results').append(node('p', 'Из этих продуктов пока нечего приготовить. Добавьте свой рецепт или измените список.'));
  message('Подборка готова. Реакции сразу меняют ваши предпочтения.');
});

el('recipe-form').onsubmit = (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  action(form.querySelector('button'), async () => {
    const data = Object.fromEntries(new FormData(form));
    data.ingredients = data.ingredients.split(',').map((value) => value.trim()).filter(Boolean);
    data.cooking_time = Number(data.cooking_time);
    await api('recipes', jsonPost(data));
    form.reset(); recipePage = 1; await loadRecipes(); message('Рецепт сохранён и уже участвует в подборе.');
  });
};
el('recipe-import').onsubmit = (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  action(form.querySelector('button'), async () => {
    const body = new FormData();
    body.append('file', el('recipe-file').files[0]);
    const result = await api('recipes/import', {method: 'POST', body});
    form.reset(); recipePage = 1; await loadRecipes();
    message('Загружено новых рецептов: ' + result.recipes.created + '. Пропущено повторов: ' + result.recipes.skipped + '.');
  });
};
el('seed-recipes').onclick = () => action(el('seed-recipes'), async () => {
  const result = await api('ingest', {method: 'POST'});
  recipePage = 1; await loadRecipes();
  message('Добавлено рецептов: ' + result.recipes.created + '. Уже были в коллекции: ' + result.recipes.skipped + '.');
});

el('reset-model').onclick = () => {
  if (!window.confirm('Удалить все лайки, дизлайки и выборы калибровки?')) return;
  action(el('reset-model'), async () => {
    await api('model/reset', {method: 'POST'});
    el('results-area').hidden = true;
    el('results').replaceChildren();
    await loadSummary();
    message('Модель и вся статистика предпочтений сброшены.');
  });
};
