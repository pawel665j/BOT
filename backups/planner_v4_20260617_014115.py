#!/usr/bin/env python3
"""
PLANNER MODULE — Мозг стратегического планирования (v5).
Простая логика: идём к дереву → копаем → крафтим.
Добавлено: planks, pre-condition validation, tool checking, alternate wood types.
"""
from knowledge import knowledge
from brain.goal_system import GoalSystem
import math

class Planner:
    def __init__(self):
        self.current_tier = 0
        self.mission = None
        self.goal_system = GoalSystem(knowledge)
        self.current_plan = []
        self.plan_index = 0
        self.last_pos = None
        self.stuck_count = 0
        self.failure_count = 0
        self._last_route_target = None  # Защита от duplicate ROUTE

    def update(self, state, world_map):
        """Главный цикл планировщика."""
        # Проверка застревания
        pos = state.get("pos", {})
        if self.last_pos:
            dx = pos.get("x", 0) - self.last_pos.get("x", 0)
            dz = pos.get("z", 0) - self.last_pos.get("z", 0)
            dist = math.sqrt(dx**2 + dz**2)
            if dist < 0.1:
                self.stuck_count += 1
            else:
                self.stuck_count = 0
        self.last_pos = pos.copy()
        
        # Если застряли 5 раз подряд — сбрасываем план
        if self.stuck_count > 5:
            print("[PLANNER] Stuck! Replanning...")
            self.replan()
            self.stuck_count = 0
        
        # Проверка Tier
        self._check_tier_upgrade(state)
        
        # Назначаем миссию если нет
        if self.mission is None:
            self.mission = self._get_next_mission(state)
            if self.mission:
                self.current_plan = self.goal_system.resolve_goal(
                    self.mission, 
                    state.get("inventory", {})
                )
                self.plan_index = 0
                self.failure_count = 0
                print(f"[PLANNER] New mission: {self.mission}")
        
        return self._execute_mission(state, world_map)

    def _check_tier_upgrade(self, state):
        goal_item = knowledge.get_tier_goal(self.current_tier)
        if goal_item and goal_item in state.get("inventory", {}):
            self.current_tier += 1
            self.mission = None
            self.current_plan = []
            self.plan_index = 0
            print(f"[PLANNER] Tier upgraded to {self.current_tier}!")

    def _get_next_mission(self, state):
        inventory = state.get("inventory", {})
        
        # Tier 0: Дерево → Верстак → Кирка → Каменная кирка
        if self.current_tier == 0:
            # Проверяем наличие любого log
            has_log = any(
                item in inventory for item in 
                ["oak_log", "spruce_log", "birch_log", "jungle_log", 
                 "acacia_log", "dark_oak_log", "mangrove_log", "cherry_log"]
            )
            if not has_log:
                return "oak_log"
            
            # Проверяем наличие planks (любых)
            has_planks = any(
                item in inventory for item in
                ["oak_planks", "spruce_planks", "birch_planks", "jungle_planks",
                 "acacia_planks", "dark_oak_planks", "mangrove_planks", "cherry_planks"]
            )
            if not has_planks:
                return "oak_planks"
            
            if "crafting_table" not in inventory:
                return "crafting_table"
            if "wooden_pickaxe" not in inventory:
                return "wooden_pickaxe"
            if "stick" not in inventory:
                return "stick"
            return "stone_pickaxe"
        
        # Tier 1+
        tier_goals = self.goal_system.get_tier_requirements(self.current_tier)
        if tier_goals:
            for goal in tier_goals:
                if goal not in inventory:
                    return goal
        
        return "explore"  # Если нечего делать — исследуем

    def _execute_mission(self, state, world_map):
        if not self.current_plan or self.plan_index >= len(self.current_plan):
            self.mission = None
            return None
        
        step = self.current_plan[self.plan_index]
        
        if isinstance(step, dict) and "error" in step:
            print(f"[PLANNER] Plan error: {step['error']}")
            self.mission = None
            return None
        
        pos = state.get("pos", {})
        inventory = state.get("inventory", {})
        
        if step["action"] == "ACQUIRE":
            target = step["target"]
            
            # Pre-condition: проверяем, есть ли уже в инвентаре
            if target in inventory and inventory[target] > 0:
                self.plan_index += 1
                return None
            
            # Ищем ресурс
            found = world_map.find_nearest(pos, target, max_dist=64)
            
            # Альтернативы для дерева (любой тип log)
            if not found and (target in ["oak_log", "log"] or target.endswith("_log")):
                for wood in ["spruce_log", "birch_log", "jungle_log", "acacia_log", 
                            "dark_oak_log", "mangrove_log", "cherry_log", "pale_oak_log",
                            "crimson_stem", "warped_stem", "oak_log"]:
                    if wood == target:
                        continue
                    found = world_map.find_nearest(pos, wood, max_dist=64)
                    if found:
                        target = wood
                        break
            
            # Альтернативы для planks (если нужно крафтить)
            if not found and target.endswith("_planks"):
                # Проверяем, есть ли соответствующий log
                wood_type = target.replace("_planks", "")
                log_name = wood_type + "_log"
                if log_name in inventory and inventory[log_name] > 0:
                    # У нас есть log — нужно скрафтить planks
                    self.plan_index += 1
                    return {
                        "action": "CRAFT",
                        "item": target,
                        "reason": f"Crafting {target} from {log_name}"
                    }
                # Пробуем любой log для любых planks
                for any_log in ["oak_log", "spruce_log", "birch_log", "jungle_log",
                               "acacia_log", "dark_oak_log", "mangrove_log", "cherry_log"]:
                    if any_log in inventory and inventory[any_log] > 0:
                        self.plan_index += 1
                        return {
                            "action": "CRAFT",
                            "item": target,
                            "reason": f"Crafting {target} from {any_log}"
                        }
            
            if found:
                x, y, z, dist = found
                
                # Для дерева: ищем НИЖНИЙ log в колонке
                if target.endswith("_log") or target.endswith("_stem"):
                    lowest_y = y
                    while lowest_y > -64:
                        below = world_map.get_block(x, lowest_y - 1, z)
                        if below is None:
                            break
                        below_name = None
                        for name, bid in world_map.block_names.items():
                            if bid == below[0]:
                                below_name = name
                                break
                        if below_name and (below_name.endswith("_log") or below_name.endswith("_stem")):
                            lowest_y -= 1
                        elif below_name == 'air':
                            lowest_y -= 1  # Пропускаем air (дерево на лианах)
                        else:
                            break
                    # Поднимаемся вверх пока не найдём log
                    while lowest_y < 320:
                        check = world_map.get_block(x, lowest_y, z)
                        if check is None:
                            break
                        check_name = None
                        for name, bid in world_map.block_names.items():
                            if bid == check[0]:
                                check_name = name
                                break
                        if check_name and (check_name.endswith("_log") or check_name.endswith("_stem")):
                            y = lowest_y
                            break
                        lowest_y += 1
                    # Пересчитываем dist
                    dist = ((x - pos.get("x", 0))**2 + (y - pos.get("y", 0))**2 + (z - pos.get("z", 0))**2)**0.5
                
                # Если рядом (менее 5 блоков) — копаем!
                if dist <= 5.0:
                    # Pre-condition: проверяем, что блок всё ещё существует
                    block = world_map.get_block(x, y, z)
                    if block is None or block[0] == 0:
                        # Блок исчез или стал air — REPLAN
                        self.failure_count += 1
                        if self.failure_count > 3:
                            self.replan()
                            return None
                        return "REPLAN"
                    
                    self.plan_index += 1
                    return {
                        "action": "DIG",
                        "x": x, "y": y, "z": z,
                        "reason": f"Mining {target}"
                    }
                
                # Иначе — идём к ресурсу
                # Проверяем: уже близко к цели? Не спамим ROUTE
                px, py, pz = pos.get("x", 0), pos.get("y", 0), pos.get("z", 0)
                current_dist = ((px-x)**2 + (py-y)**2 + (pz-z)**2)**0.5
                if current_dist < 2.0:
                    # Уже рядом, но dist > 5 от find_nearest? Странно, но идём дальше
                    self.plan_index += 1  # Продвигаем план, чтобы не застрять
                    return {
                        "action": "DIG",
                        "x": x, "y": y, "z": z,
                        "reason": f"Mining {target} (close enough)"
                    }
                
                # Проверяем: не отправляем ли тот же ROUTE повторно
                if state.get("route_in_progress") and self._last_route_target == (x, y, z):
                    # Уже идём туда — ждём
                    return {"action": "WAIT", "ms": 500, "reason": "Already routing to target"}
                
                self._last_route_target = (x, y, z)
                return {
                    "action": "ROUTE",
                    "steps": [{"x": x, "y": y, "z": z}],
                    "reason": f"Going to {target} at {x:.0f},{y:.0f},{z:.0f}"
                }
            else:
                # Нет ресурса в карте — идём исследовать в случайном направлении
                # или ждём обновления карты
                if state.get("route_in_progress"):
                    return {"action": "WAIT", "ms": 500, "reason": "Exploring for resource"}
                
                # Идём на 20 блоков в случайном направлении для поиска ресурса
                import random
                angle = random.uniform(0, 6.28)
                explore_x = pos.get("x", 0) + int(random.uniform(15, 30) * random.choice([-1, 1]))
                explore_z = pos.get("z", 0) + int(random.uniform(15, 30) * random.choice([-1, 1]))
                explore_y = pos.get("y", 0)
                
                self._last_route_target = (explore_x, explore_y, explore_z)
                return {
                    "action": "ROUTE",
                    "steps": [{"x": explore_x, "y": explore_y, "z": explore_z}],
                    "reason": f"Exploring for {target}"
                }
        
        if step["action"] == "CRAFT":
            target = step["target"]
            
            # Pre-condition: проверяем ингредиенты
            recipe = self.goal_system._get_recipe(target)
            if recipe:
                can_craft = True
                for ingredient in recipe:
                    ing_name = ingredient["item"]
                    count = ingredient.get("count", 1)
                    if inventory.get(ing_name, 0) < count:
                        can_craft = False
                        break
                
                if not can_craft:
                    # Не хватает ингредиентов — REPLAN
                    self.failure_count += 1
                    if self.failure_count > 3:
                        self.replan()
                        return None
                    return "REPLAN"
            
            self.plan_index += 1
            return {
                "action": "CRAFT",
                "item": target,
                "reason": f"Crafting {target}"
            }
        
        self.plan_index += 1
        return None

    def replan(self):
        self.mission = None
        self.current_plan = []
        self.plan_index = 0
        self.failure_count = 0

planner = Planner()
