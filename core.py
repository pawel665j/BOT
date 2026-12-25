#!/usr/bin/env python3
"""
CORE v3 — Оркестратор на Utility AI с памятью и приоритетами.

Архитектура:
1. При спавне — полное сканирование окружения (32 блока)
2. Определение приоритетов: время → угрозы → ресурсы
3. Utility AI — выбор модуля с максимальным score
4. Память — сохраняем состояние между сессиями
"""
import sys
import json
import os
import time
import traceback
import random
import atexit

if hasattr(sys.stdin, 'reconfigure'):
	sys.stdin.reconfigure(encoding='utf-8')  # type: ignore
	sys.stdout.reconfigure(encoding='utf-8')  # type: ignore

from pathfinding import (
	build_route, build_blind_route, add_blocked_position,
	clear_blocked_positions, block_coord
)
from memory.map_core import WorldMap
from modules.farmer import (
	pick_next_farming_action, decide_start_state,
	get_hoe_to_withdraw, get_hoe_to_deposit
)
from modules import trader

# === Utility AI модули ===
from modules.shelter import (
	get_utility_score as shelter_get_score,
	execute as shelter_execute,
	is_in_shelter,
	reset_shelter
)
from modules.survival import get_reflex_command, execute as survival_execute
from modules.resource import get_utility_score as resource_get_score, execute as resource_execute
from modules.crafting import get_utility_score as crafting_get_score, execute as crafting_execute
from modules.base import get_utility_score as base_get_score, execute as base_execute


world_map = WorldMap()
atexit.register(world_map.save, force=True)

# === РЕЖИМ БОТА ===
BOT_MODE = 'farming'

# === КОНФИГ ===
config_path = os.path.join(os.path.dirname(__file__), 'config.json')
CHESTS = None
FIELD = None
SUPPLY = None
HARVEST = None
SEEDS_KEEP = 10
WHEAT_DEPOSIT = 32

try:
	with open(config_path, 'r', encoding='utf-8') as f:
		raw = json.load(f)
	config = {}
	for k, v in raw.items():
		ck = k.strip()
		if isinstance(v, dict):
			config[ck] = {sk.strip(): sv for sk, sv in v.items()}
		else:
			config[ck] = v
	
	CHESTS = config.get('CHESTS')
	FIELD = config.get('FIELD_BOUNDS')
	LOGIC = config.get('LOGIC', {})
	SEEDS_KEEP = LOGIC.get('SEEDS_KEEP_MINIMUM', 10)
	WHEAT_DEPOSIT = LOGIC.get('WHEAT_DEPOSIT_LIMIT', 32)
	
	if CHESTS and FIELD:
		SUPPLY = CHESTS.get('supply')
		HARVEST = CHESTS.get('harvest')
		if SUPPLY and HARVEST:
			BOT_MODE = 'farming'
	else:
		BOT_MODE = 'survival'
		print("[CORE] No farming config found, switching to SURVIVAL mode", file=sys.stderr)
except Exception as e:
	print(f"[CORE] Config error: {e}", file=sys.stderr)
	BOT_MODE = 'survival'
	print("[CORE] Switching to SURVIVAL mode", file=sys.stderr)

# === TRADING MODE ===
TRADING = None
try:
	TRADING = config.get('TRADING')
except NameError:
	pass
if TRADING:
	BOT_MODE = 'trading'
	print("[CORE] TRADING mode enabled (config.TRADING)", file=sys.stderr)

# === ПАМЯТЬ ===
MEMORY_FILE = os.path.join(os.path.dirname(__file__), 'bot_memory.json')
_memory = {
	"last_action": None,
	"last_target": None,
	"inventory_before_night": {},
	"mission_before_night": None,
	"known_trees": [],
	"known_chests": [],
	"known_stone": [],
	"spawn_point": None,
	"death_count": 0
}

# Счётчик ошибок добычи по координатам
_dig_error_counts = {}  # (x,y,z) -> count
MAX_DIG_ERRORS = 3  # После 3 ошибок — пропускаем блок

def _record_dig_error(x, y, z):
	"""Записывает ошибку добычи для блока."""
	global _dig_error_counts
	key = (x, y, z)
	_dig_error_counts[key] = _dig_error_counts.get(key, 0) + 1
	return _dig_error_counts[key] >= MAX_DIG_ERRORS

def _should_skip_block(x, y, z):
	"""Проверяет, нужно ли пропустить блок из-за повторных ошибок."""
	return _dig_error_counts.get((x, y, z), 0) >= MAX_DIG_ERRORS

def load_memory():
	global _memory
	if os.path.exists(MEMORY_FILE):
		try:
			with open(MEMORY_FILE, 'r') as f:
				_memory = json.load(f)
		except Exception:
			pass

def save_memory():
	try:
		with open(MEMORY_FILE, 'w') as f:
			json.dump(_memory, f, indent=2)
	except Exception:
		pass

