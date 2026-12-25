import heapq
import json
import os
import sys
import math

def block_coord(v):
    """Преобразует float-координату в целую координату блока.
    Использует math.floor как в Mineflayer (JS), чтобы избежать
    расхождений для отрицательных координат."""
    return math.floor(v)

# Загружаем ID блоков
BLOCK_IDS = {}
if os.path.exists('block_ids.json'):
    with open('block_ids.json', 'r') as f:
        BLOCK_IDS = json.load(f)
    ID_TO_NAME = {v: k for k, v in BLOCK_IDS.items()}
else:
    ID_TO_NAME = {}

# 1. Проходимые блоки (сквозь них можно идти, они не мешают движению)
PASSABLE_NAMES = {
    'air', 'water', 'short_grass', 'fern', 'dead_bush', 'seagrass', 'tall_seagrass',
    'vine', 'glow_lichen', 'snow', 'lily_pad', 'cobweb', 'string', 'void_air', 'cave_air',
    'wheat', 'carrots', 'potatoes', 'beetroots' # Культуры тоже проходимы
}

# 2. Опасные блоки (по ним нельзя ходить и сквозь них нельзя)
DANGEROUS_NAMES = {'lava', 'fire', 'cactus', 'sweet_berry_bush', 'wither_rose'}

# 3. Калитки и двери — проходимы если открыты (metadata & 0x4)
GATE_IDS = {334, 592, 593, 594, 595, 596, 597, 598, 599, 600, 848, 849}
DOOR_IDS = {204, 244, 610, 611, 612, 613, 614, 615, 616, 617, 618, 854, 855, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009}
TRAPDOOR_IDS = {297, 298, 299, 300, 301, 302, 303, 304, 305, 306, 490, 846, 847, 1010, 1011, 1012, 1013, 1014, 1015, 1016, 1017}

def is_open_gate(block_data):
    """Проверяет открыта ли калитка/дверь по metadata. block_data = (id, metadata)"""
    if block_data is None:
        return False
    bid, meta = block_data
    if bid in GATE_IDS or bid in DOOR_IDS or bid in TRAPDOOR_IDS:
        # Бит 0x4 = открыто (для калиток и дверей)
        return (meta & 0x4) != 0
    return False

def get_block_name(bid):
    return ID_TO_NAME.get(bid, f"unknown_{bid}")

def is_passable(bid):
    """Можно ли пройти сквозь этот блок (воздух, трава, вода)"""
    if bid == 0: return True
    name = get_block_name(bid)
    return name in PASSABLE_NAMES

def is_dangerous(bid):
    """Опасен ли блок (лава, огонь)"""
    name = get_block_name(bid)
    return name in DANGEROUS_NAMES

def is_water(bid):
    """Вода или лава — бот не умеет плавать"""
    if bid is None: return False
    name = get_block_name(bid)
    return name in ('water', 'lava', 'bubble_column')

def is_solid(bid_or_data):
    """Является ли блок твердым препятствием (стена, земля, забор). 
    На нем можно стоять, но сквозь него пройти нельзя.
    Принимает int (id) или tuple (id, metadata) для калиток/дверей."""
    if isinstance(bid_or_data, tuple):
        bid, meta = bid_or_data
        # Открытая калитка/дверь — не препятствие
        if is_open_gate(bid_or_data):
            return False
    else:
        bid = bid_or_data
    
    if bid == 0: return False
    if is_passable(bid): return False
    if is_dangerous(bid): return False
    return True

# Глобальный набор заблокированных позиций
BLOCKED_POSITIONS = set()

def add_blocked_position(x, y, z):
    BLOCKED_POSITIONS.add((block_coord(x), block_coord(y), block_coord(z)))

def clear_blocked_positions():
    BLOCKED_POSITIONS.clear()

