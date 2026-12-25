#!/usr/bin/env python3
"""
CORE — Orchestrator v4 (Utility AI + Reflexes + Watchdog + Hypothesis Integration).
3-уровневая матрица частот, приоритетное прерывание, Failure Counter, BUDGET_LIMIT.
Добавлено: интеграция hypothesis, context save/restore, REPLAN cooldown, blacklist zones.
"""
import sys
import json
import os
import time
import traceback
import math
import atexit
import signal

# Настройка кодировки для Windows/Linux
if hasattr(sys.stdin, 'reconfigure'):
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')

# Импорт памяти
from memory.map_core import WorldMap

# Импорт базы знаний
from knowledge import knowledge

# Импорт модулей
from modules import survival
from modules import resource
from modules import farming
from modules import base
from brain import planner

# === КОНФИГУРАЦИЯ ===
REFLEX_INTERVAL_MS = 50      # Уровень 0: каждые 50 мс
DYNAMIC_INTERVAL_MS = 500    # Уровень 1: каждые 500 мс
STRATEGIC_INTERVAL_MS = 5000 # Уровень 2: каждые 5 сек
BUDGET_LIMIT_MS = 5          # Максимум 5 мс на Utility

# === ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ ===
world_map = WorldMap()
_running = True

# Сохранение карты при выходе
def _save_map_on_exit(signum=None, frame=None):
    global _running
    _running = False
    try:
        world_map.save()
        print("[CORE] Map saved on exit.", file=sys.stderr)
    except Exception as e:
        print(f"[CORE] Error saving map on exit: {e}", file=sys.stderr)
    if signum is not None:
        sys.exit(0)

atexit.register(_save_map_on_exit)

# Обработка сигналов для graceful shutdown
try:
    signal.signal(signal.SIGTERM, _save_map_on_exit)
    signal.signal(signal.SIGINT, _save_map_on_exit)
except Exception:
    pass  # Windows может не поддерживать все сигналы

BOT_TIER = 0
CURRENT_MODULE = "IDLE"
LAST_SAVE_TIME = 0  # Сохраняем сразу при первых чанках
SAVE_INTERVAL = 30  # Сохраняем каждые 30 секунд

# Таймеры для уровней Utility AI
last_reflex_time = 0
last_dynamic_time = 0
last_strategic_time = 0

# Failure Counter: {subtask_key: count}
failure_counters = {}

# REPLAN Cooldown: {subtask_key: timestamp}
replan_cooldown = {}
REPLAN_COOLDOWN_SEC = 5

# Blacklist zones: {(x,y,z): failure_count}
blacklist_zones = {}
BLACKLIST_THRESHOLD = 3
BLACKLIST_DURATION_SEC = 600  # 10 минут

# Dirty Flags для модулей
module_dirty = {
    "survival": True,
    "resource": True,
    "farming": True,
    "base": True,
    "planner": True
}

# Кэш Utility Scores
utility_cache = {}

# Context Save/Restore для прерываний
saved_context = None

BOT_STATE = {
    "pos": {"x": 0, "y": 0, "z": 0},
    "health": 20,
    "food": 20,
    "time": 0,
    "inventory": {},
    "equipped": None,
    "entities": [],
    "stuck": False,
    "route_in_progress": False
}

