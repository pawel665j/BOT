const mineflayer = require('mineflayer');
const { Vec3 } = require('vec3');
const { spawn } = require('child_process');

const CONFIG = {
    host: 'localhost',
    port: 12525,
    username: 'SmartFarmer',
    auth: 'offline',
    version: '1.21.4'
};

const bot = mineflayer.createBot(CONFIG);
let pythonProcess = null;
let currentRoute = [];
let routeIndex = 0;
let isMoving = false;
let lastStateSent = 0;
let lastPos = null;
let stuckTime = 0;
let isStuck = false;
let currentChest = null;
let lastRouteTarget = null;
let routeInProgress = false;

bot.once('spawn', () => {
    const pos = bot.entity.position;
    console.log(`[JS] Bot spawned at (${pos.x.toFixed(1)}, ${pos.y.toFixed(1)}, ${pos.z.toFixed(1)})`);
    console.log('[JS] Starting Python...');
    startPython();
});

bot.on('error', (err) => console.error('[JS] Bot error:', err.message));
bot.on('end', (reason) => {
    console.error('[JS] Bot disconnected:', reason);
    if (pythonProcess) pythonProcess.kill();
    process.exit(1);
});

function startPython() {
    pythonProcess = spawn('python', ['-u', 'core.py'], {
        stdio: ['pipe', 'pipe', 'pipe'],
        env: { ...process.env, PYTHONUNBUFFERED: '1' }
    });

    pythonProcess.stdout.on('data', (data) => {
        const lines = data.toString().split('\n');
        for (const line of lines) {
            if (!line.trim()) continue;
            try {
                const cmd = JSON.parse(line);
                handlePythonCommand(cmd);
            } catch (e) {}
        }
    });

    pythonProcess.stderr.on('data', (data) => {
        const msg = data.toString().trim();
        if (msg) console.error('[PY]', msg);
    });

    pythonProcess.on('exit', (code) => {
        console.error(`[JS] Python exited with code ${code}`);
        setTimeout(() => startPython(), 5000);
    });

    setInterval(() => {
        if (!pythonProcess || pythonProcess.killed) return;
        if (routeInProgress && !isStuck && stuckTime < 1000) {
            sendMapOnly();
            return;
        }
        sendState();
    }, 1000);
}

function routesEqual(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
        if (a[i].x !== b[i].x || a[i].y !== b[i].y || a[i].z !== b[i].z) return false;
    }
    return true;
}