def update_memory(key, value):
	_memory[key] = value
	save_memory()

load_memory()

# === СОСТОЯНИЕ ===
STATE = 'START'
CURRENT_TARGET = None
BLOCKED_POSITIONS_SET = set()
LAST_BOT_POS = None
STUCK_COUNT = 0
CONSECUTIVE_STUCK = 0
INVENTORY = {}
EQUIPPED_ITEM = None
WHEAT_COUNT = 0
SEEDS_COUNT = 0
HOE_AVAILABLE = False
CHEST_OPEN = False
CHEST_ITEMS = {}

LAST_COMMAND = None
LAST_COMMAND_TIME = 0
LAST_INTERRUPT = 0
_last_map_save = 0.0
LAST_CHEST_OPEN_TIME = 0
RECENT_ACTIONS = {}

# === ОЖИДАНИЕ ОБРАТНОЙ СВЯЗИ ПО КОМАНДАМ ===
PENDING_COMMAND = None
PENDING_SENT_TIME = 0
PENDING_TIMEOUT = 30

_COMMAND_FEEDBACK_FIELDS = {
	'EAT': (('eat_done', None), ('eat_error', None), ('eat_skipped', None)),
	'JUMP': (('jump_done', None),),
	'CRAFT': (('craft_done', None), ('craft_error', None)),
	'USE': (('use_done', None), ('use_error', None)),
	'EQUIP': (('equip_done', None), ('equip_error', None)),
	'DIG': (('dig_completed', None), ('dig_error', None)),
	'PLACE': (('place_success', None),),
	'CHEST_OPEN': (('chest_open', None), ('chest_error', None), ('chest_not_found', None)),
	'CHEST_WITHDRAW': (('chest_withdraw', None), ('chest_error', None)),
	'CHEST_DEPOSIT': (('chest_deposit', None), ('chest_error', None)),
	'CHEST_CLOSE': (('chest_open', False),),
	'COLLECT': (('collect_done', None), ('collect_error', None)),
}

# === КЭШ БЛОКОВ ===
_block_id_cache = {}

def _resolve_block_id(block_id_raw):
	if isinstance(block_id_raw, int):
		return block_id_raw
	if isinstance(block_id_raw, str):
		if block_id_raw in _block_id_cache:
			return _block_id_cache[block_id_raw]
		if not hasattr(_resolve_block_id, '_id_map'):
			try:
				with open(os.path.join(os.path.dirname(__file__), 'block_ids.json'), 'r') as f:
					_resolve_block_id._id_map = json.load(f)
			except Exception:
				_resolve_block_id._id_map = {}
		id_map = getattr(_resolve_block_id, '_id_map', {})
		bid = id_map.get(block_id_raw, 0)
		if block_id_raw not in id_map and block_id_raw != 'air':
			if not hasattr(_resolve_block_id, '_unknown'):
				_resolve_block_id._unknown = set()
			if block_id_raw not in _resolve_block_id._unknown:
				_resolve_block_id._unknown.add(block_id_raw)
				print(f"[CORE] Unknown block '{block_id_raw}' -> air; add to block_ids.json", file=sys.stderr)
		_block_id_cache[block_id_raw] = bid
		return bid
	return 0

def update_map(data):
	global _last_map_save
	chunks = data.get('chunks')
	changed = False
	if chunks:
		for chunk in chunks:
			blocks = [(b['x'], b['y'], b['z'], _resolve_block_id(b['id']), b.get('metadata', 0)) for b in chunk['blocks']]
			if world_map.update_chunk({"cx": chunk['cx'], "cy": chunk['cy'], "cz": chunk['cz'], "blocks": blocks}):
				changed = True
	chunk = data.get('chunk')
	if chunk:
		blocks = [(b['x'], b['y'], b['z'], _resolve_block_id(b['id']), b.get('metadata', 0)) for b in chunk['blocks']]
		if world_map.update_chunk({"cx": chunk['cx'], "cy": chunk['cy'], "cz": chunk['cz'], "blocks": blocks}):
			changed = True
	# ПУНКТ 4: не молотим диск каждый тик — раз в 5 секунд
	now = time.time()
	if now - _last_map_save >= 5.0:
		world_map.save()
		_last_map_save = now

def update_inventory(data):
	global INVENTORY, EQUIPPED_ITEM, WHEAT_COUNT, SEEDS_COUNT, HOE_AVAILABLE
	INVENTORY = data.get('inventory', {})
	EQUIPPED_ITEM = data.get('equipped_item')
	WHEAT_COUNT = INVENTORY.get('wheat', 0)
	SEEDS_COUNT = INVENTORY.get('wheat_seeds', 0)
	HOE_AVAILABLE = any(h in INVENTORY for h in ['wooden_hoe', 'stone_hoe', 'iron_hoe', 'diamond_hoe'])

