import struct
import os
import json
import hashlib

MAP_FILE = "world.map"
BLOCK_IDS_FILE = "block_ids.json"

class WorldMap:
    def __init__(self):
        self.chunks = {}  # (cx, cy, cz) -> {"hash": bytes(16), "blocks": {(x,y,z): (id, metadata)}}
        self.block_names = {} 
        self.index_by_id = {} # Spatial index: block_id -> set((x,y,z))
        self._load_block_ids()
        self._load_map()

    def _load_block_ids(self):
        if os.path.exists(BLOCK_IDS_FILE):
            with open(BLOCK_IDS_FILE, 'r', encoding='utf-8') as f:
                name_to_id = json.load(f)
            self.block_names = {v: k for k, v in name_to_id.items()}

    def _load_map(self):
        if not os.path.exists(MAP_FILE):
            return
        try:
            with open(MAP_FILE, 'rb') as f:
                header = f.read(6)
                if header != b'MCMAP\x00': return
                version = struct.unpack('B', f.read(1))[0]
                if version != 2: return
                chunk_count = struct.unpack('I', f.read(4))[0]

                for _ in range(chunk_count):
                    cx, cy, cz = struct.unpack('hhh', f.read(6))
                    chunk_hash = f.read(16)
                    block_count = struct.unpack('H', f.read(2))[0]
                    blocks = {}
                    for _ in range(block_count):
                        x, y, z = struct.unpack('hhh', f.read(6))
                        bid = struct.unpack('H', f.read(2))[0]
                        meta = struct.unpack('B', f.read(1))[0]
                        blocks[(x, y, z)] = (bid, meta)
                    self.chunks[(cx, cy, cz)] = {"hash": chunk_hash, "blocks": blocks}
            self._rebuild_index()
        except Exception as e:
            print(f"[MAP] Load error: {e}", file=__import__('sys').stderr)

    def _rebuild_index(self):
        self.index_by_id.clear()
        for chunk in self.chunks.values():
            for (x, y, z), (bid, _meta) in chunk["blocks"].items():
                self.index_by_id.setdefault(bid, set()).add((x, y, z))

    def update_chunk(self, chunk_data):
        """
        Обновляет блоки в чанке. 
        Вместо полного мержинга чанка, мы обновляем конкретные координаты и их индексы.
        """
        cx = chunk_data["cx"]
        cy = chunk_data["cy"]
        cz = chunk_data["cz"]
        new_blocks_list = chunk_data["blocks"]

        # 1. Получаем или создаем чанк в памяти
        if (cx, cy, cz) not in self.chunks:
            self.chunks[(cx, cy, cz)] = {"hash": b'\x00'*16, "blocks": {}}
        
        chunk_entry = self.chunks[(cx, cy, cz)]
        block_dict = chunk_entry["blocks"]
        
        changed = False

        # 2. Точечное обновление блоков
        for x, y, z, bid, meta in new_blocks_list:
            coord = (x, y, z)
            old_val = block_dict.get(coord)
            
            # Если блок изменился или его не было
            if old_val != (bid, meta):
                # УДАЛЯЕМ старый ID из пространственного индекса (чтобы не было призраков)
                if old_val:
                    old_bid = old_val[0]
                    if old_bid in self.index_by_id:
                        self.index_by_id[old_bid].discard(coord)
                        if not self.index_by_id[old_bid]:
                            del self.index_by_id[old_bid]

                # ЗАПИСЫВАЕМ новый блок в словарь чанка
                block_dict[coord] = (bid, meta)

                # ДОБАВЛЯЕМ новый ID в пространственный индекс
                self.index_by_id.setdefault(bid, set()).add(coord)
                changed = True

        # 3. Обновляем хэш чанка только если были изменения
        if changed:
            full_blocks = sorted([(x, y, z, bid, meta) for (x, y, z), (bid, meta) in block_dict.items()])
            chunk_entry["hash"] = self._calc_chunk_hash(full_blocks)
            return True

        return False

    def _calc_chunk_hash(self, blocks):
        data = b''.join(struct.pack('hhhHB', x, y, z, bid, meta) for x, y, z, bid, meta in blocks)
        return hashlib.md5(data).digest()

    def get_block_name(self, block_id):
        """Возвращает имя блока по числовому ID."""
        return self.block_names.get(block_id, '')

    def get_block(self, x, y, z):
        cx, cy, cz = x // 16, y // 16, z // 16
        if (cx, cy, cz) not in self.chunks: return None
        return self.chunks[(cx, cy, cz)]["blocks"].get((x, y, z))

    def set_block(self, x, y, z, block_id, metadata=0):
        """Устанавливает блок в координатах (x,y,z). block_id=0 для air."""
        cx, cy, cz = x // 16, y // 16, z // 16
        if (cx, cy, cz) not in self.chunks:
            self.chunks[(cx, cy, cz)] = {"hash": b'\x00'*16, "blocks": {}}
        
        chunk_entry = self.chunks[(cx, cy, cz)]
        block_dict = chunk_entry["blocks"]
        coord = (x, y, z)
        old_val = block_dict.get(coord)
        
        # Удаляем старый блок из индекса
        if old_val:
            old_bid = old_val[0]
            if old_bid in self.index_by_id:
                self.index_by_id[old_bid].discard(coord)
                if not self.index_by_id[old_bid]:
                    del self.index_by_id[old_bid]
        
        if block_id == 0:
            # Air — удаляем блок из словаря
            if coord in block_dict:
                del block_dict[coord]
        else:
            # Устанавливаем новый блок
            block_dict[coord] = (block_id, metadata)
            self.index_by_id.setdefault(block_id, set()).add(coord)
        
        # Обновляем хэш чанка
        full_blocks = sorted([(x, y, z, bid, meta) for (x, y, z), (bid, meta) in block_dict.items()])
        chunk_entry["hash"] = self._calc_chunk_hash(full_blocks)
        
        # Сохраняем карту
        self.save()
        return True

    def find_blocks_by_id(self, block_id):
        return set(self.index_by_id.get(block_id, set()))

    def find_blocks_by_name(self, name):
        bid = None
        for id_val, id_name in self.block_names.items():
            if id_name == name:
                bid = id_val; break
        return self.find_blocks_by_id(bid) if bid is not None else set()

    def find_nearest(self, pos, block_id_or_name, max_dist=None):
        if isinstance(pos, dict): px, py, pz = pos['x'], pos['y'], pos['z']
        else: px, py, pz = pos

        if isinstance(block_id_or_name, int): coords = self.index_by_id.get(block_id_or_name, set())
        else: coords = self.find_blocks_by_name(block_id_or_name)

        if not coords: return None

        nearest = None
        best_dist = float('inf')
        for x, y, z in coords:
            dist = ((x-px)**2 + (y-py)**2 + (z-pz)**2)**0.5
            if max_dist is not None and dist > max_dist: continue
            if dist < best_dist:
                best_dist = dist
                nearest = (x, y, z)
        return (*nearest, best_dist) if nearest else None

    def find_in_radius(self, pos, block_id_or_name, radius):
        if isinstance(pos, dict): px, py, pz = pos['x'], pos['y'], pos['z']
        else: px, py, pz = pos

        if isinstance(block_id_or_name, int): coords = self.index_by_id.get(block_id_or_name, set())
        else: coords = self.find_blocks_by_name(block_id_or_name)

        result = []
        r2 = radius * radius
        for x, y, z in coords:
            dist2 = (x-px)**2 + (y-py)**2 + (z-pz)**2
            if dist2 <= r2: result.append((x, y, z, dist2**0.5))
        result.sort(key=lambda t: t[3])
        return result

    def save(self):
        with open(MAP_FILE, 'wb') as f:
            f.write(b'MCMAP\x00')
            f.write(struct.pack('B', 2))
            f.write(struct.pack('I', len(self.chunks)))
            for (cx, cy, cz), chunk in self.chunks.items():
                f.write(struct.pack('hhh', cx, cy, cz))
                f.write(chunk["hash"])
                f.write(struct.pack('H', len(chunk["blocks"])))
                for (x, y, z), (bid, meta) in chunk["blocks"].items():
                    f.write(struct.pack('hhhHB', x, y, z, bid, meta))