def can_stand_at(world_map, x, y, z, allow_unknown=True):
    """
    Может ли бот стоять в точке (x,y,z)?
    Условия:
    1. Под ногами (y-1) должен быть ТВЕРДЫЙ блок (земля, камень).
    2. На уровне ног (y) и головы (y+1) должно быть ПРОХОДИМОЕ пространство (воздух, трава).
    3. Никаких опасных блоков в зоне тела.
    
    allow_unknown=True: если чанк неизвестен, считаем что можно стоять
    (для навигации через неисследованную территорию).
    """
    ix, iy, iz = block_coord(x), block_coord(y), block_coord(z)
    
    # Проверка черного списка
    if (ix, iy, iz) in BLOCKED_POSITIONS:
        return False

    # 1. Опора (под ногами)
    below = world_map.get_block(ix, iy - 1, iz)
    if below is None:
        if not allow_unknown:
            return False
        # Неизвестно — предполагаем твёрдую землю
    else:
        if not is_solid(below):
            return False

    # 2. Пространство для тела (ноги)
    feet = world_map.get_block(ix, iy, iz)
    if feet is not None:
        # Farmland — бот стоит на нём, не внутри него
        if feet[0] == 192:
            pass  # можно стоять на farmland
        elif is_solid(feet) or is_dangerous(feet[0]) or is_water(feet[0]):
            return False

    # 3. Пространство для головы
    head = world_map.get_block(ix, iy + 1, iz)
    if head is not None:
        if is_solid(head) or is_dangerous(head[0]) or is_water(head[0]):
            return False
    
    # 4. Бот высотой 1.85 блока — проверяем y+2 (например, листва над головой)
    head2 = world_map.get_block(ix, iy + 2, iz)
    if head2 is not None:
        if is_solid(head2) or is_dangerous(head2[0]) or is_water(head2[0]):
            return False
            
    return True

def get_neighbors(world_map, x, y, z):
    """Куда можно сделать шаг из (x,y,z). Возвращает ВСЕХ валидных соседей."""
    neighbors = []
    directions = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    
    ix, iy, iz = block_coord(x), block_coord(y), block_coord(z)

    for dx, dz in directions:
        nx, nz = ix + dx, iz + dz
        
        # Вариант 1: Идем прямо (та же высота)
        if can_stand_at(world_map, nx, iy, nz):
            neighbors.append((nx, iy, nz))

        # Вариант 2: Прыжок вверх (на блок выше)
        if can_stand_at(world_map, nx, iy + 1, nz):
            # Важно: над головой (Y+2) должно быть пусто, иначе ударимся
            above_head = world_map.get_block(nx, iy + 2, nz)
            if above_head is None or is_passable(above_head[0]):
                neighbors.append((nx, iy + 1, nz))

        # Вариант 3: Спуск вниз (на блок ниже)
        if can_stand_at(world_map, nx, iy - 1, nz):
            neighbors.append((nx, iy - 1, nz))
            
        # Вариант 4: Спуск на 2 блока (только если внизу безопасно и нет лавы)
        if can_stand_at(world_map, nx, iy - 2, nz):
             block_below2 = world_map.get_block(nx, iy - 3, nz)
             if block_below2 is not None and not is_dangerous(block_below2[0]):
                 neighbors.append((nx, iy - 2, nz))

    return neighbors

def heuristic(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])

def find_path(world_map, start, goal, max_iterations=10000):
    """A* поиск пути с bounding box чтобы не уходить в бесконечность."""
    start = tuple(block_coord(c) for c in start)
    goal = tuple(block_coord(c) for c in goal)

    if not can_stand_at(world_map, start[0], start[1], start[2]):
        found_start = False
        for dy in [0, 1, -1]:
            for dx in [-1, 0, 1]:
                for dz in [-1, 0, 1]:
                    if dx == 0 and dy == 0 and dz == 0: continue
                    alt = (start[0]+dx, start[1]+dy, start[2]+dz)
                    if can_stand_at(world_map, alt[0], alt[1], alt[2]):
                        start = alt
                        found_start = True
                        break
                if found_start: break
            if found_start: break
        
        if not found_start:
            return None

    # Bounding box: не уходить дальше 32 блоков от прямой линии между стартом и целью
    # Это предотвращает "блуждание" A* в неизвестной территории
    margin = 32
    min_x = min(start[0], goal[0]) - margin
    max_x = max(start[0], goal[0]) + margin
    min_y = min(start[1], goal[1]) - margin
    max_y = max(start[1], goal[1]) + margin
    min_z = min(start[2], goal[2]) - margin
    max_z = max(start[2], goal[2]) + margin

    open_set = []
    # Tie-breaker: предпочитаем точки ближе к цели при равном f_score
    # Используем (f, -g, tie_break) чтобы heapq работал корректно
    tie_break = 0
    heapq.heappush(open_set, (0, 0, tie_break, start))
    came_from = {}
    g_score = {start: 0.0}
    
    iterations = 0

    while open_set and iterations < max_iterations:
        iterations += 1
        _, _, _, current = heapq.heappop(open_set)

        if current == goal:
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path

        for neighbor in get_neighbors(world_map, *current):
            # Bounding box check
            nx, ny, nz = neighbor
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y or nz < min_z or nz > max_z:
                continue

            cost = 1.0
            if neighbor[1] > current[1]: cost += 2.0 # Прыжок дороже
            elif neighbor[1] < current[1]: cost += 0.5 # Спуск дешевле

            tentative = g_score[current] + cost
            if neighbor not in g_score or tentative < g_score[neighbor]:
                came_from[neighbor] = current
                g_score[neighbor] = tentative
                f_score = tentative + heuristic(neighbor, goal)
                tie_break += 1
                # Добавляем tie-breaker: меньший f первым, при равном f — меньший tie_break
                heapq.heappush(open_set, (f_score, tentative, tie_break, neighbor))

    return None