def update_bot_state(data):
    global BOT_STATE, module_dirty
    old_health = BOT_STATE["health"]
    old_food = BOT_STATE["food"]
    old_inventory = BOT_STATE["inventory"]
    
    BOT_STATE["pos"] = data.get("bot_pos", BOT_STATE["pos"])
    BOT_STATE["health"] = data.get("health", BOT_STATE["health"])
    BOT_STATE["food"] = data.get("food", BOT_STATE["food"])
    BOT_STATE["time"] = data.get("time", BOT_STATE["time"])
    # Mineflayer возвращает time как объект {day, timeOfDay} — извлекаем timeOfDay
    if isinstance(BOT_STATE["time"], dict):
        BOT_STATE["time"] = BOT_STATE["time"].get("timeOfDay", 0)
    BOT_STATE["inventory"] = data.get("inventory", BOT_STATE["inventory"])
    BOT_STATE["equipped"] = data.get("equipped_item", BOT_STATE["equipped"])
    BOT_STATE["entities"] = data.get("entities", [])
    BOT_STATE["stuck"] = data.get("stuck", False)
    BOT_STATE["route_in_progress"] = data.get("route_in_progress", False)
    # Сундук и другие extra-поля из JS
    BOT_STATE["chest_open"] = data.get("chest_open", False)
    BOT_STATE["chest_items"] = data.get("chest_items", {})
    BOT_STATE["chest_not_found"] = data.get("chest_not_found", False)
    BOT_STATE["chest_error"] = data.get("chest_error", None)
    BOT_STATE["chest_withdraw"] = data.get("chest_withdraw", False)
    BOT_STATE["withdrawn_item"] = data.get("withdrawn_item", None)
    BOT_STATE["item_not_found"] = data.get("item_not_found", None)
    
    # Dirty flags: если данные изменились — отмечаем модули
    if BOT_STATE["health"] != old_health or BOT_STATE["food"] != old_food:
        module_dirty["survival"] = True
    if BOT_STATE["inventory"] != old_inventory:
        module_dirty["resource"] = True
        module_dirty["base"] = True
        module_dirty["planner"] = True

def update_world_memory(data):
    global LAST_SAVE_TIME
    chunks = data.get("chunks")
    print(f"[CORE] update_world_memory called, chunks: {len(chunks) if chunks else 0}", file=sys.stderr)
    if chunks:
        start = time.time()
        for chunk in chunks:
            blocks = [(b['x'], b['y'], b['z'], b['id'], 0) for b in chunk['blocks']]
            try:
                result = world_map.update_chunk({
                    "cx": chunk['cx'],
                    "cy": chunk['cy'],
                    "cz": chunk['cz'],
                    "blocks": blocks
                })
            except Exception as e:
                pass
        
        # Сохраняем карту при каждом получении чанков
        try:
            world_map.save()
        except Exception as e:
            pass
    
    # Обновляем Risk Map при получении урона
    if data.get("damage_taken"):
        pos = BOT_STATE["pos"]
        world_map.add_risk(pos["x"], pos["y"], pos["z"], amount=2)

def reflex_check():
    """
    Уровень 0 (Критический, каждый вызов think).
    Проверка угроз. Если найдена — немедленный BREAK.
    """
    # Если уже идём — не спамим новые ROUTE
    if BOT_STATE.get("route_in_progress", False):
        return None
    
    # Быстрая проверка: здоровье
    if BOT_STATE["health"] < 4:
        pos = BOT_STATE["pos"]
        # Если бот высоко — спускаемся вниз (безопаснее)
        if pos["y"] > 70:
            return {
                "action": "ROUTE",
                "steps": [{"x": pos["x"], "y": 64, "z": pos["z"]}],
                "reason": "CRITICAL_HEALTH_DESCEND"
            }
        # Иначе — двигаемся вбок
        return {
            "action": "ROUTE",
            "steps": [{"x": pos["x"] + 5, "y": pos["y"], "z": pos["z"]}],
            "reason": "CRITICAL_HEALTH"
        }
    
    # Быстрая проверка: враги рядом
    for entity in BOT_STATE["entities"]:
        if knowledge.get_entity_role(entity.get("name", "")) == "hostile":
            ex, ey, ez = entity.get("pos", {}).get("x", 0), entity.get("pos", {}).get("y", 0), entity.get("pos", {}).get("z", 0)
            bx, by, bz = BOT_STATE["pos"]["x"], BOT_STATE["pos"]["y"], BOT_STATE["pos"]["z"]
            dist = math.sqrt((ex-bx)**2 + (ey-by)**2 + (ez-bz)**2)
            if dist < 3:
                return {"action": "ATTACK", "entityId": entity.get("id"), "reason": f"ENEMY_NEARBY_{entity['name']}"}
    
    return None

