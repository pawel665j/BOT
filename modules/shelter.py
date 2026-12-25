#!/usr/bin/env python3
"""
SHELTER MODULE — Модуль ночного укрытия (v1).
Два уровня защиты:
  Уровень 1: "Нора" — копаем яму 3 блока вниз, закрываемся блоком сверху.
  Уровень 2: "Дом" — идём в известный дом, закрываем дверь, спим/ждём.

Время суток:
  0-1000:   DAWN  (рассвет, выходим из укрытия)
  1000-12000: DAY (день, активность)
  12000-13000: DUSK (закат, начинаем прятаться)
  13000-23000: NIGHT (ночь, в укрытии)
  23000-24000: DAWN (рассвет, выходим)

Укрытие активируется при time >= 12000 (DUSK), чтобы успеть ДО мобов.
Выход при time < 12000 (DAWN/DAY).
"""
import math

# --- КОНФИГУРАЦИЯ ---
DUSK_START = 12000      # Начинаем прятаться (закат)
NIGHT_START = 13000     # Ночь — мобы спавнятся
NIGHT_END = 23000       # Конец ночи
DAWN_END = 1000         # Конец рассвета

SHELTER_DEPTH = 1       # Глубина норы (1 = просто блок над головой, не закапываем глубоко)

# --- СОСТОЯНИЕ УКРЫТИЯ ---
_shelter_state = {
    "phase": None,          # None, "digging", "covering", "waiting", "exiting"
    "shelter_pos": None,    # (x, y, z) — позиция норы
    "surface_y": None,      # y поверхности (запоминаем)
    "home_pos": None,       # (x, y, z) — позиция дома (уровень 2)
    "home_discovered": False,
    "has_bed": False,
    "has_door": False,
}

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для shelter модуля.
    Высокий score при наступлении ночи (DUSK/NIGHT).
    """
    time_of_day = state.get("time", 0)
    pos = state.get("pos", {})
    y = pos.get("y", 64)
    
    # Если уже в укрытии (глубоко под землёй или в доме) — держим высокий score
    if _shelter_state["phase"] in ("covering", "waiting"):
        if time_of_day < 12000:
            # Утро — нужно выходить
            return 0.95
        # Ночь — остаёмся в укрытии
        return 0.95
    
    # Если утро/день — не нужно укрытие
    if time_of_day < DUSK_START:
        return 0.0
    
    # DUSK (12000-13000) — начинаем готовиться, score растёт
    if DUSK_START <= time_of_day < NIGHT_START:
        # Чем ближе к ночи, тем выше score
        progress = (time_of_day - DUSK_START) / (NIGHT_START - DUSK_START)
        return 0.6 + progress * 0.35  # 0.6 → 0.95
    
    # NIGHT (13000-23000) — максимальный score
    if NIGHT_START <= time_of_day <= NIGHT_END:
        return 0.95
    
    # DAWN (23000-24000 + 0-1000) — выходим
    return 0.0


def execute(state, world_map):
    """
    Выполняет логику укрытия.
    Возвращает: dict (команда) или None.
    """
    global _shelter_state
    
    time_of_day = state.get("time", 0)
    pos = state.get("pos", {})
    x, y, z = pos.get("x", 0), pos.get("y", 64), pos.get("z", 0)
    inventory = state.get("inventory", {})
    
    # === УТРО: ВЫХОДИМ ИЗ УКРЫТИЯ ===
    if time_of_day < DUSK_START:
        if _shelter_state["phase"] is not None:
            return _handle_exit(state, world_map)
        return None  # Не в укрытии, не нужно ничего делать
    
    # === НОЧЬ: УКРЫВАЕМСЯ ===
    # Уровень 2: Есть дом — идём домой
    if _shelter_state["home_discovered"]:
        return _handle_home_shelter(state, world_map)
    
    # Уровень 1: Нет дома — копаем нору
    return _handle_burrow_shelter(state, world_map)


# =========================================================================
# УРОВЕНЬ 1: НОРА (копаем вниз)
# =========================================================================

def _handle_burrow_shelter(state, world_map):
    """Копаем яму 3 блока вниз, закрываемся блоком сверху."""
    global _shelter_state
    pos = state.get("pos", {})
    x, y, z = pos.get("x", 0), pos.get("y", 64), pos.get("z", 0)
    inventory = state.get("inventory", {})

    # ПРОВЕРКА НА ВОДУ: Нельзя рыть нору в воде!
    # Проверяем сам блок и блок под ногами
    if _is_standing_in_water(world_map, x, y, z):
        # Ищем сушу поблизости
        dry_land = _find_nearest_land(world_map, x, y, z)
        if dry_land:
            return {
                "action": "ROUTE",
                "steps": [{"x": dry_land[0], "y": dry_land[1], "z": dry_land[2]}],
                "reason": "SHELTER: Moving to dry land to dig burrow"
            }
        else:
            # Если суши нет в карте — просто плывём в случайную сторону, 
            # чтобы обновить карту, но не возвращаем None!
            return {
                "action": "ROUTE",
                "steps": [{"x": x + 5, "y": y, "z": z + 5}],
                "reason": "SHELTER: Panic swimming to find land"
            }
    
    phase = _shelter_state["phase"]
    
    # Фаза 0: Начинаем — запоминаем поверхность
    if phase is None or phase == "exiting":
        _shelter_state["phase"] = "digging"
        _shelter_state["surface_y"] = int(y)
        _shelter_state["shelter_pos"] = (int(x), int(y), int(z))
        return {"action": "WAIT", "ms": 100, "reason": "SHELTER_PREPARE"}
    
    # Фаза 1: Копаем вниз (3 блока)
    if phase == "digging":
        target_y = _shelter_state["surface_y"] - SHELTER_DEPTH
        current_y = int(y)
        
        if current_y > target_y:
            # Проверяем, можно ли копать блок под ногами
            dig_y = current_y - 1
            block = world_map.get_block(int(x), dig_y, int(z))
            if block:
                name = world_map.get_block_name(block[0])
                # Если блок уже air — пропускаем
                if name == 'air':
                    # Уже сломан — падаем вниз
                    return {"action": "WAIT", "ms": 200, "reason": "SHELTER_FALLING"}
                # Если под нами листва/лианы — копать нору нельзя, будем падать
                if 'leaves' in name or name in ('vine', 'cave_vines', 'cave_vines_plant'):
                    return {"action": "WAIT", "ms": 500, "reason": "SHELTER_UNSTABLE_GROUND"}
                # Если блок не копается руками (камень, обсидиан, бедрок) — пропускаем
                if name in ('stone', 'granite', 'diorite', 'andesite', 'cobblestone', 'bedrock', 'obsidian', 'deepslate'):
                    # Пропускаем этот блок, считаем что уже докопали
                    _shelter_state["phase"] = "covering"
                    return {"action": "WAIT", "ms": 200, "reason": "SHELTER_SKIP_HARD_BLOCK"}
            else:
                # Блок неизвестен — предполагаем air
                return {"action": "WAIT", "ms": 200, "reason": "SHELTER_FALLING"}
            # Копаем блок под ногами
            return {
                "action": "DIG",
                "x": int(x),
                "y": dig_y,
                "z": int(z),
                "reason": "SHELTER_DIG_DOWN"
            }
        else:
            # Докопали — переходим к закрытию
            _shelter_state["phase"] = "covering"
            return {"action": "WAIT", "ms": 200, "reason": "SHELTER_DUG_READY"}
    
    # Фаза 2: Закрываем сверху блоком
    if phase == "covering":
        # Ищем блок для закрытия (dirt, cobblestone, planks, и т.д.)
        block_item = _find_building_block(inventory)
        if block_item:
            cover_y = int(y) + 2  # верх шахты, над головой
            for dx, dz, face in [(1, 0, 4), (-1, 0, 5), (0, 1, 2), (0, -1, 3)]:
                ref = world_map.get_block(int(x) + dx, cover_y, int(z) + dz)
                if ref and ref[0] != 0:
                    _shelter_state["phase"] = "waiting"
                    return {"action": "PLACE", "x": int(x) + dx, "y": cover_y,
                            "z": int(z) + dz, "face": face, "item": block_item,
                            "reason": "SHELTER_COVER_TOP"}
        else:
            # Нет блока — просто ждём в яме (всё равно мобы не достанут)
            _shelter_state["phase"] = "waiting"
            return {"action": "WAIT", "ms": 2000, "reason": "SHELTER_NO_BLOCK_WAIT"}
    
    # Фаза 3: Ждём утра
    if phase == "waiting":
        return {"action": "WAIT", "ms": 2000, "reason": "SHELTER_WAITING_NIGHT"}
    
    return None


def _handle_exit(state, world_map):
    """Выходим из укрытия утром."""
    global _shelter_state
    pos = state.get("pos", {})
    x, y, z = pos.get("x", 0), pos.get("y", 64), pos.get("z", 0)
    
    phase = _shelter_state["phase"]
    
    if phase == "waiting":
        # Докапываем блок над головой
        _shelter_state["phase"] = "exiting"
        block_above_y = int(y) + 1
        return {
            "action": "DIG",
            "x": int(x),
            "y": block_above_y,
            "z": int(z),
            "reason": "SHELTER_EXIT_DIG_TOP"
        }
    
    if phase == "exiting":
        # Поднимаемся на поверхность: копаем вверх + ставим блок под ноги для столба
        surface_y = _shelter_state.get("surface_y", int(y) + SHELTER_DEPTH)
        current_y = int(y)
        
        if current_y < surface_y:
            # Сначала копаем блок над головой
            return {
                "action": "DIG",
                "x": int(x),
                "y": current_y + 1,
                "z": int(z),
                "reason": "SHELTER_EXIT_DIG_UP"
            }
        else:
            # На поверхности — сбрасываем состояние
            _shelter_state["phase"] = None
            _shelter_state["shelter_pos"] = None
            return {"action": "WAIT", "ms": 100, "reason": "SHELTER_EXIT_DONE"}
    
    # Если не в укрытии — просто сбрасываем
    _shelter_state["phase"] = None
    return None


# =========================================================================
# УРОВЕНЬ 2: ДОМ (идём домой)
# =========================================================================

def _handle_home_shelter(state, world_map):
    """Идём в дом, закрываем дверь, спим/ждём."""
    global _shelter_state
    pos = state.get("pos", {})
    x, y, z = pos.get("x", 0), pos.get("y", 64), pos.get("z", 0)
    home_pos = _shelter_state.get("home_pos")
    
    if not home_pos:
        return _handle_burrow_shelter(state, world_map)  # Fallback
    
    # Проверяем расстояние до дома
    dist = math.sqrt((x - home_pos[0])**2 + (y - home_pos[1])**2 + (z - home_pos[2])**2)
    
    # Если далеко — идём домой
    if dist > 3.0:
        return {
            "action": "ROUTE",
            "steps": [{"x": home_pos[0], "y": home_pos[1], "z": home_pos[2]}],
            "reason": "SHELTER_GO_HOME"
        }
    
    # Дома — закрываем дверь если есть
    if _shelter_state.get("has_door"):
        # TODO: найти дверь рядом и закрыть
        pass
    
    # Спим если есть кровать
    if _shelter_state.get("has_bed"):
        # TODO: найти кровать и использовать
        pass
    
    # Просто ждём в доме
    return {"action": "WAIT", "ms": 2000, "reason": "SHELTER_HOME_WAIT"}


# =========================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================================================================

def _is_standing_in_water(world_map, x, y, z):
    """Проверяет, не в воде ли мы."""
    # Проверяем только блок под ногами (где мы стоим)
    block = world_map.get_block(int(x), int(y), int(z))
    if block:
        name = world_map.get_block_name(block[0])
        if "water" in name:
            return True
    # Проверяем блок ниже (если мы вплавь)
    block_below = world_map.get_block(int(x), int(y) - 1, int(z))
    if block_below:
        name = world_map.get_block_name(block_below[0])
        if "water" in name:
            # Только если под нами тоже вода (мы вплавь)
            return True
    return False

def _find_nearest_land(world_map, x, y, z):
    """Ищет ближайший твердый блок не-воды в радиусе 10 блоков."""
    for r in range(1, 11):
        for dx in range(-r, r+1):
            for dz in range(-r, r+1):
                tx, tz = int(x + dx), int(z + dz)
                # Ищем поверхность
                for ty in range(int(y) + 2, int(y) - 5, -1):
                    block = world_map.get_block(tx, ty, tz)
                    if block and block[0] != 0:
                        name = world_map.get_block_name(block[0])
                        if "water" not in name:
                            return (tx, ty + 1, tz)
    return None

def _find_building_block(inventory):
    """Ищет подходящий блок для строительства в инвентаре."""
    # Приоритет: dirt > cobblestone > planks > logs > и т.д.
    candidates = [
        "dirt", "cobblestone", "oak_planks", "spruce_planks", "birch_planks",
        "jungle_planks", "acacia_planks", "dark_oak_planks",
        "oak_log", "spruce_log", "birch_log", "jungle_log", "acacia_log",
        "stone", "granite", "diorite", "andesite", "netherrack"
    ]
    for item in candidates:
        if item in inventory and inventory[item] > 0:
            return item
    return None


def set_home(pos, has_bed=False, has_door=False):
    """Устанавливает позицию дома (вызывается извне или при обнаружении)."""
    global _shelter_state
    _shelter_state["home_pos"] = (int(pos[0]), int(pos[1]), int(pos[2]))
    _shelter_state["home_discovered"] = True
    _shelter_state["has_bed"] = has_bed
    _shelter_state["has_door"] = has_door


def is_in_shelter():
    """Проверяет, находится ли бот в укрытии."""
    return _shelter_state["phase"] in ("covering", "waiting")


def reset_shelter():
    """Сбрасывает состояние укрытия (например, при смерти)."""
    global _shelter_state
    _shelter_state["phase"] = None
    _shelter_state["shelter_pos"] = None
    # home_pos НЕ сбрасываем — дом помним
