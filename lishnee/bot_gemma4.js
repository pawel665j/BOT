const mineflayer = require('mineflayer');
const fs = require('fs');

// --- НАСТРОЙКИ ---
const config = {
    host: 'localhost',
    port: 25255,
    version: '1.21.4',
    username: 'SuperBot',
    auth: 'offline',
    delay: 40,
    startDelay: 2500
};

// --- ДАННЫЕ АРХИТЕКТУРЫ (Для программных этапов) ---
const architecture = {
    floorsY: [103, 110, 117, 124, 131, 138, 145, 152, 159],
    center: { x: 155, z: -249 },
    bounds: { xMin: 128, xMax: 180, zMin: -276, zMax: -222 },
    lighting: {
        step: 4,
        wallBlock: 'andesite_wall',
        lightBlock: 'lantern'
    }
};

let allCommands = []; // Общая очередь всех команд

// 1. Загрузка базовых команд из файла ЗДЕСЬ МЕНЯЕМ ФАЙЛ КОМАНД!
try {
    const fileCmds = fs.readFileSync('commands2.txt', 'utf8')
        .split('\n')
        .map(line => line.trim())
        .filter(line => line.length > 0 && line.startsWith('/'));
    allCommands.push(...fileCmds);
    console.log(`✅ Загружено базовых команд из файла: ${fileCmds.length}`);
} catch (err) {
    console.error('❌ Ошибка при чтении commands.txt:', err.message);
    process.exit(1);
}

// 2. ГЕНЕРАЦИЯ ЭТАПА 7: ОСВЕЩЕНИЕ (ФИНАЛЬНАЯ ВЕРСИЯ)
console.log('🛠 Генерация системы освещения (Премиум-размещение)...');
architecture.floorsY.forEach(y => {
    // ИГНОРИРУЕМ всё, что ниже 110 (включая этаж 103), чтобы фонари не были на полу
    if (y < 110) return;

    const yNext = y; // Опора будет здесь

    // --- УГЛЫ БАШЕН (По 2 фонаря вокруг обсидианового ребра, снаружи) ---
    // Обсидианы стоят в точках: (124, -218), (184, -218), (124, -280), (184, -280)
    const towerCorners = [
        { x: 123, z: -218 }, { x: 124, z: -217 }, // СЗ угол (снаружи обсидиана)
        { x: 185, z: -221 }, { x: 181, z: -217 }, // СВ угол
        { x: 123, z: -281 }, { x: 124, z: -280 }, // ЮЗ угол (смещение по Z) -> исправлено ниже
        { x: 185, z: -281 }, { x: 181, z: -277 }  // ЮВ угол
    ];

    /// Точные центры внешних граней 7x7 башен (снаружи обсидианового ребра)
    const finalCorners = [
        // СЗ Башня (X: 124-130, Z: -218 to -224)
        { x: 123, z: -221 }, // Центр западной грани (снаружи)
        { x: 127, z: -217 }, // Центр северной грани (снаружи)

        // СВ Башня (X: 178-184, Z: -218 to -224)
        { x: 185, z: -221 }, // Центр восточной грани (снаружи)
        { x: 181, z: -217 }, // Центр северной грани (снаружи)

        // ЮЗ Башня (X: 124-130, Z: -280 to -274)
        { x: 123, z: -277 }, // Центр западной грани (снаружи)
        { x: 127, z: -281 }, // Центр южной грани (снаружи)

        // ЮВ Башня (X: 178-184, Z: -280 to -274)
        { x: 185, z: -277 }, // Центр восточной грани (снаружи)
        { x: 181, z: -281 }  // Центр южной грани (снаружи)
    ];
    finalCorners.forEach(p => {
        allCommands.push(`/setblock ${p.x} ${yNext} ${p.z} ${architecture.lighting.wallBlock}`); // Опора сверху (y + 1)
        allCommands.push(`/setblock ${p.x} ${y - 1} ${p.z} ${architecture.lighting.lightBlock}`);    // Фонарь на уровне пола (y), висит на заборе
    });

    // --- СТЕНЫ (Только между башнями, чтобы не заменять гранит башен) ---
    // Координаты внешней стороны стен: Z=-220 и -278 / X=126 и 182

    // Северная и Южная стены: X от 131 до 177 (пропуск башен по краям)
    const outerZ = [-220, -278];
    for (let x = 132; x <= 178; x += architecture.lighting.step) {
        outerZ.forEach(z => {
            allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
            allCommands.push(`/setblock ${x} ${y - 1} ${z} ${architecture.lighting.lightBlock}`); // ИСПРАВЛЕНО: было ${y}
        });
    }

    // Западная и Восточная стены: Z от -225 до -273 (пропуск башен по краям)
    const outerX = [126, 182];
    for (let z = -225; z >= -273; z -= architecture.lighting.step) {
        outerX.forEach(x => {
            allCommands.push(`/setblock ${x} ${yNext} ${z} ${architecture.lighting.wallBlock}`);
            allCommands.push(`/setblock ${x} ${y - 1} ${z} ${architecture.lighting.lightBlock}`); // ИСПРАВЛЕНО: было ${y}
        });
    }
});