function handlePythonCommand(cmd) {
    if (cmd.action === 'ROUTE') {
        if (routeInProgress && currentRoute.length > 0 && routesEqual(cmd.steps, currentRoute)) {
            return;
        }
        console.log(`[JS] Route ${cmd.steps.length} steps (${cmd.reason || '?'})`);
        currentRoute = cmd.steps;
        routeIndex = 0;
        isStuck = false;
        stuckTime = 0;
        routeInProgress = true;
        stopMoving();
        if (currentRoute.length > 0) {
            lastRouteTarget = currentRoute[currentRoute.length - 1];
            executeNextStep();
        } else {
            routeInProgress = false;
            sendState({}, true);
        }
    } else if (cmd.action === 'WAIT') {
        console.log(`[JS] Wait ${cmd.ms}ms (${cmd.reason || '?'})`);
        routeInProgress = false;
        stopMoving();
        setTimeout(() => sendState(), cmd.ms);
    } else if (cmd.action === 'DIG') {
        console.log(`[JS] Dig at (${cmd.x}, ${cmd.y}, ${cmd.z})`);
        routeInProgress = false;
        const block = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
        if (block) {
            stopMoving();
            bot.lookAt(block.position.offset(0.5, 0.5, 0.5), true, async () => {
                try { await bot.dig(block); } catch (e) {}
                setTimeout(() => sendState(), 500);
            });
        } else setTimeout(() => sendState(), 200);
    } else if (cmd.action === 'PLACE') {
        console.log(`[JS] Place at (${cmd.x}, ${cmd.y}, ${cmd.z}) face ${cmd.face}`);
        routeInProgress = false;
        const refBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
        let faceVec = new Vec3(0, 1, 0);
        if (cmd.face === 0) faceVec = new Vec3(0, -1, 0);
        else if (cmd.face === 1) faceVec = new Vec3(0, 1, 0);
        else if (cmd.face === 2) faceVec = new Vec3(0, 0, -1);
        else if (cmd.face === 3) faceVec = new Vec3(0, 0, 1);
        else if (cmd.face === 4) faceVec = new Vec3(-1, 0, 0);
        else if (cmd.face === 5) faceVec = new Vec3(1, 0, 0);

        if (refBlock && refBlock.boundingBox !== 'empty') {
            stopMoving();
            bot.lookAt(refBlock.position.offset(0.5, 0.5, 0.5), true, async () => {
                try {
                    // Для farmland с семенами — activateBlock (правый клик)
                    if (refBlock.name && refBlock.name.includes('farmland')) {
                        await bot.activateBlock(refBlock);
                    } else {
                        await bot.placeBlock(refBlock, faceVec);
                    }
                } catch (e) {
                    console.error(`[JS] Place/Activate error: ${e.message}`);
                }
                setTimeout(() => sendState(), 400);
            });
        } else {
            console.log(`[JS] Place failed: no solid ref block`);
            setTimeout(() => sendState(), 200);
        }
    } else if (cmd.action === 'EQUIP') {
        console.log(`[JS] Equip ${cmd.item}`);
        routeInProgress = false;
        const item = bot.inventory.items().find(i => i.name === cmd.item);
        if (item) {
            bot.equip(item, 'hand', (err) => {
                if (err) console.error(`[JS] Equip error: ${err.message}`);
                sendState();
            });
        } else {
            console.log(`[JS] Equip failed: item ${cmd.item} not found in inventory`);
            sendState();
        }
    } else if (cmd.action === 'CHEST_OPEN') {
        console.log(`[JS] Open chest at (${cmd.x}, ${cmd.y}, ${cmd.z})`);
        routeInProgress = false;
        if (currentChest) {
            console.log('[JS] Chest already open, ignoring duplicate CHEST_OPEN');
            return;
        }
        const chestBlock = bot.blockAt(new Vec3(cmd.x, cmd.y, cmd.z));
        if (chestBlock && (chestBlock.name.includes('chest') || chestBlock.name.includes('barrel'))) {
            (async () => {
                try {
                    const window = await bot.openContainer(chestBlock);
                    currentChest = window;
                    console.log(`[JS] Window opened: ${window.type || 'unknown'}, slots=${window.slots ? window.slots.length : 0}`);
                    
                    const chestItems = {};
                    const containerEnd = window.inventoryStart || window.slots.length;
                    const items = window.slots.slice(0, containerEnd).filter(s => s && s.name);
                    items.forEach(item => {
                        chestItems[item.name] = (chestItems[item.name] || 0) + item.count;
                    });
                    
                    sendState({ chest_open: true, chest_items: chestItems }, true);
                } catch (err) {
                    console.error(`[JS] Open container error: ${err.message}`);
                    sendState({}, true);
                }
            })();
        } else {
            console.log(`[JS] No chest block at (${cmd.x},${cmd.y},${cmd.z}), found: ${chestBlock ? chestBlock.name : 'nothing'}`);
            sendState();
        }
    } else if (cmd.action === 'CHEST_WITHDRAW') {
        if (!currentChest) {
            console.log('[JS] CHEST_WITHDRAW failed: currentChest is null');
            return sendState();
        }
        const containerEnd = currentChest.inventoryStart || currentChest.slots.length;
        const item = currentChest.slots.slice(0, containerEnd).find(i => i && i.name === cmd.item);
        if (item) {
            (async () => {
                try {
                    await currentChest.withdraw(item.type, null, Math.min(cmd.amount, item.count));
                } catch (err) {
                    console.error(`[JS] Withdraw error: ${err.message}`);
                }
                setTimeout(() => sendState(), 300);
            })();
        } else {
            console.log(`[JS] Withdraw failed: item ${cmd.item} not found in chest`);
            sendState();
        }
    } else if (cmd.action === 'CHEST_DEPOSIT') {
        if (!currentChest) {
            console.log('[JS] CHEST_DEPOSIT failed: currentChest is null');
            return sendState();
        }
        const item = bot.inventory.items().find(i => i.name === cmd.item);
        if (item) {
            (async () => {
                try {
                    await currentChest.deposit(item.type, null, Math.min(cmd.amount, item.count));
                } catch (err) {
                    console.error(`[JS] Deposit error: ${err.message}`);
                }
                setTimeout(() => sendState(), 300);
            })();
        } else {
            console.log(`[JS] Deposit failed: item ${cmd.item} not found in inventory`);
            sendState();
        }
    } else if (cmd.action === 'CHEST_CLOSE') {
        if (currentChest) {
            currentChest.close();
            currentChest = null;
        }
        setTimeout(() => sendState(), 200);
    }
}

