const mineflayer = require('mineflayer');
const { Vec3 } = require('vec3');
const { spawn } = require('child_process');
const { pathfinder, Movements, goals } = require('mineflayer-pathfinder');

const CONFIG = (() => {
    const defaults = { host: 'localhost', port: 25255, username: 'SmartAgent', auth: 'offline', version: '1.21.4' };
    try {
        const raw = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, 'config.json'), 'utf8'));
        const s = raw.SERVER || {};
        return {
            host: s.host || defaults.host,
            port: parseInt(s.port, 10) || defaults.port,
            username: s.username || defaults.username,
            auth: s.auth || defaults.auth,
            version: s.version ?? defaults.version
        };
    } catch (e) {
        console.warn('[JS] config.json SERVER not read, using defaults:', e.message);
        return defaults;
    }
})();

const VISION = {
    radiusX: 8,    // Компактный радиус для снижения нагрузки на core
    radiusZ: 8,
    offsetYMin: -3,
    offsetYMax: 4
};

let lastChunkHash = '';
let lastChunkSent = 0;

function computeChunkHash(chunks) {
    let hash = 5381;
    for (const c of chunks) {
        hash = ((hash << 5) + hash) + c.cx;
        hash = ((hash << 5) + hash) + c.cy;
        hash = ((hash << 5) + hash) + c.cz;
        for (const b of c.blocks) {
            hash = ((hash << 5) + hash) + b.x;
            hash = ((hash << 5) + hash) + b.y;
            hash = ((hash << 5) + hash) + b.z;
            const idStr = b.id || '';
            for (let i = 0; i < idStr.length; i++) {
                hash = ((hash << 5) + hash) + idStr.charCodeAt(i);
            }
        }
    }
    return (hash >>> 0).toString(36);
}

function collectSurroundingBlocksThrottled(pos, force=false) {
    const chunks = collectSurroundingBlocks(pos);
    const hash = computeChunkHash(chunks);
    const now = Date.now();
    // Отправляем если: force, hash изменился и прошло больше 3 сек, или прошло больше 10 сек
    if (force || (hash !== lastChunkHash && (now - lastChunkSent) > 3000) || (now - lastChunkSent) > 10000) {
        lastChunkHash = hash;
        lastChunkSent = now;
        return chunks;
    }
    return null; // Не отправляем — данные не изменились или слишком рано
}

const bot = mineflayer.createBot(CONFIG);
bot.loadPlugin(pathfinder);
bot.loadPlugin(require('mineflayer-tool').plugin);
bot.loadPlugin(require('mineflayer-collectblock').plugin);

function getTimeObject() {
    const t = bot.time || {};
    return {
        timeOfDay: Number(t.timeOfDay ?? 0),
        isDay: t.isDay == null ? true : !!t.isDay,
        day: Number(t.day ?? 0),
        moonPhase: Number(t.moonPhase ?? 0)
    };
}

function getChestItemCounts(container) {
    const counts = {};
    if (!container || !container.slots) return counts;
    container.slots.filter(s => s && s.name).forEach(item => {
        counts[item.name] = (counts[item.name] || 0) + item.count;
    });
    return counts;
}

function isFood(name) {
    const foods = [
        'bread','apple','golden_apple','enchanted_golden_apple','melon_slice',
        'carrot','golden_carrot','potato','baked_potato','beetroot',
        'cooked_beef','cooked_porkchop','cooked_chicken','cooked_mutton','cooked_rabbit',
        'cooked_cod','cooked_salmon','beef','porkchop','chicken','mutton','rabbit','cod','salmon',
        'cookie','pumpkin_pie','sweet_berries','glow_berries','chorus_fruit',
        'mushroom_stew','rabbit_stew','beetroot_soup','suspicious_stew','cake'
    ];
    return foods.includes(name);
}

let pythonProcess = null;
let lastPythonResponse = 0;  // Timestamp последнего ответа от Python
let pythonWatchdogTimer = null;
let jsFallbackMode = false;  // true = JS берёт управление
let pythonStartTime = 0;  // Время запуска Python
let watchdogTimer = null;

const WATCHDOG_TIMEOUT_MS = 20000;  // Увеличили до 20 сек для меньшего fallback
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
let routeGen = 0; // ПУНКТ 2: поколение маршрута — отменённый goto не влияет на новый
let stepInFlight = false; // ПУНКТ 5: защита от двойного goto
let travelTarget = null;
let travelInFlight = false;
let travelSegLen = 24;            // длина сегмента — АДАПТИВНАЯ
let travelFails = 0;
const TRAVEL_SEG_MAX = 32;
const TRAVEL_SEG_MIN = 4;
const TRAVEL_SEG_TIMEOUT = 45000;
let stdinBackpressure = false;

// Состояние для последовательности действий
let pendingAction = null;  // Действие, которое нужно выполнить после текущего

/**
 * Вспомогательная функция для JSON.stringify, 
 * чтобы избежать циклических ссылок и корректно передавать данные.
 */
