#!/usr/bin/env python3
"""
SURVIVAL MODULE — Модуль обеспечения жизнедеятельности.
Реализует инстинкты выживания: самосохранение, питание и защиту от среды.
"""
import math
from knowledge import knowledge

# --- КОНФИГУРАЦИЯ ВЫЖИВАНИЯ ---
CRITICAL_HEALTH = 6         # Порог паники (3 сердца)
HUNGER_THRESHOLD = 15       # Когда начинаем искать еду
NIGHT_START_TIME = 13000    # Время наступления ночи в Minecraft
SHELTER_REQUIRED_DIST = 5   # Дистанция до врага, при которой нужно бежать

def check_emergency(state, world_map):
    """
    Главная точка входа для core.py (Слой 0).
    Возвращает команду, если ситуация критическая, иначе None.
    """
    # 1. ПРИОРИТЕТ №1: КРИТИЧЕСКОЕ ЗДОРОВЬЕ
    if state["health"] <= CRITICAL_HEALTH:
        return handle_panic(state, world_map)

    # 2. ПРИОРИТЕТ №2: БЛИЗОСТЬ ВРАГА (Бой или Бегство)
    hostile_nearby = find_nearest_threat(state)
    if hostile_nearby:
        return handle_combat(state, hostile_nearby, world_map)

    # 3. ПРИОРИТЕТ №3: НОЧЬ (Поиск укрытия)
    if state["time"] >= NIGHT_START_TIME or state["time"] <= 23000:
        return handle_nighttime(state, world_map)

    return None

def solve_hunger(state, world_map):
    """Логика утоления голода (Слой 1)."""
    if state["food"] >= HUNGER_THRESHOLD:
        return None

    # Ищем в инвентаре любой предмет из категории FOOD
    for item in state["inventory"]:
        if knowledge.is_food(item):
            print(f"[SURVIVAL] Hunger low. Eating {item}...")
            # Чтобы поесть, нужно экипировать предмет и использовать его
            # Возвращаем цепочку: сначала EQUIP, потом USE (core.py обработает это последовательно)
            return {"action": "EQUIP", "item": item, "reason": "SURVIVAL_EAT"}

    print("[SURVIVAL] Starving! No food in inventory.")
    # Если еды нет, возвращаем сигнал планировщику: "НУЖНА ЕДА"
    return {"action": "WAIT", "ms": 1000, "reason": "NEED_FOOD_URGENT"}

def handle_panic(state, world_map):
    """Логика паники при очень низком здоровье."""
    print("[SURVIVAL] PANIC MODE! Health critical!")
    
    # Попытка срочно поесть для регенерации
    for item in state["inventory"]:
        if knowledge.is_food(item):
            return {"action": "EQUIP", "item": item, "reason": "PANIC_HEAL"}

    # Если еды нет — бежим в противоположную сторону от ближайшего врага
    threat = find_nearest_threat(state)
    if threat:
        escape_pos = calculate_escape_route(state["pos"], threat["pos"])
        return {"action": "ROUTE", "steps": [escape_pos], "reason": "PANIC_ESCAPE"}
    
    return {"action": "WAIT", "ms": 500, "reason": "PANIC_IDLE"}

def handle_combat(state, threat, world_map):
    """Логика принятия решения: сражаться или бежать."""
    # Проверяем наличие оружия в инвентаре/руке
    weapons = knowledge.get_tool_for("fighting")
    has_weapon = any(w in state["inventory"] for w in weapons) or \
                 (state["equipped"] in weapons)

    if has_weapon:
        # Если есть оружие — атакуем
        print(f"[SURVIVAL] Threat detected ({threat['name']}). Engaging!")
        return {"action": "ATTACK", "entityId": threat["id"], "reason": "COMBAT_ENGAGE"}
    else:
        # Если оружия нет — бежим
        print(f"[SURVIVAL] Threat detected ({threat['name']}), but no weapon! Retreating!")
        escape_pos = calculate_escape_route(state["pos"], threat["pos"])
        return {"action": "ROUTE", "steps": [escape_pos], "reason": "COMBAT_RETREAT"}

def handle_nighttime(state, world_map):
    """Логика защиты во время ночи."""
    # В идеале тут должен быть вызов base_module для похода домой.
    # Для базового выживания: если нет кровати, приказываем 'закопаться' или стоять в укрытии.
    print("[SURVIVAL] Night has fallen. Seeking shelter...")
    
    # Если бот не в доме и не в безопасности — команда на поиск убежища
    # (Это заготовка для интеграции с base_module)
    return {"action": "WAIT", "ms": 2000, "reason": "NIGHT_SHELTER_SEARCH"}

# =========================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ (МАТЕМАТИКА И ПОИСК)
# =========================================================================

def find_nearest_threat(state):
    """Поиск ближайшего враждебного моба из списка сущностей."""
    nearest_enemy = None
    min_dist = float('inf')

    for entity in state["entities"]:
        if knowledge.get_entity_role(entity["name"]) == "hostile":
            dist = calculate_dist(state["pos"], entity["pos"])
            if dist < min_dist:
                min_dist = dist
                nearest_enemy = entity

    # Возвращаем врага, только если он в опасной близости
    if nearest_enemy and min_dist < 15:
        return nearest_enemy
    return None

def calculate_dist(p1, p2):
    """Простое Евклидово расстояние между двумя точками."""
    return math.sqrt((p1['x'] - p2['x'])**2 + (p1['y'] - p2['y'])**2 + (p1['z'] - p2['z'])**2)

def calculate_escape_route(my_pos, threat_pos):
    """Вычисляет точку бегства в противоположном направлении от угрозы."""
    # Вектор от врага к нам
    dx = my_pos['x'] - threat_pos['x']
    dz = my_pos['z'] - threat_pos['z']
    
    # Нормализуем и продлеваем вектор, чтобы получить точку в 5 блоках от нас
    dist = math.sqrt(dx**2 + dz**2)
    if dist == 0: return {"x": my_pos['x']+1, "y": my_pos['y'], "z": my_pos['z']}
    
    escape_x = my_pos['x'] + (dx / dist) * 5
    escape_z = my_pos['z'] + (dz / dist) * 5
    
    return {"x": escape_x, "y": my_pos['y'], "z": escape_z}
