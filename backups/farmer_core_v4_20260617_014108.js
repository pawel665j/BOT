const mineflayer = require('mineflayer');
const { Vec3 } = require('vec3');
const { spawn } = require('child_process');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');

const CONFIG = {
    host: 'localhost',
    port: 25255,
    username: 'SmartAgent',
    auth: 'offline',
    version: '1.21.4'
};

const VISION = {
    radiusX: 12,   // Увеличили чтобы видеть больше
    radiusZ: 12,
    offsetYMin: -3,
    offsetYMax: 5
};

let lastChunkHash = '';
let lastChunkSent = 0;

function collectSurroundingBlocksThrottled(pos, force=false) {
    const chunks = collectSurroundingBlocks(pos);
    const hash = chunks.length + ':' + chunks.map(c => c.blocks.length).join(',');
    const now = Date.now();
    // Отправляем если: force, hash изменился, или прошло больше 5 секунд
    if (force || (hash !== lastChunkHash && (now - lastChunkSent) > 1000) || (now - lastChunkSent) > 5000) {
        lastChunkHash = hash;
        lastChunkSent = now;
        return chunks;
    }
    return null; // Не отправляем — данные не изменились или слишком рано
}

const bot = mineflayer.createBot(CONFIG);
bot.loadPlugin(pathfinder);
let pythonProcess = null;
let lastPythonResponse = 0;  // Timestamp последнего ответа от Python
let pythonWatchdogTimer = null;
let jsFallbackMode = false;  // true = JS берёт управление
let pythonStartTime = 0;  // Время запуска Python

const WATCHDOG_TIMEOUT_MS = 10000;  // Если Python не ответил за 10 сек — fallback
const WATCHDOG_GRACE_PERIOD_MS = 2000;  // Первые 2 секунды после запуска — не срабатывать

let currentRoute = [];
let routeIndex = 0;
let isMoving = false;
let lastStateSent = 0;
let lastPos = null;
let stuckTime = 0;
let isStuck = false;
let currentChest = null;
let routeInProgress = false;

// Состояние для последовательности действий
let pendingAction = null;  // Действие, которое нужно выполнить после текущего

/**
 * Вспомогательная функция для JSON.stringify, 
 * чтобы избежать циклических ссылок и корректно передавать данные.
 */
const jsonReplacer = (key, value) => {
    if (typeof value === 'bigint') return value.toString();
    if (value && typeof value === 'object' && value.x !== undefined && value.y !== undefined && value.z !== undefined && value.id === undefined) {
        return { x: value.x, y: value.y, z: value.z };
    }
    return value;
};

bot.once('spawn', async () => {
    console.log(`[JS] API Body spawned at ${bot.entity.position}`);
    startPython();  // Сначала запускаем Python!
    await new Promise(r => setTimeout(r, 500));  // Даём Python время запуститься
    // Отправляем начальную карту окружения сразу
    console.log('[JS] Sending initial full map update...');
    await sendFullMapUpdate();
    // И периодически обновляем карту (каждые 5 сек — не чаще!)
    setInterval(() => {
        sendMapOnly();
    }, 5000);
});

bot.on('error', (err) => console.error('[JS] Bot error:', err.message));
bot.on('end', (reason) => {
    console.error('[JS] Bot disconnected:', reason);
    if (pythonProcess) pythonProcess.kill();
    process.exit(1);
});

// Обработка урона — отправляем в Python для обновления Risk Map
// Авто-респawn при критическом здоровье (чтобы не застрять в бесконечной петле)
bot.on('health', () => {
    if (bot.health < 20) {
        sendState({ damage_taken: true }, true);
    }
    if (bot.health < 1.5 && bot.health > 0) {
        console.log('[JS] Health critical, auto-respawning...');
        bot.chat('/kill');
    }
});