def _feedback_received(data):
	"""Проверяет, пришла ли обратная связь по ожидающей команде."""
	global PENDING_COMMAND
	if not PENDING_COMMAND:
		return False
	action = PENDING_COMMAND.get('action')
	fields = _COMMAND_FEEDBACK_FIELDS.get(action, ())
	for key, expected in fields:
		if key in data:
			if expected is None or data[key] == expected:
				return True
	return False

def _process_action_feedback(data):
	"""Обрабатывает поля обратной связи из JS и обновляет состояние."""
	global CHEST_OPEN, CHEST_ITEMS
	if data.get('craft_done'):
		print(f"[CORE] Crafted {data.get('crafted_item')} x{data.get('craft_count', 1)}", file=sys.stderr)
	if data.get('craft_error'):
		print(f"[CORE] Craft error: {data.get('craft_error')}", file=sys.stderr)
	if data.get('eat_done'):
		print(f"[CORE] Ate {data.get('eaten_item')}", file=sys.stderr)
	if data.get('eat_error'):
		print(f"[CORE] Eat error: {data.get('eat_error')}", file=sys.stderr)
	if data.get('eat_skipped'):
		print(f"[CORE] Eat skipped: {data.get('eat_skipped')}", file=sys.stderr)
	if data.get('use_done'):
		print(f"[CORE] Use item done", file=sys.stderr)
	if data.get('use_error'):
		print(f"[CORE] Use error: {data.get('use_error')}", file=sys.stderr)
	if data.get('equip_done'):
		print(f"[CORE] Equip done: {data.get('equipped_item')}", file=sys.stderr)
	if data.get('equip_error'):
		print(f"[CORE] Equip error: {data.get('equip_error')}", file=sys.stderr)
	if data.get('jump_done'):
		print(f"[CORE] Jump done", file=sys.stderr)
	if data.get('chest_withdraw'):
		print(f"[CORE] Withdrew {data.get('withdrawn_item')} x{data.get('withdrawn_amount', 0)}", file=sys.stderr)
	if data.get('chest_deposit'):
		print(f"[CORE] Deposited {data.get('deposited_item')} x{data.get('deposited_amount', 0)}", file=sys.stderr)
	if 'chest_items' in data:
		CHEST_ITEMS = data['chest_items']
	if data.get('chest_error') == 'no_chest_open' or data.get('chest_not_found'):
		CHEST_OPEN = False
	if data.get('place_success') is False:
		# Если не удалось поставить крышу укрытия — пробуем ещё раз
		if LAST_COMMAND and str(LAST_COMMAND.get('reason', '')).startswith('SHELTER_COVER'):
			try:
				from modules import shelter as _shelter_mod
				if _shelter_mod._shelter_state.get('phase') == 'waiting':
					_shelter_mod._shelter_state['phase'] = 'covering'
					print("[CORE] Shelter cover placement failed, will retry", file=sys.stderr)
			except Exception:
				pass

def is_stuck(bot_pos, current_cmd_type, current_reason=None):
	global LAST_BOT_POS, STUCK_COUNT
	if current_reason and current_reason.startswith('SHELTER'):
		LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
		STUCK_COUNT = 0
		return False
	if is_in_shelter():
		LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
		STUCK_COUNT = 0
		return False
	if current_cmd_type in ('WAIT', 'DIG', 'PLACE', 'EQUIP', 'EAT', 'CRAFT', 'USE', 'ATTACK',
		'CHEST_OPEN', 'CHEST_WITHDRAW', 'CHEST_DEPOSIT', 'CHEST_CLOSE',
		'VILLAGER_TRADE', 'SLEEP', 'WAKE', 'COLLECT'):
		LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
		STUCK_COUNT = 0
		return False
	if LAST_BOT_POS is None:
		LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
		return False
	dist = abs(bot_pos['x'] - LAST_BOT_POS[0]) + abs(bot_pos['z'] - LAST_BOT_POS[2])
	if dist < 0.1:
		STUCK_COUNT += 1
	else:
		STUCK_COUNT = 0
	LAST_BOT_POS = (bot_pos['x'], bot_pos['y'], bot_pos['z'])
	return STUCK_COUNT >= 4

def is_close(p1, p2, dist=2.5):
	return abs(p1['x'] - p2['x']) < dist and abs(p1['z'] - p2['z']) < dist and abs(p1['y'] - p2['y']) < dist

