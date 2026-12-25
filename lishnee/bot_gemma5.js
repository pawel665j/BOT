const mineflayer = require('mineflayer');
const fs = require('fs');

// --- НАСТРОЙКИ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'ArchitectBot',
    auth: 'offline',
    delay: 30,
    startDelay: 2500,

    // ТОЧКА ВХОДА (Куда ставим дверь на новой карте)
    origin: { x: -434, y: 82, z: 246 },

    // ЭТАЛОННЫЙ ВХОД (Координаты двери в оригинальном проекте)
    baseEntrance: { x: 124, y: 103, z: -249 },

    // НАПРАВЛЕНИЕ ЛИЦА ЗАМКА (Куда смотрит дверь)
    rotation: 'SOUTH',

    maxDistance: 164,
    safeOffset: 5,
};

// --- МАТЕМАТИКА ПОВОРОТА (Базис EAST) ---
function transformCoords(x, y, z) {
    let lx = x - config.baseEntrance.x;
    let ly = y - config.baseEntrance.y;
    let lz = z - config.baseEntrance.z;

    let rx, rz;
    switch (config.rotation) {
        case 'EAST': rx = lx; rz = lz; break;   // 0° (Оригинал)
        case 'SOUTH': rx = -lz; rz = lx; break;  // 90°
        case 'WEST': rx = -lx; rz = -lz; break; // 180°
        case 'NORTH': rx = lz; rz = -lx; break;  // 270°
        default: rx = lx; rz = lz;
    }

    return {
        x: Math.round(config.origin.x + rx),
        y: Math.round(config.origin.y + ly),
        z: Math.round(config.origin.z + rz)
    };
}

// Обработка команд из файла
function processCommand(cmd) {
    if (!cmd.startsWith('/fill') && !cmd.startsWith('/setblock')) return cmd;
    const numbers = cmd.match(/-?\d+/g);
    if (!numbers) return cmd;

    let currentNumIndex = 0;
    return cmd.replace(/-?\d+/g, (match) => {
        const groupIdx = Math.floor(currentNumIndex / 3);
        const offsetInGroup = currentNumIndex % 3;
        if (currentNumIndex + (2 - offsetInGroup) < numbers.length) {
            const startIdx = groupIdx * 3;
            const res = transformCoords(parseInt(numbers[startIdx]), parseInt(numbers[startIdx + 1]), parseInt(numbers[startIdx + 2]));
            currentNumIndex++;
            if (offsetInGroup === 0) return res.x;
            if (offsetInGroup === 1) return res.y;
            if (offsetInGroup === 2) return res.z;
        }
        currentNumIndex++;
        return match;
    });
}

// --- ГЕНЕРАЦИЯ ДИНАМИЧЕСКИХ ЭЛЕМЕНТОВ ---
let allCommands = [];