const jsonReplacer = (key, value) => {
    if (typeof value === 'bigint') return value.toString();
    // Обработка bot.time — объект с BigInt полями
    if (key === 'time' && value && typeof value === 'object') {
        // Возвращаем только безопасные числовые поля
        // BigInt -> Number, чтобы Python получал числа, а не строки
        return {
            timeOfDay: Number(value.timeOfDay),
            isDay: value.isDay,
            day: Number(value.day),
            moonPhase: Number(value.moonPhase)
        };
    }
    if (value && typeof value === 'object' && value.x !== undefined && value.y !== undefined && value.z !== undefined && value.id === undefined) {
        return { x: value.x, y: value.y, z: value.z };
    }
    return value;
};

function writeToPython(data, label) {
    if (!pythonProcess || pythonProcess.killed) return;
    const ok = pythonProcess.stdin.write(data);
    if (!ok) {
        stdinBackpressure = true;
        console.warn(`[JS] stdin backpressure (${label}), ${data.length} bytes, draining...`);
        pythonProcess.stdin.once('drain', () => { stdinBackpressure = false; });
    }
}

bot.once('spawn', async () => {
    console.log(`[JS] API Body spawned at ${bot.entity.position}`);
    bot.pathfinder.thinkTimeout = 20000; // мс на поиск пути; дефолт 5000 — мало
    bot.pathfinder.tickTimeout = 60;     // мс вычислений за тик (дефолт 40)
    console.log(`[JS] pathfinder limits: think=${bot.pathfinder.thinkTimeout} tick=${bot.pathfinder.tickTimeout}`);
    startPython();  // Сначала запускаем Python!
    await new Promise(r => setTimeout(r, 500));  // Даём Python время запуститься
    // Отправляем начальную карту окружения сразу
    console.log('[JS] Sending initial full map update...');
    await sendFullMapUpdate();
    // Периодические полные обновления карты отключены — обновляем только принудительно
    // после DIG/PLACE, чтобы не забивать stdin и не вызывать stale-решения в core.py
});

bot.on('error', (err) => console.error('[JS] Bot error:', err.message));
bot.on('end', (reason) => {
    console.error('[JS] Bot disconnected:', reason);
    if (pythonProcess) pythonProcess.kill();
    process.exit(1);
});

// Обработка урона — отправляем в Python для обновления Risk Map
// Авто-респawn при критическом здоровье (чтобы не застрять в бесконечной петле)
let lastHealth = 20;
bot.on('health', () => {
    if (bot.health < lastHealth) {
        sendState({ damage_taken: true }, true);
    }
    lastHealth = bot.health;
    if (bot.health < 1.5 && bot.health > 0) {
        console.log('[JS] Health critical, auto-respawning...');
        bot.chat('/kill');
    }
});

// При смерти/респавне — сбрасываем состояние укрытия
let hasSpawned = false;
bot.on('spawn', () => {
    if (currentChest) { try { currentChest.close(); } catch(e){} currentChest = null; }
    if (hasSpawned) {
        console.log('[JS] Respawn — resetting shelter state');
        sendState({ reset_shelter: true }, true);
    }
    hasSpawned = true;
});

bot.on('windowClose', () => {
    currentChest = null;
});