// 3. ГЕНЕРАЦИЯ ВНУТРЕННЕГО ОСВЕЩЕНИЯ (Клеточная сетка)
console.log('🛠 Генерация внутреннего освещения (Сетчатая структура)...');

const interiorLightConfig = {
    step: 6, // Расстояние между светильниками (от 4 до 6 по запросу)
    lightBlock: 'lantern',
    // Внутренние границы (на 1 блок меньше внешних, чтобы не заменять стены)
    innerBounds: {
        xMin: architecture.bounds.xMin + 1,
        xMax: architecture.bounds.xMax - 1,
        zMin: architecture.bounds.zMin + 1,
        zMax: architecture.bounds.zMax - 1
    }
};

architecture.floorsY.forEach(yCeiling => {
    // Мы ставим фонари под потолком каждого этажа.
    // Светильник будет находиться на уровне yCeiling - 1, вися на блоке yCeiling.
    const yLight = yCeiling - 1;

    // Генерируем сетку вокруг центра
    const centerX = architecture.center.x;
    const centerZ = architecture.center.z;

    // Вычисляем максимальный радиус охвата, чтобы не делать лишних итераций
    const maxDeltaX = Math.max(
        Math.abs(centerX - interiorLightConfig.innerBounds.xMin),
        Math.abs(centerX - interiorLightConfig.innerBounds.xMax)
    );
    const maxDeltaZ = Math.max(
        Math.abs(centerZ - interiorLightConfig.innerBounds.zMin),
        Math.abs(centerZ - interiorLightConfig.innerBounds.zMax)
    );

    for (let dx = -maxDeltaX; dx <= maxDeltaX; dx += interiorLightConfig.step) {
        for (let dz = -maxDeltaZ; dz <= maxDeltaZ; dz += interiorLightConfig.step) {
            const targetX = centerX + dx;
            const targetZ = centerZ + dz;

            // ПРОВЕРКА ГРАНИЦ: Не заходим на стены и не выходим за пределы замка
            if (
                targetX >= interiorLightConfig.innerBounds.xMin &&
                targetX <= interiorLightConfig.innerBounds.xMax &&
                targetZ >= interiorLightConfig.innerBounds.zMin &&
                targetZ <= interiorLightConfig.innerBounds.zMax
            ) {
                // Чтобы не заменять блоки стен или перегородок, используем команду с проверкой (если возможно)
                // В обычном /setblock блок заменится. Но так как мы ставим фонарь ПРЯМО ПОД потолком, 
                // он заменит воздух, а не сам гранитный потолок.
                allCommands.push(`/setblock ${targetX} ${yLight} ${targetZ} ${interiorLightConfig.lightBlock}`);
            }
        }
    }
});
console.log(`✅ Добавлено внутреннее освещение: ${architecture.floorsY.length} этажей по сетке.`);

// --- ДОПОЛНИТЕЛЬНОЕ ОСВЕЩЕНИЕ ПОДЗЕМНЫХ ЭТАЖЕЙ ---
console.log('🛠 Генерация освещения для подземных этажей (Y < 103)...');

const undergroundFloors = [75, 82, 89, 96]; // Потолки подземелий

undergroundFloors.forEach(yCeiling => {
    const yLight = yCeiling - 1;
    const centerX = architecture.center.x;
    const centerZ = architecture.center.z;

    // Используем те же настройки сетки, что и для верхних этажей
    for (let dx = -30; dx <= 30; dx += interiorLightConfig.step) {
        for (let dz = -30; dz <= 30; dz += interiorLightConfig.step) {
            const targetX = centerX + dx;
            const targetZ = centerZ + dz;

            if (
                targetX >= interiorLightConfig.innerBounds.xMin &&
                targetX <= interiorLightConfig.innerBounds.xMax &&
                targetZ >= interiorLightConfig.innerBounds.zMin &&
                targetZ <= interiorLightConfig.innerBounds.zMax
            ) {
                allCommands.push(`/setblock ${targetX} ${yLight} ${targetZ} ${interiorLightConfig.lightBlock}`);
            }
        }
    }
});


// --- СТРОГАЯ ГЕНЕРАЦИЯ ЛЕСТНИЦ ПО ФОРМУЛЕ  ---
// ==========================================================================
// ФИНАЛЬНЫЙ ВАРИАНТ: ЕДИНЫЙ ПОДЪЕМ ОТ 68 ДО 169 (БЕЗ ПРЫЖКОВ)
// ==========================================================================
console.log('🛠 Строю лестницы по единой формуле: от 68 до 169...');