function startPython() {
    // На Windows используем python (не python.exe) без shell
    const pythonCmd = 'python';
    
    console.log('[JS] Starting Python process...');
    pythonProcess = spawn(pythonCmd, ['-u', 'core.py'], {
        stdio: ['pipe', 'pipe', 'pipe'],
        env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' },
        shell: false,
        windowsHide: false
    });
    
    // Важно: устанавливаем кодировку stdin
    if (pythonProcess.stdin) {
        pythonProcess.stdin.setDefaultEncoding('utf8');
    }
    
    lastPythonResponse = Date.now();
    pythonStartTime = Date.now();
    jsFallbackMode = false;

    pythonProcess.stdout.on('data', async (data) => {
        lastPythonResponse = Date.now();  // Обновляем таймер ответа
        jsFallbackMode = false;  // Сбрасываем fallback
        const lines = data.toString().split('\n');
        for (const line of lines) {
            if (!line.trim()) continue;
            try {
                const cmd = JSON.parse(line);
                await handlePythonCommand(cmd);
            } catch (e) { 
                // Игнорируем не-JSON (логи Python в stdout)
            }
        }
    });

    pythonProcess.stderr.on('data', (data) => console.error('[PY]', data.toString().trim()));
    pythonProcess.on('exit', (code) => {
        console.error(`[JS] Python exited with code ${code}`);
        setTimeout(() => startPython(), 5000);
    });

    // Watchdog: проверяем каждые 5000 мс
    setInterval(() => {
        if (!pythonProcess || pythonProcess.killed) return;
        
        const now = Date.now();
        const timeSinceLastResponse = now - lastPythonResponse;
        const timeSinceStart = now - pythonStartTime;
        
        // Не срабатываем в grace period (первые 2 секунды после запуска)
        if (timeSinceStart < WATCHDOG_GRACE_PERIOD_MS) {
            // Grace period — пропускаем проверку
        } else if (timeSinceLastResponse > WATCHDOG_TIMEOUT_MS && !jsFallbackMode) {
            console.warn(`[JS] WATCHDOG: Python silent for ${timeSinceLastResponse}ms. Activating JS fallback!`);
            jsFallbackMode = true;
            jsFallbackHandler();
        }
        
        // Запускаем pathfinding если есть активный маршрут
        if (routeInProgress && !bot.pathfinder.isMoving() && currentRoute.length > 0) {
            executeNextStep();
        }
        
        // Отправляем state раз в 5 сек, не чаще (и только если не в fallback)
        if (!jsFallbackMode) {
            sendState({}, false);
        }
    }, 5000);
}

/**
 * JS PANIC MODE — Мгновенная реакция при угрозе, когда Python молчит.
 */
function jsPanicMode(threat) {
    if (!bot.entity || !threat) return;
    
    const escapeDir = bot.entity.position.minus(threat.position).normalize();
    const escapePos = bot.entity.position.plus(escapeDir.scaled(5));
    
    stopMoving();
    bot.lookAt(escapePos.offset(0, 1.6, 0));
    bot.setControlState('forward', true);
    bot.setControlState('jump', true);
    setTimeout(() => {
        bot.setControlState('forward', false);
        bot.setControlState('jump', false);
    }, 500);
}

/**
 * JS FALLBACK — Базовая защита когда Python не отвечает.
 * Приоритет: 1) Бежим от врагов, 2) Едим если голод, 3) Стоим на месте.
 */
function jsFallbackHandler() {
    if (!bot.entity) return;
    
    // 1. Проверяем врагов рядом
    const nearbyHostiles = Object.values(bot.entities).filter(e => {
        if (!e || e.type !== 'mob') return false;
        const dist = bot.entity.position.distanceTo(e.position);
        return dist < 5 && isHostileMob(e.name);
    });
    
    if (nearbyHostiles.length > 0) {
        console.log('[JS] FALLBACK: Hostiles nearby! Running away.');
        const threat = nearbyHostiles[0];
        const escapeDir = bot.entity.position.minus(threat.position).normalize();
        const escapePos = bot.entity.position.plus(escapeDir.scaled(5));
        
        stopMoving();
        bot.lookAt(escapePos.offset(0, 1.6, 0));
        bot.setControlState('forward', true);
        setTimeout(() => bot.setControlState('forward', false), 1000);
        return;
    }
    
    // 2. Проверяем голод
    if (bot.food < 10) {
        console.log('[JS] FALLBACK: Hunger low. Trying to eat.');
        const foodItem = bot.inventory.items().find(i => 
            i.name.includes('bread') || i.name.includes('apple') || 
            i.name.includes('meat') || i.name.includes('fish')
        );
        if (foodItem) {
            bot.equip(foodItem, 'hand', (err) => {
                if (!err) bot.activateItem();
            });
        }
        return;
    }
    
    // 3. Проверяем здоровье
    if (bot.health < 6) {
        console.log('[JS] FALLBACK: Health critical! Hiding.');
        stopMoving();
        return;
    }
    
    // 4. Просто стоим
    console.log('[JS] FALLBACK: No immediate danger. Waiting.');
    stopMoving();
}

