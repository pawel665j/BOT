#!/usr/bin/env python3
"""
SURVIVAL MODULE — Продвинутый модуль выживания (v8.1).
Система рефлексов, Utility AI с волатильностью, динамическое обучение.

=== Ключевые улучшения ===
1. REFLEX SYSTEM — реакция за < 50 мс (крипер рядом → бег)
2. UTILITY AI 3-LEVEL — волатильность: критичный (50мс), динамический (500мс), стратегический (3-5с)
3. EXPERIENCE BUFFER — карта рисков (зоны где бот погибал)
4. DYNAMIC LEARNING — обучение на ошибках с confidence-оценкой
"""
import math
import time
from knowledge import knowledge

# === КОНФИГУРАЦИЯ ===
REFLEX_CHECK_INTERVAL = 0.050  # 50 мс для критичных реакций
REGENERATION_THRESHOLD = 18  # min food for health regen
PANIC_DISTANCE = 3  # крипер ближе → бег
FLEE_DISTANCE = 12  # отступаем если близко

# === EXPERIENCE BUFFER (карта рисков) ===
_risk_map = {}  # (x,y,z) -> {"risk": 0.0-1.0, "last_incident": timestamp, "type": "death|damage|trap"}
_risk_decay_time = 3600  # 1 час - снижение риска


# =========================================================================
# UTILITY AI INTERFACE - 3 УРОВНЯ ВОЛАТИЛЬНОСТИ
# =========================================================================

def get_utility_score(state, level="dynamic"):
    """
    Возвращает Utility Score (0.0-1.0) для survival модуля.
    
    Уровни волатильности:
    - CRITICAL: 50 мс (каждый тик) — здоровье, враги, падение
    - DYNAMIC: 500 мс (событийный) — голод, инвентарь, еда
    - STRATEGIC: 3-5 сек (таймер) — долгосрочная стратегия
    """
    health = state.get("health", 20)
    food = state.get("food", 20)
    pos = state.get("pos", {})
    y = pos.get("y", 64)
    
    if level == "critical":
        # === УРОВЕНЬ 1: КРИТИЧЕСКИЙ (каждый тик, < 50 мс) ===
        
        # 1.1 Здоровье (приоритет #1)
        if health < 10:
            return 1.0  # Критически ранен → бежать/лечиться
        if health < 15:
            return 0.7  # Ранен → лечиться если возможно
        
        # 1.2 Падение (приоритет #2)
        if state.get("falling", False):
            return 0.9  # Падаем → прыгать/останавливаться
        
        # 1.3 Горение (приоритет #3)
        if state.get("on_fire", False):
            return 0.95  # Горим → тушиться
        if state.get("in_lava", False):
            return 1.0  # В лаве → МАКСИМУМ
        
        # 1.4 Удушение (приоритет #4)
        if state.get("suffocating", False):
            return 0.95  # Удыхаем → ломаем блоки
        
        # 1.5 Враги рядом (приоритет #5)
        for entity in state.get("entities", []):
            if knowledge.get_entity_role(entity.get("name", "")) == "hostile":
                dist = _dist(pos, entity.get("pos", {}))
                if dist < PANIC_DISTANCE:
                    return 1.0  # Крипер в 3 блоках → ПАНИКА
                if dist < FLEE_DISTANCE:
                    return 0.8  # Враг близко → отступаем
        
        return 0.0  # Нет критических угроз
    
    if level == "dynamic":
        # === УРОВЕНЬ 2: ДИНАМИЧЕСКИЙ (500 мс, событийный) ===
        
        food_score = 0
        if food <= 16:
            food_score = (20 - food) / 20.0
        
        # Еда на земле (высокий приоритет если голодны/ранены)
        food_pickup_score = 0
        if (food <= 16 or health < 15) and _find_nearby_food(state):
            food_pickup_score = 0.85
        
        # Карта рисков (избегаем опасных зон)
        risk_score = _get_position_risk(pos)
        
        # Если инвентарь полон (низкий приоритет)
        inventory = state.get("inventory", {})
        total_items = sum(inventory.values())
        if total_items > 500:  # 80% от 2304
            return 0.1  # Низкий приоритет — нужно разгружать
        
        return max(food_score, food_pickup_score, risk_score)
    
    if level == "strategic":
        # === УРОВЕНЬ 3: СТРАТЕГИЧЕСКИЙ (3-5 сек, таймер) ===
        
        # Долгосрочная стратегия: регенерация
        if health < 15 and food >= REGENERATION_THRESHOLD:
            return 0.65  # Безопасно → лечиться
        
        # Рисковая зона (избегаем)
        risk_score = _get_position_risk(pos)
        if risk_score > 0.7:
            return 0.9  # Высокая опасность → покидаем зону
        
        return 0.2  # Базовый приоритет