def calculate_utility(module_name, state):
    """
    Вычисляет Utility Score (0.0-1.0) для модуля.
    Делегирует в модуль, если он поддерживает get_utility_score().
    """
    module_map = {
        "survival": survival,
        "resource": resource,
        "farming": farming,
        "base": base,
        "planner": planner
    }
    
    module = module_map.get(module_name)
    if module and hasattr(module, 'get_utility_score'):
        try:
            return module.get_utility_score(state)
        except Exception as e:
            print(f"[CORE] Utility error in {module_name}: {e}", file=sys.stderr)
            return 0.0
    
    # Fallback: базовая логика
    if module_name == "survival":
        health_score = (20 - state["health"]) / 20.0
        food_score = (20 - state["food"]) / 20.0
        enemy_nearby = any(
            knowledge.get_entity_role(e.get("name", "")) == "hostile"
            for e in state.get("entities", [])
        )
        danger_score = 1.0 if enemy_nearby else 0.0
        return max(health_score, food_score, danger_score)
    
    if module_name == "resource":
        inventory = state.get("inventory", {})
        total_items = sum(inventory.values())
        fill_ratio = min(total_items / 500.0, 1.0)
        return fill_ratio
    
    if module_name == "farming":
        inventory = state.get("inventory", {})
        has_seeds = any(knowledge.is_plantable(item) for item in inventory)
        return 0.5 if has_seeds else 0.1
    
    if module_name == "base":
        inventory = state.get("inventory", {})
        total_items = sum(inventory.values())
        fill_ratio = min(total_items / 500.0, 1.0)
        return 0.9 if fill_ratio > 0.8 else fill_ratio * 0.5
    
    if module_name == "planner":
        return 0.6
    
    return 0.0