function buildPerfectSpiral(centerX, centerZ, startY, endY) {
    const material = 'polished_diorite_slab';

    // ТВОЙ ЭТАЛОН (Относительные координаты от оси [0,0]) - ОДИН В ОДИН
    const masterCycle = [
        { // Шаг 1: TOP
            pts: [{ x: 1, z: 2 }, { x: 1, z: 1 }, { x: 2, z: 2 }, { x: 2, z: 1 }],
            yOff: 0, type: 'top'
        },
        { // Шаг 2: BOTTOM
            pts: [{ x: 1, z: 0 }, { x: 2, z: 0 }],
            yOff: 1, type: 'bottom'
        },
        { // Шаг 3: TOP
            pts: [{ x: 1, z: -1 }, { x: 1, z: -2 }, { x: 2, z: -1 }, { x: 2, z: -2 }],
            yOff: 1, type: 'top'
        },
        { // Шаг 4: BOTTOM
            pts: [{ x: 0, z: -1 }, { x: 0, z: -2 }],
            yOff: 2, type: 'bottom'
        },
        { // Шаг 5: TOP
            pts: [{ x: -1, z: -1 }, { x: -1, z: -2 }, { x: -2, z: -1 }, { x: -2, z: -2 }],
            yOff: 2, type: 'top'
        },
        { // Шаг 6: BOTTOM
            pts: [{ x: -1, z: 0 }, { x: -2, z: 0 }],
            yOff: 3, type: 'bottom'
        },
        { // Шаг 7: TOP
            pts: [{ x: -1, z: 1 }, { x: -1, z: 2 }, { x: -2, z: 1 }, { x: -2, z: 2 }],
            yOff: 3, type: 'top'
        },
        { // Шаг 8: BOTTOM
            pts: [{ x: 0, z: 1 }, { x: 0, z: 2 }],
            yOff: 4, type: 'bottom'
        }
    ];

    let currentBaseY = startY;
    const totalHeight = endY - startY;

    // Строим строго вверх, пока не достигнем конца
    while (currentBaseY < endY) {
        for (let s = 0; s < masterCycle.length; s++) {
            const step = masterCycle[s];
            const finalY = currentBaseY + step.yOff;

            // Если мы уже вышли за пределы верхней отметки, прекращаем ставить блоки
            if (finalY > endY) break;

            step.pts.forEach(p => {
                allCommands.push(`/setblock ${centerX + p.x} ${finalY} ${centerZ + p.z} ${material}[type=${step.type}]`);
            });
        }
        // Поднимаем базу на 4 блока для следующего витка
        currentBaseY += 4;
    }
}

// ЦЕНТРЫ КОЛОНН
const staircases = [
    { cx: 127, cz: -277 },
    { cx: 181, cz: -277 },
    { cx: 181, cz: -221 },
    { cx: 127, cz: -221 },
    { cx: 154, cz: -249 }
];

// ТВОИ ТОЧНЫЕ ГРАНИЦЫ
const BOTTOM_Y = 68;
const TOP_Y = 169;

staircases.forEach((s, index) => {
    console.log(`🌀 Строю лестницу №${index + 1} одним сплошным подъемом от ${BOTTOM_Y} до ${TOP_Y}...`);
    buildPerfectSpiral(s.cx, s.cz, BOTTOM_Y, TOP_Y);
});

console.log(`✅ Все готово. Теперь это один бесконечный плавный подъем без единого прыжка.`);




const bot = mineflayer.createBot({
    host: config.host,
    port: config.port,
    version: config.version,
    username: config.username,
    auth: config.auth
});

let commandIndex = 0;

function sendNextCommand() {
    if (commandIndex < allCommands.length) {
        const cmd = allCommands[commandIndex];

        if (!bot.entity) {
            console.log('⚠️ Бот не в мире, остановка рассылки.');
            return;
        }

        console.log(`[${commandIndex + 1}/${allCommands.length}] Отправка: ${cmd}`);
        bot.chat(cmd);

        commandIndex++;
        setTimeout(sendNextCommand, config.delay);
    } else {
        console.log('✅ Весь проект завершен! Бот отключается через 2 секунды...');
        setTimeout(() => bot.quit(), 2000);
    }
}

bot.on('spawn', () => {
    console.log('🚀 Бот заспавнился! Начинаю строительство всего комплекса...');
    setTimeout(sendNextCommand, config.startDelay);
});

bot.on('message', (jsonMsg) => {
    const msg = jsonMsg.toString();
    if (msg.toLowerCase().includes('unknown') || msg.toLowerCase().includes('error') ||
        msg.toLowerCase().includes('прав') || msg.toLowerCase().includes('permission')) {
        console.log('⚠️ Ответ сервера:', msg);
    }
});

bot.on('error', err => console.error('❌ Ошибка Mineflayer:', err.message));
bot.on('kicked', reason => console.log('⚠️ Бот был кикнут. Причина:', reason));