def build_route(world_map, bot_pos, target_pos, max_steps=20, blocked_positions=None):
    """Построение маршрута"""
    if blocked_positions:
        global BLOCKED_POSITIONS
        BLOCKED_POSITIONS = set(tuple(p) for p in blocked_positions)
        
    if isinstance(bot_pos, dict):
        start = (block_coord(bot_pos['x']), block_coord(bot_pos['y']), block_coord(bot_pos['z']))
    else:
        start = tuple(block_coord(c) for c in bot_pos)

    if isinstance(target_pos, dict):
        tx, ty, tz = block_coord(target_pos['x']), block_coord(target_pos['y']), block_coord(target_pos['z'])
    else:
        tx, ty, tz = block_coord(target_pos[0]), block_coord(target_pos[1]), block_coord(target_pos[2])

    # Ищем цель, где можно стоять
    goal = None
    if can_stand_at(world_map, tx, ty, tz):
        goal = (tx, ty, tz)
    else:
        for r in range(1, 6):
            for dx in range(-r, r+1):
                for dz in range(-r, r+1):
                    for dy in [0, 1, -1]:
                        nx, ny, nz = tx+dx, ty+dy, tz+dz
                        if can_stand_at(world_map, nx, ny, nz):
                            goal = (nx, ny, nz)
                            break
                    if goal: break
                if goal: break
            if goal: break

    if not goal:
        return None

    path = find_path(world_map, start, goal)
    
    if not path:
        return None

    # Убираем стартовую точку
    steps = [{"x": x, "y": y, "z": z} for x, y, z in path[1:max_steps+1]]
    
    if not steps:
        return [] 
        
    return steps

def _find_stand_y(world_map, sx, sy, sz, step_x, step_z, max_descent=3, safe_mode=False, allow_climb=False):
    """Находит Y на котором можно стоять в данной X,Z, или None.
    Предпочитает спуск (до max_descent блоков), потом тот же уровень.
    allow_climb=True: разрешает подъем на 1 блок.
    safe_mode=True: не идём в неизвестную территорию (требуем известный блок под ногами)."""
    sy_int = block_coord(sy)
    # Сначала ищем спуск (безопасный)
    for y_offset in range(0, -max_descent - 1, -1):
        check_y = sy_int + y_offset
        if check_y < 0:
            continue
        below = world_map.get_block(step_x, check_y - 1, step_z)
        if below is not None and is_solid(below):
            if can_stand_at(world_map, step_x, check_y, step_z):
                return check_y
    # Потом ищем подъем на 1 (только если разрешено)
    if allow_climb:
        for y_offset in [1]:
            check_y = sy_int + y_offset
            below = world_map.get_block(step_x, check_y - 1, step_z)
            if below is not None and is_solid(below):
                if can_stand_at(world_map, step_x, check_y, step_z):
                    return check_y
    # Fallback — пробуем sy и sy±1 (для неизвестной территории allow_unknown=True)
    for check_y in [sy_int, sy_int - 1]:
        if can_stand_at(world_map, step_x, check_y, step_z):
            return check_y
    if allow_climb:
        if can_stand_at(world_map, step_x, sy_int + 1, step_z):
            return sy_int + 1
    # Полный fallback — только если safe_mode=False и can_stand_at
    if not safe_mode:
        if can_stand_at(world_map, step_x, sy_int, step_z):
            return sy_int
    return None