function isHostileMob(name) {
    const hostiles = ['zombie', 'skeleton', 'spider', 'creeper', 'enderman', 
                      'witch', 'slime', 'phantom', 'drowned', 'husk', 'stray',
                      'bogged', 'breeze', 'creaking', 'cave_spider', 'evoker',
                      'vex', 'vindicator', 'pillager', 'ravager', 'guardian',
                      'elder_guardian', 'wither', 'blaze', 'ghast'];
    return hostiles.some(h => name && name.toLowerCase().includes(h));
}

/**
 * HANDLE COMMANDS FROM PYTHON
 */
async function handlePythonCommand(cmd) {
    switch (cmd.action) {
        case 'ROUTE':
            if (!cmd.steps || !Array.isArray(cmd.steps)) {
                console.warn('[JS] ROUTE command missing steps:', cmd);
                break;
            }
            // Если уже движемся — не прерываем, ждём завершения
            if (routeInProgress || isMoving) {
                console.log('[JS] Already moving, ignoring new ROUTE');
                break;
            }
            console.log(`[JS] ROUTE to ${cmd.steps.length} steps: ${JSON.stringify(cmd.steps[0])}`);
            currentRoute = cmd.steps;
            routeIndex = 0;
            isStuck = false;
            stuckTime = 0;
            routeInProgress = true;
            stopMoving();
            // Запускаем pathfinding СРАЗУ, а не ждём setInterval
            setTimeout(() => executeNextStep(), 100);
            break;

        case 'WAIT':
            console.log(`[JS] Wait ${cmd.ms}ms`);
            routeInProgress = false;
            stopMoving();
            // setTimeout(() => sendState(), cmd.ms); // Убрано — state отправится через setInterval
            break;

        case 'DIG':
            console.log(`[JS] DIG command received for ${cmd.x},${cmd.y},${cmd.z}`);
            routeInProgress = false;
            stopMoving();
            const blockToDig = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
            console.log(`[JS] blockAt result: ${blockToDig ? blockToDig.name : 'NULL'}`);
            if (blockToDig && blockToDig.name !== 'air') {
                console.log(`[JS] Looking at block...`);
                await bot.lookAt(blockToDig.position.offset(0.5, 0.5, 0.5), true);
                console.log(`[JS] Starting dig...`);
                try { 
                    await bot.dig(blockToDig); 
                    console.log(`[JS] Dig completed!`);
                    sendMapOnly(true);
                } catch (e) { 
                    console.error(`[JS] DIG ERROR: ${e.message}`);
                }
            } else {
                console.log(`[JS] Block is air or null, skipping dig`);
                sendMapOnly(true);
            }
            break;

        case 'PLACE':
            console.log(`[JS] Placing block at ${cmd.x},${cmd.y},${cmd.z}`);
            routeInProgress = false;
            stopMoving();
            const refBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
            const faceVec = getFaceVector(cmd.face);
            if (refBlock && refBlock.boundingBox !== 'empty') {
                await bot.lookAt(refBlock.position.offset(0.5, 0.5, 0.5), true);
                try {
                    if (refBlock.name.includes('farmland')) await bot.activateBlock(refBlock);
                    else await bot.placeBlock(refBlock, faceVec);
                } catch (e) { console.error(`[JS] Place error: ${e.message}`); }
            }
            // setTimeout(() => sendState(), 400); // Убрано
            break;

        case 'EQUIP':
            console.log(`[JS] Equipping ${cmd.item}`);
            routeInProgress = false;
            const item = bot.inventory.items().find(i => i.name === cmd.item);
            if (item) {
                bot.equip(item, 'hand', (err) => {
                    if (err) console.error(`[JS] Equip error: ${err.message}`);
                    // sendState(); // Убрано
                });
            } // else sendState(); // Убрано
            break;

        case 'CRAFT':
            console.log(`[JS] Crafting ${cmd.item}`);
            routeInProgress = false;
            stopMoving();
            try {
                const itemId = bot.registry.itemsByName[cmd.item]?.id;
                if (!itemId) {
                    console.log(`[JS] Unknown item: ${cmd.item}`);
                    break;
                }
                const recipes = bot.recipesFor(itemId, null, 1, null);
                if (recipes && recipes.length > 0) {
                    const recipe = recipes[0];
                    // Проверяем, нужен ли crafting table
                    const needsTable = recipe.requiresTable !== false;
                    let craftingTable = null;
                    if (needsTable) {
                        // Ищем crafting table рядом
                        const tableBlock = bot.findBlock({
                            matching: bot.registry.blocksByName.crafting_table?.id,
                            maxDistance: 4
                        });
                        if (tableBlock) {
                            craftingTable = tableBlock;
                        } else if (bot.inventory.items().find(i => i.name === 'crafting_table')) {
                            // Ставим crafting table
                            console.log('[JS] Placing crafting table...');
                            // TODO: разместить crafting table
                        }
                    }
                    await bot.craft(recipe, 1, craftingTable);
                    console.log(`[JS] Crafted ${cmd.item}`);
                } else {
                    console.log(`[JS] No recipe for ${cmd.item}`);
                }
            } catch (e) {
                console.error(`[JS] Craft error: ${e.message}`);
            }
            setTimeout(() => sendState(), 500);
            break;

        case 'ATTACK':
            console.log(`[JS] Attacking entity ${cmd.entityId}`);
            routeInProgress = false;
            stopMoving();
            const target = bot.entities[cmd.entityId];
            if (target) {
                await bot.lookAt(target.position, true);
                bot.attack(target);
            }
            // setTimeout(() => sendState(), 500); // Убрано
            break;

        case 'USE':
            console.log(`[JS] Using item`);
            routeInProgress = false;
            stopMoving();
            try { await bot.activateItem(); } catch (e) { }
            // setTimeout(() => sendState(), 1000); // Убрано
            break;

        case 'SNEAK':
            console.log(`[JS] Sneak: ${cmd.state}`);
            bot.setControlState('sneak', cmd.state);
            // sendState(); // Убрано
            break;

        case 'CHEST_OPEN':
            routeInProgress = false;
            stopMoving();
            const chestBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
            if (chestBlock && (chestBlock.name.includes('chest') || chestBlock.name.includes('barrel'))) {
                const dist = bot.entity.position.distanceTo(chestBlock.position);
                if (dist > 3) {
                    // Слишком далеко — подходим
                    console.log(`[JS] Chest too far (${dist.toFixed(1)}), approaching...`);
                    currentRoute = [{x: cmd.x, y: cmd.y, z: cmd.z}];
                    routeIndex = 0;
                    routeInProgress = true;
                    break;
                }
                (async () => {
                    try {
                        currentChest = await bot.openContainer(chestBlock);
                        const chestItems = {};
                        const items = currentChest.slots.filter(s => s && s.name);
                        items.forEach(item => { chestItems[item.name] = (chestItems[item.name] || 0) + item.count; });
                        console.log(`[JS] Chest opened! Items: ${JSON.stringify(chestItems)}`);
                        sendState({ chest_open: true, chest_items: chestItems }, true);
                    } catch (err) { 
                        console.error(`[JS] Chest open error: ${err.message}`);
                        sendState({ chest_open: false, chest_error: err.message }, true);
                    }
                })();
            } else {
                console.log(`[JS] No chest at ${cmd.x},${cmd.y},${cmd.z} (found: ${chestBlock?.name || 'none'})`);
                sendState({ chest_open: false, chest_not_found: true }, true);
            }
            break;
            break;

        case 'CHEST_WITHDRAW':
            if (!currentChest) {
                sendState({ chest_error: 'no_chest_open' }, true);
                break;
            }
            const withdrawItem = currentChest.slots.find(i => i && i.name === cmd.item);
            if (withdrawItem) {
                (async () => {
                    try { 
                        await currentChest.withdraw(withdrawItem.type, null, Math.min(cmd.amount, withdrawItem.count)); 
                        console.log(`[JS] Withdrew ${cmd.item} x${Math.min(cmd.amount, withdrawItem.count)}`);
                        // Отправляем обновлённый инвентарь
                        sendState({ chest_withdraw: true, withdrawn_item: cmd.item }, true);
                    } catch (err) { 
                        console.error(`[JS] Withdraw error: ${err.message}`);
                        sendState({ chest_withdraw: false, chest_error: err.message }, true);
                    }
                })();
            } else {
                console.log(`[JS] Item ${cmd.item} not found in chest`);
                sendState({ chest_withdraw: false, item_not_found: cmd.item }, true);
            }
            break;

        case 'CHEST_DEPOSIT':
            if (!currentChest) return; // sendState();
            const depositItem = bot.inventory.items().find(i => i.name === cmd.item);
            if (depositItem) {
                (async () => {
                    try { await currentChest.deposit(depositItem.type, null, Math.min(cmd.amount, depositItem.count)); } catch (err) { }
                    // setTimeout(() => sendState(), 300); // Убрано
                })();
            } // else sendState();
            break;

        case 'CHEST_CLOSE':
            if (currentChest) { currentChest.close(); currentChest = null; }
            // setTimeout(() => sendState(), 200); // Убрано
            break;

        case 'PANIC_EVADE':
            console.log('[JS] PANIC_EVADE command received');
            routeInProgress = false;
            stopMoving();
            const threat = Object.values(bot.entities).find(e => 
                e && e.type === 'mob' && isHostileMob(e.name) && 
                bot.entity.position.distanceTo(e.position) < 5
            );
            if (threat) {
                jsPanicMode(threat);
            }
            // sendState(); // Убрано
            break;

        case 'UPDATE_RISK_MAP':
            console.log('[JS] Risk map update received');
            // sendState({}, true); // Убрано
            break;
    }
}

