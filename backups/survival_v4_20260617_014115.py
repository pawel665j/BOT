#!/usr/bin/env python3
"""
SURVIVAL MODULE — Модуль обеспечения жизнедеятельности (v4).
Реализует инстинкты выживания: самосохранение, питание и защиту от среды.
С поддержкой get_utility_score() и execute() для Utility AI.
Добавлено: USE после EQUIP (последовательность еды), escape route fix, food safety.
"""
import math
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ ВЫЖИВАНИЯ ---
CRITICAL_HEALTH = 6         # Порог паники (3 сердца)
HUNGER_THRESHOLD = 15       # Когда начинаем искать еду
NIGHT_START_TIME = 13000    # Время наступления ночи в Minecraft
NIGHT_END_TIME = 23000      # Время окончания ночи
SHELTER_REQUIRED_DIST = 5   # Дистанция до врага, при которой нужно бежать

# Состояние еды (для последовательности EQUIP → USE)
_eating_state = {
    "phase": None,  # None, "equipping", "using"
    "food_item": None
}

# =========================================================================
# UTILITY AI INTERFACE
# =========================================================================

def get_utility_score(state):
    """
    Возвращает Utility Score (0.0-1.0) для survival модуля.
    Чем опаснее ситуация — тем выше score.
    """
    # Критическое здоровье = максимум
    if state["health"] <= CRITICAL_HEALTH:
        return 1.0
    
    # Голод
    food_score = (20 - state["food"]) / 20.0
    
    # Враги рядом
    enemy_nearby = any(
        knowledge.get_entity_role(e.get("name", "")) == "hostile"
        for e in state.get("entities", [])
    )
    danger_score = 1.0 if enemy_nearby else 0.0
    
    # Ночь — не блокируем бота, просто снижаем приоритет
    time = state.get("time", 0)
    night_score = 0.2 if (NIGHT_START_TIME <= time <= NIGHT_END_TIME) else 0.0
    
    # Если голод но нет еды — НЕ блокируем бота, пусть идёт добывать
    if food_score > 0.25 and not any(knowledge.is_food(item) for item in state.get("inventory", {})):
        # Нет еды в инвентаре — survival не может помочь, снижаем score
        food_score = 0.1
    
    return max(food_score, danger_score, night_score)

def execute(state, world_map):
    """
    Выполняет survival действие с pre-condition validation.
    Возвращает: dict (команда) или "REPLAN" (если pre-condition не выполнены).
    """
    global _eating_state
    
    # Продолжаем последовательность еды, если начали
    if _eating_state["phase"] == "equipping":
        _eating_state["phase"] = "using"
        return {
            "action": "USE",
            "reason": f"Eating {_eating_state['food_item']}"
        }
    elif _eating_state["phase"] == "using":
        _eating_state["phase"] = None
        _eating_state["food_item"] = None
    
    # Pre-condition: если здоровье критическое — паника
    if state["health"] <= CRITICAL_HEALTH:
        action = handle_panic(state, world_map)
        if action:
            return action
        return "REPLAN"
    
    # Pre-condition: если голод — едим
    if state["food"] < HUNGER_THRESHOLD:
        action = solve_hunger(state, world_map)
        if action:
            return action
        return "REPLAN"
    
    # Pre-condition: если враги рядом — бой или бегство
    hostile = find_nearest_threat(state)
    if hostile:
        action = handle_combat(state, hostile, world_map)
        if action:
            return action
        return "REPLAN"
    
    # Pre-condition: ночь — просто ставим факел если есть, но не блокируем
    time = state.get("time", 0)
    if NIGHT_START_TIME <= time <= NIGHT_END_TIME:
        action = handle_nighttime(state, world_map)
        if action and action.get("action") == "PLACE":
            return action
        # Ночь — не блокируем бота, возвращаем None чтобы другие модули работали
    
    return None

# =========================================================================
# CORE API (обратная совместимость)
# =========================================================================

def check_emergency(state, world_map):
    """Главная точка входа для core.py (Слой 0)."""
    if state["health"] <= CRITICAL_HEALTH:
        return handle_panic(state, world_map)
    hostile = find_nearest_threat(state)
    if hostile:
        return handle_combat(state, hostile, world_map)
    # Ночь — не считаем emergency, бот может работать
    return None

def solve_hunger(state, world_map):
    """Логика утоления голода (Слой 1)."""
    global _eating_state
    
    if state["food"] >= HUNGER_THRESHOLD:
        return None
    
    # Ищем еду в инвентаре
    for item in state["inventory"]:
        if knowledge.is_food(item):
            # Начинаем последовательность EQUIP → USE
            _eating_state["phase"] = "equipping"
            _eating_state["food_item"] = item
            return {"action": "EQUIP", "item": item, "reason": "SURVIVAL_EAT"}
    
    # Ищем еду в мире
    food_sources = ["apple", "sweet_berries", "glow_berries"]
    for food in food_sources:
        found = world_map.find_nearest(state["pos"], food, max_dist=32)
        if found:
            x, y, z, dist = found
            return {"action": "ROUTE", "steps": [{"x": x, "y": y, "z": z}], "reason": f"FIND_FOOD_{food}"}
    
    return {"action": "WAIT", "ms": 1000, "reason": "NEED_FOOD_URGENT"}