def go_to(target, reason):
	tx = target['x'] if isinstance(target, dict) else target[0]
	ty = target['y'] if isinstance(target, dict) else target[1]
	tz = target['z'] if isinstance(target, dict) else target[2]
	far = ((tx - pos['x'])**2 + (tz - pos['z'])**2)**0.5

	# ПУНКТ 9: цель за горизонтом локальной карты — отдаём JS-pathfinder'у.
	# Локальный A* (margin 16, 500мс) её всё равно не найдёт, только жжёт CPU.
	if far > 32:
		return {"action": "TRAVEL", "x": tx, "y": ty, "z": tz,
				"reason": f"TRAVEL_{reason}"}

	route = build_route(world_map, pos, target, max_steps=50, blocked_positions=BLOCKED_POSITIONS_SET)
	if route:
		return {"action": "ROUTE", "steps": route, "reason": reason}
	blind = build_blind_route(world_map, pos, target, blocked=False, max_dist=20,
							  blocked_positions=BLOCKED_POSITIONS_SET)
	if blind:
		return {"action": "ROUTE", "steps": blind, "reason": f"BLIND_{reason}"}

	# ПУНКТ 7: целый соседний standable шаг вместо дробного leap'а, уважая баны
	from pathfinding.pathfinder import _find_stand_y
	dx = target['x'] - pos['x'] if isinstance(target, dict) else target[0] - pos['x']
	dz = target['z'] - pos['z'] if isinstance(target, dict) else target[2] - pos['z']
	dist = (dx**2 + dz**2)**0.5
	if dist > 0.5:
		bx, bz = block_coord(pos['x']), block_coord(pos['z'])
		ndx = 1 if dx > 0.5 else (-1 if dx < -0.5 else 0)
		ndz = 1 if dz > 0.5 else (-1 if dz < -0.5 else 0)
		# основной курс + обходы сбоку + назад
		cands = [(ndx, ndz), (ndx, 0), (0, ndz), (ndz, -ndx), (-ndz, ndx), (-ndx, 0), (0, -ndz)]
		for ox, oz in cands:
			if ox == 0 and oz == 0:
				continue
			cx, cz = bx + ox, bz + oz
			cy = _find_stand_y(world_map, pos['x'], pos['y'], pos['z'], cx, cz,
							   max_descent=3, allow_climb=True)
			if cy is None:
				continue
			if (cx, cy, cz) in BLOCKED_POSITIONS_SET:
				continue
			return {"action": "ROUTE", "steps": [{"x": cx, "y": cy, "z": cz}],
					"reason": f"FALLBACK_{reason}"}
	return {"action": "WAIT", "ms": 1000, "reason": f"NO_PATH_{reason}"}

# === ПРИОРИТЕТЫ ===

def get_priority(state, time_of_day):
	"""Определяет приоритет действий на основе времени и состояния."""
	
	# 1. НОЧЬ — укрытие (высший приоритет)
	if time_of_day >= 13000:
		return "SHELTER", 1.0
	
	# 2. ЗАКАТ — начинаем прятаться
	if time_of_day >= 12000:
		return "SHELTER_PREPARE", 0.9
	
	# 3. ВРАГИ — бегство
	entities = state.get("entities", [])
	for e in entities:
		if e.get("name") in ["creeper", "zombie", "skeleton", "spider", "enderman"]:
			dist = ((e["pos"]["x"] - state["pos"]["x"])**2 + (e["pos"]["z"] - state["pos"]["z"])**2)**0.5
			if dist < 8:
				return "FLEE", 0.95
	
	# 4. КРИТИЧЕСКОЕ ЗДОРОВЬЕ
	if state.get("health", 20) < 5:
		return "HEAL", 0.9
	
	# 5. ГОЛОД
	if state.get("food", 20) < 6:
		return "FIND_FOOD", 0.8
	
	# 6. ДЕНЬ — добыча/крафтинг
	return "SURVIVE", 0.5

# === UTILITY AI ВЫБОР МОДУЛЯ ===