def think(data):
    """
    ГЛАВНЫЙ ЦИКЛ ПРИНЯТИЯ РЕШЕНИЙ (Utility AI v4).
    """
    global CURRENT_MODULE, last_reflex_time, last_dynamic_time, last_strategic_time
    global utility_cache, module_dirty, failure_counters, saved_context
    
    now = time.time() * 1000  # в миллисекундах
    
    # 1. Обновляем память и состояние
    update_world_memory(data)
    update_bot_state(data)
    
    # Очищаем истёкший blacklist
    knowledge.clear_expired_blacklist()
    
    # Логируем текущее состояние для отладки (каждые 10 секунд)
    now_sec = time.time()
    if not hasattr(think, '_last_debug_log') or now_sec - think._last_debug_log > 10:
        think._last_debug_log = now_sec
        pos = BOT_STATE["pos"]
        total_chunks = len(world_map.chunks) + len(world_map._disk_chunks)
        total_blocks = sum(len(c["blocks"]) for c in world_map.chunks.values())
        print(f"[CORE] POS=({pos['x']:.1f},{pos['y']:.1f},{pos['z']:.1f}) HP={BOT_STATE['health']:.0f} FOOD={BOT_STATE['food']:.0f} "
              f"CHUNKS={total_chunks}({len(world_map.chunks)}ram+{len(world_map._disk_chunks)}disk) BLOCKS={total_blocks} "
              f"INV={len(BOT_STATE['inventory'])} ENTITIES={len(BOT_STATE['entities'])} "
              f"MODULE={CURRENT_MODULE} ROUTE={BOT_STATE.get('route_in_progress', False)}", file=sys.stderr)
    
    # Проверка на начальный скан или map_only (только обновляем карту, не думаем)
    if data.get("initial_scan", False) or data.get("map_only", False):
        return None
    
    # Если карта пустая или бедная — бот ещё не получил чанков, ждём/смотрим вокруг
    total_blocks = sum(len(c["blocks"]) for c in world_map.chunks.values())
    if len(world_map.chunks) == 0 and len(world_map._disk_chunks) == 0:
        print(f"[CORE] Map empty, waiting for chunks. Chunks: {len(world_map.chunks)}, Disk: {len(world_map._disk_chunks)}", file=sys.stderr)
        return {"action": "WAIT", "ms": 1000, "reason": "MAP_EMPTY_WAITING_FOR_CHUNKS"}
    
    if total_blocks < 50:
        print(f"[CORE] Map has only {total_blocks} blocks, requesting more scan data", file=sys.stderr)
    
    # =========================================================================
    # УРОВЕНЬ 0: РЕФЛЕКСЫ (КАЖДЫЙ ВЫЗОВ think()) — ВЫСШИЙ ПРИОРИТЕТ
    # =========================================================================
    reflex = reflex_check()
    if reflex:
        # Сохраняем контекст перед прерыванием
        if saved_context is None:
            saved_context = {
                "module": CURRENT_MODULE,
                "plan_index": planner.planner.plan_index if hasattr(planner.planner, 'plan_index') else 0,
                "timestamp": time.time()
            }
        CURRENT_MODULE = "SURVIVAL_REFLEX"
        print(f"[CORE] REFLEX: {reflex}", file=sys.stderr)
        return reflex
    
    # Восстановление контекста после угрозы
    if saved_context is not None:
        time_since_interrupt = time.time() - saved_context["timestamp"]
        if time_since_interrupt > 3.0:  # 3 секунды после угрозы
            print(f"[CORE] Restoring context: {saved_context['module']}")
            CURRENT_MODULE = saved_context["module"]
            saved_context = None
    
    # =========================================================================
    # УРОВЕНЬ 1: ДИНАМИЧЕСКИЙ (Каждые 500 мс ИЛИ при dirty flag)
    # =========================================================================
    if now - last_dynamic_time >= DYNAMIC_INTERVAL_MS or any(module_dirty.get(m, True) for m in ["survival", "resource", "farming", "base"]):
        last_dynamic_time = now
        # Пересчитываем Utility только для dirty модулей
        for module in ["survival", "resource", "farming", "base"]:
            if module_dirty.get(module, True):
                utility_cache[module] = calculate_utility(module, BOT_STATE)
                module_dirty[module] = False
    
    # =========================================================================
    # УРОВЕНЬ 2: СТРАТЕГИЧЕСКИЙ (Каждые 5 сек ИЛИ при dirty flag)
    # =========================================================================
    if now - last_strategic_time >= STRATEGIC_INTERVAL_MS or module_dirty.get("planner", True):
        last_strategic_time = now
        if module_dirty.get("planner", True):
            utility_cache["planner"] = calculate_utility("planner", BOT_STATE)
            module_dirty["planner"] = False
    
    # =========================================================================
    # ВЫБОР ПОБЕДИТЕЛЯ (Наивысший Utility Score, при равенстве — приоритет по опасности)
    # =========================================================================
    best_module = None
    best_score = -1.0
    
    # Priority order: survival > base (inventory full) > resource > farming > planner
    # base перед resource, чтобы разгрузка имела приоритет над добычей
    priority_order = ["survival", "base", "resource", "farming", "planner"]
    
    for module in priority_order:
        score = utility_cache.get(module, 0.0)
        if score > best_score:
            best_score = score
            best_module = module
    
    if best_module is None or best_score <= 0.0:
        pass  # DEBUG: utility log removed
        return {"action": "WAIT", "ms": 500, "reason": "NO_UTILITY"}
    
    # =========================================================================
    # ВЫПОЛНЕНИЕ МОДУЛЯ (через execute() с pre-condition validation)
    # =========================================================================
    CURRENT_MODULE = best_module.upper()
    
    # Проверка: если бот застрял — сбрасываем маршрут и пробуем другое
    if BOT_STATE.get("stuck", False) and BOT_STATE.get("route_in_progress", False):
        print("[CORE] Bot is stuck! Cancelling route and trying alternative.", file=sys.stderr)
        # Сбрасываем planner
        planner.planner.replan()
        # Пробуем survival (убежать) или просто ждём
        return {"action": "WAIT", "ms": 1000, "reason": "STUCK_RECOVERY"}
    
    module_map = {
        "survival": survival,
        "resource": resource,
        "farming": farming,
        "base": base,
        "planner": planner
    }
    
    # Пробуем модули по приоритету, пока один не вернёт действие
    for module_name in priority_order:
        score = utility_cache.get(module_name, 0.0)
        if score <= 0.0:
            continue  # Пропускаем модули с нулевым utility
        
        module = module_map.get(module_name)
        if not module:
            continue
        # planner использует planner.update, остальные — execute
        if module_name == "planner":
            if not hasattr(module, 'planner') or not hasattr(module.planner, 'update'):
                continue
        elif not hasattr(module, 'execute'):
            continue
        
        try:
            if module_name == "planner":
                action = module.planner.update(BOT_STATE, world_map)
            else:
                action = module.execute(BOT_STATE, world_map)
            
            pass  # DEBUG: module return log removed
            
            if action == "REPLAN":
                # Проверяем cooldown
                now_sec = time.time()
                if module_name in replan_cooldown:
                    if now_sec < replan_cooldown[module_name]:
                        # Cooldown активен — ждём
                        continue
                
                # Обработка через Failure Counter
                escalation = handle_replan("REPLAN", module_name)
                replan_cooldown[module_name] = now_sec + REPLAN_COOLDOWN_SEC
                
                if escalation == "GOAL_ABORT":
                    # Отключаем модуль временно
                    utility_cache[module_name] = 0.0
                    continue  # Пробуем следующий модуль
                return {"action": "WAIT", "ms": 500, "reason": f"REPLAN_{module_name}_{escalation}"}
            
            if action is not None:
                # Успех — сбрасываем failure counter
                handle_replan("SUCCESS", module_name)
                CURRENT_MODULE = module_name.upper()
                
                # Проверка: если бот уже движется (route_in_progress) и action тоже ROUTE — не прерываем
                if action and isinstance(action, dict) and action.get("action") == "ROUTE" and BOT_STATE.get("route_in_progress", False):
                    # Проверяем: не тот же самый маршрут?
                    new_steps = action.get("steps", [])
                    if new_steps:
                        nx, ny, nz = new_steps[0].get("x"), new_steps[0].get("y"), new_steps[0].get("z")
                        px, py, pz = BOT_STATE["pos"]["x"], BOT_STATE["pos"]["y"], BOT_STATE["pos"]["z"]
                        dist_to_target = math.sqrt((nx-px)**2 + (ny-py)**2 + (nz-pz)**2)
                        if dist_to_target < 3.0:
                            # Уже почти пришли — не спамим
                            print(f"[CORE] Already near target {nx:.0f},{ny:.0f},{nz:.0f}, ignoring ROUTE")
                            return {"action": "WAIT", "ms": 500, "reason": "NEAR_TARGET"}
                    print(f"[CORE] Bot already moving, ignoring duplicate ROUTE from {module_name}")
                    return {"action": "WAIT", "ms": 500, "reason": "ROUTE_IN_PROGRESS"}
                
                # Интеграция hypothesis для farming
                if module_name == "farming" and action.get("action") == "PLACE":
                    seeds = farming.find_seeds(BOT_STATE)
                    if seeds:
                        knowledge.record_hypothesis(
                            seeds, "place", "farmland",
                            context={"target_block": "farmland", "bot_pos": BOT_STATE["pos"]}
                        )
                
                return action
            
            # action is None — модуль не может выполнить, пробуем следующий
        except Exception as e:
            print(f"[CORE] Execute error in {module_name}: {e}", file=sys.stderr)
            continue
    
    # Если ни один модуль не вернул действие — fallback на старый API
    # (обратная совместимость)
    for module_name in priority_order:
        if module_name == "survival":
            action = survival.check_emergency(BOT_STATE, world_map)
            if action: return action
            action = survival.solve_hunger(BOT_STATE, world_map)
            if action: return action
        elif module_name == "resource":
            action = resource.find_resource(BOT_STATE, world_map, "wood")
            if action: return action
        elif module_name == "farming":
            action = farming.check_fields(BOT_STATE, world_map)
            if action: return action
        elif module_name == "base":
            action = base.maintain_base(BOT_STATE, world_map)
            if action: return action
        elif module_name == "planner":
            action = planner.planner.update(BOT_STATE, world_map)
            if action: return action
    
    pass  # DEBUG: idle log removed
    return {"action": "WAIT", "ms": 500, "reason": "IDLE"}

