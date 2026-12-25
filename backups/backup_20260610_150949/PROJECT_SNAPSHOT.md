# PROJECT SNAPSHOT — Smart Farmer Bot

## Дата: 2026-06-09
## Статус: РАБОТАЕТ — рефакторинг завершён, логика разделена

---

## Архитектура

```
farmer_core.js  →  Mineflayer оболочка (движение, действия, сканирование)
       ↓ JSON stdin/stdout (1 сек)
   core.py       →  Оркестратор (конфиг, состояние, связь с JS)
       ↓ импорт
  farmer.py      →  Логика фермера (поле, инвентарь, решения)
       ↓ импорт
  map_core.py    →  Карта мира (бинарные чанки, MD5-хэши)
  step.py        →  A* pathfinding (build_route, build_blind_route)
```

---

## ФАЙЛЫ И ИХ РОЛИ

| Файл | Строк | Роль | Статус |
|------|-------|------|--------|
| `farmer_core.js` | 332 | Mineflayer оболочка, запускает `core.py` | ✅ РАБОТАЕТ |
| `core.py` | ~280 | Оркестратор: JSON I/O, state machine, stuck-логика | ✅ РАБОТАЕТ |
| `farmer.py` | ~240 | Логика фермера: scan_field, is_workable, farming actions | ✅ РАБОТАЕТ |
| `map_core.py` | 174 | Карта мира (бинарные чанки, MD5-хэши) | ✅ РАБОТАЕТ |
| `step.py` | 289 | A* pathfinding, can_stand_at, blind route | ✅ РАБОТАЕТ |
| `config.json` | — | Конфиг фермы (сундуки, поле, логика) | ✅ ОК |
| `world.map` | — | Бинарная карта на диске | ✅ ОК |
| `block_ids.json` | — | Таблица id→name блоков | ✅ ОК |

**Удалённые файлы:** `farmer_core.py` (логика перенесена в `core.py` + `farmer.py`)

---

## СВЯЗИ МЕЖДУ МОДУЛЯМИ

### `core.py` импортирует:
- `map_core.WorldMap` — карта мира
- `step.*` — pathfinding, stuck-обработка
- `farmer.*` — вся фермерская логика

### `farmer.py` импортирует:
- `time` — только стандартная библиотека
- Не зависит от `map_core` напрямую (получает `world_map` как аргумент)

### `farmer_core.js` запускает:
- `python -u core.py` (stdin/stdout pipe)

---

## КОНФИГ (config.json)

```json
{
  "CHESTS": {
    "supply": {"x": -13, "y": 68, "z": 2},
    "harvest": {"x": -8, "y": 68, "z": 1},
    "compost": {"x": -15, "y": 68, "z": -9}
  },
  "FIELD_BOUNDS": {
    "x_min": -18, "x_max": -11,
    "z_min": -10, "z_max": 1,
    "y": 67
  },
  "LOGIC": {
    "SEEDS_KEEP_MINIMUM": 10,
    "INTERACTION_RANGE": 3.5,
    "DELAY_AFTER_ACTION": 0.3
  }
}
```

**Важно:** `core.py` читает `config.json`, очищает ключи от пробелов, использует значения по умолчанию если файл сломан. Нет хардкода координат — всё из конфига.

---

## ЧТО ДОЛЖЕН ДЕЛАТЬ БОТ (целевой сценарий)

1. **СПАВН** → подключиться к серверу
2. **ИНВЕНТАРЬ** → проверить наличие:
   - мотыги (любой: wooden/stone/iron/diamond)
   - семян (wheat_seeds)
3. **СУНДУК supply** → если чего-то нет — пойти к сундуку, открыть, взять
4. **ПОЛЕ** → пойти к центру поля (FIELD_BOUNDS)
5. **ФАРМИНГ цикл**:
   - СКАНИРОВАТЬ поле: для каждой клетки (x,z) в FIELD_BOUNDS
   - ЕСЛИ блок = созревшая пшеница (id=191, metadata >= 7) → СОБРАТЬ (DIG)
   - ЕСЛИ блок = пусто/воздух И под ним = farmland (id=192) → ПОСАДИТЬ (PLACE seeds)
   - ЕСЛИ блок = dirt/grass И рядом вода → ВСПАХАТЬ (use hoe)
   - ПОВТОРЯТЬ пока есть работа