// --- TRADING: автовозрождение и события сна ---
bot.on('death', () => {
    console.log('[JS] Died — auto respawn');
    try { bot.respawn(); } catch (e) { console.error('[JS] respawn error:', e.message); }
});
bot.on('sleep', () => sendState({ sleeping: true }, true));
bot.on('wake', () => sendState({ woke_up: true }, true));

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

    // Watchdog: проверяем каждые 2000 мс (один таймер, без утечки)
    if (watchdogTimer) clearInterval(watchdogTimer);
    watchdogTimer = setInterval(() => {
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
        
        // Отправляем state каждые 2 сек для свежести решений (и только если не в fallback)
        if (!jsFallbackMode) {
            sendState({}, false);
        }
    }, 2000);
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
        const foodItem = bot.inventory.items().find(i => isFood(i.name));
        if (foodItem) {
            (async () => {
                try {
                    await bot.equip(foodItem, 'hand');
                    await bot.consume();
                } catch (e) {
                    console.error(`[JS] FALLBACK eat error: ${e.message}`);
                }
            })();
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
    // REPLAN может приходить как строка "REPLAN" или как объект {action:"REPLAN"}
    if (cmd === 'REPLAN' || (cmd && typeof cmd === 'object' && cmd.action === 'REPLAN')) {
        console.log('[JS] REPLAN received, reset route and forcing state update');
        travelTarget = null;
        routeGen++;
        stopMoving();
        currentRoute = [];
        routeIndex = 0;
        routeInProgress = false;
        isMoving = false;
        sendState({ replan: true }, true);
        return;
    }
    if (!cmd || typeof cmd !== 'object' || !cmd.action) {
        console.warn('[JS] Invalid command from Python:', cmd);
        return;
    }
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
            console.log(`[JS] ROUTE to ${cmd.steps.length} steps: ${JSON.stringify(cmd.steps[0])} reason=${cmd.reason || 'none'}`);
            currentRoute = cmd.steps;
            routeIndex = 0;
            isStuck = false;
            stuckTime = 0;
            routeInProgress = true;
            routeGen++;              // новое поколение маршрута
            stopMoving();
            setTimeout(() => executeNextStep(), 100);
            break;

        case 'TRAVEL': {
            if (routeInProgress || isMoving) {
                console.log('[JS] Already moving, ignoring TRAVEL');
                break;
            }
            console.log(`[JS] TRAVEL to ${cmd.x},${cmd.y},${cmd.z} reason=${cmd.reason || 'none'}`);
            routeGen++;
            travelTarget = null;
            stopMoving();
            currentRoute = [];
            routeIndex = 0;
            isStuck = false;
            stuckTime = 0;
            routeInProgress = true;
            travelTarget = { x: cmd.x, y: cmd.y, z: cmd.z };
            setTimeout(() => travelNextSegment(), 100);
            break;
        }

        case 'WAIT':
            console.log(`[JS] Wait ${cmd.ms}ms (reason: ${cmd.reason || 'none'})`);
            routeGen++;              // инвалидируем текущий/зависший goto
            routeInProgress = false;
            currentRoute = [];
            routeIndex = 0;
            stopMoving();            // теперь реально гасит pathfinder
            break;

        case 'CONTINUE':
            // ПУНКТ 3: бот ещё идёт по текущему маршруту — ничего не трогаем.
            // Ни stopMoving, ни routeGen++, ни сброса routeInProgress.
            // Просто держим stdout живым, чтобы watchdog не считал Python молчащим.
            break;

        case 'JUMP': {
            const duration = Math.max(100, Math.min(cmd.ms || 500, 2000));
            console.log(`[JS] Jump command received (duration=${duration}ms, forward=${!!cmd.forward})`);
            routeInProgress = false;
            stopMoving();
            bot.setControlState('jump', true);
            if (cmd.forward) bot.setControlState('forward', true);
            setTimeout(() => {
                bot.setControlState('jump', false);
                if (cmd.forward) bot.setControlState('forward', false);
                sendState({ jump_done: true }, true);
            }, duration);
            break;
        }

        case 'EAT': {
            const requested = cmd.item || null;
            console.log(`[JS] Eating ${requested || 'any food'}`);
            routeInProgress = false;
            stopMoving();
            let foodItem = null;
            if (requested) {
                foodItem = bot.inventory.items().find(i => i.name === requested);
            } else {
                foodItem = bot.inventory.items().find(i => isFood(i.name));
            }
            if (!foodItem) {
                console.log(`[JS] Food item ${requested || 'any'} not found`);
                sendState({ eat_done: false, item_not_found: requested || 'food' }, true);
                break;
            }
            (async () => {
                try {
                    if (bot.food >= 20) {
                        sendState({ eat_done: false, eat_skipped: 'food_full' }, true);
                        return;
                    }
                    await bot.equip(foodItem, 'hand');
                    await bot.consume();
                    sendState({ eat_done: true, eaten_item: foodItem.name }, true);
                } catch (e) {
                    console.error(`[JS] Eat error: ${e.message}`);
                    sendState({ eat_done: false, eat_error: e.message, eaten_item: foodItem.name }, true);
                }
            })();
            break;
        }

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
                    // Принудительно отправляем карту после добычи
                    const chunks = collectSurroundingBlocks(bot.entity.position);
                    const state = { 
                        bot_pos: { x: bot.entity.position.x, y: bot.entity.position.y, z: bot.entity.position.z }, 
                        chunks: chunks, 
                        dig_completed: true,
                        dig_pos: {x: cmd.x, y: cmd.y, z: cmd.z}
                    };
                    if (pythonProcess && !pythonProcess.killed) {
                        const data = JSON.stringify(state, jsonReplacer) + '\n';
                        writeToPython(data, 'dig');
                    }
                    sendMapOnly('DIG', true);
                } catch (e) { 
                    console.error(`[JS] DIG ERROR: ${e.message}`);
                    sendState({ dig_error: true, dig_error_msg: e.message, dig_target: {x: cmd.x, y: cmd.y, z: cmd.z} }, true);
                    sendMapOnly('DIG_ERROR', true);
                }
            } else {
                console.log(`[JS] Block is air or null at ${cmd.x},${cmd.y},${cmd.z}, sending dig_error`);
                sendState({ dig_error: true, dig_error_msg: 'Block is air or null', dig_target: {x: cmd.x, y: cmd.y, z: cmd.z} }, true);
                sendMapOnly('DIG_ERROR', true);
            }
            break;

        case 'PLACE':
            console.log(`[JS] Placing block at ${cmd.x},${cmd.y},${cmd.z}`);
            routeInProgress = false;
            stopMoving();
            // Экипируем нужный предмет, если указан
            if (cmd.item) {
                const placeItem = bot.inventory.items().find(i => i.name === cmd.item);
                if (placeItem && (!bot.heldItem || bot.heldItem.name !== cmd.item)) {
                    try {
                        await bot.equip(placeItem, 'hand');
                    } catch (e) {
                        console.error(`[JS] Equip for place error: ${e.message}`);
                    }
                }
            }
            const refBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
            const faceVec = getFaceVector(cmd.face);
            let placeSuccess = false;
            if (refBlock && refBlock.boundingBox !== 'empty') {
                await bot.lookAt(refBlock.position.offset(0.5, 0.5, 0.5), true);
                try {
                    if (refBlock.name.includes('farmland')) await bot.activateBlock(refBlock);
                    else await bot.placeBlock(refBlock, faceVec);
                    placeSuccess = true;
                } catch (e) { console.error(`[JS] Place error: ${e.message}`); }
            }
            sendState({ place_success: placeSuccess }, true);
            sendMapOnly('PLACE', true);
            break;

        case 'EQUIP': {
            console.log(`[JS] Equipping ${cmd.item}`);
            routeInProgress = false;
            (async () => {
                try {
                    if (cmd.item === null || cmd.item === undefined) {
                        console.log('[JS] Unequipping held item');
                        const held = bot.heldItem;
                        if (held) {
                            const emptySlot = bot.inventory.firstEmptyInventorySlot();
                            if (emptySlot !== null) {
                                await bot.moveSlotItem(held.slot, emptySlot);
                            } else {
                                console.error('[JS] No empty slot to unequip');
                                sendState({ equip_done: false, equip_error: 'no_empty_slot' }, true);
                                return;
                            }
                        }
                        sendState({ equip_done: true, equipped_item: null }, true);
                    } else {
                        const item = bot.inventory.items().find(i => i.name === cmd.item);
                        if (!item) {
                            console.log(`[JS] Item ${cmd.item} not found for equip`);
                            sendState({ equip_done: false, item_not_found: cmd.item }, true);
                            return;
                        }
                        await bot.equip(item, 'hand');
                        sendState({ equip_done: true, equipped_item: cmd.item }, true);
                    }
                } catch (e) {
                    console.error(`[JS] Equip error: ${e.message}`);
                    sendState({ equip_done: false, equip_error: e.message }, true);
                }
            })();
            break;
        }

        case 'CRAFT': {
            const itemName = cmd.item;
            const count = Math.max(1, parseInt(cmd.count ?? cmd.amount, 10) || 1);
            console.log(`[JS] Crafting ${itemName} x${count}`);
            routeInProgress = false;
            stopMoving();
            if (!itemName) {
                sendState({ craft_done: false, craft_error: 'missing_item' }, true);
                break;
            }
            const itemId = bot.registry.itemsByName[itemName]?.id;
            if (!itemId) {
                console.log(`[JS] Unknown item: ${itemName}`);
                sendState({ craft_done: false, craft_error: `unknown_item:${itemName}` }, true);
                break;
            }
            (async () => {
                let craftingTable = null;
                let crafted = false;
                let error = null;
                try {
                    let recipes = bot.recipesFor(itemId, null, count, null);
                    // Если нет инвентарного рецепта — пробуем со столом
                    if (!recipes || recipes.length === 0) {
                        const tableBlock = bot.findBlock({
                            matching: bot.registry.blocksByName.crafting_table?.id,
                            maxDistance: 4
                        });
                        if (tableBlock) {
                            craftingTable = tableBlock;
                            recipes = bot.recipesFor(itemId, null, count, craftingTable);
                        }
                    }
                    if (!recipes || recipes.length === 0) {
                        throw new Error('No recipe or not enough ingredients');
                    }
                    await bot.craft(recipes[0], count, craftingTable);
                    crafted = true;
                    console.log(`[JS] Crafted ${itemName} x${count}`);
                } catch (e) {
                    error = e.message;
                    console.error(`[JS] Craft error: ${error}`);
                }
                sendState({ craft_done: crafted, crafted_item: itemName, craft_count: count, craft_error: error }, true);
            })();
            break;
        }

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

        case 'USE': {
            console.log(`[JS] Using item`);
            routeInProgress = false;
            stopMoving();
            if (!bot.heldItem) {
                sendState({ use_done: false, use_error: 'no_held_item' }, true);
                break;
            }
            try {
                await bot.activateItem();
                sendState({ use_done: true }, true);
            } catch (e) {
                console.error(`[JS] Use error: ${e.message}`);
                sendState({ use_done: false, use_error: e.message }, true);
            }
            break;
        }

        case 'SNEAK':
            console.log(`[JS] Sneak: ${cmd.state}`);
            bot.setControlState('sneak', cmd.state);
            // sendState(); // Убрано
            break;

        case 'CHEST_OPEN': {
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
                        if (currentChest) { currentChest.close(); currentChest = null; }
                        currentChest = await bot.openContainer(chestBlock);
                        const chestItems = getChestItemCounts(currentChest);
                        console.log(`[JS] Chest opened! Items: ${JSON.stringify(chestItems)}`);
                        sendState({ chest_open: true, chest_items: chestItems }, true);
                    } catch (err) { 
                        console.error(`[JS] Chest open error: ${err.message}`);
                        currentChest = null;
                        sendState({ chest_open: false, chest_error: err.message }, true);
                    }
                })();
            } else {
                console.log(`[JS] No chest at ${cmd.x},${cmd.y},${cmd.z} (found: ${chestBlock?.name || 'none'})`);
                sendState({ chest_open: false, chest_not_found: true }, true);
            }
            break;
        }

        case 'CHEST_WITHDRAW': {
            if (!currentChest) {
                sendState({ chest_withdraw: false, chest_error: 'no_chest_open' }, true);
                break;
            }
            const withdrawItem = currentChest.slots.find(i => i && i.name === cmd.item);
            if (withdrawItem) {
                (async () => {
                    try { 
                        const amount = Math.min(cmd.amount || withdrawItem.count, withdrawItem.count);
                        await currentChest.withdraw(withdrawItem.type, null, amount); 
                        console.log(`[JS] Withdrew ${cmd.item} x${amount}`);
                        sendState({ chest_open: true, chest_withdraw: true, withdrawn_item: cmd.item, withdrawn_amount: amount, chest_items: getChestItemCounts(currentChest) }, true);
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
        }

        case 'CHEST_DEPOSIT': {
            if (!currentChest) {
                sendState({ chest_deposit: false, chest_error: 'no_chest_open' }, true);
                break;
            }
            const depositItem = bot.inventory.items().find(i => i.name === cmd.item);
            if (depositItem) {
                (async () => {
                    try { 
                        const amount = Math.min(cmd.amount || depositItem.count, depositItem.count);
                        await currentChest.deposit(depositItem.type, null, amount); 
                        console.log(`[JS] Deposited ${cmd.item} x${amount}`);
                        sendState({ chest_open: true, chest_deposit: true, deposited_item: cmd.item, deposited_amount: amount, chest_items: getChestItemCounts(currentChest) }, true);
                    } catch (err) { 
                        console.error(`[JS] Deposit error: ${err.message}`);
                        sendState({ chest_deposit: false, chest_error: err.message }, true);
                    }
                })();
            } else {
                console.log(`[JS] Item ${cmd.item} not found in inventory for deposit`);
                sendState({ chest_deposit: false, item_not_found: cmd.item }, true);
            }
            break;
        }

        case 'CHEST_CLOSE':
            if (currentChest) { currentChest.close(); currentChest = null; }
            sendState({ chest_open: false }, true);
            break;

        // ================= TRADING =================
        case 'SLEEP': {
            routeInProgress = false;
            stopMoving();
            const bedBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
            if (!bedBlock || !bedBlock.name.endsWith('_bed')) {
                sendState({ sleep_error: 'no_bed_at_pos' }, true);
                break;
            }
            (async () => {
                try {
                    await withTimeout(bot.sleep(bedBlock), 15000, 'sleep');
                    sendState({ sleep_done: true }, true);
                } catch (e) {
                    sendState({ sleep_error: e.message }, true);
                }
            })();
            break;
        }

        case 'WAKE': {
            (async () => {
                try {
                    await withTimeout(bot.wake(), 10000, 'wake');
                    sendState({ wake_done: true }, true);
                } catch (e) {
                    sendState({ wake_error: e.message }, true);
                }
            })();
            break;
        }

        case 'VILLAGER_TRADE': {
            routeInProgress = false;
            stopMoving();
            const villager = bot.entities[cmd.entityId];
            if (!villager || villager.name !== 'villager') {
                sendState({ villager_trade: false, villager_error: 'villager_not_found' }, true);
                break;
            }
            (async () => {
                let win = null;
                let tradesDone = 0;
                const emeraldsBefore = countInventory('emerald');
                try {
                    if (bot.entity.position.distanceTo(villager.position) > 4.5) throw new Error('too_far');
                    win = await withTimeout(bot.openVillager(villager), 8000, 'openVillager');
                    for (let i = 0; i < win.trades.length; i++) {
                        const tr = win.trades[i];
                        const in1 = tr.inputItem1, in2 = tr.inputItem2;
                        const match1 = in1 && in1.name === cmd.item;
                        const match2 = in2 && in2.name === cmd.item;
                        if (!match1 && !match2) continue;
                        const price = match1 ? in1.count : in2.count;
                        for (let guard = 0; guard < 64; guard++) {
                            const have = countInventory(cmd.item);
                            const usesLeft = (tr.maximumNbTradeUses ?? 10000) - (tr.nbTradeUses ?? 0);
                            const disabled = tr.disabled ?? tr.tradeDisabled ?? false;
                            if (have < price || usesLeft <= 0 || disabled) break;
                            await withTimeout(bot.trade(win, i, 1), 10000, 'trade');
                            tradesDone++;
                        }
                    }
                    const gained = countInventory('emerald') - emeraldsBefore;
                    try { win.close(); } catch (_) {}
                    sendState({ villager_trade: true, trades_done: tradesDone, emeralds_gained: gained, traded_item: cmd.item }, true);
                } catch (e) {
                    if (win) { try { win.close(); } catch (_) {} }
                    sendState({ villager_trade: false, trades_done: tradesDone, villager_error: e.message }, true);
                }
            })();
            break;
        }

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

        case 'COLLECT': {
            routeInProgress = false;
            stopMoving();
            (async () => {
                try {
                    let target = null;
                    if (cmd.entityId != null) target = bot.entities[cmd.entityId];
                    else if (cmd.x != null) target = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
                    if (!target) { sendState({ collect_done: false, collect_error: 'no_target' }, true); return; }
                    await withTimeout(bot.collectBlock.collect(target, { ignoreNoPath: true }), 25000, 'collect');
                    sendState({ collect_done: true }, true);
                } catch (e) {
                    sendState({ collect_done: false, collect_error: e.message }, true);
                }
            })();
            break;
        }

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
    // ПУНКТ 2: гасим сам pathfinder, иначе isMoving() залипает после WAIT/REPLAN
    try { bot.pathfinder.setGoal(null); } catch (e) {}
    try { bot.pathfinder.stop(); } catch (e) {}
    isMoving = false;
}

// === ПУНКТ 1: goto с таймаутом и принудительной остановкой pathfinder ===
const STEP_TIMEOUT_MS = 8000; // базовый лимит на один шаг, мс (тюнится)

function gotoWithTimeout(goal, ms) {
    return new Promise((resolve, reject) => {
        let settled = false;
        const timer = setTimeout(() => {
            if (settled) return;
            settled = true;
            try { bot.pathfinder.setGoal(null); } catch (e) {}
            try { bot.pathfinder.stop(); } catch (e) {}
            reject(new Error('goto_timeout'));
        }, ms);
        bot.pathfinder.goto(goal).then(
            () => { if (!settled) { settled = true; clearTimeout(timer); resolve(); } },
            (err) => { if (!settled) { settled = true; clearTimeout(timer); reject(err); } }
        );
    });
}

async function executeNextStep() {
    if (stepInFlight) return; // не допускаем двойной goto (watchdog + цепочка)
    if (routeIndex >= currentRoute.length) {
        routeInProgress = false;
        stopMoving();
        return;
    }
    if (bot.pathfinder.isMoving()) {
        console.log('[JS] Pathfinder already moving, skipping duplicate call');
        return;
    }

    stepInFlight = true;
    const myGen = routeGen;
    isMoving = true;
    stuckTime = 0; // свежее окно stuck на КАЖДЫЙ шаг
    const step = currentRoute[routeIndex++];

    console.log(`[JS] Pathfinding to ${step.x.toFixed(1)},${step.y.toFixed(1)},${step.z.toFixed(1)}`);

    const defaultMove = new Movements(bot);
    const passableBlocks = ['vine', 'short_grass', 'tall_grass', 'fern', 'large_fern',
                            'dead_bush', 'seagrass', 'tall_seagrass', 'kelp', 'kelp_plant'];
    for (const blockName of passableBlocks) {
        const id = bot.registry.blocksByName[blockName]?.id;
        if (id) defaultMove.blocksCantBreak.delete(id);
    }
    defaultMove.canDig = false;          // НЕТ кирки → не планируем пути через камень
    defaultMove.allow1by1towers = true;  // столб вверх, если в инвентаре есть блоки
    defaultMove.maxDropDown = 3;
    // блоки для столба — только те, что реально лежат в инвентаре
    defaultMove.scafoldingBlocks = [];
    for (const it of bot.inventory.items()) {
        if (['dirt','cobblestone','cobbled_deepslate','stone','netherrack','oak_planks'].includes(it.name)) {
            const id = bot.registry.itemsByName[it.name]?.id;
            if (id && !defaultMove.scafoldingBlocks.includes(id)) defaultMove.scafoldingBlocks.push(id);
        }
    }
    bot.pathfinder.setMovements(defaultMove);

    const stepDist = bot.entity.position.distanceTo(new Vec3(step.x, step.y, step.z));
    const stepTimeout = Math.min(15000, STEP_TIMEOUT_MS + Math.ceil(stepDist) * 1000);

    // ПУНКТ 8: GoalBlock для целых координат — убивает фальшивый «Arrived»
    const isIntStep = Number.isInteger(step.x) && Number.isInteger(step.y) && Number.isInteger(step.z);
    const stepGoal = isIntStep
        ? new goals.GoalBlock(step.x, step.y, step.z)
        : new goals.GoalNear(step.x, step.y, step.z, 1);

    try {
        try {
            await gotoWithTimeout(stepGoal, stepTimeout);
            if (myGen !== routeGen) return;
            console.log(`[JS] Arrived at ${step.x.toFixed(1)},${step.y.toFixed(1)},${step.z.toFixed(1)}`);
            if (routeIndex >= currentRoute.length) {
                sendState({}, true);
            }
        } catch (err) {
            if (myGen !== routeGen) { isMoving = false; return; }
            console.log(`[JS] Pathfinding failed: ${err.message}`);
            console.log('[JS] inventory: ' + (bot.inventory.items().map(i => i.name + 'x' + i.count).join(', ') || 'EMPTY'));
            const tb = bot.blockAt(new Vec3(Math.floor(step.x), Math.floor(step.y), Math.floor(step.z)));
            const tbBelow = bot.blockAt(new Vec3(Math.floor(step.x), Math.floor(step.y) - 1, Math.floor(step.z)));
            console.log(`[JS] failed step block=${tb ? tb.name : 'null'} below=${tbBelow ? tbBelow.name : 'null'}`);
            const p = bot.entity.position.floored();
            const around = [[1,0],[-1,0],[0,1],[0,-1]].map(([dx,dz]) => {
                const b = bot.blockAt(p.offset(dx, 0, dz));
                return `${dx},${dz}:${b ? b.name : 'null'}`;
            }).join(' ');
            console.log(`[JS] around feet: ${around}`);
            try { bot.pathfinder.setGoal(null); } catch (e) {}
            try { bot.pathfinder.stop(); } catch (e) {}
            isStuck = true;
            routeInProgress = false;
            currentRoute = [];
            routeIndex = 0;
            isMoving = false;
            stuckTime = 0;
            sendState({ stuck: true, route_in_progress: false, stuck_target: { x: step.x, y: step.y, z: step.z } }, true);
            return;
        }
        if (myGen !== routeGen) return;
        isMoving = false;
        if (routeInProgress) {
            setTimeout(() => executeNextStep(), 80);
        }
    } finally {
        stepInFlight = false;
    }
}

/**
 * TRAVEL — дальние переходы сегментами с адаптивной длиной
 */
async function travelNextSegment() {
  if (travelInFlight) return;
  if (!travelTarget) { routeInProgress = false; return; }
  travelInFlight = true;
  const myGen = routeGen;
  const startPos = bot.entity.position.clone();
  let wp = null;
  try {
    const p = bot.entity.position;
    const dx = travelTarget.x - p.x, dz = travelTarget.z - p.z;
    const dist = Math.sqrt(dx * dx + dz * dz);
    if (dist <= 3) {
      console.log('[JS] TRAVEL arrived at destination');
      travelTarget = null; travelSegLen = 24; travelFails = 0;
      routeInProgress = false; isMoving = false;
      stopMoving();
      sendState({ travel_done: true }, true);
      return;
    }
    const seg = Math.min(travelSegLen, dist);
    const k = seg / dist;
    const wx = Math.floor(p.x + dx * k);
    const wz = Math.floor(p.z + dz * k);
    const wy = Math.floor(p.y);   // своя высота, не тянем Y к цели
    wp = { x: wx, y: wy, z: wz };

    const mv = new Movements(bot);
    mv.canDig = false;            // кирки нет — в камень не лезем
    mv.allow1by1towers = true;
    mv.maxDropDown = 3;
    bot.pathfinder.setMovements(mv);

    console.log(`[JS] TRAVEL seg=${seg.toFixed(0)} → ${wx},${wy},${wz} (осталось ${dist.toFixed(0)})`);
    isMoving = true;
    stuckTime = 0;
    // радиус 3: точка может быть внутри рельефа — точный блок не требуем
    await gotoWithTimeout(new goals.GoalNear(wx, wy, wz, 3), TRAVEL_SEG_TIMEOUT);
    if (myGen !== routeGen) return;
    isMoving = false;

    if (bot.entity.position.distanceTo(startPos) < 1) throw new Error('no_progress');

    travelFails = 0;
    travelSegLen = Math.min(TRAVEL_SEG_MAX, travelSegLen * 2);  // вышло — шагаем шире
    sendState({}, true);
    setTimeout(() => travelNextSegment(), 100);
  } catch (err) {
    if (myGen !== routeGen) { isMoving = false; return; }
    isMoving = false;
    travelFails++;
    travelSegLen = Math.max(TRAVEL_SEG_MIN, Math.floor(travelSegLen / 2)); // не вышло — мельче
    console.log(`[JS] TRAVEL seg failed (${err.message}) → следующий seg=${travelSegLen}, fails=${travelFails}`);
    try { bot.pathfinder.setGoal(null); } catch (e) {}
    try { bot.pathfinder.stop(); } catch (e) {}
    if (travelFails < 5 && travelTarget) {
      stuckTime = 0;
      setTimeout(() => travelNextSegment(), 300);   // пробуем короче, Python не трогаем
      return;
    }
    const p = bot.entity.position;
    travelTarget = null; travelFails = 0; travelSegLen = 24;
    routeInProgress = false;
    sendState({
      stuck: true, route_in_progress: false, travel_error: err.message,
      stuck_target: wp || { x: Math.floor(p.x), y: Math.floor(p.y), z: Math.floor(p.z) }
    }, true);
  } finally {
    travelInFlight = false;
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
                    chunkMap[key].blocks.push({ x: b.position.x, y: b.position.y, z: b.position.z, id: blockId, metadata: b.metadata || 0 });
                }
            }
        }
    }
    return Object.values(chunkMap);
}