/**
 * MOVEMENT LOGIC
 */
function stopMoving() {
    bot.setControlState('forward', false);
    bot.setControlState('back', false);
    bot.setControlState('left', false);
    bot.setControlState('right', false);
    bot.setControlState('jump', false);
    isMoving = false;
}

async function executeNextStep() {
    if (routeIndex >= currentRoute.length) {
        routeInProgress = false;
        stopMoving();
        return;
    }

    // Если pathfinder уже двигается — не запускаем новый
    if (bot.pathfinder.isMoving()) {
        console.log('[JS] Pathfinder already moving, skipping duplicate call');
        return;
    }

    isMoving = true;
    const step = currentRoute[routeIndex++];
    
    console.log(`[JS] Pathfinding to ${step.x.toFixed(1)},${step.y.toFixed(1)},${step.z.toFixed(1)}`);
    
    const defaultMove = new Movements(bot);
    // Разрешаем проходить сквозь проходимые блоки (лианы, трава, цветы)
    const passableBlocks = ['vine', 'short_grass', 'tall_grass', 'fern', 'large_fern', 
                            'dead_bush', 'seagrass', 'tall_seagrass', 'kelp', 'kelp_plant'];
    for (const blockName of passableBlocks) {
        const id = bot.registry.blocksByName[blockName]?.id;
        if (id) defaultMove.blocksCantBreak.delete(id);
    }
    // Увеличиваем дальность поиска пути для джунглей
    defaultMove.maxDropDown = 2;
    defaultMove.allow1by1 = false;  // Не застревать в 1x1 туннелях
    bot.pathfinder.setMovements(defaultMove);
    
    try {
        await bot.pathfinder.goto(new goals.GoalBlock(step.x, step.y, step.z));
        console.log(`[JS] Arrived at ${step.x.toFixed(1)},${step.y.toFixed(1)},${step.z.toFixed(1)}`);
    } catch (err) {
        console.log(`[JS] Pathfinding failed: ${err.message}`);
        // НЕ вызываем bot.pathfinder.stop() здесь — это остановит следующий путь!
        // Ждём, пока текущий pathfinder полностью завершится
        await new Promise(r => setTimeout(r, 1000));
        isStuck = true;
        routeInProgress = false;  // Сбрасываем при ошибке!
        currentRoute = [];
        routeIndex = 0;
        isMoving = false;
        // Сразу отправляем обновлённый state
        sendState({ stuck: true, route_in_progress: false }, true);
        return;
    }
    
    isMoving = false;
    // Продолжаем только если routeInProgress всё ещё активен
    if (routeInProgress) {
        setTimeout(() => executeNextStep(), 80);
    }
}

