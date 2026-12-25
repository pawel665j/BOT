const mineflayer = require('mineflayer');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');
const { Vec3 } = require('vec3');

// ========== НАСТРОЙКИ (ЗАДАЙ ПРАВИЛЬНЫЕ КООРДИНАТЫ) ==========
const BOT_CONFIG = { host: 'localhost', port: 12525, username: 'MinerBot', auth: 'offline', version: '1.21.4' };

// ВАЖНО: Укажи здесь реальные координаты!
const CHEST_POS = new Vec3(-8, 67, 10);      // Где стоит сундук (БАЗА)
const MINE_START_POS = new Vec3(-28, 68, 35); // Где начинать копать (ГОРА)

const DEPTH_LIMIT = 5; // 5 раз вниз перед поворотом
const STEP_FORWARD = 3; // На сколько блоков идти вперед после копки 3x3

const bot = mineflayer.createBot(BOT_CONFIG);
bot.loadPlugin(pathfinder);

function log(msg) { console.log(`[⛏️ БУЛЬДОЗЕР] ${msg}`); }

// ========== 1. АБСОЛЮТНАЯ ЗАЩИТА СУНДУКА И ИНСТРУМЕНТОВ ==========
async function equipBestTool(blockName) {
    // Красный песок и обычный песок ТОЛЬКО с лопатой
    const shovelBlocks = ['sand', 'red_sand', 'dirt', 'grass_block', 'gravel', 'clay', 'soul_sand', 'mud', 'mycelium', 'podzol'];
    const isShovel = shovelBlocks.includes(blockName);
    const keyword = isShovel ? 'shovel' : 'pickaxe';

    // 1. Ищем идеальный инструмент
    let tool = bot.inventory.items().find(i => i.name.includes(keyword));
    
    // 2. Если нет, ищем ХОТЯ БЫ КАКОЙ-ТО инструмент
    if (!tool) {
        tool = bot.inventory.items().find(i => i.name.includes('shovel') || i.name.includes('pickaxe'));
    }

    if (tool) {
        await bot.equip(tool, 'hand');
    } else {
        log(`⚠️ Нет инструментов! Копаю ${blockName} рукой.`);
    }
}

async function digBlockSafely(pos) {
    const block = bot.blockAt(pos);
    if (!block || block.name === 'air') return true;

    // 🔥 ЖЕСТКАЯ ЗАЩИТА: НИКОГДА не копаем сундуки и опасные блоки
    if (block.name.includes('chest') || block.position.equals(CHEST_POS)) {
        log(`🛑 ЗАПРЕТ: Попытка выкопать сундук отменена!`);
        return false;
    }
    if (['bedrock', 'lava', 'flowing_lava', 'water', 'flowing_water'].includes(block.name)) {
        return false;
    }

    await equipBestTool(block.name);

    try {
        await bot.lookAt(pos.offset(0.5, 0.5, 0.5));
        await bot.dig(block);
        return true;
    } catch (err) {
        // Если сервер лагает, даем второй шанс
        await new Promise(r => setTimeout(r, 300));
        try {
            await bot.dig(block);
            return true;
        } catch (e) {
            return false;
        }
    }
}

// ========== 2. НАВИГАЦИЯ (ТОЛЬКО ДЛЯ ПЕРЕХОДОВ, НЕ ДЛЯ КОПКИ) ==========
async function goTo(pos, range = 2) {
    try {
        const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error('TIMEOUT')), 15000));
        await Promise.race([
            bot.pathfinder.goto(new goals.GoalNear(pos.x, pos.y, pos.z, range)),
            timeout
        ]);
        return true;
    } catch (err) {
        log(`⚠️ Не удалось дойти до ${pos.x},${pos.y},${pos.z}. Пробую продолжить...`);
        return false;
    }
}