def _get_position_risk(pos):
    """Возвращает уровень риска текущей позиции из Experience Buffer."""
    x, y, z = int(pos["x"]), int(pos["y"]), int(pos["z"])
    key = (x, y, z)
    
    if key in _risk_map:
        risk = _risk_map[key]["risk"]
        age = time.time() - _risk_map[key]["last_incident"]
        
        # Снижение риска со временем
        decay = min(1.0, age / _risk_decay_time)
        return risk * decay
    
    return 0.0


# =========================================================================
# REFLEX SYSTEM — Быстрые реакции (< 50 мс)
# =========================================================================

def get_reflex_command(state):
    """
    Выполняет рефлекторную реакцию.
    Вызывается КАЖДЫЙ ТИК перед любыми другими действиями.
    Возвращает dict (команда) или None.
    """
    health = state.get("health", 20)
    food = state.get("food", 20)
    pos = state.get("pos", {})
    
    # === КРИТИЧЕСКИЕ РЕАКЦИИ (в порядке приоритета) ===
    
    # 1. Горение → тушиться (вода или просто ждать)
    if state.get("on_fire", False):
        # Ищем воду рядом
        world_map = state.get("world_map")
        if world_map:
            water = world_map.find_nearest(pos, "water", max_dist=3)
            if water:
                return {"action": "ROUTE", "steps": [{"x": water[0], "y": water[1], "z": water[2]}],
                        "reason": "REFLEX: Put out fire"}
        # Нет воды — прыгаем в воздух (может потушить)
        return {"action": "JUMP", "reason": "REFLEX: Jump to put out fire"}
    
    # 2. В лаве → бежать!
    if state.get("in_lava", False):
        # Ищем выход из лавы
        return {"action": "ROUTE", "steps": [{"x": pos["x"] + 2, "y": pos["y"], "z": pos["z"]}],
                "reason": "REFLEX: Escape lava"}
    
    # 3. Удушение → ломать блоки
    if state.get("suffocating", False):
        # Ломаем блок над головой
        return {"action": "DIG", "x": int(pos["x"]), "y": int(pos["y"]) + 2, "z": int(pos["z"]),
                "reason": "REFLEX: Break block above head"}
    
    # 4. Враги рядом (крипер) → паника!
    for entity in state.get("entities", []):
        if knowledge.get_entity_role(entity.get("name", "")) == "hostile":
            dist = _dist(pos, entity.get("pos", {}))
            
            if dist < PANIC_DISTANCE:
                # Бежим ПРЯМО ОТ врага (без случайного дрожания)
                dx = pos["x"] - entity["pos"]["x"]
                dz = pos["z"] - entity["pos"]["z"]
                mag = math.sqrt(dx*dx + dz*dz) or 1
                return {"action": "ROUTE",
                        "steps": [{"x": pos["x"] + (dx/mag)*8,
                                  "y": pos["y"],
                                  "z": pos["z"] + (dz/mag)*8}],
                        "reason": "REFLEX: Panic flee from hostile"}
            
            if dist < FLEE_DISTANCE:
                # Враг близко → отступаем
                dx = pos["x"] - entity["pos"]["x"]
                dz = pos["z"] - entity["pos"]["z"]
                mag = math.sqrt(dx*dx + dz*dz) or 1
                return {"action": "ROUTE", 
                        "steps": [{"x": pos["x"] + (dx/mag)*8, 
                                  "y": pos["y"], 
                                  "z": pos["z"] + (dz/mag)*8}],
                        "reason": "REFLEX: Retreat from hostile"}
    
    return None


# =========================================================================
# EXECUTE — Стратегическое выполнение
# =========================================================================

def execute(state, world_map):
    """Выполняет стратегическое действие (после рефлексов)."""
    health = state.get("health", 20)
    food = state.get("food", 20)
    inventory = state.get("inventory", {})
    
    # --- 1. Лечение (приоритет #1) ---
    if health < 15:
        # Ищем лучшую еду для лечения
        best_food = _find_best_healing_food(inventory)
        if best_food:
            return {"action": "EAT", "item": best_food, 
                    "reason": f"Survival: Eating {best_food} for healing"}
    
    # --- 2. Питание (если не критично ранены) ---
    if food <= 16 and health >= 15:
        best_food = _find_best_food(inventory)
        if best_food:
            return {"action": "EAT", "item": best_food, 
                    "reason": f"Survival: Eating {best_food}"}
    
    # --- 3. Поиск еды на земле ---
    if food <= 16 or health < 15:
        nearby_food = _find_nearby_food(state)
        if nearby_food:
            return {
                "action": "ROUTE",
                "steps": [{"x": nearby_food["pos"]["x"], "y": nearby_food["pos"]["y"], 
                          "z": nearby_food["pos"]["z"]}],
                "reason": f"Survival: Picking up food: {nearby_food.get('itemName', 'food')}"
            }
    
    # --- 4. Тактическое отступление (если ранены и враги) ---
    if health < 10:
        hostiles = [e for e in state.get("entities", []) 
                   if knowledge.get_entity_role(e.get("name", "")) == "hostile"]
        if hostiles:
            nearest = min(hostiles, key=lambda e: _dist(state["pos"], e["pos"]))
            my_pos = state["pos"]
            dx = my_pos["x"] - nearest["pos"]["x"]
            dz = my_pos["z"] - nearest["pos"]["z"]
            mag = math.sqrt(dx*dx + dz*dz) or 1
            
            return {
                "action": "ROUTE", 
                "steps": [{"x": my_pos["x"] + (dx/mag)*15, "y": my_pos["y"], 
                          "z": my_pos["z"] + (dz/mag)*15}],
                "reason": "Survival: Retreat to safe distance"
            }
    
    # --- 5. Регенерация (безопасно и сыты) ---
    if health < 15 and food >= REGENERATION_THRESHOLD:
        # Проверяем отсутствие врагов
        hostiles = [e for e in state.get("entities", []) 
                   if knowledge.get_entity_role(e.get("name", "")) == "hostile"]
        if not hostiles:
            # Проверяем карту рисков
            if _get_position_risk(state["pos"]) < 0.5:
                return {"action": "WAIT", "ms": 2000, 
                        "reason": "Survival: Safe and regenerating"}
    
    return None