6. **СУНДУК harvest** → если инвентарь полон (wheat >= 32) — сдать урожай
7. **ПОВТОР** → вернуться к шагу 5

---

## КОНЕЧНЫЙ АВТОМАТ (core.py)

```
START → TO_SUPPLY_HOE (нет мотыги)
      → TO_SUPPLY_SEEDS (семян < 10)
      → TO_HARVEST (wheat >= 32)
      → TO_HARVEST_DEPOSIT_HOE (мотыг > 1)
      → TO_FIELD (всё ок)

TO_HARVEST_DEPOSIT_HOE → CHEST_OPEN → CHEST_DEPOSIT hoe → CHEST_CLOSE → START
TO_SUPPLY_HOE  → CHEST_OPEN → CHEST_WITHDRAW hoe → CHEST_CLOSE → START
TO_SUPPLY_SEEDS→ CHEST_OPEN → CHEST_WITHDRAW seeds → CHEST_CLOSE → START
TO_HARVEST     → CHEST_OPEN → CHEST_DEPOSIT wheat → CHEST_CLOSE → START
TO_FIELD       → дойти до центра поля → FARMING

FARMING → собрать созревшее → посадить пустое → WAIT (растёт)
        → SWITCH_STATE если нужно сдать/пополнить
```

---

## ПРОТОКОЛ JS ↔ PYTHON

### JS → PYTHON (sendState, каждые 1000ms)
```json
{
  "inventory": {"wheat_seeds": 64, "wheat": 5},
  "equipped_item": "wheat_seeds",
  "bot_pos": {"x": -12.5, "y": 68.0, "z": -3.2},
  "chunk": {"cx": -1, "cy": 4, "cz": 0, "blocks": [...]},
  "moving": false,
  "route_in_progress": false,
  "stuck": false,
  "stuck_time": 0
}
```

### PYTHON → JS (handlePythonCommand)
```json
{"action": "ROUTE", "steps": [{"x": -13, "y": 68, "z": -2}], "reason": "GO_TO_FIELD"}
{"action": "WAIT", "ms": 1000, "reason": "GROWING"}
{"action": "DIG", "x": -15, "y": 67, "z": -5}
{"action": "PLACE", "x": -15, "y": 67, "z": -5, "face": 1}
{"action": "EQUIP", "item": "wheat_seeds"}
{"action": "CHEST_OPEN", "x": -13, "y": 68, "z": 2}
{"action": "CHEST_WITHDRAW", "item": "wheat_seeds", "amount": 16}
{"action": "CHEST_DEPOSIT", "item": "wheat", "amount": 5}
{"action": "CHEST_CLOSE"}
```

---

## РЕФАКТОРИНГ (выполнен)

### Что было сделано:
1. **Удалён `farmer_core.py`** — монолит разделён
2. **`core.py`** — теперь только оркестратор:
   - JSON I/O с JS
   - State machine (START → TO_* → FARMING)
   - Обработка stuck, blocked positions
   - Чтение конфига, обновление карты/инвентаря
   - Вызов `farmer.py` для фермерских решений
3. **`farmer.py`** — чистая логика фермера:
   - `scan_field()` — сканирование поля
   - `is_workable()` — проверка пригодности блока
   - `find_workable_spots()` — поиск точек для работы
   - `pick_next_farming_action()` — следующее действие в FARMING
   - `decide_start_state()` — выбор начального состояния
   - `get_hoe_to_withdraw/deposit()` — работа с мотыгами
4. **Хардкод убран** — все координаты из `config.json`
5. **Связи сохранены** — `farmer_core.js` всё ещё запускает `core.py`

---

## ИЗВЕСТНЫЕ ОСОБЕННОСТИ

### ✅ Работает:
- A* pathfinding через `step.py`
- Карта с бинарным форматом `world.map`
- Обработка stuck с escape-маршрутом
- Сундуки: open/withdraw/deposit/close
- Сбор пшеницы (DIG) и посадка (PLACE)
- Экипировка предметов
- Не спамит ROUTE если бот уже идёт (`route_in_progress`)

### 📝 TODO (не критично):
- Вспахивание dirt рядом с водой (hoe action)
- Сбор dropped items с земли
- Проверка "всё поле созрело" — сейчас ждёт 5 секунд
- `is_close` использует abs diff, не евклидово расстояние