function stopMoving() {
    bot.setControlState('forward', false);
    bot.setControlState('back', false);
    bot.setControlState('left', false);
    bot.setControlState('right', false);
    bot.setControlState('jump', false);
    bot.setControlState('sneak', false);
    isMoving = false;
}

async function executeNextStep() {
    if (routeIndex >= currentRoute.length) {
        console.log('[JS] Route done');
        routeInProgress = false;
        stopMoving();
        sendState();
        return;
    }

    isMoving = true;
    const step = currentRoute[routeIndex];
    routeIndex++;

    const targetPos = new Vec3(step.x + 0.5, step.y, step.z + 0.5);
    const startPos = bot.entity.position.clone();

    console.log(`[JS] Step ${routeIndex}/${currentRoute.length}: (${step.x},${step.y},${step.z})`);

    await bot.lookAt(targetPos.offset(0, 1.6, 0));
    bot.setControlState('forward', true);

    if (targetPos.y > startPos.y + 0.9) {
        // Подъем — прыгаем
        bot.setControlState('jump', true);
        setTimeout(() => bot.setControlState('jump', false), 300);
    } else if (targetPos.y < startPos.y - 0.5) {
        // Спуск — просто идем вперед, бот сам упадет с края
        // Не нужна специальная логика, достаточно идти к цели
        console.log(`[JS] Descending from ${startPos.y.toFixed(1)} to ${targetPos.y.toFixed(1)}`);
    }

    const startTime = Date.now();
    // Используем горизонтальное расстояние для отслеживания прогресса
    const horizontalDist = (pos) => Math.sqrt(
        Math.pow(pos.x - targetPos.x, 2) + 
        Math.pow(pos.z - targetPos.z, 2)
    );
    let lastDist = horizontalDist(startPos);
    let noProgressTime = 0;
    let jumpCooldown = 0;

    while (true) {
        const now = Date.now();
        const currentPos = bot.entity.position;
        const dist = currentPos.distanceTo(targetPos);
        const hDist = horizontalDist(currentPos);

        // Для шагов с большим спуском/подъемом — увеличиваем порог
        const yDiff = Math.abs(currentPos.y - targetPos.y);
        let threshold = yDiff > 1.0 ? 1.5 : 0.8;
        // При спуске (цель ниже) — больше терпимости
        if (targetPos.y < startPos.y - 0.5) {
            threshold = 2.0;
        }
        if (dist < threshold || hDist < 0.6) break;
        if (now - startTime > 10000) {
            console.log(`[JS] Step timeout`);
            isStuck = true;
            break;
        }

        if (hDist >= lastDist - 0.05) noProgressTime += 50;
        else {
            noProgressTime = 0;
            lastDist = hDist;
        }

        if (noProgressTime > 4000) {
            console.log(`[JS] No progress`);
            isStuck = true;
            break;
        }

        if (noProgressTime > 500 && jumpCooldown <= 0) {
            const yaw = bot.entity.yaw;
            const forward = new Vec3(-Math.sin(yaw), 0, -Math.cos(yaw));
            const checkPos = currentPos.plus(forward.scaled(0.6));
            const blockAtFeet = bot.blockAt(checkPos);
            const blockAtHead = bot.blockAt(checkPos.offset(0, 1, 0));

            if (blockAtFeet && blockAtFeet.boundingBox !== 'empty') {
                const name = blockAtFeet.name || '';
                if (name.includes('fence_gate') || name.includes('door')) {
                    console.log(`[JS] Opening ${name}`);
                    try { await bot.activateBlock(blockAtFeet); } catch (e) {}
                    await new Promise(r => setTimeout(r, 500));
                } else if (name.includes('fence') || name.includes('wall')) {
                    console.log(`[JS] Blocked by ${name}, requesting recalc`);
                    isStuck = true;
                    break;
                } else if (name.includes('farmland') || name.includes('dirt') || name.includes('grass_block')) {
                    // Земля — не прыгаем, идём по ней
                } else if (!blockAtHead || blockAtHead.boundingBox === 'empty') {
                    bot.setControlState('jump', true);
                    jumpCooldown = 600;
                    setTimeout(() => bot.setControlState('jump', false), 400);
                }
            }
        }
        if (jumpCooldown > 0) jumpCooldown -= 50;

        await new Promise(r => setTimeout(r, 50));
    }

    stopMoving();

    if (isStuck) {
        console.log('[JS] Stuck, requesting recalc');
        routeInProgress = false;
        sendState({ stuck: true });
        return;
    }

    setTimeout(() => executeNextStep(), 80);
}