def handle_replan(action_result, subtask_key):
    """
    Обработка REPLAN: инкремент Failure Counter, Escalation Matrix.
    """
    global failure_counters, blacklist_zones
    
    if action_result == "REPLAN":
        failure_counters[subtask_key] = failure_counters.get(subtask_key, 0) + 1
        count = failure_counters[subtask_key]
        
        print(f"[CORE] REPLAN for {subtask_key}. Failure count: {count}")
        
        # Обновляем blacklist зоны
        pos = BOT_STATE.get("pos", {})
        zone_key = (round(pos.get("x", 0)), round(pos.get("y", 0)), round(pos.get("z", 0)))
        blacklist_zones[zone_key] = blacklist_zones.get(zone_key, 0) + 1
        
        # Escalation Matrix
        if count <= 2:
            # Local Fix: попробуем ещё раз
            return "LOCAL_FIX"
        elif count <= 5:
            # Subgoal Replan: пересчитаем подцель
            if subtask_key == "planner":
                planner.planner.replan()
            return "SUBGOAL_REPLAN"
        else:
            # Goal Abort: отменяем цель
            failure_counters[subtask_key] = 0
            return "GOAL_ABORT"
    
    # Успех — сбрасываем счётчик
    if subtask_key in failure_counters:
        del failure_counters[subtask_key]
    
    return "OK"