// ========== 3. КОПКА 3x3 НА МЕСТЕ (БЕЗ PATHFINDER) ==========
async function dig3x3(centerX, centerY, centerZ) {
    log(`Копаю 3x3 на X:${centerX} Y:${centerY} Z:${centerZ}`);
    let count = 0;
    for (let dx = -1; dx <= 1; dx++) {
        for (let dz = -1; dz <= 1; dz++) {
            const pos = new Vec3(centerX + dx, centerY, centerZ + dz);
            if (await digBlockSafely(pos)) count++;
            await new Promise(r => setTimeout(r, 100)); // Пауза от спама
            
            if (bot.inventory.emptySlotCount() <= 1) {
                log('📦 Инвентарь полон! Иду сдавать.');
                return false;
            }
        }
    }
    log(`✅ Выкопано ${count} блоков.`);
    return true;
}

// ========== 4. ДВИЖЕНИЕ ВПЕРЕД И ВНИЗ ==========
async function moveForward(blocks, dirIndex) {
    const directions = [
        { name: 'ЮГ (+Z)', dx: 0, dz: 1, yaw: 0 },
        { name: 'ЗАПАД (-X)', dx: -1, dz: 0, yaw: Math.PI / 2 },
        { name: 'СЕВЕР (-Z)', dx: 0, dz: -1, yaw: Math.PI },
        { name: 'ВОСТОК (+X)', dx: 1, dz: 0, yaw: -Math.PI / 2 }
    ];
    const dir = directions[dirIndex];
    log(`Иду вперед на ${blocks} блоков (${dir.name})...`);
    
    bot.pathfinder.stop();
    await bot.look(dir.yaw, 0);
    
    const startPos = bot.entity.position.floored();
    const targetX = startPos.x + (dir.dx * blocks);
    const targetZ = startPos.z + (dir.dz * blocks);
    
    await bot.setControlState('forward', true);
    
    while (true) {
        const current = bot.entity.position.floored();
        if (current.x === targetX && current.z === targetZ) break;
        
        // Если уперлись в стену - ломаем её
        const blockAhead = bot.blockAt(current.offset(dir.dx, 0, dir.dz));
        if (blockAhead && blockAhead.name !== 'air') {
            await bot.setControlState('forward', false);
            await digBlockSafely(blockAhead.position);
            await bot.setControlState('forward', true);
        }
        await new Promise(r => setTimeout(r, 100));
    }
    await bot.setControlState('forward', false);
    return { x: targetX, z: targetZ };
}

async function moveDown() {
    log('Спускаюсь на 1 блок вниз...');
    bot.pathfinder.stop();
    
    const belowPos = bot.entity.position.offset(0, -1, 0).floored();
    await digBlockSafely(belowPos);
    
    await bot.setControlState('jump', true);
    await new Promise(r => setTimeout(r, 200));
    await bot.setControlState('jump', false);
    
    let fallTime = 0;
    const startY = bot.entity.position.y;
    while (bot.entity.position.y >= startY - 0.5 && fallTime < 20) {
        await new Promise(r => setTimeout(r, 50));
        fallTime++;
    }
    log(`✅ Спустился на Y=${bot.entity.position.floored().y}`);
}

// ========== 5. СУНДУК (СДАЧА ЛУТА) ==========
async function dumpLootAndReturn(currentX, currentY, currentZ) {
    log('🔙 Иду к сундуку сдавать лут...');
    
    // 1. Идем к сундуку
    await goTo(CHEST_POS, 2);
    
    // 2. Сдаем всё, кроме кирок, лопат и еды
    const chestBlock = bot.blockAt(CHEST_POS);
    if (chestBlock && chestBlock.name.includes('chest')) {
        try {
            const chest = await bot.openContainer(chestBlock);
            for (const item of bot.inventory.items()) {
                if (!item.name.includes('pickaxe') && !item.name.includes('shovel') && !item.foodRecovery) {
                    await chest.deposit(item.type, null, item.count);
                }
            }
            await chest.close();
            log('📤 Лут сдан.');
        } catch (e) {
            log('❌ Ошибка открытия сундука.');
        }
    } else {
        log('❌ Сундук не найден по координатам! Проверь CHEST_POS.');
    }

    // 3. Возвращаемся ровно туда, где копали
    log(`Возвращаюсь в шахту на X:${currentX} Y:${currentY} Z:${currentZ}`);
    await goTo(new Vec3(currentX, currentY, currentZ), 1);
}