function generateDynamicElements() {
    const baseFloors = [103, 110, 117, 124, 131, 138, 145, 152, 159];
    const undergroundFloors = [75, 82, 89, 96];

    // 1. ВНЕШНЕЕ ОСВЕЩЕНИЕ (Башни и Стены)
    baseFloors.forEach(y => {
        if (y < 110) return; // Пропускаем низкие этажи для внешнего света

        const towerPoints = [
            { x: 123, z: -221 }, { x: 127, z: -217 }, { x: 185, z: -221 }, { x: 181, z: -217 },
            { x: 123, z: -277 }, { x: 127, z: -281 }, { x: 185, z: -277 }, { x: 181, z: -281 }
        ];

        towerPoints.forEach(p => {
            const pos = transformCoords(p.x, y, p.z);
            const lpos = transformCoords(p.x, y - 1, p.z);
            allCommands.push(`/setblock ${pos.x} ${pos.y} ${pos.z} andesite_wall`);
            allCommands.push(`/setblock ${lpos.x} ${lpos.y} ${lpos.z} lantern`);
        });

        // Стены (Север-Юг)
        for (let x = 132; x <= 178; x += 4) {
            [-220, -278].forEach(z => {
                const pos = transformCoords(x, y, z);
                const lpos = transformCoords(x, y - 1, z);
                allCommands.push(`/setblock ${pos.x} ${pos.y} ${pos.z} andesite_wall`);
                allCommands.push(`/setblock ${lpos.x} ${lpos.y} ${lpos.z} lantern`);
            });
        }
        // Стены (Запад-Восток)
        for (let z = -225; z >= -273; z -= 4) {
            [126, 182].forEach(x => {
                const pos = transformCoords(x, y, z);
                const lpos = transformCoords(x, y - 1, z);
                allCommands.push(`/setblock ${pos.x} ${pos.y} ${pos.z} andesite_wall`);
                allCommands.push(`/setblock ${lpos.x} ${lpos.y} ${lpos.z} lantern`);
            });
        }
    });

    // 2. ВНУТРЕННЕЕ ОСВЕЩЕНИЕ (Сетка)
    const allFloorLevels = [...baseFloors, ...undergroundFloors];
    allFloorLevels.forEach(yCeiling => {
        const yLight = yCeiling - 1;
        // Сетка от X:129..179 и Z:-275..-223
        for (let x = 129; x <= 179; x += 6) {
            for (let z = -275; z <= -223; z += 6) {
                const pos = transformCoords(x, yLight, z);
                allCommands.push(`/setblock ${pos.x} ${pos.y} ${pos.z} lantern`);
            }
        }
    });

    // 3. СПИРАЛЬНЫЕ ЛЕСТНИЦЫ (Симметричные и Повернутые)
    const stairBases = [
        { x: 127, z: -277 }, { x: 181, z: -277 },
        { x: 181, z: -221 }, { x: 127, z: -221 }, { x: 154, z: -249 }
    ];

    const masterCycle = [
        { pts: [{ x: 1, z: 2 }, { x: 1, z: 1 }, { x: 2, z: 2 }, { x: 2, z: 1 }], yOff: 0, type: 'top' },
        { pts: [{ x: 1, z: 0 }, { x: 2, z: 0 }], yOff: 1, type: 'bottom' },
        { pts: [{ x: 1, z: -1 }, { x: 1, z: -2 }, { x: 2, z: -1 }, { x: 2, z: -2 }], yOff: 1, type: 'top' },
        { pts: [{ x: 0, z: -1 }, { x: 0, z: -2 }], yOff: 2, type: 'bottom' },
        { pts: [{ x: -1, z: -1 }, { x: -1, z: -2 }, { x: -2, z: -1 }, { x: -2, z: -2 }], yOff: 2, type: 'top' },
        { pts: [{ x: -1, z: 0 }, { x: -2, z: 0 }], yOff: 3, type: 'bottom' },
        { pts: [{ x: -1, z: 1 }, { x: -1, z: 2 }, { x: -2, z: 1 }, { x: -2, z: 2 }], yOff: 3, type: 'top' },
        { pts: [{ x: 0, z: 1 }, { x: 0, z: 2 }], yOff: 4, type: 'bottom' }
    ];

    stairBases.forEach(base => {
        let currentY = 68;
        while (currentY < 169) {
            masterCycle.forEach(step => {
                const finalY = currentY + step.yOff;
                if (finalY > 169) return;
                step.pts.forEach(p => {
                    // ВНИМАНИЕ: Трансформируем каждую точку ступени относительно базы!
                    const pos = transformCoords(base.x + p.x, finalY, base.z + p.z);
                    allCommands.push(`/setblock ${pos.x} ${pos.y} ${pos.z} polished_diorite_slab[type=${step.type}]`);
                });
            });
            currentY += 4;
        }
    });
}

// --- ОСНОВНОЙ ЗАПУСК ---
(async () => {
    try {
        const fileCmds = fs.readFileSync('commands.txt', 'utf8').split('\n').map(l => l.trim()).filter(l => l.startsWith('/'));
        allCommands.push(...fileCmds.map(cmd => processCommand(cmd)));
        generateDynamicElements();
        console.log(`✅ Все элементы готовы. Всего команд: ${allCommands.length}`);

        const bot = mineflayer.createBot({ host: config.host, port: config.port, username: config.username, version: config.version, auth: config.auth });

        let cmdIdx = 0;
        async function run() {
            if (cmdIdx >= allCommands.length) return console.log("🎉 Замок построен!");
            const cmd = allCommands[cmdIdx];
            const coords = cmd.match(/-?\d+/g);
            if (coords && coords.length >= 3) {
                const tx = parseInt(coords[0]), ty = parseInt(coords[1]), tz = parseInt(coords[2]);
                const botPos = bot.entity.position;
                if (Math.sqrt(Math.pow(tx - botPos.x, 2) + Math.pow(ty - botPos.y, 2) + Math.pow(tz - botPos.z, 2)) > config.maxDistance) {
                    bot.chat(`/tp ${config.username} ${tx + config.safeOffset} ${ty + 3} ${tz + config.safeOffset}`);
                    cmdIdx++; setTimeout(run, 1200); return;
                }
            }
            bot.chat(cmd);
            cmdIdx++; setTimeout(run, config.delay);
        }

        bot.on('spawn', () => setTimeout(run, config.startDelay));
    } catch (e) { console.error(e); }
})();