/**
 * SENSORS & STATE
 */
function collectSurroundingBlocks(pos) {
    const chunkMap = {};
    const bx = Math.floor(pos.x), by = Math.floor(pos.y), bz = Math.floor(pos.z);

    for (let dx = -VISION.radiusX; dx <= VISION.radiusX; dx++) {
        for (let dz = -VISION.radiusZ; dz <= VISION.radiusZ; dz++) {
            for (let dy = VISION.offsetYMin; dy <= VISION.offsetYMax; dy++) {
                const b = bot.blockAt(new Vec3(bx + dx, by + dy, bz + dz));
                if (b) {
                    const cx = Math.floor(b.position.x / 16);
                    const cy = Math.floor(b.position.y / 16);
                    const cz = Math.floor(b.position.z / 16);
                    const key = `${cx},${cy},${cz}`;
                    if (!chunkMap[key]) chunkMap[key] = { cx, cy, cz, blocks: [] };
                    // Гарантируем, что id всегда строка, никогда undefined
                    const blockId = b.name || b.type || 'unknown';
                    chunkMap[key].blocks.push({ x: b.position.x, y: b.position.y, z: b.position.z, id: blockId });
                }
            }
        }
    }
    return Object.values(chunkMap);
}

async function sendState(extra = {}, force = false) {
    try {
        const now = Date.now();
        if (!force && now - lastStateSent < 2000) return;  // 2 сек для меньшего backpressure
        lastStateSent = now;

        const pos = bot.entity.position;
        if (lastPos && isMoving) {
            if (pos.distanceTo(lastPos) < 0.1) stuckTime += 500; else stuckTime = 0;
        }
        lastPos = pos.clone();

        const inventory = {};
        bot.inventory.items().forEach(item => { inventory[item.name] = (inventory[item.name] || 0) + item.count; });

        // Собираем данные о существах вокруг
        const entities = [];
        for (const entity of Object.values(bot.entities)) {
            entities.push({
                id: entity.id,
                name: entity.name || 'unknown',
                type: entity.type, // 'mob', 'player' и т.д.
                pos: { x: entity.position.x, y: entity.position.y, z: entity.position.z },
                health: entity.health
            });
        }

        // Собираем окружение бота для отладки и карты
        const chunks = collectSurroundingBlocksThrottled(pos, force);
        
        const state = {
            bot_pos: { x: pos.x, y: pos.y, z: pos.z },
            health: bot.health,
            food: bot.food,
            time: bot.time,
            inventory: inventory,
            equipped_item: bot.heldItem ? bot.heldItem.name : null,
            entities: entities,
            chunks: chunks,  // null если throttled, иначе массив чанков
            moving: isMoving,
            route_in_progress: routeInProgress || bot.pathfinder.isMoving(),
            stuck: stuckTime > 2000
        };

        if (extra) Object.assign(state, extra);
        if (pythonProcess && !pythonProcess.killed) {
            const data = JSON.stringify(state, jsonReplacer) + '\n';
            const ok = pythonProcess.stdin.write(data);
            if (!ok) {
                console.warn('[JS] stdin backpressure, draining...');
                pythonProcess.stdin.once('drain', () => {});
            }
        }
    } catch (err) { console.error('[JS] State error:', err.message); }
}