// ========== 6. ГЛАВНЫЙ ЦИКЛ ==========
async function startMining() {
    log('🚀 ЗАПУСК. Сначала иду в точку копки (ГОРУ)...');
    
    // 🔥 КРИТИЧЕСКИ ВАЖНО: Сначала идем в гору, а не копаем на базе!
    await goTo(MINE_START_POS, 1);
    log('✅ Прибыл в точку копки. Начинаю работу.');

    let dirIndex = 0; // 0: Юг, 1: Запад, 2: Север, 3: Восток

    while (true) {
        try {
            let currentX = Math.floor(bot.entity.position.x);
            let currentY = Math.floor(bot.entity.position.y);
            let currentZ = Math.floor(bot.entity.position.z);

            log(`🧭 Направление: ${['ЮГ', 'ЗАПАД', 'СЕВЕР', 'ВОСТОК'][dirIndex]} | Позиция: ${currentX}, ${currentY}, ${currentZ}`);

            // 5 раз: выкопать 3x3 -> пойти вперед -> пойти вниз
            for (let step = 0; step < DEPTH_LIMIT; step++) {
                // 1. Копаем 3x3
                const keepGoing = await dig3x3(currentX, currentY, currentZ);
                if (!keepGoing) {
                    await dumpLootAndReturn(currentX, currentY, currentZ);
                    // Обновляем координаты после возврата
                    currentX = Math.floor(bot.entity.position.x);
                    currentY = Math.floor(bot.entity.position.y);
                    currentZ = Math.floor(bot.entity.position.z);
                    continue; 
                }

                // 2. Если это не последний шаг, идем вперед и вниз
                if (step < DEPTH_LIMIT - 1) {
                    const newPos = await moveForward(STEP_FORWARD, dirIndex);
                    currentX = newPos.x;
                    currentZ = newPos.z;
                    await moveDown();
                    currentY = bot.entity.position.floored().y;
                }
            }

            // 3. Закончили 5 шагов. Поворачиваем направо и возвращаемся на базу для сброса
            dirIndex = (dirIndex + 1) % 4;
            log('🔄 5 слоев пройдено. Поворот на 90 градусов и возврат на базу.');
            await dumpLootAndReturn(MINE_START_POS.x, MINE_START_POS.y, MINE_START_POS.z);
            
            // Сбрасываем позицию на стартовую точки горы для нового направления
            await goTo(MINE_START_POS, 1);

        } catch (err) {
            log(`❌ ОШИБКА: ${err.message}`);
            // Экстренная раскопка, если застрял
            const pos = bot.entity.position.floored();
            for(let dx=-1; dx<=1; dx++) {
                for(let dz=-1; dz<=1; dz++) {
                    for(let dy=0; dy<=1; dy++) {
                        await digBlockSafely(new Vec3(pos.x+dx, pos.y+dy, pos.z+dz));
                    }
                }
            }
            await new Promise(r => setTimeout(r, 3000));
        }
    }
}

// ========== ЗАПУСК ==========
bot.once('spawn', () => {
    log(`✅ Бот ${BOT_CONFIG.username} в игре. Старт через 3 секунды...`);
    const movements = new Movements(bot);
    movements.allowParkour = false; 
    movements.canDig = true;        // Разрешаем pathfinder'у ломать блоки ТОЛЬКО при пути к сундуку
    bot.pathfinder.setMovements(movements);
    
    setTimeout(() => {
        startMining().catch(e => log(`Фатал: ${e}`));
    }, 3000);
});

bot.on('error', err => log(`Ошибка: ${err.message}`));
bot.on('kicked', reason => log(`Кик: ${reason}`));