def is_zone_blacklisted(x, y, z):
    """Проверяет, находится ли зона в чёрном списке."""
    zone_key = (round(x), round(y), round(z))
    if zone_key in blacklist_zones:
        if blacklist_zones[zone_key] >= BLACKLIST_THRESHOLD:
            return True
    return False

if __name__ == "__main__":
    print("[CORE] Orchestrator v4 started. Utility AI + Reflexes + Watchdog + Hypothesis.", file=sys.stderr)
    
    while _running:
        try:
            line = sys.stdin.readline()
            if not line:
                time.sleep(0.05)  # 50 мс для рефлексов
                continue
            
            # Автосохранение карты
            now = time.time()
            if now - LAST_SAVE_TIME > SAVE_INTERVAL:
                world_map.save()
                LAST_SAVE_TIME = now
            
            data = json.loads(line.strip())
            
            # Логирование для отладки
            if data.get("initial_scan"):
                chunks = data.get("chunks", [])
                print(f"[CORE] Received initial_scan with {len(chunks)} chunks", file=sys.stderr)
            
            # Главный цикл мышления
            result = think(data)
            
            if result is not None:
                print(json.dumps(result))
                sys.stdout.flush()
            else:
                # Всегда отправляем ответ, чтобы JS знал что Python жив
                print(json.dumps({"action": "WAIT", "ms": 50, "reason": "NO_ACTION"}))
                sys.stdout.flush()
        
        except Exception as e:
            print(f"[CORE] Error: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            time.sleep(0.1)