def select_best_module(state, time_of_day):
	"""Выбирает модуль с максимальным utility score на основе приоритетов."""
	
	priority, priority_score = get_priority(state, time_of_day)
	
	# 1. РЕФЛЕКСЫ — всегда первыми (критические угрозы)
	reflex = get_reflex_command(state)
	if reflex:
		return "survival", reflex
	
	# 2. НОЧЬ — укрытие (высший приоритет, блокируем другие модули)
	if priority == "SHELTER":
		shelter_score = shelter_get_score(state)
		if shelter_score > 0.5:
			cmd = shelter_execute(state, world_map)
			if cmd:
				# Если shelter говорит идти куда-то — проверяем, не ведёт ли это в воду
				if cmd.get("action") == "ROUTE":
					# Ночью не ходим — копаем прямо под собой
					pos = state.get("pos", {})
					return "shelter", {"action": "DIG", "x": int(pos.get("x", 0)), "y": int(pos.get("y", 64))-1, "z": int(pos.get("z", 0)), "reason": "SHELTER_DIG_DOWN"}
				return "shelter", cmd
		# Если shelter не может выполниться — просто ждём
		return "shelter", {"action": "WAIT", "ms": 1000, "reason": "SHELTER_WAIT"}
	
	# 3. ЗАКАТ — начинаем прятаться (блокируем другие модули)
	if priority == "SHELTER_PREPARE":
		if not is_in_shelter():
			bot_y = state["pos"].get("y", 64)
			if bot_y > 50:
				cmd = shelter_execute(state, world_map)
				if cmd:
					if cmd.get("action") == "ROUTE":
						# Закат — тоже не ходим далеко, копаем под собой
						pos = state.get("pos", {})
						return "shelter", {"action": "DIG", "x": int(pos.get("x", 0)), "y": int(pos.get("y", 64))-1, "z": int(pos.get("z", 0)), "reason": "SHELTER_DIG_DOWN"}
					return "shelter", cmd
		# Если уже в укрытии или не можем копать — просто ждём
		return "shelter", {"action": "WAIT", "ms": 1000, "reason": "SHELTER_PREPARE_WAIT"}
	
	# 4. УТРО — выход из укрытия
	if time_of_day < 12000 and is_in_shelter():
		cmd = shelter_execute(state, world_map)
		if cmd:
			return "shelter", cmd
	
	# 5. Оцениваем модули Utility AI (только днём)
	scores = {}
	
	# Crafting (если есть материалы)
	scores["crafting"] = crafting_get_score(state)
	
	# Resource (добыча)
	scores["resource"] = resource_get_score(state)
	
	# Base (сундуки, депозит)
	scores["base"] = base_get_score(state)
	
	# Выбираем лучший
	if not scores:
		return None, None
	best_module = max(scores, key=scores.get)
	best_score = scores[best_module]
	
	if best_score < 0.1:
		return None, None
	
	if best_module == "crafting":
		return "crafting", crafting_execute(state, world_map)
	elif best_module == "resource":
		return "resource", resource_execute(state, world_map)
	elif best_module == "base":
		return "base", base_execute(state, world_map)
	
	return None, None