async function sendMapOnly() {
    try {
        const pos = bot.entity.position;
        const chunkMap = {};
        for (let dx = -8; dx <= 8; dx++) {
            for (let dz = -8; dz <= 8; dz++) {
                for (let dy = -4; dy <= 6; dy++) {
                    const blockPos = pos.offset(dx, dy, dz);
                    const b = bot.blockAt(blockPos);
                    if (b) {
                        const cx = Math.floor(b.position.x / 16);
                        const cy = Math.floor(b.position.y / 16);
                        const cz = Math.floor(b.position.z / 16);
                        const key = `${cx},${cy},${cz}`;
                        if (!chunkMap[key]) {
                            chunkMap[key] = { cx, cy, cz, blocks: [] };
                        }
                        chunkMap[key].blocks.push({
                            x: b.position.x,
                            y: b.position.y,
                            z: b.position.z,
                            id: b.type,
                            metadata: b.metadata || 0
                        });
                    }
                }
            }
        }
        const state = {
            bot_pos: { x: pos.x, y: pos.y, z: pos.z },
            chunks: Object.values(chunkMap),
            route_in_progress: routeInProgress,
            map_only: true
        };
        if (pythonProcess && !pythonProcess.killed) {
            pythonProcess.stdin.write(JSON.stringify(state) + '\n');
        }
    } catch (err) {
        console.error('[JS] Send map error:', err.message);
    }
}

async function sendState(extra, force = false) {
    try {
        const now = Date.now();
        if (!force && now - lastStateSent < 500) return;
        lastStateSent = now;

        const pos = bot.entity.position;

        if (lastPos && isMoving) {
            if (pos.distanceTo(lastPos) < 0.08) stuckTime += 500;
            else stuckTime = Math.max(0, stuckTime - 100);
        }
        lastPos = pos.clone();

        const inventory = {};
        bot.inventory.items().forEach(item => {
            inventory[item.name] = (inventory[item.name] || 0) + item.count;
        });

        const chunkMap = {};
        for (let dx = -8; dx <= 8; dx++) {
            for (let dz = -8; dz <= 8; dz++) {
                for (let dy = -4; dy <= 6; dy++) {
                    const blockPos = pos.offset(dx, dy, dz);
                    const b = bot.blockAt(blockPos);
                    if (b) {
                        const cx = Math.floor(b.position.x / 16);
                        const cy = Math.floor(b.position.y / 16);
                        const cz = Math.floor(b.position.z / 16);
                        const key = `${cx},${cy},${cz}`;
                        if (!chunkMap[key]) {
                            chunkMap[key] = { cx, cy, cz, blocks: [] };
                        }
                        chunkMap[key].blocks.push({
                            x: b.position.x,
                            y: b.position.y,
                            z: b.position.z,
                            id: b.type,
                            metadata: b.metadata || 0
                        });
                    }
                }
            }
        }

        const state = {
            inventory: inventory,
            equipped_item: bot.heldItem ? bot.heldItem.name : null,
            bot_pos: { x: pos.x, y: pos.y, z: pos.z },
            chunks: Object.values(chunkMap),
            moving: isMoving,
            route_in_progress: routeInProgress,
            stuck: stuckTime > 2000,
            stuck_time: stuckTime
        };

        if (extra) Object.assign(state, extra);

        if (pythonProcess && !pythonProcess.killed) {
            pythonProcess.stdin.write(JSON.stringify(state) + '\n');
        }
    } catch (err) {
        console.error('[JS] Send state error:', err.message);
    }
}
