#!/usr/bin/env python3
"""
Pathfinding module - contains pathfinding logic using A* algorithm.
"""
from .pathfinder import (
    block_coord,
    PASSABLE_NAMES, DANGEROUS_NAMES, PASSABLE_IDS, WATER_ID, DANGEROUS_IDS,
    STANDABLE_NAMES, BREAKABLE_NAMES,
    GATE_IDS, DOOR_IDS, TRAPDOOR_IDS,
    is_open_gate, get_block_name, is_passable, is_dangerous,
    is_water, is_solid, is_standable, is_breakable,
    BLOCKED_POSITIONS, add_blocked_position, clear_blocked_positions,
    can_stand_at, get_neighbors, heuristic,
    find_path, build_route, build_blind_route,
    _find_stand_y
)

__all__ = [
    'block_coord',
    'PASSABLE_NAMES', 'DANGEROUS_NAMES', 'PASSABLE_IDS', 'WATER_ID', 'DANGEROUS_IDS',
    'STANDABLE_NAMES', 'BREAKABLE_NAMES',
    'GATE_IDS', 'DOOR_IDS', 'TRAPDOOR_IDS',
    'is_open_gate', 'get_block_name', 'is_passable', 'is_dangerous',
    'is_water', 'is_solid', 'is_standable', 'is_breakable',
    'BLOCKED_POSITIONS', 'add_blocked_position', 'clear_blocked_positions',
    'can_stand_at', 'get_neighbors', 'heuristic',
    'find_path', 'build_route', 'build_blind_route',
    '_find_stand_y'
]
