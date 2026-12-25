const mineflayer = require('mineflayer');
const fs = require('fs');

const host = 'localhost';
const port = 12525;
const version = '1.21.4'; // <-- ГЛАВНОЕ ИСПРАВЛЕНИЕ: убирает ошибку partial packet
const auth = 'offline';
const username = 'SuperBot';

const commands = fs.readFileSync('commands.txt', 'utf8')
    .split('\n')
    .map(line => line.trim())
    .filter(line => line.length > 0 && line.startsWith('/'));

console.log(`Найдено команд: ${commands.length}`);

// Передаем version в настройки бота
const bot = mineflayer.createBot({ host, port, version, username, auth });

let commandIndex = 0;

function sendNextCommand() {
    if (commandIndex < commands.length) {
        const cmd = commands[commandIndex];
        console.log(`[${commandIndex + 1}/${commands.length}] Отправка...`);
        bot.chat(cmd);
        commandIndex++;
        // 500 мс достаточно, так как с правильной версией пакеты не ломаются
        setTimeout(sendNextCommand, 500);
    } else {
        console.log('✅ Все команды выполнены. Бот отключается.');
        setTimeout(() => bot.quit(), 1000);
    }
}

bot.on('login', () => {
    console.log('✅ Бот вошёл. Старт через 2 секунды.');
    setTimeout(sendNextCommand, 2000);
});

bot.on('message', (jsonMsg) => {
    const msg = jsonMsg.toString();
    if (msg.toLowerCase().includes('unknown') || msg.toLowerCase().includes('error') || msg.toLowerCase().includes('прав')) {
        console.log('⚠️ Ответ сервера:', msg);
    }
});

bot.on('error', err => console.error('❌ Ошибка:', err.message));
bot.on('kicked', reason => console.log('⚠️ Кикнут:', reason));