def think(data):
	global STATE, CURRENT_TARGET, CONSECUTIVE_STUCK, BLOCKED_POSITIONS_SET
	global CHEST_OPEN, CHEST_ITEMS, LAST_COMMAND, LAST_COMMAND_TIME, LAST_INTERRUPT
	global RECENT_ACTIONS, LAST_CHEST_OPEN_TIME, pos, PENDING_COMMAND, PENDING_SENT_TIME
	
	# Обработка успешного DIG (всегда, даже если map_only)
	dig_completed = data.get('dig_completed', False)
	dig_pos = data.get('dig_pos')
	if dig_completed and dig_pos:
		tx, ty, tz = int(dig_pos['x']), int(dig_pos['y']), int(dig_pos['z'])
		world_map.set_block(tx, ty, tz, 0)
		print(f"[CORE] DIG completed at {tx},{ty},{tz}, marked as air", file=sys.stderr)
	
	# Обработка ожидающей команды (перед map_only, иначе feedback теряется)
	if PENDING_COMMAND:
		if _feedback_received(data):
			print(f"[CORE] Feedback received for pending {PENDING_COMMAND.get('action')}", file=sys.stderr)
			PENDING_COMMAND = None
		elif time.time() - PENDING_SENT_TIME > PENDING_TIMEOUT:
			print(f"[CORE] Pending {PENDING_COMMAND.get('action')} timed out, clearing", file=sys.stderr)
			PENDING_COMMAND = None
		elif data.get('health', 20) < 5 or data.get('damage_taken') or data.get('in_lava') or data.get('on_fire'):
			print(f"[CORE] Critical state while pending {PENDING_COMMAND.get('action')}, clearing", file=sys.stderr)
			PENDING_COMMAND = None
		elif not data.get('map_only', False):
			return {"action": "WAIT", "ms": 500, "reason": f"PENDING_{PENDING_COMMAND.get('action')}"}
	
	if data.get('map_only', False):
		update_map(data)
		return None
	
	update_map(data)
	update_inventory(data)
	_process_action_feedback(data)
	
	if 'chest_open' in data:
		CHEST_OPEN = data['chest_open']
		if CHEST_OPEN:
			CHEST_ITEMS = data.get('chest_items', {})
		else:
			CHEST_ITEMS = {}
	
	# Сброс укрытия при смерти/респавне
	if data.get('reset_shelter', False):
		reset_shelter()
		print("[CORE] Shelter state reset (death/respawn)", file=sys.stderr)
		if data.get('death_count') is not None:
			_memory["death_count"] = _memory.get("death_count", 0) + 1
			save_memory()
	
	# Обработка ошибки DIG
	dig_error = data.get('dig_error', False)
	dig_target = data.get('dig_target')
	if dig_error and dig_target:
		tx, ty, tz = int(dig_target['x']), int(dig_target['y']), int(dig_target['z'])
		# Проверяем, не слишком ли много ошибок для этого блока
		if _should_skip_block(tx, ty, tz):
			print(f"[CORE] Block {tx},{ty},{tz} has too many dig errors, skipping", file=sys.stderr)
			world_map.set_block(tx, ty, tz, 0)  # Помечаем как air
		else:
			is_blocked = _record_dig_error(tx, ty, tz)
			world_map.set_block(tx, ty, tz, 0)  # Помечаем как air
			print(f"[CORE] DIG error at {tx},{ty},{tz}, marked as air (errors: {_dig_error_counts.get((tx,ty,tz), 0)})", file=sys.stderr)
		if is_in_shelter():
			print("[CORE] DIG failed in shelter, switching to waiting", file=sys.stderr)
			from modules import shelter as _shelter_mod
			_shelter_mod._shelter_state["phase"] = "waiting"
			return {"action": "WAIT", "ms": 2000, "reason": "SHELTER_WAIT_NO_COVER"}
		return {"action": "WAIT", "ms": 500, "reason": "DIG_ERROR_WAIT"}
	
	pos = data.get('bot_pos', {'x': 0, 'y': 0, 'z': 0})
	stuck_flag = data.get('stuck', False)
	route_in_progress = data.get('route_in_progress', False)
	
	time_of_day = data.get('time', 0)
	if isinstance(time_of_day, dict):
		time_of_day = time_of_day.get('timeOfDay', 0)
	if not isinstance(time_of_day, (int, float)):
		time_of_day = 0
	
	last_cmd_type = None
	last_reason = None
	if LAST_COMMAND is not None and isinstance(LAST_COMMAND, dict):
		last_cmd_type = LAST_COMMAND.get('action')
		last_reason = LAST_COMMAND.get('reason')
	
	# Обработка застревания
	if stuck_flag or (is_stuck(pos, last_cmd_type, last_reason) and not route_in_progress):
		CONSECUTIVE_STUCK += 1
		# ПУНКТ 4: баним блок, который НЕ смогли дойти, а не свою позицию
		st = data.get('stuck_target')
		if st:
			bkey = (block_coord(st['x']), block_coord(st['y']), block_coord(st['z']))
		else:
			bkey = (block_coord(pos['x']), block_coord(pos['y']), block_coord(pos['z']))
		BLOCKED_POSITIONS_SET.add(bkey)
		add_blocked_position(bkey[0], bkey[1], bkey[2])

		# Цель побега: в trading — к DAY_POINT, а не назад к SUPPLY
		if BOT_MODE == 'trading':
			escape_target = (TRADING or {}).get('DAY_POINT') or CURRENT_TARGET or SUPPLY or pos
		else:
			escape_target = CURRENT_TARGET or SUPPLY or pos

		blind = build_blind_route(world_map, pos, escape_target, blocked=False,
								  max_dist=20, blocked_positions=BLOCKED_POSITIONS_SET)
		if blind:
			return {"action": "ROUTE", "steps": blind, "reason": "ESCAPE"}
		if CONSECUTIVE_STUCK > 10:
			clear_blocked_positions()
			BLOCKED_POSITIONS_SET.clear()
			CONSECUTIVE_STUCK = 0
		return {"action": "WAIT", "ms": 1000, "reason": "STUCK_WAIT"}
	else:
		CONSECUTIVE_STUCK = 0
	
	# === TRADING MODE ===
	if BOT_MODE == 'trading':
		state = {
			"pos": pos, "inventory": INVENTORY, "time": time_of_day,
			"health": data.get('health', 20), "food": data.get('food', 20),
			"entities": data.get('entities', []), "equipped": EQUIPPED_ITEM,
			"world_map": world_map,
		}
		night = 12000 <= time_of_day <= 23459
		focus = bool((TRADING or {}).get('FOCUS', False))
		if not night and not is_in_shelter():
			reflex = get_reflex_command(state)
			if reflex:
				r = str(reflex.get('reason', '')).lower()
				critical = ('lava' in r or 'fire' in r or 'suffocat' in r or data.get('health', 20) < 6)
				if critical or (not focus and time.time() - LAST_INTERRUPT > 3.0):
					LAST_INTERRUPT = time.time()
					return reflex
			if data.get('health', 20) < 15 or data.get('food', 20) <= 16:
				cmd = survival_execute(state, world_map)
				if cmd and (cmd.get('action') == 'EAT' or not focus) and time.time() - LAST_INTERRUPT > 3.0:
					LAST_INTERRUPT = time.time()
					return cmd

		# ПУНКТ 3: бот ещё идёт по текущему маршруту — не перерешаем и не мешаем.
		# Именно CONTINUE, а не WAIT: WAIT (пункт 2) убил бы живой goto.
		if route_in_progress and not stuck_flag:
			return {"action": "CONTINUE", "reason": "ROUTE_IN_PROGRESS"}

		return trader.tick({
			'data': data, 'pos': pos, 'time': time_of_day,
			'inventory': INVENTORY, 'chest_open': CHEST_OPEN, 'chest_items': CHEST_ITEMS,
			'world_map': world_map, 'config': TRADING,
			'go_to': go_to, 'is_close': is_close,
			'memory': _memory, 'save_memory': save_memory,
		})

	# === FARMING MODE ===
	if BOT_MODE == 'farming':
		if STATE == 'START':
			if not FIELD:
				return {'action': 'WAIT', 'ms': 1000, 'reason': 'NO_FIELD_CONFIG'}
			new_state, target_key = decide_start_state(INVENTORY, SEEDS_KEEP, WHEAT_DEPOSIT)
			STATE = new_state
			if target_key == 'supply':
				CURRENT_TARGET = SUPPLY
			elif target_key == 'harvest':
				CURRENT_TARGET = HARVEST
			elif target_key is None and STATE == 'TO_FIELD':
				if not FIELD:
					return {"action": "WAIT", "ms": 1000, "reason": "NO_FIELD_CONFIG"}
				CURRENT_TARGET = {'x': (FIELD['x_min'] + FIELD['x_max']) // 2,
				                  'y': FIELD['y'],
				                  'z': (FIELD['z_min'] + FIELD['z_max']) // 2}
			if STATE == 'START':
				STATE = 'TO_FIELD'
				CURRENT_TARGET = {'x': (FIELD['x_min'] + FIELD['x_max']) // 2,
				                  'y': FIELD['y'],
				                  'z': (FIELD['z_min'] + FIELD['z_max']) // 2}
				return go_to(CURRENT_TARGET, 'GO_TO_FIELD')
		
		if STATE == 'TO_HARVEST_DEPOSIT_HOE':
			if is_close(pos, HARVEST):
				if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
					LAST_CHEST_OPEN_TIME = time.time()
					return {"action": "CHEST_OPEN", "x": HARVEST['x'], "y": HARVEST['y'], "z": HARVEST['z']}
				hoe_name, hoe_amount = get_hoe_to_deposit(INVENTORY)
				if hoe_name is None:
					if CHEST_OPEN:
						return {"action": "CHEST_CLOSE"}
					STATE = 'START'
					CURRENT_TARGET = None
					return {"action": "WAIT", "ms": 200, "reason": "NO_HOE_TO_DEPOSIT"}
				return {"action": "CHEST_DEPOSIT", "item": hoe_name, "amount": hoe_amount}
			else:
				return go_to(HARVEST, 'DEPOSIT_HOE')
		
		if STATE == 'TO_SUPPLY_HOE':
			if is_close(pos, SUPPLY):
				if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
					LAST_CHEST_OPEN_TIME = time.time()
					return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
				hoe_name = get_hoe_to_withdraw(CHEST_ITEMS)
				if hoe_name:
					return {"action": "CHEST_WITHDRAW", "item": hoe_name, "amount": 1}
				else:
					return {"action": "CHEST_CLOSE"}
			else:
				return go_to(SUPPLY, 'GO_FOR_HOE')
		
		if STATE == 'TO_SUPPLY_SEEDS':
			if is_close(pos, SUPPLY):
				if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
					LAST_CHEST_OPEN_TIME = time.time()
					return {"action": "CHEST_OPEN", "x": SUPPLY['x'], "y": SUPPLY['y'], "z": SUPPLY['z']}
				if SEEDS_COUNT < SEEDS_KEEP:
					amount = min(128 - SEEDS_COUNT, SEEDS_KEEP - SEEDS_COUNT + 16)
					return {"action": "CHEST_WITHDRAW", "item": "wheat_seeds", "amount": amount}
				else:
					return {"action": "CHEST_CLOSE"}
			else:
				return go_to(SUPPLY, 'GO_FOR_SEEDS')
		
		if STATE == 'TO_HARVEST':
			if is_close(pos, HARVEST):
				if not CHEST_OPEN and time.time() - LAST_CHEST_OPEN_TIME > 5:
					LAST_CHEST_OPEN_TIME = time.time()
					return {"action": "CHEST_OPEN", "x": HARVEST['x'], "y": HARVEST['y'], "z": HARVEST['z']}
				if WHEAT_COUNT > 0:
					return {"action": "CHEST_DEPOSIT", "item": "wheat", "amount": WHEAT_COUNT}
				else:
					return {"action": "CHEST_CLOSE"}
			else:
				return go_to(HARVEST, 'DEPOSIT_WHEAT')
		
		if STATE == 'TO_FIELD':
			center = CURRENT_TARGET
			if is_close(pos, center, dist=4):
				STATE = 'FARMING'
				CURRENT_TARGET = None
				RECENT_ACTIONS.clear()
				return {"action": "WAIT", "ms": 200, "reason": "ARRIVED"}
			else:
				return go_to(center, 'GO_TO_FIELD')
		
		if STATE == 'FARMING':
			action = pick_next_farming_action(
				world_map, pos, FIELD, INVENTORY, EQUIPPED_ITEM,
				RECENT_ACTIONS, SEEDS_KEEP, WHEAT_DEPOSIT
			)
			if action is None:
				return {"action": "WAIT", "ms": 1000, "reason": "IDLE"}
			
			act = action['action']
			if act == 'SWITCH_STATE':
				STATE = action['new_state']
				if STATE == 'TO_HARVEST':
					CURRENT_TARGET = HARVEST
				elif STATE == 'TO_SUPPLY_SEEDS':
					CURRENT_TARGET = SUPPLY
				return {"action": "WAIT", "ms": 200, "reason": action['reason']}
			elif act == 'GOTO':
				return go_to(action['target'], action['reason'])
			elif act == 'DIG':
				return {"action": "DIG", "x": action['x'], "y": action['y'], "z": action['z']}
			elif act == 'PLACE':
				return {"action": "PLACE", "x": action['x'], "y": action['y'], "z": action['z'], "face": action.get('face', 1)}
			elif act == 'EQUIP':
				return {"action": "EQUIP", "item": action['item']}
			elif act == 'WAIT':
				return {"action": "WAIT", "ms": action.get('ms', 1000), "reason": action['reason']}
		
		if not CHEST_OPEN and STATE in ('TO_SUPPLY_HOE', 'TO_SUPPLY_SEEDS', 'TO_HARVEST', 'TO_HARVEST_DEPOSIT_HOE'):
			STATE = 'START'
			CURRENT_TARGET = None
			return {"action": "WAIT", "ms": 500, "reason": "CHEST_CLOSED"}
		
		if STATE == 'START' or not CURRENT_TARGET:
			if not FIELD:
				return {'action': 'WAIT', 'ms': 1000, 'reason': 'NO_FIELD_CONFIG'}
			STATE = 'TO_FIELD'
			CURRENT_TARGET = {'x': (FIELD['x_min'] + FIELD['x_max']) // 2,
			                  'y': FIELD['y'],
			                  'z': (FIELD['z_min'] + FIELD['z_max']) // 2}
			return go_to(CURRENT_TARGET, 'GO_TO_FIELD')
		
		if CURRENT_TARGET and STATE not in ('FARMING', 'START'):
			return go_to(CURRENT_TARGET, STATE)
	
	# === SURVIVAL MODE — Utility AI ===
	if BOT_MODE == 'survival':
		state = {
			"pos": pos,
			"inventory": INVENTORY,
			"time": time_of_day,
			"health": data.get('health', 20),
			"food": data.get('food', 20),
			"entities": data.get('entities', []),
			"equipped": EQUIPPED_ITEM,
			"falling": data.get('falling', False),
			"on_fire": data.get('on_fire', False),
			"in_lava": data.get('in_lava', False),
			"suffocating": data.get('suffocating', False),
			"world_map": world_map,
			"route_in_progress": data.get('route_in_progress', False),
			"moving": data.get('moving', False)
		}
		
		module_name, cmd = select_best_module(state, time_of_day)
		
		if cmd:
			print(f"[CORE] Module {module_name}: {cmd.get('reason', 'no reason')}", file=sys.stderr)
			return cmd
		
		# Ничего не нужно — исследуем
		explore_x = pos['x'] + random.randint(-20, 20)
		explore_z = pos['z'] + random.randint(-20, 20)
		return {"action": "ROUTE", "steps": [{"x": explore_x, "y": pos['y'], "z": explore_z}], "reason": "EXPLORING"}
	
	return {"action": "WAIT", "ms": 1000, "reason": "IDLE"}

if __name__ == "__main__":
	print("[CORE] Orchestrator started", file=sys.stderr)
	sys.stderr.flush()
	while True:
		try:
			line = sys.stdin.readline()
			if not line:
				time.sleep(0.1)
				continue
			t0 = time.time()
			data = json.loads(line.strip())
			result = think(data)
			dt = (time.time() - t0) * 1000
			if dt > 150:
				act = result.get('action') if isinstance(result, dict) else result
				print(f"[PERF] think {dt:.0f}ms -> {act}", file=sys.stderr)
			if isinstance(result, str):
				result = {"action": result}
			if result is not None:
				LAST_COMMAND = result
				LAST_COMMAND_TIME = time.time()
				if result.get('action') in _COMMAND_FEEDBACK_FIELDS:
					PENDING_COMMAND = result
					PENDING_SENT_TIME = time.time()
				print(json.dumps(result))
				sys.stdout.flush()
		except Exception as e:
			print(f"[CORE] Error: {e}", file=sys.stderr)
			traceback.print_exc(file=sys.stderr)
			time.sleep(1)