// --- TRADING: поиск сундуков/кроватей, подсчёт предметов, таймауты ---
let tradeScanIds = null;
function getTradeScanIds() {
    if (tradeScanIds) return tradeScanIds;
    const reg = bot.registry;
    if (!reg) return null;
    const chest = ['chest', 'trapped_chest', 'barrel']
        .map(n => reg.blocksByName[n]?.id).filter(v => v !== undefined);
    const beds = Object.values(reg.blocksByName)
        .filter(b => b.name.endsWith('_bed')).map(b => b.id);
    tradeScanIds = { chest, beds };
    return tradeScanIds;
}
function countInventory(name) {
    return bot.inventory.items().filter(i => i.name === name).reduce((s, i) => s + i.count, 0);
}
const withTimeout = (p, ms, label) => Promise.race([
    p, new Promise((_, rej) => setTimeout(() => rej(new Error(label + '_timeout')), ms))
]);

async function sendState(extra = {}, force = false) {
    try {
        const now = Date.now();
        if (!force && now - lastStateSent < 2000) return;  // 2 сек для актуальности состояния
        lastStateSent = now;

        const pos = bot.entity.position;
        if (lastPos && isMoving) {
            if (pos.distanceTo(lastPos) < 0.1) stuckTime += 500; else stuckTime = 0;
        }
        lastPos = pos.clone();

        const inventory = {};
        bot.inventory.items().forEach(item => { inventory[item.name] = (inventory[item.name] || 0) + item.count; });

        // ПУНКТ 6: только ближние и полезные сущности — режем 22KB до <16KB
        const entities = [];
        const r2 = (v) => Math.round(v * 100) / 100;
        for (const entity of Object.values(bot.entities)) {
            if (!entity || !entity.position || entity.id === bot.entity.id) continue;
            const t = entity.type;
            // только мобы/игроки/предметы; орбы, рамки, стойки, стрелы — в топку
            if (t !== 'mob' && t !== 'player' && t !== 'item' && entity.name !== 'item') continue;
            if (entity.position.distanceTo(pos) > 32) continue; // VILLAGER_RADIUS / CHEST_RADIUS
            entities.push({
                id: entity.id,
                name: entity.name || 'unknown',
                type: t,
                pos: { x: r2(entity.position.x), y: r2(entity.position.y), z: r2(entity.position.z) },
                health: entity.health,
                itemName: entity.getDroppedItem ? ((entity.getDroppedItem() || {}).name || null) : null
            });
            if (entities.length >= 48) break; // кап с запасом
        }

        // Карта отправляется отдельно через sendMapOnly / sendFullMapUpdate,
        // чтобы не дублировать трафик в sendState
        const scanIds = getTradeScanIds();
        const chestsNear = scanIds ? bot.findBlocks({ matching: scanIds.chest, maxDistance: 32, count: 32 }).map(p => ({ x: p.x, y: p.y, z: p.z })) : [];
        const bedsNear = scanIds ? bot.findBlocks({ matching: scanIds.beds, maxDistance: 32, count: 8 }).map(p => ({ x: p.x, y: p.y, z: p.z })) : [];

        const state = {
            bot_pos: { x: pos.x, y: pos.y, z: pos.z },
            health: bot.health,
            food: bot.food,
            time: getTimeObject(),
            inventory: inventory,
            equipped_item: bot.heldItem ? bot.heldItem.name : null,
            entities: entities,
            chests: chestsNear,
            beds: bedsNear,
            chunks: null,
            moving: isMoving,
            route_in_progress: routeInProgress || bot.pathfinder.isMoving(),
            stuck: !stepInFlight && !travelInFlight && stuckTime > 5000, // пока идёт шаг — не отменяем
            on_fire: !!(bot.entity.metadata && (bot.entity.metadata[0] & 1)),
            in_lava: (bot.blockAt(bot.entity.position.floored()) || {}).name === 'lava',
            falling: !bot.entity.onGround && !!bot.entity.velocity && bot.entity.velocity.y < -0.1
        };

        if (extra) Object.assign(state, extra);
        if (pythonProcess && !pythonProcess.killed) {
            const data = JSON.stringify(state, jsonReplacer) + '\n';
            writeToPython(data, 'state');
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
        writeToPython(data, 'fullmap');
    }
}

function sendMapOnly(reason = '', force = false) {
    if (!force && stdinBackpressure) {
        console.warn(`[JS] Skipping periodic map update (${reason || 'periodic'}) due to backpressure`);
        return;
    }
    const pos = bot.entity.position;
    const chunks = collectSurroundingBlocks(pos);
    const state = { bot_pos: { x: pos.x, y: pos.y, z: pos.z }, chunks: chunks, map_only: true };
    if (reason) state.map_update_reason = reason;
    if (pythonProcess && !pythonProcess.killed) {
        const data = JSON.stringify(state, jsonReplacer) + '\n';
        writeToPython(data, 'maponly');
    }
}

function getFaceVector(face) {
    const faces = {
        0: new Vec3(0, -1, 0), 1: new Vec3(0, 1, 0), 2: new Vec3(0, 0, -1),
        3: new Vec3(0, 0, 1), 4: new Vec3(-1, 0, 0), 5: new Vec3(1, 0, 0)
    };
    return faces[face] || new Vec3(0, 1, 0);
}