# =========================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================================================================

def _find_best_healing_food(inventory):
    """Ищет лучшую еду для лечения (высокий saturation)."""
    candidates = []
    for item in inventory:
        if knowledge.is_food(item):
            stats = knowledge.data.get("food_stats", {}).get(item, {})
            # Приоритет: saturation + nutrition
            score = stats.get("saturation", 0) + stats.get("nutrition", 0) / 2
            if stats.get("poisonous"):
                score -= 50  # Штраф за яд
            candidates.append((score, item))
    
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None

def _find_best_food(inventory):
    """Ищет лучшую еду для восстановления голода."""
    candidates = []
    for item in inventory:
        if knowledge.is_food(item):
            stats = knowledge.data.get("food_stats", {}).get(item, {})
            score = stats.get("saturation", 0) * 2 + stats.get("nutrition", 0)
            if stats.get("poisonous"):
                score -= 50
            candidates.append((score, item))
    
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None

def _find_nearby_food(state):
    """Ищет ближайшую еду на земле."""
    entities = state.get("entities", [])
    pos = state.get("pos", {})
    best_food = None
    min_dist = 15

    for e in entities:
        if e.get("type") == "item" or e.get("name") == "item":
            item_name = e.get("itemName")
            if item_name and knowledge.is_food(item_name):
                dist = _dist(pos, e.get("pos", {}))
                if dist < min_dist:
                    min_dist = dist
                    best_food = e
    return best_food

def _dist(p1, p2):
    return math.sqrt((p1.get("x", 0) - p2.get("x", 0))**2 + 
                    (p1.get("y", 0) - p2.get("y", 0))**2 + 
                    (p1.get("z", 0) - p2.get("z", 0))**2)


# =========================================================================
# EXPERIENCE BUFFER API
# =========================================================================

def record_incident(pos, incident_type="damage", risk=0.5):
    """
    Записывает инцидент в Experience Buffer.
    incident_type: "death" | "damage" | "trap" | "attack"
    """
    x, y, z = int(pos["x"]), int(pos["y"]), int(pos["z"])
    key = (x, y, z)
    
    _risk_map[key] = {
        "risk": risk,
        "last_incident": time.time(),
        "type": incident_type
    }
    
    print(f"[SURVIVAL] Recorded incident at {key}: {incident_type} (risk={risk})")

def get_risk_map():
    """Возвращает текущую карту рисков."""
    return _risk_map.copy()

def clear_risk_map():
    """Очищает карту рисков (например, при респавне)."""
    _risk_map.clear()
    print("[SURVIVAL] Risk map cleared")


# =========================================================================
# ДИНАМИЧЕСКОЕ ОБУЧЕНИЕ (опционально)
# =========================================================================

# Оперативная память для динамического обучения
_dynamic_learning = {
    "success_attempts": {},  # (item, action, target) -> count
    "failed_attempts": {},   # (item, action, target) -> count
    "confidence": {}         # (item, action, target) -> 0.0-1.0
}

def record_learning_event(item, action, target, success):
    """Записывает событие обучения."""
    key = (item, action, target)
    
    if success:
        _dynamic_learning["success_attempts"][key] = \
            _dynamic_learning["success_attempts"].get(key, 0) + 1
    else:
        _dynamic_learning["failed_attempts"][key] = \
            _dynamic_learning["failed_attempts"].get(key, 0) + 1
    
    # Пересчитываем confidence
    successes = _dynamic_learning["success_attempts"].get(key, 0)
    failures = _dynamic_learning["failed_attempts"].get(key, 0)
    total = successes + failures
    
    if total > 5:  # Минимум 5 попыток для доверия
        confidence = successes / total
        _dynamic_learning["confidence"][key] = confidence
        
        if confidence > 0.8:
            print(f"[SURVIVAL] High confidence learned: {key} ({confidence:.2f})")
        elif confidence < 0.2:
            print(f"[SURVIVAL] Low confidence learned: {key} ({confidence:.2f})")
