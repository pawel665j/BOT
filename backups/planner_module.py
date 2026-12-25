#!/usr/bin/env python3
"""
PLANNER MODULE — Мозг стратегического планирования.
Отвечает за переход по Tier-ам и постановку конкретных задач.
"""
from knowledge import knowledge

class Planner:
    def __init__(self):
        self.current_tier = 0
        self.mission = None # Текущая активная задача

    def update(self, state, world_map):
        """Главный цикл планировщика."""
        # 1. Проверка Tier-а (можем ли мы повыситься?)
        self._check_tier_upgrade(state)

        # 2. Если миссия завершена или отсутствует — назначаем новую
        if self.mission is None:
            self.mission = self._get_next_mission(state)

        return self._execute_mission(state, world_map)

    def replan(self):
        """Сброс текущей миссии для принудительного пересмотра стратегии."""
        print(f"[PLANNER] Replan triggered. Resetting mission: {self.mission}")
        self.mission = None

    def _check_tier_upgrade(self, state):
        """Проверяет, достигнута ли цель текущего Tier."""
        goal_item = knowledge.get_tier_goal(self.current_tier)
        if goal_item in state["inventory"]:
            print(f"[PLANNER] Tier {self.current_tier} COMPLETE! Upgrading...")
            self.current_tier += 1
            self.mission = None # Сбрасываем миссию для нового уровня

    def _get_next_mission(self, state):
        """Логика выбора следующей цели для Tier 0."""
        if self.current_tier == 0:
            inventory = state.get("inventory", {})
            
            # Приоритеты Primitive-уровня:
            # 1. Если совсем нет еды -> Искать еду/траву
            if not any(knowledge.is_food(item) for item in inventory):
                return "SEARCH_FOOD"
            
            # 2. Если нет дерева -> Искать дерево (база всего)
            # На Tier 0 нам нужно всего 4 бревна, чтобы сделать верстак и кирку
            logs = sum(inventory.get(item, 0) for item in knowledge.get_logs())
            if logs < 4 and not knowledge.has_any_planks(inventory):
                return "GET_WOOD"
            
            # 3. Если есть дерево, но нет камня -> Искать камень
            if inventory.get("cobblestone", 0) < 3: # Нужно ровно на кирку
                # Проверка: а есть ли чем копать?
                if not knowledge.has_any_tool("mining", inventory):
                    return "GET_WOOD" # Сначала дерево на кирку
                return "GET_STONE"
            
            # 4. Если всё есть -> Поиски сундуков/лута вокруг
            return "EXPLORE_LOOT"
        
        return "IDLE"

    def _execute_mission(self, state, world_map):
        """Превращает миссию в конкретную команду для JS."""
        mission = self.mission
        print(f"[PLANNER] Current Mission: {mission} (Tier {self.current_tier})")

        if mission == "GET_WOOD":
            target = world_map.find_nearest_block_by_category("WOOD", state["pos"])
            if target:
                return {"action": "ROUTE", "steps": [target], "reason": "Collecting Wood"}
            return {"action": "WAIT", "ms": 1000, "reason": "Searching for Trees"}

        if mission == "GET_STONE":
            target = world_map.find_nearest_block_by_category("STONE", state["pos"])
            if target:
                return {"action": "ROUTE", "steps": [target], "reason": "Collecting Stone"}
            return {"action": "WAIT", "ms": 1000, "reason": "Searching for Stone"}

        if mission == "SEARCH_FOOD":
            # Ищем траву (для семян) или животных
            target = world_map.find_nearest_block_by_category("PLANTABLE", state["pos"])
            if target:
                return {"action": "ROUTE", "steps": [target], "reason": "Searching for Seeds"}
            return {"action": "WAIT", "ms": 1000, "reason": "Hungry! Looking for food"}

        if mission == "EXPLORE_LOOT":
            # Поиск сундуков в радиусе обзора
            target = world_map.find_nearest_block_by_category("CHEST", state["pos"])
            if target:
                return {"action": "ROUTE", "steps": [target], "reason": "Looting Chest"}
            return {"action": "WAIT", "ms": 2000, "reason": "Exploring area"}

        return None

# Инициализация планировщика
planner = Planner()