def build_blind_route(world_map, bot_pos, target_pos, blocked=False, max_dist=8, blocked_positions=None):
    """Прямой маршрут к цели с обходом препятствий.
    НЕ возвращает текущую позицию бота как шаг.
    Избегает циклов и возвратов на уже посещенные позиции."""
    if not target_pos: return None
    if isinstance(bot_pos, dict):
        sx, sy, sz = bot_pos['x'], bot_pos['y'], bot_pos['z']
    else:
        sx, sy, sz = bot_pos
    if isinstance(target_pos, dict):
        tx, ty, tz = target_pos['x'], target_pos['y'], target_pos['z']
    else:
        tx, ty, tz = target_pos
        
    dx = tx - sx
    dz = tz - sz
    
    if abs(dx) < 1.5 and abs(dz) < 1.5:
        return None
    
    steps = []
    visited = set()  # (x, y, z) — посещенные позиции
    max_steps = min(max_dist, int(abs(dx) + abs(dz)) * 2 + 5)
    
    # Направление движения
    step_dx = 1 if dx > 0 else -1 if dx < 0 else 0
    step_dz = 1 if dz > 0 else -1 if dz < 0 else 0
    
    for i in range(1, max_steps + 1):
        # Пересчитываем направление от текущей позиции
        dx = tx - sx
        dz = tz - sz
        step_dx = 1 if dx > 0 else -1 if dx < 0 else 0
        step_dz = 1 if dz > 0 else -1 if dz < 0 else 0
        
        # Если достигли цели по X/Z
        if abs(dx) < 1.5 and abs(dz) < 1.5:
            break
        
        # Генерируем всех соседей (8 направлений)
        candidates = []
        for ndx in [-1, 0, 1]:
            for ndz in [-1, 0, 1]:
                if ndx == 0 and ndz == 0:
                    continue
                cx = block_coord(sx) + ndx
                cz = block_coord(sz) + ndz
                # Предпочитаем направление к цели
                if ndx == step_dx or ndz == step_dz:
                    candidates.insert(0, (cx, cz))  # в начало
                else:
                    candidates.append((cx, cz))  # в конец
        
        # Сортируем кандидатов: предпочитаем спуск и приближение к цели
        scored_candidates = []
        for cx, cz in candidates:
            # Для очень дальних целей используем safe_mode чтобы не упасть в пропасть
            use_safe = abs(ty - block_coord(sy)) > 20
            # Всегда разрешаем подъем на 1 блок — нужно для преодоления препятствий
            cy = _find_stand_y(world_map, sx, sy, sz, cx, cz, max_descent=3, safe_mode=use_safe, allow_climb=True)
            if cy is not None:
                pos_key = (cx, cy, cz)
                if pos_key in visited:
                    continue
                # Безопасность: не спускаться более чем на 3 блока за шаг
                last_y = steps[-1]['y'] if steps else block_coord(sy)
                if last_y - cy > 3:
                    continue  # слишком опасный спуск
                # Score: расстояние до цели + штраф за высоту (если цель ниже)
                dist_to_target = abs(cx - tx) + abs(cz - tz)
                height_penalty = 0
                if ty < cy:  # цель ниже
                    height_penalty = (cy - ty) * 2  # штраф за высоту
                # Бонус за известный спуск (можем спуститься)
                descent_bonus = 0
                if last_y > cy:
                    descent_bonus = (last_y - cy) * 2  # бонус за спуск
                # Штраф за отклонение от направления к цели
                direction_penalty = 0
                if ndx != 0 and ndx != step_dx:
                    direction_penalty += 3
                if ndz != 0 and ndz != step_dz:
                    direction_penalty += 3
                score = dist_to_target * 5 + height_penalty - descent_bonus + direction_penalty
                scored_candidates.append((score, cx, cy, cz))
        
        # Сортируем по score (меньше = лучше)
        scored_candidates.sort(key=lambda x: x[0])
        
        found = False
        for score, cx, cy, cz in scored_candidates:
            steps.append({"x": cx, "y": cy, "z": cz})
            visited.add((cx, cy, cz))
            # Обновляем текущую позицию для следующего шага
            sx, sy, sz = cx, cy, cz
            found = True
            break
        
        if not found:
            break
            
    return steps if steps else None

# Экспорт констант
PASSABLE_IDS = [bid for name, bid in BLOCK_IDS.items() if name in PASSABLE_NAMES]
WATER_ID = BLOCK_IDS.get('water', 9)
DANGEROUS_IDS = [bid for name, bid in BLOCK_IDS.items() if name in DANGEROUS_NAMES]