async function sendFullMapUpdate() {
    const pos = bot.entity.position;
    const chunks = collectSurroundingBlocksThrottled(pos, true);  // force=true для начального скана
    if (!chunks) {
        console.log('[JS] FullMapUpdate: no chunks to send');
        return;
    }
    const state = { bot_pos: { x: pos.x, y: pos.y, z: pos.z }, chunks: chunks, initial_scan: true };
    if (pythonProcess && !pythonProcess.killed) {
        const data = JSON.stringify(state, jsonReplacer) + '\n';
        console.log(`[JS] FullMapUpdate: sending ${data.length} bytes, ${chunks.length} chunks`);
        const ok = pythonProcess.stdin.write(data);
        if (!ok) {
            console.warn('[JS] stdin backpressure (fullmap), draining...');
            pythonProcess.stdin.once('drain', () => {});
        }
    }
}

async function sendMapOnly(force = false) {
    const pos = bot.entity.position;
    const chunks = collectSurroundingBlocksThrottled(pos, force);
    if (!chunks) return; // Не отправляем если нет изменений
    const state = { bot_pos: { x: pos.x, y: pos.y, z: pos.z }, chunks: chunks, map_only: true };
    if (pythonProcess && !pythonProcess.killed) {
        const data = JSON.stringify(state, jsonReplacer) + '\n';
        const ok = pythonProcess.stdin.write(data);
        if (!ok) {
            console.warn('[JS] stdin backpressure (maponly), draining...');
            pythonProcess.stdin.once('drain', () => {});
        }
    }
}

function getFaceVector(face) {
    const faces = {
        0: new Vec3(0, -1, 0), 1: new Vec3(0, 1, 0), 2: new Vec3(0, 0, -1),
        3: new Vec3(0, 0, 1), 4: new Vec3(-1, 0, 0), 5: new Vec3(1, 0, 0)
    };
    return faces[face] || new Vec3(0, 1, 0);
}