def handle_panic(state, world_map):
    """Логика паники при очень низком здоровье."""
    global _eating_state
    
    # Если уже идём — не спамим новые ROUTE
    if state.get("route_in_progress", False):
        return {"action": "WAIT", "ms": 500, "reason": "PANIC_ALREADY_MOVING"}
    
    # 1. Пытаемся срочно поесть для регенерации
    for item in state["inventory"]:
        if knowledge.is_food(item):
            _eating_state["phase"] = "equipping"
            _eating_state["food_item"] = item
            return {"action": "EQUIP", "item": item, "reason": "PANIC_HEAL"}
    
    # 2. Если бот высоко — спускаемся вниз (безопаснее)
    pos = state["pos"]
    if pos["y"] > 70:
        return {
            "action": "ROUTE",
            "steps": [{"x": pos["x"], "y": 64, "z": pos["z"]}],
            "reason": "PANIC_DESCEND_TO_SAFE"
        }
    
    # 3. Если еды нет — ищем дерево (может выпасть яблоко)
    log_types = ["oak_log", "spruce_log", "birch_log", "jungle_log", "acacia_log"]
    for log in log_types:
        found = world_map.find_nearest(state["pos"], log, max_dist=64)
        if found:
            x, y, z, dist = found
            return {"action": "ROUTE", "steps": [{"x": x, "y": y, "z": z}], "reason": f"PANIC_FIND_WOOD_FOR_FOOD"}
    
    # 4. Если нет дерева рядом — ищем дальше (128 блоков)
    for log in log_types:
        found = world_map.find_nearest(state["pos"], log, max_dist=128)
        if found:
            x, y, z, dist = found
            return {"action": "ROUTE", "steps": [{"x": x, "y": y, "z": z}], "reason": f"PANIC_FIND_WOOD_FAR"}
    
    # 5. Если совсем ничего нет — стоим на месте и ждём
    return {"action": "WAIT", "ms": 5000, "reason": "PANIC_NO_OPTIONS_WAIT_RESPAWN"}

def handle_combat(state, threat, world_map):
    """Логика принятия решения: сражаться или бежать."""
    weapons = knowledge.get_tool_for("fighting")
    equipped = state.get("equipped")
    inventory = state.get("inventory", {})
    
    # Если оружие уже в руке — атакуем
    if equipped in weapons:
        return {"action": "ATTACK", "entityId": threat["id"], "reason": "COMBAT_ENGAGE"}
    
    # Если оружие есть в инвентаре — экипируем
    for w in weapons:
        if w in inventory and inventory[w] > 0:
            return {"action": "EQUIP", "item": w, "reason": "COMBAT_EQUIP_WEAPON"}
    
    # Если нет оружия — бежим
    escape_pos = calculate_escape_route(state["pos"], threat["pos"])
    return {"action": "ROUTE", "steps": [escape_pos], "reason": "COMBAT_RETREAT_NO_WEAPON"}

def handle_nighttime(state, world_map):
    """Логика защиты во время ночи."""
    # Ищем безопасное место (высокое освещение, закрытое пространство)
    pos = state["pos"]
    
    # Проверяем, есть ли факелы — ставим
    if "torch" in state.get("inventory", {}):
        return {"action": "PLACE", "x": pos["x"], "y": pos["y"], "z": pos["z"], "face": 1, "reason": "NIGHT_TORCH"}
    
    # Если нет факелов — просто ждём
    return {"action": "WAIT", "ms": 2000, "reason": "NIGHT_SHELTER_SEARCH"}

# =========================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================================================================

def find_nearest_threat(state):
    """Поиск ближайшего враждебного моба."""
    nearest_enemy = None
    min_dist = float('inf')
    for entity in state.get("entities", []):
        if knowledge.get_entity_role(entity.get("name", "")) == "hostile":
            dist = calculate_dist(state["pos"], entity.get("pos", {}))
            if dist < min_dist:
                min_dist = dist
                nearest_enemy = entity
    if nearest_enemy and min_dist < 15:
        return nearest_enemy
    return None

def calculate_dist(p1, p2):
    """Евклидово расстояние."""
    return math.sqrt((p1.get('x',0) - p2.get('x',0))**2 + (p1.get('y',0) - p2.get('y',0))**2 + (p1.get('z',0) - p2.get('z',0))**2)

def calculate_escape_route(my_pos, threat_pos):
    """Вычисляет точку бегства в противоположном направлении."""
    dx = my_pos['x'] - threat_pos.get('x', my_pos['x'])
    dz = my_pos['z'] - threat_pos.get('z', my_pos['z'])
    dist = math.sqrt(dx**2 + dz**2)
    if dist == 0: return {"x": my_pos['x']+1, "y": my_pos['y'], "z": my_pos['z']}
    escape_x = my_pos['x'] + (dx / dist) * 5
    escape_z = my_pos['z'] + (dz / dist) * 5
    # Добавляем небольшое случайное отклонение, чтобы не бежать в стену
    import random
    escape_x += random.uniform(-1, 1)
    escape_z += random.uniform(-1, 1)
    return {"x": escape_x, "y": my_pos['y'], "z": escape_z}
